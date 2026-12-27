package main

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"html/template"
	"io"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"sync"
	"time"
)

type client struct {
	Name      string   `json:"client_name,omitempty"`
	Grants    []string `json:"grant_types,omitempty"`
	Redirects []string `json:"redirect_uris"`
	ID        string   `json:"client_id"`
	Auth      string   `json:"token_endpoint_auth_method"`
}
type grant struct {
	id, redirect, challenge, code string
	until                         time.Time
}
type gateway struct {
	base    string
	cfg     config
	expires time.Time
	mu      sync.Mutex
	devices map[string]*device
	clients map[string]client
	grant   grant
	tries   int
	token   string
	local   *http.Client
}

func newGateway(base string, c config, deadline time.Time) *gateway {
	return &gateway{base: base, cfg: c, expires: deadline, clients: make(map[string]client),
		local: &http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{MaxConnsPerHost: 4}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}}
}
func nonce() string {
	var b [32]byte
	rand.Read(b[:])
	return base64.RawURLEncoding.EncodeToString(b[:])
}
func equal(a, b string) bool { return b != "" && subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1 }
func output(w http.ResponseWriter, status int, data any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(data)
}
func fail(w http.ResponseWriter) { output(w, 400, map[string]string{"error": "invalid_request"}) }
func callback(s string) bool {
	u, err := url.Parse(s)
	if err != nil || u.User != nil || u.Fragment != "" || u.RawQuery != "" || u.Opaque != "" || u.RawPath != "" {
		return false
	}
	if u.Scheme == "http" && u.Port() != "" {
		return net.ParseIP(u.Hostname()).IsLoopback() && (u.Path == "/callback" || u.Path == "/oauth/callback" || u.Path == "/")
	}
	return s == "https://chatgpt.com/connector_platform_oauth_redirect" || s == "https://claude.ai/api/mcp/auth_callback" || s == "https://claude.ai/api/mcp/auth_callback/"
}

var verifier = regexp.MustCompile("^[a-zA-Z0-9._~-]{43,128}$")
var challenge = regexp.MustCompile("^[a-zA-Z0-9_-]{43}$")
var consent = template.Must(template.New("consent").Parse(`<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>DeckPilot</title><style>body{font:18px/1.6 system-ui;margin:8vh auto;padding:20px;max-width:440px;background:#102030;color:white;overflow-wrap:anywhere}input,button{font:inherit;padding:12px;border:0;border-radius:8px;margin:8px 0;width:100%;box-sizing:border-box}button{background:#82dece}</style><h1>DeckPilot</h1><p>授权给 {{.Redirect}}<p>允许读取状态、界面文字和完整屏幕{{if .Control}}，并可导航、按键、修改控制器设置{{end}}。仅在你发起的连接中输入 Deck 面板的远程配对码。请核对域名和回调地址。</p><form method=post><input name=pin autocomplete=off type=password inputmode=numeric maxlength=8 placeholder="8 位远程配对码" required><button>同意本次连接</button></form>`))

