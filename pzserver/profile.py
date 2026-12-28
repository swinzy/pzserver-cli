"""The servers that the command line knows: one <name>.toml each."""
import os
import tomllib
from pathlib import Path

from .errors import Problem
from .process import Process
from .rcon import send_command
from .server import Server
from .systemd import SystemdUnit

KEYS = {"program": str, "data": str, "name": str, "workshop": str, "run": str, "console": str,
        "port": int, "udp_port": int, "steam": bool, "memory": str, "state": str,
        "unit": str, "system_unit": bool, "rcon_host": str}
DIRECT_KEYS = {"port", "udp_port", "steam", "memory", "state"}
SYSTEMD_KEYS = {"unit", "system_unit"}


def config_folder():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "pz-server"


def names():
    return sorted(path.stem for path in config_folder().glob("*.toml"))


def load(name=None):
    known = names()
    if name is None:
        if len(known) != 1:
            raise Problem(f"Choose a server with -s: {', '.join(known)}" if known
                          else f"No server is set up. Describe one in {config_folder()}/<name>.toml")
        name = known[0]
    if name not in known:
        raise Problem(f"There is no server {name}. Known: {', '.join(known) or 'none'}")
    path = config_folder() / f"{name}.toml"
    try:
        values = tomllib.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as error:
        raise Problem(f"Cannot read {path}: {error}") from None
    try:
        return Profile(name, values)
    except Problem as problem:
        raise Problem(f"{path}: {problem}") from None


class Profile:
    def __init__(self, title, values):
        for key, value in values.items():
            if key not in KEYS:
                raise Problem(f"unknown key {key}")
            if type(value) is not KEYS[key]:
                raise Problem(f"{key} has the wrong type")
        for key in ("program", "data"):
            if not values.get(key):
                raise Problem(f"{key} is missing")
        folder = {key: Path(values[key]).expanduser() for key in ("program", "data", "workshop", "state")
                  if key in values}
        for key, path in folder.items():
            if not path.is_absolute():
                raise Problem(f"{key} has to be an absolute path")
        self.title = title
        self.run = values.get("run", "direct")
        if self.run not in ("direct", "systemd"):
            raise Problem("run has to be direct or systemd")
        wrong = set(values) & (SYSTEMD_KEYS if self.run == "direct" else DIRECT_KEYS)
        if wrong:
            raise Problem(f"not used with run = \"{self.run}\": {', '.join(sorted(wrong))}")
        name = values.get("name", "servertest")
        if self.run == "direct":
            control = Process(folder["program"], folder["data"], name, folder.get("state"), values.get("port"),
                              values.get("udp_port"), values.get("steam", True), values.get("memory"))
        else:
            if not values.get("unit"):
                raise Problem("unit is missing")
            control = SystemdUnit(values["unit"], not values.get("system_unit", False))
        self.console = values.get("console", "fifo" if self.run == "direct" else "rcon")
        if self.console not in ("fifo", "rcon") or (self.console == "fifo" and self.run != "direct"):
            raise Problem("console has to be rcon, or fifo with run = \"direct\"")
        self.rcon_host = values.get("rcon_host", "127.0.0.1")
        self.control = control
        self.server = Server(folder["program"], folder["data"], name, folder.get("workshop"), control)

    @property
    def log_path(self):
        return self.control.log_path if self.run == "direct" else self.server.console_log_path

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
