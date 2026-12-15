# Relay

**Manda comandos a cualquier PC de tu red con un solo oneliner, y recibe la salida de
vuelta.** Todo por HTTP: sin SSH, sin agentes, sin servicios que configurar, sin instalar
nada en las otras PCs.

1. Escribes el comando en la web de Relay (cada comando guardado es un **canal**).
2. En la otra PC pegas **una vez** el oneliner del canal (bash, PowerShell o cmd).
3. Se ejecuta la versión guardada y **la salida vuelve sola** a la web.
4. Siguiente iteración: editas, guardas y en la otra PC **↑ + Enter**. Con el modo
   **watch**, ni eso: solo confirmas con `s`.

Y tu IA puede hacer lo mismo: escribe comandos en un canal, tú los confirmas en la otra
PC y ella lee la salida.

![Relay: paso «Ejecutar en otra PC» con las tres preguntas y el oneliner listo para copiar](docs/img/ejecutar.png)

## Así se ve

Cada canal se trabaja en tres pasos: **1 · Comando**, **2 · Ejecutar en otra PC** y
**3 · Salidas**. La barra lateral dice en palabras cómo fue la última ejecución de cada uno.

<table>
<tr>
<td width="50%"><img src="docs/img/comando.png" alt="Paso 1: el editor del comando"/></td>
<td width="50%"><img src="docs/img/salidas.png" alt="Paso 3: salida correcta del portátil"/></td>
</tr>
<tr>
<td><b>1 · Comando.</b> Escribes el comando o script; <code>Ctrl+S</code> guarda una versión nueva.</td>
<td><b>3 · Salidas.</b> Lo que imprimió cada PC, con equipo, usuario, duración y resultado. Llegan solas.</td>
</tr>
<tr>
<td><img src="docs/img/fallo.png" alt="Una ejecución que falló, con su código de error"/></td>
<td><img src="docs/img/acceso.png" alt="Pantalla de acceso: token o solicitud de solo lectura"/></td>
</tr>
<tr>
<td><b>Errores a la vista.</b> Punto rojo en la lista, código de salida y el mensaje completo.</td>
<td><b>Acceso.</b> Entra con el token o pide acceso de solo lectura; tú lo apruebas.</td>
</tr>
</table>

<p align="center">
<img src="docs/img/movil.png" alt="Relay en el móvil" width="300"/><br/>
<sub>También funciona en el móvil.</sub>
</p>

<sub>Capturas con datos de ejemplo; se regeneran con <code>python3 docs/capturas.py</code>
(necesita Chromium).</sub>

---

## Inicio rápido

### Opción A: que lo instale tu IA (Claude Code u otro agente)

Dile literalmente:

> Instálame Relay y su skill: `ZeroCode0c/relay`

