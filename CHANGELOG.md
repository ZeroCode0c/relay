# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Live output: bash and PowerShell runners send the output while the command runs (a run
  is opened with `POST /o/<channel>/start`, chunks go to `POST /o/<channel>/<id>?off=N`
  and the last one carries the exit code). Appends are idempotent by byte offset, so
  retries never duplicate, and they fit through the Cloudflare tunnel. The web UI shows
  runs "running" and their output growing; `relay run` and `relay wait` print it as it
  arrives; `relay out SLUG -f` follows the latest run. `GET /o/<channel>/<id>?from=N&wait=S`
  follows a run; `/o/<channel>?live=1` includes running ones. Runs that stop answering are
  marked lost after `RELAY_RUN_STALE` seconds (120). cmd still sends at the end.
- Several commands at once in one channel: the watch one-liners (bash and PowerShell) run
  each confirmed version in the background, so a long command doesn't block the next
  ones; each has its own run and output. At most 4 at a time (`RELAY_JOBS` on the other
  PC, or `&j=N`). Ctrl+C stops them and sends their output with exit 130.
- Every revision written by `relay run` (`?bump=1`) is queued: a watch runs all of them in
  order instead of skipping to the latest. `relay run` follows the exact revision it wrote
  (`/o?rev=R&exact=1`), so overlapping calls each get their own output.
- Smoke tests 20-22 (live output protocol against a model, concurrency in one channel,
  `relay run` live), a live-output check in the web test, and live/concurrent steps in
  `tests/netlab.py` (tailnet and the fake Cloudflare edge) and `tests/clients.py`.

- Tunnels to reach PCs outside your network: `relay serve --tunnel tailscale` (secure:
  only this PC and your tailnet are served, the LAN and the internet are cut off; one-liners
  use the Tailscale IP) and `relay serve --tunnel cloudflare` (quick: a public
  `https://….trycloudflare.com` quick tunnel, nothing to install on the other PC; Relay
  starts `cloudflared` — or fetches it with Nix — checks that the address answers, and
  closes it on exit). Also `RELAY_TUNNEL`, `RELAY_CLOUDFLARED` and `RELAY_TAILSCALE`.
- Behind a local proxy (`X-Forwarded-Proto: https` from loopback) one-liners use `https`,
  cookies get `Secure`, and access requests record the client's real IP (`Cf-Connecting-Ip`).
- Smoke test 19: tunnels, with fake `tailscale` and `cloudflared`.
- `tests/netlab.py`: a network lab without root (network namespaces): a LAN PC, a tailnet
  PC and an internet PC behind a fake Cloudflare edge run the real one-liners.
- `tests/clients.py`: the one-liners in Docker on Alpine, Debian, Fedora, bash 3.2 (the
  macOS one), bash 4.4 and PowerShell 7, typed into a real pseudo-terminal.
- Mobile editor: on small or short (landscape) screens the channel list becomes its own
  view (☰ button), the editor gets the whole height above the on-screen keyboard, and the
  buttons and tabs use short labels and touch-sized targets. Smoke test 18 covers it.
- `RELAY_HOME`: the data directory (`pastes.json`, `.relay-token`). By default it's still
  next to `app.py` when that's writable (a clone); read-only installs use
  `${XDG_DATA_HOME:-~/.local/share}/relay`. The `relay` command looks for the token there
  too.
- `flake.nix`: Nix package (server, web UI, `relay` command and the agent skill), running
  the smoke tests that fit in the build sandbox.
- Smoke test 17: running from a read-only directory.

### Fixed

- PowerShell: a command ending in `exit N` closed the session before its output was
  sent, so the run never showed up. The command now runs in a nested pipeline: the output
  arrives and the exit code is kept.

Earlier changes are in the commit history.

[Unreleased]: https://github.com/ZeroCode0c/relay/commits/main
