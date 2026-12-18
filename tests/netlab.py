#!/usr/bin/env python3
"""
Laboratorio de red de Relay: varias «máquinas» en redes distintas, sin root ni imágenes.

    python3 tests/netlab.py            # todos los escenarios
    python3 tests/netlab.py lan ts     # solo esos (lan, ts, cf)

Cada máquina es un network namespace (con `unshare`, dentro de un user namespace: no hace
falta sudo). Arranca en milisegundos y comparte el sistema de archivos, así que bash,
curl y python3 son los de este equipo.

            br-lan 192.168.50.0/24       br-ts 100.64.0.0/10       br-wan 203.0.113.0/24
  lanpc  .2 ─┤              tailpc  .2 ─┤             netpc .2 ─┤
  server .1 ─┘ (lan0)       server  .1 ─┘ (tailscale0) edge .10 ─┘ (TLS :443 = «Cloudflare»)
                                                         │ socket unix (el «túnel»)
                                      server: cloudflared falso ──► 127.0.0.1:5000

- lanpc:  un equipo de la red local.
- tailpc: un equipo en otra red, conectado solo por la tailnet.
- netpc:  un equipo cualquiera de Internet; solo llega al borde de «Cloudflare».
- edge:   imita al borde de Cloudflare: HTTPS con su nombre, X-Forwarded-Proto,
          Cf-Connecting-Ip y el corte (524) si el servidor tarda en responder.

Necesita: Linux con user namespaces sin privilegios, iproute2 (ip), unshare/nsenter
(util-linux), openssl, curl, bash y script.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "labtoken12345"
PORT = 5000
CF_HOST = "lab-tunnel.trycloudflare.com"


# ══ Piezas que corren dentro de las máquinas (subcomandos de este mismo archivo) ══

def pipe(a: socket.socket, b: socket.socket) -> None:
    """Copia a → b hasta EOF y cierra la escritura de b."""
    try:
        while True:
            d = a.recv(65536)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    try:
        b.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def fake_cloudflared(argv: list) -> None:
    """Lo lanza Relay como `cloudflared tunnel --no-autoupdate --url http://H:P`.
    Escucha en un socket unix (el túnel) y lleva cada conexión a ese --url."""
    sock_path = os.environ["LAB_TUNNEL_SOCK"]
    url = urllib.parse.urlparse(argv[argv.index("--url") + 1])
    if os.path.exists(sock_path):
        os.unlink(sock_path)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock_path)
    srv.listen(64)
    print(f"INF |  https://{CF_HOST}  |", file=sys.stderr, flush=True)

    def serve(c):
        try:
            up = socket.create_connection((url.hostname, url.port))
        except OSError:
            c.close()
            return
        threading.Thread(target=pipe, args=(c, up), daemon=True).start()
        pipe(up, c)
        c.close()
        up.close()

    while True:
        c, _ = srv.accept()
        threading.Thread(target=serve, args=(c,), daemon=True).start()


def edge(sock_path: str, cert: str, key: str, timeout: float) -> None:
    """Borde «Cloudflare»: HTTPS en :443 → túnel. Reescribe cabeceras como Cloudflare y
    responde 524 si el servidor no empieza a responder en `timeout` segundos."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", 443))
    srv.listen(64)

    def serve(raw, addr):
        try:
            c = ctx.wrap_socket(raw, server_side=True)
        except (OSError, ssl.SSLError):
            raw.close()
            return
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                d = c.recv(65536)
                if not d:
                    return
                head += d
                if len(head) > 65536:
                    return
            head, rest = head.split(b"\r\n\r\n", 1)
            lines = head.decode("latin-1").split("\r\n")
            drop = ("connection", "x-forwarded-proto", "cf-connecting-ip", "x-forwarded-for")
            keep = [l for l in lines[1:] if l.split(":", 1)[0].strip().lower() not in drop]
            new = [lines[0]] + keep + ["Connection: close", "X-Forwarded-Proto: https",
                                       f"Cf-Connecting-Ip: {addr[0]}", f"X-Forwarded-For: {addr[0]}"]
            up = socket.socket(socket.AF_UNIX)
            try:
                up.connect(sock_path)
            except OSError:
                c.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            up.sendall(("\r\n".join(new) + "\r\n\r\n").encode("latin-1") + rest)
            threading.Thread(target=pipe, args=(c, up), daemon=True).start()
            up.settimeout(timeout)
            try:
                first = up.recv(65536)
            except socket.timeout:
                with open(sock_path + ".524", "a") as f:     # cuántas veces cortó el borde
                    f.write(lines[0] + "\n")
                c.sendall(b"HTTP/1.1 524 A Timeout Occurred\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            up.settimeout(None)
            if first:
                c.sendall(first)
                pipe(up, c)
        except OSError:
            pass
        finally:
            try:
                c.close()
            except OSError:
                pass

    while True:
        raw, addr = srv.accept()
        threading.Thread(target=serve, args=(raw, addr), daemon=True).start()


def fake_tailscale(argv: list) -> None:
    print(json.dumps({"BackendState": "Running",
                      "Self": {"DNSName": "lab-server.tail0.ts.net.", "TailscaleIPs": ["100.64.0.1"]}}))


# ══ El laboratorio ═════════════════════════════════════════════════════════════

def sh(*argv, check=True, **kw):
    return subprocess.run(list(argv), check=check, capture_output=True, text=True, **kw)


class Node:
    """Una máquina: un proceso `sleep` en su propio network + mount namespace."""
    _n = 0

    def __init__(self, name: str):
        self.name = name
        self.proc = subprocess.Popen(["unshare", "--net", "--mount", "--propagation", "private",
                                      "sleep", "infinity"])
        self.pid = self.proc.pid
        me = os.readlink("/proc/self/ns/net")
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                if os.readlink(f"/proc/{self.pid}/ns/net") != me:
                    break
            except OSError:
                pass
            time.sleep(0.01)
        self.run("ip", "link", "set", "lo", "up")

    def argv(self, argv) -> list:
        return ["nsenter", "-t", str(self.pid), "-n", "-m", "--"] + list(argv)

    def run(self, *argv, check=True, timeout=60, env=None, input=None):
        r = subprocess.run(self.argv(argv), capture_output=True, text=True, timeout=timeout,
                           env=env, input=input)
        if check and r.returncode:
            raise RuntimeError(f"{self.name}: {' '.join(argv)} → {r.returncode}\n{r.stdout}{r.stderr}")
        return r

    def bash(self, script: str, timeout=60, env=None, check=False):
        return self.run("bash", "-c", script, timeout=timeout, env=env, check=check)

    def popen(self, argv, **kw):
        return subprocess.Popen(self.argv(argv), **kw)

    def link(self, bridge: str, ifname: str, cidr: str, gw: str | None = None):
        Node._n += 1
        hub, tmp = f"h{Node._n}", f"t{Node._n}"
        sh("ip", "link", "add", "name", hub, "type", "veth", "peer", "name", tmp)
        sh("ip", "link", "set", tmp, "netns", str(self.pid))
        sh("ip", "link", "set", hub, "master", bridge, "up")
        self.run("ip", "link", "set", tmp, "name", ifname)
        self.run("ip", "addr", "add", cidr, "dev", ifname)
        self.run("ip", "link", "set", ifname, "up")
        if gw:
            self.run("ip", "route", "add", "default", "via", gw)

    def hosts(self, path: str):
        """/etc/hosts propio (solo en esta máquina). glibc no debe preguntar a nscd ni a
        systemd-resolved (son del equipo real y no ven este archivo): solo `files`."""
        nss = path + ".nsswitch"
        with open(nss, "w") as f:
            f.write("passwd: files\ngroup: files\nhosts: files\n")
        self.run("mount", "--bind", path, "/etc/hosts")
        self.run("mount", "--bind", nss, "/etc/nsswitch.conf")
        for d in ("/run/nscd", "/var/run/nscd", "/run/systemd/resolve"):
            if os.path.isdir(d):
                self.run("mount", "-t", "tmpfs", "tmpfs", d, check=False)

    def stop(self):
        self.proc.kill()
        self.proc.wait()


class Lab:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="relay-lab-")
        sh("ip", "link", "set", "lo", "up")
        for br, cidr in (("br-lan", "192.168.50.254/24"), ("br-ts", None), ("br-wan", None)):
            sh("ip", "link", "add", "name", br, "type", "bridge")
            if cidr:
                sh("ip", "addr", "add", cidr, "dev", br)
            sh("ip", "link", "set", br, "up")
        self.server = Node("server")
        self.server.link("br-lan", "lan0", "192.168.50.1/24", gw="192.168.50.254")
        self.server.link("br-ts", "tailscale0", "100.64.0.1/10")
        self.lanpc = Node("lanpc")
        self.lanpc.link("br-lan", "eth0", "192.168.50.2/24")
        self.tailpc = Node("tailpc")
        self.tailpc.link("br-ts", "tailscale0", "100.64.0.2/10")
        self.edge = Node("edge")
        self.edge.link("br-wan", "eth0", "203.0.113.10/24")
        self.netpc = Node("netpc")
        self.netpc.link("br-wan", "eth0", "203.0.113.2/24")
        hosts = os.path.join(self.tmp, "hosts")
        with open(hosts, "w") as f:
            f.write(f"127.0.0.1 localhost\n203.0.113.10 {CF_HOST}\n")
        self.netpc.hosts(hosts)
        # Certificado del borde y la CA que «confía» netpc (como la de Cloudflare).
        self.cert, self.key = os.path.join(self.tmp, "edge.crt"), os.path.join(self.tmp, "edge.key")
        sh("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
           "-keyout", self.key, "-out", self.cert, "-subj", f"/CN={CF_HOST}",
           "-addext", f"subjectAltName=DNS:{CF_HOST}")
        self.sock = os.path.join(self.tmp, "tunnel.sock")
        self.relay_proc = None
        self.edge_proc = None
        self.home = None

    # ── Relay en la máquina server ──
    def start_relay(self, tunnel: str = "", extra: dict | None = None, ignore_term: bool = False):
        self.home = tempfile.mkdtemp(dir=self.tmp, prefix="home-")
        env = dict(os.environ, RELAY_HOME=self.home, RELAY_TOKEN=TOKEN, RELAY_PORT=str(PORT),
                   RELAY_LANG="es", RELAY_TUNNEL=tunnel, PYTHONUNBUFFERED="1",
                   RELAY_TAILSCALE=f"{sys.executable} {__file__} tailscale",
                   RELAY_CLOUDFLARED=f"{sys.executable} {__file__} cloudflared",
                   RELAY_TUNNEL_CHECK="0", LAB_TUNNEL_SOCK=self.sock, **(extra or {}))
        env.pop("RELAY_PUBLIC_URL", None)
        self.log = open(os.path.join(self.home, "relay.log"), "w+")
        def ignore():                           # como bajo un lanzador que ignora SIGTERM/SIGINT
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            signal.signal(signal.SIGINT, signal.SIG_IGN)
        self.relay_proc = self.server.popen([sys.executable, os.path.join(ROOT, "app.py")],
                                            env=env, stdout=self.log, stderr=subprocess.STDOUT,
                                            preexec_fn=ignore if ignore_term else None)
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.server.bash(f"curl -fsS -o /dev/null http://127.0.0.1:{PORT}/i18n").returncode == 0:
                if tunnel != "cloudflare" or self.api("GET", "/api/config")["tunnel"]["url"]:
                    return
            if self.relay_proc.poll() is not None:
                break
            time.sleep(0.1)
        raise RuntimeError("Relay no arrancó:\n" + self.relay_log())

    def relay_log(self) -> str:
        self.log.seek(0)
        return self.log.read()

    def stop_relay(self):
        if self.relay_proc and self.relay_proc.poll() is None:
            self.relay_proc.send_signal(signal.SIGTERM)
            try:
                self.relay_proc.wait(10)
            except subprocess.TimeoutExpired:
                self.relay_proc.kill()
                self.relay_proc.wait()
        self.relay_proc = None

    def start_edge(self, timeout: float):
        self.edge_proc = self.edge.popen([sys.executable, __file__, "edge", self.sock, self.cert,
                                          self.key, str(timeout)])
        deadline = time.time() + 5
        while time.time() < deadline:
            if self.edge.bash("exec 3<>/dev/tcp/127.0.0.1/443").returncode == 0:
                return
            time.sleep(0.05)
        raise RuntimeError("el borde no arrancó")

    def stop_edge(self):
        if self.edge_proc:
            self.edge_proc.kill()
            self.edge_proc.wait()
            self.edge_proc = None

    def relay(self, *args, input=None, timeout=60, node=None, url=None, env_extra=None):
        """El comando `relay` (en server por defecto, contra localhost)."""
        env = dict(os.environ, RELAY_URL=url or f"http://127.0.0.1:{PORT}", RELAY_TOKEN=TOKEN,
                   RELAY_LANG="es", **(env_extra or {}))
        return (node or self.server).run(os.path.join(ROOT, "bin", "relay"), *args, input=input,
                                         timeout=timeout, env=env, check=False)

    def api(self, method, path, body=None):
        data = json.dumps(body) if body is not None else ""
        r = self.server.run("curl", "-sS", "-X", method, "-H", f"X-Token: {TOKEN}",
                            "-H", "Content-Type: application/json",
                            *(["--data-binary", data] if body is not None else []),
                            f"http://127.0.0.1:{PORT}{path}")
        return json.loads(r.stdout)

    def close(self):
        self.stop_relay()
        self.stop_edge()
        for n in (self.server, self.lanpc, self.tailpc, self.edge, self.netpc):
            n.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


