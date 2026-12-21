"""Regression tests for the HTTP server lifecycle (crash / restart fix).

Run with:  python3 -m unittest discover -s test -p 'test_*.py' -v
"""

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

import _support  # noqa: E402,F401  (stub decky + sys.path bootstrap)

import decky  # noqa: E402  (the stub)

import config  # noqa: E402
import main  # noqa: E402
import server_lifecycle  # noqa: E402

# Keep the suite fast: production timeouts are deliberately generous.
server_lifecycle._STOP_GRACE_SECONDS = 1.2
server_lifecycle._CLEANUP_TIMEOUT = 0.8
server_lifecycle._PORT_RELEASE_TIMEOUT = 2.0
server_lifecycle._PORT_PROBE_TIMEOUT = 0.3
server_lifecycle._HEALTH_PROBE_TIMEOUT = 0.8
config.SERVER_STARTUP_TIMEOUT = 5.0

config.NOTIFICATION_QUEUE_PATH = os.path.join(_support.WORK_DIR, "notifications.json")


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def get_json(port, path, timeout=3.0):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(port, path, payload, timeout=5.0):
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def make_plugin(port):
    plugin = main.Plugin()
    base = tempfile.mkdtemp(prefix="plugin-", dir=_support.WORK_DIR)
    plugin.server_host = "127.0.0.1"
    plugin.server_port = port
    plugin.data_dir = base
    plugin.text_file_path = os.path.join(base, "text.txt")
    plugin.switch_file_path = os.path.join(base, "switch.txt")
    plugin.downloads_dir = os.path.join(base, "downloads")
    plugin.auto_copy_text_enabled = False
    os.makedirs(plugin.downloads_dir, exist_ok=True)
    with open(plugin.switch_file_path, "w") as switch_file:
        switch_file.write("0")
    with open(plugin.text_file_path, "w") as text_file:
        text_file.write("")
    return plugin


