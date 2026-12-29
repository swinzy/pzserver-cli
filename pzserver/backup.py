"""Full backups of a server, kept apart from its files."""
import fcntl
import json
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from .errors import Problem
from .export import DB_ENDS, INFO, MOD_DATA, opened_export, walk, write_export
from .server import Server

END = ".tar.gz"
PARTIAL = ".partial-"
BEFORE_RESTORE = "before-restore"
PASSES = 6
PASS_SECONDS = 0.3
SQLITE_SECONDS = 30
SQLITE_START = b"SQLite format 3\0"


@dataclass(frozen=True)
class Backup:
    name: str
    path: Path
    size: int
    live: bool | None  # made while the server ran; None if the file cannot be read


def _places(server):
    """What a backup holds, relative to the server's data folder."""
    ends = (".ini", "_SandboxVars.lua", "_spawnpoints.lua", "_spawnregions.lua")
    return [*(f"Server/{server.name}{end}" for end in ends), "mods", f"Saves/Multiplayer/{server.name}", *MOD_DATA,
            *(f"db/{server.db_path.name}{end}" for end in DB_ENDS)]


def _files(server):
    """(relative name, path) of every file."""
    for place in _places(server):
        path = server.data / place
        if path.is_file():
            yield place, path
        elif path.is_dir():
            for file in walk(path):
                yield f"{place}/{file.relative_to(path).as_posix()}", file


def _size(server):
    size = 0
    for _, path in _files(server):
        try:
            size += path.stat().st_size
        except FileNotFoundError:
            pass  # the running server deleted it
    return size


def _check_space(folder, needed):
    free = shutil.disk_usage(folder).free
    if free < needed:
        raise Problem(f"Not enough space in {folder}: it needs up to {needed / 1e9:.1f} GB, "
                      f"and {free / 1e9:.1f} GB are free.")


def _is_sqlite(path):
    if path.suffix != ".db":
        return False
    with open(path, "rb") as file:
        return file.read(len(SQLITE_START)) == SQLITE_START


def _copy_sqlite(source, target):
    """A copy of one moment, also while the server writes to the database."""
    old = new = None
    try:
        old = sqlite3.connect(f"file:{quote(str(source.resolve()))}?mode=ro", uri=True, timeout=SQLITE_SECONDS)
        target.unlink(missing_ok=True)
        new = sqlite3.connect(target)
        old.backup(new)
    except sqlite3.Error as error:
        raise Problem(f"Cannot copy the database {source.name}: {error}") from None
    finally:
        for connection in (old, new):
            if connection:
                connection.close()
    shutil.copystat(source, target)


def _state(path):
    status = path.stat()
    return status.st_ino, status.st_size, status.st_mtime_ns


def _copy_live(server, folder):
    """Copies the files of a running server, and again those that change meanwhile."""
    done = {}  # name: the state of the file that was copied; None if it changed during the copy
    for number in range(PASSES):
        if number:
            time.sleep(PASS_SECONDS)
        found, databases, changed = set(), set(), False
        for name, path in _files(server):
            target = folder / name
            try:
                before = _state(path)
                is_sqlite = _is_sqlite(path)
                if is_sqlite:
                    databases.add(name)
                found.add(name)
                if done.get(name) == before:
                    continue
                changed = True
                target.parent.mkdir(parents=True, exist_ok=True)
                if is_sqlite:
                    _copy_sqlite(path, target)
                    done[name] = before
                else:
                    shutil.copy2(path, target)
                    done[name] = before if _state(path) == before else None
            except FileNotFoundError:
                found.discard(name)
        # The copy of a database is complete without these.
        found -= {name + end for name in databases for end in DB_ENDS if end}
        for name in done.keys() - found:
            (folder / name).unlink(missing_ok=True)
            del done[name]
        if not changed:
            return
    broken = sorted(name for name, state in done.items() if state is None)
    if broken:
        raise Problem(f"The server changes these files all the time: {', '.join(broken[:5])}. "
                      "Make the backup with the server stopped.")


