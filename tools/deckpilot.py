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
    if state["expires"] is not None and time.time() >= state["expires"]:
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


def connected(base, grant, client_id):
    s = dict(base=base, client_id=client_id, token=grant["access_token"], expires=time.time()+grant["expires_in"] if "expires_in" in grant else None)
    rpc(s, "initialize", dict(protocolVersion="2025-03-26", capabilities={},
                              clientInfo=dict(name="DeckPilot Cloud", version="1")))
    rpc(s, "notifications/initialized", {}, None)
    save(s)
    status(s)


def status(s):
    lifetime = "持续至撤销或服务退出" if s["expires"] is None else f"剩余约 {max(0,int(s['expires']-time.time()))} 秒"
    if "link" in s:
        print("等待配对 · Codex Cloud", s["mode"], "请求码", s["request"], s["link"], lifetime)
        return
    names = [t["name"] for t in rpc(s, "tools/list", {})["tools"]]
    print(s["base"], "已连接", "控制" if "deck_press" in names else "只读",
          lifetime, *names)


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
    commands.add_parser("resume")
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
    elif opts.cmd == "resume":
        s = load()
        wait(s) if "link" in s else status(s)
    elif opts.cmd == "status":
        status(load())
    else:
        call(load(), opts.name, opts.args)


DEVICE = "urn:ietf:params:oauth:grant-type:device_code"


def connect(base):
    with http.open(base+"/.well-known/oauth-authorization-server", timeout=15) as response:
        meta = json.load(response)
    for key, path in (("issuer", ""), ("registration_endpoint", "/oauth/register"),
                      ("device_authorization_endpoint", "/oauth/device"), ("token_endpoint", "/oauth/token")):
        if meta.get(key) != base + path:
            raise SystemExit("设备未提供预期的 OAuth 设备授权接口，请核对版本。")
    scope = " ".join(meta["scopes_supported"])
    if scope not in ("deck:read", "deck:read deck:control"):
        raise SystemExit("不支持的权限")
    reg = post(meta["registration_endpoint"], json.dumps(dict(
        client_name="Codex Cloud", grant_types=[DEVICE, "refresh_token"],
        token_endpoint_auth_method="none")).encode(), {"Content-Type":"application/json"})
    cid = reg["client_id"]
    data = post(meta["device_authorization_endpoint"], dict(client_id=cid, scope=scope))
    link, code = data["verification_uri_complete"], data["user_code"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{14}", code) or link != base+"/oauth/verify?user_code="+code:
        raise SystemExit("配对地址无效")
    save(dict(base=base, link=link, code=data["device_code"], client_id=cid,
              interval=max(5, data.get("interval",5)), request=code, mode=scope,
              expires=None if data.get("until_revoked") else time.time()+data["expires_in"]))
    status(load())
    wait(load())


def wait(s):
    while s["expires"] is None or time.time()+s["interval"] < s["expires"]:
        time.sleep(s["interval"])
        try:
            grant = post(s["base"]+"/oauth/token", dict(
                client_id=s["client_id"], grant_type=DEVICE, device_code=s["code"]))
        except error.HTTPError as exc:
            if exc.code != 400:
                raise
            grant = json.load(exc)
        reason = grant.get("error")
        if reason == "authorization_pending":
            continue
        if reason == "slow_down":
            s["interval"] += 5
            save(s)
            continue
        if reason in ("expired_token", "access_denied"):
            STORE.unlink(missing_ok=True)
            raise SystemExit("授权被拒绝或已过期")
        if reason or not grant.get("access_token"):
            raise SystemExit("授权失败")
        connected(s["base"], grant, s["client_id"])
        return
    STORE.unlink(missing_ok=True)
    raise SystemExit("配对超时，请重新发起。")


if __name__ == "__main__":
    try:
        main()
    except error.HTTPError as exc:
        raise SystemExit("HTTP %s，请检查 Deck 的会话状态及插件版本。" % exc.code)
    except (OSError, ValueError, KeyError):
        raise SystemExit("无法连接或返回格式错误，请检查 Funnel 和网络。")
