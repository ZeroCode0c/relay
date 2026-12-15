# Issues

Pendientes del proyecto. Cada issue está escrita para que un agente (o persona) pueda
retomarla sin más contexto que este repo.

---

## #1 — Quitar la dependencia de Flask (servidor solo con la librería estándar)

**Estado:** cerrada (2026-12-14) · **Prioridad:** alta · **Tipo:** refactor

> Resuelta: `app.py` usa solo la librería estándar (`http.server.ThreadingHTTPServer` +
> enrutador propio), sin `requirements.txt` ni venv. `tests/smoke.py` cubre los 15 puntos
> del plan de pruebas (la 13 con `RELAY_SMOKE_PWSH='nix shell nixpkgs#powershell -c pwsh'`).

### Por qué

No hay ninguna razón técnica fuerte para seguir con Flask. Se mantuvo por inercia: el
proyecto original ya lo usaba y, al arreglar todo lo demás, se prefirió no reescribir la
base del servidor a la vez.

Hoy Flask solo aporta:

- rutas con parámetros (unas 25);
- lectura de query, cabeceras, cookies y JSON; respuestas y errores (404, 413…);
- servir `static/index.html`;
- el servidor con hilos (el de desarrollo de Werkzeug), que hace funcionar el long-poll.

Todo eso existe en la librería estándar: `http.server.ThreadingHTTPServer` da un hilo por
petición, igual que el servidor actual, y `urllib.parse`, `json` y `http.cookies` cubren el
resto. El servidor de Werkzeug tampoco es "de producción", así que no se pierde robustez.

**Qué se gana:**

- **Cero dependencias:** sin venv, sin pip, sin `requirements.txt`. `install.sh` se reduce
  a enlazar la skill y el comando.
- `relay serve` funciona con cualquier `python3` ≥ 3.8, incluso en una PC destino o en
  una máquina sin Internet para instalar paquetes. Es coherente con el objetivo del
  proyecto: coste inicial cero.
- Desaparece el tipo de problema "el `env/` se rompió o se borró y hay que reconstruirlo"
  (ya ocurrió una vez).

**Qué cuesta:**

- Unas 100–150 líneas de enrutado y utilidades propias en lugar de los decoradores.
- Hay que repetir todas las pruebas (ver plan de pruebas abajo).
- Un detalle a cuidar: los cuerpos con `Transfer-Encoding: chunked`. Los runners siempre
  mandan `Content-Length` (bash con `--data-binary @archivo`, PowerShell con un body en
  bytes, cmd con curl), así que no afecta. Se rechazan con un error claro (411).

### Inventario: qué usa hoy `app.py` de Flask

| Uso | Dónde / notas |
|---|---|
| `@app.get/post/put/delete/route` | 25 rutas (lista abajo) |
| `@app.before_request` | `_check_auth`: exige token salvo en `index` (`/`) |
| `@app.errorhandler(ApiError / HTTPException)` | `err_response()`: JSON `{error}` si la ruta empieza por `/api/`, texto plano si no |
| `MAX_CONTENT_LENGTH = 16 MB` | si se supera → 413 con el mismo formato de error |
| `request.args.get` | `k`, `i`, `after`, `wait`, `rev`, `bump`, `x`, `d`, `h`, `u`, `s` |
| `request.headers.get` | `X-Token`, `X-Lang`, `X-Shell`, `X-Exit`, `X-Duration`, `X-Host`, `X-User`, `User-Agent` |
| `request.cookies.get("relay_token")` | auth de la web |
| `request.get_json(silent=True)` | **solo** si `Content-Type: application/json`; si no, `None` → 400 (es protección anti-CSRF, mantenerla) |
| `request.get_data()` | cuerpo crudo en `/p/<slug>` (texto) y `/o/<slug>` (bytes) |
| `request.host`, `request.host_url` | `base_url()`: URL para los oneliners (cambia `localhost` por la IP de la LAN) |
| `request.remote_addr` | `/o/<slug>` guarda la IP del que ejecutó |
| `request.path`, `request.endpoint` | formato de errores y exención de auth |
| `jsonify` | respuestas JSON (UTF-8, `application/json`) |
| `redirect("/")` + `set_cookie(...)` | `/?k=TOKEN` → cookie `relay_token` `HttpOnly; SameSite=Strict; Max-Age=1 año` y 302 a `/` |
| `send_from_directory(STATIC_DIR, "index.html")` | con `Cache-Control: no-cache`; `index.html` no carga nada más de `/static` |
| `app.run(debug, host, port, threaded=True)` | sustituir por `ThreadingHTTPServer((HOST, PORT), Handler)`; `RELAY_DEBUG` puede pasar a solo trazas en consola |

