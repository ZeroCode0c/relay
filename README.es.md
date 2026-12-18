# Relay

[English](README.md) · **Español**

[![tests](https://github.com/ZeroCode0c/relay/actions/workflows/tests.yml/badge.svg)](https://github.com/ZeroCode0c/relay/actions/workflows/tests.yml)
![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-blue)
![sin dependencias](https://img.shields.io/badge/dependencias-ninguna-brightgreen)
[![MIT](https://img.shields.io/badge/licencia-MIT-green)](LICENSE)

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

![Relay: paso «Ejecutar en otra PC» con las tres preguntas y el oneliner listo para copiar](docs/img/es/run.png)

## Así se ve

Cada canal se trabaja en tres pasos: **1 · Comando**, **2 · Ejecutar en otra PC** y
**3 · Salidas**. La barra lateral dice en palabras cómo fue la última ejecución de cada uno.

<table>
<tr>
<td width="50%"><img src="docs/img/es/command.png" alt="Paso 1: el editor del comando"/></td>
<td width="50%"><img src="docs/img/es/outputs.png" alt="Paso 3: salida correcta del portátil"/></td>
</tr>
<tr>
<td><b>1 · Comando.</b> Escribes el comando o script; <code>Ctrl+S</code> guarda una versión nueva.</td>
<td><b>3 · Salidas.</b> Lo que imprimió cada PC, con equipo, usuario, duración y resultado. Llegan solas.</td>
</tr>
<tr>
<td><img src="docs/img/es/failure.png" alt="Una ejecución que falló, con su código de error"/></td>
<td><img src="docs/img/es/people.png" alt="Panel Personas: aprobar con un rol, invitar y cambiar roles"/></td>
</tr>
<tr>
<td><b>Errores a la vista.</b> Punto rojo en la lista, código de salida y el mensaje completo.</td>
<td><b>Personas.</b> Apruebas solicitudes eligiendo el rol (lector, editor o admin), invitas con un enlace y cambias roles.</td>
</tr>
<tr>
<td><img src="docs/img/es/signin.png" alt="Pantalla de entrada: pedir acceso o usar un token"/></td>
<td><p align="center"><img src="docs/img/es/mobile.png" alt="Relay en el móvil" width="220"/></p></td>
</tr>
<tr>
<td><b>Entrar.</b> Quien no tiene acceso lo pide con su nombre; si le diste una invitación o un token, lo pega.</td>
<td><b>Móvil.</b> La misma web, adaptada a pantallas pequeñas.</td>
</tr>
</table>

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

Abre la URL `http://IP:5000/?k=TOKEN` que imprime y listo. Para la consola en español:
`RELAY_LANG=es relay serve` (si tu sistema no está ya en español).

Con Nix (flake): `nix run github:ZeroCode0c/relay -- serve`, o añade
`inputs.relay.url = "github:ZeroCode0c/relay"` e instala `relay.packages.${system}.default`
(la skill está en `share/relay/skills/relay-remote`; los datos van a `~/.local/share/relay`).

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
   ver:     http://192.168.x.y:5000/ver   (siempre solo lectura, para cualquier rol)
   token:   TOKEN   (en .relay-token; bórralo para generar otro)
```

Abre la URL con `?k=TOKEN` una vez: el navegador guarda una cookie y el token desaparece
de la barra de direcciones. El token es **estable** (se guarda en `.relay-token`).

¿La otra PC está en otra red? `relay serve --tunnel tailscale` (seguro, solo tu tailnet)
o `relay serve --tunnel cloudflare` (rápido, URL pública): ver
[túneles](#fuera-de-tu-red-túneles---tunnel).

## Acceso: personas y roles

Relay usa **roles**, como GitHub o Google Docs. Cada persona tiene uno, lo elige un admin
y se puede cambiar o quitar cuando quieras:

| Rol | Qué puede hacer |
|---|---|
| 👁 **Lector** | Ver canales, comandos, historial y salidas; copiar los oneliners |
| ✏️ **Editor** | Lo anterior y además crear, editar y borrar comandos, salidas y claves de canal |
| 🛡 **Admin** | Lo anterior y además aprobar solicitudes, invitar, cambiar roles y quitar accesos |

Hay **dos maneras de entrar**, y las dos acaban en un rol que decide un admin:

1. **Pedir acceso.** Quien abre la web sin acceso escribe su nombre y pulsa
   **Pedir acceso**. Le aparece un código de 4 caracteres y espera. Tú lo ves con el
   mismo código y eliges su rol al aceptar:
   - en la web: botón **👥 Personas** de la barra superior (con un aviso del número de
     personas esperando);
   - en la consola del servidor (`🔔 Relay: solicitud de acceso #3 · código K7QM …`);
   - con `relay access` (`relay access ok 3 editor`, `relay access no 3`).

   Al aceptarla, su página se abre sola con ese rol. Comprueba antes que el código
   coincide con el que ve la otra persona.
2. **Invitación personal.** En **👥 Personas → Invitar a alguien** (o
   `relay invite Ana editor`) creas un enlace con un nombre y un rol. Quien lo abre entra
   directamente. El enlace es personal y solo se muestra al crearlo; el token que lleva
   también sirve en la cabecera `X-Token` (p. ej. para usar `relay` desde otra PC con
   `RELAY_TOKEN`).

El **token maestro** (`.relay-token`, se imprime al arrancar) es el admin inicial: con él
entras la primera vez (`?k=TOKEN`) y siempre tendrás acceso aunque cambies otros roles.
En la pantalla de entrada también se puede pegar un token o una invitación
(*¿Te dieron un token o una invitación?*).

Los accesos se guardan en una cookie (`HttpOnly`, `SameSite=Strict`, 1 año). Desde
**👥 Personas** ves quién tiene acceso, por qué vía y cuándo entró por última vez; cambias
su rol al momento o se lo quitas (**Quitar acceso** o `relay access rm ID`). Las
solicitudes sin decidir caducan en 1 hora (máx. 20 pendientes).

`/ver` es la web siempre en solo lectura, también para un admin (útil para enseñarla).

Los **oneliners no llevan el token**, sino la **clave de su canal** (`?c=CLAVE`): una
cadena aleatoria de 72 bits que solo abre los runners (`/r`, `/w`) y el envío de salidas
(`POST /o/<canal>`) de ese canal. Las otras PCs no necesitan nada más: copias y pegas.
Sin la clave, o con una incorrecta, el servidor responde **404 «no existe»**, igual que con
un canal que no existe, así que adivinar nombres o rastrear rutas no sirve ni para saber
si el canal existe. La clave se cambia en la web (*Ejecutar en otra PC → Cambiar clave*) o
con `POST /api/pastes/<id>/key`; los oneliners ya pegados dejan de funcionar (los watch
avisan y terminan). El token sigue abriendo los runners, así que los oneliners antiguos
con `?k=TOKEN` funcionan.

Los datos (`pastes.json`) y el token viven junto a `app.py`, se lance desde donde se lance.

### Variables de entorno

| Variable | Defecto | Uso |
|---|---|---|
| `RELAY_PORT` | `5000` | Puerto |
| `RELAY_HOST` | `0.0.0.0` | Interfaz de escucha |
| `RELAY_TOKEN` | (generado) | Fija el token (`[A-Za-z0-9_-]`, 8-128) |
| `RELAY_NOAUTH` | — | `1` desactiva el token (no recomendado) |
| `RELAY_HOME` | junto a `app.py` si se puede escribir; si no, `~/.local/share/relay` | Directorio de datos (`pastes.json`, `.relay-token`) |
| `RELAY_DATA` | `pastes.json` en el directorio de datos | Archivo de datos |
| `RELAY_DEBUG` | — | `1` registra cada petición en la consola (sin el token) |
| `RELAY_PUBLIC_URL` | — | Dirección(es) por las que otras PCs llegan al servidor y que no se pueden detectar (dominio, proxy, puerto redirigido), separadas por comas; van primero |
| `RELAY_TUNNEL` | — | `tailscale` o `cloudflare`: lo mismo que `--tunnel` (ver [túneles](#fuera-de-tu-red-túneles---tunnel)) |
| `RELAY_CLOUDFLARED` | `cloudflared` del PATH (o `nix run`) | Comando de `cloudflared` para `--tunnel cloudflare` |
| `RELAY_TAILSCALE` | `tailscale` | Comando de `tailscale` para `--tunnel tailscale` |
| `RELAY_RUN_STALE` | `120` | Segundos sin noticias de un comando en curso antes de darlo por perdido |
| `RELAY_LANG` | el del sistema (`LANG`), si no `en` | Idioma del servidor: consola, canal de bienvenida y scripts de quien no elige idioma |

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
  - *La otra PC llega a este servidor por:* qué dirección lleva el oneliner (ver
    [Direcciones del servidor](#direcciones-del-servidor-red-local-tailscale-vpn)).
- **3 · Salidas:** cada ejecución con resultado (`✓ Bien` / `✗ Error · código N`), host,
  usuario, shell, versión y duración; llegan solas (long-poll). Si esperabas en el paso 2,
  la web salta aquí al llegar una; si estabas en otra pestaña, se marca con `+N`.
- **Versiones anteriores:** las últimas 20, con *Ver* y *Recuperar*. *Borrar todas* las
  purga (útil si guardaste un secreto).
- Sin canales, la portada explica el funcionamiento en tres pasos.
- Selector de idioma **🌐** en la barra superior y en la pantalla de entrada (ver
  [Idiomas](#idiomas)).
- Funciona **sin Internet** (no usa CDNs; solo las fuentes de Google, con alternativa
  local).

## Oneliners

Los genera la web (y `relay oneliner`). Su forma, con `IP`, `canal` y su `CLAVE` (nunca el
token):

```bash
# bash / zsh (Linux, macOS, WSL, Git Bash)
bash -c "$(curl -fsS 'http://IP:5000/r/canal.sh?c=CLAVE&i=1')"        # interactivo
bash -c "$(curl -fsS 'http://IP:5000/r/canal.sh?c=CLAVE')"            # directo
bash -c "$(curl -fsS 'http://IP:5000/w/canal.sh?c=CLAVE')"            # watch
bash -c "$(curl -fsS 'http://IP:5000/w/canal.sh?c=CLAVE&direct=1')"   # watch directo (sin preguntar)
```
```powershell
# PowerShell 5.1 y 7+
irm 'http://IP:5000/r/canal.ps1?c=CLAVE&i=1' | iex
irm 'http://IP:5000/w/canal.ps1?c=CLAVE' | iex            # watch
irm 'http://IP:5000/w/canal.ps1?c=CLAVE&direct=1' | iex   # watch directo (sin preguntar)
```
```bat
:: cmd (Windows 10+ trae curl)
curl -fsSo "%TEMP%\relay-canal.cmd" "http://IP:5000/r/canal.cmd?c=CLAVE&i=1" && "%TEMP%\relay-canal.cmd"
```

Qué hace el script que se descarga:

- Lleva el comando **incrustado**: lo que ves en modo interactivo es exactamente lo que
  se ejecuta, aunque cambies el canal mientras tanto.
- Muestra la salida en pantalla y **la envía en vivo**: abre una ejecución en el servidor,
  manda lo nuevo cada segundo mientras el comando corre y, al terminar, el resto con exit
  code, host, usuario, shell, duración y revisión (todo con la misma clave). La web,
  `relay run` y `relay out -f` la siguen según llega.
- bash: corre con `bash -c` (o `$RELAY_SHELL`). Ctrl+C durante el comando lo corta pero
  igualmente envía lo que hubo (exit 130).
- PowerShell: corre en su propio runspace; captura todos los streams (errores incluidos).
  Exit = el `exit N` del comando; si no, `$LASTEXITCODE` del último nativo; si no, 1 si
  hubo errores. `exit` solo termina el comando, nunca tu consola.
- cmd: el comando es el cuerpo de un `.cmd` (usa `%%i` en `for` y `exit /b N`, nunca
  `exit`). La salida se muestra y se envía **al terminar** (cmd no tiene salida en vivo).

Detalles:
- `/r/<canal>` sin extensión usa la shell guardada del canal o, si está en *auto*,
  detecta PowerShell por el User-Agent (si no, bash).
- `?rev=N` ejecuta una revisión concreta (actual o del historial).
- La clave también puede ir en la cabecera `X-Relay-Key` en lugar de `?c=`.
- `?l=xx` fija el idioma de los textos que se ven en la otra PC (la web lo añade cuando el
  tuyo difiere del del servidor).
- Watch: si el canal se borra o su clave cambia, avisa y termina en vez de reintentar.

### Varios comandos a la vez (watch)

Un watch no se atasca con un comando largo: cada versión nueva empieza **en segundo
plano** en cuanto se confirma (o directamente, en el watch directo), mientras las
anteriores siguen corriendo. Cada una es su propia ejecución con su propia salida, nunca
mezcladas; en la terminal de la otra PC sus líneas llevan la etiqueta `[rev N]`.

- Como mucho **4 a la vez**; la siguiente empieza cuando termina una. Se cambia con
  `RELAY_JOBS=N` en la otra PC (`$env:RELAY_JOBS` en PowerShell) o con `&j=N` (1-16) en la
  URL del watch.
- El watch interactivo sigue preguntando antes de **cada** versión, de una en una.
- Toda versión escrita por `relay run` (`?bump=1`) se ejecuta, en orden, aunque lleguen
  varias antes de que el watch vuelva a preguntar. Las ediciones normales guardadas
  seguidas siguen ejecutando solo la última.
- **Ctrl+C** cierra el watch y detiene los comandos que sigan en curso: su salida hasta
  ese momento se envía con exit 130.
- Los comandos en segundo plano no tienen el teclado (su stdin es `/dev/null`): un
  comando que espere una entrada no la recibirá.

### sudo en la otra PC (sesiones watch)

`sudo` guarda su "ticket" por terminal o por proceso, así que el de un comando no llega a
los siguientes, y un comando sin terminal ni siquiera puede pedir la contraseña. En las
sesiones watch de bash, marca **Permitir sudo en esta sesión** en el paso 2 (o
`relay oneliner CANAL bash watch --sudo`, es decir `…/w/canal.sh?c=CLAVE&sudo=1`):

1. Al arrancar la línea, la otra PC pide **una vez** la contraseña de sudo y la comprueba
   con `sudo -S -v` (Enter = seguir sin sudo; 3 intentos).
2. Durante la sesión guarda la contraseña en un directorio privado en memoria
   (`$XDG_RUNTIME_DIR`, si no `/dev/shm`; permisos 0700), renueva el ticket **antes de
   cada comando y cada 4 minutos**, y exporta **`SUDO_ASKPASS`** para cualquier `sudo` que
   se ejecute sin terminal. Así `sudo …` y `sudo -n …` funcionan en todos los comandos.
3. Al terminar el watch (Ctrl+C, clave cambiada, canal borrado) borra la contraseña y hace
   `sudo -k`. Si se corta de golpe, el keep-alive lo detecta en menos de 4 minutos y limpia.

Es la misma idea que el askpass de moonshell. Solo para bash (Linux, macOS, WSL); úsalo
solo en canales y PCs que controles: mientras esté abierto, quien pueda editar el canal
puede ejecutar comandos como root ahí.

### Direcciones del servidor (red local, Tailscale, VPN)

El oneliner lleva la dirección por la que la otra PC llega al servidor, y no siempre es la
IP local: puede que la otra PC solo te alcance por Tailscale o por otra VPN. Relay detecta
todas las direcciones del equipo y las etiqueta:

| Tipo | Ejemplo |
|---|---|
| Configurada (`RELAY_PUBLIC_URL`) | `https://relay.example.com` (dominio, proxy, puerto redirigido) |
| Red local | `http://192.168.1.10:5000` |
| Tailscale (nombre) | `http://laptop.tail1234.ts.net:5000` — MagicDNS, no cambia aunque cambie la IP |
| Tailscale | `http://100.101.102.103:5000` |
| VPN | Interfaces de WireGuard, OpenVPN, ZeroTier… (`wg*`, `tun*`, `zt*`…) |
| IP pública · Virtual | Direcciones públicas; redes de Docker / VMs (al final) |

En el paso 4 (*La otra PC llega a este servidor por*) eliges la dirección; la elección se
recuerda en tu navegador. Por defecto es la que usas en el navegador (si no es
`localhost`); si no, la primera de la lista. La barra lateral también las muestra, para
abrir Relay desde otro equipo. Desde la terminal: `relay oneliner CANAL bash watch --base
http://100.101.102.103:5000`. Ya en la otra PC, el script envía la salida a la misma
dirección desde la que se descargó.

### Fuera de tu red: túneles (`--tunnel`)

Si la otra PC está en **otra red** (otra casa, datos móviles, la oficina), arranca Relay
con un túnel. Hay dos, según qué prefieras:

| | `relay serve --tunnel tailscale` | `relay serve --tunnel cloudflare` |
|---|---|---|
| Es | **Seguro** | **Rápido** |
| La otra PC necesita | Tailscale, en tu tailnet | Nada (bash + curl, PowerShell o cmd, como siempre) |
| Quién llega al servidor | Solo esta PC y los dispositivos de tu tailnet | Cualquiera en Internet que tenga la URL |
| Dirección | `http://100.x.y.z:5000` y `http://equipo.tailXXXX.ts.net:5000`, fijas | `https://algo-al-azar.trycloudflare.com`, **cambia en cada arranque** |
| Cifrado | WireGuard de punta a punta | HTTPS hasta Cloudflare (que ve el tráfico) |
| Necesita en este equipo | Tailscale conectado (`tailscale up`) | `cloudflared` en el PATH; si no está y hay Nix, lo trae con `nix run nixpkgs#cloudflared` |

También con `RELAY_TUNNEL=tailscale|cloudflare`. Los oneliners llevan solos la dirección
del túnel (es la primera de la lista y la que se usa cuando abres la web en `localhost`).

**`--tunnel tailscale`** comprueba que Tailscale está conectado y usa la IP y el nombre
MagicDNS de este equipo. **Cierra sin responder cualquier conexión que no venga de la
tailnet o de este mismo equipo**: con este modo Relay deja de estar abierto a la red local
y nunca queda expuesto a Internet. Los oneliners usan la IP de Tailscale (funciona aunque
la otra PC tenga MagicDNS desactivado); el nombre aparece como alternativa. No necesita
`sudo` ni `tailscale serve`.

**`--tunnel cloudflare`** abre un *quick tunnel* de Cloudflare (sin cuenta) e imprime la
URL `https://….trycloudflare.com/?k=TOKEN`. En segundo plano comprueba que la dirección
ya responde (Cloudflare tarda desde segundos hasta minutos en publicarla) y avisa cuando
está lista, o si tarda más de 90 s. Al parar Relay se cierra el túnel. Ten en cuenta que:

- La web queda **pública**: la protegen el token, los roles y la clave de cada canal (no
  arranques con `RELAY_NOAUTH=1`). Cualquiera puede *pedir* acceso: comprueba el código
  antes de aceptar.
- Los túneles rápidos no tienen garantía de servicio y a veces Cloudflare no llega a
  publicar la dirección (error 1016): reinicia para obtener otra, o usa Tailscale.
- Cloudflare corta las peticiones a los ~100 s: las esperas largas (`relay wait`, `relay
  run`) se hacen en tramos de 90 s, sin que notes nada.
- Para una dirección fija por Cloudflare, crea un túnel con nombre en tu cuenta y pásale su
  dominio a Relay con `RELAY_PUBLIC_URL`.

## API para terminal (`/p/<slug>`)

Leer requiere rol **lector**; escribir, **editor**. Autentícate con el token maestro o una
invitación (`?k=…` o cabecera `X-Token`).

```bash
H=http://192.168.x.y:5000; T='X-Token: TOKEN'

curl -H "$T" $H/p                                     # listar
curl -H "$T" $H/p/notas                               # leer (crudo)
curl -H "$T" "$H/p/notas?rev=3"                       # una revisión anterior
curl -H "$T" $H/p/notas --data-binary @archivo.txt    # crear o sobrescribir
cat s.ps1 | curl -H "$T" -H 'X-Shell: powershell' $H/p/s --data-binary @-
curl -H "$T" $H/p/notas -X DELETE                     # borrar

curl -H "$T" $H/o/notas                    # última salida terminada (exit/host en cabeceras X-*)
curl -H "$T" "$H/o/notas?wait=120"         # espera a la siguiente salida terminada
curl -H "$T" "$H/o/notas?live=1"           # la última ejecución, aunque siga en curso
curl -H "$T" "$H/o/notas/12?from=0&wait=30"   # sigue la ejecución 12 desde el byte 0
curl -H "$T" $H/o/notas/list               # historial de ejecuciones
```

Seguir una ejecución: `X-Running` vale `1` mientras corre; `X-Offset` es cuántos bytes ha
producido hasta ahora (vuelve a pedir con `?from=X-Offset`); con `?wait=S` la petición
espera hasta S s a que llegue algo. De cada salida se guardan los últimos 256 KB: si
`from` es más antiguo, empieza en `X-Start`. `?rev=R&exact=1` solo encaja con ejecuciones
de la revisión R. Una ejecución cuya PC deja de responder durante `RELAY_RUN_STALE`
segundos (120) queda como perdida (`X-Lost: 1`, sin exit code).

Cómo la mandan los runners (con la misma clave que el oneliner, `?c=CLAVE`): `POST
/o/<canal>/start?rev=R` abre una ejecución y devuelve su id; `POST /o/<canal>/<id>?off=N`
añade bytes a partir del byte N: lo que el servidor ya tiene se descarta, así que los
reintentos nunca duplican, y un hueco responde 409 con `X-Offset`; `&end=1&x=CÓDIGO` la
cierra (repetirlo no cambia nada). Un único `POST /o/<canal>` con toda la salida sigue
funcionando (cmd y oneliners antiguos).

> Usa `--data-binary`, **no** `-d`: `-d @archivo` elimina los saltos de línea.

Cabeceras opcionales al escribir: `X-Lang`, `X-Shell` (`auto|bash|powershell|cmd`).
`?bump=1` crea una revisión nueva aunque el contenido sea idéntico (re-ejecuta en watch).

## Comando `relay` (terminal y agentes)

```bash
relay serve                                         # arranca el servidor
relay ls                                            # canales
echo 'uname -a' | relay run portatil --timeout 300  # escribe, espera, imprime en vivo; exit remoto
relay out portatil -f                               # sigue la última ejecución mientras corre
relay oneliner portatil powershell watch            # oneliner para pegar en la otra PC
relay oneliner portatil bash watch --base http://100.101.102.103:5000   # …llegando por una VPN
relay access                                        # personas con acceso y solicitudes (admin)
relay access ok 3 editor                            # aceptar con un rol (por defecto lector)
relay access rol 3 admin                            # cambiar el rol (no: rechazar · rm: quitar)
relay invite Ana editor                             # invitación personal: imprime su enlace
```

Por defecto habla con `http://localhost:5000` y lee el token de `.relay-token`; desde otra
PC usa `RELAY_URL` y `RELAY_TOKEN`. `relay run` espera la ejecución de **la revisión que
escribió**, imprime su salida **según llega** y sale con el exit code remoto (124 si nadie
lo ejecutó a tiempo, o si sigue en curso cuando acaba `--timeout`). Varios `relay run` en
el mismo canal pueden solaparse (p. ej. un agente que manda más de un comando): con un
watch en la otra PC corren a la vez y cada uno recibe su propia salida.
Los mensajes siguen `RELAY_LANG` o el idioma del sistema. `relay help` lista todo.

## Skill para agentes (Claude Code)

`skills/relay-remote/SKILL.md` enseña a un agente a usar `relay` para ejecutar
comandos en otras PCs: tú pegas una vez el oneliner **watch** en la máquina destino, el
agente escribe comandos y lee las salidas, y tú confirmas cada uno con `s`. `install.sh`
la enlaza en `~/.claude/skills/relay-remote`.

## API JSON (`/api`, la usa la web)

| Método | Ruta | Acción |
|---|---|---|
| GET | `/api/config` | `{auth, role, me, can_write, can_admin, addresses}` — `role`: `admin`, `editor`, `viewer` o `none`; `addresses`: `[{url, kind, iface}]` (público) |
| GET | `/api/pastes` | Lista (sin historial) con `rev`, `last_run`… |
| POST | `/api/pastes` | Crear `{title, lang, content, shell, slug?}` |
| GET | `/api/pastes/<id>` | Uno, con historial y su `key` (la lista no incluye claves) |
| PUT | `/api/pastes/<id>` | Actualizar cualquier campo; `slug` lo renombra (409 si existe) |
| DELETE | `/api/pastes/<id>` | Eliminar (con sus salidas) |
| DELETE | `/api/pastes/<id>/history` | Purgar historial |
| GET | `/api/pastes/<id>/runs?since=&wait=` | Salidas, la más nueva primero, también las que siguen en curso (`running`, `lost`). Con `since=V`: solo las que cambiaron después de la versión `V` (también las en curso que reciben salida), más `ids` y la `v` nueva (long-poll ≤30 s). `after=ID` (clientes viejos): las terminadas con id mayor |
| DELETE | `/api/pastes/<id>/runs` | Borrar salidas |
| GET | `/api/pastes/<id>/oneliners?base=` | Oneliners por shell y modo (llevan la clave del canal); `base` = dirección del servidor a usar |
| POST | `/api/pastes/<id>/key` | Clave nueva: invalida los oneliners anteriores |
| POST | `/api/access` | Pedir acceso `{name?}` → `{id, status, code}` + cookie (público) |
| GET | `/api/access/me?wait=` | Estado de la solicitud propia: `pending`, `approved` (+`role`), `denied`, `none` (público) |
| GET | `/api/access?v=&wait=` | Personas: solicitudes y accesos con `role` y `kind` (admin; long-poll ≤30 s si cambia `v`) |
| POST | `/api/access/<id>/approve` · `/deny` | Aceptar `{role}` (por defecto `viewer`) / rechazar (admin) |
| PUT | `/api/access/<id>` | Cambiar `{role?, name?}` (admin) |
| DELETE | `/api/access/<id>` | Quitar el acceso (admin) |
| POST | `/api/invites` | Invitación `{name, role}` → `{id, token, url, …}`; el token solo se devuelve aquí (admin) |
| GET | `/i18n` · `/i18n/<código>.json` | Idiomas disponibles y sus catálogos (público) |

Permisos: los GET piden rol **lector** o más (salvo los marcados como públicos); las
escrituras de canales y salidas, **editor**; la gestión de personas, **admin** (401 sin
acceso, 403 si el rol no alcanza). Roles: `viewer` (lector), `editor`, `admin`; la API y
`relay` aceptan también `lector`. Los cuerpos JSON exigen `Content-Type: application/json`.
Los mensajes de error llegan en el idioma de `X-Relay-Lang` o `Accept-Language`.

## Idiomas

Todo lo que ve una persona está traducido: la web, los errores de la API, los textos que
aparecen en la otra PC al ejecutar (la pregunta de confirmación, los avisos del watch), la
consola del servidor y el comando `relay`. Hoy: **inglés** (base) y **español**.

Qué idioma se usa:

| Dónde | Cómo se elige |
|---|---|
| Web | El selector 🌐 (se recuerda en ese navegador) → el idioma del navegador → el del servidor → inglés |
| Otra PC (oneliners) | El de quien copió el oneliner (`?l=xx`, solo si difiere del del servidor) |
| Consola y canal de bienvenida | `RELAY_LANG` o el del sistema (`LANG`) |
| Comando `relay` | `RELAY_LANG` o el del sistema; se lo pasa al servidor para los errores |
| API | Cabecera `X-Relay-Lang` o `Accept-Language` |

Si falta una traducción, se muestra en inglés.

### Añadir un idioma

Relay usa **catálogos de mensajes en JSON** (como i18next o las extensiones de Chrome): un
archivo por idioma en `i18n/`, con las mismas claves.

1. Copia `i18n/en.json` a `i18n/<código>.json` (código ISO 639-1: `fr`, `de`, `pt`…).
2. Traduce **los valores**, nunca las claves. Mantén las variables entre llaves
   (`{host}`, `{n}`…) tal cual.
3. Plurales: `{"one": "…", "other": "…"}`; añade `few`, `many`… si tu idioma los usa
   (reglas CLDR, las aplica `Intl.PluralRules` en la web).
4. `_meta.name` es el nombre del idioma en el selector (en ese idioma: «Français»);
   `_meta.yes_keys`, las teclas que cuentan como «sí» al confirmar en la otra PC (`oO`).
5. Comprueba: `python3 tests/smoke.py 16` verifica que tiene todas las claves, las mismas
   variables y que no sobra nada. Reinicia el servidor y aparece solo en el selector.
6. Opcional: `README.<código>.md`, datos de ejemplo en `docs/capturas.py` y
   `python3 docs/capturas.py <código>` para sus capturas.

## Almacenamiento

`pastes.json` y `.relay-token` viven en el directorio de datos: `$RELAY_HOME` si está
definida; si no, junto a `app.py` cuando se puede escribir ahí (un clon de git); si no, en
instalaciones de solo lectura como Nix, `${XDG_DATA_HOME:-~/.local/share}/relay`.
`pastes.json` se escribe de forma atómica y bajo un lock:

```
{ "pastes": { "<slug>": { id, title, lang, shell, content, rev, run_seq, key,
                          created, updated, history: [{saved_at, content, rev}] } },
  "runs":   { "<slug>": [ {id, at, host, user, shell, ip, exit, duration, rev,
                           output, truncated} ] },
  "access": { "<id>": { id, status, code, name, ip, ua, role, kind, created, decided,
                        last_seen, hash } } }   # hash = sha256 de la cookie/invitación
```

- Se guardan las últimas 10 ejecuciones por canal y los últimos 256 KB de cada salida.
- Al arrancar con un `pastes.json` antiguo se migra solo (los `slug__x` creados por curl
  pasan a `x`) y se deja copia en `pastes.json.bak-pre-migracion`.
- **No subas `pastes.json` ni `.relay-token` a git** (ya están en `.gitignore`).

## Seguridad

Relay sirve comandos que otras máquinas ejecutan: quien pueda escribir en un canal
puede ejecutar código donde se use su oneliner.

- Cada persona entra con **su propio acceso y rol** (solicitud aprobada o invitación
  personal): puedes ver quién es, bajarle el rol o quitárselo sin afectar a nadie más.
  Da a cada uno el rol mínimo que necesite: **editor** ya puede ejecutar código en todas
  las PCs con un oneliner pegado; **admin** además decide quién entra.
- El token maestro es el admin inicial: guárdalo como una contraseña. Las cookies de la
  web son `HttpOnly` y `SameSite=Strict`, y la API JSON exige `application/json`: una web
  maliciosa abierta en tu navegador no puede escribir en los canales (CSRF).
- **Los runners piden la clave del canal**, no el token: un oneliner filtrado solo
  permite ejecutar *ese* canal (leer su comando actual y enviarle salidas), nunca escribir
  comandos ni ver otros canales. Sin clave la respuesta es el mismo 404 que para un canal
  inexistente, así que los escáneres de rutas y los nombres adivinados no obtienen nada.
  Trata el oneliner como una contraseña; si se filtra, **Cambiar clave** en la web.
- Los canales creados antes de existir las claves reciben una al arrancar el servidor:
  sus oneliners viejos sin `?c=` dejan de funcionar; cópialos de nuevo desde la web.
- Comprueba que el **código** de una solicitud coincide con el que ve la otra persona
  antes de aceptarla.
- En la red local todo va por HTTP en claro: protege contra otras webs y curiosos de la
  LAN, no contra alguien que capture el tráfico. Con `--tunnel tailscale` el tráfico va
  cifrado (WireGuard) y solo entra la tailnet; con `--tunnel cloudflare` va por HTTPS
  pero la web es pública (ver [túneles](#fuera-de-tu-red-túneles---tunnel)). Para regenerar el token, borra `.relay-token` y
  reinicia; para echar a alguien, quítale el acceso en **👥 Personas**.
- Prefiere los modos **interactivo** y **watch** (confirmación antes de ejecutar). El
  **watch directo** ejecuta en esa PC todo lo que se escriba en el canal mientras esté
  abierto: úsalo solo en canales que controles tú y ciérralo (Ctrl+C) al terminar.
- El historial y las salidas conservan lo que ejecutaste: no guardes secretos o purga.

## Pruebas

```bash
python3 tests/smoke.py          # todas; o solo algunas: python3 tests/smoke.py 2 8 10
```

Arranca un servidor temporal (datos en un directorio temporal, nunca `pastes.json`) y
prueba la API, los runners, el long-poll, bash de extremo a extremo, el modo watch, `relay
run`, la salida en vivo y varios comandos a la vez, los túneles (con `tailscale` y
`cloudflared` falsos), la web (Chromium headless), `install.sh` y los idiomas (catálogos
completos, claves usadas, errores y scripts traducidos). La de PowerShell se omite si no
hay `pwsh`; con Nix: `RELAY_SMOKE_PWSH='nix shell nixpkgs#powershell -c pwsh'`.

Redes y clientes de verdad (Linux; más lentas, por eso van aparte):

```bash
python3 tests/netlab.py         # laboratorio de red: PCs en la LAN, la tailnet e Internet, sin root
python3 tests/clients.py        # los oneliners en Docker: Alpine, Debian, Fedora, bash 3.2, pwsh
```

`netlab.py` monta varias «máquinas» como network namespaces dentro de un user namespace
(sin sudo ni imágenes, arranca en milisegundos): una PC en la red local, otra que solo
llega al servidor por la tailnet y otra de Internet que solo llega a un borde de
Cloudflare falso (HTTPS, sus cabeceras y su corte 524). Ejecutan los oneliners reales en
los tres modos (sin túnel, `--tunnel tailscale`, `--tunnel cloudflare`) y comprueban quién
entra y quién no. `clients.py` necesita Docker; bash 3.2 hace de macOS.

## Licencia

[MIT](LICENSE)

## Limitaciones conocidas

- cmd envía su salida al terminar (sin salida en vivo); bash y PowerShell la envían en vivo.
- El comando no tiene TTY: programas que piden contraseña o pantalla completa no van
  bien. Para `sudo`, usa una sesión watch con sudo (ver arriba).
- Watch no existe para cmd (usa PowerShell).
- El runner espera a que se cierre la salida del comando: si lanzas un servidor en segundo
  plano que hereda stdout, la ejecución no termina. Desacóplalo:
  `setsid nohup cmd </dev/null >/tmp/log 2>&1 &`.
- Cada ejecución es una shell nueva: `cd`, variables y PATH (p. ej. `nvm use`) no se
  conservan entre una versión y la siguiente.
- Si otro cliente edita el paste abierto en la web, el editor no se refresca solo.
- Pensado para LAN de confianza (o tu tailnet), un usuario, uso manual: el servidor es
  `http.server` de la librería estándar (un hilo por petición), no un servicio público.
  El túnel de Cloudflare es para sesiones puntuales, no para dejarlo abierto siempre.
- Los cuerpos con `Transfer-Encoding: chunked` se rechazan (411); los runners y `relay`
  siempre mandan `Content-Length`.