Siguiendo la sección [Para agentes de IA](#para-agentes-de-ia-instalación) de este
README, la IA lo clona en `~/WS/bin/relay`, enlaza la skill y el comando `relay`. Luego:

> Arranca Relay

> Ejecuta `df -h` en mi portátil usando Relay

La primera vez te dará un oneliner **watch** para pegar en el portátil; desde ahí, cada
comando que mande la IA te pedirá confirmación (`s`) en esa PC y ella verá la salida.

### Opción B: a mano (3 comandos)

```bash
gh repo clone ZeroCode0c/relay ~/WS/bin/relay     # o git clone https://github.com/ZeroCode0c/relay ~/WS/bin/relay
~/WS/bin/relay/install.sh
relay serve
```

Abre la URL `http://IP:5000/?k=TOKEN` que imprime y listo.

> **Ubicación:** Relay se instala en **`~/WS/bin/relay`**, la convención de este
> sistema; la skill y la documentación asumen esa ruta. Otra ruta funciona
> (`RELAY_DIR=/ruta ./install.sh`), pero no es la recomendada.

Requisitos en el servidor: `python3` (≥ 3.8), `curl` y `git` o `gh`. **Sin
dependencias:** el servidor usa solo la librería estándar de Python (sin venv ni pip).
En las PCs destino: nada (bash + curl, PowerShell, o cmd de Windows 10+).

---

## Para agentes de IA (instalación)

Si el usuario te pide instalar Relay o su skill, sigue estos pasos exactos:

1. Si `~/WS/bin/relay/app.py` no existe, clona:
   `gh repo clone ZeroCode0c/relay ~/WS/bin/relay`
   (o `git clone https://github.com/ZeroCode0c/relay ~/WS/bin/relay`).
2. Ejecuta `~/WS/bin/relay/install.sh`. Es idempotente; comprueba `python3` y enlaza
   `~/.claude/skills/relay-remote` y `~/.local/bin/relay`. No instala dependencias
   (no hay ninguna).
3. Comprueba: `~/WS/bin/relay/bin/relay help` debe mostrar la ayuda.
4. Para arrancar el servidor (solo si el usuario lo pide): `relay serve` en segundo
   plano. Dale al usuario la URL `…/?k=TOKEN` que imprime.
5. Para ejecutar comandos remotos, lee y sigue
   `~/WS/bin/relay/skills/relay-remote/SKILL.md`.

No instales en otra ruta salvo que el usuario lo pida.

---

## Arranque

```bash
relay serve                 # = python3 ~/WS/bin/relay/app.py   (sin dependencias)
```

```
🚀  Relay
   local:   http://localhost:5000/?k=TOKEN
   red:     http://192.168.x.y:5000/?k=TOKEN
   ver:     http://192.168.x.y:5000/ver   (solo lectura: con token o pidiendo acceso)
   token:   TOKEN   (en .relay-token; bórralo para generar otro)
```

Abre la URL con `?k=TOKEN` una vez: el navegador guarda una cookie y el token desaparece
de la barra de direcciones. El token es **estable** (se guarda en `.relay-token`).

## Acceso: token o solicitud aprobada

Hay dos maneras de autenticarse:

| Cómo | Qué permite |
|---|---|
| **Token** (`?k=TOKEN`, cabecera `X-Token` o la cookie de la web) | Todo: ver, editar, borrar, aprobar accesos |
| **Solicitud de acceso** aprobada por ti | **Solo lectura**: ver canales, historial y salidas, copiar oneliners |

Quien abre la web sin token ve la pantalla de acceso. Ahí puede meter el token o pulsar
**Solicitar acceso de solo lectura** (con un nombre opcional). Le aparece un código de 4
caracteres y espera. Tú ves la solicitud con el mismo código:

- en tu web (barra lateral, **Accesos de solo lectura** → *Aceptar* / *Rechazar*);
- en la consola del servidor (`🔔 Relay: solicitud de acceso #3 · código K7QM …`);
- con `relay access` (`relay access ok 3`, `relay access no 3`).

Al aceptarla, su página se recarga sola en solo lectura. El acceso queda en una cookie
(`HttpOnly`, `SameSite=Strict`, 1 año) y lo puedes **revocar** cuando quieras (web o
`relay access rm ID`). Las solicitudes sin decidir caducan en 1 hora (máx. 20 pendientes).

`/ver` es la web siempre en solo lectura, también para ti (útil para enseñarla).

Los **oneliners no llevan token**: los runners (`/r`, `/w`) y el envío de salidas
(`POST /o/<canal>`) son públicos, así que las otras PCs no necesitan nada. Los oneliners
antiguos con `?k=TOKEN` siguen funcionando.

Los datos (`pastes.json`) y el token viven junto a `app.py`, se lance desde donde se lance.

### Variables de entorno

| Variable | Defecto | Uso |
|---|---|---|
| `RELAY_PORT` | `5000` | Puerto |
| `RELAY_HOST` | `0.0.0.0` | Interfaz de escucha |
| `RELAY_TOKEN` | (generado) | Fija el token (`[A-Za-z0-9_-]`, 8-128) |
| `RELAY_NOAUTH` | — | `1` desactiva el token (no recomendado) |
| `RELAY_DATA` | `pastes.json` junto a `app.py` | Archivo de datos |
| `RELAY_DEBUG` | — | `1` registra cada petición en la consola (sin el token) |

## Interfaz web

Pensada para usarse sin tutorial: cada canal se trabaja en **pasos numerados** (pestañas).

- **Barra lateral: Canales.** Cada uno muestra su último resultado en palabras
  (`✓ Bien en portatil · hace 5 min`, `✗ Falló (código 2)…`, `Sin ejecutar todavía`),
  con un punto verde/rojo/gris y su leyenda. Buscador por nombre, contenido o slug.
- **1 · Comando:** el editor. `Ctrl+S` guarda, `Tab` indenta. El nombre del canal en las
  URLs (chip `🔗 /slug`) no cambia al renombrar el título; se cambia a propósito pulsándolo.
- **2 · Ejecutar en otra PC:** tres preguntas en lenguaje llano y la línea para pegar.
  - *¿Qué sistema tiene la otra PC?* Linux/macOS (bash), Windows (PowerShell) o Windows
    clásico (cmd). Viene **sugerido** (por la elección anterior, el lenguaje, el contenido
    o tu sistema); tu elección se guarda en el canal.
  - *¿Cuántas veces?* **Una sola vez** o **cada vez que guardes** (watch; no existe en cmd).
  - *¿Preguntar antes?* **Sí** (muestra el comando y pide `s`) o **No** (directo).
  - Debajo, una frase resume qué va a pasar (en rojo si es *watch directo*), el oneliner y
    su botón de copiar. Al crear un canal, la web salta sola a este paso.
- **3 · Salidas:** cada ejecución con resultado (`✓ Bien` / `✗ Error · código N`), host,
  usuario, shell, versión y duración; llegan solas (long-poll). Si esperabas en el paso 2,
  la web salta aquí al llegar una; si estabas en otra pestaña, se marca con `+N`.
- **Versiones anteriores:** las últimas 20, con *Ver* y *Recuperar*. *Borrar todas* las
  purga (útil si guardaste un secreto).
- Sin canales, la portada explica el funcionamiento en tres pasos.
- Funciona **sin Internet** (no usa CDNs; solo las fuentes de Google, con alternativa
  local).

## Oneliners

Los genera la web. Su forma (con `IP` y `canal`; no llevan token):

```bash
# bash / zsh (Linux, macOS, WSL, Git Bash)
bash -c "$(curl -fsS 'http://IP:5000/r/canal.sh?i=1')"   # interactivo
bash -c "$(curl -fsS 'http://IP:5000/r/canal.sh')"       # directo
bash -c "$(curl -fsS 'http://IP:5000/w/canal.sh')"       # watch
bash -c "$(curl -fsS 'http://IP:5000/w/canal.sh?direct=1')"   # watch directo (sin preguntar)
```
```powershell
# PowerShell 5.1 y 7+
irm 'http://IP:5000/r/canal.ps1?i=1' | iex
irm 'http://IP:5000/w/canal.ps1' | iex                   # watch
irm 'http://IP:5000/w/canal.ps1?direct=1' | iex          # watch directo (sin preguntar)
```
```bat
:: cmd (Windows 10+ trae curl)
curl -fsSo "%TEMP%\relay-canal.cmd" "http://IP:5000/r/canal.cmd?i=1" && "%TEMP%\relay-canal.cmd"
```

Qué hace el script que se descarga:

- Lleva el comando **incrustado**: lo que ves en modo interactivo es exactamente lo que
  se ejecuta, aunque cambies el canal mientras tanto.
- Muestra la salida en pantalla y al terminar la envía a `/o/<canal>` con exit code,
  host, usuario, shell, duración y revisión.
- bash: corre con `bash -c` (o `$RELAY_SHELL`). Ctrl+C durante el comando lo corta pero
  igualmente envía lo que hubo (exit 130).
- PowerShell: corre en un scriptblock; captura todos los streams (errores incluidos).
  Exit = `$LASTEXITCODE` del último nativo, o 1 si hubo errores. **No uses `exit`** en el
  comando: cerraría tu consola.
- cmd: el comando es el cuerpo de un `.cmd` (usa `%%i` en `for` y `exit /b N`, nunca
  `exit`). La salida se muestra al terminar.

Detalles:
- `/r/<canal>` sin extensión usa la shell guardada del canal o, si está en *auto*,
  detecta PowerShell por el User-Agent (si no, bash).
- `?rev=N` ejecuta una revisión concreta (actual o del historial).

## API para terminal (`/p/<slug>`)

Leer requiere el token o un acceso aprobado; escribir, el token (`?k=TOKEN` o cabecera
`X-Token`).

```bash
H=http://192.168.x.y:5000; T='X-Token: TOKEN'

curl -H "$T" $H/p                                     # listar
curl -H "$T" $H/p/notas                               # leer (crudo)
curl -H "$T" "$H/p/notas?rev=3"                       # una revisión anterior
curl -H "$T" $H/p/notas --data-binary @archivo.txt    # crear o sobrescribir
cat s.ps1 | curl -H "$T" -H 'X-Shell: powershell' $H/p/s --data-binary @-
curl -H "$T" $H/p/notas -X DELETE                     # borrar

curl -H "$T" $H/o/notas                    # última salida (exit/host en cabeceras X-*)
curl -H "$T" "$H/o/notas?wait=120"         # espera a la siguiente salida
curl -H "$T" $H/o/notas/list               # historial de ejecuciones
```

> Usa `--data-binary`, **no** `-d`: `-d @archivo` elimina los saltos de línea.

Cabeceras opcionales al escribir: `X-Lang`, `X-Shell` (`auto|bash|powershell|cmd`).
`?bump=1` crea una revisión nueva aunque el contenido sea idéntico (re-ejecuta en watch).

## Comando `relay` (terminal y agentes)

```bash
relay serve                                         # arranca el servidor
relay ls                                            # canales
echo 'uname -a' | relay run portatil --timeout 300  # escribe, espera, imprime; exit remoto
relay oneliner portatil powershell watch            # oneliner para pegar en la otra PC
relay access                                        # solicitudes de acceso de solo lectura
relay access ok 3                                   # aceptar (no: rechazar · rm: revocar)
```

Por defecto habla con `http://localhost:5000` y lee el token de `.relay-token`; desde otra
PC usa `RELAY_URL` y `RELAY_TOKEN`. `relay run` espera la salida de **la revisión que
escribió** y sale con el exit code remoto (124 si nadie lo ejecutó a tiempo).
`relay help` lista todo.

## Skill para agentes (Claude Code)

`skills/relay-remote/SKILL.md` enseña a un agente a usar `relay` para ejecutar
comandos en otras PCs: tú pegas una vez el oneliner **watch** en la máquina destino, el
agente escribe comandos y lee las salidas, y tú confirmas cada uno con `s`. `install.sh`
la enlaza en `~/.claude/skills/relay-remote`.

## API JSON (`/api`, la usa la web)

| Método | Ruta | Acción |
|---|---|---|
| GET | `/api/config` | `{auth, role, can_write, lan_urls}` — `role`: `write`, `read` o `none` (público) |
| GET | `/api/pastes` | Lista (sin historial) con `rev`, `last_run`… |
| POST | `/api/pastes` | Crear `{title, lang, content, shell, slug?}` |
| GET | `/api/pastes/<id>` | Uno, con historial |
| PUT | `/api/pastes/<id>` | Actualizar cualquier campo; `slug` lo renombra (409 si existe) |
| DELETE | `/api/pastes/<id>` | Eliminar (con sus salidas) |
| DELETE | `/api/pastes/<id>/history` | Purgar historial |
| GET | `/api/pastes/<id>/runs?after=&wait=` | Salidas (long-poll ≤30 s) |
| DELETE | `/api/pastes/<id>/runs` | Borrar salidas |
| GET | `/api/pastes/<id>/oneliners` | Oneliners por shell y modo |
| POST | `/api/access` | Pedir acceso de solo lectura `{name?}` → `{id, status, code}` + cookie (público) |
| GET | `/api/access/me?wait=` | Estado de la solicitud propia: `pending`, `approved`, `denied`, `none` (público) |
| GET | `/api/access?v=&wait=` | Solicitudes y accesos (token; long-poll ≤30 s si cambia `v`) |
| POST | `/api/access/<id>/approve` · `/deny` | Aceptar / rechazar (token) |
| DELETE | `/api/access/<id>` | Revocar (token) |

Los GET piden token o acceso aprobado (salvo los marcados como públicos); el resto, el
token (403 con un acceso de solo lectura). Los cuerpos JSON exigen
`Content-Type: application/json`.

## Almacenamiento

`pastes.json` (junto a `app.py`), escrito de forma atómica y bajo un lock:

```
{ "pastes": { "<slug>": { id, title, lang, shell, content, rev, run_seq,
                          created, updated, history: [{saved_at, content, rev}] } },
  "runs":   { "<slug>": [ {id, at, host, user, shell, ip, exit, duration, rev,
                           output, truncated} ] },
  "access": { "<id>": { id, status, code, name, ip, ua, created, decided, last_seen,
                        hash } } }       # hash = sha256 de la cookie, nunca la cookie
```

- Se guardan las últimas 10 ejecuciones por canal y los últimos 256 KB de cada salida.
- Al arrancar con un `pastes.json` antiguo se migra solo (los `slug__x` creados por curl
  pasan a `x`) y se deja copia en `pastes.json.bak-pre-migracion`.
- **No subas `pastes.json` ni `.relay-token` a git** (ya están en `.gitignore`).

## Seguridad

Relay sirve comandos que otras máquinas ejecutan: quien pueda escribir en un canal
puede ejecutar código donde se use su oneliner.

- Escribir requiere el **token**; ver, el token o un acceso que tú aprobaste. Las cookies
  de la web son `HttpOnly` y `SameSite=Strict`, y la API JSON exige `application/json`:
  una web maliciosa abierta en tu navegador no puede escribir en los canales (CSRF).
- **Los runners son públicos** para que los oneliners no lleven token. Consecuencia:
  quien conozca (o adivine) el nombre de un canal puede leer su comando actual con
  `/r/<canal>.sh`, y cualquiera en la LAN puede enviar salidas falsas a `/o/<canal>`. Lo
  que sigue protegido: la lista de canales, el historial, las salidas y toda escritura.
  No pongas secretos en los comandos y usa nombres de canal poco obvios si te importa.
- Comprueba que el **código** de una solicitud coincide con el que ve la otra persona
  antes de aceptarla.
- Todo va por HTTP en claro: protege contra otras webs y curiosos de la LAN, no contra
  alguien que capture el tráfico. Para regenerar el token, borra `.relay-token` y
  reinicia; para echar a un lector, revoca su acceso.
- Prefiere los modos **interactivo** y **watch** (confirmación antes de ejecutar). El
  **watch directo** ejecuta en esa PC todo lo que se escriba en el canal mientras esté
  abierto: úsalo solo en canales que controles tú y ciérralo (Ctrl+C) al terminar.
- El historial y las salidas conservan lo que ejecutaste: no guardes secretos o purga.

## Pruebas

```bash
python3 tests/smoke.py          # todas; o solo algunas: python3 tests/smoke.py 2 8 10
```

Arranca un servidor temporal (datos en un directorio temporal, nunca `pastes.json`) y
prueba la API, los runners, el long-poll, bash de extremo a extremo, el modo watch,
`relay run`, la web (Chromium headless) e `install.sh`. La de PowerShell se omite si no
hay `pwsh`; con Nix: `RELAY_SMOKE_PWSH='nix shell nixpkgs#powershell -c pwsh'`.

## Limitaciones conocidas

- La salida se envía al final de cada ejecución (no en streaming).
- El comando no tiene TTY: programas que piden contraseña o pantalla completa no van
  bien (en bash `sudo` sí puede preguntar por `/dev/tty`).
- Watch no existe para cmd (usa PowerShell).
- El runner espera a que se cierre la salida del comando: si lanzas un servidor en segundo
  plano que hereda stdout, la ejecución no termina. Desacóplalo:
  `setsid nohup cmd </dev/null >/tmp/log 2>&1 &`.
- Cada ejecución es una shell nueva: `cd`, variables y PATH (p. ej. `nvm use`) no se
  conservan entre una versión y la siguiente.
- Si otro cliente edita el paste abierto en la web, el editor no se refresca solo.
- Pensado para LAN de confianza, un usuario, uso manual: el servidor es
  `http.server` de la librería estándar (un hilo por petición), no un servicio público.
- Los cuerpos con `Transfer-Encoding: chunked` se rechazan (411); los runners y `relay`
  siempre mandan `Content-Length`.
