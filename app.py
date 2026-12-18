"""
Relay — canales de comandos + pastebin de comandos para la red local.

Corre con:  python3 app.py       (muestra la URL con el token al arrancar)
Sin dependencias: solo la librería estándar de Python (>= 3.8).

Variables de entorno (todas opcionales):
  RELAY_PORT=5000       RELAY_HOST=0.0.0.0
  RELAY_TOKEN=...       fija el token (por defecto se genera y se guarda
                             en .relay-token, así los oneliners no caducan)
  RELAY_NOAUTH=1        desactiva el token (¡cualquiera en la LAN podrá
                             cambiar los comandos que ejecutas!)
  RELAY_HOME=dir        directorio de datos (pastes.json y .relay-token). Por defecto
                             junto a app.py si se puede escribir ahí (un clon); si no
                             (instalado con Nix…), ${XDG_DATA_HOME:-~/.local/share}/relay
  RELAY_DATA=ruta.json  archivo de datos (por defecto pastes.json en RELAY_HOME)
  RELAY_DEBUG=1         registra cada petición en la consola (sin el token)

Acceso por roles (lector < editor < admin):
  · lector: ve canales, historial y salidas, y copia oneliners
  · editor: además crea, edita y borra comandos y salidas
  · admin:  además aprueba solicitudes, invita, cambia roles y revoca accesos
Dos maneras de entrar, ambas con un rol que decide un admin:
  · pedir acceso en la web; un admin lo aprueba eligiendo el rol (o `relay access ok ID ROL`)
  · una invitación personal (/?k=INVITACIÓN o cabecera X-Token) que crea un admin
El token maestro (.relay-token, se muestra al arrancar) es el admin inicial.
Los runners (/r, /w) y el envío de salidas (POST /o/<slug>) no piden el token sino la
clave del canal (?c=CLAVE, la llevan sus oneliners). Sin ella responden 404 como si el
canal no existiera.

Rutas principales:
  /                      interfaz web (lo que permite el rol de quien entra)
  /ver                   interfaz web siempre en solo lectura
  /api/access            accesos (pedir, consultar, aprobar con rol, cambiar rol, revocar)
  /api/invites           invitaciones personales con rol (admin)
  /p/<slug>              leer / escribir / borrar contenido crudo (curl)
  /r/<slug>[.sh|.ps1|.cmd]  runner: script que ejecuta el comando y devuelve la salida
  /w/<slug>.sh|.ps1      watch: espera nuevas versiones y pregunta antes de cada una
                         (?direct=1: watch directo, las ejecuta sin preguntar)
  /o/<slug>              salidas de las ejecuciones
  /o/<slug>/start, /o/<slug>/<id>   salida en vivo: abrir, añadir trozos (?off=N), seguir
  /api/...               API JSON usada por la interfaz web
Ver README.md para los detalles.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shlex
import shutil
import ssl
import socket
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
import urllib.request
from datetime import datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote

# ── Configuración ─────────────────────────────────────────────────────────────

BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")


def _data_dir():
    """Where pastes.json and .relay-token live: $RELAY_HOME if set; else next to app.py
    when that's writable (a git clone, as always); else (a read-only install such as Nix)
    ${XDG_DATA_HOME:-~/.local/share}/relay."""
    env = os.environ.get("RELAY_HOME")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    if os.access(BASE_DIR, os.W_OK):
        return BASE_DIR
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(xdg, "relay")


DATA_DIR   = _data_dir()
os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
DATA_FILE  = os.environ.get("RELAY_DATA") or os.path.join(DATA_DIR, "pastes.json")
TOKEN_FILE = os.path.join(DATA_DIR, ".relay-token")
HOST       = os.environ.get("RELAY_HOST", "0.0.0.0")
PORT       = int(os.environ.get("RELAY_PORT", "5000"))
# Direcciones por las que otras PCs llegan al servidor y que no se pueden detectar
# (proxy, dominio, puerto redirigido…). Separadas por comas; van primero en la lista.
PUBLIC_URLS = [u.strip().rstrip("/") for u in os.environ.get("RELAY_PUBLIC_URL", "").split(",") if u.strip()]
DEBUG      = os.environ.get("RELAY_DEBUG") == "1"
NOAUTH     = os.environ.get("RELAY_NOAUTH") == "1"

MAX_HISTORY     = 20                # versiones anteriores guardadas por paste
MAX_KB          = 512               # tamaño máximo de un paste
MAX_RUNS        = 10                # ejecuciones guardadas por canal
RUN_STALE       = int(os.environ.get("RELAY_RUN_STALE") or 120)   # s sin noticias de una
                                    # ejecución en curso → «perdida» (los runners avisan cada 20 s)
MAX_QUEUE       = 50                # revisiones de `relay run` pendientes por canal
MAX_OUTPUT      = 256 * 1024        # bytes de salida guardados por ejecución (cola)
API_MAX_WAIT    = 30                # long-poll de la API web
RUNNER_MAX_WAIT = 60                # long-poll del modo watch
OUTPUT_MAX_WAIT = 300               # long-poll de /o/<slug>?wait=
ACCESS_TTL      = 3600              # s que duran las solicitudes pendientes o rechazadas
MAX_PENDING     = 20                # solicitudes pendientes a la vez (se descartan las viejas)
COOKIE_AGE      = 365 * 24 * 3600
ROLES           = ("viewer", "editor", "admin")      # de menos a más
ROLE_ALIAS      = {"lector": "viewer", "viewer": "viewer", "read": "viewer",
                   "editor": "editor", "write": "editor", "admin": "admin"}

SHELLS   = ("auto", "bash", "powershell", "cmd")


# ── Idiomas (i18n/<código>.json: clave → texto; el inglés es la base) ────────

I18N_DIR = os.path.join(BASE_DIR, "i18n")


def _load_catalogs() -> dict:
    cats = {}
    for f in sorted(os.listdir(I18N_DIR)):
        if f.endswith(".json"):
            with open(os.path.join(I18N_DIR, f), encoding="utf-8") as fh:
                cats[f[:-5]] = json.load(fh)
    if "en" not in cats:
        raise SystemExit("falta i18n/en.json (catálogo base)")
    return cats


CATALOGS = _load_catalogs()


def match_lang(tag) -> str | None:
    """'es-MX', 'es_ES.UTF-8', 'ES' → 'es' si hay catálogo; si no, None."""
    if not tag or not isinstance(tag, str):
        return None
    t = tag.split(".")[0].replace("_", "-").strip().lower()
    for cand in (t, t.split("-")[0]):
        if cand in CATALOGS:
            return cand
    return None


def _env_lang() -> str:
    for k in ("RELAY_LANG", "LC_ALL", "LC_MESSAGES", "LANG"):
        m = match_lang(os.environ.get(k))
        if m:
            return m
    return "en"


DEFAULT_LANG = _env_lang()      # consola, canal de bienvenida y peticiones sin idioma


def req_lang() -> str:
    """Idioma de la petición: ?l=, cabecera X-Relay-Lang, Accept-Language o el del servidor."""
    if getattr(_RequestProxy._local, "req", None) is None:
        return DEFAULT_LANG
    for cand in (request.args.get("l"), request.headers.get("X-Relay-Lang")):
        m = match_lang(cand)
        if m:
            return m
    for part in (request.headers.get("Accept-Language") or "").split(","):
        m = match_lang(part.split(";")[0])
        if m:
            return m
    return DEFAULT_LANG


class _Keep(dict):
    def __missing__(self, k):
        return "{" + k + "}"


def tr(key: str, lang: str | None = None, **kw) -> str:
    """Texto traducido; si falta en el idioma, el inglés; plurales {"one", "other"} con n=."""
    lang = lang or req_lang()
    v = CATALOGS.get(lang, {}).get(key)
    if v is None:
        v = CATALOGS["en"].get(key, key)
    if isinstance(v, dict):
        v = v.get("one") if kw.get("n") == 1 and "one" in v else v.get("other", "")
    return v.format_map(_Keep(kw))
RUN_EXT  = {"sh": "bash", "ps1": "powershell", "cmd": "cmd"}
SLUG_RE  = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
MAX_BODY = 16 * 1024 * 1024         # cuerpo máximo de una petición (la salida se recorta a MAX_OUTPUT)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Capa HTTP mínima (solo librería estándar) ─────────────────────────────────

class Request:
    """Lo que la app necesita de una petición (interfaz al estilo de request/args/headers)."""

    def __init__(self, handler: BaseHTTPRequestHandler):
        raw = handler.path.split("#", 1)[0]
        path, _, query = raw.partition("?")
        self.method = handler.command
        self.path = unquote(path) or "/"
        self.args = {k: v[0] for k, v in parse_qs(query, keep_blank_values=True).items()}
        self.headers = handler.headers          # insensible a mayúsculas; valores en Latin-1
        self.remote_addr = handler.client_address[0]
        self.host = handler.headers.get("Host") or f"localhost:{PORT}"
        # Detrás de un túnel (cloudflared, tailscale serve) la petición llega desde este mismo
        # equipo: solo entonces se cree lo que dice el proxy sobre el esquema y el cliente.
        self.scheme = "http"
        if _is_loopback(self.remote_addr):
            if (handler.headers.get("X-Forwarded-Proto") or "").lower() == "https":
                self.scheme = "https"
            real = (handler.headers.get("Cf-Connecting-Ip") or "").strip()
            if real and tunnel["mode"] == "cloudflare":
                self.remote_addr = real[:64]
        self.host_url = f"{self.scheme}://{self.host}/"
        self.cookies: dict = {}
        try:
            jar = SimpleCookie()
            jar.load(handler.headers.get("Cookie") or "")
            self.cookies = {k: m.value for k, m in jar.items()}
        except CookieError:
            pass
        self.body = b""
        self.body_read = False

    def read_body(self, rfile) -> None:
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            raise ApiError(411, "err.length_required")
        cl = self.headers.get("Content-Length")
        if cl is None:
            return
        try:
            n = int(cl)
        except ValueError:
            raise ApiError(400, "err.bad_length")
        if n < 0:
            raise ApiError(400, "err.bad_length")
        if n > MAX_BODY:
            raise ApiError(413, "err.too_large")
        self.body = rfile.read(n)
        if len(self.body) != n:
            raise ApiError(400, "err.incomplete")
        self.body_read = True

    def get_data(self, cache: bool = True, as_text: bool = False):
        return self.body.decode("utf-8", "replace") if as_text else self.body

    def get_json(self, silent: bool = True):
        """Solo con Content-Type: application/json (protección anti-CSRF); si no, None."""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if not (ctype == "application/json"
                or (ctype.startswith("application/") and ctype.endswith("+json"))):
            return None
        try:
            return json.loads(self.body)
        except ValueError:
            return None


class _RequestProxy:
    """`request` global por hilo (cada petición se atiende en su propio hilo)."""
    _local = threading.local()

    def __getattr__(self, name):
        return getattr(self._local.req, name)


request = _RequestProxy()


class Response:
    def __init__(self, body: bytes | str = b"", status: int = 200,
                 content_type: str = "text/plain; charset=utf-8", headers: dict | None = None):
        self.body = body.encode() if isinstance(body, str) else body
        self.status = status
        self.headers = {"Content-Type": content_type, **(headers or {})}
        self.cookies: list[str] = []


def json_response(obj, status: int = 200) -> Response:
    return Response(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), status,
                    "application/json")


def jsonify(*args, **kwargs) -> Response:
    return json_response(args[0] if args else kwargs)


def cookie(name: str, value: str) -> str:
    """Cookie de sesión; con Secure si la petición llegó por HTTPS (túnel de Cloudflare)."""
    return (f"{name}={value}; Max-Age={COOKIE_AGE}; Path=/; HttpOnly; SameSite=Strict"
            + ("; Secure" if request.scheme == "https" else ""))


def redirect(location: str) -> Response:
    return Response(b"", 302, headers={"Location": location})


class App:
    """Enrutador: lista de (regex, métodos, handler, pública). `<x>` = segmento sin '/'."""

    def __init__(self):
        self.routes: list = []

    def route(self, path: str, methods=("GET",), access: str | None = None):
        """access: "public", "read" o "write". Por defecto GET → read y el resto → write."""
        regex = re.compile("^" + re.sub(r"<(\w+)>", r"(?P<\1>[^/]+)", path) + "$")

        def deco(fn):
            self.routes.append((regex, tuple(methods), fn, access))
            return fn
        return deco

    def get(self, path, **kw):    return self.route(path, ("GET",), **kw)
    def post(self, path, **kw):   return self.route(path, ("POST",), **kw)
    def put(self, path, **kw):    return self.route(path, ("PUT",), **kw)
    def delete(self, path, **kw): return self.route(path, ("DELETE",), **kw)

    def dispatch(self, req: Request, rfile) -> Response:
        method = "GET" if req.method == "HEAD" else req.method
        allowed: set = set()
        for regex, methods, fn, access in self.routes:
            m = regex.match(req.path)
            if not m:
                continue
            allowed.update(methods)
            if method in methods:
                break
        else:
            if not allowed:
                return err_response(404, "err.not_found")
            resp = err_response(405, "err.method")
            resp.headers["Allow"] = ", ".join(sorted(allowed | ({"HEAD"} if "GET" in allowed else set())))
            return resp
        need = access or ("read" if method == "GET" else "write")
        if need != "public":
            have = current_role()
            if have == "none":
                return err_response(401, "err.auth")
            need_role = {"read": "viewer", "write": "editor", "admin": "admin"}[need]
            if ROLES.index(have) < ROLES.index(need_role):
                return err_response(403, "err.need_" + need_role)
        req.read_body(rfile)
        rv = fn(**m.groupdict())
        if isinstance(rv, tuple):        # (respuesta, status)
            resp, resp.status = rv[0], rv[1]
            return resp
        return rv


app = App()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Relay"
    sys_version = ""
    timeout = 300                       # socket inactivo (no afecta a los long-poll)

    def _handle(self):
        req = Request(self)
        _RequestProxy._local.req = req
        try:
            try:
                resp = app.dispatch(req, self.rfile)
            except ApiError as e:
                resp = err_response(e.status, e.key, **e.kw)
            except Exception:
                traceback.print_exc()
                resp = err_response(500, "err.internal")
            if not req.body_read:
                self._discard_body()
            self._send(resp, head=req.method == "HEAD")
        finally:
            _RequestProxy._local.req = None

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _handle

    def handle_expect_100(self):
        """Sin «100 Continue» si el cuerpo es demasiado grande: el cliente recibe el 413
        sin llegar a subirlo."""
        try:
            if int(self.headers.get("Content-Length") or 0) > MAX_BODY:
                return True
        except ValueError:
            pass
        return super().handle_expect_100()

    def _discard_body(self) -> None:
        """Descarta un cuerpo no leído (401, 404, 413…). Cerrar el socket con datos sin
        leer provoca un RST que puede hacer que el cliente pierda la respuesta."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return
        if n > MAX_BODY:
            self.close_connection = True
            if "100-continue" in (self.headers.get("Expect") or "").lower() or n > 4 * MAX_BODY:
                return                      # el cliente no lo mandará (o es enorme)
        while n > 0:
            chunk = self.rfile.read(min(n, 65536))
            if not chunk:
                self.close_connection = True
                return
            n -= len(chunk)

    def _send(self, resp: Response, head: bool) -> None:
        self.send_response(resp.status)
        for k, v in resp.headers.items():
            self.send_header(k, re.sub(r"[\r\n]+", " ", str(v)))
        for c in resp.cookies:
            self.send_header("Set-Cookie", c)
        no_body = resp.status == 204 or resp.status == 304 or resp.status < 200
        if not no_body:
            self.send_header("Content-Length", str(len(resp.body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if not head and not no_body:
            self.wfile.write(resp.body)

    def log_request(self, code="-", size="-"):
        if DEBUG:   # sin query: el token va en ?k=
            path = self.path.split("?", 1)[0]
            sys.stderr.write(f"{self.address_string()} {self.command} {path} {code}\n")

    def log_message(self, fmt, *args):
        if DEBUG:
            sys.stderr.write(f"{self.address_string()} {fmt % args}\n")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128            # cola de conexiones (el defecto, 5, se queda corto con long-poll)
    address_family = socket.AF_INET6 if ":" in HOST else socket.AF_INET

    def verify_request(self, request, client_address):
        """Con --tunnel tailscale solo se atiende a este equipo y a la tailnet: la conexión
        de cualquier otro (la red local, Internet) se cierra sin responder."""
        if tunnel["mode"] != "tailscale":
            return True
        try:
            local = request.getsockname()[0]
        except OSError:
            return False
        return tailnet_allows(local, client_address[0], tunnel["local_ips"])

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError, socket.timeout)):
            return                      # el cliente se fue (p. ej. cortó un long-poll)
        super().handle_error(request, client_address)


# ── Token ─────────────────────────────────────────────────────────────────────

def load_token() -> str | None:
    if NOAUTH:
        return None
    env = os.environ.get("RELAY_TOKEN")
    if env:
        if not TOKEN_RE.match(env):
            raise SystemExit("RELAY_TOKEN debe tener 8-128 caracteres [A-Za-z0-9_-]")
        return env
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            tok = f.read().strip()
        if TOKEN_RE.match(tok):
            return tok
    except FileNotFoundError:
        pass
    tok = secrets.token_urlsafe(12)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(tok + "\n")
    return tok


TOKEN = load_token()


def token_ok(candidate: str | None) -> bool:
    if TOKEN is None:
        return True
    return bool(candidate) and hmac.compare_digest(candidate.encode(), TOKEN.encode())


def request_token() -> str | None:
    return (request.args.get("k") or request.headers.get("X-Token")
            or request.cookies.get("relay_token"))


def key_ok(p: dict) -> bool:
    """Runners y envío de salidas: la clave del canal (?c= o X-Relay-Key) o el token."""
    c = request.args.get("c") or request.headers.get("X-Relay-Key")
    if c and p.get("key") and hmac.compare_digest(c.encode(), p["key"].encode()):
        return True
    return token_ok(request_token())


def keyed(slug: str) -> dict:
    """El canal si la clave es válida; si no, el mismo 404 que un canal inexistente
    (quien rastrea URLs no puede distinguir «no existe» de «clave incorrecta»)."""
    p = store.pastes.get(slug)
    if p is None or not key_ok(p):
        raise ApiError(404, "err.no_channel", slug=slug)
    return p


def current_access() -> dict | None:
    """El acceso aprobado de quien hace la petición: una invitación (?k=, X-Token) o la
    cookie relay_view (solicitud aprobada o invitación ya abierta en la web)."""
    with store.lock:
        for secret in (request_token(), request.cookies.get("relay_view")):
            a = find_access(secret)
            if a and a["status"] == "approved":
                a["last_seen"] = now()      # en memoria; se guarda con el próximo cambio
                return a
    return None


def current_role() -> str:
    """"admin" con el token maestro; si no, el rol del acceso aprobado; si no hay, "none"."""
    if token_ok(request_token()):
        return "admin"
    a = current_access()
    return a.get("role", "viewer") if a else "none"


def parse_role(v, default: str | None = None) -> str:
    if v is None and default:
        return default
    role = ROLE_ALIAS.get(str(v).strip().lower()) if isinstance(v, str) else None
    if role is None:
        raise ApiError(400, "err.bad_role")
    return role


# ── Errores ───────────────────────────────────────────────────────────────────

class ApiError(Exception):
    """Error HTTP con una clave del catálogo (se traduce al idioma de la petición)."""
    def __init__(self, status: int, key: str, **kw):
        super().__init__(key)
        self.status, self.key, self.kw = status, key, kw


def err_response(status: int, key: str, **kw) -> Response:
    """JSON {error} bajo /api/, texto plano en el resto; el mensaje sale del catálogo."""
    msg = tr(key, **kw)
    if request.path.startswith("/api/"):
        resp = json_response({"error": msg}, status)
    else:
        resp = Response(msg + "\n", status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ── Persistencia ──────────────────────────────────────────────────────────────

def slugify(text: str) -> str:
    slug = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", slug).strip("-").lower()
    return slug[:60] or "paste"


def unique_slug(base: str, pastes: dict, exclude: str | None = None) -> str:
    slug, n = base, 1
    while slug in pastes and slug != exclude:
        slug = f"{base[:74]}-{n}"
        n += 1
    return slug


class Store:
    """Base de datos en memoria + volcado atómico a JSON. Todo bajo un único lock."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.access_ver = 0                 # cambia con cada cambio en las solicitudes de acceso
        self.db = self._load()
        self.db.setdefault("access", {})    # solicitudes de acceso (no cuenta como migración)
        for a in self.db["access"].values():     # accesos de antes de los roles: lectores
            a.setdefault("role", "viewer")
            a.setdefault("kind", "request")

    # .. carga y migración ..
    def _load(self) -> dict:
        if not os.path.exists(self.path):
            db = {"pastes": {}, "runs": {}}
            db["pastes"]["welcome"] = new_paste("welcome", tr("srv.welcome_title", DEFAULT_LANG),
                                                "markdown", tr("srv.welcome", DEFAULT_LANG))
            self.db = db
            self.save()
            return db
        with open(self.path, encoding="utf-8") as f:
            db = json.load(f)
        if self._migrate(db):
            backup = f"{self.path}.bak-pre-migracion"
            if not os.path.exists(backup):
                shutil.copy2(self.path, backup)
            self.db = db
            self.save()
        return db

    @staticmethod
    def _migrate(db: dict) -> bool:
        changed = False
        if "runs" not in db:
            db["runs"] = {}
            changed = True
        pastes = db.setdefault("pastes", {})
        # Unificar espacios de nombres: 'slug__x' (curl) → 'x'
        for key in [k for k in pastes if k.startswith("slug__")]:
            p = pastes.pop(key)
            new = unique_slug(key[len("slug__"):] or "paste", pastes)
            pastes[new] = p
            changed = True
        for key, p in pastes.items():
            if p.get("id") != key:
                p["id"] = key
                changed = True
            hist = p.setdefault("history", [])
            for field, default in (("title", key), ("lang", "plain"), ("content", ""),
                                   ("shell", "auto"), ("run_seq", 0),
                                   ("created", now()), ("updated", now())):
                if field not in p:
                    p[field] = default
                    changed = True
            if not p.get("key"):
                p["key"] = new_key()
                changed = True
            if "rev" not in p:
                for i, h in enumerate(hist, 1):
                    h.setdefault("rev", i)
                p["rev"] = len(hist) + 1
                changed = True
        return changed

    def save(self) -> None:
        with self.lock:
            tmp = f"{self.path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.db, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            self.cond.notify_all()

    # .. accesos ..
    @property
    def pastes(self) -> dict:
        return self.db["pastes"]

    def runs(self, pid: str) -> list:
        return self.db["runs"].get(pid, [])

    def get(self, pid: str) -> dict:
        p = self.pastes.get(pid)
        if p is None:
            raise ApiError(404, "err.no_channel", slug=pid)
        return p


def new_key() -> str:
    """Clave de canal: va en sus oneliners y es lo único que abre /r, /w y POST /o."""
    return secrets.token_urlsafe(9)          # 12 caracteres [A-Za-z0-9_-], 72 bits


def new_paste(pid: str, title: str, lang: str, content: str, shell: str = "auto") -> dict:
    ts = now()
    return {"id": pid, "title": title, "lang": lang, "shell": shell, "content": content,
            "rev": 1, "run_seq": 0, "created": ts, "updated": ts, "history": [],
            "key": new_key()}


def _bump_same(p: dict) -> None:
    """Revisión nueva con el mismo contenido (para volver a ejecutarlo). La anterior queda en
    el historial con su número, para que un watch que va por detrás aún pueda pedirla."""
    if p["content"]:
        p["history"] = (p["history"] + [{"saved_at": p["updated"], "content": p["content"],
                                          "rev": p["rev"]}])[-MAX_HISTORY:]
    p["rev"] += 1


def set_content(p: dict, content: str) -> bool:
    """Actualiza el contenido guardando la versión anterior. Devuelve si cambió."""
    if content == p["content"]:
        return False
    if p["content"]:
        hist = p["history"]
        hist.append({"saved_at": p["updated"], "content": p["content"], "rev": p["rev"]})
        p["history"] = hist[-MAX_HISTORY:]
    p["content"] = content
    p["rev"] += 1
    return True


def next_rev(p: dict, after: int) -> int:
    """La revisión que ejecuta un watch que ya vio `after`: la más antigua de las que se
    pidieron ejecutar (`relay run`, ?bump=1) y aún no vio; si no hay, la última. Las
    ediciones normales intermedias se saltan, como siempre; las de `relay run`, nunca."""
    cands = [r for r in p.get("queue", []) if r > after and content_at_rev(p, r) is not None]
    return min(cands + [p["rev"]])


def content_at_rev(p: dict, rev: int) -> str | None:
    if rev == p["rev"]:
        return p["content"]
    for h in p["history"]:
        if h.get("rev") == rev:
            return h["content"]
    return None


store = Store(DATA_FILE)
_RUNS_V0 = max([r.get("v", 0) for rs in store.db["runs"].values() for r in rs] or [0])


# ── Validación ────────────────────────────────────────────────────────────────

def json_body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "err.json")
    return data


def opt_str(data: dict, key: str, maxlen: int | None = None) -> str | None:
    v = data.get(key)
    if v is None:
        return None
    if not isinstance(v, str):
        raise ApiError(400, "err.not_text", field=key)
    return v[:maxlen] if maxlen else v


def check_size(content: str) -> None:
    if len(content.encode()) > MAX_KB * 1024:
        raise ApiError(413, "err.over_kb", kb=MAX_KB)


def check_shell(shell: str | None) -> str | None:
    if shell is not None and shell not in SHELLS:
        raise ApiError(400, "err.bad_shell", shells=", ".join(SHELLS))
    return shell


def check_slug(slug: str) -> str:
    if not SLUG_RE.match(slug):
        raise ApiError(400, "err.bad_slug")
    return slug


def int_arg(name: str, default: int | None = None, maximum: int | None = None) -> int | None:
    raw = request.args.get(name)
    if raw in (None, ""):
        return default
    try:
        v = int(raw)
    except ValueError:
        raise ApiError(400, "err.not_int", name=name)
    if v < 0:
        raise ApiError(400, "err.negative", name=name)
    return min(v, maximum) if maximum is not None else v


# ── Serialización ─────────────────────────────────────────────────────────────

def summary(p: dict) -> dict:
    with store.lock:
        reap(p["id"])
    runs = store.runs(p["id"])
    last = runs[-1] if runs else None
    return {
        "id": p["id"], "title": p["title"], "lang": p["lang"], "shell": p["shell"],
        "content": p["content"], "created": p["created"], "updated": p["updated"],
        "rev": p["rev"], "history_count": len(p["history"]), "runs_count": len(runs),
        "last_run": ({"id": last["id"], "exit": last["exit"], "host": last["host"],
                      "at": last["at"], "running": bool(last.get("running")),
                      "lost": bool(last.get("lost"))} if last else None),
    }


def full(p: dict) -> dict:
    d = summary(p)
    d["history"] = list(p["history"])
    d["key"] = p.get("key")
    return d


# ── URLs y oneliners ──────────────────────────────────────────────────────────

def lan_ip() -> str | None:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))    # no envía nada; solo elige la interfaz
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return None


# ── Direcciones del servidor (para elegir cuál llevan los oneliners) ─────────

VPN_IF     = ("tailscale", "wg", "tun", "tap", "utun", "zt", "nordlynx", "proton", "ppp", "ipsec")
VIRTUAL_IF = ("docker", "br-", "veth", "virbr", "vboxnet", "vmnet", "lxc", "lxd", "cni", "flannel",
              "podman", "cali", "vEthernet")
CGNAT      = ipaddress.ip_network("100.64.0.0/10")          # Tailscale y otras VPN «carrier-grade»
KIND_ORDER = ("cloudflare", "public_url", "lan", "tailscale_name", "tailscale", "vpn", "public", "virtual")
BASE_RE    = re.compile(r"^https?://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?$")
_addr_cache: dict = {"at": 0.0, "list": []}


def _run(cmd: list) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _interfaces() -> list:
    """[(interfaz, ipv4)] con `ip` (Linux) o `ifconfig` (macOS/BSD); si no, la IP de salida."""
    out = []
    for line in _run(["ip", "-4", "-o", "addr", "show"]).splitlines():
        parts = line.split()
        if len(parts) > 3 and parts[2] == "inet":
            out.append((parts[1], parts[3].split("/")[0]))
    if not out:
        name = ""
        for line in _run(["ifconfig"]).splitlines():
            if line and not line[0].isspace():
                name = line.split(":")[0].split()[0]
            m = re.search(r"\binet (?:addr:)?(\d+\.\d+\.\d+\.\d+)", line)
            if m:
                out.append((name, m.group(1)))
    if not out and lan_ip():
        out.append(("", lan_ip()))
    return out


def _kind(iface: str, ip: str) -> str | None:
    a = ipaddress.ip_address(ip)
    if a.is_loopback or a.is_link_local:
        return None
    if iface.startswith("tailscale") or a in CGNAT:
        return "tailscale" if iface.startswith("tailscale") or not iface.startswith(VPN_IF) else "vpn"
    if iface.startswith(VPN_IF):
        return "vpn"
    if iface.startswith(VIRTUAL_IF):
        return "virtual"
    return "lan" if a.is_private else "public"


def _tailscale_name() -> str | None:
    """Nombre MagicDNS de esta máquina en Tailscale (no cambia aunque cambie la IP)."""
    try:
        d = json.loads(_run(["tailscale", "status", "--json"]) or "{}")
    except ValueError:
        return None
    name = ((d.get("Self") or {}).get("DNSName") or "").rstrip(".")
    return name if d.get("BackendState") == "Running" and name else None


def server_addresses() -> list:
    """[{url, kind, iface}] por orden de preferencia: configuradas, red local, Tailscale,
    otras VPN, públicas y virtuales (Docker, VMs). Se recalcula cada 30 s (una VPN puede
    conectarse con el servidor ya en marcha)."""
    turl = tunnel["url"]            # una sola lectura: el hilo del túnel puede cambiarla
    if time.time() - _addr_cache["at"] < 30 and _addr_cache.get("tunnel") == turl:
        return _addr_cache["list"]
    items = [{"url": u, "kind": "public_url", "iface": None} for u in PUBLIC_URLS]
    if tunnel["mode"] == "tailscale":     # el resto de direcciones están bloqueadas
        items.insert(0, {"url": turl, "kind": "tailscale", "iface": None})  # va sin MagicDNS
        if tunnel["name"]:
            items.insert(1, {"url": f"http://{tunnel['name']}:{PORT}", "kind": "tailscale_name", "iface": None})
        order = ("tailscale", "tailscale_name", "public_url")
    else:
        if tunnel["mode"] == "cloudflare" and turl:
            items.insert(0, {"url": turl, "kind": "cloudflare", "iface": None})
        primary = lan_ip()
        found = [(n, ip, _kind(n, ip)) for n, ip in _interfaces()]
        found.sort(key=lambda x: (x[1] != primary,))                # la IP de salida, primero
        ts = _tailscale_name() if any(k == "tailscale" for *_, k in found) else None
        if ts:
            items.append({"url": f"http://{ts}:{PORT}", "kind": "tailscale_name", "iface": None})
        items += [{"url": f"http://{ip}:{PORT}", "kind": k, "iface": n or None} for n, ip, k in found if k]
        order = KIND_ORDER
    seen, uniq = set(), []
    for it in sorted(items, key=lambda it: order.index(it["kind"])):
        if it["url"] not in seen:
            seen.add(it["url"])
            uniq.append(it)
    _addr_cache.update(at=time.time(), list=uniq, tunnel=turl)
    return uniq


# ── Túneles: llegar desde fuera de la red local ──────────────────────────────
#
#   --tunnel tailscale   seguro: solo los dispositivos de tu tailnet (WireGuard, cuentas de
#                        Tailscale). Ambos equipos necesitan Tailscale. La red local y el
#                        resto de Internet quedan bloqueados.
#   --tunnel cloudflare  rápido: una URL https://….trycloudflare.com pública, sin cuenta y
#                        sin instalar nada en la otra PC. Cualquiera con la URL llega a la
#                        web (el token, los roles y la clave de cada canal siguen protegiendo).

TUNNELS   = ("tailscale", "cloudflare")
TAILNET   = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
CF_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CF_MAX_WAIT = int(os.environ.get("RELAY_CF_MAX_WAIT") or 90)   # Cloudflare corta a los ~100 s
tunnel: dict = {"mode": "", "url": None, "ready": False, "proc": None, "local_ips": set(),
                "name": None, "error": None}


def _ip(addr: str):
    try:
        a = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return None
    return a.ipv4_mapped or a if a.version == 6 else a


def _is_loopback(addr: str) -> bool:
    a = _ip(addr)
    return bool(a and a.is_loopback)


def tailnet_allows(local: str, remote: str, local_ips) -> bool:
    """¿Se atiende la conexión `remote` → `local`? Desde este mismo equipo, siempre; si no,
    solo si entró por la IP de Tailscale de este equipo y viene de la tailnet."""
    lo, ro = _ip(local), _ip(remote)
    if lo is None or ro is None:
        return False
    if lo.is_loopback and ro.is_loopback:
        return True
    mine = {_ip(i) for i in local_ips}
    return lo in mine and any(ro in n for n in TAILNET)


def _tailscale_cmd() -> list:
    return shlex.split(os.environ.get("RELAY_TAILSCALE") or "tailscale")


def start_tailscale() -> None:
    """Comprueba que Tailscale está conectado y toma la IP y el nombre de este equipo."""
    L = DEFAULT_LANG
    out = _run(_tailscale_cmd() + ["status", "--json", "--peers=false"])
    if not out:
        raise SystemExit(tr("tun.ts_missing", L))
    try:
        d = json.loads(out)
    except ValueError:
        raise SystemExit(tr("tun.ts_missing", L))
    state = d.get("BackendState")
    me = d.get("Self") or {}
    ips = [i for i in (me.get("TailscaleIPs") or []) if _ip(i)]
    if state != "Running" or not ips:
        raise SystemExit(tr("tun.ts_down", L, state=state or "?"))
    v4 = [i for i in ips if ":" not in i]
    host = v4[0] if v4 else f"[{ips[0]}]"
    tunnel.update(mode="tailscale", url=f"http://{host}:{PORT}", ready=True,
                  local_ips=set(ips), name=(me.get("DNSName") or "").rstrip(".") or None)


def _cloudflared_cmd() -> list | None:
    """cloudflared: RELAY_CLOUDFLARED, el del PATH o, con Nix, `nix run nixpkgs#cloudflared`."""
    env = os.environ.get("RELAY_CLOUDFLARED")
    if env:
        return shlex.split(env)
    if shutil.which("cloudflared"):
        return ["cloudflared"]
    if shutil.which("nix"):
        return ["nix", "--extra-experimental-features", "nix-command flakes",
                "run", "nixpkgs#cloudflared", "--"]
    return None


def _edge_answers(url: str) -> bool:
    """¿Responde Relay por el túnel? Se pregunta al DNS público de Cloudflare (DoH) y se
    conecta a su red con el nombre del túnel: así no influye la caché DNS de este equipo,
    que guarda el «no existe» de los primeros segundos durante minutos."""
    host = url.split("//", 1)[1]
    ctx = ssl.create_default_context()
    try:
        q = urllib.request.Request(f"https://1.1.1.1/dns-query?name={host}&type=A",
                                   headers={"Accept": "application/dns-json"})
        with urllib.request.urlopen(q, timeout=10, context=ctx) as r:
            ans = [a["data"] for a in json.load(r).get("Answer") or [] if a.get("type") == 1]
        if not ans:
            return False
        with socket.create_connection((ans[0], 443), timeout=10) as raw:
            with ctx.wrap_socket(raw, server_hostname=host) as tls:
                tls.sendall(f"GET /i18n HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n"
                            "User-Agent: relay-tunnel-check\r\n\r\n".encode())
                head = tls.recv(64).decode("latin-1")
        return head.startswith("HTTP/1.1 200")
    except (OSError, ValueError, KeyError):
        return False


def _default_signals() -> None:
    """En el hijo, antes de exec: señales por defecto. Si Relay se arrancó ignorando SIGTERM
    o SIGINT (algunos lanzadores lo hacen), cloudflared lo heredaría y sobreviviría a Relay
    con el túnel público abierto."""
    import signal
    for name in ("SIGTERM", "SIGINT", "SIGHUP", "SIGQUIT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.SIG_DFL)


def start_cloudflare() -> None:
    """Abre un túnel rápido de Cloudflare hacia este servidor (en segundo plano)."""
    L = DEFAULT_LANG
    cmd = _cloudflared_cmd()
    if not cmd:
        raise SystemExit(tr("tun.cf_missing", L))
    target = "127.0.0.1" if HOST in ("0.0.0.0", "", "::") else HOST
    target = f"[{target}]" if ":" in target else target
    try:
        proc = subprocess.Popen(cmd + ["tunnel", "--no-autoupdate", "--url", f"http://{target}:{PORT}"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True, errors="replace",
                                start_new_session=True, preexec_fn=_default_signals)
    except OSError as e:
        raise SystemExit(tr("tun.cf_missing", L) + f" ({e})")
    tunnel.update(mode="cloudflare", proc=proc)
    global OUTPUT_MAX_WAIT, RUNNER_MAX_WAIT, API_MAX_WAIT     # ninguna espera más que el corte
    OUTPUT_MAX_WAIT = min(OUTPUT_MAX_WAIT, CF_MAX_WAIT)
    RUNNER_MAX_WAIT = min(RUNNER_MAX_WAIT, CF_MAX_WAIT)
    API_MAX_WAIT = min(API_MAX_WAIT, CF_MAX_WAIT)
    import atexit
    atexit.register(stop_tunnel)
    threading.Thread(target=_cloudflare_watch, args=(proc,), daemon=True).start()


def _cloudflare_watch(proc) -> None:
    L = DEFAULT_LANG
    tail = []
    for line in proc.stderr:
        tail = (tail + [line.rstrip()])[-15:]
        m = CF_URL_RE.search(line)
        if m and not tunnel["url"]:
            tunnel["url"] = m.group(0)
            q = f"/?k={TOKEN}" if TOKEN else "/"
            print(f"   {tr('srv.tunnel', L) + ':':<9}{tunnel['url']}{q}   {tr('tun.cf_checking', L)}",
                  flush=True)
            threading.Thread(target=_cloudflare_ready, daemon=True).start()
    rc = proc.wait()
    if tunnel["proc"] is proc:              # no lo cerramos nosotros: cloudflared terminó solo
        tunnel.update(url=None, ready=False, error=f"exit {rc}")
        print(tr("tun.cf_died", L, rc=rc) + ("\n   " + "\n   ".join(tail[-5:]) if tail else ""),
              file=sys.stderr, flush=True)


def _cloudflare_ready() -> None:
    L = DEFAULT_LANG
    if os.environ.get("RELAY_TUNNEL_CHECK") == "0":
        return
    url, start, warned = tunnel["url"], time.time(), False
    while tunnel["url"] == url:
        if _edge_answers(url):
            tunnel["ready"] = True
            print("   " + tr("tun.cf_ready", L, secs=int(time.time() - start)), flush=True)
            return
        if not warned and time.time() - start > 90:
            warned = True
            print("   " + tr("tun.cf_slow", L), file=sys.stderr, flush=True)
        time.sleep(5)


def stop_tunnel() -> None:
    proc, tunnel["proc"] = tunnel["proc"], None
    if proc and proc.poll() is None:
        kill = getattr(os, "killpg", None)
        try:
            kill(proc.pid, 15) if kill else proc.terminate()
            proc.wait(2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                kill(proc.pid, 9) if kill else proc.kill()
            except OSError:
                pass


def base_url() -> str:
    """URL con la que otras PCs llegan al servidor (evita 'localhost' en los oneliners):
    la del navegador; si es localhost, la del túnel, RELAY_PUBLIC_URL o la IP de la red local."""
    host = request.host
    name, _, port = host.rpartition(":") if host.count(":") == 1 else (host, "", "")
    if (name or host) in ("localhost", "127.0.0.1", "[::1]"):
        if tunnel["url"]:
            return tunnel["url"]
        if PUBLIC_URLS:
            return PUBLIC_URLS[0]
        ip = lan_ip()
        if ip:
            return f"http://{ip}:{port or PORT}"
    return request.host_url.rstrip("/")


def _url(base: str, path: str, **params) -> str:
    """URL para las otras PCs: nunca lleva el token; los runners se abren con la clave del canal."""
    q = [f"{k}={v}" for k, v in params.items() if v is not None]
    return f"{base}{path}" + ("?" + "&".join(q) if q else "")


def _lang_param(lang: str) -> str | None:
    """?l= solo cuando no es el idioma del servidor (los oneliners quedan cortos)."""
    return lang if lang != DEFAULT_LANG else None


def oneliners(slug: str, base: str, key: str, lang: str) -> dict:
    def sh(url):  return f"bash -c \"$(curl -fsS '{url}')\""
    def ps(url):  return f"irm '{url}' | iex"
    def cmd(url): return f'curl -fsSo "%TEMP%\\relay-{slug}.cmd" "{url}" && "%TEMP%\\relay-{slug}.cmd"'
    def u(kind, ext, **kw): return _url(base, f"/{kind}/{slug}.{ext}", c=key, **kw, l=_lang_param(lang))
    return {
        "bash": {"interactive": sh(u("r", "sh", i=1)),
                 "direct":      sh(u("r", "sh")),
                 "watch":       sh(u("w", "sh")),
                 "watch_direct": sh(u("w", "sh", direct=1)),
                 # sesión con sudo: pide la contraseña una vez (ver _watch_sudo_sh)
                 "watch_sudo":  sh(u("w", "sh", sudo=1)),
                 "watch_direct_sudo": sh(u("w", "sh", direct=1, sudo=1))},
        "powershell": {"interactive": ps(u("r", "ps1", i=1)),
                       "direct":      ps(u("r", "ps1")),
                       "watch":       ps(u("w", "ps1")),
                       "watch_direct": ps(u("w", "ps1", direct=1)),
                       "watch_sudo": None, "watch_direct_sudo": None},
        "cmd": {"interactive": cmd(u("r", "cmd", i=1)),
                "direct":      cmd(u("r", "cmd")),
                "watch":       None,
                "watch_direct": None,
                "watch_sudo": None, "watch_direct_sudo": None},
    }


# ── Runners (scripts que se sirven a las otras PCs) ──────────────────────────

def _sq(s: str) -> str:
    """Comilla simple segura para bash."""
    return "'" + s.replace("'", "'\\''") + "'"


def _ps(s: str) -> str:
    """Texto para PowerShell. El script es ASCII puro (PowerShell 5.1 decodifica text/plain
    como Latin-1): lo que no es ASCII va en base64 UTF-8."""
    if s.isascii():
        return "'" + s.replace("'", "''") + "'"
    b64 = base64.b64encode(s.encode()).decode()
    return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}')))"


def yes_keys(lang: str) -> str:
    """Teclas que cuentan como «sí» al confirmar: las del idioma (_meta.yes_keys) más y/Y."""
    return "".join(sorted(set(tr("_meta.yes_keys", lang) + "yY") - {"{", "}", "_"}))


def _ascii(s: str) -> str:
    """Para .cmd: sin acentos ni símbolos que la consola pueda mostrar mal."""
    for a, b in (("─", "-"), ("—", "-"), (" · ", " - "), ("¿", ""), ("¡", ""), ("«", '"'), ("»", '"'), ("“", '"'), ("”", '"')):
        s = s.replace(a, b)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[&|<>^%]", "", s)


def render_sh(slug: str, rev: int, content: str, interactive: bool, out_url: str, lang: str) -> str:
    """Runner de bash. La salida se ve en la terminal y va llegando al servidor mientras el
    comando corre: un proceso aparte manda cada segundo lo nuevo (POST /o/<slug>/<id>?off=N)
    y, al terminar, el último trozo con el código de salida. Si no se puede abrir la
    ejecución en vivo, manda todo al final como antes (POST /o/<slug>).

    El watch lo usa en dos pasos: RELAY_ASK_ONLY=1 solo pregunta (código 0 = sí) y
    RELAY_NO_ASK=1 ejecuta sin volver a preguntar; RELAY_TAG pone una etiqueta delante de
    cada línea en la terminal (ejecuciones a la vez). Se borran antes de ejecutar el comando.
    Compatible con bash 3.2 (macOS)."""
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    if not content.endswith("\n"):
        content += "\n"
    delim = "__RELAY_EOF_" + secrets.token_hex(6)
    while delim in content:
        delim = "__RELAY_EOF_" + secrets.token_hex(6)
    base, _, query = out_url.partition("?")
    confirm = ""
    cancel = _sq(tr("runner.cancelled", lang))
    if interactive:
        confirm = f"""\
  if [ -n "$__relay_ask" ]; then
    printf '\\033[36m%s\\033[0m\\n' {_sq(tr("runner.header", lang, slug=slug, rev=rev))} >&2
    printf '%s\\n' "$__relay_c" >&2
    printf '\\033[36m──\\033[0m\\n' >&2
    local __relay_a=''
    if ! read -r -p {_sq(tr("runner.ask", lang))} __relay_a </dev/tty; then echo >&2; echo {cancel} >&2; return 1; fi
    case "$__relay_a" in [{yes_keys(lang)}]*) ;; *) echo {cancel} >&2; return 1 ;; esac
  fi
