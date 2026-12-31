# The `pzserver` package

The command line is a thin layer over this package. It uses only Python's standard library, never prints, asks or exits, and raises `Problem` with a message for the user.

## Where it is, and what stays the same
The RPM has it in `/usr/share/pz-server`; put that folder into `sys.path` or `PYTHONPATH`. It works with every Python from 3.11 on, also in a container that has another version than the host.

**The library** is what `pzserver` itself exports (`pzserver.__all__`) with its public methods and attributes, those without a leading `_`, and `pzserver.__version__`. Everything else, such as `pzserver.cli` and `pzserver.profile`, may change at any time.

Version numbers tell when the library breaks. `pzserver.__version__` is the version of the package:

- While it begins with `0.`: only a new middle number (`0.2.x` to `0.3.0`) may remove or change something. A new last number (`0.2.1`) only adds and repairs.
- From `1.0` on: only a new first number may.

So a program that needs 0.2.0 asks for "at least 0.2.0, below 0.3", in an RPM:
```spec
Requires: (pz-server >= 0.2.0 with pz-server < 0.3)
```
What breaks is listed in the release notes. Commands and options of `pz-server` follow the same rule; the wording of messages does not.

```python
from pzserver import Process, Server

control = Process(program, data, "servertest", port=16261, udp_port=16262, steam=False)
server = Server(program, data, "servertest", control=control)

ini = server.ini(create=True)
ini.set("PauseEmpty", "false", create=True)
ini.save()
server.add_local("/path/to/MyMod")

control.start(timeout=240, admin_password="...")
control.send("players")
control.stop(timeout=60, force=True)
print(control.read_log())
```

## Settings files
`IniFile(path, create=False)` and `SandboxFile(path, create=False)`: `get(name)`, `set(name, value, create=False)`, `items()`, `about(name)` (the game's comment), `name in file`, `text()`, `save(backup=True)`.

- `create=True` for the file starts an empty one if there is none; for `set` it adds a name that is not there.
- `set` refuses values that the game's own comments rule out. ini values are text. Sandbox values are `bool`, `int`, `float` or `str`; text is turned into the type of an existing option.
- `SandboxFile.choices(name)` gives `{number: meaning}`.
- `save` replaces the file in one step and keeps its permissions; new files are readable by the owner only.

## `Server(program, data, name="servertest", workshop=None, control=None)`
- Paths: `ini_path`, `sandbox_path`, `saves_path`, `db_path`, `logs_path`, `console_log_path`, `mods_path`.
- `ini()` and `sandbox()` give the files. With a `control`, saving raises `Problem` while the server runs.
- `mods()`, `set_mods(ids)` (load order), `add_workshop(item, ids=())`, `add_local(folder)`, `copy_local(mod)`, `enable(*names)` (mods already on the server), `disable(*names)` (keeps files and Workshop items), `remove(*names)` (also deletes local copies), `delete_local(mod_id)`, `missing_requirements()`.
- `local_mods()` gives the mods in the server's mods folder, and `item_mods(item)` those of a downloaded Workshop item, as `Mod`.
- `plan_workshop`, `plan_local`, `plan_enable`, `plan_disable`, `plan_remove` and `plan_order` work out a new `ModList` without changing anything; `save_mod_list(new, expected=old)` writes it.

## `read_mod(folder, game_version=None)` and `find_mods(folder, game_version=None)`
`Mod` has `id`, `name`, `folder`, `info_path`, `requires` and `build41_only`. As the game does, only the newest version folder and then `common/` are read. A mod with nothing but a `mod.info` in its own folder has `build41_only` set.

## `Process(program, data, name="servertest", state=None, port=None, udp_port=None, steam=True, memory=None, java_args=(), classpath=(), main_class=None, own_workshop=False)`
- `spawn(admin_password=None)` returns at once; `wait_started(timeout)` follows. `start(timeout, admin_password)` does both.
- `StartTimeout` means that the server is still starting. It is not stopped.
- `stop(timeout, force=False)` returns `"quit"`, `"SIGTERM"`, `"SIGKILL"`, or `None` if it did not run. `kill()` ends it like a crash.
- `run_id()` is another one after each start; `SystemdUnit` and `Container` have it too.
- `pid()`, `is_running()`, `send(line)`, `read_log()`, `log_path`, `previous_log_path`.
- This package never writes to `program`, but the game downloads Workshop items into it. Servers that share one and use the Workshop need `own_workshop=True`: they disturb each other's downloads otherwise.
- `java_args`, `classpath` and `main_class` are also attributes, which can be changed before the start.
- `pass_fds`: set it before the start to let the server inherit open file descriptors. A lock (`flock`) on such a file is held until the server ends, even after the caller has exited.
- The admin password is typed into the console and never becomes an argument.

`SystemdUnit(unit, user=True)` and `Container(name, engine=None, save=None, quit=None)` have `is_running()`, `state()`, `run_id()`, `start()` and `stop()`. They return at once from `start()`; to wait until players can join, make a `StartWatch(control, server.console_log_path)` before `start()` and call its `wait(timeout)` after it. `save` is called before the container stops; if it raises `Problem`, the container goes on running unless `force=True`. It has to return only when the world is written. `quit` is called after it and tells the game to end, because in some images the stop signal does not reach the game.

## `Pending(server, folder)`
Changes that wait until the server is stopped. `folder` is for this server alone, and outside its data folder.

- `add(Change("config", "set", ("MaxPlayers",), "8"))` checks a change and keeps it. The groups are `config`, `sandbox` and `mods`, the commands those of the command line. `Change("mods", "add", ids, item="123")` is for the Workshop; `add(Change("mods", "install"), folders)` copies the mods.
- `apply()` makes the changes, with the server stopped, and returns them. Those with an `error` could not be made and go on waiting.
- `list()`, `cancel(*numbers)` (all without numbers). `with pending.trial() as server:` gives a copy of the settings with the changes made.

`SystemdUnit.is_running()` is `False` in an `ExecStartPre` of the same unit, so that `apply()` works there.

## Secrets
`is_secret(name)` tells whether a setting holds a password, a token or the like. `redact(text)` hides their values in settings and log lines.

## `Backups(server, folder)`
`folder` is for this server alone, and outside its data and program folders.

- `create(live=False)` needs a stopped server. With `live=True` the server may run, but the caller first has to let it save and wait for `Saving took` in its log: it says `World saved` before it begins.
- `list()` gives `Backup(name, path, size, live)`, oldest first. `get(name)`, `delete(*names)`.
- `with backups.opened(name) as restore:` unpacks and checks a backup, also while the server runs. `restore()` then needs a stopped server, first makes a backup of the present state, and returns that.