class SwitchFileTests(unittest.TestCase):
    def test_switch_writer_is_idempotent(self):
        # The monitor reacts to mtime changes; rewriting identical content would
        # re-trigger start/stop forever.
        plugin = make_plugin(free_port())
        server_lifecycle._write_switch(plugin, True)
        with open(plugin.switch_file_path) as switch_file:
            self.assertEqual(switch_file.read().strip(), "1")
        first_mtime = os.path.getmtime(plugin.switch_file_path)

        time.sleep(0.02)
        server_lifecycle._write_switch(plugin, True)
        self.assertEqual(os.path.getmtime(plugin.switch_file_path), first_mtime)

        server_lifecycle._write_switch(plugin, False)
        with open(plugin.switch_file_path) as switch_file:
            self.assertEqual(switch_file.read().strip(), "0")


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.port = free_port()
        self.plugin = make_plugin(self.port)
        server_lifecycle.init_lifecycle(self.plugin)
        self.addAsyncCleanup(self._cleanup)

    async def _cleanup(self):
        try:
            await server_lifecycle.stop_server(self.plugin)
        except Exception:
            pass
        sock = getattr(self.plugin, "server_sockets", None)
        for item in sock or []:
            try:
                item.close()
            except Exception:
                pass

    async def test_start_status_stop_restart(self):
        result = await server_lifecycle.start_server(self.plugin, self.port)
        self.assertEqual(result["status"], "success", result)
        self.assertTrue(port_open(self.port))

        status = await server_lifecycle.get_server_status(self.plugin)
        self.assertTrue(status["running"])
        self.assertTrue(status["healthy"])
        self.assertTrue(status["desired"])

        health = get_json(self.port, "/api/health")
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["plugin"], "xclip-deck")

        with open(self.plugin.switch_file_path) as switch_file:
            self.assertEqual(switch_file.read().strip(), "1")

        stop = await server_lifecycle.stop_server(self.plugin)
        self.assertEqual(stop["status"], "success", stop)
        self.assertTrue(stop["port_released"])
        self.assertFalse(port_open(self.port))
        with open(self.plugin.switch_file_path) as switch_file:
            self.assertEqual(switch_file.read().strip(), "0")

        # The original bug: after a stop the same port could never be rebound.
        again = await server_lifecycle.start_server(self.plugin, self.port)
        self.assertEqual(again["status"], "success", again)
        self.assertTrue(port_open(self.port))

    async def test_status_is_read_only(self):
        await server_lifecycle.start_server(self.plugin, self.port)
        with open(self.plugin.switch_file_path, "w") as switch_file:
            switch_file.write("sentinel")

        runner_before = self.plugin.runner
        for _ in range(3):
            await server_lifecycle.get_server_status(self.plugin)

        with open(self.plugin.switch_file_path) as switch_file:
            self.assertEqual(switch_file.read().strip(), "sentinel")
        self.assertIs(self.plugin.runner, runner_before)

    async def test_zombie_port_is_reported_not_faked(self):
        # A listener that never accepts: connect() succeeds, HTTP never answers.
        zombie = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        zombie.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        zombie.bind(("127.0.0.1", self.port))
        zombie.listen(8)
        try:
            result = await server_lifecycle.start_server(self.plugin, self.port)
        finally:
            zombie.close()

        self.assertEqual(result["status"], "error", result)
        self.assertIn("占用", result["message"])
        self.assertFalse(self.plugin.server_running)

        recovered = await server_lifecycle.start_server(self.plugin, self.port)
        self.assertEqual(recovered["status"], "success", recovered)

    async def test_wedged_server_loop_is_force_recovered(self):
        await server_lifecycle.start_server(self.plugin, self.port)
        loop = self.plugin.server_loop
        self.assertIsNotNone(loop)

        # Block the server loop the way a hung subprocess used to.
        old_thread = self.plugin.server_thread
        resume = threading.Event()
        self.addCleanup(resume.set)
        loop.call_soon_threadsafe(resume.wait, 30)
        await asyncio.sleep(0.3)
        self.assertFalse(
            get_json_safe(self.port, "/api/health"),
            "server loop should be blocked for this test",
        )

        stop = await asyncio.wait_for(server_lifecycle.stop_server(self.plugin), 15)
        self.assertEqual(stop["status"], "success", stop)
        self.assertFalse(port_open(self.port))

        restart = await server_lifecycle.start_server(self.plugin, self.port)
        self.assertEqual(restart["status"], "success", restart)

        sockets = list(self.plugin.server_sockets)
        self.assertTrue(sockets)
        resume.set()
        await asyncio.to_thread(old_thread.join, 6)
        self.assertFalse(old_thread.is_alive())
        self.assertEqual(self.plugin.server_sockets, sockets)
        self.assertTrue(get_json_safe(self.port, "/api/health"))

    async def test_stale_watchdog_cannot_undo_stop_or_restart_healthy_service(self):
        event = threading.Event()
        await server_lifecycle.start_server(self.plugin, self.port)
        thread = self.plugin.server_thread
        result = await server_lifecycle.restart_server(self.plugin, self.port, watchdog_event=event)
        self.assertEqual(result["status"], "skipped")
        self.assertIs(self.plugin.server_thread, thread)
        await server_lifecycle.stop_server(self.plugin)
        result = await server_lifecycle.restart_server(self.plugin, self.port, watchdog_event=event)
        self.assertEqual(result["status"], "skipped")
        self.assertFalse(port_open(self.port))

    async def test_port_change_preserves_service_on_conflict(self):
        await server_lifecycle.start_server(self.plugin, self.port)
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            target = busy.getsockname()[1]
            result = await self.plugin.set_server_port(target)
            self.assertEqual(result["status"], "error")
            self.assertEqual(self.plugin.server_port, self.port)
            self.assertTrue(get_json_safe(self.port, "/api/health"))
        result = await self.plugin.set_server_port(target)
        self.assertEqual(result["status"], "success", result)
        self.assertFalse(port_open(self.port))
        self.assertTrue(get_json_safe(target, "/api/health"))

    async def test_other_healthy_instance_is_not_ours(self):
        await server_lifecycle.start_server(self.plugin, self.port)
        other = make_plugin(self.port)
        server_lifecycle.init_lifecycle(other)
        status = await server_lifecycle.get_server_status(other)
        self.assertTrue(status["port_in_use"])
        self.assertFalse(status["running"])
        result = await server_lifecycle.start_server(other, self.port)
        self.assertEqual(result["status"], "error")
        self.assertTrue(get_json_safe(self.port, "/api/health"))

    async def test_start_from_foreign_thread(self):
        result = {}

        def worker():
            try:
                result["value"] = asyncio.run(
                    server_lifecycle.start_server(self.plugin, self.port)
                )
            except Exception as error:  # pragma: no cover - diagnostic path
                result["error"] = error

        thread = threading.Thread(target=worker)
        thread.start()
        while thread.is_alive():
            await asyncio.sleep(0.05)
        thread.join()

        self.assertNotIn("error", result, result.get("error"))
        self.assertEqual(result["value"]["status"], "success")
        status = await server_lifecycle.get_server_status(self.plugin)
        self.assertTrue(status["running"])

    async def test_text_upload_storm_keeps_service_responsive(self):
        await server_lifecycle.start_server(self.plugin, self.port)

        def send(index):
            try:
                return post_json(self.port, "/upload-text", {"text": f"payload-{index}"}, 8.0)
            except Exception as error:
                return {"status": "error", "message": str(error)}

        results = await asyncio.gather(
            *[asyncio.to_thread(send, index) for index in range(20)]
        )
        failures = [item for item in results if item.get("status") != "success"]
        self.assertEqual(failures, [])

        # /api/health must still answer immediately afterwards.
        started = time.time()
        health = get_json(self.port, "/api/health", timeout=3.0)
        elapsed = time.time() - started
        self.assertEqual(health["status"], "ok")
        self.assertLess(elapsed, 2.0)


def get_json_safe(port, path, timeout=1.0):
    try:
        return get_json(port, path, timeout=timeout)
    except Exception:
        return None


if __name__ == "__main__":
    unittest.main(verbosity=2)