"""
    return f"""\
# Relay runner · canal {slug} · rev {rev}
__relay_main() {{
  local __relay_u={_sq(out_url)} __relay_b={_sq(base)} __relay_q={_sq(query)}
  local __relay_c
  __relay_c=$(cat <<'{delim}'
{content}{delim}
)
  local __relay_ask=1 __relay_only="${{RELAY_ASK_ONLY:-}}" __relay_tag="${{RELAY_TAG:-}}"
  [ -n "${{RELAY_NO_ASK:-}}" ] && __relay_ask=""
  unset RELAY_ASK_ONLY RELAY_NO_ASK RELAY_TAG
{confirm}  [ -n "$__relay_only" ] && return 0
  local __relay_o __relay_rc __relay_t0=$SECONDS __relay_id="" __relay_sp="" __relay_max=262144
  local __relay_host="${{HOSTNAME:-$(uname -n 2>/dev/null)}}" __relay_user="${{USER:-$(id -un 2>/dev/null)}}"
  __relay_o=$(mktemp "${{TMPDIR:-/tmp}}/relay.XXXXXX") || return 1
  __relay_id=$(curl -fsS -m 15 -X POST -D "$__relay_o.h" -H "X-Host: $__relay_host" \\
      -H "X-User: $__relay_user" -H "X-Shell: ${{RELAY_SHELL:-bash}}" \\
      "$__relay_b/start?$__relay_q" 2>/dev/null | tr -cd '0-9')
  if [ -n "$__relay_id" ]; then
    __relay_max=$(tr -d '\\r' <"$__relay_o.h" | sed -n 's/^[Xx]-[Mm]ax-[Oo]utput: *//p' | tail -n 1)
    __relay_max=${{__relay_max:-262144}}
    printf '0' >"$__relay_o.off"
    ( __relay_beat=$SECONDS
      while [ ! -e "$__relay_o.stop" ]; do sleep 1; __relay_push; done ) >/dev/null 2>&1 &
    __relay_sp=$!
  fi
  trap ':' INT
  if [ -n "$__relay_tag" ]; then
    "${{RELAY_SHELL:-bash}}" -c "$__relay_c" 2>&1 | tee "$__relay_o" | __relay_label
  else
    "${{RELAY_SHELL:-bash}}" -c "$__relay_c" 2>&1 | tee "$__relay_o"
  fi
  __relay_rc=${{PIPESTATUS[0]}}
  trap - INT
  local __relay_sent="" __relay_try=0 __relay_r
  if [ -n "$__relay_id" ]; then
    : >"$__relay_o.stop"                    # sin esperarle: un envío suyo a medias o tardío
    kill "$__relay_sp" 2>/dev/null; wait "$__relay_sp" 2>/dev/null   # no duplica (offsets)
    while [ "$__relay_try" -lt 8 ]; do
      __relay_push end; __relay_r=$?
      case "$__relay_r" in 0) __relay_sent=1; break ;; 2) ;; 3) break ;; *) sleep 2 ;; esac
      __relay_try=$((__relay_try + 1))
    done
  fi
  if [ -z "$__relay_sent" ]; then          # sin ejecución en vivo (o se perdió): todo de una vez
    curl -fsS -m 30 -o /dev/null --data-binary @"$__relay_o" \\
      -H 'Content-Type: text/plain; charset=utf-8' \\
      -H "X-Exit: $__relay_rc" -H "X-Duration: $((SECONDS - __relay_t0))" \\
      -H "X-Host: $__relay_host" -H "X-User: $__relay_user" \\
      -H "X-Shell: ${{RELAY_SHELL:-bash}}" "$__relay_u" && __relay_sent=1
  fi
  if [ -n "$__relay_sent" ]; then
    printf '\\033[2m%s'{_sq(tr("runner.sent", lang, rc="%s"))}'\\033[0m\\n' "${{__relay_tag:+[$__relay_tag] }}" "$__relay_rc" >&2
  else
    printf '%s\\n' {_sq(tr("runner.send_fail", lang))} >&2
  fi
  rm -f "$__relay_o" "$__relay_o.h" "$__relay_o.off" "$__relay_o.stop" "$__relay_o.ph"
  return "$__relay_rc"
}}
# Manda lo nuevo desde el último byte confirmado ($1 = end: el último trozo, con el código).
# 0 = enviado, 2 = el servidor pide otro punto de partida (reintentar), 3 = la ejecución ya
# no existe, 1 = error de red.
__relay_push() {{
  local off n skip="" q code
  off=$(cat "$__relay_o.off" 2>/dev/null); off=${{off:-0}}
  n=$(wc -c <"$__relay_o" | tr -d ' ')
  if [ "$1" != end ] && [ "$n" -le "$off" ] && [ $((SECONDS - __relay_beat)) -lt 20 ]; then return 0; fi
  if [ $((n - off)) -gt "$__relay_max" ]; then off=$((n - __relay_max)); skip="&skip=1"; fi
  q="off=$off$skip"
  [ "$1" = end ] && q="$q&end=1"
  code=$(tail -c +$((off + 1)) "$__relay_o" | head -c $((n - off)) | curl -sS -m 30 -o /dev/null \\
      -D "$__relay_o.ph" -w '%{{http_code}}' --data-binary @- -H 'Content-Type: application/octet-stream' \\
      -H "X-Exit: ${{__relay_rc:-}}" -H "X-Duration: $((SECONDS - __relay_t0))" \\
      "$__relay_b/$__relay_id?$__relay_q&$q") || return 1
  case "$code" in
    2??) printf '%s' "$n" >"$__relay_o.off"; __relay_beat=$SECONDS; return 0 ;;
    409) off=$(tr -d '\\r' <"$__relay_o.ph" | sed -n 's/^[Xx]-[Oo]ffset: *//p' | tail -n 1)
         printf '%s' "${{off:-0}}" >"$__relay_o.off"; return 2 ;;
    404|410) return 3 ;;
    *) return 1 ;;
  esac
}}
__relay_label() {{
  local l
  while IFS= read -r l || [ -n "$l" ]; do printf '\\033[2m[%s]\\033[0m %s\\n' "$__relay_tag" "$l"; done
}}
__relay_main
"""


# Ejecutar en un runspace aparte (para leer la salida mientras corre y para que el watch
# pueda tener varias a la vez) y, dentro, en un pipeline anidado: así un `exit N` del
# comando solo termina ese pipeline y deja $LASTEXITCODE (si no, cerraría la ventana).
_PS_INNER = ("param($c, $o) try { & ([scriptblock]::Create($c)) *>&1 | Out-String -Stream -Width 4096"
             " | ForEach-Object { $o.Add($_) } } catch { $global:relay_fail = $true;"
             " $_ | Out-String -Stream -Width 4096 | ForEach-Object { $o.Add($_) } }")
_PS_OUTER = ("param($c, $o, $inner) $global:LASTEXITCODE = 0; $global:relay_fail = $false;"
             " $p = [powershell]::Create([Management.Automation.RunspaceMode]::CurrentRunspace);"
             " $null = $p.AddScript($inner).AddArgument($c).AddArgument($o);"
             " try { $null = $p.Invoke() } catch { $global:relay_fail = $true; $o.Add(($_ | Out-String)) }"
             " finally { $p.Dispose() }")


def render_ps(slug: str, rev: int, content: str, interactive: bool, out_url: str, lang: str) -> str:
    """Runner de PowerShell (5.1+). Todo el script es ASCII: Windows PowerShell 5.1 decodifica
    text/plain como Latin-1; el comando va en base64 (UTF-8). La salida se ve en la consola y
    va llegando al servidor cada segundo (POST /o/<slug>/<id>?off=N), y al final con el
    código. El watch lo usa con $global:RELAY_ASK_ONLY (solo preguntar; la respuesta queda en
    $global:RELAY_ANSWER), $global:RELAY_NO_ASK y $global:RELAY_ASYNC (no esperar: deja la
    ejecución en $global:RELAY_JOB, con sus funciones pump y finish)."""
    b64 = base64.b64encode(content.encode()).decode()
    base, _, query = out_url.partition("?")
    confirm = ""
    if interactive:
        confirm = f"""\
