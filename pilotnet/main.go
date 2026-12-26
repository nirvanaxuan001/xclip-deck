// DeckPilot's optional tsnet endpoint. No generic proxy, local API or shell.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"tailscale.com/tsnet"
)

type config struct {
	Key, Pin, Mode string
	Public         bool
	Seconds        int
}

func event(kind, value string) {
	data, _ := json.Marshal(map[string]string{"kind": kind, "value": value})
	fmt.Println(string(data))
}
func main() {
	log.SetOutput(io.Discard)
	reader := bufio.NewReader(os.Stdin)
	line, err := reader.ReadBytes('\n')
	var c config
	if err != nil || json.Unmarshal(line, &c) != nil || len(c.Key) != 32 || len(c.Pin) != 8 || c.Seconds < 1 || c.Seconds > 600 || (c.Mode != "control" && c.Mode != "read") {
		return
	}
	parent, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	ctx, cancel := context.WithTimeout(parent, time.Duration(c.Seconds)*time.Second)
	defer cancel()
	go func() { io.Copy(io.Discard, reader); cancel() }()
	s := &tsnet.Server{Hostname: "xclip-deck", Dir: os.Getenv("PILOT_STATE"), UserLogf: func(string, ...any) {}, Logf: func(string, ...any) {}}
	if s.Start() != nil {
		event("error", "tsnet")
		return
	}
	defer s.Close()
	lc, err := s.LocalClient()
	if err != nil {
		event("error", "client")
		return
	}
	go func() {
		last := ""
		for ctx.Err() == nil {
			st, e := lc.StatusWithoutPeers(ctx)
			if e == nil && st.AuthURL != "" && st.AuthURL != last && strings.HasPrefix(st.AuthURL, "https://login.tailscale.com/") {
				last = st.AuthURL
				event("login", last)
			}
			if e == nil && st.BackendState == "Running" {
				return
			}
			select {
			case <-ctx.Done():
				return
			case <-time.After(time.Second):
			}
		}
	}()
	if _, err = s.Up(ctx); err != nil {
		event("error", "login")
		return
	}
	domains := s.CertDomains()
	if len(domains) == 0 {
		event("error", "https")
		return
	}
	var l net.Listener
	if c.Public {
		l, err = s.ListenFunnel("tcp", ":443")
	} else {
		l, err = s.ListenTLS("tcp", ":443")
	}
	if err != nil {
		event("error", "listen")
		return
	}
	defer l.Close()
	host := strings.TrimSuffix(domains[0], ".")
	deadline, _ := ctx.Deadline()
	gateway := newGateway("https://"+host, c, deadline)
	server := &http.Server{Handler: gateway, ReadTimeout: 12 * time.Second, WriteTimeout: 20 * time.Second, IdleTimeout: 20 * time.Second, MaxHeaderBytes: 16384}
	go func() { <-ctx.Done(); server.Close() }()
	event("ready", gateway.base+"/mcp")
	if err := server.Serve(l); err != nil && ctx.Err() == nil {
		event("error", "serve")
	}
}
