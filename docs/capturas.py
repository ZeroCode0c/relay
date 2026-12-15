#!/usr/bin/env python3
"""Regenera las capturas del README (docs/img/*.png) con datos de demostración.

    python3 docs/capturas.py

Arranca un servidor temporal (nunca toca pastes.json), crea canales y salidas de ejemplo
con equipos y usuarios inventados, y fotografía la web con Chromium headless. Las IPs
reales de esta máquina se sustituyen por 192.168.1.10 para no publicarlas.
"""
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import smoke as s  # noqa: E402  (reutiliza Server, Chrome y http de las pruebas)

OUT = os.path.join(ROOT, "docs", "img")
FAKE = "192.168.1.10:5000"

CANALES = [
    # slug, título, shell, comando, salidas [(host, user, exit, duración, salida)]
    ("disco", "Espacio en disco del portátil", "bash", "df -h / /home",
     [("portatil", "ana", 0, 0.04,
       "Filesystem      Size  Used Avail Use% Mounted on\n"
       "/dev/nvme0n1p2  468G  201G  244G  46% /\n"
       "/dev/nvme0n1p3  915G  612G  257G  71% /home\n")]),
    ("servicios-win", "Servicios activos en la oficina", "powershell",
     "Get-Service | Where-Object Status -eq Running |\n  Select-Object -First 6 Name, DisplayName",
     [("OFICINA-PC", "ana", 0, 1.32,
       "Name        DisplayName\n----        -----------\n"
       "AudioSrv    Windows Audio\nDhcp        DHCP Client\nDnscache    DNS Client\n"
       "EventLog    Windows Event Log\nSpooler     Print Spooler\nWinDefend   Microsoft Defender Antivirus Service\n")]),
    ("backup", "Copia de seguridad nocturna", "bash",
     "rsync -a --delete ~/fotos/ /mnt/nas/fotos/ && echo 'copia completa'",
     [("servidor-casa", "admin", 23, 2.81,
       "rsync: [Receiver] mkdir \"/mnt/nas/fotos\" failed: No such file or directory (2)\n"
       "rsync error: error in file IO (code 11) at main.c(791) [Receiver=3.2.7]\n")]),
    ("nginx", "Reiniciar nginx", "bash", "sudo -n systemctl restart nginx && systemctl is-active nginx", []),
]

FAKE_JS = """(() => {
  const real = location.host, fake = %r;
  const swap = v => JSON.parse(JSON.stringify(v).split(real).join(fake));
  if (state.config) { state.config.lan_urls = ['http://' + fake.replace(':5000', '') + ':5000']; renderLan(); }
  if (state.oneliners) state.oneliners = swap(state.oneliners);
  renderRunCtl(true);
  return true;
})()""" % FAKE


def seed(srv):
    for p in s.http(srv, "GET", "/api/pastes").json():           # quita el canal de bienvenida
        s.http(srv, "DELETE", "/api/pastes/" + p["id"])
    for slug, title, shell, content, runs in reversed(CANALES):
        key = s.http(srv, "POST", "/api/pastes", {"slug": slug, "title": title, "content": content,
                     "shell": shell, "lang": "powershell" if shell == "powershell" else "bash"}).json()["key"]
        for host, user, code, dur, out in runs:
            s.http(srv, "POST", f"/o/{slug}?rev=1&c={key}", out, auth=False,
                   headers={"Content-Type": "text/plain; charset=utf-8", "X-Exit": str(code),
                            "X-Host": host, "X-User": user, "X-Shell": shell, "X-Duration": str(dur)})
        time.sleep(0.05)
    # personas: una con acceso por invitación, otra aprobada como lectora y una esperando
    s.http(srv, "POST", "/api/invites", {"name": "Ana", "role": "editor"})
    r = s.http(srv, "POST", "/api/access", {"name": "Tablet de la cocina"}, auth=False)
    s.http(srv, "POST", f"/api/access/{r.json()['id']}/approve", {"role": "viewer"})
    s.http(srv, "POST", "/api/access", {"name": "Portátil de Luis"}, auth=False)


def shot(c, name, js=None, wait=0.5):
    if js:
        c.eval(js)
    time.sleep(wait)
    c.eval(FAKE_JS)
    time.sleep(0.2)
    c.screenshot(os.path.join(OUT, name))
    print("  ✓", os.path.relpath(os.path.join(OUT, name), ROOT))


def main():
    exe = shutil.which("chromium") or shutil.which("google-chrome")
    if not exe:
        sys.exit("hace falta chromium o google-chrome")
    os.makedirs(OUT, exist_ok=True)
    tmp = tempfile.mkdtemp()
    srv = s.Server(os.path.join(tmp, "pastes.json"))
    try:
        seed(srv)
        c = s.Chrome(exe, tempfile.mkdtemp(dir=tmp))
        try:
            c.send("Emulation.setDeviceMetricsOverride", session=True,
                   width=1280, height=800, deviceScaleFactor=1, mobile=False)
            c.open(f"{srv.base}/?k={s.TOKEN}", "document.querySelector('.run-item')")
            click = lambda sel: f"document.querySelector({sel!r}).click()"
            tab = lambda i: f"document.querySelectorAll('.tab')[{i}].click()"
            pick = lambda slug: ("[...document.querySelectorAll('.paste-item')].find(e => "
                                 f"e.textContent.includes({slug!r})).click()")
            shot(c, "ejecutar.png", tab(1))
            shot(c, "salidas.png", tab(2))
            shot(c, "comando.png", pick("Servicios activos") + ";" + tab(0), wait=0.8)
            shot(c, "fallo.png", pick("Copia de seguridad") + ";" + tab(2), wait=0.8)
            shot(c, "personas.png", "document.getElementById('btn-people').click();"
                 "[...document.querySelectorAll('.access-item small')].forEach(e => "
                 "e.textContent = e.textContent.replace(/\\d+\\.\\d+\\.\\d+\\.\\d+/, '192.168.1.23'));"
                 "document.getElementById('inv-name').value = 'Marta';", wait=0.6)
            c.eval("document.getElementById('people').close()")
            c.send("Emulation.setDeviceMetricsOverride", session=True,
                   width=390, height=844, deviceScaleFactor=2, mobile=True)
            shot(c, "movil.png", pick("Espacio en disco") + ";" + tab(1), wait=0.8)
            if c.errors():
                print("errores de consola:", c.errors())
        finally:
            c.close()
        g = s.Chrome(exe, tempfile.mkdtemp(dir=tmp))          # visitante sin token
        try:
            g.send("Emulation.setDeviceMetricsOverride", session=True,
                   width=1280, height=800, deviceScaleFactor=1, mobile=False)
            g.open(f"{srv.base}/", "document.querySelector('.login-card')")
            time.sleep(0.4)
            g.screenshot(os.path.join(OUT, "acceso.png"))
            print("  ✓ docs/img/acceso.png")
        finally:
            g.close()
    finally:
        srv.proc.terminate()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