class Backups:
    def __init__(self, server, folder):
        """folder: only for the backups of this server, and outside its data and program folders."""
        self.server, self.folder = server, Path(folder)
        real = self.folder.resolve()
        for name, path in (("data", server.data), ("program", server.program)):
            if real.is_relative_to(path.resolve()):
                raise Problem(f"The folder for backups has to be outside {name}.")

    @contextmanager
    def _locked(self):
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.folder.chmod(0o700)
            with open(os.open(self.folder / ".lock", os.O_WRONLY | os.O_CREAT, 0o600), "w") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Problem("Another backup or restore of this server is still running.") from None
                yield
        except OSError as error:
            raise Problem(f"Cannot use the folder for backups {self.folder}: {error}") from None

    def list(self):
        """Oldest first."""
        result = []
        try:
            for path in sorted(self.folder.glob(f"[0-9]*{END}")):
                result.append(Backup(path.name.removesuffix(END), path, path.stat().st_size, self._was_live(path)))
        except OSError as error:
            raise Problem(f"Cannot read the backups: {error}") from None
        return result

    @staticmethod
    def _was_live(path):
        try:
            with tarfile.open(path, "r:gz") as archive:
                first = archive.next()  # the only one that has to be read
                if first and first.isfile() and first.name.endswith(f"/{INFO}"):
                    return bool(json.load(archive.extractfile(first)).get("live"))
        except (tarfile.TarError, OSError, EOFError, ValueError, AttributeError):
            pass
        return None

    def get(self, name):
        for backup in self.list():
            if backup.name == name:
                return backup
        raise Problem(f"There is no backup {name}.")

    def create(self, live=False):
        """live: the server runs, and has just saved the world. Otherwise it has to be stopped."""
        with self._locked():
            return self._create(live)

    def _create(self, live=False, note=None):
        if not live:
            self.server.check_stopped()
        if note is None:
            for what, path in (("settings", self.server.ini_path), ("save", self.server.saves_path)):
                if not path.exists():
                    raise Problem(f"There is nothing to back up: no {what} in {path}.")
        for path in self.folder.glob(f"{PARTIAL}*"):  # left behind when an earlier run was killed
            shutil.rmtree(path)
        size = _size(self.server)
        _check_space(self.folder, size * 2 if live else size)
        with tempfile.TemporaryDirectory(prefix=PARTIAL, dir=self.folder) as temp:
            source = self.server
            if live:
                source = Server(self.server.program, Path(temp, "data"), self.server.name)
                _copy_live(self.server, source.data)
            path = Path(temp, "backup")
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                write_export(source, out, self.server.name, ("settings", "saves"), with_secrets=True,
                             backup={"live": live, "size": size})
                out.flush()
                os.fsync(out.fileno())
            target = self._new_path(note)
            os.rename(path, target)
        return Backup(target.name.removesuffix(END), target, target.stat().st_size, live)

    def _new_path(self, note):
        while True:
            stamp = f"{datetime.now():%Y-%m-%d-%H%M%S}"
            if not any(self.folder.glob(f"{stamp}*")):  # one per second, so that the names sort by time
                return self.folder / f"{stamp}{f'-{note}' if note else ''}{END}"
            time.sleep(0.2)

    def delete(self, *names):
        with self._locked():
            for backup in [self.get(name) for name in names]:
                backup.path.unlink()

    @contextmanager
    def opened(self, name):
        """Unpacks a backup, which finds a broken one while the server may still run. Gives a function that restores it.

        That function needs a stopped server. It first makes a backup of the present state and returns that, or None if
        there was nothing to keep.
        """
        with self._locked():
            path = self.get(name).path
            self._check_places()
            _check_space(self.server.data, self._unpacked_size(path))
            with opened_export(path, self.server.data, self.server.program) as new:
                if new.name != self.server.name:
                    raise Problem(f"This is a backup of {new.name}, not of {self.server.name}.")
                owner = self.server.data.stat()
                if os.geteuid() != owner.st_uid:  # only root gets here
                    for here, folders, files in os.walk(new.data):
                        for entry in (*folders, *files):
                            os.chown(os.path.join(here, entry), owner.st_uid, owner.st_gid)

                def restore():
                    self.server.check_stopped()
                    kept = self._create(note=BEFORE_RESTORE) if any(_files(self.server)) else None
                    try:
                        self._swap(new.data, new.data / ".old")
                    except OSError as error:
                        raise Problem(f"The backup was not restored: {error}. Everything is as it was.") from None
                    return kept
                yield restore

    @staticmethod
    def _unpacked_size(path):
        try:
            with tarfile.open(path, "r:gz") as archive:
                return int(json.load(archive.extractfile(archive.next()))["size"])
        except (tarfile.TarError, OSError, EOFError, ValueError, AttributeError, KeyError, TypeError) as error:
            raise Problem(f"Cannot read the backup {path.name}: {error}") from None

    def _check_places(self):
        data = self.server.data.stat()
        if os.geteuid() not in (0, data.st_uid):
            raise Problem(f"{self.server.data} belongs to another user. Run this as the user that runs the server.")
        for place in _places(self.server):
            path = (self.server.data / place).resolve()
            if not path.exists():
                continue
            status = path.stat()
            if os.geteuid() not in (0, status.st_uid) or not os.access(path.parent, os.W_OK | os.X_OK):
                raise Problem(f"{path} belongs to another user, or its folder may not be changed.")
            if status.st_dev != data.st_dev or path.is_mount():
                raise Problem(f"{path} is on another disk than {self.server.data}, so it cannot be replaced.")

    def _swap(self, new, old):
        moved = []

        def move(source, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(source, target)
            moved.append((source, target))
        try:
            for place in _places(self.server):
                path = (self.server.data / place).resolve()  # a link stays, and what it leads to is replaced
                if path.exists():
                    move(path, old / place)
                if (new / place).exists():
                    move(new / place, path)
        except BaseException:
            for source, target in reversed(moved):
                os.rename(target, source)
            raise


def players_in(text):
    """The number of players in the reply to "players", or None."""
    match = re.search(r"Players connected \((\d+)\)", text)
    return int(match[1]) if match else None
