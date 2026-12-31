"""Adding, creating and deleting servers."""
import json
import os
import secrets
import shutil
import socket
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path

from . import profile
from .errors import Problem
from .export import MOD_DATA, opened_export
from .game import link_game
from .remote import Remote
from .secret import HIDDEN, is_secret
from .server import Server
from .textfile import read_text, write_text

MARK = ".created-by-pz-server"
FOLDER_KEYS = ("program", "data", "workshop", "state", "backups")
CREATE_KEYS = ("program", "data", "port", "udp_port", "memory", "steam")
# What can change without losing sight of a running server.
FREE_KEYS = {"port", "udp_port", "steam", "memory", "console", "rcon_host", "workshop", "backups"}
FIRST_PORT, FIRST_RCON_PORT = 16261, 27015
# A server tells its own players from those of other servers by these.
IDENTITY = ("ResetID", "ServerPlayerID")
GAME_ENTRIES = {"Crafting", "ItemTracker.log", "Logs", "Lua", "Recording", "Saves", "Server", "Workshop", "backups",
                "db", "messaging", "mod_storage", "mods", "options.ini", "server-console.txt", "pz-server", MARK}


def _absolute(values):
    return {key: os.path.abspath(os.path.expanduser(value)) if key in FOLDER_KEYS else value
            for key, value in values.items()}


def _local_profiles(but=None, skip_broken=False):
    for name in profile.names():
        if name != but:
            try:
                found = profile.load(name)
            except Problem:
                if not skip_broken:
                    raise
                continue
            if not isinstance(found, Remote):
                yield found


# Known servers

def add(name, values):
    """Describes an existing server. Its files stay as they are."""
    profile.check_new_name(name)
    values = _absolute(values)
    _check(name, values)
    profile.save_values(name, values)


def _check(name, values):
    new = profile.build(name, values)
    if isinstance(new, Remote):
        return
    _check_program(new.server.program)
    if not new.server.ini_path.is_file():
        found = sorted(path.stem for path in (new.server.data / "Server").glob("*.ini"))
        raise Problem(f"There is no {new.server.ini_path}." + (
            f" Servers in this folder: {', '.join(found)}. Choose one with --name." if found
            else " For a new server, use: pz-server servers create"))
    if new.run != "direct":
        new.control.state()  # whether the unit or container exists


