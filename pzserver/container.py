"""A server in an existing Podman or Docker container. The container is only started and stopped, never changed."""
import contextlib
import json
import shutil
import subprocess

from .errors import Problem

ENGINES = ("podman", "docker")
STOP_SECONDS = 180


class Container:
    def __init__(self, name, engine=None, save=None, quit=None):
        """save: called before the container stops, and returns once the world is saved: not every image saves by itself.

        quit: called after that, and tells the game to end: in some images the engine's stop signal never reaches it.
        """
        if engine is not None and engine not in ENGINES:
            raise Problem(f"engine has to be {' or '.join(ENGINES)}")
        self.name, self._engine, self._save, self._quit = name, engine, save, quit

    def _run(self, engine, *args):
        try:
            return subprocess.run([engine, *args], capture_output=True, text=True)
        except OSError as error:
            raise Problem(f"Cannot run {engine}: {error.strerror}") from None

    def _details(self):
        engines = [self._engine] if self._engine else [name for name in ENGINES if shutil.which(name)]
        errors = []
        for engine in engines:
            done = self._run(engine, "container", "inspect", self.name)
            if done.returncode == 0:
                self._engine = engine
                return json.loads(done.stdout)[0]
            errors.append(done.stderr.strip())
        raise Problem(f"There is no container {self.name}. Are you the user that runs it? {' '.join(errors)}".strip()
                      if engines else "Neither podman nor docker is installed.")

    def state(self):
        return self._details()["State"]["Status"]

    def is_running(self):
        return self.state() in ("running", "paused", "restarting", "stopping")

    def run_id(self):
        """Another one after each start."""
        return self._details()["State"].get("StartedAt")

    def _check_unit(self, details):
        unit = (details["Config"].get("Labels") or {}).get("PODMAN_SYSTEMD_UNIT")
        if unit:
            raise Problem(f"The container {self.name} belongs to the systemd unit {unit}. "
                          f"Use run = \"systemd\" and unit = \"{unit}\" instead.")

    def _act(self, *args):
        done = self._run(self._engine, *args, self.name)
        if done.returncode:
            raise Problem(f"{self._engine} {args[0]} {self.name} failed. {done.stderr.strip()}".strip())

    def start(self):
        self._check_unit(self._details())
        self._act("start")

    def stop(self, timeout=STOP_SECONDS, force=False):
        """Saves the world, then stops. Returns "stopped" or "SIGKILL"; None if it did not run.

        force: stop even if the world cannot be saved first.
        """
        details = self._details()
        self._check_unit(details)
        if not self.is_running():
            return None
        try:
            if self._save is None:
                raise Problem("There is no way to save.")
            self._save()
        except Problem as problem:
            if not force:
                raise Problem(f"The world cannot be saved, so the server was not stopped. {problem}") from None
        if self._quit is not None:
            with contextlib.suppress(Problem):  # the engine stops it in any case
                self._quit()
        # Not only after the game has ended: the engine would start a container with a restart policy again.
        self._act("stop", "-t", str(timeout))
        # 128 + 9: it did not stop in time.
        return "SIGKILL" if self._details()["State"].get("ExitCode") == 137 else "stopped"