func (g *gateway) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
	w.Header().Set("Referrer-Policy", "same-origin")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	if "https://"+r.Host != g.base || (!g.expires.IsZero() && time.Now().After(g.expires)) || (r.Header.Get("Origin") != "" && r.Header.Get("Origin") != g.base) {
		http.Error(w, "Forbidden", 403)
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 16384)
	if r.URL.Path == "/mcp" {
		g.mcp(w, r)
		return
	}
	if r.Method == "GET" {
		switch r.URL.Path {
		case "/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource":
			output(w, 200, map[string]any{"resource": g.base + "/mcp", "authorization_servers": []string{g.base}, "bearer_methods_supported": []string{"header"}})
			return
		case "/.well-known/oauth-authorization-server", "/.well-known/oauth-authorization-server/mcp":
			output(w, 200, map[string]any{"issuer": g.base, "authorization_endpoint": g.base + "/authorize", "registration_endpoint": g.base + "/oauth/register", "token_endpoint": g.base + "/oauth/token", "device_authorization_endpoint": g.base + "/oauth/device", "scopes_supported": strings.Fields(g.scope()), "response_types_supported": []string{"code"}, "grant_types_supported": []string{"authorization_code", deviceGrant}, "token_endpoint_auth_methods_supported": []string{"none"}, "code_challenge_methods_supported": []string{"S256"}})
			return
		}
	}
	if r.URL.Path == "/oauth/token" {
		if r.ParseForm() != nil {
			fail(w)
			return
		}
		if r.PostForm.Get("grant_type") == "authorization_code" {
			r.URL.Path = "/token"
		}
	}
	if r.URL.Path == "/oauth/register" {
		r.URL.Path = "/register"
	}
	if strings.HasPrefix(r.URL.Path, "/oauth/") {
		g.deviceHTTP(w, r)
		return
	}
	var c client
	if r.URL.Path == "/register" && r.Method == "POST" {
		if json.NewDecoder(r.Body).Decode(&c) != nil || len(c.Redirects) > 8 || len(c.Name) > 80 {
			fail(w)
			return
		}
		if len(c.Redirects) == 0 {
			if len(c.Grants) == 0 || c.Grants[0] != deviceGrant || c.Auth != "none" || c.Name == "" {
				fail(w)
				return
			}
			c.Grants = []string{deviceGrant}
		} else {
			c.Grants = nil
		}
		for _, s := range c.Redirects {
			if !callback(s) {
				fail(w)
				return
			}
		}
		c.ID = nonce()
		c.Auth = "none"
		g.mu.Lock()
		defer g.mu.Unlock()
		if len(g.clients) >= 64 {
			http.Error(w, "limit", 429)
			return
		}
		g.clients[c.ID] = c
		output(w, 201, c)
		return
	}
	if r.URL.Path != "/authorize" && r.URL.Path != "/token" {
		http.NotFound(w, r)
		return
	}
	if r.ParseForm() != nil {
		fail(w)
		return
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	if r.URL.Path == "/authorize" {
		q := r.URL.Query()
		id, redirect, ch := q.Get("client_id"), q.Get("redirect_uri"), q.Get("code_challenge")
		registered := false
		for _, s := range g.clients[id].Redirects {
			if s == redirect {
				registered = true
			}
		}
		if !registered || q.Get("response_type") != "code" || q.Get("code_challenge_method") != "S256" || !challenge.MatchString(ch) || !g.resource(q) || g.cfg.Pin == "" {
			fail(w)
			return
		}
		if r.Method == "GET" {
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			consent.Execute(w, struct {
				Redirect string
				Control  bool
			}{redirect, g.cfg.Mode == "control"})
			return
		}
		if r.Method != "POST" || r.Header.Get("Origin") != g.base || g.tries >= 5 {
			http.Error(w, "Denied. Restart on Deck.", 403)
			return
		}
		g.tries++
		if !equal(r.PostForm.Get("pin"), g.cfg.Pin) {
			http.Error(w, "Invalid PIN", 403)
			return
		}
		g.cfg.Pin = ""
		g.grant = grant{id, redirect, ch, nonce(), time.Now().Add(time.Minute)}
		values := url.Values{"code": {g.grant.code}, "state": {q.Get("state")}, "iss": {g.base}}
		http.Redirect(w, r, redirect+"?"+values.Encode(), 303)
		return
	}
	f := r.PostForm
	v := f.Get("code_verifier")
	hash := sha256.Sum256([]byte(v))
	a := g.grant
	if r.Method != "POST" || !g.resource(f) || f.Get("grant_type") != "authorization_code" || !equal(f.Get("code"), a.code) || time.Now().After(a.until) || f.Get("client_id") != a.id || f.Get("redirect_uri") != a.redirect || !verifier.MatchString(v) || !equal(base64.RawURLEncoding.EncodeToString(hash[:]), a.challenge) {
		output(w, 400, map[string]string{"error": "invalid_grant"})
		return
	}
	g.grant = grant{}
	g.token = nonce()
	event("paired", "ok")
	g.returnToken(w)
}
func (g *gateway) resource(q url.Values) bool {
	return len(q["resource"]) == 0 || len(q["resource"]) == 1 && q.Get("resource") == g.base+"/mcp"
}
func (g *gateway) mcp(w http.ResponseWriter, r *http.Request) {
	g.mu.Lock()
	ok := g.token != "" && equal(r.Header.Get("Authorization"), "Bearer "+g.token)
	g.mu.Unlock()
	if !ok {
		w.Header().Set("WWW-Authenticate", fmt.Sprintf(`Bearer resource_metadata="%s/.well-known/oauth-protected-resource/mcp"`, g.base))
		http.Error(w, "Unauthorized", 401)
		return
	}
	if r.Method != "POST" {
		w.Header().Set("Allow", "POST")
		http.Error(w, "Method", 405)
		return
	}
	if !strings.HasPrefix(r.Header.Get("Content-Type"), "application/json") {
		fail(w)
		return
	}
	body, err := io.ReadAll(r.Body)
	if err != nil {
		fail(w)
		return
	}
	req, err := http.NewRequestWithContext(r.Context(), "POST", fmt.Sprintf("http://127.0.0.1:%d/mcp", g.cfg.Port), bytes.NewReader(body))
	if err != nil {
		fail(w)
		return
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+g.cfg.Key)
	res, err := g.local.Do(req)
	if err != nil {
		http.Error(w, "Unavailable", 503)
		return
	}
	defer res.Body.Close()
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(res.StatusCode)
	io.Copy(w, res.Body)
}

// A zero deadline follows the lifetime of the Decky session and its parent pipe.
func (g *gateway) returnToken(w http.ResponseWriter) {
	data := map[string]any{"access_token": g.token, "token_type": "Bearer", "scope": g.scope()}
	if !g.expires.IsZero() {
		data["expires_in"] = int(time.Until(g.expires).Seconds())
	}
	output(w, 200, data)
}