def _check_program(program):
    try:
        json.loads((program / "ProjectZomboid64.json").read_text("utf-8"))["mainClass"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Problem(f"There is no game server in {program}. SteamCMD can install one:\n"
                      f"steamcmd +force_install_dir {program} +login anonymous +app_update 380870 validate +quit"
                      ) from None


def edit(name, changes):
    """changes: {key: value}; None removes the key."""
    old = profile.load_values(name)
    new = {**old, **_absolute({key: value for key, value in changes.items() if value is not None})}
    for key, value in changes.items():
        if value is None:
            new.pop(key, None)
    if new == old:
        return False
    _check(name, new)
    if "host" not in old and {key for key in changes if old.get(key) != new.get(key)} - FREE_KEYS:
        try:
            running = profile.build(name, old).control.is_running()
        except Problem:
            running = False  # the old description was wrong, which may be why it changes
        if running:
            raise Problem("The server is running. Stop it first.")
    profile.save_values(name, new)
    return True


# New servers

def _used_ports(but=None):
    """{port: server}"""
    used = {}
    for other in _local_profiles(but, skip_broken=True):
        ports = [getattr(other.control, key, None) for key in ("port", "udp_port")]
        try:
            ini = other.server.ini()
            ports += [int(ini.get(key)) for key in ("DefaultPort", "UDPPort", "RCONPort")
                      if key in ini and ini.get(key).strip().isdecimal()]
        except Problem:
            pass
        used.update({port: other.title for port in ports if port})
    return used


def _is_free(port, kind):
    with socket.socket(socket.AF_INET, kind) as test:
        try:
            test.bind(("", port))
        except OSError:
            return False
    return True


def _choose_ports(port, udp_port):
    """(port, UDP port, RCON port)"""
    used = _used_ports()
    if port or udp_port:
        port = port or udp_port - 1
        udp_port = udp_port or port + 1
        for wanted in (port, udp_port):
            if not 0 < wanted < 65536:
                raise Problem(f"Not a port: {wanted}")
            if wanted in used:
                raise Problem(f"Port {wanted} belongs to {used[wanted]}.")
        if port == udp_port:
            raise Problem("port and udp_port have to differ.")
    else:
        port = next(p for p in range(FIRST_PORT, 65535, 2)
                    if not {p, p + 1} & used.keys() and all(_is_free(q, socket.SOCK_DGRAM) for q in (p, p + 1)))
        udp_port = port + 1
    rcon = next(p for p in range(FIRST_RCON_PORT, 65536)
                if p not in used and p not in (port, udp_port) and _is_free(p, socket.SOCK_STREAM))
    return port, udp_port, rcon


def _source_program():
    programs = {other.server.program.resolve() for other in _local_profiles(skip_broken=True)}
    if len(programs) != 1:
        raise Problem("Where is the game server? Give its folder with --program.")
    return programs.pop()


@contextmanager
def _source(source, folder, program):
    """The server to copy from: one that is known by name, or an export."""
    if source in profile.names():
        found = profile.load(source)
        if isinstance(found, Remote):
            raise Problem(f"{source} is on another machine. Export it first, then use the file: "
                          f"pz-server -s {source} export")
        yield found.server
    elif Path(source).expanduser().is_file():
        with opened_export(Path(source).expanduser(), folder, program) as server:
            yield server
    else:
        raise Problem(f"There is no server and no file {source}.")


def create(name, values, source=None, with_save=False):
    """Makes a new server with its own data folder. Returns what the user should know about it, as lines."""
    profile.check_new_name(name)
    if with_save and not source:
        raise Problem("--with-save needs --from.")
    values = _absolute(values)
    if set(values) - set(CREATE_KEYS):
        raise Problem(f"Only for a new server: {', '.join(CREATE_KEYS)}")
    if "program" not in values:
        known = profile.load(source) if source in profile.names() else None
        values["program"] = str(known.server.program.resolve() if known and not isinstance(known, Remote)
                                else _source_program())
    _check_program(Path(values["program"]))
    values.setdefault("data", str(Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
                                  / "pz-server" / name))
    data = Path(values["data"])
    if os.path.lexists(data):
        raise Problem(f"{data} already exists. For an existing server, use: pz-server servers add")
    ports = _choose_ports(values.pop("port", None), values.pop("udp_port", None))
    described = {"program": values["program"], "data": str(data), "name": name, "own_workshop": True,
                 **{key: values[key] for key in ("memory", "steam") if key in values}}
    profile.build(name, described)
    notes = []
    try:
        data.parent.mkdir(parents=True, exist_ok=True)
        # Built beside its place, so that a failure leaves nothing half done.
        with tempfile.TemporaryDirectory(prefix=f".{data.name}.", dir=data.parent) as temp:
            new = Server(described["program"], Path(temp) / "data", name)
            new.data.mkdir(mode=0o700)
            with _source(source, data.parent, new.program) if source else nullcontext() as old:
                if old:
                    notes += _copy(old, new, with_save)
                _set_up_ini(new, ports, bool(old), with_save, notes)
            copied = link_game(new.program, new.data / "pz-server/game")
            if copied:
                notes.append(f"The game's files were copied ({copied / 1e9:.1f} GB), because they cannot be linked: "
                             "they are on another disk or belong to another user.")
            (new.data / MARK).write_text("pz-server servers delete may delete this folder.\n")
            os.rename(new.data, data)
    except (OSError, shutil.Error) as error:
        raise Problem(f"Cannot create the server: {error}") from None
    profile.save_values(name, described)
    return notes


def _copy(old, new, with_save):
    notes = []
    if with_save:
        old.check_stopped()
        if not old.saves_path.is_dir():
            raise Problem(f"There is no save of {old.name} to copy.")
    for path in old.settings_paths():
        # The spawn regions name the file with the server's own spawn points.
        text = read_text(path).replace(f'"{old.name}_spawnpoints.lua"', f'"{new.name}_spawnpoints.lua"')
        write_text(new.data / "Server" / (new.name + path.name.removeprefix(old.name)), text)
        if path == old.sandbox_path and HIDDEN in text:
            notes.append("Some sandbox options were hidden in the export. Find them with: sandbox list")
    if old.mods_path.is_dir():
        shutil.copytree(old.mods_path, new.mods_path)
    if with_save:
        shutil.copytree(old.saves_path, new.saves_path)
        for name in MOD_DATA:
            if (old.data / name).is_dir():
                shutil.copytree(old.data / name, new.data / name)
        if old.db_path.is_file():
            new.db_path.parent.mkdir()
            shutil.copy2(old.db_path, new.db_path)
        else:
            notes.append("The player accounts were not in the export. Players keep their characters.")
    return notes


def _set_up_ini(new, ports, is_copy, with_save, notes):
    ini = new.ini(create=True)
    port, udp_port, rcon_port = ports
    ini.set("DefaultPort", port, create=True)
    ini.set("UDPPort", udp_port, create=True)
    if "RCONPort" not in ini or ini.get("RCONPort").strip() != "0":
        ini.set("RCONPort", rcon_port, create=True)
    for key, value in ini.items():
        value = value.strip()
        if not is_secret(key) or not value or value in ("true", "false") or value.isdecimal() and key != "Password" \
                and key != "RCONPassword":
            continue
        if key == "RCONPassword":
            ini.set(key, secrets.token_urlsafe(18))
        elif key != "Password":
            ini.set(key, "")
            notes.append(f"{key} is empty now, so that two servers do not share it.")
        elif value == HIDDEN:
            ini.set(key, "")
            notes.append("The password for joining was hidden in the export. Anyone can join until you set one: "
                         "config set Password")
    if is_copy and not with_save:
        for key in IDENTITY:
            ini.remove(key)
    ini.save(backup=False)
    notes.append(f"Ports: {port} and {udp_port} (UDP)")


# Deleting

def _overlap(one, two):
    return one.is_relative_to(two) or two.is_relative_to(one)


def plan_delete(name, force=False):
    """Checks everything. Returns (the folder that delete() deletes, what is in it that the game does not make)."""
    found = profile.load(name)
    instead = f"To only take it off the list, use: pz-server servers forget {name}"
    if isinstance(found, Remote):
        raise Problem(f"{name} is on another machine; delete it there. {instead}")
    if found.run != "direct":
        raise Problem(f"{name} belongs to a systemd unit or a container, which would start again with an empty world. "
                      f"{instead}")
    server, data = found.server, found.server.data.resolve()
    if not data.is_dir():
        raise Problem(f"There is no folder {data}. {instead}")
    if not (data / MARK).is_file() and not force:
        raise Problem(f"{name} was not made with \"servers create\". To delete its files anyway, use --force. {instead}")
    if found.control.is_running():
        raise Problem("The server is running. Stop it first.")
    refuse = f"Cannot delete {data}: "
    if Path.home().resolve().is_relative_to(data):
        raise Problem(f"{refuse}your home folder is in it.")
    for what, path in (("the game server", server.program), ("the settings of pz-server", profile.config_folder())):
        if path.resolve().is_relative_to(data):
            raise Problem(f"{refuse}{what} is in it.")
    for other in _local_profiles(but=name):
        paths = [other.server.program, other.backups_path] + ([other.control.state] if other.run == "direct" else [])
        if _overlap(other.server.data.resolve(), data) or any(p.resolve().is_relative_to(data) for p in paths):
            raise Problem(f"{refuse}{other.title} uses it too.")
    if not server.ini_path.is_file() and not (data / MARK).is_file():
        raise Problem(f"{refuse}it does not look like the data of a server.")
    shared = sorted({path.stem for path in (data / "Server").glob("*.ini")} - {server.name}
                    | {path.name for path in (data / "Saves/Multiplayer").glob("*")} - {server.name}
                    | {path.name for path in (data / "Saves").glob("*")} - {"Multiplayer"})
    if shared:
        raise Problem(f"{refuse}it also holds other servers or saves: {', '.join(shared)}")
    if os.path.ismount(data) or not os.access(data.parent, os.W_OK | os.X_OK):
        raise Problem(f"{refuse}you may not change {data.parent}, or it is a disk of its own.")
    for here, folders, _ in os.walk(data, onerror=_cannot_read):
        for folder in (here, *(path for path in (os.path.join(here, f) for f in folders) if not os.path.islink(path))):
            if not os.access(folder, os.R_OK | os.W_OK | os.X_OK) or folder != str(data) and os.path.ismount(folder):
                raise Problem(f"{refuse}you may not delete what is in {folder}.")
    return data, sorted(path.name for path in data.iterdir() if path.name not in GAME_ENTRIES)


def _cannot_read(error):
    raise Problem(f"Cannot read {error.filename}: {error.strerror}")


def size_of(folder):
    """What deleting it gives back, in bytes."""
    files = (os.lstat(os.path.join(here, name)) for here, _, names in os.walk(folder) for name in names)
    return sum(file.st_blocks * 512 for file in files if file.st_nlink == 1)  # the game's files are still elsewhere


def delete(name, force=False):
    """Deletes the server's data folder for good and takes it off the list. The game server itself stays."""
    data, _ = plan_delete(name, force)
    # Out of the way first, so that nothing can start it half deleted.
    going = data.with_name(f".{data.name}.deleting")
    try:
        os.rename(data, going)
    except OSError as error:
        raise Problem(f"Cannot delete {data}: {error.strerror}") from None
    try:
        shutil.rmtree(going)
    except OSError as error:
        raise Problem(f"Not everything could be deleted ({error}). The rest is in {going}") from None
    profile.forget(name)
    profile.drop_pending(name)
