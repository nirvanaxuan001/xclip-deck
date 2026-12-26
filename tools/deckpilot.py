"""DeckPilot cloud client. Python 3 standard library only."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib import error, parse, request

STORE = Path.home() / ".cache/xclip-deck/client.json"


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http = request.build_opener(NoRedirect())


def save(state):
    STORE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=STORE.parent, mode="w", delete=False) as f:
        json.dump(state, f)
    os.replace(f.name, STORE)


def load():
    if not STORE.exists():
        raise SystemExit("未启动，请先连接 Deck。")
    state = json.loads(STORE.read_text())
    if time.time() >= state["expires"]:
        STORE.unlink(missing_ok=True)
        raise SystemExit("连接已过期，请重新配对。")
    return state


def endpoint(url):
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+\.ts\.net/mcp", url):
        raise SystemExit("请使用 Deck 显示的完整 HTTPS MCP 地址。")
    return url[:-4]


def post(url, data, headers=None):
    if isinstance(data, dict):
        data = parse.urlencode(data).encode()
    req = request.Request(url, data=data, headers=headers or {})
    with http.open(req, timeout=15) as response:
        return json.loads(response.read() or b"{}")


def rpc(s, method, params, ident=1):
    body = dict(jsonrpc="2.0", method=method, params=params)
    if ident is not None:
        body["id"] = ident
    msg = post(s["base"] + "/mcp", json.dumps(body).encode(), {
        "Authorization": "Bearer " + s["token"], "Content-Type": "application/json"})
    if "error" in msg:
        raise SystemExit(msg["error"].get("message", "MCP error"))
    return msg.get("result", {})


def connected(base, grant):
    s = dict(base=base, token=grant["access_token"], expires=time.time()+grant["expires_in"])
    rpc(s, "initialize", dict(protocolVersion="2025-03-26", capabilities={},
                              clientInfo=dict(name="DeckPilot Cloud", version="1")))
    rpc(s, "notifications/initialized", {}, None)
    save(s)
    status(s)


def status(s):
    if "link" in s:
        print("等待配对", s["link"], "剩余", int(s["expires"]-time.time()), "秒")
        return
    names = [t["name"] for t in rpc(s, "tools/list", {})["tools"]]
    print(s["base"], "已连接", "控制" if "deck_press" in names else "只读",
          "剩余约", max(0, int(s["expires"]-time.time())), "秒", *names)


def call(s, name, args):
    result = rpc(s, "tools/call", dict(name=name, arguments=json.loads(args)))
    for item in result["content"]:
        if item["type"] == "image":
            with tempfile.NamedTemporaryFile(dir=STORE.parent, suffix=".png", delete=False) as f:
                f.write(base64.b64decode(item["data"], validate=True))
                print(f.name)
        else:
            print(item.get("text", ""))
    if result.get("isError"):
        raise SystemExit(1)
    if name == "deck_stop":
        STORE.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("connect").add_argument("url")
    commands.add_parser("status")
    commands.add_parser("forget")
    tool = commands.add_parser("call")
    tool.add_argument("name")
    tool.add_argument("args", nargs="?", default="{}")
    opts = parser.parse_args()
    if opts.cmd == "connect":
        connect(endpoint(opts.url))
    elif opts.cmd == "forget":
        STORE.unlink(missing_ok=True)
        print("已清除本机记录。可在 Deck 上立即撤销。")
    elif opts.cmd == "status":
        status(load())
    else:
        call(load(), opts.name, opts.args)


def connect(base):
    import hashlib
    import secrets
    from http.server import BaseHTTPRequestHandler, HTTPServer

    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    code = None

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            nonlocal code
            url = parse.urlsplit(self.path)
            if self.headers.get("Host") != host:
                return self.send_error(403)
            if url.path == "/start":
                self.send_response(302)
                self.send_header("Location", authorize)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            q = parse.parse_qs(url.query)
            if (url.path != "/callback" or q.get("state") != [state]
                    or q.get("iss") != [base] or len(q.get("code", [])) != 1):
                return self.send_error(400)
            code = q["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write("已收到回调，请返回聊天查看连接结果。".encode())

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        host = "127.0.0.1:%d" % server.server_port
        link = "http://" + host + "/start"
        callback = "http://" + host + "/callback"
        reg = post(base+"/register", json.dumps({"redirect_uris": [callback]}).encode(),
                   {"Content-Type": "application/json"})
        common = dict(client_id=reg["client_id"], redirect_uri=callback, resource=base+"/mcp")
        authorize = base + "/authorize?" + parse.urlencode(dict(
            **common, response_type="code", code_challenge_method="S256",
            code_challenge=challenge, state=state))
        deadline = time.time()+240
        save(dict(base=base, link=link, expires=deadline))
        print("OAuth 客户端已启动，仅在当前云端浏览器打开", link, flush=True)
        server.timeout = 1
        while not code and time.time() < deadline:
            server.handle_request()
        if not code:
            raise SystemExit("等待回调超时，请重新连接。")
    grant = post(base+"/token", dict(**common, grant_type="authorization_code",
                                      code=code, code_verifier=verifier))
    connected(base, grant)


if __name__ == "__main__":
    try:
        main()
    except error.HTTPError as exc:
        raise SystemExit("HTTP %s，请检查 Deck 的会话状态。" % exc.code)
    except (OSError, ValueError, KeyError):
        raise SystemExit("无法连接或返回格式错误，请检查 Funnel 和网络。")
