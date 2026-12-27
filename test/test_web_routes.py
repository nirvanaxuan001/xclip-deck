"""HTTP route tests for the remote web UI and the WeType JSON API.

Run with:  python3 -m unittest discover -s test -p 'test_*.py' -v
"""

import asyncio
import json
import os
import socket
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

import _support  # noqa: E402,F401  (stub decky + sys.path bootstrap)

import config  # noqa: E402

config.NOTIFICATION_QUEUE_PATH = os.path.join(_support.WORK_DIR, "notifications.json")

import main  # noqa: E402
import server_lifecycle  # noqa: E402

server_lifecycle._STOP_GRACE_SECONDS = 1.2
server_lifecycle._CLEANUP_TIMEOUT = 0.8
server_lifecycle._PORT_RELEASE_TIMEOUT = 2.0
server_lifecycle._PORT_PROBE_TIMEOUT = 0.3
server_lifecycle._HEALTH_PROBE_TIMEOUT = 0.8
config.SERVER_STARTUP_TIMEOUT = 5.0


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def make_plugin(port):
    plugin = main.Plugin()
    base = tempfile.mkdtemp(prefix="routes-", dir=_support.WORK_DIR)
    plugin.server_host = "127.0.0.1"
    plugin.server_port = port
    plugin.data_dir = base
    plugin.text_file_path = os.path.join(base, "text.txt")
    plugin.switch_file_path = os.path.join(base, "switch.txt")
    plugin.downloads_dir = os.path.join(base, "downloads")
    plugin.wetype_binary_path = os.path.join(base, "missing-wxclipd")
    os.makedirs(plugin.downloads_dir, exist_ok=True)
    with open(plugin.switch_file_path, "w") as switch_file:
        switch_file.write("0")
    return plugin


def fetch(port, path, timeout=5.0):
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.getcode(), response.read().decode("utf-8", "replace"), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace"), error.headers


def post(port, path, payload, timeout=8.0):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.getcode(), response.read().decode("utf-8", "replace")


class RemoteUiRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.port = free_port()
        self.plugin = make_plugin(self.port)
        server_lifecycle.init_lifecycle(self.plugin)
        result = await server_lifecycle.start_server(self.plugin, self.port)
        self.assertEqual(result["status"], "success", result)
        self.addAsyncCleanup(server_lifecycle.stop_server, self.plugin)

    async def test_health_endpoint(self):
        status, body, _headers = fetch(self.port, "/api/health")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["status"], "ok")
        self.assertIn(payload["wetype"], ("disabled", "running", "error", "unavailable"))

    async def test_lan_self_check(self):
        with patch.object(server_lifecycle.utils, "get_ip_address", return_value="127.0.0.1"):
            result = await server_lifecycle.check_lan(self.plugin)
            self.assertIn("局域网地址", result["message"])
        with patch.object(server_lifecycle.utils, "get_ip_address", return_value="192.168.1.2"), \
                patch.object(server_lifecycle, "_lan_health", return_value=True) as probe:
            result = await server_lifecycle.check_lan(self.plugin)
            probe.assert_called_once_with("192.168.1.2", self.port)
            self.assertIn("Deck 自测通过", result["message"])

    async def test_wetype_redirect(self):
        status, _body, headers = fetch(self.port, "/wetype")
        self.assertIn(status, (200, 302, 308))
        if status in (302, 308):
            self.assertTrue(headers.get("Location", "").endswith("/wetype.html"))

    async def test_wetype_page_and_assets(self):
        for path, needle in (
            ("/wetype.html", "微信输入法剪贴板"),
            ("/studio.html", "屏幕录制"),
            ("/bridge", "单次检测"),
            ("/bridge.js", "/api/studio/bridge"),
            ("/studio.js", "/api/studio"),
            ("/wetype.js", "/api/wetype"),
            ("/wetype_entry.js", "xcd-wetype-fab"),
        ):
            status, body, _headers = fetch(self.port, path)
            self.assertEqual(status, 200, path)
            self.assertIn(needle, body, path)

    async def test_index_injects_wetype_entry(self):
        status, body, _headers = fetch(self.port, "/")
        self.assertEqual(status, 200)
        self.assertIn("wetype_entry.js", body)
        self.assertIn("drag_to_transfer_bridge.js", body)

    async def test_wetype_status_api(self):
        status, body, _headers = fetch(self.port, "/api/wetype/status")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertFalse(payload["available"])
        self.assertEqual(payload["daemon"], "unavailable")
        self.assertIn("pairing", payload)

    async def test_wetype_self_check_api(self):
        status, body, _headers = fetch(self.port, "/api/wetype/self-check")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("tools", payload)
        self.assertTrue(payload["warnings"])

    async def test_unknown_wetype_action(self):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/wetype/nope",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 404)

    async def test_remote_stop_then_restart(self):
        # /api/system/control runs on the *server* loop; the stop must be funnelled
        # to the main loop and the port must really be released.
        status, body = post(self.port, "/api/system/control", {"action": "stop_service"})
        self.assertEqual(status, 200, body)

        deadline = time.time() + 12
        while time.time() < deadline and server_lifecycle._port_open_sync(self.port):
            await asyncio.sleep(0.2)
        self.assertFalse(server_lifecycle._port_open_sync(self.port))

        result = await server_lifecycle.start_server(self.plugin, self.port)
        self.assertEqual(result["status"], "success", result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
