"""A server that this program starts itself, as a process of the same user on the same machine (Linux)."""
import errno
import fcntl
import json
import os
import signal
import subprocess
import time
from pathlib import Path

from .errors import Problem, StartTimeout
from .game import link_game
from .secret import redact

STARTED = "*** SERVER STARTED ****"
PASSWORD_PROMPTS = ("Enter new administrator password", "Confirm the password", "Wrong password, confirm the password")
SERVER_CLASS = "zombie.network.GameServer"
# Tells a server with another main class from a client.
MARK = "-Dpzserver=1"
START_SECONDS = 600
STOP_SECONDS = 180
SIGNAL_SECONDS = 30
POLL_SECONDS = 0.25


class _Child(subprocess.Popen):
    def __del__(self):
        """The server outlives this program on purpose, so no warning about that."""


class Process:
    def __init__(self, program, data, name="servertest", state=None, port=None, udp_port=None, steam=True,
                 memory=None, java_args=(), classpath=(), main_class=None, own_workshop=False):
        """program: the installed game server. state: folder for the log and the console.

        classpath: entries before the game's own. memory: such as 8g; None keeps the game's setting.
        own_workshop: keep Workshop downloads apart from other servers with the same program folder. The server then
        runs in a folder of links to the game's files, which is brought up to date at each start.
        """
        self.program = Path(program).resolve()
        self.data = Path(data).resolve()
        self.name = name
        self.state = Path(state).resolve() if state else self.data / "pz-server"
        self.own_workshop = own_workshop
        self.game = self.state / "game" if own_workshop else self.program
        self.log_path = self.state / "server.log"
        self.previous_log_path = self.state / "server.log.previous"
        self.console_path = self.state / "console"
        self.port, self.udp_port, self.steam, self.memory = port, udp_port, steam, memory
        self.java_args, self.classpath, self.main_class = tuple(java_args), tuple(classpath), main_class
        self.pass_fds = ()  # open files that the server inherits, such as one with a lock
        self._child = None
        self._password = None

    def pid(self):
        """Found by the server's arguments, so a stale file cannot mislead. None if it does not run."""
        # A process that is just being started may have no arguments for a moment, so ask a child directly.
        # poll() also takes a finished one off the process list.
        if self._child and self._child.poll() is None:
            return self._child.pid
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit():
                try:
                    if self._is_ours([os.fsdecode(a) for a in (entry / "cmdline").read_bytes().split(b"\0")], entry):
                        return int(entry.name)
                except OSError:
                    pass
        return None

    def _is_ours(self, args, entry):
        # start-server.sh has the same arguments as the server that it starts.
        if os.path.basename(args[0]) in ("sh", "bash", "dash"):
            return False
        cwd = Path(os.readlink(entry / "cwd"))
        # The game's client takes the same arguments and also has a start-server.sh. Its native
        # launcher has the same name too, but only a server install has the game in java/.
        is_server = MARK in args or any(a.replace("/", ".") == SERVER_CLASS for a in args) or (
            os.path.basename(args[0]) == "ProjectZomboid64" and (cwd / "java/projectzomboid.jar").exists())
        if not is_server:
            return False
        folder = next((a.partition("=")[2] for a in args if a.startswith("-cachedir=")), None)
        name = args[args.index("-servername") + 1] if "-servername" in args[:-1] else "servertest"
        return name == self.name and (cwd / (folder or Path.home() / "Zomboid")).resolve() == self.data

    def is_running(self):
        return self.pid() is not None

    def run_id(self):
        """Another one after each start; None if it does not run."""
        return self.pid()

    def _command(self):
        try:
            settings = json.loads((self.program / "ProjectZomboid64.json").read_text("utf-8"))
            java_args, classpath = list(settings["vmArgs"]), list(settings["classpath"])
            main_class = settings["mainClass"].replace("/", ".")
        except (OSError, ValueError, KeyError) as error:
            raise Problem(f"No usable game server in {self.program} ({error}).") from None
        if self.memory:
            java_args = [a for a in java_args if not a.startswith("-Xmx")] + [f"-Xmx{self.memory}"]
        java_args = [a for a in java_args if not a.startswith("-Dzomboid.steam=")]
        java_args += [MARK, f"-Dzomboid.steam={int(self.steam)}", f"-XX:ErrorFile={self.state}/java-crash-%p.log"]
        command = [str(self.game / "jre64/bin/java"), *java_args, *self.java_args,
                   "-cp", ":".join([*map(str, self.classpath), *classpath]), self.main_class or main_class,
                   f"-cachedir={self.data}", "-servername", self.name]
        if self.port:
            command += ["-port", str(self.port)]
        if self.udp_port:
            command += ["-udpport", str(self.udp_port)]
        return command

    def spawn(self, admin_password=None):
        """Starts the server and returns at once; wait_started() has to follow.

        admin_password: used only if the server has no admin account yet. It is typed into the
        console, because every user of the machine can see a program's arguments.
        """
        if admin_password is not None and (not admin_password.strip() or "\n" in admin_password):
            raise Problem("The admin password has to be a single line and not empty.")
        command = self._command()
        libraries = ":".join(str(self.game / part) for part in ("linux64", ".", "jre64/lib"))
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            self.state.mkdir(parents=True, exist_ok=True)
            with open(self.state / "lock", "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)  # two starts at the same time
                if self.is_running():
                    raise Problem("The server is already running.")
                if self.own_workshop:
                    link_game(self.program, self.game)
                if self.log_path.exists():
                    self.log_path.replace(self.previous_log_path)
                self.console_path.unlink(missing_ok=True)
                os.mkfifo(self.console_path, 0o600)
                # Opened for reading and writing, so the server's input never ends.
                console = os.open(self.console_path, os.O_RDWR)
                try:
                    with open(os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as log:
                        self._child = _Child(
                            command, cwd=self.game, stdin=console, stdout=log, stderr=log,
                            env={**os.environ, "LD_LIBRARY_PATH": libraries}, start_new_session=True,
                            pass_fds=self.pass_fds)
                finally:
                    os.close(console)
        except OSError as error:
            raise Problem(f"Cannot start the server: {error}") from None
        self._password = admin_password

    def wait_started(self, timeout=START_SECONDS):
        """Returns once players can join. Raises StartTimeout if it takes longer; the server then goes on starting."""
        deadline = time.monotonic() + timeout
        answered = 0
        while True:
            running = self.is_running()  # before the log, so that a last line is not missed
            log = self.read_log()
            if STARTED in log:
                return
            if not running:
                raise Problem(f"The server did not start. The end of its log:\n{redact(log[-3000:])}")
            prompts = sum(log.count(prompt) for prompt in PASSWORD_PROMPTS[:2])
            if prompts > answered:
                if self._password is None:
                    raise Problem("The server has no admin account yet and needs an admin password.")
                self.send(self._password)
                answered += 1
            if time.monotonic() > deadline:
                raise StartTimeout(f"The server is still starting after {timeout} seconds. See its log.")
            time.sleep(POLL_SECONDS)

    def start(self, timeout=START_SECONDS, admin_password=None):
        """spawn() and wait_started(). A server that waits for a password is stopped again."""
        self.spawn(admin_password)
        try:
            self.wait_started(timeout)
        except StartTimeout:
            raise
        except Problem:
            self.stop()
            raise

    def send(self, line):
        """Types a line into the server's console."""
        if "\n" in line or "\r" in line:
            raise Problem("A console command has to be a single line.")
        try:
            # Without O_NONBLOCK this would wait for ever if the server has just ended.
            console = os.open(self.console_path, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as error:
            if error.errno in (errno.ENXIO, errno.ENOENT):
                raise Problem("The server's console is not open: it does not run, or was not started by this tool."
                              ) from None
            raise Problem(f"Cannot open the server's console: {error.strerror}") from None
        try:
            os.write(console, line.encode("utf-8") + b"\n")
        except OSError as error:
            raise Problem(f"Cannot write to the server's console: {error.strerror}") from None
        finally:
            os.close(console)

    def _wait_ended(self, timeout):
        deadline = time.monotonic() + timeout
        while self.is_running():
            if time.monotonic() > deadline:
                return False
            time.sleep(POLL_SECONDS)
        return True

    def _asks_password(self):
        lines = self.read_log().rstrip().splitlines()
        return bool(lines) and any(prompt in lines[-1] for prompt in PASSWORD_PROMPTS)

    def stop(self, timeout=STOP_SECONDS, force=False):
        """Saves the world and stops. Returns what ended the server: quit, SIGTERM or SIGKILL; None if it did not run.

        force: end the process if it does not stop in time; what was not saved is lost.
        """
        if not self.is_running():
            return None
        if self._asks_password():
            force = True  # there is no world yet, and "quit" would become the password
        else:
            try:
                self.send("quit")
            except Problem:
                if self.is_running() and not force:
                    raise
            if self._wait_ended(timeout):
                return "quit"
        if not force:
            raise Problem(f"The server is still running {timeout} seconds after 'quit'.")
        for number in (signal.SIGTERM, signal.SIGKILL):
            self._signal(number)
            if self._wait_ended(SIGNAL_SECONDS):
                return number.name
        raise Problem("The server's process cannot be ended.")

    def _signal(self, number):
        pid = self.pid()
        if pid is not None:
            try:
                os.kill(pid, number)
            except ProcessLookupError:
                pass
            except PermissionError:
                raise Problem("The server belongs to another user.") from None

    def kill(self):
        """Ends the server at once, without saving, as a crash would."""
        self._signal(signal.SIGKILL)
        if not self._wait_ended(SIGNAL_SECONDS):
            raise Problem("The server's process cannot be ended.")

    def read_log(self):
        """The output of the current or last run."""
        try:
            return self.log_path.read_text("utf-8", errors="replace")
        except FileNotFoundError:
            return ""