if ($relay_ask) {{
  Write-Host {_ps(tr("runner.header", lang, slug=slug, rev=rev))} -ForegroundColor Cyan
  Write-Host $relay_c
  Write-Host '--' -ForegroundColor Cyan
  $relay_a = Read-Host {_ps(tr("runner.ask", lang).strip())}
  if ($relay_a -cnotmatch '^[{yes_keys(lang)}]') {{ Write-Host {_ps(tr("runner.cancelled", lang))}; return }}
}}
"""
    sent = _ps(tr("runner.sent", lang, rc="{0}"))
    fail = _ps(tr("runner.send_fail", lang))
    return f"""\
# Relay runner - canal {slug} - rev {rev}
& {{
$ProgressPreference = 'SilentlyContinue'
$relay_u = '{out_url}'
$relay_c = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}'))
$relay_ask = -not $global:RELAY_NO_ASK
$relay_only = [bool]$global:RELAY_ASK_ONLY
$relay_async = [bool]$global:RELAY_ASYNC
$relay_tag = $global:RELAY_TAG
$global:RELAY_NO_ASK = $null; $global:RELAY_ASK_ONLY = $null; $global:RELAY_ASYNC = $null
$global:RELAY_TAG = $null; $global:RELAY_JOB = $null; $global:RELAY_ANSWER = $false
{confirm}$global:RELAY_ANSWER = $true
if ($relay_only) {{ return }}
$j = @{{ b = '{base}'; q = '{query}'; u = $relay_u; tag = $relay_tag; id = $null; sent = 0; base = 0
        max = 262144; buf = (New-Object IO.MemoryStream); last = [DateTime]::MinValue
        beat = [DateTime]::UtcNow; rc = $null; fail = $false; stopped = $false
        sw = [Diagnostics.Stopwatch]::StartNew()
        meta = ('&h=' + [uri]::EscapeDataString([Environment]::MachineName) + '&u=' + [uri]::EscapeDataString([Environment]::UserName) + '&s=' + [uri]::EscapeDataString('powershell ' + $PSVersionTable.PSVersion)) }}
try {{
  $relay_r = Invoke-WebRequest -UseBasicParsing -Method Post -TimeoutSec 15 -Uri ($j.b + '/start?' + $j.q + $j.meta)
  $j.id = [long](([string]$relay_r.Content).Trim())
  $relay_mx = @($relay_r.Headers['X-Max-Output'])[0]
  if ($relay_mx) {{ $j.max = [long]$relay_mx }}
}} catch {{ $j.id = $null }}
# pump: muestra lo nuevo y, como mucho cada segundo (o al final), lo manda desde el ultimo
# byte confirmado. 0 = enviado, 2 = el servidor pide otro punto de partida, 3 = la ejecucion
# ya no existe, 1 = error de red.
$j.pump = {{
  param($j, $final)
  $sb = New-Object Text.StringBuilder
  foreach ($l in $j.out.ReadAll()) {{
    $t = [string]$l
    if ($j.tag) {{ Write-Host ('[' + $j.tag + '] ' + $t) }} else {{ Write-Host $t }}
    $null = $sb.Append($t).Append("`n")
  }}
  if ($sb.Length) {{ $by = [Text.Encoding]::UTF8.GetBytes($sb.ToString()); $j.buf.Write($by, 0, $by.Length) }}
  if (-not $j.id) {{ return }}
  $now = [DateTime]::UtcNow
  $total = $j.base + $j.buf.Length
  if (-not $final) {{
    if (($now - $j.last).TotalSeconds -lt 1) {{ return }}
    if ($total -le $j.sent -and ($now - $j.beat).TotalSeconds -lt 20) {{ return }}
  }}
  $j.last = $now
  $off = $j.sent; $q = ''
  if ($total - $off -gt $j.max) {{ $off = $total - $j.max; $q = '&skip=1' }}
  if ($off -lt $j.base) {{ $off = $j.base; $q = '&skip=1' }}
  if ($final) {{ $q += '&end=1' }}
  $all = $j.buf.ToArray()
  $body = New-Object byte[] ($all.Length - ($off - $j.base))
  [Array]::Copy($all, ($off - $j.base), $body, 0, $body.Length)
  $hd = @{{ 'X-Exit' = [string]$j.rc; 'X-Duration' = $j.sw.Elapsed.TotalSeconds.ToString('0.##', [Globalization.CultureInfo]::InvariantCulture) }}
  try {{
    $null = Invoke-WebRequest -UseBasicParsing -Method Post -TimeoutSec 30 -Headers $hd -Body $body -ContentType 'application/octet-stream' -Uri ($j.b + '/' + $j.id + '?' + $j.q + '&off=' + $off + $q)
    $j.sent = $total; $j.beat = $now
    if ($j.buf.Length -gt 4 * $j.max) {{
      $keep = New-Object byte[] $j.max
      [Array]::Copy($all, $all.Length - $j.max, $keep, 0, $j.max)
      $j.buf = New-Object IO.MemoryStream; $j.buf.Write($keep, 0, $keep.Length); $j.base = $total - $j.max
    }}
    return 0
  }} catch {{
    $sc = 0; $xo = $null
    try {{ $sc = [int]$_.Exception.Response.StatusCode }} catch {{ }}
    if ($sc -eq 409) {{
      try {{ $xo = $_.Exception.Response.Headers['X-Offset'] }} catch {{ }}
      if (-not $xo) {{ try {{ $xo = @($_.Exception.Response.Headers.GetValues('X-Offset'))[0] }} catch {{ }} }}
      if ($xo) {{ $j.sent = [long]$xo }}
      return 2
    }}
    if ($sc -eq 404 -or $sc -eq 410) {{ $j.id = $null; return 3 }}
    return 1
  }}
}}
# finish: espera el final (o lo detiene si se interrumpio: codigo 130), calcula el codigo y
# manda lo que falte; si no hubo ejecucion en vivo, todo de una vez como antes.
$j.finish = {{
  param($j)
  if (-not $j.h.IsCompleted) {{ try {{ $j.ps.Stop() }} catch {{ }}; $j.stopped = $true }}
  try {{ $null = $j.ps.EndInvoke($j.h) }} catch {{ $j.fail = $true }}
  $pv = $j.rs.SessionStateProxy
  $lec = $pv.GetVariable('LASTEXITCODE'); $f = $pv.GetVariable('relay_fail'); $ne = @($pv.GetVariable('Error')).Count
  $j.sw.Stop()
  $j.rc = if ($j.stopped) {{ 130 }} elseif ($j.fail -or $f) {{ 1 }} elseif ($lec) {{ $lec }} elseif ($ne -gt 0) {{ 1 }} else {{ 0 }}
  $ok = $false
  for ($i = 0; $i -lt 8; $i++) {{
    $r = & $j.pump $j $true
    if (-not $j.id) {{ break }}
    if ($r -eq 0) {{ $ok = $true; break }}
    if ($r -ne 2) {{ Start-Sleep -Seconds 2 }}
  }}
  if (-not $ok) {{
    $t = [Text.Encoding]::UTF8.GetString($j.buf.ToArray())
    $lq = '&x=' + $j.rc + '&d=' + $j.sw.Elapsed.TotalSeconds.ToString('0.##', [Globalization.CultureInfo]::InvariantCulture) + $j.meta
    try {{ $null = Invoke-RestMethod -Method Post -Uri ($j.u + $lq) -Body ([Text.Encoding]::UTF8.GetBytes($t)) -ContentType 'text/plain; charset=utf-8'; $ok = $true }} catch {{ }}
  }}
  $pre = ''; if ($j.tag) {{ $pre = '[' + $j.tag + '] ' }}
  if ($ok) {{ Write-Host ($pre + ({sent} -f $j.rc)) -ForegroundColor DarkGray }} else {{ Write-Warning ($pre + {fail}) }}
  try {{ $j.ps.Dispose(); $j.rs.Dispose() }} catch {{ }}
}}
$j.out = New-Object 'Management.Automation.PSDataCollection[psobject]'
$j.rs = [runspacefactory]::CreateRunspace($Host)
$j.rs.Open()
$j.ps = [powershell]::Create()
$j.ps.Runspace = $j.rs
$null = $j.ps.AddScript({_ps(_PS_OUTER)}).AddArgument($relay_c).AddArgument($j.out).AddArgument({_ps(_PS_INNER)})
$j.h = $j.ps.BeginInvoke()
if ($relay_async) {{ $global:RELAY_JOB = $j; return }}
try {{ while (-not $j.h.IsCompleted) {{ $null = & $j.pump $j $false; Start-Sleep -Milliseconds 250 }} }}
finally {{ & $j.finish $j }}
}}
"""


def _cmd_echo(line: str) -> str:
    """Escapa una línea para mostrarla con echo( en un .cmd (consciente de comillas)."""
    out, quoted = [], False
    for ch in line:
        if ch == '"':
            quoted = not quoted
            out.append(ch)
        elif ch == "%":
            out.append("%%")
        elif not quoted and ch in "^&|<>":
            out.append("^" + ch)
        else:
            out.append(ch)
    return "echo(" + "".join(out)


def render_cmd(slug: str, rev: int, content: str, interactive: bool, out_url: str, lang: str) -> str:
    lines = content.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n").split("\n")
    out_file = f"%TEMP%\\relay-{slug}-out.txt"
    script = [
        "@echo off",
        f"rem Relay runner - canal {slug} - rev {rev}",
        "setlocal",
        'set "RELAY_CP="',
        "for /f \"tokens=2 delims=:.\" %%a in ('chcp') do set \"RELAY_CP=%%a\"",
        "chcp 65001 >nul",
        "set \"RELAY_RC=1\"",
        f'set "RELAY_O={out_file}"',
    ]
    if interactive:
        script += ["echo " + _ascii(tr("runner.header", lang, slug=slug, rev=rev))]
        script += [_cmd_echo(l) for l in lines]
        script += [
            "echo --",
            'set "RELAY_A="',
            'set /p "RELAY_A=' + _ascii(tr("runner.ask", lang)) + '"',
            "".join(f'if /i not "%RELAY_A%"=="{k}" ' for k in sorted(set(yes_keys(lang).lower())))
            + "(echo " + _ascii(tr("runner.cancelled", lang)) + "& goto :relay_end)",
        ]
    script += [
        'call :relay_cmd > "%RELAY_O%" 2>&1',
        'set "RELAY_RC=%ERRORLEVEL%"',
        'type "%RELAY_O%"',
        'curl -fsS -m 30 -o nul --data-binary "@%RELAY_O%" -H "Content-Type: text/plain; charset=utf-8" '
        '-H "X-Exit: %RELAY_RC%" -H "X-Host: %COMPUTERNAME%" -H "X-User: %USERNAME%" -H "X-Shell: cmd" '
        f'"{out_url}" && echo ' + _ascii(tr("runner.sent", lang, rc="RCX")).replace("RCX", "%RELAY_RC%")
        + " || echo " + _ascii(tr("runner.send_fail", lang)),
        'del "%RELAY_O%" >nul 2>&1',
        ":relay_end",
        "if defined RELAY_CP chcp %RELAY_CP% >nul",
        "endlocal & exit /b %RELAY_RC%",
        "",
        ":relay_cmd",
        *lines,
        "goto :eof",
        "",
    ]
    return "\r\n".join(script)


RENDER = {"bash": render_sh, "powershell": render_ps, "cmd": render_cmd}


def _watch_sudo_sh(lang: str) -> str:
    """Sesión sudo del watch (como el askpass de moonshell): pide la contraseña UNA vez en
    la terminal, la valida con `sudo -S -v`, la guarda mientras dure la sesión en un
    directorio privado en memoria ($XDG_RUNTIME_DIR o /dev/shm, 0700), renueva el ticket
    antes de cada comando y cada 4 min, y exporta SUDO_ASKPASS para los sudo sin terminal.
    Al salir borra todo y hace `sudo -k`; si el watch muere de golpe, el keep-alive lo nota
    (kill -0) y limpia él."""
    return f"""\
  __relay_sudo_init() {{
    command -v sudo >/dev/null 2>&1 || {{ printf '%s\\n' {_sq(tr("watch.sudo_none", lang))} >&2; return 0; }}
    {{ : >/dev/tty; }} 2>/dev/null || {{ printf '%s\\n' {_sq(tr("watch.sudo_skip", lang))} >&2; return 0; }}
    local __b="${{XDG_RUNTIME_DIR:-}}" __pw __try
    {{ [ -n "$__b" ] && [ -d "$__b" ] && [ -w "$__b" ]; }} || __b=/dev/shm
    {{ [ -d "$__b" ] && [ -w "$__b" ]; }} || __b="${{TMPDIR:-/tmp}}"
    for __try in 1 2 3; do
      printf '%s' {_sq(tr("watch.sudo_prompt", lang))} >/dev/tty
      IFS= read -rs __pw </dev/tty || __pw=""
      printf '\\n' >/dev/tty
      if [ -z "$__pw" ]; then printf '%s\\n' {_sq(tr("watch.sudo_skip", lang))} >&2; return 0; fi
      if printf '%s\\n' "$__pw" | sudo -S -p '' -v 2>/dev/null; then
        __relay_sd=$(umask 077; mktemp -d "$__b/relay-sudo.XXXXXX") || return 0
        (umask 077; printf '%s\\n' "$__pw" >"$__relay_sd/pw"
         printf '#!/bin/sh\\nexec cat %s\\n' "'$__relay_sd/pw'" >"$__relay_sd/askpass")
        chmod 700 "$__relay_sd/askpass"
        export SUDO_ASKPASS="$__relay_sd/askpass"
        local __me=$$
        ( while sleep 240 && kill -0 "$__me" 2>/dev/null; do
            sudo -S -p '' -v <"$__relay_sd/pw" >/dev/null 2>&1 || break
          done
          kill -0 "$__me" 2>/dev/null || rm -rf "$__relay_sd" ) >/dev/null 2>&1 &
        __relay_ka=$!
        __pw=""
        printf '\\033[32m%s\\033[0m\\n' {_sq(tr("watch.sudo_ok", lang))} >&2
        return 0
      fi
      printf '%s\\n' {_sq(tr("watch.sudo_bad", lang))} >&2
    done
    printf '%s\\n' {_sq(tr("watch.sudo_skip", lang))} >&2
  }}
  __relay_sudo_refresh() {{ [ -n "$__relay_sd" ] && sudo -S -p '' -v <"$__relay_sd/pw" >/dev/null 2>&1; return 0; }}
  __relay_sudo_end() {{
    [ -n "$__relay_ka" ] && kill "$__relay_ka" 2>/dev/null
    if [ -n "$__relay_sd" ]; then rm -rf "$__relay_sd"; sudo -k 2>/dev/null; fi
    __relay_sd=""; __relay_ka=""
  }}
"""


def render_watch_sh(slug: str, base: str, key: str, direct: bool, lang: str, sudo: bool = False,
                    jobs: int = 4) -> str:
    """Watch de bash: espera versiones nuevas y, tras confirmar (o directamente), las ejecuta
    en segundo plano, cada una con su salida y su ejecución: un comando largo no bloquea los
    siguientes. Como mucho `jobs` a la vez (RELAY_JOBS en la otra PC lo cambia). Cada
    ejecución va en su propio grupo de procesos: Ctrl+C las interrumpe (su salida, con
    código 130, se envía igual) y cierra el watch."""
    url = _url(base, f"/r/{slug}.sh", c=key, i=0 if direct else 1, l=_lang_param(lang))
    how = tr("watch.how_direct" if direct else "watch.how_ask", lang)
    sudo_fns = _watch_sudo_sh(lang) if sudo else ""
    sudo_start = "  __relay_sudo_init\n" if sudo else ""
    sudo_refresh = "__relay_sudo_refresh; " if sudo else ""
    cleanup = '__relay_stop; __relay_sudo_end; rm -f "$__relay_h"' if sudo else '__relay_stop; rm -f "$__relay_h"'
    ask = "" if direct else """\
      RELAY_ASK_ONLY=1 bash -c "$__relay_s"; __relay_a=$?
      [ "$__relay_a" -ge 128 ] && exit 130
      [ "$__relay_a" -ne 0 ] && continue
"""
    return f"""\
# Relay watch{" directo" if direct else ""}{" + sudo" if sudo else ""} · canal {slug}
__relay_watch() {{
  local __relay_s __relay_nr __relay_code __relay_rev=0 __relay_a __relay_p __relay_n __relay_said
  local __relay_max="${{RELAY_JOBS:-{jobs}}}"
  case "$__relay_max" in ''|*[!0-9]*|0) __relay_max={jobs} ;; esac
  __relay_h="" __relay_sd="" __relay_ka="" __relay_pids=""   # globales: la limpieza corre tras la función
{sudo_fns}  __relay_h=$(mktemp "${{TMPDIR:-/tmp}}/relay.XXXXXX") || return 1
  trap '{cleanup}' EXIT
  trap 'echo; exit 130' INT TERM HUP
  printf '\\033[36m%s\\033[0m\\n' {_sq(tr("watch.start", lang, slug=slug, how=how))} >&2
{sudo_start}  while :; do
    __relay_s=$(curl -sS -m 90 -D "$__relay_h" {_sq(url)}"&after=$__relay_rev&wait=55") || {{ sleep 3; continue; }}
    __relay_code=$(tr -d '\\r' <"$__relay_h" | sed -n 's/^HTTP\\/[0-9.]* \\([0-9]*\\).*/\\1/p' | tail -n 1)
    case "$__relay_code" in
      200|204) ;;
      404) printf '%s\\n' {_sq(tr("watch.gone", lang, slug=slug))} >&2
           return 1 ;;
      *) sleep 3; continue ;;
    esac
    __relay_nr=$(tr -d '\\r' <"$__relay_h" | sed -n 's/^[Xx]-[Rr]ev: *//p' | tail -n 1)
    [ -n "$__relay_nr" ] && __relay_rev=$__relay_nr
    if [ "$__relay_code" = 200 ] && [ -n "$__relay_s" ]; then
{ask}      __relay_said=""
      while __relay_reap; [ "$__relay_n" -ge "$__relay_max" ]; do
        [ -z "$__relay_said" ] && printf '\\033[2m'{_sq(tr("watch.full", lang, n="%s"))}'\\033[0m\\n' "$__relay_max" >&2
        __relay_said=1; sleep 1
      done
      {sudo_refresh}set -m
      RELAY_NO_ASK=1 RELAY_TAG="rev $__relay_rev" bash -c "$__relay_s" </dev/null &
      __relay_p=$!
      set +m
      __relay_pids="$__relay_pids $__relay_p"
    fi
  done
}}
# Quita de la lista las ejecuciones que ya terminaron; deja en __relay_n cuántas siguen.
__relay_reap() {{
  local p alive=""
  __relay_n=0
  for p in $__relay_pids; do
    if kill -0 "$p" 2>/dev/null; then alive="$alive $p"; __relay_n=$((__relay_n + 1)); else wait "$p" 2>/dev/null; fi
  done
  __relay_pids=$alive
}}
# Ctrl+C: interrumpe las ejecuciones en curso (envían su salida con código 130) y las espera
# unos segundos; si alguna no termina, la mata.
__relay_stop() {{
  local p i=0
  __relay_reap
  [ -z "$__relay_pids" ] && return 0
  for p in $__relay_pids; do kill -INT -- "-$p" 2>/dev/null || kill -INT "$p" 2>/dev/null; done
  while __relay_reap; [ "$__relay_n" -gt 0 ] && [ "$i" -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
  for p in $__relay_pids; do kill -TERM -- "-$p" 2>/dev/null || kill -TERM "$p" 2>/dev/null; done
}}
__relay_watch
"""


def render_watch_ps(slug: str, base: str, key: str, direct: bool, lang: str, jobs: int = 4) -> str:
    """Watch de PowerShell: como el de bash. Cada versión confirmada corre en su runspace sin
    esperar a las anteriores (como mucho `jobs` a la vez; $env:RELAY_JOBS lo cambia).
    Mientras hay ejecuciones en curso pregunta al servidor cada segundo para ir mandando su
    salida. Ctrl+C las detiene (código 130), manda lo que tengan y cierra el watch."""
    url = _url(base, f"/r/{slug}.ps1", c=key, i=0 if direct else 1, l=_lang_param(lang))
    how = tr("watch.how_direct" if direct else "watch.how_ask", lang)
    ask = "" if direct else """\
    $global:RELAY_ASK_ONLY = $true; $global:RELAY_ANSWER = $false
    Invoke-Expression $relay_s
    if (-not $global:RELAY_ANSWER) { continue }
"""
    return f"""\
# Relay watch{" directo" if direct else ""} - canal {slug}
& {{
$ProgressPreference = 'SilentlyContinue'
$relay_rev = 0
$relay_jobs = New-Object System.Collections.ArrayList
$relay_max = {jobs}
if ($env:RELAY_JOBS -match '^[1-9][0-9]*$') {{ $relay_max = [int]$env:RELAY_JOBS }}
$relay_tick = {{
  foreach ($relay_j in @($relay_jobs)) {{
    $null = & $relay_j.pump $relay_j $false
    if ($relay_j.h.IsCompleted) {{ & $relay_j.finish $relay_j; $relay_jobs.Remove($relay_j) }}
  }}
}}
Write-Host {_ps(tr("watch.start", lang, slug=slug, how=how))} -ForegroundColor Cyan
try {{
while ($true) {{
  & $relay_tick
  $relay_w = 55; if ($relay_jobs.Count) {{ $relay_w = 1 }}
  try {{ $relay_r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 90 -Uri ('{url}&after=' + $relay_rev + '&wait=' + $relay_w) }}
  catch {{
    $relay_sc = 0; try {{ $relay_sc = [int]$_.Exception.Response.StatusCode }} catch {{ }}
    if ($relay_sc -eq 404) {{ Write-Warning {_ps(tr("watch.gone", lang, slug=slug))}; break }}
    Start-Sleep -Seconds 3; continue
  }}
  $relay_nr = @($relay_r.Headers['X-Rev'])[0]
  if ($relay_nr) {{ $relay_rev = [int]$relay_nr }}
  if ($relay_r.StatusCode -eq 200 -and $relay_r.Content) {{
    $relay_s = [string]$relay_r.Content
{ask}    $relay_said = $false
    while ($relay_jobs.Count -ge $relay_max) {{
      if (-not $relay_said) {{ Write-Host ({_ps(tr("watch.full", lang, n="{0}"))} -f $relay_max) -ForegroundColor DarkGray }}
      $relay_said = $true; Start-Sleep -Milliseconds 300; & $relay_tick
    }}
    $global:RELAY_NO_ASK = $true; $global:RELAY_ASYNC = $true; $global:RELAY_TAG = 'rev ' + $relay_rev
    Invoke-Expression $relay_s
    if ($global:RELAY_JOB) {{ $null = $relay_jobs.Add($global:RELAY_JOB); $global:RELAY_JOB = $null }}
  }}
}}
}} finally {{
  foreach ($relay_j in @($relay_jobs)) {{ & $relay_j.finish $relay_j }}
}}
}}
"""


def text(body: str, status: int = 200, **headers) -> Response:
    resp = Response(body, status, headers={"Cache-Control": "no-store"})
    for k, v in headers.items():
        resp.headers[k.replace("_", "-")] = str(v)
    return resp


def detect_shell(p: dict) -> str:
    if p["shell"] != "auto":
        return p["shell"]
    ua = request.headers.get("User-Agent", "")
    return "powershell" if "PowerShell" in ua else "bash"


@app.get("/r/<name>", access="public")      # se abre con la clave del canal (o el token)
def runner(name):
    slug, _, ext = name.partition(".")
    check_slug(slug)
    if ext and ext not in RUN_EXT:
        raise ApiError(404, "err.bad_ext")
    interactive = request.args.get("i", "") in ("1", "true", "s", "y")
    after = int_arg("after")
    wait  = int_arg("wait", 0, RUNNER_MAX_WAIT)
    want_rev = int_arg("rev")

    with store.lock:
        key = keyed(slug)["key"]             # antes de esperar: sin clave no hay long-poll
        if after is not None and wait:
            store.cond.wait_for(
                lambda: slug not in store.pastes or store.pastes[slug]["rev"] > after, wait)
        p = store.get(slug)
        if after is not None and p["rev"] <= after:
            return text("", 204, X_Rev=p["rev"])
        shell = RUN_EXT[ext] if ext else detect_shell(p)
        if want_rev is not None:
            rev = want_rev
        elif after is not None:              # watch: la siguiente que toca, sin saltarse las
            rev = next_rev(p, after)         # que pidió `relay run`
        else:
            rev = p["rev"]
        content = content_at_rev(p, rev)
    if content is None:
        raise ApiError(404, "err.rev_gone", rev=rev)
    if not content.strip():
        raise ApiError(409, "err.empty_channel", slug=slug)

    out_url = _url(base_url(), f"/o/{slug}", rev=rev, c=key)
    script = RENDER[shell](slug, rev, content, interactive, out_url, req_lang())
    return text(script, X_Rev=rev, X_Shell=shell)


@app.get("/w/<name>", access="public")
def watcher(name):
    slug, _, ext = name.partition(".")
    check_slug(slug)
    with store.lock:
        p = keyed(slug)
        key = p["key"]
        shell = RUN_EXT.get(ext) if ext else detect_shell(p)
    direct = request.args.get("direct", "") in ("1", "true", "s", "y")
    sudo = request.args.get("sudo", "") in ("1", "true", "s", "y")
    jobs = int_arg("j", 4, 16) or 4          # ejecuciones a la vez en el watch
    if shell == "bash":
        return text(render_watch_sh(slug, base_url(), key, direct, req_lang(), sudo, jobs))
    if shell == "powershell":
        return text(render_watch_ps(slug, base_url(), key, direct, req_lang(), jobs))
    raise ApiError(400, "err.watch_shell")


# ── Salidas de ejecución (/o/<slug>) ──────────────────────────────────────────

def _meta(header: str, param: str, maxlen: int = 100) -> str | None:
    v = request.args.get(param)
    if v is None:
        v = request.headers.get(header)
        if v is not None:   # las cabeceras llegan como Latin-1; normalmente son UTF-8
            v = v.encode("latin-1", "replace").decode("utf-8", "replace")
    return v.strip()[:maxlen] if v else None


def _num(v: str | None, cast):
    try:
        return cast(v) if v not in (None, "") else None
    except ValueError:
        return None


# Una ejecución nace al empezar (POST /o/<slug>/start), recibe su salida a trozos
# (POST /o/<slug>/<id>?off=N, por orden de bytes: lo repetido se ignora, así que reintentar
# es seguro) y termina con el último trozo (&end=1&x=CÓDIGO). Los runners viejos y cmd
# mandan todo de una vez al final (POST /o/<slug>) y siguen funcionando.

LIVE: dict = {}                     # (slug, id) → bytearray: la cola de la salida, en bytes
_runs_v = {"n": _RUNS_V0}           # versión global de las ejecuciones (cambia con cada trozo)


def _bump_v(run: dict) -> None:
    _runs_v["n"] += 1
    run["v"] = _runs_v["n"]


def _trim(buf: bytearray) -> bool:
    """Deja como mucho MAX_OUTPUT bytes (la cola), sin empezar a mitad de un carácter UTF-8."""
    if len(buf) <= MAX_OUTPUT:
        return False
    del buf[:-MAX_OUTPUT]
    i = 0
    while i < 3 and i < len(buf) and (buf[i] & 0xC0) == 0x80:
        i += 1
    del buf[:i]
    return True


def run_bytes(slug: str, run: dict) -> tuple:
    """(bytes de la cola guardada, desplazamiento del primero, tamaño total)."""
    buf = LIVE.get((slug, run["id"]))
    data = bytes(buf) if buf is not None else run["output"].encode()
    size = run.get("size", len(data))
    return data, max(0, size - len(data)), size


def _meta_fields() -> dict:
    return {"host": _meta("X-Host", "h") or request.remote_addr,
            "user": _meta("X-User", "u"), "shell": _meta("X-Shell", "s", 60),
            "ip": request.remote_addr}


def _add_run(slug: str, p: dict, run: dict) -> dict:
    p["run_seq"] += 1
    run.update(id=p["run_seq"], at=now(), seen=time.time())
    _bump_v(run)
    runs = store.db["runs"].setdefault(slug, [])
    runs.append(run)
    for old in runs[:-MAX_RUNS]:
        LIVE.pop((slug, old["id"]), None)
    del runs[:-MAX_RUNS]
    return run


def drop_runs(slug: str) -> list:
    """Borra las ejecuciones de un canal (y sus colas en memoria)."""
    runs = store.db["runs"].pop(slug, [])
    for r in runs:
        LIVE.pop((slug, r["id"]), None)
    return runs


def reap(slug: str) -> None:
    """Las ejecuciones en curso de las que no se sabe nada desde hace RUN_STALE s (la otra PC
    se apagó, perdió la red…) se dan por terminadas, sin código de salida."""
    t = time.time()
    for r in store.runs(slug):
        if r.get("running") and t - r.get("seen", 0) > RUN_STALE:
            r.update(running=False, lost=True)
            _bump_v(r)


@app.post("/o/<slug>", access="public")     # runners viejos y cmd: todo al final
def post_output(slug):
    check_slug(slug)
    with store.lock:
        keyed(slug)                          # sin clave no se lee el cuerpo
    buf = bytearray(request.get_data(cache=False))
    size = len(buf)
    truncated = _trim(buf)
    with store.lock:
        p = keyed(slug)
        run = _add_run(slug, p, {
            **_meta_fields(),
            "exit": _num(_meta("X-Exit", "x"), int),
            "duration": _num(_meta("X-Duration", "d"), float),
            "rev": _num(request.args.get("rev"), int),
            "output": buf.decode("utf-8", "replace"), "truncated": truncated,
            "running": False, "size": size})
        store.save()
    return text(f"ok #{run['id']}\n")


@app.post("/o/<slug>/start", access="public")
def start_output(slug):
    """Empieza una ejecución en vivo. Devuelve su id (cuerpo y X-Run) y X-Max-Output."""
    check_slug(slug)
    with store.lock:
        p = keyed(slug)
        run = _add_run(slug, p, {
            **_meta_fields(), "exit": None, "duration": None,
            "rev": _num(request.args.get("rev"), int),
            "output": "", "truncated": False, "running": True, "size": 0})
        LIVE[(slug, run["id"])] = bytearray()
        store.save()
    return text(f"{run['id']}\n", X_Run=run["id"], X_Max_Output=MAX_OUTPUT)


@app.post("/o/<slug>/<rid>", access="public")
def append_output(slug, rid):
    """Un trozo de salida desde el byte `off`. Lo que el servidor ya tiene se descarta (los
    reintentos no duplican); si falta algo antes de `off`, 409 con X-Offset para reenviar
    desde ahí, salvo con skip=1 (el cliente se salta una salida enorme: solo vale la cola).
    end=1 la termina (x=código, d=duración); repetir el final no cambia nada."""
    check_slug(slug)
    rid_n = _num(rid, int)
    if rid_n is None:
        raise ApiError(404, "err.not_found")
    with store.lock:
        keyed(slug)                          # sin clave no se lee el cuerpo
    data = request.get_data(cache=False)
    off = int_arg("off") or 0
    end = request.args.get("end") in ("1", "true")
    skip = request.args.get("skip") in ("1", "true")
    with store.lock:
        keyed(slug)
        run = next((r for r in store.runs(slug) if r["id"] == rid_n), None)
        if run is None:
            raise ApiError(404, "err.no_run", id=rid_n)
        if not run.get("running"):
            if run.get("lost"):
                return text("lost\n", 410, X_Offset=run.get("size", 0))
            return text("done\n", X_Offset=run.get("size", 0))
        key = (slug, rid_n)
        buf = LIVE.get(key)
        if buf is None:                      # el servidor se reinició a mitad
            buf = LIVE[key] = bytearray(run["output"].encode())
        size = run.get("size", 0)
        if off > size:
            if not skip:
                return text("gap\n", 409, X_Offset=size)
            buf.clear()
            run["truncated"] = True
            size = off
        elif off < size:
            data = data[size - off:]
        if data:
            buf += data
            size += len(data)
            if _trim(buf):
                run["truncated"] = True
            run["output"] = buf.decode("utf-8", "replace")
        run["size"] = size
        run["seen"] = time.time()
        if end:
            run.update(running=False, exit=_num(_meta("X-Exit", "x"), int),
                       duration=_num(_meta("X-Duration", "d"), float))
        if data or end:
            _bump_v(run)
        if end or time.time() - run.get("saved", 0) > 10:
            run["saved"] = time.time()
            store.save()                     # también despierta a quien espera
        else:
            store.cond.notify_all()
    return text("ok\n", X_Offset=size)


def _run_headers(run: dict) -> dict:
    return {"X_Run": run["id"], "X_Exit": "" if run["exit"] is None else run["exit"],
            "X_Rev": run["rev"] or "", "X_Host": (run["host"] or "").encode().decode("latin-1"),
            "X_Running": 1 if run.get("running") else 0, "X_Lost": 1 if run.get("lost") else 0}


def _bytes_response(body: bytes, **headers) -> Response:
    resp = Response(body, headers={"Cache-Control": "no-store"})
    for k, v in headers.items():
        resp.headers[k.replace("_", "-")] = str(v)
    return resp


@app.get("/o/<slug>")
def get_output(slug):
    """Última salida (cruda), con exit/rev/host en cabeceras X-*.

    ?wait=N   espera hasta N s a una salida nueva (posterior a la petición)
    ?after=ID solo ejecuciones con id > ID (devuelve la más antigua de ellas)
    ?rev=R    solo ejecuciones de la revisión R o posterior (útil para agentes:
              escribir rev R en /p/<slug> y luego esperar su salida)
    ?exact=1  con rev: solo la revisión R (varios `relay run` a la vez, cada uno la suya)
    ?live=1   incluye las ejecuciones en curso (X-Running: 1; X-Offset: bytes hasta ahora,
              para seguirla con GET /o/<slug>/<id>?from=X-Offset). Sin live, solo las
              terminadas, como siempre.
    """
    check_slug(slug)
    wait    = int_arg("wait", 0, OUTPUT_MAX_WAIT)
    after   = int_arg("after")
    min_rev = int_arg("rev")
    exact   = request.args.get("exact") in ("1", "true")
    live    = request.args.get("live") in ("1", "true")

    def matching():
        rs = store.runs(slug)
        if not live:
            rs = [r for r in rs if not r.get("running")]
        if after is not None:
            rs = [r for r in rs if r["id"] > after]
        if min_rev is not None:
            rs = [r for r in rs if ((r["rev"] or 0) == min_rev if exact else (r["rev"] or 0) >= min_rev)]
        return rs

    with store.lock:
        store.get(slug)
        reap(slug)
        if wait:
            if after is None and min_rev is None:
                runs = store.runs(slug)
                after = runs[-1]["id"] if runs else 0
            store.cond.wait_for(lambda: slug not in store.pastes or matching(), wait)
            store.get(slug)
        runs = matching()
        if not runs:
            return text(tr("txt.no_outputs") + "\n", 204 if wait else 404)
        run = runs[0] if (after is not None or min_rev is not None) else runs[-1]
        data, start, size = run_bytes(slug, run)
    return _bytes_response(data, X_Offset=size, X_Start=start, **_run_headers(run))


@app.get("/o/<slug>/<rid>")
def follow_output(slug, rid):
    """Seguir una ejecución: los bytes desde ?from=N (X-Offset: hasta dónde llega ahora;
    X-Running: 0 cuando terminó, con X-Exit). ?wait=S espera hasta S s a que llegue algo o
    termine. Si `from` ya salió de la cola guardada (MAX_OUTPUT), empieza en lo más antiguo
    que queda (X-Start)."""
    check_slug(slug)
    if rid == "list":                        # /o/<slug>/list (va antes en el enrutador)
        return list_output(slug)
    rid_n = _num(rid, int)
    if rid_n is None:
        raise ApiError(404, "err.not_found")
    off  = int_arg("from") or 0
    wait = int_arg("wait", 0, OUTPUT_MAX_WAIT)

    def find():
        return next((r for r in store.runs(slug) if r["id"] == rid_n), None)

    with store.lock:
        store.get(slug)
        reap(slug)
        run = find()
        if run is None:
            raise ApiError(404, "err.no_run", id=rid_n)

        def ready():
            reap(slug)
            return find() is not run or not run.get("running") or run.get("size", 0) > off
        if wait:
            store.cond.wait_for(ready, wait)
        data, start, size = run_bytes(slug, run)
    off = min(max(off, start), size)
    return _bytes_response(data[off - start:], X_Offset=size, X_Start=start, **_run_headers(run))


@app.get("/o/<slug>/list")
def list_output(slug):
    check_slug(slug)
    with store.lock:
        store.get(slug)
        runs = list(reversed(store.runs(slug)))
    if not runs:
        return text(tr("txt.no_outputs") + "\n")
    lines = [f"{'#':<5} {'EXIT':<5} {'REV':<5} {'HOST':<20} {'DATE':<17} BYTES", "─" * 64]
    for r in runs:
        ex = "..." if r.get("running") else ("?" if r["exit"] is None else str(r["exit"]))
        lines.append(f"{r['id']:<5} {ex:<5} {str(r['rev'] or '?'):<5} {(r['host'] or '')[:20]:<20} "
                     f"{r['at'][:16].replace('T', ' '):<17} {len(r['output'].encode())}")
    return text("\n".join(lines) + "\n")


@app.delete("/o/<slug>")
def clear_output(slug):
    check_slug(slug)
    with store.lock:
        store.get(slug)
        drop_runs(slug)
        store.save()
    return text(tr("txt.outputs_cleared", slug=slug) + "\n")


# ── API JSON (interfaz web) ───────────────────────────────────────────────────

@app.get("/api/config", access="public")
def api_config():
    role = current_role()
    a = None if role in ("none",) or token_ok(request_token()) else current_access()
    me = ({"id": a["id"], "name": a.get("name"), "kind": a.get("kind")} if a
          else ({"name": None, "kind": "token"} if role == "admin" else None))
    return jsonify(auth=TOKEN is not None, role=role, me=me,
                   can_write=role in ("editor", "admin"), can_admin=role == "admin",
                   addresses=server_addresses(),
                   tunnel={"mode": tunnel["mode"] or None, "url": tunnel["url"],
                           "ready": tunnel["ready"]})


@app.get("/api/pastes")
def list_pastes():
    with store.lock:
        return jsonify([summary(p) for p in store.pastes.values()])


@app.post("/api/pastes")
def create_paste():
    data    = json_body()
    title   = (opt_str(data, "title", 80) or "").strip() or "Sin título"
    lang    = opt_str(data, "lang", 20) or "plain"
    content = opt_str(data, "content") or ""
    shell   = check_shell(opt_str(data, "shell")) or "auto"
    slug    = opt_str(data, "slug")
    check_size(content)
    with store.lock:
        if slug:
            check_slug(slug)
            if slug in store.pastes:
                raise ApiError(409, "err.slug_exists", slug=slug)
        else:
            slug = unique_slug(slugify(title), store.pastes)
        p = new_paste(slug, title, lang, content, shell)
        store.pastes[slug] = p
        store.save()
        return jsonify(full(p)), 201


@app.get("/api/pastes/<pid>")
def get_paste(pid):
    with store.lock:
        return jsonify(full(store.get(pid)))


@app.put("/api/pastes/<pid>")
def update_paste(pid):
    data    = json_body()
    title   = opt_str(data, "title", 80)
    lang    = opt_str(data, "lang", 20)
    content = opt_str(data, "content")
    shell   = check_shell(opt_str(data, "shell"))
    slug    = opt_str(data, "slug")
    if content is not None:
        check_size(content)
    if slug is not None:
        check_slug(slug)
    with store.lock:
        p = store.get(pid)
        if slug is not None and slug != pid and slug in store.pastes:
            raise ApiError(409, "err.slug_exists", slug=slug)
        changed = False
        if content is not None:
            changed |= set_content(p, content)
        for key, val in (("title", (title or "").strip() or None), ("lang", lang), ("shell", shell)):
            if val is not None and val != p[key]:
                p[key] = val
                changed = True
        if slug is not None and slug != pid:
            store.pastes[slug] = store.pastes.pop(pid)
            p["id"] = slug
            if pid in store.db["runs"]:
                store.db["runs"][slug] = store.db["runs"].pop(pid)
                for r in store.db["runs"][slug]:       # las colas en vivo, al nombre nuevo
                    if (pid, r["id"]) in LIVE:
                        LIVE[(slug, r["id"])] = LIVE.pop((pid, r["id"]))
            changed = True
        if changed:
            p["updated"] = now()
            store.save()
        return jsonify(full(p))


@app.delete("/api/pastes/<pid>")
def delete_paste(pid):
    with store.lock:
        store.get(pid)
        del store.pastes[pid]
        drop_runs(pid)
        store.save()
    return jsonify(ok=True)


@app.delete("/api/pastes/<pid>/history")
def purge_history(pid):
    with store.lock:
        p = store.get(pid)
        p["history"] = []
        store.save()
        return jsonify(full(p))


@app.get("/api/pastes/<pid>/runs")
def api_runs(pid):
    """Ejecuciones, la más nueva primero. ?since=V: solo las que cambiaron después de la
    versión V (también las que siguen en curso y reciben salida), con `ids` (las que existen)
    y `v` (la versión actual); con ?wait=S espera hasta S s a que cambie algo. ?after=ID
    (clientes viejos): solo las de id > ID."""
    after = int_arg("after")
    since = int_arg("since")
    wait  = int_arg("wait", 0, API_MAX_WAIT)
    with store.lock:
        store.get(pid)
        reap(pid)
        if since is not None:
            def changed():
                reap(pid)
                return pid not in store.pastes or any(r.get("v", 0) > since for r in store.runs(pid))
            if wait:
                store.cond.wait_for(changed, wait)
            p = store.get(pid)
            runs = store.runs(pid)
            return jsonify(runs=[public_run(r) for r in reversed(runs) if r.get("v", 0) > since],
                           ids=[r["id"] for r in reversed(runs)], v=_runs_v["n"], rev=p["rev"])
        if after is not None and wait:       # clientes viejos: solo las terminadas, como antes
            store.cond.wait_for(lambda: pid not in store.pastes or any(
                r["id"] > after and not r.get("running") for r in store.runs(pid)), wait)
        p = store.get(pid)
        runs = store.runs(pid)
        if after is not None:
            runs = [r for r in runs if r["id"] > after and not r.get("running")]
        return jsonify(runs=[public_run(r) for r in reversed(runs)], v=_runs_v["n"], rev=p["rev"])


def public_run(r: dict) -> dict:
    """Una ejecución para la API, sin los campos internos."""
    return {k: v for k, v in r.items() if k not in ("seen", "saved")}


@app.delete("/api/pastes/<pid>/runs")
def api_clear_runs(pid):
    with store.lock:
        store.get(pid)
        drop_runs(pid)
        store.save()
    return jsonify(ok=True)


@app.get("/api/pastes/<pid>/oneliners")
def api_oneliners(pid):
    base = request.args.get("base")
    if base is not None and not BASE_RE.match(base):
        raise ApiError(400, "err.bad_base")
    with store.lock:
        key = store.get(pid)["key"]
    return jsonify(oneliners(pid, base or base_url(), key, req_lang()))


@app.post("/api/pastes/<pid>/key")
def api_new_key(pid):
    """Nueva clave de canal: los oneliners ya pegados dejan de funcionar."""
    with store.lock:
        p = store.get(pid)
        p["key"] = new_key()
        store.save()
        return jsonify(full(p))


# ── Solicitudes de acceso (solo lectura sin token) ───────────────────────────

def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def find_access(secret: str | None) -> dict | None:
    if not secret:
        return None
    h = _hash(secret)
    for a in store.db["access"].values():
        if hmac.compare_digest(a["hash"], h):
            return a
    return None


def purge_access() -> bool:
    """Quita las solicitudes pendientes o rechazadas caducadas. Devuelve si quitó alguna."""
    limit = time.time() - ACCESS_TTL
    acc = store.db["access"]
    old = [k for k, a in acc.items() if a["status"] != "approved" and a["ts"] < limit]
    for k in old:
        del acc[k]
    return bool(old)


def access_changed() -> None:
    store.access_ver += 1
    store.save()                    # save() despierta a los long-poll


def _access_mine(a: dict) -> dict:
    d = {"id": a["id"], "status": a["status"], "code": a["code"]}
    if a["status"] == "approved":
        d["role"] = a.get("role", "viewer")
    return d


def _access_owner(a: dict) -> dict:
    return {k: a.get(k) for k in ("id", "status", "code", "name", "ip", "ua", "role", "kind",
                                   "created", "decided", "last_seen")}


@app.post("/api/access", access="public")
def access_request():
    """Pide acceso (el rol lo elige un admin al aprobar). Deja la cookie relay_view y
    devuelve {id, status, code}."""
    data = json_body()                      # exige application/json: una web ajena no puede
    name = (opt_str(data, "name", 40) or "").strip()
    with store.lock:
        a = find_access(request.cookies.get("relay_view"))
        if a and a["status"] in ("pending", "approved"):
            return json_response(_access_mine(a))
        purge_access()
        acc = store.db["access"]
        pending = sorted((x for x in acc.values() if x["status"] == "pending"), key=lambda x: x["id"])
        for x in pending[:max(0, len(pending) - MAX_PENDING + 1)]:
            del acc[str(x["id"])]
        store.db["access_seq"] = aid = store.db.get("access_seq", 0) + 1
        secret = secrets.token_urlsafe(24)
        a = acc[str(aid)] = {
            "id": aid, "hash": _hash(secret), "status": "pending",
            "code": "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4)),
            "name": name or None, "ip": request.remote_addr,
            "ua": (request.headers.get("User-Agent") or "")[:120] or None,
            "created": now(), "ts": time.time(), "decided": None, "last_seen": None,
            "role": None, "kind": "request",
        }
        access_changed()
    print(tr("srv.access_notice", DEFAULT_LANG, id=aid, code=a["code"],
             name=name or tr("srv.no_name", DEFAULT_LANG), ip=a["ip"]), flush=True)
    resp = json_response(_access_mine(a), 201)
    resp.cookies.append(cookie("relay_view", secret))
    return resp


@app.get("/api/access/me", access="public")
def access_me():
    """Estado de la solicitud propia (cookie). ?wait=N espera a que se decida."""
    wait = int_arg("wait", 0, API_MAX_WAIT)
    secret = request.cookies.get("relay_view")

    def decided():
        a = find_access(secret)
        return a is None or a["status"] != "pending"

    with store.lock:
        if wait and not decided():
            store.cond.wait_for(decided, wait)
        a = find_access(secret)
        return json_response(_access_mine(a) if a else {"status": "none"})


@app.get("/api/access", access="admin")
def access_list():
    """Solicitudes y accesos (para el dueño). ?v=V&wait=N espera a que algo cambie."""
    v    = int_arg("v")
    wait = int_arg("wait", 0, API_MAX_WAIT)
    with store.lock:
        if v is not None and wait:
            store.cond.wait_for(lambda: store.access_ver != v, wait)
        if purge_access():
            access_changed()
        items = sorted(store.db["access"].values(), key=lambda a: a["id"], reverse=True)
        return json_response({"v": store.access_ver, "requests": [_access_owner(a) for a in items]})


@app.post("/api/access/<aid>/<action>", access="admin")
def access_decide(aid, action):
    """approve [{role}] (por defecto lector) · deny."""
    if action not in ("approve", "deny"):
        raise ApiError(404, "err.bad_action")
    data = request.get_json(silent=True)
    role = parse_role((data or {}).get("role") if isinstance(data, dict) else None, "viewer")
    with store.lock:
        a = store.db["access"].get(aid)
        if a is None:
            raise ApiError(404, "err.no_request", id=aid)
        if action == "approve":
            a["role"] = role
        a["status"] = "approved" if action == "approve" else "denied"
        a["decided"] = now()
        a["ts"] = time.time()
        access_changed()
        return json_response(_access_owner(a))


@app.put("/api/access/<aid>", access="admin")
def access_update(aid):
    """Cambia el rol o el nombre de un acceso: {role?, name?}."""
    data = json_body()
    with store.lock:
        a = store.db["access"].get(aid)
        if a is None:
            raise ApiError(404, "err.no_access", id=aid)
        if "role" in data:
            a["role"] = parse_role(data["role"])
        if "name" in data:
            a["name"] = (opt_str(data, "name", 40) or "").strip() or None
        access_changed()
        return json_response(_access_owner(a))


@app.post("/api/invites", access="admin")
def invite_create():
    """Invitación personal: {name, role} → {..., token, url}. El token solo se muestra aquí."""
    data = json_body()
    name = (opt_str(data, "name", 40) or "").strip()
    if not name:
        raise ApiError(400, "err.invite_name")
    role = parse_role(data.get("role"), "viewer")
    secret = secrets.token_urlsafe(24)
    with store.lock:
        store.db["access_seq"] = aid = store.db.get("access_seq", 0) + 1
        a = store.db["access"][str(aid)] = {
            "id": aid, "hash": _hash(secret), "status": "approved", "code": "—",
            "name": name, "ip": None, "ua": None, "created": now(), "ts": time.time(),
            "decided": now(), "last_seen": None, "role": role, "kind": "invite",
        }
        access_changed()
        d = _access_owner(a)
    d.update(token=secret, url=f"{base_url()}/?k={secret}")
    return json_response(d, 201)


@app.delete("/api/access/<aid>", access="admin")
def access_revoke(aid):
    with store.lock:
        if store.db["access"].pop(aid, None) is None:
            raise ApiError(404, "err.no_request", id=aid)
        access_changed()
    return json_response({"ok": True})


# ── API curl-friendly (/p/<slug>) ─────────────────────────────────────────────

@app.get("/p")
def curl_list():
    """Lista los pastes, una línea por paste — ideal para terminal."""
    with store.lock:
        pastes = sorted(store.pastes.values(), key=lambda p: p["updated"], reverse=True)
        rows = []
        for p in pastes:
            size = len(p["content"].encode())
            runs = store.runs(p["id"])
            last = "-" if not runs else ("?" if runs[-1]["exit"] is None else str(runs[-1]["exit"]))
            rows.append(f"  {p['id']:<24} {p['lang']:<11} {p['rev']:<5} "
                        f"{(f'{size}B' if size < 1024 else f'{size // 1024}KB'):<7} "
                        f"{last:<5} {p['updated'][:16].replace('T', ' ')}")
    if not rows:
        return text(tr("txt.no_channels") + "\n")
    header = f"  {'SLUG':<24} {'LANG':<11} {'REV':<5} {'SIZE':<7} {'EXIT':<5} UPDATED\n" + "─" * 72
    return text(header + "\n" + "\n".join(rows) + "\n")


@app.get("/p/<slug>")
def curl_get(slug):
    """Contenido crudo (?rev=N para una versión anterior)."""
    check_slug(slug)
    rev = int_arg("rev")
    with store.lock:
        p = store.get(slug)
        content = p["content"] if rev is None else content_at_rev(p, rev)
        cur = p["rev"]
    if content is None:
        raise ApiError(404, "err.rev_gone", rev=rev)
    return text(content, X_Rev=rev or cur)


@app.route("/p/<slug>", methods=("POST", "PUT"))
def curl_put(slug):
    """Upsert por slug. Body = contenido crudo. Cabeceras opcionales: X-Lang, X-Shell.

    ?bump=1 crea una revisión nueva aunque el contenido no cambie, para que el modo
    watch (y `relay run`) vuelvan a ejecutar el mismo comando.
    """
    check_slug(slug)
    content = request.get_data(as_text=True)
    if not content:
        raise ApiError(400, "err.empty_body")
    check_size(content)
    lang  = (request.headers.get("X-Lang") or "")[:20] or None
    shell = check_shell(request.headers.get("X-Shell"))
    with store.lock:
        p = store.pastes.get(slug)
        if p is None:
            p = store.pastes[slug] = new_paste(slug, slug, lang or "plain", content, shell or "auto")
        else:
            bump = request.args.get("bump") in ("1", "true")
            if not set_content(p, content) and bump:
                _bump_same(p)
            if bump:                         # `relay run`: que todo watch ejecute ESTA revisión
                p["queue"] = (p.get("queue", []) + [p["rev"]])[-MAX_QUEUE:]
            p["lang"] = lang or p["lang"]
            p["shell"] = shell or p["shell"]
            p["updated"] = now()
        store.save()
        rev = p["rev"]
        runs = store.runs(slug)
        last_run = runs[-1]["id"] if runs else 0
    return text(tr("txt.saved", slug=slug, rev=rev, bytes=len(content.encode())) + "\n",
                X_Rev=rev, X_Last_Run=last_run)


@app.delete("/p/<slug>")
def curl_delete(slug):
    check_slug(slug)
    with store.lock:
        store.get(slug)
        del store.pastes[slug]
        drop_runs(slug)
        store.save()
    return text(tr("txt.deleted", slug=slug) + "\n")


# ── Interfaz web ──────────────────────────────────────────────────────────────

@app.get("/", access="public")
def index():
    k = request.args.get("k")
    if k is not None:   # /?k=TOKEN|INVITACIÓN → cookie y redirección (sale de la barra de direcciones)
        resp = redirect("/")
        if TOKEN and token_ok(k):
            resp.cookies.append(cookie("relay_token", TOKEN))
        else:
            with store.lock:
                a = find_access(k)
                ok = bool(a and a["status"] == "approved" and a.get("kind") == "invite")
            if ok:
                resp.cookies.append(cookie("relay_view", k))
        return resp
    return _page()


@app.get("/i18n", access="public")
def i18n_index():
    """Idiomas disponibles (cada i18n/<código>.json) y el del servidor."""
    return jsonify(default=DEFAULT_LANG,
                   languages=[{"code": c, "name": cat.get("_meta.name", c)} for c, cat in CATALOGS.items()])


@app.get("/i18n/<name>", access="public")
def i18n_catalog(name):
    code, _, ext = name.partition(".")
    if ext != "json" or code not in CATALOGS:
        raise ApiError(404, "err.not_found")
    resp = json_response(CATALOGS[code])
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/ver", access="public")
def view_only():
    """La misma web, siempre en solo lectura (para compartir sin dar el token)."""
    return _page()


def _page() -> Response:
    with open(os.path.join(STATIC_DIR, "index.html"), "rb") as f:   # se lee cada vez: editable en caliente
        page = f.read()
    return Response(page, content_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-cache"})


# ── Arranque ──────────────────────────────────────────────────────────────────

def parse_args(argv: list) -> str:
    """app.py [--tunnel tailscale|cloudflare]  (también RELAY_TUNNEL). Devuelve el túnel."""
    mode = (os.environ.get("RELAY_TUNNEL") or "").strip().lower()
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(tr("srv.usage", DEFAULT_LANG))
            raise SystemExit(0)
        if a == "--tunnel" or a.startswith("--tunnel="):
            mode = (a.split("=", 1)[1] if "=" in a else next(it, "")).strip().lower()
        else:
            raise SystemExit(tr("srv.usage", DEFAULT_LANG))
    if mode in ("", "none", "off", "no"):
        return ""
    if mode in ("ts", "tailnet"):
        mode = "tailscale"
    if mode in ("cf", "trycloudflare"):
        mode = "cloudflare"
    if mode not in TUNNELS:
        raise SystemExit(tr("srv.usage", DEFAULT_LANG))
    return mode


if __name__ == "__main__":
    mode = parse_args(sys.argv[1:])
    L = DEFAULT_LANG
    if mode == "tailscale":
        start_tailscale()
    server = Server((HOST, PORT), Handler)      # antes del túnel: el puerto ya está tomado
    ip = lan_ip()
    q = f"/?k={TOKEN}" if TOKEN else "/"
    print("\n🚀  Relay")
    print(f"   {tr('srv.local', L) + ':':<9}http://localhost:{PORT}{q}")
    if mode == "tailscale":
        print(f"   {'tailnet:':<9}{tunnel['url']}{q}")
        if tunnel["name"]:
            print(f"   {'':<9}http://{tunnel['name']}:{PORT}{q}")
        print("   " + tr("tun.ts_note", L))
        view = tunnel["url"]
    else:
        if ip:
            print(f"   {tr('srv.lan', L) + ':':<9}http://{ip}:{PORT}{q}")
        view = f"http://{ip or 'localhost'}:{PORT}"
    print(f"   {tr('srv.ver', L) + ':':<9}{view}/ver   {tr('srv.ver_note', L)}")
    if TOKEN:
        print(f"   token:   {TOKEN}   {tr('srv.token_note', L, file=os.path.basename(TOKEN_FILE))}")
        print(f"   curl:    curl -H 'X-Token: {TOKEN}' {view}/p")
    else:
        print("   " + tr("srv.noauth", L))
    if mode == "cloudflare":
        print("   " + tr("tun.cf_note", L))
        if not TOKEN:
            print("   " + tr("tun.cf_noauth", L))
    print(flush=True)
    if mode == "cloudflare":
        start_cloudflare()
    import signal
    for sig in ("SIGTERM", "SIGHUP"):                # cerrar también el túnel
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), lambda *_: sys.exit(0))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n" + tr("srv.stopped", DEFAULT_LANG))
    finally:
        stop_tunnel()
        server.server_close()
