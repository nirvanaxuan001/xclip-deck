"""Bounded local Decky frontend requests. No scripts, selectors or URLs from MCP."""
import asyncio
import secrets
import time
import decky

PAGES = ["home", "library", "settings", "steam", "qam", "close"]
BACK = ["L4", "R4", "L5", "R5"]
OUTPUT = ["A", "B", "X", "Y", "LB", "RB", "L3", "R3", "Up", "Down", "Left", "Right"]
APP = {"type": "integer", "minimum": 1, "maximum": 4294967295}
SCHEMAS = {
    "deck_ui_tree": {},
    "deck_navigate": {"page": {"type": "string", "enum": PAGES}},
    "deck_click": {"node": {"type": "string", "pattern": "^[a-f0-9]{16}$"}},
    "controller_open": {"app_id": APP},
    "controller_read": {"app_id": APP},
    "controller_preview": {"app_id": APP, "button": {"type": "string", "enum": BACK},
                           "target": {"type": "string", "enum": OUTPUT}},
    "controller_undo_preview": {},
    "controller_apply": {"plan": {"type": "string", "pattern": "^[a-f0-9]{16}$"}},
}


class Frontend:
    def __init__(self):
        self.waiting = {}
        self.plan = self.last_edit = None

    def clear(self):
        self.plan = self.last_edit = None
        for f in self.waiting.values():
            f.cancel()
        self.waiting.clear()

    def complete(self, request_id, data):
        future = self.waiting.get(request_id)
        if future and not future.done() and isinstance(data, dict):
            future.set_result(data)

    async def send(self, action, args):
        nonce = secrets.token_hex(12)
        future = asyncio.get_running_loop().create_future()
        self.waiting[nonce] = future
        try:
            await decky.emit("deckpilot_ui", [dict(id=nonce, action=action, args=args,
                                                   expires=int(time.time()*1000)+4000)])
            return await asyncio.wait_for(future, 5)
        finally:
            self.waiting.pop(nonce, None)

    async def call(self, name, args):
        if name == "controller_undo_preview":
            if not self.last_edit:
                return {"error": "本次会话没有已核实的修改"}
            old = self.last_edit
            args = dict(app_id=old["app_id"], button=old["button"], target=old["before"])
        if name in ("controller_preview", "controller_undo_preview"):
            if self.plan:
                return {"error": "已有待处理方案，请在 Deck 上取消或确认"}
            preview = await self.send("controller_preview", args)
            if name == "controller_undo_preview" and (
                    preview.get("before") != old["target"] or preview.get("index") != old["index"]):
                return {"error": "当前动作集或按键已经变化，无法撤销"}
            if preview.get("before") not in OUTPUT or not preview.get("stamp"):
                return {"error": preview.get("error", "无法核实原绑定")}
            if preview["before"] == args["target"]:
                return {"error": "已是目标绑定"}
            self.plan = dict(**args, **preview, plan=secrets.token_hex(8), approved=False)
            return {k: v for k, v in self.plan.items() if k != "stamp"}
        if name == "controller_apply":
            if not self.plan or self.plan["plan"] != args["plan"] or not self.plan["approved"]:
                return {"error": "未在 Deck 本机批准此方案"}
            plan, self.plan = self.plan, None
            result = await self.send(name, plan)
            if result.get("verified_in_editor"):
                self.last_edit = plan
            return result
        return await self.send(name, args)
