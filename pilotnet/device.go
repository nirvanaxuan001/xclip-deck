package main

import (
	"html/template"
	"net/http"
	"time"
)

// The browser only knows the public request ID. The polling secret stays
// with the requesting client. Both grant paths consume the same session PIN.
type device struct {
	secret   string
	until    time.Time
	approved bool
}

var pairPage = template.Must(template.New("pair").Parse(`<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>DeckPilot 配对</title>
<style>body{font:18px/1.6 system-ui;background:#0e1925;color:white;max-width:420px;margin:8vh auto;padding:22px}input,button{display:block;width:100%;box-sizing:border-box;font:inherit;border-radius:10px;border:0;padding:12px;margin:16px 0}button{background:#84e2cf}b{color:#84e2cf}</style>
<h1>DeckPilot</h1>{{if .Done}}<p>授权完成。可关闭此页，收起 Deck 快速菜单并返回聊天。</p>{{else}}
<b>配对确认</b><p>仅在自己发起连接并核对 Deck 域名后继续。允许此请求读取完整画面、状态、界面文字和手柄布局{{if .Control}}，并允许按键、点击和发起布局修改{{end}}。可在 Deck 随时撤销。</p>
{{if .Invalid}}<p>配对码不正确，请重新核对。</p>{{end}}
<form method="post"><label>Deck 面板的 8 位远程配对码<input name="pin" type="password" inputmode="numeric" autocomplete="off" pattern="[0-9]{8}" maxlength="8" required></label><button>同意本次连接</button></form>{{end}}</html>`))

func (g *gateway) deviceHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Referrer-Policy", "no-referrer")
	if r.Method == "POST" && r.ParseForm() != nil {
		fail(w)
		return
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	now := time.Now()
	for id, d := range g.devices {
		if !now.Before(d.until) {
			delete(g.devices, id)
		}
	}
	if !now.Before(g.expires) || g.token != "" {
		http.Error(w, "Session closed", 410)
		return
	}
	available := g.cfg.Pin != "" && g.tries < 5
	switch r.URL.Path {
	case "/device/start":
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
		id := nonce()
		d := &device{secret: nonce(), until: now.Add(3 * time.Minute)}
		g.devices[id] = d
		output(w, 200, map[string]any{"verification_uri_complete": g.base + "/device/pair?id=" + id, "device_code": d.secret, "expires_in": min(180, int(time.Until(g.expires).Seconds())), "mode": g.cfg.Mode})
	case "/device/pair":
		id := r.URL.Query().Get("id")
		d := g.devices[id]
		if !available || d == nil {
			http.Error(w, "请求已过期或已锁定，请重新连接", 410)
			return
		}
		page := struct {
			Control, Invalid, Done bool
		}{Control: g.cfg.Mode == "control"}
		if r.Method == "POST" && r.Header.Get("Origin") == g.base {
			g.tries++
			if equal(r.PostForm.Get("pin"), g.cfg.Pin) {
				g.cfg.Pin = ""
				d.approved = true
				g.devices = map[string]*device{id: d}
				page.Done = true
			} else {
				page.Invalid = true
			}
		} else if r.Method != "GET" {
			fail(w)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		pairPage.Execute(w, page)
	case "/device/poll":
		d := g.devices[r.PostForm.Get("id")]
		if r.Method != "POST" || d == nil || !equal(r.PostForm.Get("device_code"), d.secret) || (!available && !d.approved) {
			http.Error(w, "Expired", 410)
			return
		}
		if !d.approved {
			output(w, 202, map[string]string{"status": "pending"})
			return
		}
		g.devices = nil
		g.token = nonce()
		event("paired", "ok")
		output(w, 200, map[string]any{"access_token": g.token, "expires_in": int(time.Until(g.expires).Seconds())})
	default:
		http.NotFound(w, r)
	}
}
