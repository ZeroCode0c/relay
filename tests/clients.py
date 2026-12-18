#!/usr/bin/env python3
"""
Relay con clientes de verdad: los oneliners en otras distros y shells, en Docker.

    python3 tests/clients.py               # todos los clientes
    python3 tests/clients.py alpine bash32 # solo esos

La «otra PC» es un contenedor con lo que trae una instalación normal (bash o PowerShell y
curl; nada de Relay). Cada uno corre en un pseudo-TTY, como quien pega el oneliner en una
terminal, y se responden las preguntas («¿Ejecutar?») como lo haría una persona.

bash 3.2 es la versión de macOS: así se prueba el cliente de Mac sin un Mac.
Las imágenes preparadas se guardan como relay-client-<nombre> (se reutilizan).
"""

from __future__ import annotations

import json
import os
import pty
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "clienttoken123"

# nombre → (imagen base, preparación: lo que «ya tiene» esa PC, shell)
CLIENTS = {
    "alpine":  ("alpine:3.20", "apk add --no-cache bash curl", "bash"),
    "bash32":  ("bash:3.2", "apk add --no-cache curl", "bash"),          # bash de macOS
    "bash44":  ("bash:4.4", "apk add --no-cache curl", "bash"),
    "debian":  ("debian:stable-slim", "apt-get update -qq && apt-get install -y -qq curl ca-certificates >/dev/null", "bash"),
    "fedora":  ("fedora:41", "true", "bash"),
    "pwsh":    ("mcr.microsoft.com/powershell:lts-7.4-ubuntu-22.04", "true", "powershell"),
}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Relay:
    def __init__(self):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.home = tempfile.mkdtemp(prefix="relay-clients-")
        env = dict(os.environ, RELAY_HOME=self.home, RELAY_TOKEN=TOKEN, RELAY_PORT=str(self.port),
                   RELAY_HOST="127.0.0.1", RELAY_LANG="es", RELAY_PUBLIC_URL=self.base)
        self.log = open(os.path.join(self.home, "log"), "w+")
        self.proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "app.py")], env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(self.base + "/i18n", timeout=1)
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("Relay no arrancó")

    def relay(self, *args, input=None):
        env = dict(os.environ, RELAY_URL=self.base, RELAY_TOKEN=TOKEN, RELAY_LANG="es")
        return subprocess.run([os.path.join(ROOT, "bin", "relay"), *args], input=input, env=env,
                              capture_output=True, text=True, timeout=60)

    def api(self, path):
        req = urllib.request.Request(self.base + path, headers={"X-Token": TOKEN})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)

    def put(self, slug, content, shell):
        r = self.relay("put", slug, "--shell", shell, input=content)
        assert r.returncode == 0, r.stderr

    def oneliner(self, slug, shell, mode):
        r = self.relay("oneliner", slug, shell, mode)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    def runs(self, slug):
        return self.api(f"/api/pastes/{slug}/runs")["runs"]


    def stop(self):
        self.proc.terminate()
        self.proc.wait(5)


