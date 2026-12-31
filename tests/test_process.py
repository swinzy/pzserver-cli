import fcntl
import os
import subprocess
import sys
import time
from unittest import mock

from helpers import FolderTest, write
from pzserver import Problem, Process, StartTimeout
from pzserver.profile import Profile


class ProcessTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.process = Process(self.program, self.data, port=16361, udp_port=16362, steam=False, memory="1g")
        self.addCleanup(lambda: self.process.is_running() and self.process.kill())

    def test_start_before_the_arguments_can_be_read(self):
        with mock.patch.object(Process, "_is_ours", return_value=False):
            self.process.start(20, admin_password="s3cret")
            self.assertTrue(self.process.is_running())
            self.assertEqual(self.process.stop(20), "quit")
            self.assertFalse(self.process.is_running())
        self.assertEqual((self.data / "db/servertest.db").read_text(), "s3cret\n")

    def test_life(self):
        self.process.start(20, admin_password="s3cret")
        self.assertEqual((self.data / "db/servertest.db").read_text(), "s3cret\n")
        log = self.process.read_log()
        self.assertNotIn("s3cret", log)
        for part in ("-Xmx1g", "-Dzomboid.steam=0", "-port 16361 -udpport 16362", "zombie.network.GameServer"):
            self.assertIn(part, log)
        self.assertNotIn("-Xmx8g", log)
        with self.assertRaisesRegex(Problem, "already running"):
            self.process.spawn()
        other = Process(self.program, self.data)  # as another program would see it
        self.assertEqual(other.pid(), self.process.pid())
        self.assertIsNone(Process(self.program, self.data, "other").pid())
        self.assertIsNone(Process(self.program, self.folder / "else").pid())
        other.send("hello")
        self.assertEqual(self.process.stop(20), "quit")
        self.assertIn("command hello\ncommand quit", self.process.read_log())
        self.assertIsNone(self.process.stop())
        with self.assertRaisesRegex(Problem, "not open"):
            self.process.send("players")
        self.process.start(20)
        self.assertNotIn("hello", self.process.read_log())
        self.assertIn("hello", self.process.previous_log_path.read_text())

    def test_status_does_not_answer_the_password_prompt(self):
        profile = Profile("x", {"program": str(self.program), "data": str(self.data)})
        self.addCleanup(lambda: profile.control.is_running() and profile.control.kill())
        profile.control.spawn()
        deadline = time.monotonic() + 10
        while "administrator password" not in profile.control.read_log() and time.monotonic() < deadline:
            time.sleep(0.05)
        for command in (profile.players, profile.save_world):
            with self.assertRaisesRegex(Problem, "still starting"):
                command()
        self.assertNotIn("Confirm", profile.control.read_log())

    def test_inherited_lock(self):
        path = write(self.folder / "slot", "")

        def is_locked():
            with path.open() as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
                return False

        for stop in (self.process.stop, self.process.kill):
            with path.open() as slot:
                fcntl.flock(slot, fcntl.LOCK_EX)
                self.process.pass_fds = (slot.fileno(),)
                self.process.start(20, admin_password="s3cret")
            self.assertTrue(is_locked())
            stop()
            self.assertFalse(is_locked())
        self.process.pass_fds = ()
        with path.open() as slot:
            fcntl.flock(slot, fcntl.LOCK_EX)
            self.process.start(20)
        self.assertFalse(is_locked())

    def test_password_is_needed(self):
        with self.assertRaisesRegex(Problem, "admin password"):
            self.process.start(20)
        self.assertFalse(self.process.is_running())
        self.assertFalse((self.data / "db/servertest.db").exists())

    def test_crash(self):
        self.environment(FAKE_MODE="crash")
        with self.assertRaisesRegex(Problem, "Exception: broken"):
            self.process.start(20)

    def test_slow_start_goes_on(self):
        self.environment(FAKE_MODE="slow")
        with self.assertRaises(StartTimeout):
            self.process.start(1, admin_password="x")
        self.process.wait_started(20)

    def test_stuck(self):
        self.environment(FAKE_MODE="stuck")
        self.process.start(20, admin_password="x")
        with self.assertRaisesRegex(Problem, "still running"):
            self.process.stop(1)
        self.assertTrue(self.process.is_running())
        with mock.patch("pzserver.process.SIGNAL_SECONDS", 1):
            self.assertEqual(self.process.stop(1, force=True), "SIGKILL")

    def test_client_is_not_the_server(self):
        self.environment(HOME=str(self.folder / "home"))
        client, server = self.folder / "client", self.folder / "install"
        write(client / "start-server.sh", "")
        write(client / "projectzomboid.jar", "")
        write(server / "java/projectzomboid.jar", "")
        process = Process(self.program, self.folder / "home/Zomboid")
        sleep = ["-c", "import time; time.sleep(30)"]
        for cwd, args, found in (
                (client, ["ProjectZomboid64", *sleep], False),
                (client, ["ProjectZomboid64", *sleep, f"-cachedir={process.data}"], False),
                (client, ["java", *sleep, "zombie/network/GameServer"], True),
                (server, ["./ProjectZomboid64", *sleep], True),
                (server, ["./ProjectZomboid64", *sleep, "-servername", "other"], False)):
            with self.subTest(cwd=cwd.name, args=args):
                child = subprocess.Popen(args, executable=sys.executable, cwd=cwd)
                try:
                    self.assertEqual(process.pid(), child.pid if found else None)
                finally:
                    child.kill()
                    child.wait()

    def test_another_main_class(self):
        Process(self.program, self.data, main_class="my.Wrapper").start(20, "x")
        self.assertTrue(self.process.is_running())

    def test_no_game(self):
        with self.assertRaisesRegex(Problem, "No usable game server"):
            Process(self.folder, self.data).spawn()
        self.assertFalse(os.path.exists(self.data / "pz-server"))
