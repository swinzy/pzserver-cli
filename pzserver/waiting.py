"""A restart or stop that waits in the background until nobody is online. This is only its state; cli.py does the work."""
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .errors import Problem
from .textfile import write_text

POLL_SECONDS = 0.1
LAUNCH_SECONDS = 15
# What the background program needs of the environment; a unit would not get it otherwise.
ENVIRONMENT = ("PATH", "LANG", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "DOCKER_HOST", "DOCKER_CONTEXT",
               "CONTAINER_HOST")
PROGRAM = "import sys; sys.path.insert(0, sys.argv.pop(1)); from pzserver.cli import run; run()"


@dataclass(frozen=True)
class Wait:
    """phase: "waiting", "working" (it stops the server now, and cannot be cancelled any more), or "done".

    lost: it neither waits nor finished, because its program ended, for example when the machine restarted.
    clean: it did its work, without any warning. until: when it gives up. Times are in seconds since 1970.
    """
    id: str
    action: str
    empty_for: int
    pid: int
    since: float
    until: float | None = None
    backup: bool = False
    phase: str = "waiting"
    ended: float | None = None
    clean: bool = False
    lost: bool = False


class Waiting:
    def __init__(self, folder):
        """folder: for this server alone."""
        self.folder = Path(folder)
        self._file, self._alive = self.folder / "wait.json", self.folder / "alive"
        self.log_path = self.folder / "log"

    @contextmanager
    def _locked(self):
        """Held only for a moment."""
        try:
            with open(os.open(self.folder / ".lock", os.O_WRONLY | os.O_CREAT, 0o600), "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                yield
        except OSError as error:
            raise Problem(f"Cannot use the folder {self.folder}: {error}") from None

    def _is_alive(self):
        """Its program holds this lock for as long as it runs, so a stale file cannot mislead."""
        try:
            with open(self._alive, "rb") as file:
                fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except FileNotFoundError:
            pass
        return False

    def get(self):
        """The Wait, also one that is done or lost; None if there is none."""
        try:
            alive = self._is_alive()  # before the file, because it is written before the program ends
            wait = Wait(**json.loads(self._file.read_text("utf-8")))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError) as error:
            raise Problem(f"Cannot read {self._file}: {error}") from None
        return replace(wait, lost=wait.phase != "done" and not alive)

    def is_waiting(self):
        wait = self.get()
        return wait is not None and wait.phase == "waiting" and not wait.lost

    def log(self):
        try:
            return self.log_path.read_text("utf-8", "replace")
        except OSError:
            return ""

    def _save(self, wait):
        write_text(self._file, json.dumps(asdict(wait)), backup=False)

    def cancel(self):
        """Ends a wait, and forgets one that is over. Returns whether one waited. Leaves one that is working alone."""
        if not self._file.exists():
            return False
        with self._locked():
            wait = self.get()
            if wait is None or wait.phase == "working" and not wait.lost:
                return False
            waited = wait.phase == "waiting" and not wait.lost
            if waited:  # it cannot begin its work, because begin() needs the lock
                os.kill(wait.pid, signal.SIGTERM)
                while self._is_alive():
                    time.sleep(POLL_SECONDS)
            self._file.unlink(missing_ok=True)
            return waited

    # In the background program

    def enter(self, wait):
        """Called once by the program that waits. Its output goes into the log from here on."""
        held = os.open(self._alive, os.O_WRONLY | os.O_CREAT, 0o600)  # never closed: the lock ends with the program
        deadline = time.monotonic() + 5
        while True:  # someone may be looking whether it is held
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise Problem("Another restart or stop waits already.") from None
                time.sleep(POLL_SECONDS)
        log = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(log, 1)
        os.dup2(log, 2)
        os.close(log)
        with self._locked():
            self._save(wait)

    def begin(self):
        """From here on it cannot be cancelled."""
        with self._locked():
            self._save(replace(self.get(), phase="working"))

    def finish(self, clean):
        with self._locked():
            self._save(replace(self.get(), phase="done", ended=time.time(), clean=clean))


def _run(*command):
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    except OSError as error:
        return subprocess.CompletedProcess(command, 127, "", str(error))


def _as_unit(name, command):
    """Starts it as a systemd unit, which also outlives the unit or container of whatever called pz-server.

    Returns whether that worked. A user's units end with the last login unless lingering is on.
    """
    root = os.geteuid() == 0
    if not root and _run("loginctl", "show-user", str(os.getuid()), "--property=Linger", "--value").stdout.strip() != "yes":
        return False
    return _run("systemd-run", *([] if root else ["--user"]), "--quiet", "--collect", f"--unit=pz-server-{name}",
                "--description=pz-server waits for an empty server", "--property=KillMode=process",
                *(f"--setenv={key}" for key in ENVIRONMENT if key in os.environ), "--", *command).returncode == 0


def launch(waiting, args, unit):
    """Starts pz-server with args and "--waiter ID" in the background, and returns once it waits.

    unit: try systemd first. Not for a server that pz-server starts itself: it would end with the user's units.
    """
    try:
        waiting.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        waiting.folder.chmod(0o700)
    except OSError as error:
        raise Problem(f"Cannot use the folder {waiting.folder}: {error}") from None
    if waiting.is_waiting():
        raise Problem("A restart or stop waits already. To drop it, use --cancel.")
    waiting.cancel()  # the result of an earlier one
    name = uuid.uuid4().hex
    # The folder with this package, or the single file that holds it.
    command = [sys.executable, "-s", "-P", "-c", PROGRAM, str(Path(__file__).resolve().parent.parent), *args,
               "--waiter", name]
    if not (unit and _as_unit(name, command)):
        try:
            subprocess.Popen(command, cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as error:
            raise Problem(f"Cannot wait in the background: {error}") from None
    deadline = time.monotonic() + LAUNCH_SECONDS
    while True:
        wait = waiting.get()
        if wait and wait.id == name:
            return wait
        if time.monotonic() > deadline:
            raise Problem("The program that waits in the background did not start.")
        time.sleep(POLL_SECONDS)
