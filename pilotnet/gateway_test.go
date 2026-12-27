package main

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

type localTransport func(*http.Request) (*http.Response, error)

func (f localTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestOAuth(t *testing.T) {
	g := newGateway("https://deck.test", config{Port: 49211, Key: "secret", Pin: "12345678", Mode: "read"}, time.Now().Add(time.Minute))
	request := func(method, path, body, token string, want int) *httptest.ResponseRecorder {
		r := httptest.NewRequest(method, g.base+path, strings.NewReader(body))
		r.Header.Set("Origin", g.base)
		r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		if path == "/mcp" {
			r.Header.Set("Authorization", "Bearer "+token)
			r.Header.Set("Content-Type", "application/json")
		}
		w := httptest.NewRecorder()
		g.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("%s got %d want %d", path, w.Code, want)
		}
		return w
	}
	request("GET", "/api/files/list", "", "", 404)
	request("POST", "/mcp", "{}", "", 401)
	request("GET", "/.well-known/oauth-protected-resource/mcp", "", "", 200)
	request("GET", "/.well-known/oauth-authorization-server", "", "", 200)
	request("POST", "/register", `{"redirect_uris":["https://untrusted.example/"]}`, "", 400)
	resp := request("POST", "/register", `{"redirect_uris":["http://127.0.0.1:4567/callback"]}`, "", 201)
	var c client
	if json.Unmarshal(resp.Body.Bytes(), &c) != nil || c.ID == "" {
		t.Fatal("registration")
	}
	v := nonce()
	sum := sha256.Sum256([]byte(v))
	p := url.Values{"client_id": {c.ID}, "redirect_uri": {c.Redirects[0]}, "response_type": {"code"}, "code_challenge_method": {"S256"}, "code_challenge": {base64.RawURLEncoding.EncodeToString(sum[:])}, "state": {"xyz"}, "resource": {g.base + "/mcp"}}
	auth := "/authorize?" + p.Encode()
	request("GET", auth, "", "", 200)
	request("POST", auth, "pin=00000000", "", 403)
	consent := request("POST", auth, "pin=12345678", "", 303)
	loc, err := url.Parse(consent.Header().Get("Location"))
	if err != nil || loc.Query().Get("state") != "xyz" {
		t.Fatal("redirect")
	}
	f := url.Values{"client_id": {c.ID}, "redirect_uri": {c.Redirects[0]}, "grant_type": {"authorization_code"}, "code": {loc.Query().Get("code")}, "code_verifier": {nonce()}}
	request("POST", "/token", f.Encode(), "", 400)
	f.Set("code_verifier", v)
	result := request("POST", "/token", f.Encode(), "", 200)
	var a struct {
		Token string `json:"access_token"`
	}
	if json.Unmarshal(result.Body.Bytes(), &a) != nil || a.Token == "" {
		t.Fatal("token")
	}
	request("POST", "/token", f.Encode(), "", 400)
	request("POST", "/mcp", "{}", "secret", 401)
	g.local.Transport = localTransport(func(r *http.Request) (*http.Response, error) {
		if r.URL.String() != "http://127.0.0.1:49211/mcp" || r.Header.Get("Authorization") != "Bearer secret" {
			t.Fatal("unexpected upstream")
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader("{}"))}, nil
	})
	request("POST", "/mcp", "{}", a.Token, 200)
	g.expires = time.Now().Add(-time.Second)
	request("POST", "/mcp", "{}", a.Token, 403)
}
