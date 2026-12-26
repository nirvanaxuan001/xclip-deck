import asyncio
import socket
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import ClientSession

import _support
import deckpilot


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.pilot = deckpilot.DeckPilot(port)
        self.url = f"http://127.0.0.1:{port}/mcp"
        self.client = ClientSession()
        self.addAsyncCleanup(self.client.close)
        self.addAsyncCleanup(self.pilot.manage, "stop")

    async def enable(self, mode):
        await self.pilot.manage(mode)
        token = (await self.pilot.manage("reveal"))["token"]
        self.headers = {"Authorization": "Bearer " + token}

    async def call(self, name, **args):
        response = await self.client.post(self.url, headers=self.headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args}})
        return await response.json()

    async def test_default_off_and_auth(self):
        self.assertIsNone(self.pilot.runner)
        await self.enable("read")
        self.assertEqual((await self.client.post(self.url)).status, 401)
        for field in ("Origin", "Host"):
            r = await self.client.post(self.url, headers={**self.headers, field: "evil.example"})
            self.assertEqual(r.status, 403)
        self.assertEqual((await self.client.get(self.url, headers=self.headers)).status, 405)
        self.assertNotIn("token", await self.pilot.manage("status"))

    async def test_permissions_and_rotation(self):
        await self.enable("read")
        self.assertIn("error", await self.call("deck_press", key="confirm"))
        self.assertIn("error", await self.call("deck_back"))
        old = self.headers
        await self.pilot.manage("stop")
        await self.enable("control")
        self.assertEqual((await self.client.post(self.url, headers=old)).status, 401)
        self.assertIn("error", await self.call("deck_press", key="ctrl+alt+t"))
        self.assertIn("error", await self.call("deck_back", extra=True))
        self.assertIn("令牌保护", (await self.call("deck_back"))["result"]["content"][0]["text"])
        self.pilot.private_until = 0
        with patch.object(deckpilot, "capabilities", return_value=dict(gamescope_socket=True, xdotool=True)), \
                patch.object(deckpilot, "run_device") as send:
            self.assertFalse((await self.call("deck_back"))["result"]["isError"])
            send.assert_awaited_once_with("/usr/bin/xdotool", "key", "Escape")
            self.assertTrue((await self.call("deck_press", key="up"))["result"]["isError"])

    async def test_expiry_and_stop(self):
        await self.enable("control")
        self.assertFalse((await self.call("deck_stop"))["result"]["isError"])
        self.assertFalse(self.pilot.live())
        await self.enable("read")
        await asyncio.sleep(0)  # Let the expiry monitor enter its first sleep.
        self.pilot.deadline = 0
        self.assertEqual((await self.client.post(self.url, headers=self.headers)).status, 401)
        await asyncio.sleep(1.1)
        self.assertIsNone(self.pilot.runner)

    async def test_busy_port(self):
        await self.enable("read")
        second = deckpilot.DeckPilot(self.pilot.port)
        self.assertIn("error", await second.manage("read"))
        self.assertFalse(second.live())

    async def test_capture_and_cleanup(self):
        paths = []
        async def write(*args):
            self.assertEqual(args[3], "3")
            path = Path(args[2])
            paths.append(path)
            path.write_bytes(b"\x89PNG\r\n\x1a\nIEND\xaeB`\x82")
        with patch.object(deckpilot, "run_device", side_effect=write):
            self.assertEqual((await deckpilot.capture())["mimeType"], "image/png")
        self.assertFalse(paths[0].exists())

    async def test_unavailable(self):
        await self.enable("read")
        self.pilot.private_until = 0
        with patch.object(deckpilot, "capabilities", return_value=dict(gamescope_socket=False)):
            self.assertTrue((await self.call("deck_screenshot"))["result"]["isError"])

    async def test_sdk(self):
        try:
            import httpx
            from mcp import ClientSession as MCPClient
            from mcp.client.streamable_http import streamable_http_client
        except ImportError:
            self.skipTest("optional MCP SDK unavailable")
        await self.enable("control")
        async with httpx.AsyncClient(headers=self.headers, trust_env=False) as http:
            async with streamable_http_client(self.url, http_client=http) as (rx, tx, _):
                async with MCPClient(rx, tx) as client:
                    self.assertEqual((await client.initialize()).serverInfo.name, "DeckPilot")
                    self.assertEqual({t.name for t in (await client.list_tools()).tools},
                                     set(deckpilot.DESCRIPTIONS))
                    self.assertFalse((await client.call_tool("deck_status", {})).isError)
                    self.assertFalse((await client.call_tool("deck_stop", {})).isError)
