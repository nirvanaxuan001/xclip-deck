"""Tests for the WeType clipboard sync integration (control socket + state).

Run with:  python3 -m unittest discover -s test -p 'test_*.py' -v
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import _support  # noqa: E402,F401  (stub decky + sys.path bootstrap)

import config  # noqa: E402

config.NOTIFICATION_QUEUE_PATH = os.path.join(_support.WORK_DIR, "notifications.json")

import main  # noqa: E402
import wetype_sync  # noqa: E402


class FakeControlServer:
    """Minimal unix-socket server that mimics wxclipd's control protocol."""

    def __init__(self, path, responder):
        self.path = path
        self.responder = responder
        self.commands = []
        self._stop = threading.Event()
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(path)
        self.listener.listen(8)
        self.listener.settimeout(0.3)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                data = conn.recv(4096).decode("utf-8")
                self.commands.append(data)
                reply = self.responder(data)
                if reply is not None:
                    conn.sendall(reply.encode("utf-8"))
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    def close(self):
        self._stop.set()
        try:
            self.listener.close()
        except Exception:
            pass
        try:
            self.thread.join(timeout=1.0)
        except Exception:
            pass
        try:
            os.remove(self.path)
        except Exception:
            pass


def make_plugin():
    plugin = main.Plugin()
    base = tempfile.mkdtemp(prefix="wetype-plugin-", dir=_support.WORK_DIR)
    plugin.server_host = "127.0.0.1"
    plugin.server_port = 1
    plugin.data_dir = base
    plugin.text_file_path = os.path.join(base, "text.txt")
    plugin.switch_file_path = os.path.join(base, "switch.txt")
    plugin.downloads_dir = os.path.join(base, "downloads")
    wetype_sync.init_state(plugin)
    return plugin


