"""A server that runs as an existing systemd unit. The unit is only started and stopped, never changed."""
import subprocess

from .errors import Problem


class SystemdUnit:
    def __init__(self, unit, user=True):
        self.unit = unit
        self._command = ["systemctl", *(["--user"] if user else [])]

    def _run(self, *args):
        try:
            return subprocess.run([*self._command, *args], capture_output=True, text=True)
        except OSError as error:
            raise Problem(f"Cannot run systemctl: {error.strerror}") from None

    def state(self):
        done = self._run("show", self.unit, "-p", "LoadState", "-p", "ActiveState")
        state = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
        # An unknown unit also counts as "inactive", so check that it is really there.
        if done.returncode or state.get("LoadState") != "loaded":
            raise Problem(f"Cannot read the state of {self.unit}. Are you the user that runs the server? "
                          f"{done.stderr.strip()}".strip())
        return state["ActiveState"]

    def is_running(self):
        return self.state() not in ("inactive", "failed")

    def start(self):
        self._act("start")

    def stop(self):
        """The unit itself has to make sure that the world is saved."""
        self._act("stop")
        if self.is_running():
            raise Problem(f"{self.unit} is still {self.state()} after it was stopped.")

    def _act(self, action):
        self.state()
        done = self._run(action, self.unit)
        if done.returncode:
            raise Problem(f"systemctl {action} {self.unit} failed. {done.stderr.strip()}".strip())
