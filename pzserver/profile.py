"""The servers that the command line knows: one <name>.toml each."""
import json
import os
import re
import shutil
import time
import tomllib
from pathlib import Path

from .backup import Backups, players_in
from .container import Container
from .errors import Problem
from .pending import Pending
from .process import STARTED, Process
from .rcon import send_command
from .remote import Remote
from .server import Server, workshop_folder
from .systemd import SystemdUnit
from .textfile import read_text, write_text
from .waiting import Waiting

KEYS = {"program": str, "data": str, "name": str, "workshop": str, "run": str, "console": str,
        "port": int, "udp_port": int, "steam": bool, "own_workshop": bool, "memory": str, "state": str,
        "unit": str, "system_unit": bool, "container": str, "engine": str, "rcon_host": str, "backups": str}
REMOTE_KEYS = {"host": str, "server": str, "command": str}
ABOUT = {"program": "folder of the installed game server", "data": "folder with Server/ and Saves/",
         "name": "the server's -servername (default: servertest)", "workshop": "folder of the Workshop items",
         "run": "direct, systemd or container (default: direct)", "console": "fifo or rcon",
         "port": "instead of DefaultPort in the ini", "udp_port": "instead of UDPPort in the ini",
         "steam": "true or false", "own_workshop": "true to keep Workshop downloads apart from other servers", "memory": "such as 8g", "state": "folder for the log and the console",
         "unit": "the systemd unit", "system_unit": "true if it is not a user unit",
         "container": "name of the container", "engine": "podman or docker", "rcon_host": "address for RCON",
         "backups": "folder for backups; not in data or program",
         "host": "another machine, such as ssh:myserver", "server": "its name on that machine",
         "command": "where pz-server is on that machine"}
VARIABLE = "PZ_SERVER"  # names the server for commands without -s
SAVED = "Saving took"
SAVE_SECONDS, PLAYERS_SECONDS, POLL_SECONDS = 120, 5, 0.2
RUN_KEYS = {"direct": {"port", "udp_port", "steam", "memory", "state", "own_workshop"},
            "systemd": {"unit", "system_unit"},
            "container": {"container", "engine"}}


def config_folder():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "pz-server"


def state_folder():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "pz-server"


def pending_folder(name):
    return state_folder() / "pending" / name


def waiting_folder(name):
    return state_folder() / "waiting" / name


def names():
    return sorted(path.stem for path in config_folder().glob("*.toml"))


def check_keys(values, allowed):
    for key, value in values.items():
        if key not in allowed:
            raise Problem(f"unknown key {key}")
        if type(value) is not allowed[key]:
            raise Problem(f"{key} has the wrong type")


def path_of(name):
    return config_folder() / f"{name}.toml"


