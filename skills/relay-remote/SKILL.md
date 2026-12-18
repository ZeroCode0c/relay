---
name: relay-remote
description: Ejecutar comandos en otras computadoras de la red local a través de Relay (canales HTTP con oneliners). Úsala cuando el usuario pida ejecutar, probar o diagnosticar algo en "la otra PC", "el portátil", "el servidor de casa", una máquina Windows/Linux de la LAN, o mencione Relay, canales o oneliners. Un humano ejecuta (y confirma) el oneliner en la máquina destino; tú escribes el comando y lees la salida.
---

# Ejecutar comandos remotos con Relay

Relay es un servidor HTTP en la LAN. Cada **canal** (slug) guarda un comando; en la
máquina destino alguien pega **una vez** un oneliner que descarga y ejecuta la versión
actual del canal y devuelve la salida y el código de salida al servidor. Tú nunca tienes
acceso directo a la máquina: escribes el comando y esperas la salida.

## Herramienta

Usa el comando `relay` (bash + curl). `install.sh` lo enlaza en `~/.local/bin/relay`; si no
está en el PATH, usa `~/WS/bin/relay/bin/relay`. Si Relay no está instalado, instálalo
siguiendo la sección «Para agentes de IA» del README (`gh repo clone ZeroCode0c/relay
~/WS/bin/relay && ~/WS/bin/relay/install.sh`). Configuración por entorno:

- `RELAY_URL` (por defecto `http://localhost:5000`)
- `RELAY_TOKEN`: si no está definido, `relay` lo lee de `.relay-token` junto a `app.py`

Comprueba primero que el servidor responde: `relay ls`. Si falla la conexión, ofrece
arrancarlo con `relay serve` (en segundo plano) y hazlo solo si el usuario acepta.

Si la máquina destino está **en otra red** (no la LAN), el servidor necesita un túnel;
pregunta al usuario cuál antes de arrancarlo:

- `relay serve --tunnel tailscale`: seguro. Ambas máquinas en la misma tailnet; Relay
  solo atiende a la tailnet (la LAN queda bloqueada). Prefiérelo si el destino tiene
  Tailscale.
- `relay serve --tunnel cloudflare`: rápido, sin instalar nada en el destino, pero la web
  queda pública en `https://….trycloudflare.com` (cambia en cada arranque). Espera a que
  la consola diga que el túnel está listo antes de entregar el oneliner.

## Flujo

1. **Elige el canal.** Usa un slug por máquina destino, p. ej. `agente-portatil`, `agente-win`.
   Pregunta al usuario qué máquina y qué shell (bash, powershell o cmd) si no lo sabes.
2. **Prepara el canal y entrega el oneliner** (solo la primera vez):
   ```bash
   echo 'echo listo' | relay put agente-portatil --shell bash
   relay oneliner agente-portatil bash watch        # o: powershell watch
   # Si la máquina destino llega al servidor por Tailscale u otra VPN (no por la red
   # local), pon esa dirección: --base http://100.x.y.z:5000 (o el nombre MagicDNS).
   # Si el servidor se arrancó con --tunnel (GET /api/config → tunnel), el oneliner ya
   # lleva la dirección del túnel: no pongas --base.
   # Las direcciones detectadas están en GET /api/config → addresses; ante la duda,
   # pregunta al usuario por qué red se conecta esa máquina.
   ```
   Pide al usuario que pegue ese oneliner en la máquina destino. El modo **watch** se queda
   esperando nuevas versiones y **pide confirmación antes de cada comando** (`[y/N]` en
   inglés, `[s/N]` en español: el idioma lo fija `RELAY_LANG` del servidor); así el
   humano revisa todo lo que ejecutas. Para cmd no hay watch: usa `relay oneliner SLUG cmd
   interactive` y el usuario lo relanza (↑ Enter) cada vez, o mejor PowerShell.
3. **Ejecuta y espera la salida:**
   ```bash
   relay run agente-portatil --timeout 300 <<'EOF'
   uname -a
   df -h /
   EOF
   ```
   `relay run` escribe el comando como una revisión nueva, espera la ejecución de **esa**
   revisión, imprime su salida **según llega** (no hace falta esperar al final para ver
   progreso) y termina con el **exit code remoto**. Una línea final en stderr indica
   `run #N · rev R · host H · exit X`.
   Puedes lanzar varios `relay run` a la vez en el mismo canal (p. ej. un comando largo y
   consultas rápidas mientras): el watch los ejecuta en paralelo (hasta 4; en la otra PC
   `RELAY_JOBS=N` lo cambia) y cada `relay run` recibe solo la salida de su revisión.
   Igualmente, el humano confirma cada uno, en orden. Solo en paralelo lo que sea
   **independiente**: el orden en que terminan no está garantizado, así que un paso que
   depende de otro (instalar → usar) se lanza cuando el anterior haya terminado.
   Si el watch se abrió con un Relay anterior, ejecuta de uno en uno (el script se
   descarga al pegar el oneliner): pide al usuario que lo relance para tener paralelo.
4. **Interpreta el resultado:**
   - exit `124` local → nadie ejecutó/confirmó a tiempo, o sigue en curso al acabar el
     timeout (lo dice el mensaje). Si no empezó: dile al usuario que confirme en la máquina
     destino (o que relance el oneliner) y vuelve a esperar con
     `relay wait SLUG --rev R --exact --timeout 300` (R lo imprime `relay run`). Si sigue en
     curso: `relay out SLUG -f` la sigue hasta el final. No reenvíes el comando.
   - exit `3` → error de conexión/servidor.
   - cualquier otro → el exit del comando remoto.

Otros subcomandos: `relay out SLUG` (última salida; `-f` sigue la que está en curso),
`relay runs SLUG` (historial; `...` = en curso),
`relay get SLUG` (comando actual), `relay rm SLUG`.

