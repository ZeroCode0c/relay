#!/usr/bin/env python3
"""Regenerates the README screenshots (docs/img/<lang>/*.png) with demo data.

    python3 docs/capturas.py            # every language in i18n/
    python3 docs/capturas.py es         # just one

Starts a temporary server (never touches pastes.json), creates demo channels and outputs
with made-up machines and users, and photographs the web with headless Chromium. This
machine's real IPs are replaced with 192.168.1.10 so they are never published.
To add a language: add its demo data to DEMO (otherwise the English data is used).
"""
import glob
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import smoke as s  # noqa: E402  (reuses Server, Chrome and http from the tests)

FAKE = "192.168.1.10:5000"

DF = ("Filesystem      Size  Used Avail Use% Mounted on\n"
      "/dev/nvme0n1p2  468G  201G  244G  46% /\n"
      "/dev/nvme0n1p3  915G  612G  257G  71% /home\n")
SVC = ("Name        DisplayName\n----        -----------\n"
       "AudioSrv    Windows Audio\nDhcp        DHCP Client\nDnscache    DNS Client\n"
       "EventLog    Windows Event Log\nSpooler     Print Spooler\nWinDefend   Microsoft Defender Antivirus Service\n")
RSYNC = ('rsync: [Receiver] mkdir "/mnt/nas/photos" failed: No such file or directory (2)\n'
         "rsync error: error in file IO (code 11) at main.c(791) [Receiver=3.2.7]\n")

# Per language: channels (slug, title, shell, command, outputs [(host, user, exit, secs, output)]),
# people (invited editor, approved viewer, pending request, name typed in the invite box)
DEMO = {
    "en": {
        "channels": [
            ("disk", "Laptop disk space", "bash", "df -h / /home", [("laptop", "ana", 0, 0.04, DF)]),
            ("win-services", "Running services at the office", "powershell",
             "Get-Service | Where-Object Status -eq Running |\n  Select-Object -First 6 Name, DisplayName",
             [("OFFICE-PC", "ana", 0, 1.32, SVC)]),
            ("backup", "Nightly backup", "bash",
             "rsync -a --delete ~/photos/ /mnt/nas/photos/ && echo 'backup done'",
             [("home-server", "admin", 23, 2.81, RSYNC)]),
            ("nginx", "Restart nginx", "bash", "sudo -n systemctl restart nginx && systemctl is-active nginx", []),
        ],
        "people": ("Ana", "Kitchen tablet", "Luis's laptop", "Marta"),
    },
    "es": {
        "channels": [
            ("disco", "Espacio en disco del portátil", "bash", "df -h / /home", [("portatil", "ana", 0, 0.04, DF)]),
            ("servicios-win", "Servicios activos en la oficina", "powershell",
             "Get-Service | Where-Object Status -eq Running |\n  Select-Object -First 6 Name, DisplayName",
             [("OFICINA-PC", "ana", 0, 1.32, SVC)]),
            ("backup", "Copia de seguridad nocturna", "bash",
             "rsync -a --delete ~/fotos/ /mnt/nas/fotos/ && echo 'copia completa'",
             [("servidor-casa", "admin", 23, 2.81, RSYNC.replace("photos", "fotos"))]),
            ("nginx", "Reiniciar nginx", "bash", "sudo -n systemctl restart nginx && systemctl is-active nginx", []),
        ],
        "people": ("Ana", "Tablet de la cocina", "Portátil de Luis", "Marta"),
    },
}

FAKE_JS = """(() => {
  const real = location.host, fake = %r;
  const swap = v => JSON.parse(JSON.stringify(v).split(real).join(fake));
  const list = [{url:'http://' + fake, kind:'lan', iface:'wlan0'},
                {url:'http://laptop.tail1234.ts.net:5000', kind:'tailscale_name'},
                {url:'http://100.101.102.103:5000', kind:'tailscale', iface:'tailscale0'}];
  addresses = () => list;
  state.base = list[0].url;
  renderLan();
  if (state.activeId) loadOneliners(state.activeId);     // pide los oneliners con la dirección de ejemplo
  renderRunCtl(true);
  return true;
})()""" % FAKE


