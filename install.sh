#!/usr/bin/env bash
# Relay — instalador. Idempotente: se puede ejecutar las veces que haga falta.
#
#   Ubicación recomendada: ~/WS/bin/relay   (cámbiala con RELAY_DIR=/otra/ruta)
#
#   Desde un clon:   ~/WS/bin/relay/install.sh
#   Sin clon:        gh repo clone ZeroCode0c/relay ~/WS/bin/relay && ~/WS/bin/relay/install.sh
#
# Qué hace:
#   1. Clona el repo en $RELAY_DIR si no se ejecuta desde un clon.
#   2. Comprueba python3 (>= 3.8). Sin dependencias: no hay venv ni pip.
#   3. Enlaza la skill para agentes en ~/.claude/skills/relay-remote.
#   4. Enlaza el comando `relay` en ~/.local/bin.
set -euo pipefail

REPO="ZeroCode0c/relay"
DEFAULT_DIR="$HOME/WS/bin/relay"

say()  { printf '\033[36m▸\033[0m %s\n' "$*"; }
warn() { printf '\033[33m!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31m✗\033[0m %s\n' "$*" >&2; exit 1; }

command -v python3 >/dev/null || die "falta python3"
command -v curl    >/dev/null || die "falta curl"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' \
  || die "se necesita python3 >= 3.8 (hay $(python3 -V 2>&1))"

# 1. Ubicación del repo
self_dir="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]:-$0}")")" 2>/dev/null && pwd || true)"
if [ -n "$self_dir" ] && [ -f "$self_dir/app.py" ]; then
  DIR="$self_dir"
else
  DIR="${RELAY_DIR:-$DEFAULT_DIR}"
  if [ ! -f "$DIR/app.py" ]; then
    say "clonando $REPO en $DIR"
    mkdir -p "$(dirname "$DIR")"
    if command -v gh >/dev/null; then gh repo clone "$REPO" "$DIR"
    else git clone "https://github.com/$REPO.git" "$DIR"; fi
  fi
fi
[ "$DIR" = "$DEFAULT_DIR" ] || warn "Relay está en $DIR (la ubicación recomendada es $DEFAULT_DIR)"
say "repo: $DIR"

# 2. Sin dependencias: basta con python3 del sistema
say "python: $(python3 -V 2>&1) — sin dependencias que instalar"
[ -d "$DIR/env" ] && warn "$DIR/env/ es de una versión anterior (Flask) y ya no se usa: puedes borrarlo"
chmod +x "$DIR/bin/relay" "$DIR/install.sh"

# 3. Skill para agentes (Claude Code)
mkdir -p "$HOME/.claude/skills"
ln -sfn "$DIR/skills/relay-remote" "$HOME/.claude/skills/relay-remote"
say "skill enlazada: ~/.claude/skills/relay-remote"

# 4. Comando `relay`
mkdir -p "$HOME/.local/bin"
ln -sfn "$DIR/bin/relay" "$HOME/.local/bin/relay"
say "comando enlazado: ~/.local/bin/relay"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *)
  warn "~/.local/bin no está en tu PATH; añádelo o usa $DIR/bin/relay" ;;
esac

cat <<EOF

✓ Relay instalado.

  Arrancar el servidor:   relay serve
  Abrir la web:           la URL con ?k=TOKEN que imprime al arrancar
  Usarlo desde la IA:     "usa la skill relay-remote para ejecutar <algo> en <máquina>"
EOF
