"""Packing a server's settings, logs and saves into one file, and reading that file again."""
import io
import json
import os
import tarfile
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .errors import Problem
from .files import clean_lines, looks_like_text
from .sandbox import SandboxFile
from .secret import HIDDEN, is_secret
from .server import Server

PARTS = ("settings", "logs", "saves")
INFO = "pz-server.json"
FORMAT = 1
MOD_DATA = ("Lua", "mod_storage")  # what mods keep outside the save
SPOOL_BYTES = 16 << 20


def needs_stopped(parts, with_secrets=False):
    """The save and the accounts change all the time while the server runs."""
    return "saves" in parts or with_secrets


class _Pack:
    def __init__(self, archive, top, with_secrets):
        self._archive, self._top, self._with_secrets = archive, top, with_secrets

    def data(self, name, data, changed=None):
        entry = tarfile.TarInfo(f"{self._top}/{name}")
        entry.size, entry.mtime, entry.mode = len(data), changed or time.time(), 0o600
        self._archive.addfile(entry, io.BytesIO(data))

    def file(self, name, path, may_hold_secrets=False):
        with open(path, "rb") as file:
            if may_hold_secrets and not self._with_secrets and looks_like_text(file):
                with tempfile.SpooledTemporaryFile(SPOOL_BYTES) as clean:
                    clean.writelines(clean_lines(file))
                    self._add(name, clean, clean.tell(), path)
            else:
                self._add(name, file, os.fstat(file.fileno()).st_size, path)

    def _add(self, name, file, size, path):
        entry = tarfile.TarInfo(f"{self._top}/{name}")
        entry.size, entry.mtime, entry.mode = size, path.stat().st_mtime, 0o600
        file.seek(0)
        self._archive.addfile(entry, file)

    def folder(self, name, folder, may_hold_secrets=False):
        # Links to folders are followed: a local mod or the save may be one.
        for here, folders, files in os.walk(folder, followlinks=True):
            folders.sort()
            for file in sorted(files):
                path = Path(here, file)
                if path.is_file():
                    self.file(f"{name}/{path.relative_to(folder).as_posix()}", path, may_hold_secrets)


def _clean_sandbox(path):
    # Hiding by line would break the Lua syntax.
    sandbox = SandboxFile(path)
    for name, value in sandbox.items():
        if is_secret(name) and isinstance(value, str) and value:
            sandbox.set(name, HIDDEN)
    return sandbox.text().encode("utf-8")


def write_export(server, out, title, parts=("settings",), with_secrets=False, log_paths=()):
    """Writes a .tar.gz to the binary file. log_paths: logs that are outside the server's data folder or its Logs/."""
    unknown = set(parts) - set(PARTS)
    if unknown or not parts:
        raise Problem(f"An export has these parts: {', '.join(PARTS)}")
    if needs_stopped(parts, with_secrets):
        server.check_stopped()
    if "saves" in parts and not server.saves_path.is_dir():
        raise Problem(f"There is no save in {server.saves_path}.")
    mod_list = server.mod_list()
    info = {"format": FORMAT, "name": server.name, "parts": sorted(parts), "secrets": with_secrets,
            "mods": mod_list.mods, "workshop_items": mod_list.items}
    try:
        with tarfile.open(fileobj=out, mode="w:gz", compresslevel=6) as archive:
            pack = _Pack(archive, title, with_secrets)
            pack.data(INFO, json.dumps(info, indent=2, ensure_ascii=False).encode("utf-8"))
            if "settings" in parts:
                for path in server.settings_paths():
                    name = f"Server/{path.name}"
                    if path == server.sandbox_path and not with_secrets:
                        pack.data(name, _clean_sandbox(path), path.stat().st_mtime)
                    else:
                        pack.file(name, path, may_hold_secrets=True)
                pack.folder("mods", server.mods_path)
            if "logs" in parts:
                pack.folder("Logs", server.logs_path, may_hold_secrets=True)
                for path in dict.fromkeys((server.console_log_path, *log_paths)):
                    if path.is_file():
                        pack.file(path.name, path, may_hold_secrets=True)
            if "saves" in parts:
                pack.folder(f"Saves/Multiplayer/{server.name}", server.saves_path)
                for name in MOD_DATA:
                    pack.folder(name, server.data / name, may_hold_secrets=True)
            if with_secrets and server.db_path.is_file():
                pack.file(f"db/{server.db_path.name}", server.db_path)
    except OSError as error:
        raise Problem(f"The export failed: {error}") from None


@contextmanager
def opened_export(path, folder, program):
    """Unpacks an export into a temporary folder inside the given one, and gives it as a Server."""
    with tempfile.TemporaryDirectory(prefix=".pz-server-", dir=folder) as temp:
        try:
            with tarfile.open(path, "r:gz") as archive:
                archive.extractall(temp, filter="data")
            found = list(Path(temp).glob(f"*/{INFO}"))
            info = json.loads(found[0].read_text("utf-8")) if len(found) == 1 else {}
            name, known = info.get("name"), info.get("format") == FORMAT
        except (tarfile.TarError, OSError, EOFError, ValueError, AttributeError) as error:
            raise Problem(f"Cannot read the export {path}: {error}") from None
        if not known or not isinstance(name, str) or not name or "/" in name:
            raise Problem(f"{path} is not an export of this version of pz-server.")
        server = Server(program, found[0].parent, name)
        if not server.ini_path.is_file():
            raise Problem(f"{path} holds no settings. Export them too.")
        yield server