**Rutas** (`<x>` = segmento sin `/`; en `/r/<name>` y `/w/<name>` el segmento incluye la
extensión, p. ej. `canal.sh`):

```
GET  /                         (pública)
GET  /r/<name>                 GET  /w/<name>
POST /o/<slug>   GET /o/<slug>   GET /o/<slug>/list   DELETE /o/<slug>
GET  /api/config
GET  /api/pastes               POST /api/pastes
GET  /api/pastes/<pid>         PUT  /api/pastes/<pid>    DELETE /api/pastes/<pid>
DELETE /api/pastes/<pid>/history
GET  /api/pastes/<pid>/runs    DELETE /api/pastes/<pid>/runs
GET  /api/pastes/<pid>/oneliners
GET  /p
GET  /p/<slug>   POST|PUT /p/<slug>   DELETE /p/<slug>
```

Comportamientos implícitos de Flask que hay que **conservar**:

- Método no permitido en una ruta existente → 405 (mismo formato de error).
- Ruta inexistente → 404 (mismo formato de error). Atención: Flask comprueba la auth
  antes del 404 solo si la ruta existe (`request.endpoint is None` → sin auth → 404).
- `HEAD` responde como `GET` sin cuerpo (lo usa poca gente, pero curl `-I` sí).
- Las cabeceras llegan decodificadas como Latin-1; `_meta()` ya las re-decodifica a UTF-8.
  `BaseHTTPRequestHandler` hace lo mismo, así que hay que mantener esa re-decodificación.
- Las respuestas de texto llevan `Content-Type: text/plain; charset=utf-8`.
- Las cabeceras de respuesta `X-*` (`X-Rev`, `X-Shell`, `X-Run`, `X-Exit`, `X-Host`,
  `X-Last-Run`) y `Cache-Control: no-store` en todo lo que no es la página.
- Responder 204 sin cuerpo (long-poll sin novedades).

### Diseño propuesto

Mantener **un solo archivo** `app.py`. No tocar la lógica de negocio (`Store`, migración,
runners `render_*`, oneliners, validaciones): solo sustituir la capa HTTP.

1. Pequeño enrutador: lista de `(método, regex, handler)`; por ejemplo
   `route("GET", r"/api/pastes/(?P<pid>[^/]+)/runs")`. Si el path coincide con alguna regex
   pero no con el método → 405.
2. Objeto `Request` mínimo, construido en el handler: `method`, `path`, `args` (dict,
   primer valor de `parse_qs`), `headers`, `cookies`, `body` (bytes, leído según
   `Content-Length` con tope de 16 MB → 413), `remote_addr`, `host`, `json()`.
   Sustituir el `request` global de Flask por un parámetro o un `threading.local`. Lo
   segundo cambia menos código.
3. Respuestas: helper `Response(body: bytes|str, status, content_type, headers)` y
   `json_response(obj, status)`. `text()` y `err_response()` ya existen; adaptarlos.
4. `ApiError` → se captura en el handler y se convierte con `err_response`. Cualquier otra
   excepción → 500 sin traza al cliente (traza a stderr).
5. `ThreadingHTTPServer` con `daemon_threads = True`. Desactivar el log por petición o
   hacerlo compacto (`log_message`).
6. Servir `/` leyendo `static/index.html` (o incrustarlo; mejor leerlo para poder editarlo).

### Cambios fuera de `app.py`

- **Borrar** `requirements.txt`.
- **`install.sh`:** quitar la creación del venv y el pip; solo comprobar `python3` (≥ 3.8)
  y `curl`, enlazar la skill y `relay`. Si existe un `env/` viejo, dejarlo (está en
  `.gitignore`) o avisar de que se puede borrar.
- **`bin/relay serve`:** usar `python3` directamente (ahora prefiere `env/bin/python`).
- **README:** quitar venv y pip de "Inicio rápido", de "Para agentes de IA" y de
  "Arranque"; decir "sin dependencias: solo python3". Quitar la mención al "servidor de
  desarrollo de Flask" en limitaciones.
- **`.gitignore`:** puede quedarse `env/`.

### Plan de pruebas (criterios de aceptación)

Las pruebas que se hicieron con Flask usaban su cliente de pruebas, y ese cliente
desaparece con la migración. Crear **`tests/smoke.py`** que use solo la librería estándar
(`urllib.request`). El script arranca el servidor en un puerto libre, con un
`RELAY_DATA` temporal y `RELAY_TOKEN=testtoken123`, y comprueba:

