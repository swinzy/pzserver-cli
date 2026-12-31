"""Changes that wait until the server is stopped anyway, and are made before it starts again."""
import fcntl
import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from . import mods as modlib
from .errors import Problem
from .secret import HIDDEN, is_secret
from .server import Server
from .textfile import copy_for_backup, write_text

LOCK_SECONDS, POLL_SECONDS = 20, 0.2


@dataclass(frozen=True)
class Change:
    """One change, as in the command line: group "config", "sandbox" or "mods", and command "set", "add" and so on.

    names: the setting, or the Mod IDs and Workshop IDs. item: the Workshop ID to add.
    error: why it could not be made the last time.
    """
    group: str
    command: str
    names: tuple = ()
    value: str | None = None
    item: str | None = None
    number: int = 0
    error: str | None = None

    def __str__(self):
        value = [] if self.value is None else [HIDDEN if is_secret(self.names[0]) and self.value.strip() else self.value]
        return " ".join([self.group, self.command, *([self.item] if self.item else []), *self.names, *value])


def _make(server, change, folder):
    """folder: with the mods of an "install"."""
    if change.group in ("config", "sandbox"):
        file = server.ini() if change.group == "config" else server.sandbox()
        old = file.get(change.names[0])
        file.set(change.names[0], change.value)
        if file.get(change.names[0]) != old:
            file.save()
    elif change.command == "add":
        server.add_workshop(change.item, change.names)
    elif change.command == "install":
        server.add_local(folder)
    elif change.command == "order":
        server.save_mod_list(server.plan_order(server.mod_list(), change.names))
    else:
        {"enable": server.enable, "disable": server.disable, "remove": server.remove}[change.command](*change.names)


class _Trial(Server):
    """A stand-in with copies of the settings and links to the local mods, where changes can be tried."""

    def __init__(self, real, folder):
        super().__init__(real.program, folder, real.name, real.workshop)
        for old, new in ((real.ini_path, self.ini_path), (real.sandbox_path, self.sandbox_path)):
            new.parent.mkdir(exist_ok=True)
            if old.exists():
                shutil.copyfile(old, new)
        self.mods_path.mkdir()
        for mod in real.local_mods():
            (self.mods_path / mod.folder.name).symlink_to(mod.folder.resolve())

    def copy_local(self, mod):
        self._check_local(mod)
        target = self.mods_path / mod.folder.name
        target.unlink(missing_ok=True)
        target.symlink_to(mod.folder.resolve())


class Pending:
    def __init__(self, server, folder):
        """folder: only for the changes of this server, and outside its data folder: they may hold passwords."""
        self.server, self.folder = server, Path(folder)
        self._list = self.folder / "changes.json"

    @contextmanager
    def _locked(self):
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.folder.chmod(0o700)
            with open(os.open(self.folder / ".lock", os.O_WRONLY | os.O_CREAT, 0o600), "w") as lock:
                deadline = time.monotonic() + LOCK_SECONDS
                while True:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() > deadline:
                            raise Problem("Something else is working on the pending changes of this server.") from None
                        time.sleep(POLL_SECONDS)
                yield
        except OSError as error:
            raise Problem(f"Cannot use the folder for pending changes {self.folder}: {error}") from None

    def list(self):
        """In the order in which they will be made."""
        try:
            return [Change(**{**values, "names": tuple(values["names"])})
                    for values in json.loads(self._list.read_text("utf-8"))]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise Problem(f"Cannot read the pending changes in {self._list}: {error}") from None

    def _save(self, changes):
        write_text(self._list, json.dumps([asdict(change) for change in changes], indent=1), backup=False)
        for folder in self.folder.glob("mods-*"):
            if folder.name not in {self._mods(change).name for change in changes}:
                shutil.rmtree(folder, ignore_errors=True)

    def _mods(self, change):
        return self.folder / f"mods-{change.number}"

    @contextmanager
    def trial(self):
        """A Server as it will be after the pending changes. It can be changed freely, and is deleted at the end."""
        with self._locked(), self._trial() as trial:
            yield trial

    @contextmanager
    def _trial(self):
        for folder in self.folder.glob(".trial-*"):  # left behind when an earlier run was killed
            shutil.rmtree(folder, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix=".trial-", dir=self.folder) as temp:
            try:
                trial = _Trial(self.server, Path(temp))
                for change in self.list():
                    try:
                        _make(trial, change, self._mods(change))
                    except (Problem, OSError):
                        pass  # it may still work when its time comes, and is reported then
                yield trial
            except Problem as problem:
                raise Problem(str(problem).replace(temp, str(self.server.data))) from None

    def add(self, change, folders=()):
        """Checks the change on top of those that wait already, and keeps it. Returns it with its number.

        folders: with the mods to "install"; they are copied now.
        """
        with self._locked(), self._trial() as trial:
            waiting = self.list()
            change = replace(change, names=tuple(change.names), error=None,
                             number=max((other.number for other in waiting), default=0) + 1)
            if change.command == "add":  # asks Steam now, not when the server starts
                change = replace(change, names=tuple(self.server.workshop_ids(change.item, change.names)))
            mods = self._mods(change)
            shutil.rmtree(mods, ignore_errors=True)
            try:
                if change.command == "install":
                    _, found = trial.plan_local(trial.mod_list(), *folders)
                    for mod in found:
                        modlib.copy_mod(mod, mods / mod.folder.resolve().name)
                    change = replace(change, names=tuple(mod.id for mod in found))
                _make(trial, change, mods)
                self._save([*waiting, change])
            except BaseException:
                shutil.rmtree(mods, ignore_errors=True)
                raise
            return change

    def cancel(self, *numbers):
        """Drops these changes, or all. Returns them."""
        if not self._list.exists() and not numbers:
            return []
        with self._locked():
            waiting = self.list()
            unknown = sorted(set(numbers) - {change.number for change in waiting})
            if unknown:
                raise Problem(f"There is no pending change {', '.join(map(str, unknown))}.")
            dropped = [change for change in waiting if not numbers or change.number in numbers]
            self._save([change for change in waiting if change not in dropped])
            return dropped

    def apply(self):
        """Makes the changes, with the server stopped. Returns them all.

        Those that could not be made have an error, and go on waiting.
        """
        if not self.list():
            return []
        with self._locked():
            self.server.check_stopped()
            waiting, result = self.list(), []
            with copy_for_backup(self.server.ini_path, self.server.sandbox_path):
                for number, change in enumerate(waiting):
                    try:
                        _make(self.server, change, self._mods(change))
                        change = replace(change, error=None)
                    except (Problem, OSError) as error:
                        change = replace(change, error=str(error))
                    result.append(change)
                    # After each one, so that none is made twice if this ends early.
                    self._save([*(done for done in result if done.error), *waiting[number + 1:]])
            return result
