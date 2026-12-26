package main

import (
	"encoding/json"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

func TestDevice(t *testing.T) {
	g := newGateway("https://deck.test", config{Pin: "12345678", Mode: "read"}, time.Time{})
	post := func(path, body, origin string, want int) string {
		t.Helper()
		r := httptest.NewRequest("POST", g.base+path, strings.NewReader(body))
		r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		r.Header.Set("Origin", origin)
		w := httptest.NewRecorder()
		g.ServeHTTP(w, r)
		if strings.HasPrefix(path, "/oauth/verify") && w.Header().Get("Referrer-Policy") != "same-origin" {
			t.Fatal("preserve Origin on browser POST")
		}
		if w.Code != want {
			t.Fatalf("%s status %d", path, w.Code)
		}
		return w.Body.String()
	}
	var c client
	json.Unmarshal([]byte(post("/oauth/register", `{"client_name":"Codex Cloud","grant_types":["`+deviceGrant+`","refresh_token"],"token_endpoint_auth_method":"none"}`, "", 201)), &c)
	start := func() (string, string, string) {
		var v map[string]any
		json.Unmarshal([]byte(post("/oauth/device", "client_id="+c.ID+"&scope=deck:read", "", 200)), &v)
		u, _ := url.Parse(v["verification_uri_complete"].(string))
		return u.RequestURI(), "client_id=" + c.ID + "&grant_type=" + deviceGrant + "&device_code=" + v["device_code"].(string), v["user_code"].(string)
	}
	check := func(body, reason string) {
		t.Helper()
		if !strings.Contains(post("/oauth/token", body, "", 400), reason) {
			t.Fatal(reason)
		}
	}
	path, poll, _ := start()
	post(path, "deny=yes", g.base, 200)
	check(poll, "access_denied")
	path, poll, id := start()
	check(poll, "authorization_pending")
	check(poll, "slow_down")
	post(path, "pin=12345678", "https://example.com", 403)
	post(path, "pin=12345678", "", 400)
	post(path, "pin=12345670", g.base, 200)
	post(path, "pin=12345678", g.base, 200)
	check(poll+"x", "expired_token")
	g.devices[id].next = time.Time{}
	token := post("/oauth/token", poll, "", 200)
	if strings.Contains(token, "expires_in") || !strings.Contains(token, "access_token") {
		t.Fatal("token")
	}
	check(poll, "expired_token")
}