class ControlProtocolTests(unittest.TestCase):
    def setUp(self):
        self.plugin = make_plugin()
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.close()

    def _serve(self, responder):
        self.server = FakeControlServer(
            wetype_sync.control_socket_path(self.plugin), responder
        )

    def test_status_parsing(self):
        self._serve(
            lambda cmd: json.dumps(
                {
                    "local": {"uin": 42, "name": "Steam Deck"},
                    "paired": True,
                    "clipboard": {"has_message": True, "version": 7},
                }
            )
        )
        payload = wetype_sync.control_status(self.plugin)
        self.assertTrue(payload["paired"])
        self.assertEqual(payload["clipboard"]["version"], 7)
        self.assertEqual(self.server.commands, ["status"])

    def test_error_reply_raises(self):
        self._serve(lambda cmd: "err 配对码必须是六位数字\n")
        with self.assertRaises(wetype_sync.WetypeError) as ctx:
            wetype_sync.control_status(self.plugin)
        self.assertIn("六位", str(ctx.exception))

    def test_missing_socket_raises(self):
        self.plugin.wetype_binary_path = "/nonexistent"
        with self.assertRaises(wetype_sync.WetypeError):
            wetype_sync.control_status(self.plugin)

    def test_control_timeout(self):
        self._serve(lambda cmd: (time.sleep(2.0), "{}")[1])
        with self.assertRaises(wetype_sync.WetypeError):
            wetype_sync.control_status(self.plugin, timeout=0.5)

    def test_pair_requires_six_digits(self):
        with self.assertRaises(wetype_sync.WetypeError):
            wetype_sync.pair(self.plugin, "123")

    def test_pair_success_updates_state(self):
        self._serve(
            lambda cmd: json.dumps({"peer": {"uin": 9, "name": "iPhone"}})
            if cmd.startswith("pair ")
            else "{}"
        )
        result = wetype_sync.pair(self.plugin, "123456")
        self.assertEqual(result["status"], "pending")

        deadline = time.time() + 5
        while time.time() < deadline:
            if self.plugin.wetype_pairing["state"] != "pending":
                break
            time.sleep(0.05)
        self.assertIn("pair 123456", self.server.commands)
        self.assertEqual(self.plugin.wetype_pairing["state"], "success")
        self.assertEqual(self.plugin.wetype_pairing["peer"]["name"], "iPhone")

    def test_sync_now_detects_new_version(self):
        state = {"version": 1}

        def responder(command):
            if command == "sync":
                state["version"] = 2
                return "ok\n"
            return json.dumps(
                {
                    "local": {"uin": 1, "name": "Steam Deck"},
                    "paired": True,
                    "clipboard": {"has_message": True, "version": state["version"]},
                }
            )

        self._serve(responder)
        result = wetype_sync.sync_now(self.plugin, wait_seconds=3)
        self.assertTrue(result["changed"])
        self.assertEqual(result["version"], 2)
        self.assertIn("sync", self.server.commands)

    def test_unbind_sends_uin(self):
        self._serve(lambda cmd: "ok\n")
        wetype_sync.control_unbind(self.plugin, 77)
        self.assertEqual(self.server.commands, ["unbind 77"])


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.plugin = make_plugin()

    def test_unavailable_binary(self):
        self.plugin.wetype_binary_path = os.path.join(_support.WORK_DIR, "nope", "wxclipd")
        snapshot = wetype_sync.snapshot(self.plugin)
        self.assertFalse(snapshot["available"])
        self.assertEqual(snapshot["daemon"], "unavailable")
        self.assertFalse(snapshot["paired"])

    def test_enabled_but_down_reports_error(self):
        self.plugin.wetype_binary_path = "/bin/echo"
        self.plugin.wetype_enabled = True
        snapshot = wetype_sync.snapshot(self.plugin)
        self.assertTrue(snapshot["available"])
        self.assertEqual(snapshot["daemon"], "error")
        self.assertTrue(snapshot["last_error"])

    def test_self_check_reports_adapter_mode(self):
        self.plugin.wetype_binary_path = "/bin/echo"
        with patch.object(wetype_sync, "_which", return_value=None):
            report = wetype_sync.self_check(self.plugin)
        # No wl-clipboard/xclip/xsel/klipper: the bundled adapter delivers text
        # through the Steam client clipboard, so x11 stays available.
        self.assertEqual(report["backend"], "x11")
        self.assertEqual(report["delivery"], "steam-client")
        self.assertTrue(any("适配器" in note for note in report["notes"]))

    def test_self_check_warns_when_adapter_missing(self):
        original = wetype_sync.clipboard_tools
        wetype_sync.clipboard_tools = lambda: {
            "wl_copy": None,
            "wl_paste": None,
            "xclip": None,
            "xsel": None,
            "qdbus": None,
            "shim": None,
        }
        try:
            report = wetype_sync.self_check(self.plugin)
        finally:
            wetype_sync.clipboard_tools = original
        self.assertEqual(report["backend"], "")
        self.assertTrue(any("适配器" in warning for warning in report["warnings"]))

    def test_backend_preference_override(self):
        self.plugin.wetype_clipboard_backend = "x11"
        self.assertIn(wetype_sync.resolve_backend(self.plugin), ("x11", ""))


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.plugin = make_plugin()
        # Pretend the daemon binary is installed so availability is not the
        # subject of these tests.
        self.plugin.wetype_binary_path = "/bin/echo"
        self.plugin.wetype_enabled = True
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.close()

    def test_snapshot_reads_cache_without_extra_network_calls(self):
        self.server = FakeControlServer(
            wetype_sync.control_socket_path(self.plugin),
            lambda cmd: json.dumps(
                {
                    "local": {"uin": 1, "name": "Steam Deck"},
                    "paired": True,
                    "clipboard": {"has_message": True, "version": 3},
                }
            )
            if cmd == "status"
            else json.dumps(
                {
                    "local": {"uin": 1, "name": "Steam Deck"},
                    "devices": [{"uin": 9, "name": "iPhone", "platform": 2}],
                }
            ),
        )
        wetype_sync.refresh_cache(self.plugin, force=True)
        calls_after_refresh = len(self.server.commands)
        self.assertEqual(calls_after_refresh, 2)

        # UI polling must not touch the daemon again while the cache is warm.
        for _ in range(5):
            snapshot = wetype_sync.snapshot(self.plugin)
        self.assertEqual(len(self.server.commands), calls_after_refresh)
        self.assertTrue(snapshot["paired"])
        self.assertEqual(snapshot["devices"][0]["name"], "iPhone")
        self.assertEqual(snapshot["daemon"], "running")
        self.assertIn("cache_age_seconds", snapshot)

    def test_cache_failure_is_reported(self):
        self.server = FakeControlServer(
            wetype_sync.control_socket_path(self.plugin), lambda cmd: "err 服务未运行\n"
        )
        self.plugin.wetype_enabled = True
        cache = wetype_sync.refresh_cache(self.plugin, force=True)
        self.assertTrue(cache["error"])
        snapshot = wetype_sync.snapshot(self.plugin)
        self.assertEqual(snapshot["daemon"], "error")
        self.assertTrue(snapshot["last_error"])


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.plugin = make_plugin()
        self.tmp = tempfile.mkdtemp(prefix="adapter-", dir=_support.WORK_DIR)

    def test_shim_captures_and_serves_text(self):
        shim = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "bin", "xclip"))
        inbox = os.path.join(self.tmp, "inbox.txt")
        outbox = os.path.join(self.tmp, "outbox.txt")
        env = dict(os.environ, XCLIPDECK_SHIM_INBOX=inbox, XCLIPDECK_SHIM_OUTBOX=outbox)
        # No system clipboard tool here, so the adapter must use the file sink.
        env["PATH"] = "/usr/bin:/bin"

        log_path = os.path.join(self.tmp, "shim.log")
        env["XCLIPDECK_SHIM_LOG"] = log_path
        write = subprocess.run(
            [shim, "-selection", "clipboard", "-i", "-t", "UTF8_STRING"],
            input="你好 deck".encode("utf-8"),
            env=env,
            capture_output=True,
        )
        self.assertEqual(write.returncode, 0, write.stderr)
        with open(log_path, encoding="utf-8") as log_file:
            log_text = log_file.read()
        self.assertIn("write bytes=", log_text)
        self.assertIn("inbox file", log_text)
        with open(inbox, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "你好 deck")

        read = subprocess.run(
            [shim, "-selection", "clipboard", "-o", "-t", "UTF8_STRING"],
            env=env,
            capture_output=True,
        )
        self.assertEqual(read.returncode, 1, "empty outbox must report no text")

        with open(outbox, "w", encoding="utf-8") as handle:
            handle.write("from deck")
        read = subprocess.run(
            [shim, "-selection", "clipboard", "-o", "-t", "UTF8_STRING"],
            env=env,
            capture_output=True,
        )
        self.assertEqual(read.returncode, 0)
        self.assertEqual(read.stdout.decode("utf-8"), "from deck")

    def test_consume_inbox_and_deliver(self):
        inbox = wetype_sync.inbox_path(self.plugin)
        os.makedirs(os.path.dirname(inbox), exist_ok=True)
        with open(inbox, "w", encoding="utf-8") as handle:
            handle.write("clipboard text")

        self.assertEqual(wetype_sync._consume_inbox(self.plugin), "clipboard text")
        self.assertIsNone(wetype_sync._consume_inbox(self.plugin))

        # No main loop in this test: delivery falls back to the toast queue.
        self.assertTrue(wetype_sync._deliver_text(self.plugin, "clipboard text", "test"))
        with open(self.plugin.text_file_path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "clipboard text")
        self.assertGreater(self.plugin.wetype_last_sync_at, 0)