1. **Migración:** arrancar con un `pastes.json` antiguo (claves `slug__x` y sin
   `rev`/`shell`). Debe migrar a `x`, crear `pastes.json.bak-pre-migracion` y conservar
   el contenido.
2. **Auth:** sin token, `/p` y `/api/pastes` → 401 y `/` → 200. `/?k=TOKEN` → 302 con
   `Set-Cookie: relay_token=…; HttpOnly; SameSite=Strict`. Con la cookie → 200.
3. **Espacio de nombres único:** crear `notas` por la API, escribir por
   `POST /p/notas` y leer por `GET /p/notas` → se lee lo escrito.
4. **Id inmutable:** `PUT {title}` no cambia el id ni sube `rev`; `PUT {slug}` lo
   renombra; renombrar a un slug existente → 409.
5. **Validación:** `content` numérico → 400; JSON con `Content-Type: text/plain` → 400;
   contenido > 512 KB → 413; cuerpo > 16 MB → 413.
6. **Historial:** `GET /p/x?rev=1` devuelve la versión antigua; `DELETE …/history` purga.
7. **Concurrencia:** 40 `POST /p/raceN` en paralelo → las 40 guardadas y JSON válido.
8. **Runners:** `/r/x.sh`, `.ps1` y `.cmd` → 200 con `X-Rev`. `/r/x` con User-Agent de
   PowerShell → `X-Shell: powershell`. `/r/x.sh?after=<rev>&wait=1` → 204. Canal vacío → 409.
   El `.cmd` tiene finales de línea CRLF.
9. **Long-poll:** `GET /o/x?wait=10` en un hilo + ejecutar el runner de bash → el hilo
   recibe la salida. `GET /api/pastes/x/runs?after=N&wait=…` igual.
10. **Extremo a extremo (bash):** `bash -c "$(curl -fsS '…/r/x.sh?k=…')"` con un comando
    que imprime `ñ` y hace `exit 3`. El exit local es 3 y `/o/x` devuelve la salida con
    `X-Exit: 3`.
11. **Watch (bash):** con `script -qc` y respuestas `s` por stdin, dos revisiones seguidas
    se ejecutan y llegan como dos runs.
12. **`relay run`:** con watch activo, enviar dos veces **el mismo** comando
    (`?bump=1`): ambas se ejecutan; el exit local = el exit remoto; sin watch → 124 por
    timeout.
13. **PowerShell (opcional si no hay `pwsh`):**
    `nix shell nixpkgs#powershell -c pwsh -NoProfile -c "irm '…/r/x.ps1?k=…' | iex"`.
    Se deben capturar los errores no terminantes (`Get-Item /nonexistent`) y el
    `$LASTEXITCODE`.
14. **Web:** cargar `/?k=…` en Chromium headless
    (`chromium --headless=new --screenshot`) sin errores en consola. La lista, el editor
    y el panel Ejecutar con oneliners y salidas deben aparecer.
15. **`install.sh`** con un `HOME` falso: no crea venv, enlaza la skill y `relay`, y
    `relay serve` arranca con `python3` del sistema.

**Hecho cuando:** no hay `import flask` ni `werkzeug` en el repo, `requirements.txt` no
existe, `tests/smoke.py` pasa entero, el README está actualizado y hay commit con push a
`ZeroCode0c/relay`.

### Notas para quien la retome

- Datos reales del usuario: `pastes.json` junto a `app.py`, con un secreto en el historial.
  **No hacer pruebas sobre él**; usar `RELAY_DATA` apuntando a un temporal o una copia.
- No subir nunca `pastes.json`, `.relay-token`, `.bak-*/` ni `env/` (ya están en
  `.gitignore`; compruébalo antes de cada commit).
- En `zsh`, `kill %N` puede matar el proceso equivocado: guarda los PIDs (`$!`). No uses
  `pkill -f` con un patrón que aparezca en tu propia línea de comandos.
- `fuser` no está instalado; para ver qué ocupa un puerto usa `ss -ltnp`.
- PowerShell 5.1 decodifica `text/plain` como Latin-1: el script `.ps1` servido debe
  seguir siendo **ASCII puro** (el comando va en base64).
- Ubicación canónica del proyecto: `~/WS/bin/relay`. En la máquina del usuario puede
  seguir en `~/WS/bin/pastebin` hasta que la mueva.
