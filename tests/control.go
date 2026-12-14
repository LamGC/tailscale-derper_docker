// Test-only, in-memory tailnet. Each process owns two independent DERP clients.
package main

import (
	"fmt"
	"log"
	"net/http"
	"net/netip"
	"os"
	"time"

	"tailscale.com/derp"
	"tailscale.com/derp/derphttp"
	"tailscale.com/net/netmon"
	"tailscale.com/tailcfg"
	"tailscale.com/tstest/integration/testcontrol"
	"tailscale.com/types/key"
	"tailscale.com/types/logger"
)

func main() {
	s := &testcontrol.Server{
		ExplicitBaseURL: "http://" + os.Args[1],
		RequireAuthKey:  os.Getenv("TEST_KEY"),
		DERPMap: &tailcfg.DERPMap{Regions: map[tailcfg.DERPRegionID]*tailcfg.DERPRegion{
			1: {RegionID: 1, RegionCode: "lab", Nodes: []*tailcfg.DERPNode{
				{Name: "1a", RegionID: 1, HostName: os.Args[2], InsecureForTests: true},
			}},
		}},
	}
	s.RequireAuth = s.RequireAuthKey == ""
	s.AddFakeNode() // Initialize the server's peer map.
	clients := [2]key.NodePrivate{key.NewNode(), key.NewNode()}
	for i, k := range clients {
		addr := netip.MustParsePrefix(fmt.Sprintf("100.100.1.%d/32", i+1))
		s.UpdateNode(&tailcfg.Node{
			ID: tailcfg.NodeID(100 + i), StableID: tailcfg.StableNodeID(fmt.Sprintf("peer%d", i)),
			User: 1, Key: k.Public(), Machine: key.NewMachine().Public(), DiscoKey: key.NewDisco().Public(),
			MachineAuthorized: true, Addresses: []netip.Prefix{addr}, AllowedIPs: []netip.Prefix{addr},
		})
	}
	http.Handle("/", s)
	http.HandleFunc("/auth/", func(w http.ResponseWriter, r *http.Request) {
		if !s.CompleteAuth(r.URL.Path) {
			http.Error(w, "unknown login", http.StatusBadRequest)
		}
	})
	http.HandleFunc("/relay/{server}", func(w http.ResponseWriter, r *http.Request) {
		if err := relay(r.PathValue("server"), clients); err != nil {
			http.Error(w, err.Error(), http.StatusBadGateway)
			log.Print(err)
			return
		}
		fmt.Fprintln(w, "relayed")
	})
	log.Fatal(http.ListenAndServe(":80", nil))
}

// Send a real DERP packet between two keys known only to this control server.
func relay(server string, keys [2]key.NodePrivate) error {
	var clients [2]*derphttp.Client
	for i, k := range keys {
		c, err := derphttp.NewClient(k, "https://"+server+"/derp", logger.Discard, netmon.NewStatic())
		if err != nil {
			return err
		}
		defer c.Close()
		defer time.AfterFunc(5*time.Second, func() { c.Close() }).Stop()
		msg, err := c.Recv()
		if err != nil {
			return err
		}
		if _, ok := msg.(derp.ServerInfoMessage); !ok {
			return fmt.Errorf("unexpected handshake: %T", msg)
		}
		clients[i] = c
	}
	if err := clients[0].Send(keys[1].Public(), []byte("hello")); err != nil {
		return err
	}
	msg, err := clients[1].Recv()
	if err != nil {
		return err
	}
	packet, ok := msg.(derp.ReceivedPacket)
	if !ok || packet.Source != keys[0].Public() || string(packet.Data) != "hello" {
		return fmt.Errorf("unexpected packet: %T", msg)
	}
	return nil
}