class Term:
    """`docker run -it` dentro de un pseudo-TTY: escribe como una persona."""

    def __init__(self, image, argv):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.execvp("docker", ["docker", "run", "--rm", "-it", "--network", "host", image, *argv])
        self.buf = b""

    def _read(self, t=0.1):
        r, _, _ = select.select([self.fd], [], [], t)
        if r:
            try:
                d = os.read(self.fd, 65536)
            except OSError:
                return False
            if not d:
                return False
            self.buf += d
            for _ in range(d.count(b"\x1b[6n")):      # «¿dónde está el cursor?»: una
                os.write(self.fd, b"\x1b[1;1R")       # terminal real contesta (PSReadLine)
        return True

    def expect(self, needle: str, timeout=30, count=1):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.buf.count(needle.encode()) >= count:
                return
            if not self._read():
                break
        raise AssertionError(f"no apareció {needle!r} x{count}:\n" + self.text()[-1500:])

    def send(self, s: str):
        os.write(self.fd, s.encode())

    def wait(self, timeout=30) -> int:
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._read()
            pid, st = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                while self._read(0.05):
                    pass
                return os.waitstatus_to_exitcode(st) if hasattr(os, "waitstatus_to_exitcode") else st >> 8
        self.kill()
        raise AssertionError("no terminó:\n" + self.text()[-1500:])

    def text(self) -> str:
        return self.buf.decode("utf-8", "replace")

    def kill(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass


def image_for(name: str) -> str:
    base, prep, _ = CLIENTS[name]
    tag = f"relay-client-{name}"
    if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode == 0:
        return tag
    cid = f"relay-prep-{name}-{os.getpid()}"
    subprocess.run(["docker", "run", "--name", cid, "--network", "host", base, "sh", "-c", prep],
                   check=True, capture_output=True, timeout=600)
    subprocess.run(["docker", "commit", cid, tag], check=True, capture_output=True)
    subprocess.run(["docker", "rm", cid], capture_output=True)
    return tag


def wait_runs(relay, slug, n, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        runs = relay.runs(slug)
        if len(runs) >= n and not any(r.get("running") for r in runs):  # n, y terminadas
            return runs
        time.sleep(0.2)
    raise AssertionError(f"{slug}: se esperaban {n} ejecuciones, hay {len(relay.runs(slug))}")


def ok(cond, what):
    if not cond:
        raise AssertionError(what)


# Comandos de prueba: unicode, stderr, código de salida, salida grande y comillas raras.
BASH_CMD = r"""echo "ñandú ✓ 日本 $BASH_VERSION"
echo 'comillas "dobles" y '"'"'simples'"'"' $HOME \n literal'
echo "a stderr" >&2
head -c 300000 /dev/zero | tr '\0' 'x' | fold -w 100 | tail -n 1
exit 7"""
PS_CMD = r"""Write-Output "ñandú ✓ 日本 $($PSVersionTable.PSVersion)"
Write-Output 'comillas "dobles" y ''simples'' $HOME'
Write-Error "a stderr"
Write-Output ('x' * 100)
exit 7"""


def check_output(out: str, shell: str):
    ok("ñandú ✓ 日本" in out, f"unicode: {out[:300]!r}")
    ok('comillas "dobles" y \'simples\' $HOME' in out, f"comillas: {out[:400]!r}")
    ok("a stderr" in out, "stderr capturado")
    ok("x" * 100 in out, "salida grande")


def scenario(relay: Relay, name: str):
    image = image_for(name)
    shell = CLIENTS[name][2]
    slug = f"c-{name}"
    cmd = BASH_CMD if shell == "bash" else PS_CMD
    relay.put(slug, cmd, shell)
    wrap = (lambda line: ["bash", "-c", line]) if shell == "bash" else (lambda line: ["pwsh", "-NoProfile", "-Command", line])

    # 1) directo: ejecuta, manda la salida y el código.
    t = Term(image, wrap(relay.oneliner(slug, shell, "direct")))
    t.wait(60)
    run = wait_runs(relay, slug, 1)[0]
    ok(run["exit"] == 7, f"exit remoto: {run['exit']}\n{t.text()[-800:]}")
    check_output(run["output"], shell)

    if shell == "powershell":       # un error que corta el comando: exit 1, con lo de antes
        relay.put(slug, 'Write-Output antes-del-error; throw "boom-relay"', shell)
        Term(image, wrap(relay.oneliner(slug, shell, "direct"))).wait(60)
        run = wait_runs(relay, slug, 2)[0]
        ok(run["exit"] == 1, f"exit tras throw: {run['exit']}")
        ok("antes-del-error" in run["output"] and "boom-relay" in run["output"], run["output"][:300])
        relay.put(slug, cmd, shell)

    # 2) interactivo: enseña el comando y pregunta; «n» no ejecuta, «s» sí.
    line = relay.oneliner(slug, shell, "interactive")
    t = Term(image, wrap(line))
    t.expect("Ejecutar", 60)
    n0 = len(relay.runs(slug))
    t.send("n\r")
    t.wait(30)
    ok(len(relay.runs(slug)) == n0, "con «n» no se ejecuta")
    t = Term(image, wrap(line))
    t.expect("Ejecutar", 60)
    t.send("s\r")
    t.wait(60)
    wait_runs(relay, slug, n0 + 1)

    # 3) watch: pregunta antes de cada versión nueva.
    relay.put(slug, "echo version-uno" if shell == "bash" else "Write-Output version-uno", shell)
    t = Term(image, wrap(relay.oneliner(slug, shell, "watch")))
    try:
        t.expect("Ejecutar", 60)
        t.send("s\r")
        t.expect("version-uno", 30, count=2)            # el comando mostrado + su salida
        relay.put(slug, "echo version-dos" if shell == "bash" else "Write-Output version-dos", shell)
        t.expect("Ejecutar", 30, count=2)
        t.send("s\r")
        t.expect("version-dos", 30, count=2)
        runs = wait_runs(relay, slug, n0 + 3)
        ok("version-dos" in runs[0]["output"], "salida de la versión dos")
    finally:
        t.kill()

    # 4) watch directo: un comando largo no bloquea el siguiente (cada uno con su salida y su
    #    código, la del largo llega mientras corre) y Ctrl+C lo interrumpe: código 130, con
    #    lo que llevaba.
    say = (lambda x: f"echo {x}") if shell == "bash" else (lambda x: f"Write-Output {x}")
    nap = (lambda n: f"sleep {n}") if shell == "bash" else (lambda n: f"Start-Sleep {n}")
    relay.put(slug, say("inicial"), shell)
    t = Term(image, wrap(relay.oneliner(slug, shell, "watch_direct")))
    try:
        t.expect("inicial", 60)
        relay.put(slug, f"{say('larga-empieza')}; {nap(40)}; {say('nunca')}", shell)
        wait_until(lambda: any("larga-empieza" in r["output"] for r in relay.runs(slug) if r.get("running")),
                   30, "la larga no envió su salida mientras corre", t)
        relay.put(slug, f"{say('rapida')}; exit 3", shell)
        wait_until(lambda: any(r["output"].startswith("rapida") and r["exit"] == 3 and not r.get("running")
                               for r in relay.runs(slug)), 30, "la rápida esperó a la larga", t)
        ok(any(r.get("running") for r in relay.runs(slug)), "la larga debería seguir en curso")
        t.send("\x03")
        wait_until(lambda: not any(r.get("running") for r in relay.runs(slug)), 30,
                   "Ctrl+C no terminó la larga", t)
        larga = next(r for r in relay.runs(slug) if "larga-empieza" in r["output"])
        ok(larga["exit"] == 130 and "nunca" not in larga["output"], f"larga tras Ctrl+C: {larga['exit']} {larga['output']!r}")
        t.wait(30)
    finally:
        t.kill()


def wait_until(cond, timeout, what, term=None):
    """Espera a que se cumpla `cond`; mientras, lee la terminal (y contesta a sus preguntas,
    como haría una de verdad: si no, PowerShell se queda esperando la respuesta)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return
        if term:
            term._read(0.2)
        else:
            time.sleep(0.2)
    raise AssertionError(what)


def main() -> int:
    if subprocess.run(["docker", "info"], capture_output=True).returncode:
        print("clients: Docker no está disponible", file=sys.stderr)
        return 2
    wanted = sys.argv[1:] or list(CLIENTS)
    relay = Relay()
    failed = 0
    try:
        for name in wanted:
            t0 = time.time()
            try:
                scenario(relay, name)
                print(f"  ✓ {name:<7} ({time.time() - t0:.1f}s)", flush=True)
            except Exception as e:
                failed += 1
                print(f"  ✗ {name:<7} {e}", flush=True)
                if not isinstance(e, AssertionError):
                    traceback.print_exc()
    finally:
        relay.stop()
    if failed:
        relay.log.seek(0)
        print("── log de Relay ──\n" + relay.log.read()[-2000:])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
