# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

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

Earlier changes are in the commit history.

[Unreleased]: https://github.com/ZeroCode0c/relay/commits/main