class TestDeliveryTests(unittest.TestCase):
    def test_test_delivery_writes_text_and_metadata(self):
        plugin = make_plugin()
        result = wetype_sync.test_delivery(plugin)
        self.assertEqual(result["status"], "success")
        self.assertEqual(plugin.wetype_last_delivery_source, "self-test")
        self.assertGreater(plugin.wetype_last_delivery_chars, 0)
        with open(plugin.text_file_path, encoding="utf-8") as handle:
            self.assertIn("XClip Deck 测试投递", handle.read())


class ProcessTests(unittest.TestCase):
    def test_terminate_proc_kills_process_group(self):
        plugin = make_plugin()
        proc = subprocess.Popen(
            ["sleep", "30"], start_new_session=True
        )
        plugin.wetype_proc = proc
        try:
            wetype_sync._terminate_proc(plugin, proc, timeout=2.0)
            self.assertIsNotNone(proc.poll(), "process should be terminated")
            self.assertIsNone(plugin.wetype_proc)
        finally:
            if proc.poll() is None:
                proc.kill()

    def test_interval_clamping(self):
        self.assertEqual(wetype_sync._clamp_interval(1), wetype_sync.MIN_POLL_INTERVAL)
        self.assertEqual(wetype_sync._clamp_interval(99999), wetype_sync.MAX_POLL_INTERVAL)
        self.assertEqual(wetype_sync._clamp_interval("abc"), wetype_sync.DEFAULT_POLL_INTERVAL)
        self.assertEqual(wetype_sync._clamp_interval(90), 90)


if __name__ == "__main__":
    unittest.main(verbosity=2)
