"""One user-confirmed health probe. The relay cannot select a URL or operation."""
import asyncio
import json
import re

from aiohttp import ClientSession, ClientTimeout, ClientError, web

BASE = "https://ntfy.sh/xcd-"


async def exchange(code, probe, session):
    async with session.get(BASE + code[:32] + "/json?poll=1&since=all",
                           allow_redirects=False) as response:
        if response.status != 200:
            raise ValueError("读取中转失败")
        task = None
        async for line in response.content:
            message = json.loads(line)
            if (isinstance(message, dict) and message.get("topic") == "xcd-" + code[:32]
                    and message.get("event") == "message" and message.get("message") == "health-v1"
                    and re.fullmatch("[A-Za-z0-9]{12}", str(message.get("id", "")))):
                task = message["id"]
    if task is None:
        raise ValueError("没有有效请求，请检查通道码或申请新码")
    ok = await probe()
    body = f"health-v1 {task} {'ok' if ok else 'failed'}"
    async with session.post(BASE + code[32:], data=body, allow_redirects=False) as response:
        if response.status != 200:
            raise ValueError("中转未确认回传")
        result = await response.json()
        if not isinstance(result, dict) or result.get("message") != body or result.get("topic") != "xcd-" + code[32:]:
            raise ValueError("中转响应不匹配")
    return ok


async def handle(request):
    studio = request.app["plugin_state"].studio
    studio.check(request)
    if request.headers.get("X-XClip") != "1" or not 0 < (request.content_length or 0) <= 80:
        raise web.HTTPBadRequest()
    try:
        code = await request.json()
    except ValueError:
        raise web.HTTPBadRequest()
    if not isinstance(code, str) or not re.fullmatch("[a-f0-9]{64}", code):
        raise web.HTTPBadRequest()

    async def probe():
        import html_templates
        studio.check(request)
        response = await html_templates.handle_health(request, studio.plugin)
        return response.status == 200 and json.loads(response.text).get("status") == "ok"

    try:
        async with ClientSession(timeout=ClientTimeout(total=10), trust_env=True) as session:
            ok = await exchange(code, probe, session)
        return web.json_response({"healthy": ok})
    except ValueError as error:
        return web.json_response({"error": str(error) if type(error) is ValueError else "中转格式异常"}, status=502)
    except (ClientError, asyncio.TimeoutError):
        return web.json_response({"error": "Deck 无法连接 ntfy.sh，请检查网络"}, status=502)