## Reglas

- **Seguridad primero.** Usa siempre el modo watch o interactive (con confirmación). No
  propongas los modos `direct` ni `watch_direct` (watch sin confirmación) salvo que el
  usuario lo pida explícitamente. Antes de comandos
  destructivos o con efectos (borrar, instalar, reiniciar servicios, cambiar config,
  `sudo`) explica qué harán y pide permiso al usuario en el chat.
- **Un paso cada vez.** Lanza comandos pequeños, lee la salida y decide el siguiente; no
  encadenes scripts largos a ciegas. El paralelo es para consultas independientes
  mientras algo largo corre, no para saltarse este ritmo.
- **No interactivos.** No hay stdin ni TTY para el comando (en watch su stdin es
  `/dev/null`): evita editores, pagers y prompts. Usa `git --no-pager`, `| cat`, `-y`/`--yes` solo con permiso. Pon límites a lo
  que puede no terminar (`timeout 30 ...`, `ping -c 4`, `Test-Connection -Count 4`).
- **sudo.** Sin más, cada comando con `sudo` pediría la contraseña en la otra PC (o
  fallaría). Si la tarea necesita sudo en Linux/macOS, entrega un watch **con sesión
  sudo**: `relay oneliner SLUG bash watch --sudo`. Al arrancar, el usuario escribe la
  contraseña una vez en esa PC; desde ahí `sudo …` / `sudo -n …` funcionan en todos los
  comandos mientras el watch siga abierto (renueva el ticket y exporta SUDO_ASKPASS).
  Explica antes al usuario qué implica (sus comandos podrán correr como root mientras
  esté abierto) y pídele permiso. Usa siempre `sudo -n …`: los comandos del watch corren
  en segundo plano y, si sudo llegara a pedir la contraseña, se quedarían detenidos; con
  `-n` fallan enseguida. Sin sesión sudo, si `sudo -n` falla, pídele que lo ejecute él o
  que relance el watch con `--sudo`.
- **Procesos que se quedan corriendo (servidores, daemons).** El runner espera a que se
  cierre la salida del comando: un proceso en segundo plano que herede stdout/stderr lo deja
  colgado hasta el timeout. Desacóplalo del todo y comprueba aparte que responde:
  ```bash
  setsid nohup python3 servidor.py </dev/null >/tmp/servidor.log 2>&1 &
  sleep 3; tail -20 /tmp/servidor.log; ss -ltnp | grep :8765; curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/
  ```
  Lo mismo con scripts del proyecto que arrancan servidores o abren el navegador
  (en WSL, `cmd.exe /c start` puede colgarse): `timeout 90 script </dev/null >log 2>&1`.
  Para apagar uno, localiza el PID por el puerto (`ss -ltnp | grep :PUERTO`) y muestra qué
  es antes de hacer `kill`.
- **Cada `relay run` es una shell nueva.** Nada persiste entre comandos (variables, `cd`,
  PATH): repite lo necesario al principio de cada uno. Con **nvm** (función de bash, no
  programa): carga `export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh"` en cada comando; no
  lo envuelvas en `timeout` (falla: «No such file or directory») y no lo pases por un pipe
  (`nvm use 22 | tail` cambia el PATH de un subproceso, no el tuyo).
- **Confirmación humana.** En watch/interactive alguien pulsa `s`: si tarda, `relay run`
  sale con 124 aunque el comando acabe ejecutándose. Usa `--timeout` amplio (300-600 s) en
  pasos largos o de instalación, y ante un 124 espera con `relay wait`, nunca reenvíes.
- **Salida acotada.** El servidor guarda los últimos 256 KB. Filtra (`| tail -n 100`,
  `| Select-Object -First 50`) en lugar de volcar archivos enormes.
- **No exfiltres secretos.** No leas ni muestres claves, tokens, contraseñas o archivos
  privados salvo que el usuario lo pida para algo concreto. Todo lo que ejecutas y su
  salida queda guardado en el servidor.
- **Accesos: nunca los decidas tú.** `relay access` lista las personas y solicitudes con su
  rol (lector, editor, admin). Aceptar (`relay access ok ID ROL`), rechazar, cambiar el rol
  (`relay access rol ID ROL`), quitar (`relay access rm ID`) o invitar
  (`relay invite NOMBRE ROL`) es decisión del usuario: hazlo solo si te lo pide para una
  persona concreta, con el rol que diga (y que haya comprobado el código). Ante la duda,
  el rol mínimo: lector.
- **Los oneliners no llevan el token**, sino la clave de su canal (`?c=…`): dáselos al
  usuario tal cual (cópialos de `relay oneliner`, nunca los construyas a mano) y no los
  publiques en sitios ajenos: quien tenga uno puede ejecutar ese canal. Si un watch dice
  «ya no existe o su clave cambió», el canal se borró o se cambió la clave: entrega el
  oneliner nuevo. Un 404 de `/r` sin clave no significa que el canal no exista.
- **Específico de shell:**
  - bash: el comando corre con `bash -c`; `exit N` está bien.
  - PowerShell: corre en su propio pipeline; `exit N` está bien (fija el exit remoto y
    no cierra la consola del usuario, en PowerShell 5+). También valen `throw` o el
    `$LASTEXITCODE` del último comando nativo. Errores no terminantes se capturan en la
    salida y dan exit 1.
  - cmd: el comando es el cuerpo de un `.cmd`: usa `%%i` en `for`, y `exit /b N`
    (nunca `exit` a secas). La salida se ve al terminar, no en vivo.
- Si el usuario cambia el comando desde la web mientras trabajas, `relay run` igualmente
  espera solo la salida de la revisión que tú escribiste.
