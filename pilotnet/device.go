package main

import (
	"html/template"
	"net/http"
	"time"
)

// The browser only knows the public request ID. The polling secret stays
// with the requesting client. Both grant paths consume the same session PIN.
type device struct {
	client   string
	denied   bool
	next     time.Time
	interval time.Duration
	secret   string
	until    time.Time
	approved bool
}

const deviceGrant = "urn:ietf:params:oauth:grant-type:device_code"

func (g *gateway) scope() string {
	if g.cfg.Mode == "control" {
		return "deck:read deck:control"
	}
	return "deck:read"
}

var pairPage = template.Must(template.New("pair").Parse(`<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>DeckPilot 配对</title>
<style>body{font:18px/1.6 system-ui;background:#0e1925;color:white;max-width:420px;margin:8vh auto;padding:22px}input,button{display:block;width:100%;box-sizing:border-box;font:inherit;border-radius:10px;border:0;padding:12px;margin:16px 0}button{background:#84e2cf}b{color:#84e2cf}</style>
<h1>DeckPilot</h1>{{if .Denied}}已拒绝授权。{{else if .Done}}<p>授权完成。可关闭此页，收起 Deck 快速菜单并返回聊天。</p>{{else}}
<b>客户端 · {{.Name}}（自报）</b><p>请求码 <strong>{{.Request}}</strong><br>权限 · {{if .Control}}控制{{else}}只读{{end}}<br>{{if .Remaining}}剩余 {{.Remaining}} 秒{{else}}持续至手动撤销或服务退出{{end}}</p><p>请核对聊天中的请求码。请求码无需输入。</p><p>仅在自己发起连接并核对 Deck 域名后继续。允许此请求读取完整画面、状态、界面文字和手柄布局{{if .Control}}，并允许按键、点击和发起布局修改{{end}}。可在 Deck 随时撤销。</p>
{{if .Invalid}}<p>配对码不正确，请重新核对。</p>{{end}}
<form method="post"><label>Deck 面板的 8 位远程配对码<input name="pin" type="password" inputmode="numeric" autocomplete="off" pattern="[0-9]{8}" maxlength="8" required></label><button>同意本次连接</button><button name="deny" value="yes" formnovalidate>拒绝</button></form>{{end}}</html>`))

func (g *gateway) deviceHTTP(w http.ResponseWriter, r *http.Request) {
	if r.Method == "POST" && r.ParseForm() != nil {
		fail(w)
		return
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	now := time.Now()
	for id, d := range g.devices {
		if !d.until.IsZero() && !now.Before(d.until) {
			delete(g.devices, id)
		}
	}
	oauthErr := func(reason string) { output(w, 400, map[string]string{"error": reason}) }
	if !g.expires.IsZero() && !now.Before(g.expires) || g.token != "" {
		if r.URL.Path == "/oauth/token" {
			oauthErr("expired_token")
			return
		}
		http.Error(w, "Session closed", 410)
		return
	}
	available := g.cfg.Pin != "" && g.tries < 5
	switch r.URL.Path {
	case "/oauth/device":
		cid := r.PostForm.Get("client_id")
		if len(g.clients[cid].Grants) == 0 {
			oauthErr("invalid_client")
			return
		}
		if r.PostForm.Get("scope") != g.scope() {
			oauthErr("invalid_scope")
			return
		}
		if !available || r.Method != "POST" || r.Header.Get("Origin") != "" {
			fail(w)
			return
		}
		if g.devices == nil {
			g.devices = make(map[string]*device)
		}
		if len(g.devices) >= 64 {
			http.Error(w, "Busy", 429)
			return
		}
		raw := nonce()
		id := raw[:4] + "-" + raw[4:8] + "-" + raw[8:12]
		d := &device{client: cid, interval: 5 * time.Second, secret: nonce(), until: g.expires}
		g.devices[id] = d
		// RFC 8628 requires a numeric lifetime for the device code. Give
		// generic clients a compatible hint; server lifetime follows the session.
		ttl := 2147483647
		if !g.expires.IsZero() {
			ttl = int(time.Until(g.expires).Seconds())
		}
		output(w, 200, map[string]any{"until_revoked": g.expires.IsZero(), "interval": 5, "user_code": id, "verification_uri": g.base + "/oauth/verify", "verification_uri_complete": g.base + "/oauth/verify?user_code=" + id, "device_code": d.secret, "expires_in": ttl, "mode": g.cfg.Mode})
	case "/oauth/verify":
		id := r.URL.Query().Get("user_code")
		if id == "" && r.Method == "GET" {
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			w.Write([]byte(`<form><label>请求码<input name=user_code required></label><button>继续</button></form>`))
			return
		}
		d := g.devices[id]
		if !available || d == nil || d.denied {
			http.Error(w, "请求已过期或已锁定，请重新连接", 410)
			return
		}
		page := struct {
			Name                   string
			Denied                 bool
			Request                string
			Remaining              int
			Control, Invalid, Done bool
		}{Name: g.clients[d.client].Name, Request: id, Control: g.cfg.Mode == "control"}
		if !d.until.IsZero() {
			page.Remaining = int(time.Until(d.until).Seconds())
		}
		if r.Method == "POST" && r.Header.Get("Origin") == g.base {
			if r.PostForm.Get("deny") == "yes" {
				d.denied = true
				page.Denied = true
			} else {
				g.tries++
				if equal(r.PostForm.Get("pin"), g.cfg.Pin) {
					g.cfg.Pin = ""
					d.approved = true
					g.devices = map[string]*device{id: d}
					page.Done = true
				} else {
					page.Invalid = true
				}
			}
		} else if r.Method != "GET" {
			fail(w)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		pairPage.Execute(w, page)
	case "/oauth/token":
		f := r.PostForm
		if r.Method != "POST" || f.Get("grant_type") != deviceGrant {
			oauthErr("unsupported_grant_type")
			return
		}
		var d *device
		for _, v := range g.devices {
			if equal(f.Get("device_code"), v.secret) && f.Get("client_id") == v.client {
				d = v
				break
			}
		}
		if d == nil {
			oauthErr("expired_token")
			return
		}
		if d.denied || (!available && !d.approved) {
			oauthErr("access_denied")
			return
		}
		if now.Before(d.next) {
			d.interval += 5 * time.Second
			d.next = now.Add(d.interval)
			oauthErr("slow_down")
			return
		}
		d.next = now.Add(d.interval)
		if !d.approved {
			oauthErr("authorization_pending")
			return
		}
		g.devices = nil
		g.token = nonce()
		event("paired", "ok")
		g.returnToken(w)
	default:
		http.NotFound(w, r)
	}
}
