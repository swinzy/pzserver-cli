import os
import subprocess
import sys

from helpers import FolderTest
from pzserver import Problem, Process, StartTimeout


class ProcessTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.process = Process(self.program, self.data, port=16361, udp_port=16362, steam=False, memory="1g")
        self.addCleanup(lambda: self.process.is_running() and self.process.kill())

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
        other.send("players")
        self.assertEqual(self.process.stop(20), "quit")
        self.assertIn("command players\ncommand quit", self.process.read_log())
        self.assertIsNone(self.process.stop())
        with self.assertRaisesRegex(Problem, "not open"):
            self.process.send("players")
        self.process.start(20)
        self.assertNotIn("players", self.process.read_log())
        self.assertIn("players", self.process.previous_log_path.read_text())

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
        from unittest import mock
        self.environment(FAKE_MODE="stuck")
        self.process.start(20, admin_password="x")
        with self.assertRaisesRegex(Problem, "still running"):
            self.process.stop(1)
        self.assertTrue(self.process.is_running())
        with mock.patch("pzserver.process.SIGNAL_SECONDS", 1):
            self.assertEqual(self.process.stop(1, force=True), "SIGKILL")

    def test_client_is_not_the_server(self):
        client = self.folder / "client"
        client.mkdir()
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", f"-cachedir={self.data}"],
                                 cwd=client)
        self.addCleanup(lambda: (child.kill(), child.wait()))
        self.assertIsNone(self.process.pid())

    def test_no_game(self):
        with self.assertRaisesRegex(Problem, "No usable game server"):
            Process(self.folder, self.data).spawn()
        self.assertFalse(os.path.exists(self.data / "pz-server"))