def check_new_name(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
        raise Problem(f"Not a usable name: {name!r}. Use letters, digits, '-', '_' and '.'.")
    if name in names():
        raise Problem(f"There is already a server {name}.")


def _check_known(name):
    if name not in names():
        raise Problem(f"There is no server {name}. Known: {', '.join(names()) or 'none'}")


def _default_path():
    return config_folder() / "default"


def default():
    """The server that "servers default" chose, or None."""
    try:
        return _default_path().read_text("utf-8").strip() or None
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise Problem(f"Cannot read {_default_path()}: {error}") from None


def set_default(name):
    """None: no default any more."""
    if name is not None:
        _check_known(name)
        write_text(_default_path(), name + "\n", backup=False)
        return
    try:
        _default_path().unlink(missing_ok=True)
    except OSError as error:
        raise Problem(f"Cannot remove {_default_path()}: {error.strerror}") from None


def choose():
    """The server for a command without -s, and what chose it: "PZ_SERVER", "default", or None for the only one."""
    known = names()
    for source, name in ((VARIABLE, os.environ.get(VARIABLE)), ("default", default())):
        if name:
            if name not in known:
                raise Problem(f"There is no server {name}, which {source} names. Known: {', '.join(known) or 'none'}"
                              if source == VARIABLE else f"The default server {name} is not on the list any more. "
                              f"Choose another with: pz-server servers default NAME")
            return name, source if len(known) > 1 else None
    if len(known) != 1:
        raise Problem(f"Choose a server with -s: {', '.join(known)}" if known
                      else "No server is set up. Use: pz-server servers add, or servers create")
    return known[0], None


def load(name=None):
    """A Profile, or a Remote for a server on another machine."""
    if name is None:
        name, _ = choose()
    values = load_values(name)
    try:
        return build(name, values)
    except Problem as problem:
        raise Problem(f"{path_of(name)}: {problem}") from None


def load_values(name):
    _check_known(name)
    try:
        return tomllib.loads(path_of(name).read_text("utf-8"))
    except (OSError, ValueError) as error:
        raise Problem(f"Cannot read {path_of(name)}: {error}") from None


def build(name, values):
    if "host" in values:
        check_keys(values, REMOTE_KEYS)
        return Remote(name, **values)
    return Profile(name, values)


def value_of(key, text):
    """The text as the type that the key needs."""
    kind = {**KEYS, **REMOTE_KEYS}.get(key)
    if kind is None:
        raise Problem(f"unknown key {key}. Known: {', '.join([*KEYS, *REMOTE_KEYS])}")
    if kind is bool:
        if text not in ("true", "false"):
            raise Problem(f"{key} has to be true or false")
        return text == "true"
    if kind is int:
        if not (text.isascii() and text.isdecimal()):
            raise Problem(f"{key} has to be a number")
        return int(text)
    return text


def _to_toml(value):
    return json.dumps(value, ensure_ascii=False)


def save_values(name, values):
    """Writes a new file, or changes only the lines that differ."""
    build(name, values)
    path = path_of(name)
    if not path.exists():
        write_text(path, "".join(f"{key} = {_to_toml(value)}\n" for key, value in values.items()))
        return
    old, lines = load_values(name), read_text(path).splitlines()
    for key in [*old, *(key for key in values if key not in old)]:
        if key in old and key in values and old[key] == values[key]:
            continue
        found = [i for i, line in enumerate(lines) if re.match(rf"\s*{key}\s*=", line)]
        if key not in values:
            lines = [line for i, line in enumerate(lines) if i not in found]
        elif found:
            lines[found[0]] = re.sub(r"""(=\s*)("[^"]*"|'[^']*'|[^\s#"']+)""",
                                     lambda match: match[1] + _to_toml(values[key]), lines[found[0]], count=1)
        else:
            lines.append(f"{key} = {_to_toml(values[key])}")
    text = "".join(line + "\n" for line in lines)
    try:
        same = tomllib.loads(text) == values
    except ValueError:
        same = False
    if not same:
        raise Problem(f"Cannot change {path} by itself. Edit it by hand.")
    write_text(path, text)


def forget(name):
    """Removes the description only, and does not choose another default. Returns its text."""
    _check_known(name)
    try:
        text = path_of(name).read_text("utf-8", "replace")
        path_of(name).unlink()
    except OSError as error:
        raise Problem(f"Cannot remove {path_of(name)}: {error.strerror}") from None
    if default() == name:
        set_default(None)
    return text


def drop_pending(name):
    """Also a waiting restart. So that another server with this name does not get them."""
    Waiting(waiting_folder(name)).cancel()
    for folder in (pending_folder(name), waiting_folder(name)):
        shutil.rmtree(folder, ignore_errors=True)


class Profile:
    def __init__(self, title, values):
        check_keys(values, KEYS)
        for key in ("program", "data"):
            if not values.get(key):
                raise Problem(f"{key} is missing")
        folder = {key: Path(values[key]).expanduser() for key in ("program", "data", "workshop", "state", "backups")
                  if key in values}
        for key, path in folder.items():
            if not path.is_absolute():
                raise Problem(f"{key} has to be an absolute path")
        self.title = title
        self.run = values.get("run", "direct")
        if self.run not in RUN_KEYS:
            raise Problem(f"run has to be one of: {', '.join(RUN_KEYS)}")
        wrong = {key for run, keys in RUN_KEYS.items() if run != self.run for key in keys} & set(values)
        if wrong:
            raise Problem(f"not used with run = \"{self.run}\": {', '.join(sorted(wrong))}")
        name = values.get("name", "servertest")
        if self.run == "direct":
            control = Process(folder["program"], folder["data"], name, folder.get("state"), values.get("port"),
                              values.get("udp_port"), values.get("steam", True), values.get("memory"),
                              own_workshop=values.get("own_workshop", False))
        elif self.run == "container":
            if not values.get("container"):
                raise Problem("container is missing")
            control = Container(values["container"], values.get("engine"), self.save_world,
                                lambda: self.send("quit"))
        else:
            if not values.get("unit"):
                raise Problem("unit is missing")
            control = SystemdUnit(values["unit"], not values.get("system_unit", False))
        self.console = values.get("console", "fifo" if self.run == "direct" else "rcon")
        if self.console not in ("fifo", "rcon") or (self.console == "fifo" and self.run != "direct"):
            raise Problem("console has to be rcon, or fifo with run = \"direct\"")
        self.rcon_host = values.get("rcon_host", "127.0.0.1")
        self.control = control
        self.backups_path = folder.get("backups", state_folder() / "backups") / title
        workshop = folder.get("workshop")
        if self.run == "direct" and control.own_workshop and not workshop:
            workshop = workshop_folder(control.game)
        self.server = Server(folder["program"], folder["data"], name, workshop, control)

    @property
    def log_path(self):
        return self.control.log_path if self.run == "direct" else self.server.console_log_path

    @property
    def backups(self):
        return Backups(self.server, self.backups_path)

    @property
    def pending(self):
        return Pending(self.server, pending_folder(self.title))

    @property
    def waiting(self):
        return Waiting(waiting_folder(self.title))

    def _wait_reply(self, line, find, seconds):
        """Sends a command and waits until find(reply and new log) gives something. None if it takes too long."""
        if self.run == "direct" and STARTED not in self.control.read_log():
            # A new server may be asking for its admin password, and would take the command for it.
            raise Problem("The server is still starting.")
        try:
            with open(self.log_path, "rb") as log:
                start = log.seek(0, os.SEEK_END)
                reply = self.send(line)
                deadline = time.monotonic() + seconds
                while True:
                    late = time.monotonic() > deadline
                    log.seek(start)
                    found = find(reply + "\n" + log.read().decode("utf-8", "replace"))
                    if found is not None or late:
                        return found
                    time.sleep(POLL_SECONDS)
        except OSError as error:
            raise Problem(f"Cannot read {self.log_path}: {error.strerror}") from None

    def players(self):
        """How many players are on the running server; None if it does not say."""
        return self._wait_reply("players", players_in, PLAYERS_SECONDS)

    def save_world(self):
        """Returns once the running server has written its files."""
        # It says "World saved" before it begins. An automatic save may have ended just before that.
        if not self._wait_reply("save", lambda text: SAVED in text.partition("World saved")[2] or None, SAVE_SECONDS):
            raise Problem(f"The server did not save the world within {SAVE_SECONDS} seconds.")

    def send(self, line):
        """Returns the reply; empty with a fifo, where the reply is in the log."""
        if self.console == "fifo":
            self.control.send(line)
            return ""
        ini = self.server.ini()
        password, port = ini.get("RCONPassword"), ini.get("RCONPort")
        if not password.strip() or not port.strip().isdecimal() or int(port) == 0:
            raise Problem("RCON is off. Set RCONPassword and RCONPort in the ini.")
        return send_command(self.rcon_host, int(port), password, line)
