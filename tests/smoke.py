#!/usr/bin/env python3
"""
Pruebas de humo de Relay. Solo librería estándar (urllib); no toca los datos reales.

    python3 tests/smoke.py            # todas (PowerShell y Chromium si están disponibles)
    python3 tests/smoke.py 3 8 10     # solo esas

Arranca app.py en 127.0.0.2:<puerto libre> con RELAY_DATA en un directorio temporal y
RELAY_TOKEN=testtoken123. (127.0.0.2 es loopback pero no "localhost": así los oneliners
apuntan al propio servidor de pruebas y no a la IP de la LAN.)

Opcionales:
  RELAY_SMOKE_PWSH="nix shell nixpkgs#powershell -c pwsh"   comando para PowerShell
                    (por defecto `pwsh` si está en el PATH; si no, se omite la prueba 13)
"""

from __future__ import annotations

import json
import urllib.parse
import re
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "testtoken123"
HOST = "127.0.0.2"


# ── utilidades ────────────────────────────────────────────────────────────────

def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, data_file: str | None, app_dir: str = ROOT, cmd: list | None = None,
                 lang: str = "es", env_extra: dict | None = None, token: str | None = TOKEN):
        self.port = free_port()
        self.base = f"http://{HOST}:{self.port}"
        env = dict(os.environ, RELAY_LANG=lang,
                   RELAY_PUBLIC_URL="http://relay.example:8080",
                   RELAY_HOST=HOST, RELAY_PORT=str(self.port))
        env.update(env_extra or {})
        for key, value in (("RELAY_DATA", data_file), ("RELAY_TOKEN", token)):
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        env.pop("RELAY_NOAUTH", None)
        self.log = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(cmd or [sys.executable, os.path.join(app_dir, "app.py")],
                                     env=env, stdout=self.log, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("el servidor terminó al arrancar:\n" + self.output())
            try:
                with socket.create_connection((HOST, self.port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("el servidor no arrancó a tiempo")

    def output(self) -> str:
        self.log.seek(0)
        return self.log.read().decode("utf-8", "replace")

    def stop(self):
        if self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


class Resp:
    def __init__(self, status, headers, body: bytes):
        self.status, self.headers, self.body = status, headers, body

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")

    def json(self):
        return json.loads(self.body)


def http(srv: Server, method: str, path: str, body=None, headers=None, auth=True,
         timeout=30) -> Resp:
    h = dict(headers or {})
    if auth and "X-Token" not in h and "Cookie" not in h:
        h["X-Token"] = TOKEN
    data = body
    if isinstance(body, (dict, list)):
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    elif isinstance(body, str):
        data = body.encode()
        h.setdefault("Content-Type", "text/plain; charset=utf-8")
    req = urllib.request.Request(srv.base + path, data=data, headers=h, method=method)
    try:
        with _opener.open(req, timeout=timeout) as r:
            return Resp(r.status, r.headers, r.read())
    except urllib.error.HTTPError as e:
        return Resp(e.code, e.headers, e.read())


def eq(got, want, what=""):
    if got != want:
        raise AssertionError(f"{what}: se esperaba {want!r}, llegó {got!r}")


def ok(cond, what):
    if not cond:
        raise AssertionError(what)


def create(srv, slug, content="", **kw):
    r = http(srv, "POST", "/api/pastes", {"slug": slug, "title": slug, "content": content, **kw})
    eq(r.status, 201, f"crear {slug}")
    return r.json()


def key_of(srv, slug) -> str:
    """Clave del canal (va en sus oneliners)."""
    return http(srv, "GET", f"/api/pastes/{slug}").json()["key"]


def runner_cmd(srv, slug, ext="sh", **params):
    """URL del runner tal como la usan las otras PCs: sin token, con la clave del canal."""
    q = "&".join(f"{k}={v}" for k, v in {"c": key_of(srv, slug), **params}.items())
    return f"{srv.base}/r/{slug}.{ext}?{q}"


def bash_run(srv, slug, timeout=30) -> subprocess.CompletedProcess:
    url = runner_cmd(srv, slug)
    return subprocess.run(["bash", "-c", f"bash -c \"$(curl -fsS '{url}')\""],
                          capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)


class Watcher:
    """Oneliner watch de bash dentro de `script` (pseudo-TTY); responde 's' a cada prompt."""

    def __init__(self, srv, slug, direct=False, sudo_password=None, env=None):
        url = (f"{srv.base}/w/{slug}.sh?c={key_of(srv, slug)}" + ("&direct=1" if direct else "")
               + ("&sudo=1" if sudo_password is not None else ""))
        self.buf = b""
        self.answered = 0
        self.sudo_password = sudo_password
        self.lock = threading.Lock()
        self.proc = subprocess.Popen(
            ["script", "-qfc", f"bash -c \"$(curl -fsS '{url}')\"", "/dev/null"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True, env=env)
        threading.Thread(target=self._pump, daemon=True).start()
        self.wait_for(b"vigilando", 10)

    def _pump(self):
        while True:
            chunk = self.proc.stdout.read1(4096)
            if not chunk:
                return
            with self.lock:
                self.buf += chunk
                if self.sudo_password is not None and "contraseña de sudo".encode() in self.buf:
                    self.proc.stdin.write(self.sudo_password.encode() + b"\n")   # una sola vez
                    self.proc.stdin.flush()
                    self.sudo_password = None
                prompts = self.buf.count("¿Ejecutar?".encode())
                while self.answered < prompts:
                    self.proc.stdin.write(b"s\n")
                    self.proc.stdin.flush()
                    self.answered += 1

    def wait_for(self, needle: bytes, timeout: float, count: int = 1):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                if self.buf.count(needle) >= count:
                    return
            time.sleep(0.1)
        raise AssertionError(f"watch: no apareció {needle!r} x{count}; salida:\n"
                             + self.buf.decode("utf-8", "replace")[-2000:])

    def stop(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()


def wait_runs(srv, slug, n, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        runs = http(srv, "GET", f"/api/pastes/{slug}/runs").json()["runs"]
        if len(runs) >= n and not any(r.get("running") for r in runs):   # n, y terminadas
            return runs
        time.sleep(0.2)
    raise AssertionError(f"{slug}: se esperaban {n} runs")


# ── pruebas ───────────────────────────────────────────────────────────────────

def t1_migracion(srv, tmp):
    """(usa su propio servidor) migración de un pastes.json antiguo."""
    data = os.path.join(tmp, "old", "pastes.json")
    os.makedirs(os.path.dirname(data))
    old = {"pastes": {"slug__viejo": {
        "title": "viejo", "lang": "bash", "content": "echo actual ñ",
        "created": "2025-01-01T00:00:00+00:00", "updated": "2025-01-02T00:00:00+00:00",
        "history": [{"saved_at": "2025-01-01T00:00:00+00:00", "content": "echo antiguo"}]}}}
    with open(data, "w", encoding="utf-8") as f:
        json.dump(old, f)
    s = Server(data)
    try:
        ok(os.path.exists(data + ".bak-pre-migracion"), "falta el .bak-pre-migracion")
        with open(data, encoding="utf-8") as f:
            db = json.load(f)
        ok("viejo" in db["pastes"] and "slug__viejo" not in db["pastes"], f"claves: {list(db['pastes'])}")
        p = db["pastes"]["viejo"]
        eq((p["rev"], p["shell"], p["id"]), (2, "auto", "viejo"), "campos migrados")
        eq(http(s, "GET", "/p/viejo").text, "echo actual ñ", "contenido")
        eq(http(s, "GET", "/p/viejo?rev=1").text, "echo antiguo", "historial")
        eq("runs" in db, True, "runs")
    finally:
        s.stop()


def _cookie(r: Resp, name: str) -> str:
    for c in r.headers.get_all("Set-Cookie") or []:
        if c.startswith(name + "="):
            return c.split(";", 1)[0]
    raise AssertionError(f"sin cookie {name}")


def t2_auth(srv, tmp):
    """Dos maneras de autenticarse: token (todo) o solicitud aprobada (solo lectura).
    Los runners y el envío de salidas se abren con la clave del canal."""
    create(srv, "pub", "echo publico")
    # sin nada: solo lo público
    for path in ("/p", "/p/pub", "/api/pastes", "/api/pastes/pub", "/api/pastes/pub/runs",
                 "/api/pastes/pub/oneliners", "/o/pub", "/o/pub/list", "/api/access"):
        eq(http(srv, "GET", path, auth=False).status, 401, f"sin auth {path}")
    for path in ("/", "/ver", "/api/config", "/api/access/me"):
        eq(http(srv, "GET", path, auth=False).status, 200, f"público {path}")
    # runners: sin clave (o con una mala) responden igual que un canal inexistente
    key = key_of(srv, "pub")
    ok(len(key) >= 12, "clave de canal")
    ok(key not in http(srv, "GET", "/api/pastes").text, "la lista de canales no lleva claves")
    nada = http(srv, "GET", "/r/no-existe.sh", auth=False)
    eq(nada.status, 404, "runner de canal inexistente")
    for path in ("/r/pub.sh", "/r/pub.sh?c=clave-mala", "/w/pub.sh", "/r/pub.ps1?i=1", f"/r/pub.sh?c={key}x"):
        r = http(srv, "GET", path, auth=False)
        eq(r.status, 404, f"sin clave {path}")
        eq(r.text.replace("pub", "no-existe"), nada.text, f"{path}: indistinguible de «no existe»")
    for path in (f"/r/pub.sh?c={key}", f"/w/pub.sh?c={key}", f"/w/pub.ps1?c={key}&direct=1"):
        eq(http(srv, "GET", path, auth=False).status, 200, f"con clave {path}")
    eq(http(srv, "GET", "/r/pub.sh", headers={"X-Relay-Key": key}, auth=False).status, 200, "clave por cabecera")
    ok("echo publico" not in http(srv, "GET", "/r/pub.sh", auth=False).text, "sin clave no se ve el comando")
    eq(http(srv, "GET", "/api/config", auth=False).json()["role"], "none", "role sin auth")
    eq(http(srv, "GET", "/api/config").json()["role"], "admin", "token maestro = admin")
    eq(http(srv, "GET", "/api/access/me", auth=False).json()["status"], "none", "me sin cookie")
    r = http(srv, "GET", "/api/pastes", auth=False)
    ok("error" in r.json(), "error JSON en /api/")
    ok(http(srv, "GET", "/p", auth=False).headers["Content-Type"].startswith("text/plain"),
       "error en texto plano fuera de /api/")
    eq(http(srv, "GET", "/p", headers={"X-Token": "malo1234"}).status, 401, "token malo")
    writes = [("POST", "/p/pub", "x"), ("PUT", "/p/pub", "x"), ("DELETE", "/p/pub", None),
              ("POST", "/api/pastes", {"slug": "nuevo"}), ("PUT", "/api/pastes/pub", {"title": "t"}),
              ("DELETE", "/api/pastes/pub", None), ("DELETE", "/api/pastes/pub/history", None),
              ("DELETE", "/api/pastes/pub/runs", None), ("DELETE", "/o/pub", None),
              ("POST", "/api/access/1/approve", None), ("DELETE", "/api/access/1", None)]
    for method, path, body in writes:
        eq(http(srv, method, path, body, auth=False).status, 401, f"sin token {method} {path}")
    # los runners envían la salida sin token, con la clave
    eq(http(srv, "POST", "/o/pub?rev=1", "falsa", auth=False).status, 404, "POST /o sin clave")
    eq(http(srv, "POST", "/o/pub?rev=1&c=mala", "falsa", auth=False).status, 404, "POST /o clave mala")
    eq(http(srv, "POST", f"/o/pub?rev=1&c={key}", "salida sin token", auth=False).status, 200, "POST /o con clave")
    eq(len(http(srv, "GET", "/api/pastes/pub/runs").json()["runs"]), 1, "solo cuenta la salida con clave")
    eq(http(srv, "GET", "/o/pub").text, "salida sin token", "GET /o con token")

    # ── solicitud de acceso → aprobada → solo lectura ──
    eq(http(srv, "POST", "/api/access", json.dumps({"name": "x"}), auth=False,
            headers={"Content-Type": "text/plain"}).status, 400, "solicitud sin JSON (anti-CSRF)")
    r = http(srv, "POST", "/api/access", {"name": "portátil de Ana"}, auth=False)
    eq(r.status, 201, "solicitar acceso")
    req = r.json()
    eq(req["status"], "pending", "pendiente")
    ok(len(req["code"]) == 4, "código de 4 caracteres")
    sc = r.headers["Set-Cookie"]
    ok("HttpOnly" in sc and "SameSite=Strict" in sc, f"cookie relay_view: {sc}")
    viewer = {"Cookie": _cookie(r, "relay_view")}
    eq(http(srv, "GET", "/api/access/me", headers=viewer).json(), req, "me pendiente")
    eq(http(srv, "GET", "/p", headers=viewer).status, 401, "pendiente aún no ve")
    eq(http(srv, "POST", "/api/access", {"name": "otra vez"}, headers=viewer).json()["id"], req["id"],
       "repetir la solicitud no crea otra")
    lst = http(srv, "GET", "/api/access").json()
    mine = [a for a in lst["requests"] if a["id"] == req["id"]][0]
    eq((mine["code"], mine["name"], mine["status"]), (req["code"], "portátil de Ana", "pending"), "lista del dueño")
    ok("hash" not in mine, "la lista no expone el hash")
    ok(f"solicitud de acceso #{req['id']}" in srv.output(), "aviso en la consola del servidor")
    # long-poll del solicitante y del dueño + aprobar con `relay access ok`
    got = {}
    ts = [threading.Thread(target=lambda: got.__setitem__("me", http(srv, "GET", "/api/access/me?wait=10", headers=viewer))),
          threading.Thread(target=lambda: got.__setitem__("own", http(srv, "GET", f"/api/access?v={lst['v']}&wait=10")))]
    for t in ts:
        t.start()
    time.sleep(0.5)
    ok(all(t.is_alive() for t in ts), "los long-poll de acceso no esperaron")
    env = dict(os.environ, RELAY_URL=srv.base, RELAY_TOKEN=TOKEN)
    relay = os.path.join(ROOT, "bin", "relay")
    p = subprocess.run([relay, "access"], capture_output=True, env=env, timeout=10)
    ok(p.returncode == 0 and req["code"].encode() in p.stdout, f"relay access: {p.stdout!r}")
    p = subprocess.run([relay, "access", "ok", str(req["id"])], capture_output=True, env=env, timeout=10)
    eq(p.returncode, 0, "relay access ok")
    for t in ts:
        t.join(15)
    eq(got["me"].json()["status"], "approved", "long-poll del solicitante")
    ok(got["own"].json()["v"] != lst["v"], "long-poll del dueño")
    # aprobado sin rol explícito → lector: lee todo, no escribe nada
    eq(http(srv, "GET", "/api/access/me", headers=viewer).json().get("role"), "viewer", "me: rol lector")
    cfg = http(srv, "GET", "/api/config", headers=viewer).json()
    eq((cfg["role"], cfg["can_write"], cfg["can_admin"], cfg["me"]["name"]),
       ("viewer", False, False, "portátil de Ana"), "config del lector")
    for path in ("/p", "/p/pub", "/api/pastes", "/api/pastes/pub/runs", "/o/pub", "/api/pastes/pub/oneliners"):
        eq(http(srv, "GET", path, headers=viewer).status, 200, f"lector {path}")
    for method, path, body in writes:
        eq(http(srv, method, path, body, headers=viewer).status, 403, f"lector no escribe {method} {path}")
    eq(http(srv, "GET", "/api/access", headers=viewer).status, 403, "lector no ve las solicitudes")
    # editor: escribe comandos, no gestiona personas
    p = subprocess.run([relay, "access", "rol", str(req["id"]), "editor"], capture_output=True, env=env, timeout=10)
    eq(p.returncode, 0, f"relay access rol: {p.stderr!r}")
    eq(http(srv, "GET", "/api/config", headers=viewer).json()["role"], "editor", "ahora editor")
    eq(http(srv, "POST", "/p/pub", "echo editado", headers=viewer).status, 200, "editor escribe")
    eq(http(srv, "PUT", "/api/pastes/pub", {"title": "t2"}, headers=viewer).status, 200, "editor edita")
    for method, path in (("GET", "/api/access"), ("POST", f"/api/access/{req['id']}/approve"),
                         ("DELETE", f"/api/access/{req['id']}"), ("PUT", f"/api/access/{req['id']}")):
        eq(http(srv, method, path, {"role": "admin"} if method == "PUT" else None, headers=viewer).status,
           403, f"editor no gestiona {method} {path}")
    eq(http(srv, "POST", "/api/invites", {"name": "x"}, headers=viewer).status, 403, "editor no invita")
    # admin por rol
    eq(http(srv, "PUT", f"/api/access/{req['id']}", {"role": "admin"}).json()["role"], "admin", "PUT rol admin")
    eq(http(srv, "GET", "/api/access", headers=viewer).status, 200, "admin ve las solicitudes")
    eq(http(srv, "PUT", f"/api/access/{req['id']}", {"role": "jefe"}).status, 400, "rol inválido")
    eq(http(srv, "PUT", f"/api/access/{req['id']}", {"role": "lector"}).json()["role"], "viewer", "alias «lector»")

    # ── invitaciones personales ──
    eq(http(srv, "POST", "/api/invites", {"name": "Luis", "role": "editor"}, auth=False).status, 401, "invitar sin token")
    eq(http(srv, "POST", "/api/invites", {"role": "editor"}).status, 400, "invitación sin nombre")
    inv = http(srv, "POST", "/api/invites", {"name": "Luis", "role": "editor"})
    eq(inv.status, 201, "crear invitación")
    inv = inv.json()
    ok(inv["url"].endswith("/?k=" + inv["token"]) and inv["kind"] == "invite", "enlace de invitación")
    luis = {"X-Token": inv["token"]}
    cfg = http(srv, "GET", "/api/config", headers=luis, auth=False).json()
    eq((cfg["role"], cfg["me"]["name"]), ("editor", "Luis"), "invitación por X-Token")
    eq(http(srv, "POST", "/p/pub", "echo luis", headers=luis, auth=False).status, 200, "invitado editor escribe")
    eq(http(srv, "GET", "/api/access", headers=luis, auth=False).status, 403, "invitado editor no gestiona")
    ok(inv["token"] not in http(srv, "GET", "/api/access").text, "la lista no expone tokens de invitación")
    r = http(srv, "GET", f"/?k={inv['token']}", auth=False)
    eq(r.status, 302, "abrir enlace de invitación")
    ck = {"Cookie": _cookie(r, "relay_view")}
    eq(http(srv, "GET", "/api/config", headers=ck, auth=False).json()["role"], "editor", "invitación → cookie")
    p = subprocess.run([relay, "invite", "Marta"], capture_output=True, env=env, timeout=10)
    ok(p.returncode == 0 and b"/?k=" in p.stdout, f"relay invite: {p.stdout!r}")
    marta = p.stdout.decode().strip().splitlines()[-1].split("?k=")[1]
    eq(http(srv, "GET", "/api/config", headers={"X-Token": marta}, auth=False).json()["role"], "viewer", "relay invite: lector")
    eq(http(srv, "DELETE", f"/api/access/{inv['id']}").status, 200, "revocar invitación")
    eq(http(srv, "GET", "/p", headers=luis, auth=False).status, 401, "invitación revocada (X-Token)")
    eq(http(srv, "GET", "/p", headers=ck, auth=False).status, 401, "invitación revocada (cookie)")
    eq(http(srv, "GET", f"/?k={inv['token']}", auth=False).headers.get("Set-Cookie"), None, "enlace revocado no da cookie")
    eq(http(srv, "GET", "/p", headers={"Cookie": "relay_view=inventada"}).status, 401, "cookie inventada")
    # revocar
    eq(http(srv, "DELETE", f"/api/access/{req['id']}").status, 200, "revocar")
    eq(http(srv, "GET", "/p", headers=viewer).status, 401, "revocado ya no ve")
    eq(http(srv, "GET", "/api/access/me", headers=viewer).json()["status"], "none", "me revocado")
    # rechazar
    r = http(srv, "POST", "/api/access", {}, auth=False)
    v2, id2 = {"Cookie": _cookie(r, "relay_view")}, r.json()["id"]
    p = subprocess.run([relay, "access", "no", str(id2)], capture_output=True, env=env, timeout=10)
    eq(p.returncode, 0, "relay access no")
    # aprobar eligiendo rol (web: {"role": ...}; terminal: relay access ok ID editor)
    r3 = http(srv, "POST", "/api/access", {"name": "tablet"}, auth=False)
    eq(http(srv, "POST", f"/api/access/{r3.json()['id']}/approve", {"role": "editor"}).json()["role"],
       "editor", "aprobar como editor")
    eq(http(srv, "GET", "/api/config", headers={"Cookie": _cookie(r3, "relay_view")}).json()["role"],
       "editor", "aprobado como editor")
    eq(http(srv, "GET", "/api/access/me", headers=v2).json()["status"], "denied", "rechazada")
    eq(http(srv, "GET", "/p", headers=v2).status, 401, "rechazada no ve")
    # tope de pendientes
    for _ in range(25):
        http(srv, "POST", "/api/access", {}, auth=False)
    pend = [a for a in http(srv, "GET", "/api/access").json()["requests"] if a["status"] == "pending"]
    ok(len(pend) <= 20, f"{len(pend)} pendientes (máx. 20)")

    # ── token: cookie de la web ──
    r = http(srv, "GET", "/", auth=False)
    ok(r.headers["Content-Type"].startswith("text/html") and b"<html" in r.body, "index.html")
    eq(r.headers["Cache-Control"], "no-cache", "cache de la página")
    r = http(srv, "GET", f"/?k={TOKEN}", auth=False)
    eq((r.status, r.headers["Location"]), (302, "/"), "/?k= redirige")
    cookie = r.headers["Set-Cookie"]
    for part in (f"relay_token={TOKEN}", "HttpOnly", "SameSite=Strict", "Max-Age=31536000"):
        ok(part in cookie, f"cookie sin {part}: {cookie}")
    r = http(srv, "GET", "/?k=incorrecto", auth=False)
    eq((r.status, r.headers.get("Set-Cookie")), (302, None), "token malo no da cookie")
    eq(http(srv, "POST", "/p/pub", "por cookie", headers={"Cookie": f"relay_token={TOKEN}"}).status,
       200, "escribir con cookie")
    eq(http(srv, "POST", f"/p/pub?k={TOKEN}", "por ?k", auth=False).status, 200, "escribir con ?k=")
    # comportamientos de Flask que se conservan
    eq(http(srv, "GET", "/no-existe", auth=False).status, 404, "404 sin auth")
    r = http(srv, "GET", "/api/nada")
    eq((r.status, r.json().get("error")), (404, "no encontrado"), "404 JSON")
    r = http(srv, "PATCH", "/p/x")
    eq(r.status, 405, "405")
    ok("POST" in r.headers.get("Allow", ""), "cabecera Allow")
    r = http(srv, "HEAD", "/p")
    eq((r.status, r.body), (200, b""), "HEAD sin cuerpo")
    ok(int(r.headers["Content-Length"]) > 0, "HEAD con Content-Length")


def t3_espacio_unico(srv, tmp):
    create(srv, "notas", "inicial")
    r = http(srv, "POST", "/p/notas", "escrito por curl ✓")
    eq(r.status, 200, "POST /p/notas")
    eq(r.headers["X-Rev"], "2", "X-Rev")
    eq(r.headers["Cache-Control"], "no-store", "no-store")
    r = http(srv, "GET", "/p/notas")
    eq(r.text, "escrito por curl ✓", "lectura")
    ok(r.headers["Content-Type"] == "text/plain; charset=utf-8", r.headers["Content-Type"])
    eq(http(srv, "GET", "/api/pastes/notas").json()["content"], "escrito por curl ✓", "API")
    ok("notas" in http(srv, "GET", "/p").text, "/p lista")


def t4_id_inmutable(srv, tmp):
    create(srv, "inm", "x")
    create(srv, "ocupado", "y")
    r = http(srv, "PUT", "/api/pastes/inm", {"title": "Otro título"})
    d = r.json()
    eq((r.status, d["id"], d["rev"], d["title"]), (200, "inm", 1, "Otro título"), "PUT title")
    r = http(srv, "PUT", "/api/pastes/inm", {"slug": "inm2"})
    eq((r.status, r.json()["id"]), (200, "inm2"), "renombrar")
    eq(http(srv, "GET", "/api/pastes/inm").status, 404, "el viejo ya no existe")
    eq(http(srv, "PUT", "/api/pastes/inm2", {"slug": "ocupado"}).status, 409, "slug ocupado")
    eq(http(srv, "POST", "/api/pastes", {"slug": "ocupado"}).status, 409, "crear ocupado")


def t5_validacion(srv, tmp):
    create(srv, "val", "a")
    eq(http(srv, "PUT", "/api/pastes/val", {"content": 5}).status, 400, "content numérico")
    r = http(srv, "PUT", "/api/pastes/val", json.dumps({"content": "b"}),
             headers={"Content-Type": "text/plain"})
    eq(r.status, 400, "JSON con text/plain")
    eq(http(srv, "PUT", "/api/pastes/val", b"{no json",
            headers={"Content-Type": "application/json"}).status, 400, "JSON roto")
    eq(http(srv, "PUT", "/api/pastes/val", {"content": "x" * (513 * 1024)}).status, 413, "> 512 KB")
    eq(http(srv, "POST", "/p/val", "x" * (513 * 1024)).status, 413, "> 512 KB por /p")
    eq(http(srv, "POST", "/p/val", "").status, 400, "body vacío")
    eq(http(srv, "GET", "/p/mal%20slug").status, 400, "slug inválido")
    big = os.path.join(tmp, "big.bin")
    with open(big, "wb") as f:
        f.truncate(17 * 1024 * 1024)
    eq(http(srv, "POST", "/o/val", open(big, "rb").read()).status, 413, "> 16 MB (urllib)")
    out = subprocess.run(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-H",
                          f"X-Token: {TOKEN}", "--data-binary", f"@{big}", f"{srv.base}/o/val"],
                         capture_output=True, text=True, timeout=30)
    eq(out.stdout, "413", "> 16 MB (curl, Expect: 100-continue)")
    out = subprocess.run(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-H",
                          f"X-Token: {TOKEN}", "-H", "Transfer-Encoding: chunked",
                          "--data-binary", "hola", f"{srv.base}/p/val"],
                         capture_output=True, text=True, timeout=30)
    eq(out.stdout, "411", "chunked → 411")
    eq(http(srv, "GET", "/p/val").text, "a", "nada cambió")
    eq(http(srv, "GET", "/api/config").status, 200, "el servidor sigue vivo")


def t6_historial(srv, tmp):
    create(srv, "hist", "v1")
    http(srv, "POST", "/p/hist", "v2")
    http(srv, "POST", "/p/hist", "v3")
    eq(http(srv, "GET", "/p/hist?rev=1").text, "v1", "rev 1")
    eq(http(srv, "GET", "/p/hist?rev=2").text, "v2", "rev 2")
    r = http(srv, "DELETE", "/api/pastes/hist/history")
    eq((r.status, r.json()["history_count"], r.json()["content"]), (200, 0, "v3"), "purga")
    eq(http(srv, "GET", "/p/hist?rev=1").status, 404, "rev purgada")


def t7_concurrencia(srv, tmp):
    errs = []

    def post(i):
        r = http(srv, "POST", f"/p/race{i}", f"echo {i}")
        if r.status != 200:
            errs.append((i, r.status))

    ts = [threading.Thread(target=post, args=(i,)) for i in range(40)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    eq(errs, [], "errores")
    with open(srv.data, encoding="utf-8") as f:
        db = json.load(f)
    eq(sum(1 for k in db["pastes"] if k.startswith("race")), 40, "guardados en disco")
    for i in (0, 17, 39):
        eq(http(srv, "GET", f"/p/race{i}").text, f"echo {i}", f"race{i}")


def t8_runners(srv, tmp):
    create(srv, "run", "echo hola ñ\necho adiós")
    key = key_of(srv, "run")
    for ext, shell in (("sh", "bash"), ("ps1", "powershell"), ("cmd", "cmd")):
        r = http(srv, "GET", f"/r/run.{ext}")
        eq((r.status, r.headers["X-Rev"], r.headers["X-Shell"]), (200, "1", shell), ext)
        ok(f"/o/run?rev=1&c={key}" in r.text, f"{ext}: URL de salida con la clave")
        ok(TOKEN not in r.text, f"{ext}: el runner no debe llevar el token")
        ok(f"{HOST}:{srv.port}" in r.text, f"{ext}: base URL")
    ps = http(srv, "GET", "/r/run.ps1").body
    ok(all(b < 128 for b in ps), ".ps1 no es ASCII puro")
    cmd = http(srv, "GET", "/r/run.cmd").body
    ok(b"\r\n" in cmd and cmd.count(b"\n") == cmd.count(b"\r\n"), ".cmd sin CRLF")
    r = http(srv, "GET", "/r/run", headers={"User-Agent": "Mozilla/5.0 (Windows) WindowsPowerShell/5.1"})
    eq(r.headers["X-Shell"], "powershell", "detección por User-Agent")
    eq(http(srv, "GET", "/r/run", headers={"User-Agent": "curl/8"}).headers["X-Shell"], "bash", "UA curl")
    t0 = time.time()
    r = http(srv, "GET", "/r/run.sh?after=1&wait=1")
    eq((r.status, r.body, r.headers["X-Rev"]), (204, b"", "1"), "long-poll sin novedades")
    ok(time.time() - t0 >= 0.9, "wait=1 no esperó")
    eq(http(srv, "GET", "/r/run.sh?after=0").status, 200, "after < rev")
    eq(http(srv, "GET", "/r/run.exe").status, 404, "extensión desconocida")
    eq(http(srv, "GET", "/r/run.sh?rev=9").status, 404, "rev inexistente")
    create(srv, "vacio", "")
    eq(http(srv, "GET", "/r/vacio.sh").status, 409, "canal vacío")
    eq(http(srv, "GET", "/w/run.cmd").status, 400, "watch cmd")
    for ext in ("sh", "ps1"):
        r = http(srv, "GET", f"/w/run.{ext}")
        ok(r.status == 200 and f"/r/run.{ext}?c={key}&i=1" in r.text and TOKEN not in r.text, f"watch {ext}")
        r = http(srv, "GET", f"/w/run.{ext}?direct=1")
        ok(r.status == 200 and f"/r/run.{ext}?c={key}&i=0" in r.text and "directo" in r.text, f"watch directo {ext}")
    r = http(srv, "GET", "/r/run.sh?i=0")
    ok("Ejecutar?" not in r.text, "runner con i=0 no pregunta")
    # oneliners
    o = http(srv, "GET", "/api/pastes/run/oneliners").json()
    ok(o["bash"]["direct"].startswith("bash -c") and o["cmd"]["watch"] is None, "oneliners")
    ok(TOKEN not in json.dumps(o), "los oneliners no deben llevar el token")
    eq(o["bash"]["direct"], f"bash -c \"$(curl -fsS '{srv.base}/r/run.sh?c={key}')\"", "oneliner bash")
    eq(o["bash"]["watch_direct"], f"bash -c \"$(curl -fsS '{srv.base}/w/run.sh?c={key}&direct=1')\"",
       "oneliner watch directo")
    ok(all(key in v for sh in o.values() for v in sh.values() if v), "todos los oneliners llevan la clave")
    ok(o["powershell"]["watch_direct"].endswith(f"/w/run.ps1?c={key}&direct=1' | iex") and
       o["cmd"]["watch_direct"] is None, "watch directo ps/cmd")
    # direcciones del servidor: RELAY_PUBLIC_URL primero; los oneliners pueden usar otra (VPN…)
    addrs = http(srv, "GET", "/api/config").json()["addresses"]
    eq(addrs[0], {"url": "http://relay.example:8080", "kind": "public_url", "iface": None}, "RELAY_PUBLIC_URL primero")
    ok(all(a["kind"] in ("public_url", "lan", "tailscale_name", "tailscale", "vpn", "public", "virtual")
           and a["url"].startswith("http") for a in addrs), f"direcciones: {addrs}")
    ok(not any(a["url"].startswith(("http://127.", "http://localhost")) for a in addrs), "sin loopback")
    vpn = "http://100.101.102.103:5000"
    o = http(srv, "GET", f"/api/pastes/run/oneliners?base={vpn}").json()
    ok(all(f"'{vpn}/" in v or f'"{vpn}/' in v for sh in o.values() for v in sh.values() if v), "oneliners con ?base=")
    for bad in ("http://x'y", "http://a b", "ftp://x", "http://x/ruta", "javascript:alert(1)"):
        eq(http(srv, "GET", "/api/pastes/run/oneliners?base=" + urllib.parse.quote(bad, safe="")).status,
           400, f"base inválida {bad!r}")
    env = dict(os.environ, RELAY_URL=srv.base, RELAY_TOKEN=TOKEN)
    p = subprocess.run([os.path.join(ROOT, "bin", "relay"), "oneliner", "run", "bash", "watch", "--base",
                        "http://laptop.tail1234.ts.net:5000"], capture_output=True, env=env, timeout=10)
    ok(p.returncode == 0 and b"'http://laptop.tail1234.ts.net:5000/w/run.sh?c=" in p.stdout, f"relay oneliner --base: {p.stdout!r}")
    # oneliners antiguos (con ?k=TOKEN) siguen funcionando
    eq(http(srv, "GET", f"/r/run.sh?k={TOKEN}", auth=False).status, 200, "oneliner antiguo")
    # cambiar la clave invalida los oneliners anteriores
    eq(http(srv, "POST", "/api/pastes/run/key", auth=False).status, 401, "cambiar clave sin token")
    nueva = http(srv, "POST", "/api/pastes/run/key").json()["key"]
    ok(nueva != key, "clave nueva")
    eq(http(srv, "GET", f"/r/run.sh?c={key}", auth=False).status, 404, "clave vieja rechazada")
    eq(http(srv, "GET", f"/r/run.sh?c={nueva}", auth=False).status, 200, "clave nueva aceptada")
    ok(nueva in http(srv, "GET", "/api/pastes/run/oneliners").text, "oneliners con la clave nueva")
    # renombrar el canal conserva la clave
    eq(http(srv, "PUT", "/api/pastes/run", {"slug": "run2"}).status, 200, "renombrar")
    eq(http(srv, "GET", f"/r/run2.sh?c={nueva}", auth=False).status, 200, "clave tras renombrar")
    eq(http(srv, "PUT", "/api/pastes/run2", {"slug": "run"}).status, 200, "renombrar de vuelta")


def t9_longpoll(srv, tmp):
    create(srv, "lp", "echo long-poll")
    got = {}

    def waiter():
        got["o"] = http(srv, "GET", "/o/lp?wait=10", timeout=20)

    def api_waiter():
        got["api"] = http(srv, "GET", "/api/pastes/lp/runs?after=0&wait=10", timeout=20)

    ts = [threading.Thread(target=waiter), threading.Thread(target=api_waiter)]
    for t in ts:
        t.start()
    time.sleep(0.5)
    ok(all(t.is_alive() for t in ts), "los long-poll no esperaron")
    bash_run(srv, "lp")
    for t in ts:
        t.join(15)
    r = got["o"]
    eq((r.status, r.text, r.headers["X-Run"], r.headers["X-Exit"]),
       (200, "long-poll\n", "1", "0"), "/o long-poll")
    d = got["api"].json()
    eq((len(d["runs"]), d["runs"][0]["output"], d["rev"]), (1, "long-poll\n", 1), "API long-poll")
    eq(http(srv, "GET", "/o/lp?wait=1").status, 204, "/o sin novedades")
    eq(http(srv, "GET", "/api/pastes/lp/runs?after=1&wait=1").json()["runs"], [], "API sin novedades")


def t10_e2e_bash(srv, tmp):
    create(srv, "e2e", "echo 'hola ñandú'\necho a-stderr >&2\nexit 3")
    p = bash_run(srv, "e2e")
    eq(p.returncode, 3, "exit local")
    ok("hola ñandú" in p.stdout.decode(), "salida local")
    r = http(srv, "GET", "/o/e2e")
    eq((r.headers["X-Exit"], r.headers["X-Rev"]), ("3", "1"), "cabeceras /o")
    ok("hola ñandú\n" in r.text and "a-stderr" in r.text, f"salida remota: {r.text!r}")
    run = http(srv, "GET", "/api/pastes/e2e/runs").json()["runs"][0]
    eq(run["exit"], 3, "run: exit")
    ok(run["ip"].startswith("127.") and run["host"] and run["duration"] is not None, f"run: {run}")
    lst = http(srv, "GET", "/o/e2e/list").text.splitlines()
    ok(len(lst) == 3 and lst[2].split()[:3] == ["1", "3", "1"], f"/o/e2e/list: {lst}")
    eq(http(srv, "DELETE", "/o/e2e").status, 200, "borrar salidas")
    eq(http(srv, "GET", "/o/e2e").status, 404, "sin salidas")


def t11_t12_watch_y_relay_run(srv, tmp):
    """11: watch con dos revisiones · 12: `relay run` (mismo comando dos veces, timeout)."""
    create(srv, "w", "echo rev-uno")
    w = Watcher(srv, "w")
    try:
        wait_runs(srv, "w", 1)
        http(srv, "POST", "/p/w", "echo rev-dos")
        runs = wait_runs(srv, "w", 2)
        eq([r["output"] for r in reversed(runs)], ["rev-uno\n", "rev-dos\n"], "watch: dos runs")
        eq([r["rev"] for r in reversed(runs)], [1, 2], "watch: revisiones")
        # 12: relay run, el mismo comando dos veces → ambas se ejecutan
        relay = os.path.join(ROOT, "bin", "relay")
        env = dict(os.environ, RELAY_URL=srv.base, RELAY_TOKEN=TOKEN)
        for n in (3, 4):
            p = subprocess.run([relay, "run", "w", "--timeout", "30"], input=b"echo mismo\nexit 5\n",
                               capture_output=True, env=env, timeout=40)
            eq(p.returncode, 5, f"relay run #{n}: exit (stderr: {p.stderr.decode()[-300:]})")
            eq(p.stdout, b"mismo\n", f"relay run #{n}: salida")
        eq(len(wait_runs(srv, "w", 4)), 4, "relay run: 4 runs")
    finally:
        w.stop()
    # watch directo: ejecuta cada revisión sin preguntar
    create(srv, "wd", "echo directo-uno")
    w = Watcher(srv, "wd", direct=True)
    try:
        wait_runs(srv, "wd", 1)
        http(srv, "POST", "/p/wd", "echo directo-dos")
        runs = wait_runs(srv, "wd", 2)
        eq([r["output"] for r in reversed(runs)], ["directo-uno\n", "directo-dos\n"], "watch directo: runs")
        p = subprocess.run([relay, "run", "wd", "--timeout", "30"], input=b"exit 7\n",
                           capture_output=True, env=env, timeout=40)
        eq(p.returncode, 7, "relay run con watch directo")
        ok(w.answered == 0 and "¿Ejecutar?".encode() not in w.buf, "watch directo no debe preguntar")
    finally:
        w.stop()
    # al cambiar la clave, el watch avisa y termina (no se queda reintentando en silencio)
    create(srv, "wk", "echo antes")
    w = Watcher(srv, "wk", direct=True)
    try:
        wait_runs(srv, "wk", 1)
        http(srv, "POST", "/api/pastes/wk/key")
        http(srv, "POST", "/p/wk", "echo despues")
        w.wait_for("su clave cambió".encode(), 15)
        w.proc.wait(timeout=10)
        eq(len(http(srv, "GET", "/api/pastes/wk/runs").json()["runs"]), 1, "clave cambiada: no ejecuta más")
    finally:
        w.stop()
    # watch con sudo (como el askpass de moonshell), con un sudo falso en el PATH
    t11_sudo(srv, tmp)
    p = subprocess.run([relay, "run", "w", "--timeout", "2"], input=b"echo nadie\n",
                       capture_output=True, env=env, timeout=30)
    eq(p.returncode, 124, "sin watch → 124")
    # otros subcomandos
    p = subprocess.run([relay, "ls"], capture_output=True, env=env, timeout=10)
    ok(p.returncode == 0 and b"  w " in p.stdout, "relay ls")
    p = subprocess.run([relay, "oneliner", "w", "powershell", "watch"], capture_output=True, env=env)
    ok(p.returncode == 0 and b"irm '" in p.stdout, "relay oneliner")


FAKE_SUDO = r"""#!/usr/bin/env bash
# sudo falso para las pruebas: contraseña «secreto», ticket = archivo $FAKE_SUDO_DIR/ticket.
# -S lee la contraseña de stdin; -n falla si no hay ticket; sin ticket y sin -S usa
# $SUDO_ASKPASS (como el sudo real cuando no hay terminal); -k borra el ticket.
T="$FAKE_SUDO_DIR/ticket"; S=0; V=0; N=0
while [ $# -gt 0 ]; do
  case "$1" in -S) S=1 ;; -v) V=1 ;; -n) N=1 ;; -k) rm -f "$T"; exit 0 ;; -p) shift ;; -A) ;; *) break ;; esac
  shift
done
echo "$*" >>"$FAKE_SUDO_DIR/log"
if [ ! -f "$T" ]; then
  if [ $S = 1 ]; then IFS= read -r pw
  elif [ $N = 1 ]; then echo "sudo: a password is required" >&2; exit 1
  elif [ -n "$SUDO_ASKPASS" ]; then pw=$("$SUDO_ASKPASS" "Password:"); echo askpass >>"$FAKE_SUDO_DIR/log"
  else echo "sudo: no tty and no askpass" >&2; exit 1; fi
  [ "$pw" = secreto ] || { echo "Sorry, try again." >&2; exit 1; }
  touch "$T"
fi
[ $V = 1 ] && exit 0
exec "$@"
"""


def t11_sudo(srv, tmp):
    """Watch con sudo: pide la contraseña una vez, los comandos usan sudo sin preguntar
    (ticket renovado o SUDO_ASKPASS) y al cerrar se borra la contraseña y se hace sudo -k."""
    fake = os.path.join(tmp, "fake-sudo")
    run_dir = os.path.join(tmp, "runtime")
    os.makedirs(fake)
    os.makedirs(run_dir, mode=0o700)
    with open(os.path.join(fake, "sudo"), "w") as f:
        f.write(FAKE_SUDO)
    os.chmod(os.path.join(fake, "sudo"), 0o755)
    env = dict(os.environ, PATH=fake + os.pathsep + os.environ["PATH"], FAKE_SUDO_DIR=fake,
               XDG_RUNTIME_DIR=run_dir)
    create(srv, "ws", "sudo -n echo con-sudo-n; sudo echo con-sudo")
    w = Watcher(srv, "ws", direct=True, sudo_password="secreto", env=env)
    try:
        w.wait_for("sudo listo".encode(), 10)
        sess = [d for d in os.listdir(run_dir) if d.startswith("relay-sudo.")]
        eq(len(sess), 1, "directorio privado de la sesión sudo")
        sd = os.path.join(run_dir, sess[0])
        eq(oct(os.stat(sd).st_mode & 0o777), "0o700", "permisos del directorio de la sesión")
        runs = wait_runs(srv, "ws", 1)
        eq(runs[0]["output"], "con-sudo-n\ncon-sudo\n", "comandos con sudo y sudo -n sin preguntar")
        eq(runs[0]["exit"], 0, "exit con sudo")
        # sin ticket (otro tty, caducado…): el sudo del comando usa SUDO_ASKPASS
        http(srv, "POST", "/p/ws", f"rm -f {fake}/ticket; sudo -A echo por-askpass")
        runs = wait_runs(srv, "ws", 2)
        ok("por-askpass" in runs[0]["output"], f"sudo por askpass: {runs[0]['output']!r}")
        eq(w.buf.count("contraseña de sudo".encode()), 1, "la contraseña se pide una sola vez")
        # cerrar (clave nueva → el watch termina): se borra la contraseña y sudo -k
        http(srv, "POST", "/api/pastes/ws/key")
        http(srv, "POST", "/p/ws", "echo fin")
        w.proc.wait(timeout=15)
        ok(not os.path.exists(sd), "al salir se borra la contraseña")
        ok(not os.path.exists(os.path.join(fake, "ticket")), "al salir se hace sudo -k")
    finally:
        w.stop()
    # contraseña incorrecta 3 veces → sigue sin sudo (no se guarda nada)
    w = Watcher(srv, "ws", direct=True, sudo_password="mala", env=env)
    try:
        w.wait_for("contraseña incorrecta".encode(), 10)
        ok(not [d for d in os.listdir(run_dir) if d.startswith("relay-sudo.")], "contraseña mala: nada guardado")
    finally:
        w.stop()
    # el oneliner con sudo solo existe para bash
    o = http(srv, "GET", "/api/pastes/ws/oneliners").json()
    ok("sudo=1" in o["bash"]["watch_sudo"] and "direct=1&sudo=1" in o["bash"]["watch_direct_sudo"]
       and o["powershell"]["watch_sudo"] is None and o["cmd"]["watch_sudo"] is None, "oneliners con sudo")
    p = subprocess.run([os.path.join(ROOT, "bin", "relay"), "oneliner", "ws", "bash", "watch", "--sudo"],
                       capture_output=True, env=dict(os.environ, RELAY_URL=srv.base, RELAY_TOKEN=TOKEN), timeout=10)
    ok(p.returncode == 0 and b"/w/ws.sh?c=" in p.stdout and b"sudo=1" in p.stdout, f"relay oneliner --sudo: {p.stdout!r}")


def t13_powershell(srv, tmp):
    pw = os.environ.get("RELAY_SMOKE_PWSH") or (shutil.which("pwsh") and "pwsh")
    if not pw:
        raise Skip("sin pwsh (usa RELAY_SMOKE_PWSH='nix shell nixpkgs#powershell -c pwsh')")
    create(srv, "ps", "Write-Output 'hola ñ'\nGet-Item /nonexistent\nWrite-Output 'sigue'")
    create(srv, "ps2", "Write-Output 'externo'\nbash -c 'exit 4'")
    create(srv, "ps3", "Write-Output 'antes del error'\nGet-Item -NoExiste x\nWrite-Output 'nunca'")

    def run(slug):
        cmd = f"{pw} -NoProfile -NonInteractive -c \"irm '{runner_cmd(srv, slug, 'ps1')}' | iex\""
        return subprocess.run(["bash", "-c", cmd], capture_output=True, timeout=600,
                              stdin=subprocess.DEVNULL)

    run("ps")
    r = http(srv, "GET", "/o/ps")
    eq(r.status, 200, "ps: hay salida")
    eq(r.headers["X-Exit"], "1", "ps: error no terminante → exit 1")
    ok("hola ñ" in r.text and "sigue" in r.text and "nonexistent" in r.text, f"ps: salida {r.text!r}")
    run("ps2")
    r = http(srv, "GET", "/o/ps2")
    eq(r.headers["X-Exit"], "4", "ps2: $LASTEXITCODE")
    ok("externo" in r.text, "ps2: salida")
    run("ps3")   # error terminante: no se debe perder la salida anterior
    r = http(srv, "GET", "/o/ps3")
    eq(r.headers["X-Exit"], "1", "ps3: exit")
    ok("antes del error" in r.text and "NoExiste" in r.text and "nunca" not in r.text, f"ps3: salida {r.text!r}")


class Chrome:
    """Chromium headless controlado por el protocolo DevTools (--remote-debugging-pipe:
    lee órdenes JSON terminadas en NUL por el fd 3 y responde por el fd 4)."""

    def __init__(self, exe, profile):
        import fcntl

        def high(fd):                       # fd >= 10: que no choque con 3 y 4 en el hijo
            new = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10)
            os.close(fd)
            return new

        cmd_r, self.cmd_w = map(high, os.pipe())
        self.res_r, res_w = map(high, os.pipe())
        self.proc = subprocess.Popen(       # bash coloca los extremos en los fd 3 y 4
            ["bash", "-c", f'exec 3<&{cmd_r} 4>&{res_w} {cmd_r}<&- {res_w}>&-; exec "$@"', "chrome",
             exe, "--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-pipe",
             f"--user-data-dir={profile}", "--window-size=1280,900", "about:blank"],
            pass_fds=(cmd_r, res_w), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True)
        os.close(cmd_r)
        os.close(res_w)
        self.buf, self.seq, self.events = b"", 0, []
        targets = self.send("Target.getTargets")["targetInfos"]
        page = next(t for t in targets if t["type"] == "page")
        self.session = self.send("Target.attachToTarget", targetId=page["targetId"],
                                 flatten=True)["sessionId"]
        self.send("Runtime.enable", session=True)
        self.send("Page.enable", session=True)

    def send(self, method, session=False, **params):
        self.seq += 1
        msg = {"id": self.seq, "method": method, "params": params}
        if session:
            msg["sessionId"] = self.session
        os.write(self.cmd_w, json.dumps(msg).encode() + b"\0")
        deadline = time.time() + 30
        while time.time() < deadline:
            while b"\0" in self.buf:
                raw, self.buf = self.buf.split(b"\0", 1)
                m = json.loads(raw)
                if m.get("id") == self.seq:
                    if "error" in m:
                        raise RuntimeError(f"{method}: {m['error']}")
                    return m.get("result", {})
                self.events.append(m)
            chunk = os.read(self.res_r, 1 << 16)
            if not chunk:
                raise RuntimeError("Chromium cerró el pipe")
            self.buf += chunk
        raise RuntimeError(f"{method}: sin respuesta")

    def eval(self, expr):
        r = self.send("Runtime.evaluate", session=True, expression=expr, returnByValue=True)
        return r.get("result", {}).get("value")

    def open(self, url, ready: str, timeout=15) -> str:
        """Navega y espera a que la expresión JS `ready` sea verdadera; devuelve el HTML."""
        self.events.clear()
        self.send("Page.navigate", session=True, url=url)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.eval(f"!!({ready})"):
                time.sleep(0.3)             # que terminen los renders en cola
                return self.eval("document.documentElement.outerHTML")
            time.sleep(0.2)
        raise AssertionError(f"{url}: la página no llegó a {ready!r}")

    def errors(self):
        out = []
        for e in self.events:
            if e.get("method") == "Runtime.exceptionThrown":
                out.append(e["params"]["exceptionDetails"].get("exception", {}).get("description")
                           or e["params"]["exceptionDetails"].get("text"))
            elif e.get("method") == "Runtime.consoleAPICalled" and e["params"]["type"] == "error":
                out.append(" ".join(str(a.get("value", a.get("description"))) for a in e["params"]["args"]))
        return out

    def screenshot(self, path):
        import base64
        data = self.send("Page.captureScreenshot", session=True, format="png")["data"]
        with open(path, "wb") as f:
            f.write(base64.b64decode(data))

    def close(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()
        os.close(self.cmd_w)
        os.close(self.res_r)


def t14_web(srv, tmp):
    exe = shutil.which("chromium") or shutil.which("google-chrome")
    if not exe:
        raise Skip("sin chromium")
    # canal más reciente con una salida, para que la web lo abra con el panel Ejecutar
    create(srv, "web", "echo desde-la-web")
    bash_run(srv, "web")
    code = http(srv, "POST", "/api/access", {"name": "visita-web"}, auth=False).json()["code"]
    loaded = "document.querySelector('.run-item') && document.querySelector('#access-pending .access-item')"
    owner = Chrome(exe, tempfile.mkdtemp(dir=tmp))
    try:
        # dueño (token → cookie): web editable + panel de accesos
        dom = owner.open(f"{srv.base}/?k={TOKEN}", loaded)
        eq(owner.errors(), [], "errores de consola (dueño)")
        eq(owner.eval("document.getElementById('code').value"), "echo desde-la-web", "contenido en el editor")
        # el navegador de pruebas está en inglés: la web sale en inglés y sus oneliners
        # llevan ?l=en porque el servidor de pruebas está en español
        key = key_of(srv, 'web')
        eq(owner.eval("document.documentElement.lang"), "en", "idioma por el navegador")
        for needle in ("Outputs (1)", "Copy one-liner", f"/r/web.sh?c={key}&amp;i=1&amp;l=en'",
                       "secret key", "Change key", "Clear outputs",
                       "People with access", "Waiting for approval (", code, "visita-web", "Accept",
                       "Create invitation", "🛡 Admin", "🌐 Español"):
            ok(needle in dom, f"la página no muestra {needle!r}")
        ok(owner.eval("!document.querySelector('.ro-badge') && !document.body.classList.contains('ro')"),
           "con token no debe estar en solo lectura")
        ok(owner.eval("!document.getElementById('btn-people').hidden"), "el admin ve el botón Personas")
        # elegir otra dirección del servidor (p. ej. una VPN) cambia el oneliner y se recuerda
        owner.eval("document.querySelectorAll('.tab')[1].click()")
        time.sleep(0.5)
        ok(owner.eval("[...document.querySelectorAll('#base-select option')].some(o => o.value === 'http://relay.example:8080')"),
           "selector de dirección con RELAY_PUBLIC_URL")
        owner.eval("const b = document.getElementById('base-select'); b.value = 'http://relay.example:8080';"
                   "b.dispatchEvent(new Event('change'))")
        deadline = time.time() + 5
        while "relay.example:8080/r/web.sh" not in (owner.eval("document.querySelector('.code-box').textContent") or "") \
                and time.time() < deadline:
            time.sleep(0.2)
        ok("relay.example:8080/r/web.sh" in owner.eval("document.querySelector('.code-box').textContent"),
           "el oneliner usa la dirección elegida")
        eq(owner.eval("localStorage.getItem('relay.base')"), "http://relay.example:8080", "dirección recordada")
        owner.eval("localStorage.removeItem('relay.base')")
        ok(int(owner.eval("document.getElementById('people-badge').textContent")) >= 1, "aviso de pendientes")
        # invitar desde el panel
        owner.eval("document.getElementById('btn-people').click();"
                   "document.getElementById('inv-name').value='Invitada';"
                   "document.getElementById('inv-role').value='editor';"
                   "document.getElementById('invite-form').requestSubmit()")
        deadline = time.time() + 10
        while not owner.eval("!!document.querySelector('.invite-box')") and time.time() < deadline:
            time.sleep(0.2)
        ok("/?k=" in owner.eval("document.querySelector('.invite-box pre').textContent"), "enlace de invitación en la web")
        ok(any(a["name"] == "Invitada" and a["role"] == "editor" for a in http(srv, "GET", "/api/access").json()["requests"]),
           "invitación creada desde la web")
        owner.eval("document.getElementById('people').close()")
        owner.screenshot(os.path.join(tmp, "web.png"))
        ok(os.path.getsize(os.path.join(tmp, "web.png")) > 10000, "captura vacía")
        # elegir español en el selector (se recuerda en este navegador)
        owner.eval("const s = document.querySelector('.lang-pick'); s.value = 'es'; s.dispatchEvent(new Event('change'))")
        time.sleep(1)
        dom = owner.open(f"{srv.base}/", loaded)
        eq(owner.eval("document.documentElement.lang"), "es", "idioma elegido")
        for needle in ("Salidas (1)", "Copiar oneliner", f"/r/web.sh?c={key}&amp;i=1'", "clave secreta de este canal",
                       "Personas con acceso", "Aceptar"):
            ok(needle in dom, f"en español, la página no muestra {needle!r}")
        eq(owner.errors(), [], "errores de consola (español)")
        # Una ejecución en vivo: aparece «en curso», su salida crece sola y al final, el resultado.
        def until(expr, what, timeout=10):
            deadline = time.time() + timeout
            while not owner.eval(expr) and time.time() < deadline:
                time.sleep(0.2)
            ok(owner.eval(expr), what)
        rid = _start(srv, "web", key)
        _chunk(srv, "web", key, rid, 0, b"parcial-1\n")
        until("!!document.querySelector('.run-item .exit-run')", "la web no muestra la ejecución en curso")
        pre = f"(document.querySelector('pre.run-out[data-run=\"{rid}\"]') || {{}}).textContent || ''"
        until(f"{pre}.includes('parcial-1')", "la web no muestra la salida parcial")
        _chunk(srv, "web", key, rid, 10, b"parcial-2\n")
        until(f"{pre}.includes('parcial-2')", "la salida no creció sola")
        _chunk(srv, "web", key, rid, 20, b"", end=1, x=0)
        until("!document.querySelector('.exit-run') && !!document.querySelector('.run-item.latest .exit-ok')",
              "al terminar no se ve el resultado")
        eq(owner.errors(), [], "errores de consola (en vivo)")
        # /ver con la cookie del dueño: solo lectura
        dom = owner.open(f"{srv.base}/ver", "document.querySelector('.run-item') && document.querySelector('.ro-badge')")
        eq(owner.errors(), [], "errores de consola (/ver)")
        ok(owner.eval("document.body.classList.contains('ro') && document.getElementById('code').readOnly"
                      " && getComputedStyle(document.getElementById('btn-save')).display === 'none'"),
           "/ver: no está en solo lectura")
        ok(owner.eval("document.getElementById('btn-people').hidden"), "/ver no muestra el panel Personas")
    finally:
        owner.close()
    # visitante: pantalla de acceso → solicita → el dueño aprueba → solo lectura
    guest = Chrome(exe, tempfile.mkdtemp(dir=tmp))
    try:
        dom = guest.open(f"{srv.base}/", "document.querySelector('.login-card')")
        ok("Request access" in dom and "Sign in to Relay" in dom and 'type="password"' in dom, "pantalla de acceso")
        ok(not guest.eval("document.querySelector('.run-item')"), "sin acceso no se ve nada")
        guest.eval("document.getElementById('req-name').value = 'invitado-web';"
                   "document.getElementById('req-form').requestSubmit()")
        deadline = time.time() + 10
        while not guest.eval("!!document.querySelector('.access-code')") and time.time() < deadline:
            time.sleep(0.2)
        gcode = guest.eval("document.querySelector('.access-code').textContent")
        req = [a for a in http(srv, "GET", "/api/access").json()["requests"] if a["name"] == "invitado-web"][0]
        eq(req["code"], gcode, "el código coincide en ambos lados")
        http(srv, "POST", f"/api/access/{req['id']}/approve")
        deadline = time.time() + 15        # la página recarga sola al aprobarse
        while not guest.eval("!!document.querySelector('.ro-badge') && !!document.querySelector('.run-item')") \
                and time.time() < deadline:
            time.sleep(0.3)
        ok(guest.eval("document.body.classList.contains('ro') && document.getElementById('code').readOnly"),
           "aprobado: web en solo lectura")
        eq(guest.eval("document.getElementById('code').value"), "echo desde-la-web", "el invitado ve el contenido")
        eq(guest.errors(), [], "errores de consola (invitado)")
    finally:
        guest.close()


def t16_i18n(srv, tmp):
    """Catálogos i18n/*.json: mismas claves, variables y plurales que en.json; toda clave usada
    existe; el idioma llega a la API, a los scripts remotos y al comando relay."""
    import glob
    cats = {os.path.basename(f)[:-5]: json.load(open(f, encoding="utf-8"))
            for f in glob.glob(os.path.join(ROOT, "i18n", "*.json"))}
    ok("en" in cats and len(cats) >= 2, f"catálogos: {sorted(cats)}")
    base = cats["en"]
    ph = lambda v: sorted(set(re.findall(r"\{(\w+)\}", json.dumps(v, ensure_ascii=False))))
    for code, cat in cats.items():
        eq(sorted(set(cat) - set(base)), [], f"{code}: claves que no están en en.json")
        eq(sorted(set(base) - set(cat)), [], f"{code}: faltan claves de en.json")
        for k, v in base.items():
            eq(ph(cat[k]), ph(v), f"{code}: variables de {k}")
            if isinstance(v, dict):
                ok(isinstance(cat[k], dict) and "other" in cat[k], f"{code}: plural de {k}")
            else:
                ok(isinstance(cat[k], str) and cat[k].strip(), f"{code}: {k} vacío")
        ok(cat.get("_meta.name"), f"{code}: _meta.name")
        bad = sorted({v for k in cat for v in ph(cat[k])} & {"key", "lang"})
        eq(bad, [], f"{code}: variables reservadas (chocan con tr(key, lang))")
    # toda clave literal usada en el código existe en en.json
    src = {f: open(os.path.join(ROOT, f), encoding="utf-8").read()
           for f in ("static/index.html", "app.py", "bin/relay")}
    used = set()
    used |= set(re.findall(r"\btn?\('([a-z_]+\.[a-z0-9_.]+)'", src["static/index.html"]))
    used |= set(re.findall(r'data-i18n(?:-ph|-title)?="([^"]+)"', src["static/index.html"]))
    used |= set(re.findall(r'\btr\("([a-z_]+\.[a-z0-9_.]+)"', src["app.py"]))
    used |= set(re.findall(r'(?:ApiError|err_response)\(\d+, "([a-z_]+\.[a-z0-9_.]+)"', src["app.py"]))
    used |= set(re.findall(r'\bm (cli\.[a-z_]+)', src["bin/relay"]))
    used |= set(re.findall(r'\bt\("(cli\.[a-z_]+)"', src["bin/relay"]))
    for pre, names in (("shell.", [f"{s}_{x}" for s in ("bash", "powershell", "cmd") for x in ("os", "help")]),
                       ("run.where_", ["bash", "powershell", "cmd"]),
                       ("run.sum_", [f"{a}_{b}" for a in ("once", "watch") for b in ("ask", "direct")]),
                       ("welcome.s", [f"{n}_{x}" for n in "123" for x in ("title", "body")]),
                       ("role.", ["viewer", "editor", "admin", "viewer_help", "editor_help", "admin_help"]),
                       ("msg.status_", ["400", "404", "409", "413"]), ("err.need_", ["editor", "admin"]),
                       ("cli.st_", ["pending", "approved", "denied"])):
        used |= {pre + n for n in names}
    used = {k for k in used if not k.endswith(("_", ".")) and k != "welcome.s"}   # prefijos de claves dinámicas
    ok(len(used) > 250, f"solo se encontraron {len(used)} claves usadas")
    eq(sorted(k for k in used if k not in base), [], "claves usadas que no existen en en.json")
    # API: lista de idiomas y catálogos
    idx = http(srv, "GET", "/i18n", auth=False).json()
    eq((idx["default"], sorted(l["code"] for l in idx["languages"])), ("es", sorted(cats)), "/i18n")
    eq(http(srv, "GET", "/i18n/en.json", auth=False).json()["side.title"], "Channels", "/i18n/en.json")
    eq(http(srv, "GET", "/i18n/xx.json", auth=False).status, 404, "idioma inexistente")
    # errores en el idioma pedido (cabecera, Accept-Language) o el del servidor
    eq(http(srv, "GET", "/api/pastes/nada").json()["error"], "no existe 'nada'", "error en el idioma del servidor")
    eq(http(srv, "GET", "/api/pastes/nada", headers={"X-Relay-Lang": "en"}).json()["error"],
       "'nada' doesn't exist", "error con X-Relay-Lang")
    eq(http(srv, "GET", "/api/pastes/nada", headers={"Accept-Language": "en-GB,en;q=0.9"}).json()["error"],
       "'nada' doesn't exist", "error con Accept-Language")
    eq(http(srv, "GET", "/api/pastes/nada", headers={"X-Relay-Lang": "fr"}).json()["error"],
       "no existe 'nada'", "idioma sin catálogo → el del servidor")
    # scripts remotos y oneliners
    create(srv, "idi", "echo hola")
    key = key_of(srv, "idi")
    ok("¿Ejecutar? [s/N]" in http(srv, "GET", f"/r/idi.sh?c={key}&i=1").text, "runner en español")
    ok("Run? [y/N]" in http(srv, "GET", f"/r/idi.sh?c={key}&i=1&l=en").text, "runner en inglés (?l=en)")
    ps = http(srv, "GET", f"/r/idi.ps1?c={key}&i=1").body
    ok(all(b < 128 for b in ps), ".ps1 en español sigue siendo ASCII")
    ok("&l=en" in http(srv, "GET", f"/w/idi.sh?c={key}&l=en").text, "el watch pasa el idioma al runner")
    o_es = http(srv, "GET", "/api/pastes/idi/oneliners").json()
    o_en = http(srv, "GET", "/api/pastes/idi/oneliners", headers={"X-Relay-Lang": "en"}).json()
    ok("l=" not in json.dumps(o_es) and all("&l=en" in v for sh in o_en.values() for v in sh.values() if v),
       "oneliners: ?l= solo si difiere del idioma del servidor")
    # comando relay
    env = dict(os.environ, RELAY_URL=srv.base, RELAY_TOKEN=TOKEN)
    relay = os.path.join(ROOT, "bin", "relay")
    for lang, want in (("en", b"unknown subcommand"), ("es", b"subcomando desconocido"), ("fr", b"unknown subcommand")):
        p = subprocess.run([relay, "nada"], capture_output=True, env=dict(env, RELAY_LANG=lang), timeout=10)
        ok(p.returncode == 2 and want in p.stderr, f"relay en {lang}: {p.stderr!r}")
    p = subprocess.run([relay, "get", "nada"], capture_output=True, env=dict(env, RELAY_LANG="en"), timeout=10)
    ok(b"doesn't exist" in p.stderr, f"relay pasa su idioma al servidor: {p.stderr!r}")


def t15_install(srv, tmp):
    home = os.path.join(tmp, "home")
    repo = os.path.join(home, "WS", "bin", "relay")
    os.makedirs(home)
    files = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0")
    for f in filter(None, files):
        if not os.path.exists(os.path.join(ROOT, f)):
            continue
        os.makedirs(os.path.dirname(os.path.join(repo, f)), exist_ok=True)
        shutil.copy2(os.path.join(ROOT, f), os.path.join(repo, f))
    env = dict(os.environ, HOME=home)
    p = subprocess.run([os.path.join(repo, "install.sh")], env=env, capture_output=True, timeout=60)
    eq(p.returncode, 0, "install.sh: " + p.stderr.decode())
    ok(not os.path.exists(os.path.join(repo, "env")), "install.sh creó env/")
    ok(not os.path.exists(os.path.join(repo, "requirements.txt")), "requirements.txt existe")
    eq(os.readlink(os.path.join(home, ".claude", "skills", "relay-remote")),
       os.path.join(repo, "skills", "relay-remote"), "enlace de la skill")
    relay = os.path.join(home, ".local", "bin", "relay")
    eq(os.readlink(relay), os.path.join(repo, "bin", "relay"), "enlace de relay")
    s = Server(os.path.join(tmp, "install-data.json"), cmd=[relay, "serve"])
    try:
        eq(http(s, "GET", "/api/config").status, 200, "relay serve responde")
        ok(s.proc.poll() is None, "relay serve sigue vivo")
    finally:
        s.stop()


def t17_datos_fuera_del_codigo(srv, tmp):
    # Instalado en un sitio de solo lectura (p. ej. la store de Nix), los datos van a
    # ${XDG_DATA_HOME}/relay; con RELAY_HOME, adonde diga. El cliente encuentra el token.
    app = os.path.join(tmp, "ro-app")
    files = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0")
    for f in filter(None, files):
        if f.endswith(".py") or f.startswith(("static/", "i18n/", "bin/")):
            os.makedirs(os.path.dirname(os.path.join(app, f)), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, f), os.path.join(app, f))
    for parent, dirs, _ in os.walk(app):
        os.chmod(parent, 0o555)
    try:
        for label, extra, expected in (
            ("XDG", {"RELAY_HOME": "", "XDG_DATA_HOME": os.path.join(tmp, "xdg")}, os.path.join(tmp, "xdg", "relay")),
            ("RELAY_HOME", {"RELAY_HOME": os.path.join(tmp, "home-data")}, os.path.join(tmp, "home-data")),
        ):
            s = Server(None, app_dir=app, env_extra=extra, token=None)
            try:
                token_file = os.path.join(expected, ".relay-token")
                ok(os.path.isfile(token_file), f"{label}: token en {expected}")
                eq(oct(os.stat(token_file).st_mode & 0o777), oct(0o600), f"{label}: permisos del token")
                env = dict(os.environ, RELAY_URL=s.base, **extra)
                env.pop("RELAY_TOKEN", None)
                p = subprocess.run([os.path.join(app, "bin", "relay"), "ls"], env=env,
                                   capture_output=True, timeout=30)
                eq(p.returncode, 0, f"{label}: relay ls con el token de {expected}: {p.stderr.decode()}")
            finally:
                s.stop()
        ok(not os.path.exists(os.path.join(app, ".relay-token")), "no escribe junto al código")
    finally:
        for parent, dirs, _ in os.walk(app):
            os.chmod(parent, 0o755)


def t19_tuneles(srv, tmp):
    """--tunnel tailscale (solo la tailnet) y --tunnel cloudflare (URL pública), con
    `tailscale` y `cloudflared` falsos: no hace falta red ni cuenta."""
    app = os.path.join(ROOT, "app.py")
    # 1) La regla de la tailnet, sin red: quién se atiende según IP local y remota.
    probe = r"""
import app
mine = {"100.100.1.2", "fd7a:115c:a1e0::1"}
cases = [("127.0.0.1", "127.0.0.1", True), ("::1", "::1", True),
         ("100.100.1.2", "100.90.3.4", True), ("100.100.1.2", "::ffff:100.90.3.4", True),
         ("fd7a:115c:a1e0::1", "fd7a:115c:a1e0::9", True),
         ("192.168.1.5", "192.168.1.9", False),        # red local
         ("100.100.1.2", "203.0.113.7", False),       # Internet por la IP de Tailscale
         ("192.168.1.5", "100.90.3.4", False),        # tailnet, pero por otra interfaz
         ("127.0.0.1", "100.90.3.4", False), ("basura", "127.0.0.1", False)]
bad = [c for c in cases if app.tailnet_allows(c[0], c[1], mine) != c[2]]
print(bad or "ok")
"""
    env = dict(os.environ, RELAY_HOME=os.path.join(tmp, "t19-probe"), RELAY_TOKEN=TOKEN)
    p = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=env, capture_output=True,
                       text=True, timeout=30)
    eq(p.stdout.strip(), "ok", f"tailnet_allows: {p.stderr[-500:]}")

    # 2) Tailscale: arranca con la IP y el nombre de `tailscale status` y corta la red local.
    # (Programas falsos en Python, llamados con este intérprete: sin /bin/sh, como en Nix.)
    fake_ts = os.path.join(tmp, "fake-tailscale.py")
    status = {"BackendState": "Running",
              "Self": {"DNSName": "smoke.tail0.ts.net.", "TailscaleIPs": ["100.100.1.2"]}}
    with open(fake_ts, "w") as f:
        f.write(f"print({json.dumps(status)!r})\n")
    ts_cmd = f"{sys.executable} {fake_ts}"
    s = Server(os.path.join(tmp, "t19-ts.json"), cmd=[sys.executable, app, "--tunnel", "tailscale"],
               env_extra={"RELAY_TAILSCALE": ts_cmd, "RELAY_HOST": "0.0.0.0", "RELAY_PUBLIC_URL": ""})
    try:
        ok("http://100.100.1.2:%d" % s.port in s.output(), "banner con la IP de Tailscale")
        cfg = http(s, "GET", "/api/config").json()
        eq(cfg["tunnel"]["mode"], "tailscale", "modo")
        urls = [(a["kind"], a["url"]) for a in cfg["addresses"]]
        eq(urls[:2], [("tailscale", f"http://100.100.1.2:{s.port}"),
                      ("tailscale_name", f"http://smoke.tail0.ts.net:{s.port}")], "direcciones")
        ok(all(k in ("tailscale", "tailscale_name") for k, _ in urls), f"solo tailnet: {urls}")
        create(s, "ts1", "echo hola")
        ol = http(s, "GET", "/api/pastes/ts1/oneliners", headers={"Host": f"localhost:{s.port}"}).json()
        ok(f"http://100.100.1.2:{s.port}/r/ts1.sh" in ol["bash"]["direct"], f"oneliner: {ol['bash']['direct']}")
        lan = None
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                u.connect(("10.255.255.255", 1))
                lan = u.getsockname()[0]
        except OSError:
            pass
        if lan and not lan.startswith("127."):
            req = urllib.request.Request(f"http://{lan}:{s.port}/api/config")
            try:
                _opener.open(req, timeout=5)
                raise AssertionError(f"la red local ({lan}) no debería llegar")
            except AssertionError:
                raise
            except Exception:
                pass                            # conexión cerrada sin respuesta
    finally:
        s.stop()
    # …y se niega a arrancar si Tailscale no está conectado.
    status["BackendState"] = "Stopped"
    with open(fake_ts, "w") as f:
        f.write(f"print({json.dumps(status)!r})\n")
    try:
        Server(os.path.join(tmp, "t19-ts2.json"), cmd=[sys.executable, app, "--tunnel", "tailscale"],
               env_extra={"RELAY_TAILSCALE": ts_cmd}).stop()
        raise AssertionError("arrancó con Tailscale parado")
    except RuntimeError as e:
        ok("Stopped" in str(e), f"mensaje de Tailscale parado: {e}")

    # 3) Cloudflare: lanza cloudflared, toma su URL, https detrás del túnel y lo cierra al salir.
    pidfile = os.path.join(tmp, "cf.pid")
    fake_cf = os.path.join(tmp, "fake-cloudflared.py")
    with open(fake_cf, "w") as f:
        f.write("import os, sys, time\n"
                f"open({pidfile!r}, 'w').write(str(os.getpid()))\n"
                f"open({pidfile + '.args'!r}, 'w').write(' '.join(sys.argv[1:]))\n"
                "print('INF |  https://smoke-test-tunnel.trycloudflare.com  |', file=sys.stderr, flush=True)\n"
                "time.sleep(300)\n")
    cf = "https://smoke-test-tunnel.trycloudflare.com"
    s = Server(os.path.join(tmp, "t19-cf.json"), cmd=[sys.executable, app, "--tunnel", "cloudflare"],
               env_extra={"RELAY_CLOUDFLARED": f"{sys.executable} {fake_cf}", "RELAY_TUNNEL_CHECK": "0"})
    try:
        deadline = time.time() + 10
        while time.time() < deadline and not (http(s, "GET", "/api/config").json()["tunnel"]["url"]
                                              and os.path.exists(pidfile + ".args")):
            time.sleep(0.1)
        cfg = http(s, "GET", "/api/config").json()
        eq(cfg["tunnel"]["url"], cf, "URL del túnel")
        eq(cfg["addresses"][0], {"url": cf, "kind": "cloudflare", "iface": None}, "primera dirección")
        with open(pidfile + ".args") as f:
            ok(f"--url http://{HOST}:{s.port}" in f.read(), "cloudflared apunta al servidor")
        create(s, "cf1", "echo hola")
        ol = http(s, "GET", "/api/pastes/cf1/oneliners", headers={"Host": f"localhost:{s.port}"}).json()
        ok(ol["bash"]["direct"].startswith(f"bash -c \"$(curl -fsS '{cf}/r/cf1.sh?"), ol["bash"]["direct"])
        # Lo que llega por el túnel (desde este equipo, con X-Forwarded-Proto) es https.
        tun = {"Host": "smoke-test-tunnel.trycloudflare.com", "X-Forwarded-Proto": "https",
               "Cf-Connecting-Ip": "203.0.113.50"}
        script = http(s, "GET", f"/r/cf1.sh?c={key_of(s, 'cf1')}", headers=tun, auth=False).text
        ok(f"{cf}/o/cf1" in script, "el runner devuelve la salida por https")
        r = http(s, "GET", f"/?k={TOKEN}", headers=tun, auth=False)
        ok("; Secure" in r.headers.get("Set-Cookie", ""), "cookie Secure por https")
        r = http(s, "GET", f"/?k={TOKEN}", auth=False)
        ok("Secure" not in r.headers.get("Set-Cookie", ""), "sin Secure por http")
        r = http(s, "POST", "/api/access", {"name": "remoto"}, headers=tun, auth=False)
        ok(r.status in (200, 201), f"pedir acceso por el túnel: {r.status}")
        ips = [a["ip"] for a in http(s, "GET", "/api/access").json()["requests"]]
        ok("203.0.113.50" in ips, f"IP real del cliente: {ips}")
        with open(pidfile) as f:
            cf_pid = int(f.read())
    finally:
        s.stop()
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            os.kill(cf_pid, 0)
            time.sleep(0.1)
        except ProcessLookupError:
            break
    else:
        os.kill(cf_pid, signal.SIGKILL)
        raise AssertionError("cloudflared siguió vivo al parar Relay")


# ── ejecución ─────────────────────────────────────────────────────────────────

class Skip(Exception):
    pass


def t18_mobile(srv, tmp):
    """Guardar con pantalla pequeña, escritura concurrente y pérdida de red."""
    exe = shutil.which("chromium") or shutil.which("google-chrome")
    if not exe:
        raise Skip("sin chromium")
    browser = Chrome(exe, tempfile.mkdtemp(dir=tmp))

    def wait(expr):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if browser.eval(expr):
                return
            time.sleep(.05)
        raise AssertionError(expr)

    def resize(w, h):
        browser.send("Emulation.setDeviceMetricsOverride", session=True, width=w, height=h,
                     mobile=True, deviceScaleFactor=2)
        wait(f"innerHeight === {h} && innerWidth === {w} && document.querySelector('.app').offsetHeight === {h}")

    def tap(selector):
        x, y = browser.eval(f"""(() => {{
          const r = document.querySelector('{selector}').getBoundingClientRect();
          return [r.x+r.width/2, r.y+r.height/2];
        }})()""")
        browser.send("Input.dispatchTouchEvent", session=True, type="touchStart", touchPoints=[dict(x=x, y=y)])
        browser.send("Input.dispatchTouchEvent", session=True, type="touchEnd", touchPoints=[])

    try:
        browser.send("Emulation.setTouchEmulationEnabled", session=True, enabled=True)
        browser.open(f"{srv.base}/?k={TOKEN}", "state.config && !document.getElementById('btn-people').hidden")
        resize(360, 640)
        tap('#btn-new')
        wait("state.isNew")
        browser.eval("""window.writeCode = value => {
          const code = document.getElementById('code');
          code.value = value;
          code.dispatchEvent(new Event('input'));
        }; writeCode('echo uno')""")
        for w, h in [(320, 568), (390, 844), (740, 360), (360, 340)]:
            resize(w, h)
            wait("""['code','btn-save'].every(id => {
              const el = document.getElementById(id), r = el.getBoundingClientRect();
              return r.height >= 40 && r.bottom <= innerHeight &&
                el.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
            })""")
        browser.eval("""window.realFetch = window.fetch;
          window.fetch = async (url, opts) => {
            if (opts?.method === 'POST') await new Promise(resolve => window.resumeSave = resolve);
            return realFetch(url, opts);
          }""")
        tap('#btn-save')
        wait("!!window.resumeSave")
        browser.eval("writeCode('echo dos'); resumeSave()")
        wait("!state.saving && state.activeId && state.dirty && state.tab === 'cmd'")
        url = '/api/pastes/' + browser.eval('state.activeId')
        eq(http(srv, 'GET', url).json()['content'], 'echo uno', 'primera versión')
        browser.eval("window.fetch = (u,o) => o?.method === 'PUT' ? Promise.reject(new TypeError('offline')) : realFetch(u,o)")
        tap('#btn-save')
        wait("document.getElementById('toast').classList.contains('err') && state.dirty && !state.saving")
        browser.eval("window.fetch = realFetch")
        tap('#btn-save')
        wait("!state.saving && !state.dirty")
        eq(http(srv, 'GET', url).json()['content'], 'echo dos', 'reintento')
        browser.open(srv.base, "state.activeId && document.getElementById('code').value === 'echo dos'")
        tap('#btn-channels')
        wait("document.querySelector('.sidebar').offsetHeight > 0")
        tap('.paste-item.active')
        wait("document.querySelector('.main').offsetHeight > 0")
    finally:
        browser.close()


# ── 20-22: salida en vivo y concurrencia en un canal ──────────────────────────

def _chunk(srv, slug, key, rid, off, data=b"", **kw):
    q = f"/o/{slug}/{rid}?c={key}&off={off}" + "".join(f"&{k}={v}" for k, v in kw.items())
    return http(srv, "POST", q, data, auth=False)


def _start(srv, slug, key, rev=1):
    r = http(srv, "POST", f"/o/{slug}/start?c={key}&rev={rev}&h=pc-prueba&u=yo", auth=False)
    eq(r.status, 200, f"start: {r.text}")
    return int(r.text)


def t20_salida_en_vivo(srv, tmp):
    """Protocolo de la salida en vivo contra un modelo: con trozos al azar (cortando
    caracteres UTF-8), reintentos, duplicados y reenvíos tardíos, lo que guarda el servidor
    es siempre el flujo original hasta el último byte contiguo; los huecos dan 409; el final
    es idempotente; la cola respeta MAX_OUTPUT; las ejecuciones sin noticias se pierden."""
    import random
    create(srv, "live", "echo x")
    key = key_of(srv, "live")
    rng = random.Random(20)                 # semilla fija: CI determinista
    atoms = ["a", "é", "✓", "日本", "\n", "línea ", "\r\n", "x" * 37, "🙂"]
    for case in range(40):
        stream = "".join(rng.choice(atoms) for _ in range(rng.randint(0, 60))).encode()
        rid = _start(srv, "live", key)
        cuts = sorted({rng.randint(0, len(stream)) for _ in range(rng.randint(0, 9))})
        bounds = [0] + cuts + [len(stream)]
        pieces = [(bounds[i], stream[bounds[i]:bounds[i + 1]]) for i in range(len(bounds) - 1)]
        have, sent = 0, []
        for off, data in pieces:
            for _ in range(rng.randint(1, 2)):          # reintento: el mismo trozo otra vez
                r = _chunk(srv, "live", key, rid, off, data)
                eq(r.status, 200, f"caso {case}: trozo")
                have = max(have, off + len(data))
                eq(int(r.headers["X-Offset"]), have, f"caso {case}: X-Offset")
            sent.append((off, data))
            if rng.random() < 0.35:                     # un reenvío tardío de algo ya guardado
                o, d = rng.choice(sent)
                eq(int(_chunk(srv, "live", key, rid, o, d).headers["X-Offset"]), have, "reenvío tardío")
            got = http(srv, "GET", f"/o/live/{rid}?from=0")
            eq(got.body, stream[:have], f"caso {case}: lo guardado es el flujo, sin duplicar")
            eq(got.headers["X-Running"], "1", "sigue en curso")
            mid = rng.randint(0, have)
            eq(http(srv, "GET", f"/o/live/{rid}?from={mid}").body, stream[mid:have], "desde un byte")
        r = _chunk(srv, "live", key, rid, have + 5, b"zz")
        eq((r.status, r.headers["X-Offset"]), (409, str(have)), f"caso {case}: hueco → 409")
        r = _chunk(srv, "live", key, rid, have, b"", end=1, x=case % 4, d=1.5)
        eq(r.status, 200, "final")
        for extra in (b"despues", b""):                 # final repetido y trozos tardíos: nada
            _chunk(srv, "live", key, rid, have, extra, end=1, x=99)
            _chunk(srv, "live", key, rid, 0, stream)
        r = http(srv, "GET", f"/o/live/{rid}")
        eq((r.body, r.headers["X-Running"], r.headers["X-Exit"]), (stream, "0", str(case % 4)),
           f"caso {case}: resultado final")
    # Cola: la salida guardada no pasa de MAX_OUTPUT (sin cortar un carácter), el total sí.
    rid = _start(srv, "live", key)
    big = ("ñ" * 100_000 + "\nfin\n").encode()        # ~200 KB × 3 > 256 KB
    off = 0
    for _ in range(3):
        _chunk(srv, "live", key, rid, off, big)
        off += len(big)
    _chunk(srv, "live", key, rid, off, b"", end=1, x=0)
    r = http(srv, "GET", f"/o/live/{rid}?from=0")
    tail = r.body
    ok(len(tail) <= 256 * 1024 and tail.endswith(b"\nfin\n"), f"cola: {len(tail)} bytes")
    eq(int(r.headers["X-Start"]) + len(tail), off, "X-Start + cola = total")
    tail.decode("utf-8")                                # no empieza a mitad de una ñ
    run = next(x for x in http(srv, "GET", "/api/pastes/live/runs").json()["runs"] if x["id"] == rid)
    ok(run["truncated"] and run["size"] == off, "truncated y size")
    # skip: el cliente se salta una salida enorme (solo vale la cola).
    rid = _start(srv, "live", key)
    eq(_chunk(srv, "live", key, rid, 1000, b"cola", skip=1).headers["X-Offset"], "1004", "skip")
    # Sin ?live, /o solo da ejecuciones terminadas (clientes viejos); con live, también en curso.
    eq(http(srv, "GET", "/o/live").headers["X-Running"], "0", "/o sin live: terminada")
    eq(http(srv, "GET", "/o/live?live=1").headers["X-Run"], str(rid), "/o?live=1: la en curso")
    # Seguir: el long-poll despierta con el siguiente trozo.
    got = {}
    t = threading.Thread(target=lambda: got.update(r=http(srv, "GET", f"/o/live/{rid}?from=1004&wait=10")))
    t.start()
    time.sleep(0.4)
    ok(t.is_alive(), "el seguimiento espera")
    t0 = time.time()
    _chunk(srv, "live", key, rid, 1004, b"+nuevo")
    t.join(5)
    eq(got["r"].body, b"+nuevo", "lo nuevo")
    ok(time.time() - t0 < 2, "despierta enseguida")
    # API para la web: ?since=V devuelve la que cambió (con su salida) y la versión nueva.
    v = http(srv, "GET", "/api/pastes/live/runs").json()["v"]
    _chunk(srv, "live", key, rid, 1010, b"!")
    d = http(srv, "GET", f"/api/pastes/live/runs?since={v}&wait=2").json()
    eq([(x["id"], x["running"], x["output"].endswith("+nuevo!")) for x in d["runs"]], [(rid, True, True)], "since")
    ok(d["v"] > v and rid in d["ids"], "v e ids")
    # Revisión exacta: con dos ejecuciones de revisiones distintas, cada una la suya.
    create(srv, "ex", "echo x")
    kx = key_of(srv, "ex")
    for rev in (7, 5):
        http(srv, "POST", f"/o/ex?c={kx}&rev={rev}&x=0", f"salida rev {rev}\n", auth=False)
    eq(http(srv, "GET", "/o/ex?rev=5&exact=1&after=0").text, "salida rev 5\n", "exact")
    eq(http(srv, "GET", "/o/ex?rev=5&after=0").text, "salida rev 7\n", "sin exact: rev 5 o posterior")
    # Ejecuciones perdidas: sin noticias durante RELAY_RUN_STALE s.
    s2 = Server(os.path.join(tmp, "t20-stale.json"), env_extra={"RELAY_RUN_STALE": "1"})
    try:
        create(s2, "st", "echo x")
        k2 = key_of(s2, "st")
        rid = _start(s2, "st", k2)
        _chunk(s2, "st", k2, rid, 0, b"algo")
        time.sleep(2.2)
        run = http(s2, "GET", "/api/pastes/st/runs").json()["runs"][0]
        eq((run["running"], run.get("lost"), run["exit"], run["output"]), (False, True, None, "algo"), "perdida")
        eq(_chunk(s2, "st", k2, rid, 4, b"tarde").status, 410, "trozo de una perdida")
    finally:
        s2.stop()


def _relay_env(srv, **extra):
    return dict(os.environ, RELAY_URL=srv.base, RELAY_TOKEN=TOKEN, RELAY_LANG="es", **extra)


def _relay_run(srv, slug, cmd, timeout=60):
    """`relay run` en segundo plano; devuelve el proceso (stdout = la salida remota)."""
    # El comando entra por un archivo, no por una tubería cerrada a mano: con stdin=PIPE
    # cerrado, communicate() de Python < 3.13 falla con «flush of closed file».
    with tempfile.TemporaryFile() as f:
        f.write(cmd.encode())
        f.seek(0)
        return subprocess.Popen([os.path.join(ROOT, "bin", "relay"), "run", slug, "--timeout", str(timeout)],
                                stdin=f, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=_relay_env(srv))


def _running(srv, slug):
    return [r for r in http(srv, "GET", f"/api/pastes/{slug}/runs").json()["runs"] if r.get("running")]


def _until(cond, timeout, what):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return
        time.sleep(0.1)
    raise AssertionError(what)


def t21_concurrencia_canal(srv, tmp):
    """Un watch no se atasca con un comando largo: las versiones siguientes empiezan y
    terminan antes, cada una con su salida (nunca mezcladas); no se salta ninguna revisión
    de `relay run` aunque lleguen seguidas; RELAY_JOBS limita cuántas a la vez; Ctrl+C las
    interrumpe con código 130 y su salida llega."""
    create(srv, "cc", "echo inicial")
    w = Watcher(srv, "cc", direct=True)
    try:
        wait_runs(srv, "cc", 1)
        a = _relay_run(srv, "cc", "echo A1; sleep 5; echo A2; exit 4")
        _until(lambda: _running(srv, "cc"), 15, "A no empezó")
        t0 = time.time()
        b = _relay_run(srv, "cc", "for i in 1 2 3; do echo B$i; done; exit 3")
        out_b, _ = b.communicate(timeout=30)
        ok(time.time() - t0 < 4, f"B esperó a A ({time.time() - t0:.1f}s): el watch se atascó")
        ok(a.poll() is None, "A debería seguir en curso mientras B termina")
        eq((b.returncode, out_b), (3, b"B1\nB2\nB3\n"), "B: su salida y su código")
        out_a, _ = a.communicate(timeout=30)
        eq((a.returncode, out_a), (4, b"A1\nA2\n"), "A: su salida y su código, sin mezclar")
        # Varias a la vez, cada una con lo suyo (salidas largas que se intercalan en el tiempo).
        ps = [_relay_run(srv, "cc", f"for i in $(seq 1 30); do echo p{n}-$i; sleep 0.0{n}; done; exit {n}")
              for n in (1, 2, 3)]
        for n, p in zip((1, 2, 3), ps):
            out, _ = p.communicate(timeout=60)
            eq((p.returncode, out.decode()), (n, "".join(f"p{n}-{i}\n" for i in range(1, 31))), f"run {n}")
        # Dos revisiones de `relay run` seguidas, antes de que el watch pregunte: las dos se ejecutan.
        before = len(http(srv, "GET", "/api/pastes/cc/runs").json()["runs"])
        r1 = http(srv, "POST", "/p/cc?bump=1", "echo cola-uno")
        r2 = http(srv, "POST", "/p/cc?bump=1", "echo cola-dos")
        runs = wait_runs(srv, "cc", min(before + 2, 10))
        got = {r["rev"]: r["output"] for r in runs}
        eq((got.get(int(r1.headers["X-Rev"])), got.get(int(r2.headers["X-Rev"]))),
           ("cola-uno\n", "cola-dos\n"), "ninguna revisión de relay run se salta")
    finally:
        w.stop()
    # RELAY_JOBS=1: de una en una (la rápida espera a la larga).
    create(srv, "cj", "echo inicial")
    w = Watcher(srv, "cj", direct=True, env=dict(os.environ, RELAY_JOBS="1"))
    try:
        wait_runs(srv, "cj", 1)
        a = _relay_run(srv, "cj", "sleep 2; echo larga")
        _until(lambda: _running(srv, "cj"), 15, "la larga no empezó")
        b = _relay_run(srv, "cj", "echo rapida")
        b.communicate(timeout=30)
        ok(a.poll() is not None, "con RELAY_JOBS=1 la rápida no puede terminar antes que la larga")
        w.wait_for("ya hay 1 ejecuciones en curso".encode(), 5)
        a.communicate(timeout=30)
    finally:
        w.stop()
    # Ctrl+C: interrumpe la ejecución en curso; su salida llega con 130; no queda nada vivo.
    create(srv, "cx", "echo inicial")
    w = Watcher(srv, "cx", direct=True)
    try:
        wait_runs(srv, "cx", 1)
        http(srv, "POST", "/p/cx?bump=1", "echo antes-del-corte; sleep 37.5; echo nunca")
        _until(lambda: any("antes-del-corte" in r["output"] for r in _running(srv, "cx")), 15, "no empezó")
        w.proc.stdin.write(b"\x03")
        w.proc.stdin.flush()
        _until(lambda: not _running(srv, "cx"), 15, "la ejecución sigue en curso tras Ctrl+C")
        run = http(srv, "GET", "/api/pastes/cx/runs").json()["runs"][0]
        eq((run["exit"], run["output"]), (130, "antes-del-corte\n"), "interrumpida: 130 y su salida")
        w.proc.wait(10)
        left = subprocess.run(["pgrep", "-f", "sleep 37.5"], capture_output=True, text=True).stdout
        eq(left.strip(), "", "nada vivo tras Ctrl+C")
    finally:
        w.stop()


def t22_relay_run_en_vivo(srv, tmp):
    """`relay run` imprime la salida según llega (antes de que termine) y sale con el código
    remoto; con varias ejecuciones de otras revisiones por medio, espera la SUYA."""
    create(srv, "rv", "echo inicial")
    w = Watcher(srv, "rv", direct=True)
    try:
        wait_runs(srv, "rv", 1)
        p = _relay_run(srv, "rv", "echo primera; sleep 4; echo segunda; exit 6")
        line = p.stdout.readline()
        t_line = time.time()
        eq(line, b"primera\n", "primera línea")
        rest = p.stdout.read()
        p.wait(30)
        ok(time.time() - t_line > 2.5, "la primera línea no llegó en vivo (llegó al final)")
        eq((rest, p.returncode), (b"segunda\n", 6), "el resto y el código")
    finally:
        w.stop()
    # Sin watch: llegan antes las salidas de una revisión posterior; `relay run` espera la suya.
    create(srv, "rx", "echo x")
    kx = key_of(srv, "rx")
    p = _relay_run(srv, "rx", "echo mia", timeout=30)
    _until(lambda: http(srv, "GET", "/p/rx").headers.get("X-Rev") == "2", 10, "relay run no escribió")
    http(srv, "POST", "/p/rx?bump=1", "echo otra")             # rev 3, de otro
    http(srv, "POST", f"/o/rx?c={kx}&rev=3&x=9", "salida de la rev 3\n", auth=False)
    time.sleep(0.5)
    ok(p.poll() is None, "relay run tomó la salida de otra revisión")
    http(srv, "POST", f"/o/rx?c={kx}&rev=2&x=0", "salida de la rev 2\n", auth=False)
    out, _ = p.communicate(timeout=20)
    eq((out, p.returncode), (b"salida de la rev 2\n", 0), "la suya")


TESTS = [("1", "migración", t1_migracion), ("2", "auth", t2_auth),
         ("3", "espacio de nombres único", t3_espacio_unico), ("4", "id inmutable", t4_id_inmutable),
         ("5", "validación", t5_validacion), ("6", "historial", t6_historial),
         ("7", "concurrencia", t7_concurrencia), ("8", "runners", t8_runners),
         ("9", "long-poll", t9_longpoll), ("10", "extremo a extremo (bash)", t10_e2e_bash),
         ("11-12", "watch + relay run", t11_t12_watch_y_relay_run),
         ("13", "PowerShell", t13_powershell), ("14", "web (Chromium)", t14_web),
         ("15", "install.sh", t15_install), ("16", "idiomas (i18n)", t16_i18n),
         ("17", "datos fuera del código (RELAY_HOME / XDG)", t17_datos_fuera_del_codigo),
         ("18", "editor móvil (Chromium)", t18_mobile), ("19", "túneles (tailscale / cloudflare)", t19_tuneles),
         ("20", "salida en vivo (protocolo)", t20_salida_en_vivo),
         ("21", "concurrencia en un canal", t21_concurrencia_canal),
         ("22", "relay run en vivo", t22_relay_run_en_vivo)]


def main() -> int:
    wanted = set(sys.argv[1:])
    sel = [t for t in TESTS if not wanted or wanted & set(t[0].split("-")) or t[0] in wanted]
    tmp = tempfile.mkdtemp(prefix="relay-smoke-")
    data = os.path.join(tmp, "pastes.json")
    srv = Server(data)
    srv.data = data
    failed = skipped = 0
    try:
        for num, name, fn in sel:
            t0 = time.time()
            try:
                fn(srv, tmp)
                print(f"  ✓ {num:>5}  {name}  ({time.time() - t0:.1f}s)")
            except Skip as e:
                skipped += 1
                print(f"  - {num:>5}  {name}: omitida ({e})")
            except Exception as e:
                failed += 1
                print(f"  ✗ {num:>5}  {name}: {e}")
                if not isinstance(e, AssertionError):
                    traceback.print_exc()
            if srv.proc.poll() is not None:
                print("el servidor se cayó:\n" + srv.output())
                return 1
    finally:
        srv.stop()
        if failed:
            print("\n── log del servidor ──\n" + srv.output()[-3000:])
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(sel) - failed - skipped} ok, {failed} fallidas, {skipped} omitidas")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
