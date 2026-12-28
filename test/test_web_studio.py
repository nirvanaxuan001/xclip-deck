import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock

from aiohttp.test_utils import AioHTTPTestCase
from aiohttp import web
import _support
import studio


class StudioTests(AioHTTPTestCase):
    async def get_application(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        plugin = SimpleNamespace(data_dir=folder.name)
        self.unit = plugin.studio = studio.Studio(plugin)
        app = web.Application()
        studio.routes(app, plugin)
        return app

    async def post(self, action, **args):
        return await self.client.post("/api/studio", json=dict(action=action, **args),
                                      headers={"X-XClip": "1"})

    async def authorize(self):
        code = self.unit.local("pair")["code"]
        self.assertEqual((await self.post("pair", code=code)).status, 200)
        return code

    async def test_pair_replay_revoke(self):
        self.assertEqual((await self.post("start")).status, 401)
        code = await self.authorize()
        self.assertEqual((await self.post("pair", code=code)).status, 403)
        self.assertEqual((await self.post("history")).status, 200)
        self.unit.local("revoke")
        self.assertEqual((await self.post("history")).status, 401)

    async def test_history_limit_pin_pause(self):
        await self.authorize()
        self.unit.remember("saved", "Deck")
        key = self.unit.items[0]["id"]
        await self.post("pin", id=key)
        for n in range(50):
            self.unit.remember(str(n), "手机")
        self.unit.remember("49", "微信")
        await self.post("pause")
        self.unit.remember("private", "手机")
        response = await self.post("history")
        items = (await response.json())["items"]
        self.assertEqual(len(items), 30)
        self.assertEqual(items[0]["id"], key)
        self.assertEqual(items[1]["source"], "微信")
        self.assertEqual(items[2]["text"], "48")
        await self.post("clear")
        self.assertFalse(self.unit.items)

    async def test_media_ranges_and_delete(self):
        self.unit.folder.mkdir()
        self.assertEqual((await self.client.get("/api/studio/XClip_20261201_120000_abcdef.mp4")).status, 401)
        await self.authorize()
        for extension in ("mp4", "webm"):
            name = "XClip_20261201_120000_abcdef." + extension
            path = self.unit.folder / name
            path.write_bytes(b"123456")
            url = "/api/studio/" + name
            self.assertEqual((await self.post("status")).status, 200)
            self.assertEqual((await (await self.post("status")).json())["files"][0]["name"], name)
            response = await self.client.get(url, headers={"Range": "bytes=1-3"})
            self.assertEqual(response.content_type, "video/" + extension)
            self.assertEqual(response.status, 206)
            self.assertEqual(await response.read(), b"234")
            self.assertEqual((await self.post("remove", id="../"+name)).status, 404)
            self.assertEqual((await self.post("remove", id=name)).status, 200)
            self.assertFalse(path.exists())

    async def test_demo_software_encoders(self):
        common = "fdsrc pngparse pngdec videoconvert videoscale "
        for encoder in ("x264enc", "openh264enc", "vp8enc", "vp9enc"):
            webm = encoder.startswith("vp")
            plugins = common + encoder + (" webmmux" if webm else " h264parse mp4mux webmmux vp8enc")
            elements = "\n".join("plugin: "+x+": description" for x in plugins.split())
            with patch.object(studio.os, "access", return_value=True), \
                 patch.object(studio.shutil, "which", return_value=True), \
                 patch.object(studio.subprocess, "check_output", return_value=elements):
                cmd = studio.pipeline({"PATH":"/usr/bin"}, 10, False)
            self.assertIn(encoder, cmd)
            self.assertEqual("webmmux" in cmd, webm)
            self.assertEqual("h264parse" in cmd, not webm)

    async def test_live_encoder_selection(self):
        common = "pipewiresrc videorate videoconvert videoscale vp8enc webmmux "
        def command(extra="", audio=False, fps=30, base=common):
            registry = "\n".join("plugin: "+x+": description" for x in (base + extra).split())
            with patch.object(studio.shutil, "which", return_value=True), \
                 patch.object(studio.subprocess, "check_output",
                              side_effect=[registry, "out", "out.monitor"]):
                return studio.pipeline({"PATH": "/usr/bin"}, fps, audio)

        for fps in (30, 60):
            cmd = command(fps=fps)
            for item in ("pipewiresrc", f"max-rate={fps}", "vp8enc", "webmmux"):
                self.assertIn(item, cmd)
            self.assertNotIn("fdsrc", cmd)
        mp4 = "h264parse mp4mux x264enc "
        self.assertIn("x264enc", command(mp4))
        self.assertIn("vapostproc", command(mp4 + "vah264enc vapostproc"))
        sound = "pulsesrc audioconvert audioresample opusenc "
        cmd = command(mp4 + sound, True)
        for item in ("opusenc", "webmmux", "name=mux", "mux.audio_0"):
            self.assertIn(item, cmd)
        self.assertIn("mp4mux", command(mp4 + sound + "avenc_aac aacparse", True))
        with self.assertRaisesRegex(ValueError, "关闭系统声音"):
            command("pulsesrc audioconvert", True)
        with self.assertRaisesRegex(ValueError, "pipewiresrc"):
            command(base="videorate")


    async def test_start_guard_and_unload(self):
        await self.authorize()
        proc = Mock(returncode=0)
        proc.poll.return_value = None
        with patch.object(studio, "pipeline", return_value=["gst-launch-1.0"]), \
                patch.object(studio.wetype_sync, "build_env", return_value={}), \
                patch.object(studio.subprocess, "Popen", return_value=proc):
            self.assertEqual((await self.post("start", fps=30, audio=False)).status, 200)
            self.assertEqual((await self.post("start", fps=30, audio=False)).status, 400)
            self.unit.part.write_bytes(b"x"*5000)
            self.unit.stop(closing=True)
            proc.send_signal.assert_called_once_with(studio.signal.SIGINT)
            self.assertEqual(len(list(self.unit.folder.glob("*.mp4"))), 1)
            self.assertEqual((await self.post("status")).status, 401)

    async def test_overlay_source(self):
        await self.authorize()
        self.assertEqual((await self.post("start", fps=10, audio=True)).status, 400)
        plugins = "fdsrc pngparse pngdec videoconvert videoscale h264parse mp4mux vah264enc"
        elements = "\n".join("plugin: "+x+": description" for x in plugins.split())
        with patch.object(studio.os, "access", return_value=True), \
             patch.object(studio.shutil, "which", return_value=True), \
             patch.object(studio.subprocess, "check_output", return_value=elements):
            cmd = studio.pipeline({"PATH":"/usr/bin"}, 10, False)
        self.assertIn("image/png,framerate=10/1", cmd)
        self.assertNotIn("pipewiresrc", cmd)
        path = self.unit.folder.parent / "screen.png"
        path.write_bytes(b"x"*24 + b"IEND\xaeB`\x82")
        with patch.object(studio.subprocess, "run") as run:
            self.assertEqual(studio.demo_frame(path, {}), path.read_bytes())
            self.assertEqual(run.call_args.args[0][-3:], ["screenshot", str(path), "3"])

    async def test_bad_options_and_low_space(self):
        await self.authorize()
        self.assertEqual((await self.post("start", fps=45, audio=False)).status, 400)
        with patch.object(studio.shutil, "disk_usage", return_value=SimpleNamespace(free=100)):
            self.assertEqual((await self.post("start", fps=30, audio=True)).status, 400)
        self.assertIsNone(self.unit.proc)

class BridgeTests(AioHTTPTestCase):
    async def get_application(self):
        import bridge_check
        plugin = SimpleNamespace(data_dir=_support.WORK_DIR)
        plugin.studio = studio.Studio(plugin)
        self.unit = plugin.studio
        app = web.Application()
        app["plugin_state"] = plugin
        app.router.add_post("/api/studio/bridge", bridge_check.handle)
        return app

    async def test_reject_before_network(self):
        headers = {"X-XClip": "1"}
        path = "/api/studio/bridge"
        with patch("bridge_check.ClientSession") as session:
            self.assertEqual((await self.client.post(path, headers=headers, json="a"*64)).status, 401)
            headers["Cookie"] = "xcd=" + self.unit.pair(self.unit.local("pair")["code"])
            for bad in ["http://example.com", "a"*63, {}, None]:
                response = await self.client.post(path, headers=headers, json=bad)
                self.assertEqual(response.status, 400)
            session.assert_not_called()

    async def test_bridge_handles_bom_and_blank_lines(self):
        import bridge_check
        import json
        from unittest.mock import AsyncMock
        code = "a"*32 + "b"*32
        msg = dict(id="ABCD1234efgh", topic="xcd-"+code[:32], event="message", message="health-v1")
        result = dict(topic="xcd-"+code[32:], message="health-v1 ABCD1234efgh ok")
        with patch.object(bridge_check, "transfer", side_effect=[
                ("\ufeff\n"+json.dumps(msg)+"\r\n\n").encode(), json.dumps(result).encode()]) as send:
            self.assertTrue(await bridge_check.exchange(code, AsyncMock(return_value=True)))
            self.assertEqual(send.call_args.args[1], result["message"])

    async def test_bridge_rejects_html_before_probe(self):
        import bridge_check
        from unittest.mock import AsyncMock
        probe = AsyncMock()
        with patch.object(bridge_check, "transfer", return_value=b"<html>login</html>"):
            with self.assertRaisesRegex(bridge_check.RelayError, "读取请求失败.*网页"):
                await bridge_check.exchange("c"*64, probe)
        probe.assert_not_called()
