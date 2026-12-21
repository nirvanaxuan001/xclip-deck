"""One confirmed health probe. No relay-provided URLs or executable commands."""
import asyncio
import json
import os
import re
import subprocess

from aiohttp import ClientSession, ClientTimeout, ClientError, web

BASE = "https://ntfy.sh/xcd-"
LIMIT = 65536


class RelayError(Exception):
    pass


def curl_request(url, body):
    # Use system TLS and CA store independently of Decky's embedded Python.
    # Pass the private topic through stdin, outside the process argument list.
    args = ["/usr/bin/curl", "-q", "--silent", "--proto", "=https", "--max-time", "9",
            "--max-filesize", str(LIMIT), "--write-out", "\n%{http_code}", "--config", "-"]
    if body is not None:
        args.extend(["--data-raw", body])
    proc = subprocess.run(args, input=f'url = "{url}"\n'.encode(), stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=11)
    if proc.returncode:
        reason = {6: "域名解析失败", 7: "连接失败", 28: "超时", 35: "TLS 握手失败",
                  60: "证书验证失败", 63: "响应过大"}.get(proc.returncode, "网络错误")
        raise RelayError(f"{reason} (curl {proc.returncode})")
    data, _, status = proc.stdout.rpartition(b"\n")
    if status != b"200":
        raise RelayError(f"HTTP {int(status)}")
    return data


async def transfer(url, body=None):
    if os.access("/usr/bin/curl", os.X_OK):
        return await asyncio.to_thread(curl_request, url, body)
    async with ClientSession(timeout=ClientTimeout(total=10), trust_env=True) as session:
        method = "GET" if body is None else "POST"
        async with session.request(method, url, data=body, allow_redirects=False) as response:
            if response.status != 200:
                raise RelayError(f"HTTP {response.status}")
            try:
                await response.content.readexactly(LIMIT + 1)
            except asyncio.IncompleteReadError as exc:
                return exc.partial
            raise RelayError("响应过大")


def decode(data):
    if len(data) > LIMIT:
        raise RelayError("响应过大")
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeError:
        raise RelayError("非 UTF-8 响应")
    if text.startswith("<"):
        raise RelayError("收到网页，可能需要网络登录或服务被拦截")
    try:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    except ValueError:
        raise RelayError("响应不是有效 JSON")


async def exchange(code, probe):
    stage = "读取请求"
    try:
        messages = decode(await transfer(BASE + code[:32] + "/json?poll=1&since=all"))
        task = next((m["id"] for m in reversed(messages)
                     if isinstance(m, dict) and m.get("topic") == "xcd-" + code[:32]
                     and m.get("event") == "message" and m.get("message") == "health-v1"
                     and isinstance(m.get("id"), str) and re.fullmatch("[A-Za-z0-9]{12}", m["id"])), None)
        if not task:
            raise RelayError("没有有效请求，请检查通道码或申请新码")
        stage = "本机复检"
        ok = await probe()
        stage = "回传结果"
        body = f"health-v1 {task} {'ok' if ok else 'failed'}"
        results = decode(await transfer(BASE + code[32:], body))
        if (len(results) != 1 or not isinstance(results[0], dict)
                or results[0].get("message") != body or results[0].get("topic") != "xcd-" + code[32:]):
            raise RelayError("中转确认信息不匹配")
        return ok
    except RelayError as error:
        raise RelayError(f"{stage}失败 · {error}") from error
    except (ClientError, OSError, ValueError, subprocess.SubprocessError, asyncio.TimeoutError) as error:
        raise RelayError(f"{stage}失败 · {type(error).__name__}") from error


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
        return web.json_response({"healthy": await exchange(code, probe)})
    except RelayError as error:
        return web.json_response({"error": str(error)}, status=502)
