# pz-server

<p align="center">
  <img src="logo.png" alt="The logo of pz-server: a terminal is connected to a server that holds a game world" width="240">
</p>

Manages Project Zomboid (Build 42) dedicated servers from the command line: start and stop, settings, sandbox options, mods, logs, exports and backups.

**Early version.** It works for Linux servers that it starts itself, that run as a systemd unit, or that run in a Podman or Docker container; on the same machine or over SSH.

This is an unofficial tool. It is not affiliated with or endorsed by The Indie Stone, the makers of Project Zomboid.

## Install
**Fedora 44 and 45, AlmaLinux 10 and its relatives,** from COPR, with updates through `dnf`:
```bash
sudo dnf copr enable m1nicrusher/pz-tools
sudo dnf install pz-server
```

**You used the single file on this machine before?** Then first read [how to change over](docs/install.md#from-the-single-file-to-the-package): the old file hides the package.

**Everything else,** or without root: one file that needs Python 3.11 or later and nothing else. Download `pz-server` from the [latest release](https://github.com/swinzy/pzserver-cli/releases/latest), then:
```bash
install -Dm 755 pz-server ~/.local/bin/pz-server
```
`python3 build.py` makes the same file from the source, in `dist/`.

## A new server
`pz-server` does not install the game. SteamCMD does:
```bash
steamcmd +force_install_dir /home/me/pzserver +login anonymous +app_update 380870 validate +quit
pz-server servers create myserver --program /home/me/pzserver
pz-server start
```

## An existing server
```bash
pz-server servers add zomboid --program /home/me/pzserver --data /home/me/Zomboid
```
Run `pz-server` as the user that runs the game server. The description is in `~/.config/pz-server/<name>.toml`, which you can also write or edit by hand.

A server that `pz-server` starts itself:
```toml
program = "/home/me/pzserver"   # the installed game server
data = "/home/me/Zomboid"       # the folder with Server/ and Saves/
```

A server that runs as a systemd unit. **This is also the one for a Quadlet container** (a `.container` file), because systemd starts and stops it. The unit has to save the world when it stops, for example by sending `quit` to the console:
```toml
program = "/home/me/pzserver"
data = "/home/me/Zomboid"
run = "systemd"
unit = "zomboid.service"
```

A server in a container that you made yourself with `podman` or `docker`, without systemd. `program` and `data` are the folders outside the container. Before the container stops, the world is saved and the game is told to quit over RCON, so RCON has to be on:
```toml
program = "/srv/zomboid/server"
data = "/srv/zomboid/data"
run = "container"
container = "zomboid"
```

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
| `own_workshop` | `true` to keep Workshop downloads apart from other servers with the same `program` (`direct`) | `false`; `servers create` sets `true` |
| `steam` | `false` to run without Steam (`direct`) | `true` |
| `backups` | folder for backups, outside `data` and `program`; each server gets a folder in it | `~/.local/state/pz-server/backups` |
| `state` | folder for the log and the console (`direct`) | `pz-server` in `data` |

## Commands
```
pz-server [-s SERVER] COMMAND

status [--full]
start
restart [--backup] [--when-empty [--empty-for TIME] [--within TIME]]
stop [--backup] [--when-empty [--empty-for TIME] [--within TIME]] [--apply-pending]
restart --cancel
send <console command>
log [-n LINES] [-f]

config  list [WORD] | get NAME | set NAME [VALUE] [-r | -p]
sandbox list [WORD] | get NAME | set NAME [VALUE] [-r | -p]

mods list
mods add WORKSHOP_ID [MOD_ID ...] [-r | -p]
mods install FOLDER ... [-r | -p]
mods enable ID ... [-r | -p]
mods disable ID ... [-r | -p]
mods remove ID ... [-r | -p]
mods order MOD_ID ... [-r | -p]

pending list
pending cancel NUMBER ... | --all
pending apply

files list [PATH] [-R]
files show PATH [--head LINES | --tail LINES]
files get PATH [TARGET]
files put FILE PATH [--replace]
files remove PATH ... [-R] [--yes]

export [settings] [logs] [saves] [-o FILE] [--with-secrets] [-r]

backups create [-r]
backups list
backups get BACKUP [TARGET]
backups restore BACKUP [-r] [--yes]
backups delete BACKUP ... [--yes]

servers list
servers default [SERVER | --clear]
servers add SERVER --program FOLDER --data FOLDER [...]
servers create SERVER [--program FOLDER] [--from SERVER|FILE [--with-save]] [...]
servers edit SERVER KEY VALUE [KEY VALUE ...]
servers forget SERVER
servers delete SERVER [--force]

hosts install SERVER
```

- `-s` is not needed if there is only one server, or if you chose a default: see [Several servers](#several-servers).
- **Changes need a stopped server**, because the game writes its settings files when it stops. With `-r` the change is checked first, then the server is stopped, changed, and always started again. With `-p` (`--pending`) it waits for the next restart: see [Pending changes](#pending-changes).
- Only the lines that change are rewritten. The previous file is kept next to it as `<file>.bak-pz-server`.
- Sandbox options in groups are named like `ZombieLore.Speed`. Options of a new mod appear after the server has started with it once.
- `set` without a value asks for it, so that a password is neither shown nor kept in the shell's history. Passwords and tokens are hidden in all output; `get --show-secrets` shows one.
- `mods add` is for the Workshop: it only changes the settings, and the server downloads the files. `mods install` copies mods from folders to the server; if one of them cannot be installed, none is.
- `mods add` finds the Mod ID by itself if the item has only one: it asks Steam's public web API about the item. For an item that is not public, give the Mod ID.
- `mods disable` only takes mods out of the load order: local copies and Workshop items stay on the server.
- `mods enable` turns on mods that are already on the server, and puts them at the end of the load order.
- `mods remove` also deletes the server's copy of a local mod, and takes a Workshop item off the list once none of its mods is enabled. Files that Steam downloaded stay on the disk.
- A new server asks for its admin password at the first start, or takes it from `PZ_ADMIN_PASSWORD`.
- `files` paths start with `data/` or `program/`. Passwords and tokens in text files are hidden unless you add `--show-secrets`; databases, the game's backups, archives, keys and `.env` files are not shown. If `files get` hid something, the copy is not the same as the original, and a warning says so.
- `files put` and `files remove` are for the files that mods keep, also while the server runs: see [Files of mods](#files-of-mods).
- Console commands that need quotes go into single quotes as a whole: `send 'servermsg "Restart in 5 minutes"'`.
- `status` also shows how many players are online, if the server answers.
- `start` and `restart` return once players can join, or with a warning after 10 minutes. The server then goes on starting.
- `restart --backup` makes a backup while the server is stopped, before the pending changes. If that fails, the server starts anyway, and a warning says so.
- `restart --when-empty` waits until nobody is online: see [Restart when nobody is online](#restart-when-nobody-is-online).
- `stop --force` ends a server that does not react, or stops a container whose world cannot be saved. What was not saved is lost.

## Pending changes
With `-p` or `--pending`, a change to settings, sandbox options or mods can be made while people play. It waits, and is made when the server restarts:
```bash
pz-server mods add 1234567890 --pending
pz-server status      # also shows what waits
pz-server restart     # or any command with -r, or stop and start
```

- A change is checked when you give it, on top of those that wait already, and again when it is made. The changes are made in order, after the game has stopped and before it starts.
- If one cannot be made, the server starts without it. It goes on waiting, and `status` and `pending list` say why. `pending cancel` drops it.
- `mods install --pending` copies the mods at once, so later edits in your folder do not count.
- A change with `-r` makes the waiting ones first, and lists them before the server stops.
- A change on a stopped server, without `-p` or `-r`, also has to make the waiting ones first, and they cannot be cancelled any more after that. So it lists them and asks. In scripts it changes nothing and ends with exit code 3, unless you add `--apply-pending`.
- `stop --apply-pending` makes them as soon as the server has stopped, and leaves it stopped. After that nothing waits, so later changes do not ask. A plain `stop` leaves them waiting.
- `backups create -r` and `export -r` pack the server as it was, and the changes are made after that. `backups restore` cancels them, so that the server is as it was in the backup.
- `servers forget` and `servers delete` cancel them too.

### Restarts without pz-server
The game does not know of pending changes. If something else restarts the server, they wait for the next start or restart with `pz-server`, unless whatever starts it runs `pz-server pending apply` first.

**systemd can do that.** Add this to the unit, for Quadlet to the `.container` file:
```ini
[Service]
ExecStartPre=-%h/.local/bin/pz-server -s zomboid pending apply
```
This covers `systemctl restart`, Cockpit, a restart after a crash or after `quit` in the game, and a reboot. The `-` in front lets the server start even if this fails; what happened is in the unit's journal. It has to run as the user that has the server in its `pz-server` list, so a unit of the system needs `User=`, and the full path instead of `%h`.

**A container without systemd cannot,** for example when Docker restarts it by itself or you use `docker restart`. `pz-server` says so when a change is given.

## Restart when nobody is online
```bash
pz-server restart --when-empty --backup
pz-server status             # what waits, and later how it went; --full for all of its output
pz-server restart --cancel
```
The command returns at once. A program in the background on the server's machine asks the server every 20 seconds who is online, and restarts it once nobody has been there for 2 minutes. You can log out, also from SSH. `stop --when-empty` stops the server in the same way.

- `--empty-for 10m` changes the 2 minutes. With `--within 8h` it gives up if the server was not empty in that time; without it, it waits until you cancel it.
- If the server does not answer, for example because it is still starting or RCON is off, it counts as not empty.
- The pending changes are made as in every restart, also those that you add while it waits.
- Only one restart or stop can wait. It ends if the server is stopped or restarted in any other way: by `pz-server`, by systemd, or by a crash.
- After a reboot of the machine nothing waits any more, and `status` says so. The background program is a systemd unit where that is possible: with `run = "systemd"` or `"container"`, for a user with lingering (`loginctl enable-linger`) or for root. Otherwise it is an ordinary process, and ends if your system ends all processes of a user who logs out.
- **While it waits, new players may be kept out.** After an update of a mod on the Workshop, those who have the new version cannot join until the server has restarted. So if the players who are online stay for long, ask them for a break.

## Files of mods
Some mods read files from `mod_storage/` in the data folder. `files put` and `files remove` work there and nowhere else: settings, saves and mods have their own commands.
```bash
pz-server files put tape.txt data/mod_storage/mymod/             # keeps its name
pz-server files put tape.txt data/mod_storage/mymod/other.txt    # under another name
pz-server files remove data/mod_storage/mymod/tape.txt           # asks first
pz-server files remove -R data/mod_storage/mymod                 # a folder with everything in it
```
- The server may go on running. A new file appears in one step and only when all of it has arrived, so a mod never sees half of it. Until then it is called `.pz-server-....part`, in the same folder.
- Missing folders are made. A file that exists is only replaced with `--replace`.
- Whoever can read the folder can read the new file, so also a game that runs as another user.
- `files remove` deletes for good. In scripts it needs `--yes`. If one of several paths cannot be removed, it removes none.

For scripts, these two commands end with:

| Exit code | Meaning |
|---|---|
| 0 | done |
| 1 | anything else, such as no such file, or the file did not arrive completely |
| 2 | the command was not understood, for example because `pz-server` on the other machine is older than 0.2.3 |
| 4 | the file exists already, and `--replace` was not given |
| 5 | not allowed: not in `data/mod_storage/`, or not with this SSH key |
| 6 | the SSH connection failed. If it broke at the very end, the file may be there nevertheless |

## Exports
`export` packs the settings, or the parts that you name, into one `.tar.gz` that only you can read.

| Part | Holds |
|---|---|
| `settings` | ini, sandbox options, spawn points and regions, local mods, and the list of enabled mods |
| `logs` | the logs, with player names, Steam IDs, IP addresses and chat |
| `saves` | the world with its characters, and what mods keep in `Lua/` and `mod_storage/` |

- Passwords and tokens are hidden. `--with-secrets` keeps them and adds the player accounts: use it for moving a server, and do not share that file.
- `saves` and `--with-secrets` need a stopped server. With `-r` it is stopped, packed and started again.
- For a server on another machine, the file is saved on yours.

## Backups
A backup holds everything that belongs to one server: the world with its characters, the player accounts, the settings with their passwords, local mods, and what mods keep in `Lua/` and `mod_storage/`. Workshop downloads, the game and logs are not in it.

- `backups create` keeps it on the server's machine, in a folder that only the server's user can read and that `files` does not show.
- **The server may go on running.** It is told to save first, and its databases are copied safely. While someone plays, the world and the characters may still be a few seconds apart, and a warning says so. `-r` stops the server for an exact backup.
- `backups restore` needs a stopped server, or `-r`. It replaces all of the above, also passwords and accounts, with what is in the backup. The state before is first kept as a backup of its own, named `...-before-restore`.
- `backups get` copies a backup to your machine. **It holds passwords and accounts: do not share it.** To use such a file, make a server from it: `servers create NAME --from FILE --with-save`.
- `backups delete` deletes for good. Nothing deletes old backups by itself; `backups list` shows how much space they take.
- Backups are kept when a server is forgotten or deleted.
- `mods/`, `Lua/` and `mod_storage/` belong to the data folder. If several servers share one data folder, a restore replaces these for all of them.
- The backups are on the same machine as the server, by default on the same disk. Copy the important ones elsewhere.
- The game also makes its own backups, in `backups/` in the data folder. They lack local mods, `Lua/` and `mod_storage/`.

## Several servers
- `servers default NAME` chooses the server for commands without `-s`, and `servers default --clear` has none again. The environment variable `PZ_SERVER` comes before it, for one terminal or script; `-s` comes before both.
  - A command that can change something first says which server it took, such as `Server: live (default)`. **Look at it before you go on typing:** `restart` acts at once.
  - `servers edit`, `forget` and `delete` always need the name. If the default server is forgotten or deleted, there is no default until you choose one.
- `servers create` gives each server its own data folder, `~/.local/share/pz-server/<name>` unless you choose one with `--data`, and ports that no other server on the list uses.
- **Servers can share one installed game.** Each new server runs in `pz-server/game` in its data folder, which holds hard links to the game's files and its own Workshop downloads. It takes almost no space, and follows updates of the game at the next start. On another disk than the game, it is a full copy.
- `--from` copies the settings and local mods of another server or an export. `--with-save` also copies the world and the player accounts; the other server has to be stopped. The copy gets its own ports and RCON password, and its Discord token and other tokens are emptied.
- `servers forget` only takes a server off the list. All its files stay.
- **`servers delete` deletes the data folder for good**: world, settings, local mods and logs. It shows the folder and its size, and asks you to type the server's name. The installed game stays.
  - A server that was added, not created, needs `--force`.
  - It refuses if the server runs, belongs to a systemd unit or container, or if the folder also holds other servers, single-player saves, the game or your home folder.
- `servers` commands only work on the machine where they run, not over SSH.

## Security
- **Mods are programs.** Every mod on the server can read all its settings, also the passwords. Only add mods that you trust.
- Backups, and exports made `--with-secrets`, hold passwords and player accounts. Do not share them.
- Passwords are hidden in all output by the names of the settings and by the game's known log lines. A mod may log them in another way, so look at logs before you publish them.
- SSH keys can be limited to reading, or to changes without passwords. See [docs/ssh.md](docs/ssh.md) for what that does and does not stop.

## Use from Python
See [docs/library.md](docs/library.md).

## Tests
```bash
cd tests && PYTHONPATH=.. python3 -m unittest
```
`tests/real_game.py` and `tests/real_backup.py` test with a real game server.

## Licence
MIT, see [LICENSE](LICENSE), except for the logo: see [LICENSE-ARTWORK.md](LICENSE-ARTWORK.md).
