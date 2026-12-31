"""A server that runs as an existing systemd unit. The unit is only started and stopped, never changed."""
import os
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

    def _show(self):
        done = self._run("show", self.unit, *(f"--property={name}" for name in (
            "LoadState", "ActiveState", "SubState", "InvocationID", "ExecStartPre")))
        state = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
        # An unknown unit also counts as "inactive", so check that it is really there.
        if done.returncode or state.get("LoadState") != "loaded":
            raise Problem(f"Cannot read the state of {self.unit}. Are you the user that runs the server? "
                          f"{done.stderr.strip()}".strip())
        return state

    def state(self):
        return self._show()["ActiveState"]

    def is_running(self):
        state = self._show()
        # In an ExecStartPre of this very start, the game does not run yet, and waits for this program.
        if state.get("SubState") == "start-pre" and state.get("InvocationID", "") == os.environ.get("INVOCATION_ID"):
            return False
        return state["ActiveState"] not in ("inactive", "failed")

    def run_id(self):
        """Another one after each start."""
        return self._show().get("InvocationID")

    def applies_pending(self):
        """Whether the unit itself runs "pz-server ... pending apply" before each start."""
        return "pending apply" in self._show().get("ExecStartPre", "")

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
