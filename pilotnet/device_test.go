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
	g := newGateway("https://deck.test", config{Pin: "12345678", Mode: "read"}, time.Now().Add(time.Minute))
	post := func(path, body, origin string, want int) string {
		t.Helper()
		r := httptest.NewRequest("POST", g.base+path, strings.NewReader(body))
		r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		r.Header.Set("Origin", origin)
		w := httptest.NewRecorder()
		g.ServeHTTP(w, r)
		if strings.HasPrefix(path, "/device/pair") && w.Header().Get("Referrer-Policy") != "same-origin" {
			t.Fatal("preserve Origin on browser POST")
		}
		if w.Code != want {
			t.Fatalf("%s status %d", path, w.Code)
		}
		return w.Body.String()
	}
	var v struct {
		URL    string `json:"verification_uri_complete"`
		Secret string `json:"device_code"`
	}
	if json.Unmarshal([]byte(post("/device/start", "client_name=Codex+Cloud", "", 200)), &v) != nil {
		t.Fatal("start")
	}
	u, _ := url.Parse(v.URL)
	path := u.RequestURI()
	poll := u.RawQuery + "&device_code=" + v.Secret
	post("/device/poll", poll, "", 202)
	post(path, "pin=12345678", "https://example.com", 403)
	post(path, "pin=12345678", "", 400)
	post(path, "pin=12345670", g.base, 200)
	post("/device/poll", poll, "", 202)
	post(path, "pin=12345678", g.base, 200)
	post("/device/poll", poll+"x", "", 410)
	if !strings.Contains(post("/device/poll", poll, "", 200), "access_token") {
		t.Fatal("token")
	}
	post("/device/poll", poll, "", 410)
	post("/device/start", "client_name=Codex+Cloud", "", 410)
}
