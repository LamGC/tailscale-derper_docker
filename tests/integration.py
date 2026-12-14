"""Run from the repo root with a local Linux Docker daemon and OpenSSL."""
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
import time
import unittest
import zlib


def docker(*args, check=True, timeout=30):
    result = subprocess.run(["docker", *args], text=True, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise AssertionError(f"docker {args[0]}: {result.stdout}{result.stderr}")
    return result


def output(*args):
    return docker(*args).stdout.strip()


def eventually(test, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = test()
        if value:
            return value
        time.sleep(0.3)
    raise AssertionError(f"Timed out waiting for {test}")


def port(container, target):
    return int(output("port", container, target).split(":")[-1])


def stun(number):
    # RFC 5389 Binding request, including a fresh transaction ID.
    token = bytes.fromhex("2112a442") + os.urandom(12)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(3)
        # derper accepts Tailscale SOFTWARE and FINGERPRINT attributes only.
        request = bytes.fromhex("00010014") + token + bytes.fromhex("80220008") + b"tailnode"
        crc = zlib.crc32(request) ^ 0x5354554E
        request += bytes.fromhex("80280004") + crc.to_bytes(4, "big")
        sock.sendto(request, ("127.0.0.1", number))
        data = sock.recv(1024)
        return data[:2] == b"\x01\x01" and data[4:20] == token


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = ["build", "-q"]
        version = os.getenv("TAILSCALE_VERSION")
        if version:
            build.extend(["--build-arg", f"TAILSCALE_VERSION={version}"])
        cls.image = docker(*build, ".", timeout=1200).stdout.strip()
        cls.control_image = docker(*build, "--target", "test-control", ".", timeout=1200).stdout.strip()
        cls.net = "derp-test-" + secrets.token_hex(5)
        docker("network", "create", cls.net)
        cls.addClassCleanup(docker, "network", "rm", cls.net)
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.path = Path(temp.name)
        cls.crt = cls.path / "a.test.crt"
        subprocess.run(["openssl", "req", "-new", "-x509", "-nodes", "-days", "1",
                        "-subj", "/CN=a.test", "-addext", "subjectAltName=DNS:a.test,DNS:b.test",
                        "-keyout", cls.path / "a.test.key", "-out", cls.crt],
                       check=True, stderr=subprocess.PIPE)
        for ext in ["crt", "key"]:
            (cls.path / f"b.test.{ext}").symlink_to(f"a.test.{ext}")
        cls.manual = ["-e", "DERP_ENABLE_ACME=false", "-v", f"{cls.path}:/certs:ro"]
        cls.key = "tskey-auth-" + secrets.token_hex(10)
        (cls.path / "test.secret").write_text(cls.key + "\n")

    def start(self, name, *args):
        cid = output("run", "-d", "--network", self.net, "--network-alias", name, *args)
        self.addCleanup(docker, "rm", "-fv", cid, check=False)
        return cid

    def test_build_version(self):
        version = os.environ.get("TAILSCALE_VERSION") or output(
            "image", "inspect", "-f", '{{index .Config.Labels "org.opencontainers.image.version"}}', self.image)
        for program, flag in [("derper", "-version"), ("tailscaled", "-version"), ("tailscale", "version")]:
            actual = output("run", "--rm", "--entrypoint", program, self.image, flag)
            self.assertEqual(actual.splitlines()[0], version.removeprefix("v"))

    def healthy(self, cid):
        def check():
            state = json.loads(output("inspect", "-f", "{{json .State}}", cid))
            if not state["Running"]:
                self.fail(docker("logs", "--tail", "12", cid).stderr)
            return state["Health"]["Status"] == "healthy"
        eventually(check)

    def rejected(self, message, *args):
        result = docker("run", "--rm", "--network", "none", *args, self.image, check=False, timeout=15)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(message, result.stderr)

    def test_bad_config(self):
        for setting in ["DERP_DOMAIN=", "DERP_DOMAIN=x -dev", "DERP_DOMAIN=foo..test",
                        "DERP_HTTP_PORT=abc", "DERP_HTTP_PORT=0", "DERP_HTTP_PORT=443",
                        "DERP_STUN_PORT=65536", "DERP_HTTPS_PORT=8443",
                        "DERP_ENABLE_VERIFY_CLIENTS=yes", "DERP_ENABLE_ACME=0",
                        "DERP_VERIFY_MODE=unknown", "DERP_DOMAIN=127.0.0.1"]:
            with self.subTest(setting=setting):
                self.rejected("derper:", "-e", "DERP_DOMAIN=a.test", "-e", setting)
        self.rejected("Conflicting", "-e", "DERP_ENABLE_VERIFY_CLIENTS=false",
                      "-e", "DERP_ENABLE_VERIFY_CLIENT=true")
        self.rejected("a.test.crt", "-e", "DERP_DOMAIN=a.test", "-e", "DERP_ENABLE_ACME=false")
        self.rejected("socket mount", "-e", "DERP_DOMAIN=a.test", "-e", "DERP_VERIFY_MODE=external")
        self.rejected("socket mount", "-e", "DERP_DOMAIN=a.test",
                      "-v", f"{self.crt}:/var/run/tailscale/tailscaled.sock:ro")

    def probe(self, hostname, number):
        context = ssl.create_default_context(cafile=self.crt)
        with socket.create_connection(("127.0.0.1", number), timeout=3) as sock:
            with context.wrap_socket(sock, server_hostname=hostname) as conn:
                conn.sendall(f"GET /derp/probe HTTP/1.1\r\nHost: {hostname}\r\n\r\n".encode())
                self.assertIn(b"200 OK", conn.recv(200))

    def test_public_and_acme(self):
        public = self.start("public", *self.manual, "-e", "DERP_DOMAIN=a.test",
                            "-e", "DERP_ENABLE_VERIFY_CLIENT=false", "-e", "DERP_HTTPS_PORT=8443",
                            "-p", "127.0.0.1::8443", self.image, "-home=blank")
        self.healthy(public)
        self.probe("a.test", port(public, "8443"))
        self.assertNotIn("tailscaled", output("exec", public, "ps"))
        self.assertNotEqual(docker("exec", public, "nc", "-z", "127.0.0.1", "80", check=False).returncode, 0)
        acme = self.start("acme", "-e", "DERP_DOMAIN=example.test", "-e", "DERP_ENABLE_VERIFY_CLIENTS=false",
                          "-e", "DERP_HTTP_PORT=8080", "-e", "DERP_STUN_PORT=3479",
                          "-p", "127.0.0.1::3479/udp", self.image)
        self.healthy(acme)
        docker("exec", acme, "wget", "-qO-", "http://127.0.0.1:8080/generate_204")
        self.assertTrue(stun(port(acme, "3479/udp")))

    def control(self, x, *args):
        return self.start(f"control-{x}", "-v", f"{self.crt}:/ca.crt:ro", "-e",
                          "SSL_CERT_FILE=/ca.crt", *args, self.control_image, f"control-{x}", f"{x}.test")

    def relay(self, source, target, allowed=True):
        result = docker("exec", source, "wget", "-qO-", f"http://localhost/relay/{target}.test", check=False)
        if allowed:
            self.assertEqual(result.stdout.strip(), "relayed", result.stderr)
        else:
            self.assertIn("502", result.stderr)

    def test_auth_failure_and_shutdown(self):
        self.control("a", "-e", "TEST_KEY=" + self.key)
        options = [*self.manual, "-e", "DERP_DOMAIN=a.test", "-e", "TS_NO_LOGS_NO_SUPPORT=true",
                   "-e", "TS_LOGIN_SERVER=http://control-a"]
        bad = self.start("bad", *options, "-e", "TS_AUTHKEY=tskey-auth-wrong", self.image)
        self.assertEqual(output("wait", bad), "1")
        logs = docker("logs", bad).stderr
        self.assertNotIn("derper: serving", logs)
        self.assertNotIn("tskey-auth-wrong", logs)
        self.assertIn("login failed", logs)
        self.assertNotIn("Tailscale login required", logs)

        (self.path / "blank.secret").write_text("   \n")
        for setting in ["TS_AUTHKEY=  ", "TS_AUTHKEY_FILE=/certs/blank.secret", "TS_AUTHKEY_FILE=/missing"]:
            with self.subTest(setting=setting):
                self.rejected("TS_AUTHKEY", *options, "-e", setting)
        self.rejected("only one", *options, "-e", "TS_AUTHKEY=test", "-e", "TS_AUTHKEY_FILE=/certs/test.secret")

        node = self.start("a.test", *options, "-e", "TS_AUTHKEY=" + self.key, self.image)
        self.healthy(node)
        self.assertNotIn(self.key, docker("logs", node).stderr)
        self.assertNotIn("Tailscale login required", docker("logs", node).stderr)
        self.assertNotIn(self.key, output("exec", node, "ps"))

        self.control("b")
        waiting = self.start("b.test", *self.manual, "-e", "DERP_DOMAIN=b.test",
                             "-e", "TS_NO_LOGS_NO_SUPPORT=true", "-e", "TS_LOGIN_SERVER=http://control-b",
                             "-e", "TS_AUTHKEY=", self.image)
        eventually(lambda: "To authenticate" in docker("logs", waiting).stderr)
        self.assertIn("Tailscale login required", docker("logs", waiting).stderr)
        docker("stop", "-t", "5", waiting)
        self.assertEqual(output("inspect", "-f", "{{.State.ExitCode}}", waiting), "0")

    def test_external_socket(self):
        ca = self.control("a", "-e", "TEST_KEY=" + self.key)
        cb = self.control("b")
        sockets = self.path / "sockets"
        sockets.mkdir()
        daemon = self.start("daemon", "-v", f"{sockets}:/var/run/tailscale",
                            "-v", f"{self.path}/test.secret:/token:ro",
                            "--entrypoint", "tailscaled", self.image, "--tun=userspace-networking",
                            "--no-logs-no-support", "--statedir=/var/lib/tailscale")
        eventually(lambda: (sockets / "tailscaled.sock").is_socket())
        docker("exec", "-d", daemon, "tailscale", "up", "--login-server=http://control-a",
               "--auth-key=file:/token", "--hostname=external", "--accept-dns=false")
        eventually(lambda: docker("exec", daemon, "tailscale", "whoami", check=False).returncode == 0)
        old = self.start("a.test", *self.manual, "-e", "DERP_DOMAIN=a.test",
                         "-e", "DERP_ENABLE_VERIFY_CLIENTS=true",
                         "-v", f"{sockets}/tailscaled.sock:/var/run/tailscale/tailscaled.sock:ro", self.image)
        custom = self.start("b.test", *self.manual, "-e", "DERP_DOMAIN=b.test",
                            "-e", "DERP_VERIFY_MODE=external", "-v", f"{sockets}:/external:ro",
                            "-e", "DERP_TAILSCALED_SOCKET=/external/tailscaled.sock", self.image)
        for cid, target in [(old, "a"), (custom, "b")]:
            self.healthy(cid)
            self.assertNotEqual(docker("exec", cid, "pidof", "tailscaled", check=False).returncode, 0)
            self.relay(ca, target)
            self.relay(cb, target, False)
            self.assertIn("not authorized", docker("logs", cid).stderr)
        docker("stop", "-t", "5", old)
        self.relay(ca, "b")
        self.assertIn("external", output("exec", daemon, "tailscale", "status"))
        docker("stop", "-t", "5", daemon)
        self.assertNotEqual(docker("exec", custom, "entrypoint.sh", "healthcheck", check=False).returncode, 0)
        self.relay(ca, "b", False)

    def test_private_isolation(self):
        def server(x, *args):
            return self.start(f"{x}.test", *self.manual, "-e", f"DERP_DOMAIN={x}.test",
                              "-e", "TS_NO_LOGS_NO_SUPPORT=true", "-e", f"TS_LOGIN_SERVER=http://control-{x}",
                              "-p", "127.0.0.1::443", "-p", "127.0.0.1::3478/udp", *args, self.image)

        def identity(cid):
            status = json.loads(output("exec", cid, "tailscale", "status", "--json"))
            self.assertFalse(status["TUN"])
            return status["Self"]["PublicKey"], output("exec", cid, "sha256sum", "/var/lib/derper/derper.key")

        ca = self.control("a")
        cb = self.control("b", "-e", "TEST_KEY=" + self.key)
        for suffix in ("ts", "derp"):
            volume = f"{self.net}-{suffix}"
            docker("volume", "create", volume)
            self.addCleanup(docker, "volume", "rm", volume)
        volumes = ["-v", f"{self.net}-ts:/var/lib/tailscale", "-v", f"{self.net}-derp:/var/lib/derper"]
        a = server("a", *volumes)
        b = server("b", "-e", "TS_AUTHKEY_FILE=/certs/test.secret", "-e", "TS_HOSTNAME=private-b")
        url = eventually(lambda: re.search(r"(?m)^\s*(http://control-a/auth/\w+)$", docker("logs", a).stderr))
        self.assertNotEqual(docker("exec", a, "nc", "-z", "127.0.0.1", "443", check=False).returncode, 0)
        docker("exec", ca, "wget", "-qO-", url.group(1))
        for x, cid in (("a", a), ("b", b)):
            self.healthy(cid)
            self.probe(f"{x}.test", port(cid, "443"))
            self.assertTrue(stun(port(cid, "3478/udp")))
            eventually(lambda: '"BackendState": "Running"' in output("exec", cid, "tailscale", "status", "--json"))
        self.assertNotIn(self.key, docker("logs", b).stderr)
        self.assertIn("private-b", output("exec", b, "tailscale", "status"))
        original = identity(a)
        for left, right in zip(original, identity(b)):
            self.assertNotEqual(left, right)
        self.relay(ca, "a")
        self.relay(cb, "b")
        self.relay(ca, "b", False)
        self.relay(cb, "a", False)
        for cid in (a, b):
            self.assertIn("not authorized", docker("logs", cid).stderr)
        for mount in (volumes[1], volumes[3]):
            self.rejected("already in use", "-e", "DERP_DOMAIN=a.test", "-v", mount)

        docker("restart", "-t", "6", a)
        self.healthy(a)
        self.assertEqual(identity(a), original)
        docker("stop", "-t", "6", a)
        self.assertEqual(output("inspect", "-f", "{{.State.ExitCode}}", a), "0")
        docker("rm", "-v", a)
        self.relay(cb, "b")
        a = server("a", *volumes)
        self.healthy(a)
        self.assertNotIn("Tailscale login required", docker("logs", a).stderr)
        self.assertEqual(identity(a), original)
        self.relay(ca, "a")
        docker("exec", b, "pkill", "-9", "tailscaled")
        self.assertEqual(output("wait", b), "1")
        self.relay(ca, "a")
        docker("exec", a, "pkill", "-9", "derper")
        self.assertEqual(output("wait", a), "1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
