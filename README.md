# Relay

**English** · [Español](README.es.md)

[![tests](https://github.com/ZeroCode0c/relay/actions/workflows/tests.yml/badge.svg)](https://github.com/ZeroCode0c/relay/actions/workflows/tests.yml)
![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-blue)
![no dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Send commands to any PC on your network with a single one-liner, and get the output
back.** All over HTTP: no SSH, no agents, no services to configure, nothing to install on
the other PCs.

1. Write the command in Relay's web UI (each saved command is a **channel**).
2. On the other PC, paste the channel's one-liner **once** (bash, PowerShell or cmd).
3. The saved version runs and **the output comes back by itself** to the web UI.
4. Next iteration: edit, save, and on the other PC press **↑ + Enter**. In **watch**
   mode not even that: you just confirm with `y`.

And your AI can do the same: it writes commands into a channel, you confirm them on the
other PC and it reads the output.

![Relay: the “Run on another PC” step with its three questions and the one-liner ready to copy](docs/img/en/run.png)

## What it looks like

Each channel is worked in three steps: **1 · Command**, **2 · Run on another PC** and
**3 · Outputs**. The sidebar says in plain words how each channel's last run went.

<table>
<tr>
<td width="50%"><img src="docs/img/en/command.png" alt="Step 1: the command editor"/></td>
<td width="50%"><img src="docs/img/en/outputs.png" alt="Step 3: a successful output from the laptop"/></td>
</tr>
<tr>
<td><b>1 · Command.</b> Write the command or script; <code>Ctrl+S</code> saves a new version.</td>
<td><b>3 · Outputs.</b> What each PC printed, with machine, user, duration and result. They arrive by themselves.</td>
</tr>
<tr>
<td><img src="docs/img/en/failure.png" alt="A failed run with its exit code"/></td>
<td><img src="docs/img/en/people.png" alt="People panel: approve with a role, invite and change roles"/></td>
</tr>
<tr>
<td><b>Errors in plain sight.</b> Red dot in the list, exit code and the full message.</td>
<td><b>People.</b> Approve requests choosing the role (viewer, editor or admin), invite with a link and change roles.</td>
</tr>
<tr>
<td><img src="docs/img/en/signin.png" alt="Sign-in screen: request access or use a token"/></td>
<td><p align="center"><img src="docs/img/en/mobile.png" alt="Relay on a phone" width="220"/></p></td>
</tr>
<tr>
<td><b>Sign in.</b> Whoever has no access asks for it with their name; if you gave them an invitation or a token, they paste it.</td>
<td><b>Mobile.</b> The same web UI, adapted to small screens.</td>
</tr>
</table>

<sub>Screenshots with demo data; regenerate them with <code>python3 docs/capturas.py</code>
(needs Chromium).</sub>

---

## Quick start

### Option A: let your AI install it (Claude Code or another agent)

Tell it, literally:

> Install Relay and its skill for me: `ZeroCode0c/relay`

Following the [For AI agents](#for-ai-agents-installation) section of this README, the
AI clones it into `~/WS/bin/relay` and links the skill and the `relay` command. Then:

> Start Relay

> Run `df -h` on my laptop using Relay

The first time it will give you a **watch** one-liner to paste on the laptop; from then
on, every command the AI sends asks for your confirmation (`y`) on that PC and the AI
sees the output.

### Option B: by hand (3 commands)

```bash
gh repo clone ZeroCode0c/relay ~/WS/bin/relay     # or git clone https://github.com/ZeroCode0c/relay ~/WS/bin/relay
~/WS/bin/relay/install.sh
relay serve
```

Open the `http://IP:5000/?k=TOKEN` URL it prints and you're done. The console uses your
system language (`LANG`); force one with `RELAY_LANG=en relay serve`.

With Nix (flake): `nix run github:ZeroCode0c/relay -- serve`, or add
`inputs.relay.url = "github:ZeroCode0c/relay"` and install `relay.packages.${system}.default`
(the skill is in `share/relay/skills/relay-remote`; data goes to `~/.local/share/relay`).

> **Location:** Relay is installed in **`~/WS/bin/relay`**, this system's convention;
> the skill and the docs assume that path. Another path works
> (`RELAY_DIR=/path ./install.sh`), but isn't recommended.

Server requirements: `python3` (≥ 3.8), `curl` and `git` or `gh`. **No dependencies:**
the server uses only Python's standard library (no venv, no pip). On the target PCs:
nothing (bash + curl, PowerShell, or Windows 10+ cmd).

---

## For AI agents (installation)

If the user asks you to install Relay or its skill, follow these exact steps:

1. If `~/WS/bin/relay/app.py` doesn't exist, clone:
   `gh repo clone ZeroCode0c/relay ~/WS/bin/relay`
   (or `git clone https://github.com/ZeroCode0c/relay ~/WS/bin/relay`).
2. Run `~/WS/bin/relay/install.sh`. It's idempotent; it checks `python3` and links
   `~/.claude/skills/relay-remote` and `~/.local/bin/relay`. It installs no dependencies
   (there are none).
3. Check: `~/WS/bin/relay/bin/relay help` must print the help.
4. To start the server (only if the user asks): `relay serve` in the background. Give
   the user the `…/?k=TOKEN` URL it prints.
5. To run remote commands, read and follow
   `~/WS/bin/relay/skills/relay-remote/SKILL.md`.

Don't install to another path unless the user asks.

---

## Starting

```bash
relay serve                 # = python3 ~/WS/bin/relay/app.py   (no dependencies)
```

```
🚀  Relay
   local:   http://localhost:5000/?k=TOKEN
   lan:     http://192.168.x.y:5000/?k=TOKEN
   view:    http://192.168.x.y:5000/ver   (always read-only, for any role)
   token:   TOKEN   (in .relay-token; delete it to generate another)
```

Open the URL with `?k=TOKEN` once: the browser keeps a cookie and the token disappears
from the address bar. The token is **stable** (stored in `.relay-token`).

Is the other PC on another network? `relay serve --tunnel tailscale` (secure, only your
tailnet) or `relay serve --tunnel cloudflare` (quick, public URL): see
[tunnels](#outside-your-network-tunnels---tunnel).

## Access: people and roles

Relay uses **roles**, like GitHub or Google Docs. Each person has one, chosen by an admin,
and you can change or remove it whenever you want:

| Role | What they can do |
|---|---|
| 👁 **Viewer** | See channels, commands, history and outputs; copy the one-liners |
| ✏️ **Editor** | All of the above, plus create, edit and delete commands, outputs and channel keys |
| 🛡 **Admin** | All of the above, plus approve requests, invite, change roles and remove access |

There are **two ways in**, and both end in a role decided by an admin:

1. **Request access.** Whoever opens the web UI without access types their name and
   clicks **Request access**. They get a 4-character code and wait. You see the request
   with the same code and choose their role when accepting:
   - in the web UI: the **👥 People** button in the top bar (with a badge showing how
     many people are waiting);
   - in the server console (`🔔 Relay: access request #3 · code K7QM …`);
   - with `relay access` (`relay access ok 3 editor`, `relay access no 3`).

   Once accepted, their page opens by itself with that role. Check first that the code
   matches the one the other person sees.
2. **Personal invitation.** In **👥 People → Invite someone** (or
   `relay invite Ana editor`) you create a link with a name and a role. Whoever opens it
   gets in directly. The link is personal and only shown when created; the token in it
   also works in the `X-Token` header (e.g. to use `relay` from another PC with
   `RELAY_TOKEN`).

The **master token** (`.relay-token`, printed at startup) is the initial admin: you use it
the first time (`?k=TOKEN`) and you'll always have access even if you change other roles.
The sign-in screen also lets you paste a token or an invitation
(*Were you given a token or an invitation?*).

Access is kept in a cookie (`HttpOnly`, `SameSite=Strict`, 1 year). In **👥 People** you
see who has access, how they got it and when they last signed in; you change their role
instantly or remove it (**Remove access** or `relay access rm ID`). Undecided requests
expire after 1 hour (max. 20 pending).

`/ver` is the web UI always in read-only mode, even for an admin (handy for showing it).

**One-liners don't carry the token** but the **channel key** (`?c=KEY`): a random 72-bit
string that only opens that channel's runners (`/r`, `/w`) and output posting
(`POST /o/<channel>`). The other PCs need nothing else: copy and paste. Without the key,
or with a wrong one, the server answers **404 “doesn't exist”**, exactly like for a channel
that doesn't exist, so guessing names or scanning routes doesn't even reveal whether the
channel exists. The key is changed in the web UI (*Run on another PC → Change key*) or
with `POST /api/pastes/<id>/key`; one-liners already pasted stop working (watch ones say
so and exit). The token still opens the runners, so old one-liners with `?k=TOKEN` work.

The data (`pastes.json`) and the token live next to `app.py`, wherever it's launched from.

### Environment variables

| Variable | Default | Use |
|---|---|---|
| `RELAY_PORT` | `5000` | Port |
| `RELAY_HOST` | `0.0.0.0` | Listening interface |
| `RELAY_TOKEN` | (generated) | Fixes the token (`[A-Za-z0-9_-]`, 8-128) |
| `RELAY_NOAUTH` | — | `1` disables the token (not recommended) |
| `RELAY_HOME` | next to `app.py` if writable, else `~/.local/share/relay` | Data directory (`pastes.json`, `.relay-token`) |
| `RELAY_DATA` | `pastes.json` in the data directory | Data file |
| `RELAY_DEBUG` | — | `1` logs every request to the console (without the token) |
| `RELAY_PUBLIC_URL` | — | Address(es) other PCs reach the server at that can't be detected (domain, reverse proxy, forwarded port), comma-separated; listed first |
| `RELAY_TUNNEL` | — | `tailscale` or `cloudflare`: same as `--tunnel` (see [tunnels](#outside-your-network-tunnels---tunnel)) |
| `RELAY_CLOUDFLARED` | `cloudflared` from the PATH (or `nix run`) | `cloudflared` command for `--tunnel cloudflare` |
| `RELAY_TAILSCALE` | `tailscale` | `tailscale` command for `--tunnel tailscale` |
| `RELAY_RUN_STALE` | `120` | Seconds without news from a running command before it's marked lost |
| `RELAY_LANG` | the system's (`LANG`), else `en` | Server language: console, welcome channel and scripts for those who don't pick one |

## Web UI

Designed to be used without a tutorial: each channel is worked in **numbered steps** (tabs).

- **Sidebar: Channels.** Each one shows its last result in words
  (`✓ OK on laptop · 5 minutes ago`, `✗ Failed (code 2)…`, `Not run yet`), with a
  green/red/grey dot and its legend. Search by name, content or slug.
- **1 · Command:** the editor. `Ctrl+S` saves, `Tab` indents. The channel's name in URLs
  (the `🔗 /slug` chip) doesn't change when you rename the title; you change it on purpose
  by clicking it.
- **2 · Run on another PC:** three plain-language questions and the line to paste.
  - *What system does the other PC run?* Linux/macOS (bash), Windows (PowerShell) or
    classic Windows (cmd). It comes **suggested** (from your previous choice, the
    language, the content or your system); your choice is saved in the channel.
  - *How many times?* **Just once** or **every time you save** (watch; not in cmd).
  - *Ask before running?* **Yes** (shows the command and asks for `y`) or **No** (direct).
  - Below, a sentence sums up what will happen (in red for *direct watch*), then the
    one-liner and its copy button. When you create a channel, the UI jumps to this step.
  - *The other PC reaches this server at:* which address the one-liner carries (see
    [Server addresses](#server-addresses-lan-tailscale-vpn)).
- **3 · Outputs:** each run with its result (`✓ OK` / `✗ Error · code N`), host, user,
  shell, version and duration; they arrive by themselves (long-poll). If you were waiting
  on step 2, the UI jumps here when one arrives; on another tab, it's marked `+N`.
- **Previous versions:** the last 20, with *View* and *Restore*. *Delete all* purges them
  (useful if you saved a secret).
- With no channels, the home screen explains how it works in three steps.
- **🌐** language selector in the top bar and on the sign-in screen (see
  [Languages](#languages)).
- Works **offline** (no CDNs; only Google Fonts, with a local fallback).

## One-liners

The web UI generates them (and so does `relay oneliner`). Their shape, with `IP`,
`channel` and its `KEY` (never the token):

```bash
# bash / zsh (Linux, macOS, WSL, Git Bash)
bash -c "$(curl -fsS 'http://IP:5000/r/channel.sh?c=KEY&i=1')"        # interactive
bash -c "$(curl -fsS 'http://IP:5000/r/channel.sh?c=KEY')"            # direct
bash -c "$(curl -fsS 'http://IP:5000/w/channel.sh?c=KEY')"            # watch
bash -c "$(curl -fsS 'http://IP:5000/w/channel.sh?c=KEY&direct=1')"   # direct watch (no asking)
```
```powershell
# PowerShell 5.1 and 7+
irm 'http://IP:5000/r/channel.ps1?c=KEY&i=1' | iex
irm 'http://IP:5000/w/channel.ps1?c=KEY' | iex            # watch
irm 'http://IP:5000/w/channel.ps1?c=KEY&direct=1' | iex   # direct watch (no asking)
```
```bat
:: cmd (Windows 10+ ships curl)
curl -fsSo "%TEMP%\relay-channel.cmd" "http://IP:5000/r/channel.cmd?c=KEY&i=1" && "%TEMP%\relay-channel.cmd"
```

What the downloaded script does:

- It carries the command **embedded**: what you see in interactive mode is exactly what
  runs, even if you change the channel meanwhile.
- It shows the output on screen and **sends it live**: it opens a run on the server, posts
  what's new every second while the command runs, and at the end the rest with exit code,
  host, user, shell, duration and revision (all with the same key). The web UI, `relay run`
  and `relay out -f` follow it as it arrives.
- bash: runs with `bash -c` (or `$RELAY_SHELL`). Ctrl+C during the command stops it but
  still posts what there was (exit 130).
- PowerShell: runs in its own runspace; captures every stream (errors included). Exit =
  the command's `exit N`, else `$LASTEXITCODE` of the last native command, else 1 if there
  were errors. `exit` only ends the command, never your console.
- cmd: the command is the body of a `.cmd` (use `%%i` in `for` and `exit /b N`, never
  `exit`). The output is shown and sent **at the end** (no live output for cmd).

Details:
- `/r/<channel>` without an extension uses the channel's saved shell or, if it's *auto*,
  detects PowerShell from the User-Agent (otherwise bash).
- `?rev=N` runs a specific revision (current or from the history).
- The key can also go in the `X-Relay-Key` header instead of `?c=`.
- `?l=xx` sets the language of the texts shown on the other PC (the web UI adds it when
  yours differs from the server's).
- Watch: if the channel is deleted or its key changes, it says so and exits instead of
  retrying.

### Several commands at once (watch)

A watch doesn't get stuck on a long command: each new version starts **in the background**
as soon as it's confirmed (or straight away in direct watch), while the previous ones keep
running. Each one is its own run with its own output, never mixed; on the other PC's
terminal their lines are tagged `[rev N]`.

- At most **4 at a time**; the next one starts when one finishes. Change it with
  `RELAY_JOBS=N` on the other PC (`$env:RELAY_JOBS` in PowerShell) or `&j=N` (1-16) in the
  watch URL.
- The interactive watch still asks before **each** version, one question at a time.
- Every version written by `relay run` (`?bump=1`) is run, in order, even if several arrive
  before the watch asks again. Ordinary edits saved in a row still run only the latest.
- **Ctrl+C** stops the watch and the commands still running: their output so far is sent
  with exit 130.
- Commands in the background don't have the keyboard (their stdin is `/dev/null`): a
  command that waits for input won't get it.

### sudo on the other PC (watch sessions)

`sudo` keeps its "ticket" per terminal or per process, so a ticket from one command
doesn't reach the next ones, and a command running without a terminal can't ask for the
password at all. For bash watch sessions, tick **Allow sudo in this session** in step 2
(or `relay oneliner SLUG bash watch --sudo`, i.e. `…/w/channel.sh?c=KEY&sudo=1`):

1. When the line starts, the other PC asks **once** for the sudo password and checks it
   with `sudo -S -v` (Enter = continue without sudo; 3 tries).
2. For the session it keeps the password in a private directory in memory
   (`$XDG_RUNTIME_DIR`, else `/dev/shm`; mode 0700), renews the ticket **before every
   command and every 4 minutes**, and exports **`SUDO_ASKPASS`** for any `sudo` that runs
   without a terminal. So `sudo …` and `sudo -n …` just work in every command.
3. When the watch ends (Ctrl+C, key changed, channel deleted) it deletes the password and
   runs `sudo -k`. If it's killed abruptly, the keep-alive notices within 4 minutes and
   cleans up.

Same idea as moonshell's askpass helper. Only for bash
(Linux, macOS, WSL); use it only on channels and PCs you control: while it's open,
whoever can edit the channel can run commands as root there.

### Server addresses (LAN, Tailscale, VPN)

The one-liner carries the address the other PC uses to reach the server, and that isn't
always the local IP: maybe the other PC only reaches you over Tailscale or another VPN.
Relay detects every address of the machine and labels it:

| Kind | Example |
|---|---|
| Configured (`RELAY_PUBLIC_URL`) | `https://relay.example.com` (domain, proxy, forwarded port) |
| Local network | `http://192.168.1.10:5000` |
| Tailscale (name) | `http://laptop.tail1234.ts.net:5000` — MagicDNS, doesn't change if the IP does |
| Tailscale | `http://100.101.102.103:5000` |
| VPN | WireGuard, OpenVPN, ZeroTier… interfaces (`wg*`, `tun*`, `zt*`…) |
| Public IP · Virtual | Public addresses; Docker / VM networks (listed last) |

In step 4 (*The other PC reaches this server at*) you pick the address; the choice is
remembered in your browser. By default it's the one you're using in the browser (if it
isn't `localhost`), otherwise the first one in the list. The sidebar lists them too, to
open Relay from another device. From the terminal: `relay oneliner SLUG bash watch --base
http://100.101.102.103:5000`. Once a script runs on the other PC, it posts its output to
the same address it was downloaded from.

### Outside your network: tunnels (`--tunnel`)

If the other PC is on **another network** (another house, mobile data, the office), start
Relay with a tunnel. There are two, depending on what you prefer:

| | `relay serve --tunnel tailscale` | `relay serve --tunnel cloudflare` |
|---|---|---|
| It is | **Secure** | **Quick** |
| The other PC needs | Tailscale, on your tailnet | Nothing (bash + curl, PowerShell or cmd, as always) |
| Who reaches the server | Only this PC and the devices on your tailnet | Anyone on the internet who has the URL |
| Address | `http://100.x.y.z:5000` and `http://machine.tailXXXX.ts.net:5000`, fixed | `https://some-random-words.trycloudflare.com`, **changes on every start** |
| Encryption | WireGuard end to end | HTTPS up to Cloudflare (which sees the traffic) |
| Needs on this machine | Tailscale connected (`tailscale up`) | `cloudflared` on the PATH; if missing and Nix is there, it fetches it with `nix run nixpkgs#cloudflared` |

Also with `RELAY_TUNNEL=tailscale|cloudflare`. One-liners carry the tunnel address on their
own (it's first in the list, and the one used when you open the web UI on `localhost`).

**`--tunnel tailscale`** checks that Tailscale is connected and uses this machine's IP and
MagicDNS name. **It closes, without answering, any connection that doesn't come from the
tailnet or from this same machine**: in this mode Relay is no longer open to the local
network and is never exposed to the internet. One-liners use the Tailscale IP (it works
even if the other PC has MagicDNS turned off); the name is listed as an alternative. It
needs neither `sudo` nor `tailscale serve`.

**`--tunnel cloudflare`** opens a Cloudflare *quick tunnel* (no account) and prints the URL
`https://….trycloudflare.com/?k=TOKEN`. In the background it checks that the address
answers (Cloudflare takes from seconds to minutes to publish it) and says when it's ready,
or if it takes more than 90 s. Stopping Relay closes the tunnel. Keep in mind:

- The web UI becomes **public**: the token, roles and each channel's key protect it (don't
  start with `RELAY_NOAUTH=1`). Anyone can *request* access: check the code before
  accepting.
- Quick tunnels have no uptime guarantee, and sometimes Cloudflare never publishes the
  address (error 1016): restart to get a new one, or use Tailscale.
- Cloudflare cuts requests at ~100 s: long waits (`relay wait`, `relay run`) go in 90 s
  rounds, without you noticing.
- For a fixed address through Cloudflare, create a named tunnel in your account and give
  its domain to Relay with `RELAY_PUBLIC_URL`.

## Terminal API (`/p/<slug>`)

Reading requires the **viewer** role; writing, **editor**. Authenticate with the master
token or an invitation (`?k=…` or the `X-Token` header).

```bash
H=http://192.168.x.y:5000; T='X-Token: TOKEN'

curl -H "$T" $H/p                                     # list
curl -H "$T" $H/p/notes                               # read (raw)
curl -H "$T" "$H/p/notes?rev=3"                       # an older revision
curl -H "$T" $H/p/notes --data-binary @file.txt       # create or overwrite
cat s.ps1 | curl -H "$T" -H 'X-Shell: powershell' $H/p/s --data-binary @-
curl -H "$T" $H/p/notes -X DELETE                     # delete

curl -H "$T" $H/o/notes                    # last finished output (exit/host in X-* headers)
curl -H "$T" "$H/o/notes?wait=120"         # wait for the next finished output
curl -H "$T" "$H/o/notes?live=1"           # the latest run, even if still running
curl -H "$T" "$H/o/notes/12?from=0&wait=30"   # follow run 12 from byte 0
curl -H "$T" $H/o/notes/list               # run history
```

Following a run: `X-Running` is `1` while it runs; `X-Offset` is how many bytes it has
produced so far (ask again with `?from=X-Offset`); with `?wait=S` the request waits up to
S s for something new. Only the last 256 KB of each output are kept: if `from` is older,
it starts at `X-Start`. `?rev=R&exact=1` matches only runs of revision R. A run whose PC
stops answering for `RELAY_RUN_STALE` seconds (120) is marked lost (`X-Lost: 1`, no exit
code).

How the runners send it (the same key as the one-liner, `?c=KEY`): `POST
/o/<channel>/start?rev=R` opens a run and returns its id; `POST /o/<channel>/<id>?off=N`
appends bytes from byte N: what the server already has is dropped, so retries never
duplicate, and a gap answers 409 with `X-Offset`; `&end=1&x=CODE` closes it (repeating it
changes nothing). One `POST /o/<channel>` with the whole output still works (cmd and old
one-liners).

> Use `--data-binary`, **not** `-d`: `-d @file` strips the newlines.

Optional headers when writing: `X-Lang` (the code's language), `X-Shell`
(`auto|bash|powershell|cmd`). `?bump=1` creates a new revision even if the content is
identical (re-runs in watch).

## The `relay` command (terminal and agents)

```bash
relay serve                                         # start the server
relay ls                                            # channels
echo 'uname -a' | relay run laptop --timeout 300    # write, wait, print live; remote exit code
relay out laptop -f                                 # follow the latest run while it runs
relay oneliner laptop powershell watch              # one-liner to paste on the other PC
relay oneliner laptop bash watch --base http://100.101.102.103:5000   # …reaching the server over a VPN
relay access                                        # people with access and requests (admin)
relay access ok 3 editor                            # accept with a role (default viewer)
relay access role 3 admin                           # change the role (no: reject · rm: remove)
relay invite Ana editor                             # personal invitation: prints its link
```

By default it talks to `http://localhost:5000` and reads the token from `.relay-token`;
from another PC use `RELAY_URL` and `RELAY_TOKEN`. `relay run` waits for the run of
**the revision it wrote**, prints its output **as it arrives** and exits with the remote
exit code (124 if nobody ran it in time, or if it's still running when `--timeout` ends).
Several `relay run` on the same channel can overlap (e.g. an agent sending more than one
command): with a watch on the other PC they run at the same time and each one gets its
own output. Messages follow `RELAY_LANG` or your system language. `relay help` lists everything.

## Agent skill (Claude Code)

`skills/relay-remote/SKILL.md` teaches an agent to use `relay` to run commands on other
PCs: you paste the **watch** one-liner on the target machine once, the agent writes
commands and reads the outputs, and you confirm each one. `install.sh` links it into
`~/.claude/skills/relay-remote`.

## JSON API (`/api`, used by the web UI)

| Method | Path | Action |
|---|---|---|
| GET | `/api/config` | `{auth, role, me, can_write, can_admin, addresses}` — `role`: `admin`, `editor`, `viewer` or `none`; `addresses`: `[{url, kind, iface}]` (public) |
| GET | `/api/pastes` | List (no history) with `rev`, `last_run`… |
| POST | `/api/pastes` | Create `{title, lang, content, shell, slug?}` |
| GET | `/api/pastes/<id>` | One, with history and its `key` (the list has no keys) |
| PUT | `/api/pastes/<id>` | Update any field; `slug` renames it (409 if taken) |
| DELETE | `/api/pastes/<id>` | Delete (with its outputs) |
| DELETE | `/api/pastes/<id>/history` | Purge history |
| GET | `/api/pastes/<id>/runs?since=&wait=` | Outputs, newest first, including running ones (`running`, `lost`). With `since=V`: only those changed after version `V` (also running ones receiving output), plus `ids` and the new `v` (long-poll ≤30 s). `after=ID` (old clients): finished ones with a higher id |
| DELETE | `/api/pastes/<id>/runs` | Delete outputs |
| GET | `/api/pastes/<id>/oneliners?base=` | One-liners per shell and mode (carry the channel key); `base` = server address to use |
| POST | `/api/pastes/<id>/key` | New key: invalidates previous one-liners |
| POST | `/api/access` | Request access `{name?}` → `{id, status, code}` + cookie (public) |
| GET | `/api/access/me?wait=` | Your own request's status: `pending`, `approved` (+`role`), `denied`, `none` (public) |
| GET | `/api/access?v=&wait=` | People: requests and accesses with `role` and `kind` (admin; long-poll ≤30 s if `v` changes) |
| POST | `/api/access/<id>/approve` · `/deny` | Accept `{role}` (default `viewer`) / reject (admin) |
| PUT | `/api/access/<id>` | Change `{role?, name?}` (admin) |
| DELETE | `/api/access/<id>` | Remove the access (admin) |
| POST | `/api/invites` | Invitation `{name, role}` → `{id, token, url, …}`; the token is only returned here (admin) |
| GET | `/i18n` · `/i18n/<code>.json` | Available languages and their catalogs (public) |

Permissions: GETs need the **viewer** role or higher (except those marked public);
channel and output writes, **editor**; people management, **admin** (401 without access,
403 if the role isn't enough). Roles: `viewer`, `editor`, `admin` (the API and `relay`
also accept the Spanish `lector`). JSON bodies require `Content-Type: application/json`.
Error messages come in the language of `X-Relay-Lang` or `Accept-Language`.

## Languages

Everything a person sees is translated: the web UI, API errors, the texts shown on the
other PC while running (the confirmation prompt, watch notices), the server console and
the `relay` command. Today: **English** (base) and **Spanish**.

Which language is used:

| Where | How it's chosen |
|---|---|
| Web UI | The 🌐 selector (remembered in that browser) → the browser's language → the server's → English |
| Other PC (one-liners) | The language of whoever copied the one-liner (`?l=xx`, only if it differs from the server's) |
| Console and welcome channel | `RELAY_LANG` or the system's (`LANG`) |
| `relay` command | `RELAY_LANG` or the system's; it passes it on to the server for errors |
| API | `X-Relay-Lang` or `Accept-Language` header |

A missing translation falls back to English.

### Adding a language

Relay uses **JSON message catalogs** (like i18next or Chrome extensions): one file per
language in `i18n/`, all with the same keys.

1. Copy `i18n/en.json` to `i18n/<code>.json` (ISO 639-1 code: `fr`, `de`, `pt`…).
2. Translate **the values**, never the keys. Keep the variables in braces (`{host}`,
   `{n}`…) as they are.
3. Plurals: `{"one": "…", "other": "…"}`; add `few`, `many`… if your language uses them
   (CLDR rules, applied by `Intl.PluralRules` in the web UI).
4. `_meta.name` is the language's name in the selector (in that language: “Français”);
   `_meta.yes_keys`, the keys that count as “yes” when confirming on the other PC (`oO`).
5. Check: `python3 tests/smoke.py 16` verifies it has every key, the same variables and
   nothing extra. Restart the server and it shows up in the selector by itself.
6. Optional: `README.<code>.md`, demo data in `docs/capturas.py` and
   `python3 docs/capturas.py <code>` for its screenshots.

## Storage

`pastes.json` and `.relay-token` live in the data directory: `$RELAY_HOME` if set; else
next to `app.py` when that's writable (a git clone); else, for read-only installs such as
Nix, `${XDG_DATA_HOME:-~/.local/share}/relay`. `pastes.json` is written atomically and
under a lock:

```
{ "pastes": { "<slug>": { id, title, lang, shell, content, rev, run_seq, key,
                          created, updated, history: [{saved_at, content, rev}] } },
  "runs":   { "<slug>": [ {id, at, host, user, shell, ip, exit, duration, rev,
                           output, truncated} ] },
  "access": { "<id>": { id, status, code, name, ip, ua, role, kind, created, decided,
                        last_seen, hash } } }   # hash = sha256 of the cookie/invitation
```

- The last 10 runs per channel and the last 256 KB of each output are kept.
- Starting with an old `pastes.json` migrates it automatically (`slug__x` entries created
  by curl become `x`) and leaves a copy in `pastes.json.bak-pre-migracion`.
- **Never commit `pastes.json` or `.relay-token`** (they're already in `.gitignore`).

## Security

Relay serves commands that other machines run: whoever can write to a channel can run
code wherever its one-liner is used.

- Each person signs in with **their own access and role** (approved request or personal
  invitation): you can see who they are, lower their role or remove it without affecting
  anyone else. Give everyone the minimum role they need: **editor** can already run code
  on every PC with a pasted one-liner; **admin** also decides who gets in.
- The master token is the initial admin: keep it like a password. The web UI's cookies
  are `HttpOnly` and `SameSite=Strict`, and the JSON API requires `application/json`: a
  malicious site open in your browser can't write to the channels (CSRF).
- **Runners require the channel key**, not the token: a leaked one-liner only lets
  someone run *that* channel (read its current command and post outputs to it), never
  write commands or see other channels. Without the key the answer is the same 404 as for
  a channel that doesn't exist, so route scanners and guessed names get nothing. Treat
  the one-liner like a password; if it leaks, **Change key** in the web UI.
- Channels created before keys existed get one when the server starts: their old
  one-liners without `?c=` stop working; copy them again from the web UI.
- Check that a request's **code** matches the one the other person sees before
  accepting it.
- On the local network everything goes over plain HTTP: it protects against other
  websites and curious people on the LAN, not against someone capturing traffic. With
  `--tunnel tailscale` traffic is encrypted (WireGuard) and only the tailnet gets in; with
  `--tunnel cloudflare` it goes over HTTPS but the web UI is public (see
  [tunnels](#outside-your-network-tunnels---tunnel)). To regenerate the token, delete
  `.relay-token` and restart; to kick someone out, remove their access in **👥 People**.
- Prefer the **interactive** and **watch** modes (confirmation before running).
  **Direct watch** runs on that PC everything written to the channel while it's open:
  use it only on channels you control and close it (Ctrl+C) when done.
- History and outputs keep what you ran: don't store secrets, or purge them.

## Tests

```bash
python3 tests/smoke.py          # all of them; or just some: python3 tests/smoke.py 2 8 10
```

Starts a temporary server (data in a temporary directory, never `pastes.json`) and tests
the API, the runners, long-polling, bash end to end, watch mode, `relay run`, live output
and several commands at once, the tunnels (with fake `tailscale` and `cloudflared`), the
web UI (headless Chromium), `install.sh` and the languages (complete catalogs, used keys,
translated errors and scripts). The PowerShell one is skipped without `pwsh`; with Nix:
`RELAY_SMOKE_PWSH='nix shell nixpkgs#powershell -c pwsh'`.

Real networks and real clients (Linux; slower, so they're separate):

```bash
python3 tests/netlab.py         # network lab: LAN, tailnet and internet PCs, without root
python3 tests/clients.py        # the one-liners in Docker: Alpine, Debian, Fedora, bash 3.2, pwsh
```

`netlab.py` builds several "machines" as network namespaces inside a user namespace (no
sudo, no images, it starts in milliseconds): a LAN PC, a PC that only reaches the server
over the tailnet, and an internet PC that only reaches a fake Cloudflare edge (HTTPS, its
headers and its 524 cut-off). They run the real one-liners in the three modes (no tunnel,
`--tunnel tailscale`, `--tunnel cloudflare`) and check who gets in and who doesn't.
`clients.py` needs Docker; bash 3.2 stands in for macOS.

## License

[MIT](LICENSE)

## Known limitations

- cmd sends its output at the end (no live output); bash and PowerShell send it live.
- The command has no TTY: programs that ask for a password or go full-screen don't work
  well. For `sudo`, use a watch session with sudo (see above).
- Watch doesn't exist for cmd (use PowerShell).
- The runner waits for the command's output to close: if you start a background server
  that inherits stdout, the run never ends. Detach it:
  `setsid nohup cmd </dev/null >/tmp/log 2>&1 &`.
- Each run is a new shell: `cd`, variables and PATH (e.g. `nvm use`) aren't kept from one
  version to the next.
- If another client edits the channel open in the web UI, the editor doesn't refresh by
  itself.
- Meant for a trusted LAN (or your tailnet), one user, manual use: the server is the
  standard library's `http.server` (one thread per request), not a public service. The
  Cloudflare tunnel is for one-off sessions, not to leave open all the time.
- Bodies with `Transfer-Encoding: chunked` are rejected (411); the runners and `relay`
  always send `Content-Length`.