def seed(srv, demo):
    for p in s.http(srv, "GET", "/api/pastes").json():           # drop the welcome channel
        s.http(srv, "DELETE", "/api/pastes/" + p["id"])
    for slug, title, shell, content, runs in reversed(demo["channels"]):
        key = s.http(srv, "POST", "/api/pastes", {"slug": slug, "title": title, "content": content,
                     "shell": shell, "lang": "powershell" if shell == "powershell" else "bash"}).json()["key"]
        for host, user, code, dur, out in runs:
            s.http(srv, "POST", f"/o/{slug}?rev=1&c={key}", out, auth=False,
                   headers={"Content-Type": "text/plain; charset=utf-8", "X-Exit": str(code),
                            "X-Host": host, "X-User": user, "X-Shell": shell, "X-Duration": str(dur)})
        time.sleep(0.05)
    invited, viewer, pending, _ = demo["people"]
    s.http(srv, "POST", "/api/invites", {"name": invited, "role": "editor"})
    r = s.http(srv, "POST", "/api/access", {"name": viewer}, auth=False)
    s.http(srv, "POST", f"/api/access/{r.json()['id']}/approve", {"role": "viewer"})
    s.http(srv, "POST", "/api/access", {"name": pending}, auth=False)


def shots(exe, lang):
    demo = DEMO.get(lang, DEMO["en"])
    out = os.path.join(ROOT, "docs", "img", lang)
    os.makedirs(out, exist_ok=True)

    def shot(c, name, js=None, wait=0.5, fake=True):
        if js:
            c.eval(js)
        time.sleep(wait)
        if fake:
            c.eval(FAKE_JS)
            time.sleep(0.6)
        c.screenshot(os.path.join(out, name))
        print("  ✓", os.path.relpath(os.path.join(out, name), ROOT))

    def browser(tmp):
        c = s.Chrome(exe, tempfile.mkdtemp(dir=tmp))
        c.send("Emulation.setDeviceMetricsOverride", session=True,
               width=1280, height=800, deviceScaleFactor=1, mobile=False)
        return c

    tmp = tempfile.mkdtemp()
    srv = s.Server(os.path.join(tmp, "pastes.json"), lang=lang)
    try:
        seed(srv, demo)
        title = {slug: t for slug, t, *_ in demo["channels"]}
        slugs = [c[0] for c in demo["channels"]]
        tab = lambda i: f"document.querySelectorAll('.tab')[{i}].click()"
        pick = lambda slug: ("[...document.querySelectorAll('.paste-item')].find(e => "
                             f"e.textContent.includes({title[slug]!r})).click()")
        c = browser(tmp)
        try:
            c.open(f"{srv.base}/?k={s.TOKEN}", "document.querySelector('.login-card,.run-item')")
            c.eval(f"localStorage.setItem('relay.lang', {lang!r})")
            c.open(f"{srv.base}/", "document.querySelector('.run-item')")
            shot(c, "run.png", tab(1))
            shot(c, "outputs.png", tab(2))
            shot(c, "command.png", pick(slugs[1]) + ";" + tab(0), wait=0.8)
            shot(c, "failure.png", pick(slugs[2]) + ";" + tab(2), wait=0.8)
            shot(c, "people.png", "document.getElementById('btn-people').click();"
                 "[...document.querySelectorAll('.access-item small')].forEach(e => "
                 "e.textContent = e.textContent.replace(/\\d+\\.\\d+\\.\\d+\\.\\d+/, '192.168.1.23'));"
                 f"document.getElementById('inv-name').value = {demo['people'][3]!r};", wait=0.6)
            c.eval("document.getElementById('people').close()")
            c.send("Emulation.setDeviceMetricsOverride", session=True,
                   width=390, height=844, deviceScaleFactor=2, mobile=True)
            shot(c, "mobile.png", pick(slugs[0]) + ";" + tab(1), wait=0.8)
            if c.errors():
                print("console errors:", c.errors())
        finally:
            c.close()
        g = browser(tmp)                                     # visitor without access
        try:
            g.open(f"{srv.base}/", "document.querySelector('.login-card')")
            g.eval(f"localStorage.setItem('relay.lang', {lang!r})")
            g.open(f"{srv.base}/", "document.querySelector('.login-card')")
            shot(g, "signin.png", wait=0.4, fake=False)
        finally:
            g.close()
    finally:
        srv.proc.terminate()
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    exe = shutil.which("chromium") or shutil.which("google-chrome")
    if not exe:
        sys.exit("chromium or google-chrome is required")
    langs = sys.argv[1:] or sorted(os.path.basename(f)[:-5] for f in glob.glob(os.path.join(ROOT, "i18n", "*.json")))
    for lang in langs:
        shots(exe, lang)


if __name__ == "__main__":
    main()
