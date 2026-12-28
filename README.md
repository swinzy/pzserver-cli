# pz-server

Manages Project Zomboid (Build 42) dedicated servers from the command line: start and stop, settings, sandbox options, mods and logs.

**Early version.** It works for Linux servers that it starts itself, that run as a systemd unit, or that run in a Podman or Docker container; on the same machine or over SSH. Creating servers and exports are planned.

## Install
It needs Python 3.11 or later and nothing else.

```bash
python3 build.py
install dist/pz-server ~/.local/bin/
```

## Describe your server
Write one file for each server, `~/.config/pz-server/<name>.toml`. Run `pz-server` as the user that runs the game server.

A server that `pz-server` starts itself:
```toml
program = "/home/me/pzserver"   # the installed game server
data = "/home/me/Zomboid"       # the folder with Server/ and Saves/
```

A server that runs as a systemd unit. The unit has to save the world when it stops, for example by sending `quit` to the console:
```toml
program = "/home/me/pzserver"
data = "/home/me/Zomboid"
run = "systemd"
unit = "zomboid.service"
```

A server in a container that already exists. `program` and `data` are the folders outside the container. The world is saved over RCON before the container stops, so RCON has to be on:
```toml
program = "/srv/zomboid/server"
data = "/srv/zomboid/data"
run = "container"
container = "zomboid"
```
If systemd manages the container (Quadlet), use `run = "systemd"`.

A server on another machine: see [docs/ssh.md](docs/ssh.md).

| Key | Meaning | Default |
|---|---|---|
| `name` | the server's `-servername` | `servertest` |
| `workshop` | folder with the downloaded Workshop items | `steamapps/workshop/content/108600` in `program` |
| `run` | `direct`, `systemd` or `container` | `direct` |
| `console` | how commands are sent: `fifo` (only with `direct`) or `rcon` | `fifo` with `direct`, otherwise `rcon` |
| `rcon_host` | address for RCON; the port and password come from the ini | `127.0.0.1` |
| `system_unit` | `true` for a unit of the system instead of the user | `false` |
| `engine` | `podman` or `docker` (`container`) | the one that has the container |
| `port`, `udp_port` | ports instead of those in the ini (`direct`) | the ini's |
| `memory` | such as `"8g"` (`direct`) | the game's setting |
| `steam` | `false` to run without Steam (`direct`) | `true` |
| `state` | folder for the log and the console (`direct`) | `pz-server` in `data` |

## Commands
```
pz-server [-s SERVER] COMMAND

status
start | stop | restart
send <console command>
log [-n LINES] [-f]

config  list [WORD] | get NAME | set NAME [VALUE] [-r]
sandbox list [WORD] | get NAME | set NAME [VALUE] [-r]

mods list
mods add WORKSHOP_ID [MOD_ID ...] [-r]
mods install FOLDER ... [-r]
mods enable ID ... [-r]
mods disable ID ... [-r]
mods remove ID ... [-r]
mods order MOD_ID ... [-r]

files list [PATH] [-R]
files show PATH [--head LINES | --tail LINES]
files get PATH [TARGET]

hosts install SERVER
```

- `-s` is not needed if there is only one server.
- **Changes need a stopped server**, because the game writes its settings files when it stops. With `-r` the change is checked first, then the server is stopped, changed, and always started again.
- Only the lines that change are rewritten. The previous file is kept next to it as `<file>.bak-pz-server`.
- Sandbox options in groups are named like `ZombieLore.Speed`. Options of a new mod appear after the server has started with it once.
- `set` without a value asks for it, so that a password is neither shown nor kept in the shell's history. Passwords and tokens are hidden in all output; `get --show-secrets` shows one.
- `mods add` is for the Workshop: it only changes the settings, and the server downloads the files. `mods install` copies mods from folders to the server; if one of them cannot be installed, none is.
- `mods add` finds the Mod ID by itself if the item has only one. For an item that is not public, give the Mod ID.
- `mods disable` only takes mods out of the load order: local copies and Workshop items stay on the server.
- `mods enable` turns on mods that are already on the server, and puts them at the end of the load order.
- `mods remove` also deletes the server's copy of a local mod, and takes a Workshop item off the list once none of its mods is enabled. Files that Steam downloaded stay on the disk.
- A new server asks for its admin password at the first start, or takes it from `PZ_ADMIN_PASSWORD`.
- `files` paths start with `data/` or `program/`. Passwords and tokens in text files are hidden unless you add `--show-secrets`; account databases, keys and `.env` files are not shown.
- `stop --force` ends a server that does not react, or stops a container whose world cannot be saved. What was not saved is lost.

## Use from Python
See [docs/library.md](docs/library.md).

## Tests
```bash
cd tests && PYTHONPATH=.. python3 -m unittest
```
`tests/real_game.py` tests with a real game server.

## Licence
MIT, see [LICENSE](LICENSE).
