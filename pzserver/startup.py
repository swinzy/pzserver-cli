"""Waiting for a server that something else starts, such as systemd or a container."""
import time

from .errors import Problem, StartTimeout
from .process import START_SECONDS, STARTED
from .secret import redact

POLL_SECONDS = 1
HEAD_BYTES = 4096


class StartWatch:
    def __init__(self, control, log_path):
        """Make it before the start: the log of the run before is still there and also says that the server started."""
        self._control, self._path = control, log_path
        self._old = self._head()

    def _head(self):
        try:
            with open(self._path, "rb") as file:
                return file.read(HEAD_BYTES)
        except FileNotFoundError:
            return b""
        except OSError as error:
            raise Problem(f"Cannot read {self._path}: {error.strerror}") from None

    def _new_log(self):
        """The log of this run; empty until the server has begun it."""
        head = self._head()
        if not head or head == self._old:
            return ""
        try:
            return self._path.read_text("utf-8", "replace")
        except OSError:
            return ""

    def wait(self, timeout=START_SECONDS):
        """Returns once players can join. Raises StartTimeout if it takes longer; the server then goes on starting."""
        deadline = time.monotonic() + timeout
        while True:
            running = self._control.is_running()  # before the log, so that a last line is not missed
            log = self._new_log()
            if STARTED in log:
                return
            if not running:
                raise Problem("The server did not start." + (f" The end of its log:\n{redact(log[-3000:])}" if log else ""))
            if time.monotonic() > deadline:
                raise StartTimeout(f"The server is still starting after {timeout} seconds. See its log.")
            time.sleep(POLL_SECONDS)
