"""Manage an isolated off-by-default tsnet node. Secrets travel over pipes."""
import asyncio
import json
import os
from pathlib import Path
import re
import secrets


class Remote:
    def __init__(self):
        self.proc = self.reader = None
        self.info = {}
        self.pin = ""

    async def start(self, public, key, mode, seconds):
        if self.proc:
            return "请先断开原远程连接"
        state = Path.home() / ".local/state/xclip-deck/pilotnet"
        binary = Path(__file__).resolve().parents[1] / "bin/pilotnet"
        try:
            state.mkdir(parents=True, mode=0o700, exist_ok=True)
            state.chmod(0o700)
            env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "SSL_CERT_FILE") if k in os.environ}
            env.update(PILOT_STATE=str(state), TS_NO_LOGS_NO_SUPPORT="true")
            self.proc = await asyncio.create_subprocess_exec(
                str(binary), env=env, cwd=state, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True)
            self.info = {"network": "Funnel" if public else "Tailnet", "phase": "starting"}
            self.pin = f"{secrets.randbelow(10**8):08}"
            self.reader = asyncio.create_task(self.watch(self.proc))
            data = dict(Key=key, Pin=self.pin, Mode=mode, Seconds=seconds, Public=public)
            self.proc.stdin.write(json.dumps(data).encode() + b"\n")
            await self.proc.stdin.drain()
        except OSError:
            await self.stop()
            return "无法启动 pilotnet，请检查安装包和权限"

    async def watch(self, proc):
        try:
            async for line in proc.stdout:
                msg = json.loads(line)
                kind, value = msg["kind"], msg["value"]
                if kind == "login" and value.startswith("https://login.tailscale.com/") and not self.info.get("url"):
                    self.info.update(phase="login", login=value)
                elif kind == "ready" and re.fullmatch(r"https://[a-zA-Z0-9.-]+\.ts\.net/mcp", value):
                    self.info.pop("login", None)
                    self.info.update(phase="ready", url=value)
                elif kind == "paired":
                    self.pin = ""
                    self.info["phase"] = "paired"
                elif kind == "error":
                    self.info["error"] = value
        finally:
            self.pin = ""
            self.info = dict(network=self.info.get("network"), phase="error",
                             error=self.info.get("error", "进程已退出"))

    async def stop(self):
        if self.proc:
            self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), 2)
            except asyncio.TimeoutError:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
                await self.proc.wait()
            await asyncio.gather(self.reader, return_exceptions=True)
        self.proc = self.reader = None
        self.info = {}
        self.pin = ""