# ══ Escenarios ═════════════════════════════════════════════════════════════════

def eq(got, want, what):
    if got != want:
        raise AssertionError(f"{what}: se esperaba {want!r}, llegó {got!r}")


def ok(cond, what):
    if not cond:
        raise AssertionError(what)


def channel(lab, slug, content, shell="bash"):
    r = lab.relay("put", slug, "--shell", shell, input=content)
    eq(r.returncode, 0, f"relay put {slug}: {r.stderr}")


def oneliner(lab, slug, mode="direct", shell="bash", base=None):
    r = lab.relay("oneliner", slug, shell, mode, *(["--base", base] if base else []))
    eq(r.returncode, 0, f"oneliner {slug}: {r.stderr}")
    return r.stdout.strip()


def last_run(lab, slug):
    """La última ejecución terminada (las en curso también aparecen en la lista)."""
    runs = [r for r in lab.api("GET", f"/api/pastes/{slug}/runs")["runs"] if not r.get("running")]
    return runs[0] if runs else None


def reachable(node, url, extra="") -> bool:
    return node.bash(f"curl -sS -m 3 -o /dev/null {extra} '{url}'").returncode == 0


class Watch:
    """Un oneliner watch directo corriendo en una máquina (con TTY, vía `script`)."""

    def __init__(self, node, line, env=None):
        self.proc = node.popen(["script", "-qfec", line, "/dev/null"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                               start_new_session=True)
        self.buf = b""
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for chunk in iter(lambda: self.proc.stdout.read1(4096), b""):
            self.buf += chunk

    def wait_for(self, needle: str, timeout: float):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if needle.encode() in self.buf:
                return
            time.sleep(0.1)
        raise AssertionError(f"watch: no apareció {needle!r}:\n" + self.buf.decode("utf-8", "replace")[-1500:])

    def stop(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()


def cloudflared_pids() -> list:
    """PIDs del cloudflared falso, leyendo /proc (ps no siempre ve dentro del laboratorio)."""
    out = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
            with open(f"/proc/{pid}/stat") as f:
                zombie = f.read().rsplit(")", 1)[1].split()[0] == "Z"
        except OSError:
            continue
        if len(argv) > 2 and argv[1].endswith(b"netlab.py") and argv[2] == b"cloudflared" and not zombie:
            out.append(int(pid))
    return out


def live_and_concurrent(lab, node, url, slug, silence, env=None):
    """Con un watch directo corriendo en la otra PC: un `relay run` largo, con silencios de
    `silence` s, imprime en vivo (la primera línea llega antes de que termine) y otro rápido,
    lanzado después, termina antes que él, cada uno con su salida y su código."""
    env = dict(os.environ, RELAY_URL=url, RELAY_TOKEN=TOKEN, RELAY_LANG="es", **(env or {}))
    relay = os.path.join(ROOT, "bin", "relay")
    with tempfile.TemporaryFile() as f:     # por archivo (ver _relay_run en smoke.py)
        f.write(f"echo inicio; sleep {silence}; echo medio; sleep {silence}; echo fin; exit 2".encode())
        f.seek(0)
        long = node.popen([relay, "run", slug, "--timeout", "90"], stdin=f,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    try:
        eq(long.stdout.readline(), b"inicio\n", "primera línea del largo")
        t_line = time.time()
        ok(long.poll() is None, "relay run no imprime en vivo")
        quick = node.run(relay, "run", slug, "--timeout", "60", input="echo rapida; exit 3",
                         env=env, check=False, timeout=90)
        eq((quick.returncode, quick.stdout), (3, "rapida\n"), f"el rápido: {quick.stderr[-300:]}")
        ok(long.poll() is None, "el largo debería seguir en curso: el rápido no esperó")
        rest = long.stdout.read()
        err = long.stderr.read()
        long.wait(90)
        ok(time.time() - t_line > silence, "la primera línea del largo no llegó en vivo")
        eq((long.returncode, rest), (2, b"medio\nfin\n"), f"el largo: {err[-300:]!r}")
    finally:
        if long.poll() is None:
            long.kill()
            long.wait()


def s_lan(lab):
    """Sin túnel: la red local llega; la tailnet llega por la IP de Tailscale."""
    lab.start_relay()
    try:
        channel(lab, "lan1", 'echo "hola $(cat /proc/sys/kernel/hostname)"; ip -br -4 a | grep -v lo | wc -l')
        line = oneliner(lab, "lan1")
        ok("http://192.168.50.1:5000/" in line, f"el oneliner lleva la IP de la LAN: {line}")
        r = lab.lanpc.bash(line, timeout=30)
        eq(r.returncode, 0, f"lanpc ejecuta: {r.stdout}{r.stderr}")
        run = last_run(lab, "lan1")
        eq(run["ip"], "192.168.50.2", "IP de quien ejecutó")
        eq(run["exit"], 0, "exit")
        line_ts = oneliner(lab, "lan1", base="http://100.64.0.1:5000")
        r = lab.tailpc.bash(line_ts, timeout=30)
        eq(r.returncode, 0, f"tailpc por la IP de Tailscale: {r.stderr}")
        ok(not reachable(lab.tailpc, "http://192.168.50.1:5000/"), "tailpc no ve la LAN (topología)")
        ok(not reachable(lab.netpc, "http://192.168.50.1:5000/"), "netpc no ve la LAN (topología)")
    finally:
        lab.stop_relay()


def s_ts(lab):
    """--tunnel tailscale: solo la tailnet; la LAN, cortada; IPs falsificadas, sin respuesta."""
    lab.start_relay("tailscale")
    try:
        cfg = lab.api("GET", "/api/config")
        eq([a["url"] for a in cfg["addresses"]],
           ["http://100.64.0.1:5000", "http://lab-server.tail0.ts.net:5000"], "direcciones")
        channel(lab, "ts1", 'echo "desde $(cat /proc/sys/kernel/hostname) por la tailnet"')
        line = oneliner(lab, "ts1")
        ok("http://100.64.0.1:5000/" in line, line)
        r = lab.tailpc.bash(line, timeout=30)
        eq(r.returncode, 0, f"tailpc ejecuta: {r.stdout}{r.stderr}")
        eq(last_run(lab, "ts1")["ip"], "100.64.0.2", "IP de tailpc")
        # La LAN: la conexión se cierra sin respuesta.
        r = lab.lanpc.bash("curl -sS -m 3 http://192.168.50.1:5000/i18n")
        ok(r.returncode != 0 and "Empty reply" in r.stderr, f"LAN cortada: {r.returncode} {r.stderr}")
        # Desde la LAN hacia la IP de Tailscale del servidor (ruta a mano): cortada.
        lab.lanpc.run("ip", "route", "add", "100.64.0.1/32", "via", "192.168.50.1")
        try:
            r = lab.lanpc.bash("curl -sS -m 3 http://100.64.0.1:5000/i18n")
            ok(r.returncode != 0, f"LAN → IP de Tailscale cortada: {r.stdout}")
            # …y falsificando una IP de la tailnet como origen: el servidor responde por
            # tailscale0, así que el handshake TCP nunca se completa desde la LAN.
            lab.lanpc.run("ip", "addr", "add", "100.64.0.99/32", "dev", "eth0")
            r = lab.lanpc.bash("curl -sS -m 3 --interface 100.64.0.99 http://100.64.0.1:5000/i18n")
            ok(r.returncode != 0, f"IP de la tailnet falsificada desde la LAN: {r.stdout}")
        finally:
            lab.lanpc.run("ip", "route", "del", "100.64.0.1/32", check=False)
            lab.lanpc.run("ip", "addr", "del", "100.64.0.99/32", "dev", "eth0", check=False)
        # Watch directo por la tailnet: varias versiones seguidas.
        w = Watch(lab.tailpc, oneliner(lab, "ts1", mode="watch_direct"))
        try:
            w.wait_for("por la tailnet", 15)
            channel(lab, "ts1", "echo segunda-version")
            w.wait_for("segunda-version", 15)
            live_and_concurrent(lab, lab.tailpc, "http://100.64.0.1:5000", "ts1", 2)
        finally:
            w.stop()
        # `relay` desde tailpc, contra el servidor por la tailnet.
        r = lab.relay("ls", node=lab.tailpc, url="http://100.64.0.1:5000")
        eq(r.returncode, 0, f"relay ls desde la tailnet: {r.stderr}")
    finally:
        lab.stop_relay()


def s_cf(lab):
    """--tunnel cloudflare: un equipo de Internet llega por HTTPS a través del borde."""
    edge_timeout = 4
    lab.start_edge(edge_timeout)
    curl_env = dict(os.environ, CURL_CA_BUNDLE=lab.cert, SSL_CERT_FILE=lab.cert)
    # Relay arranca ignorando SIGTERM (como bajo algunos lanzadores): aun así, al pararlo,
    # cloudflared no debe sobrevivir con el túnel abierto.
    lab.start_relay("cloudflare", {"RELAY_CF_MAX_WAIT": str(edge_timeout - 1)}, ignore_term=True)
    try:
        url = f"https://{CF_HOST}"
        cfg = lab.api("GET", "/api/config")
        eq(cfg["tunnel"]["url"], url, "URL del túnel")
        ok(not reachable(lab.netpc, "http://192.168.50.1:5000/"), "netpc no llega directo")
        # Sin credenciales por el túnel: nada.
        r = lab.netpc.bash(f"curl -s -o /dev/null -w '%{{http_code}}' {url}/p", env=curl_env)
        eq(r.stdout, "401", "/p sin token por el túnel")
        channel(lab, "cf1", 'echo "por cloudflare"')
        line = oneliner(lab, "cf1")
        ok(f"'{url}/r/cf1.sh?c=" in line, line)
        r = lab.netpc.bash(line, timeout=30, env=curl_env)
        eq(r.returncode, 0, f"netpc ejecuta: {r.stdout}{r.stderr}")
        run = last_run(lab, "cf1")
        eq(run["ip"], "203.0.113.2", "IP real (Cf-Connecting-Ip)")
        ok("por cloudflare" in lab.relay("out", "cf1").stdout, "salida")
        # Una espera más larga que el corte del borde: el long-poll se parte en tramos.
        r = lab.netpc.bash(f"curl -s -o /dev/null -w '%{{http_code}}' -H 'X-Token: {TOKEN}' "
                           f"'{url}/o/cf1?wait=300&after={run['id']}'", env=curl_env, timeout=30)
        eq(r.stdout, "204", "long-poll recortado antes del 524")
        # Watch directo por Internet, con silencios más largos que el corte.
        w = Watch(lab.netpc, oneliner(lab, "cf1", mode="watch_direct"), env=curl_env)
        try:
            w.wait_for("por cloudflare", 15)
            time.sleep(edge_timeout * 2.5)
            channel(lab, "cf1", "echo tras-el-silencio")
            w.wait_for("tras-el-silencio", 15)
            # `relay run` desde Internet, con un comando que tarda más que el corte.
            r = lab.relay("run", "cf1", "--timeout", "40", node=lab.netpc, url=url,
                          input=f"sleep {edge_timeout * 2}; echo tarde", env_extra=curl_env)
            eq(r.returncode, 0, f"relay run por el túnel: {r.stderr}")
            ok("tarde" in r.stdout, f"salida de relay run: {r.stdout}")
            # En vivo y a la vez, con silencios más largos que el corte del borde.
            live_and_concurrent(lab, lab.netpc, url, "cf1", edge_timeout * 2,
                                {"CURL_CA_BUNDLE": lab.cert, "SSL_CERT_FILE": lab.cert})
        finally:
            w.stop()
        cuts = open(lab.sock + ".524").read() if os.path.exists(lab.sock + ".524") else ""
        eq(cuts, "", "ninguna petición cortada por el borde (524)")
        # Al parar Relay se cierra el túnel, enseguida (cloudflared obedece a SIGTERM aunque
        # Relay lo ignorara al arrancar): el borde ya no llega a nada.
        t0 = time.time()
        lab.stop_relay()
        ok(time.time() - t0 < 1.5, f"Relay tardó {time.time() - t0:.1f}s en parar (¿cloudflared ignoró SIGTERM?)")
        time.sleep(0.5)
        r = lab.netpc.bash(f"curl -s -o /dev/null -w '%{{http_code}}' {url}/i18n", env=curl_env)
        eq(r.stdout, "502", "sin túnel tras parar Relay")
        eq(cloudflared_pids(), [], "cloudflared cerrado con Relay")
    finally:
        lab.stop_relay()
        lab.stop_edge()


SCENARIOS = [("lan", "red local, sin túnel", s_lan),
             ("ts", "--tunnel tailscale", s_ts),
             ("cf", "--tunnel cloudflare", s_cf)]


def inner(wanted: set) -> int:
    # util-linux < 2.38: `unshare --fork` deja SIGINT y SIGTERM ignorados en el hijo, y las
    # «máquinas» lo heredarían. Por defecto, como en un sistema normal.
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, signal.SIG_DFL)
    lab = Lab()
    failed = 0
    try:
        for key, name, fn in SCENARIOS:
            if wanted and key not in wanted:
                continue
            t0 = time.time()
            try:
                fn(lab)
                print(f"  ✓ {key:<4} {name}  ({time.time() - t0:.1f}s)", flush=True)
            except Exception as e:
                failed += 1
                print(f"  ✗ {key:<4} {name}: {e}", flush=True)
                if not isinstance(e, AssertionError):
                    traceback.print_exc()
                if lab.home:
                    print("── log de Relay ──\n" + lab.relay_log()[-2500:])
    finally:
        lab.close()
    return 1 if failed else 0


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] == "cloudflared":
        fake_cloudflared(args[1:])
        return 0
    if args and args[0] == "edge":
        edge(args[1], args[2], args[3], float(args[4]))
        return 0
    if args and args[0] == "tailscale":
        fake_tailscale(args[1:])
        return 0
    if os.environ.get("RELAY_LAB_INNER") == "1":
        return inner(set(args))
    for tool in ("unshare", "nsenter", "ip", "openssl", "curl", "script"):
        if not shutil.which(tool):
            print(f"netlab: falta {tool}", file=sys.stderr)
            return 2
    env = dict(os.environ, RELAY_LAB_INNER="1")
    return subprocess.call(["unshare", "--user", "--map-root-user", "--net", "--mount", "--fork",
                            sys.executable, os.path.abspath(__file__), *args], env=env)


if __name__ == "__main__":
    sys.exit(main())
