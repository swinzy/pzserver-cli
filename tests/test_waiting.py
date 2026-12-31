import json
import os
import signal
import time
from unittest import mock

from helpers import ProfileTest
from pzserver import Problem, profile, waiting


class WaitingTest(ProfileTest):
    def setUp(self):
        super().setUp()
        self.add("s")
        self.addCleanup(lambda: profile.load("s").waiting.cancel())

    @property
    def server(self):
        return profile.load("s")

    def players(self, number):
        (self.data / "players").write_text(number)

    def begin(self, *more, players="0", action="restart"):
        self.players(players)
        self.run_cli("start")
        self.pid = self.server.control.pid()
        return self.run_cli(action, "--when-empty", "--empty-for", "1s", *more)

    def until_done(self):
        deadline = time.monotonic() + 30
        while (wait := self.server.waiting.get()).phase != "done":
            self.assertLess(time.monotonic(), deadline, self.server.waiting.log())
            self.assertFalse(wait.lost, self.server.waiting.log())
            time.sleep(0.1)
        return self.run_cli("status", "--full")

    def assert_goes_on(self, seconds=3):
        time.sleep(seconds)
        self.assertTrue(self.server.waiting.is_waiting(), self.server.waiting.log())
        self.assertEqual(self.server.control.pid(), self.pid)

    def test_restart(self):
        out = self.begin("--backup", players="2")
        self.assertIn("A restart with a backup waits for an empty server (nobody online for 1s)", out)
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.assertIn("waits already", self.run_cli("restart", "--when-empty"))
        self.assertIn("waits already", self.run_cli("stop", "--when-empty"))
        self.assert_goes_on()
        self.assertIn("A restart with a backup waits", self.run_cli("status"))
        self.players("0")
        out = self.until_done()
        self.assertLess(out.index("Stopped."), out.index("Backup "))
        self.assertLess(out.index("Backup "), out.index("Made the pending change: config set MaxPlayers 8"))
        self.assertIn("Players can join.", out)
        self.assertIn("s: running", out)
        self.assertNotIn("Warning", out)
        self.assertRegex(self.run_cli("status"), r"\nLast restart when empty: [-\d]+ [\d:]+, with a backup, 1 pending change made\.\n")
        self.assertNotEqual(self.server.control.pid(), self.pid)
        backup, = self.server.backups.list()
        self.assertFalse(backup.live)
        with self.server.backups.opened(backup.name) as restore:  # holds the state before the pending changes
            self.server.control.stop()
            restore()
        self.assertEqual(self.run_cli("config", "get", "MaxPlayers"), "32\n")

    def test_unknown_counts_as_not_empty(self):
        self.assertIn("does not say now", self.begin(players=""))
        self.assert_goes_on(8)
        self.players("0")
        self.assertIn("Players can join.", self.until_done())

    def test_cancel(self):
        self.begin(players="1")
        pid = self.server.waiting.get().pid
        self.assertIn("goes alone", self.run_cli("restart", "--cancel", "--backup"))
        self.assertEqual(self.run_cli("restart", "--cancel"), "Cancelled.\n")
        self.assertEqual(os.waitpid(pid, 0)[1], signal.SIGTERM)
        self.assertNotIn("wait", self.run_cli("status"))
        self.assertEqual(self.run_cli("restart", "--cancel"), "Nothing waits.\n")
        self.assertEqual(self.server.control.pid(), self.pid)

    def test_restart_by_hand_cancels(self):
        for args in (("restart",), ("config", "set", "PVP", "true", "-r"), ("stop",)):
            with self.subTest(args=args):
                self.begin(players="1")
                self.assertIn("Cancelled the restart or stop", self.run_cli(*args))
                self.assertIsNone(self.server.waiting.get())

    def test_restart_in_another_way(self):
        self.begin(players="1")
        self.server.control.kill()
        out = self.until_done()
        self.assertIn("nothing was done, because the server was stopped", out)
        self.assertIn("s: stopped", out)
        self.assertIn("not running", self.run_cli("restart", "--when-empty"))

    def test_stop(self):
        self.assertIn("A stop with a backup waits", self.begin("--backup", "--apply-pending", action="stop", players="1"))
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.players("0")
        out = self.until_done()
        self.assertIn("s: stopped", out)
        self.assertLess(out.index("Backup "), out.index("Made the pending"))
        self.assertIn("Last stop when empty", self.run_cli("status"))

    def test_within(self):
        self.assertIn("at the latest", self.begin("--within", "2s", players="1"))
        self.assertIn("not empty in time", self.until_done())
        self.assertEqual(self.server.control.pid(), self.pid)

    def test_failed_backup_still_starts(self):
        folder = self.server.backups_path
        folder.parent.mkdir(parents=True)
        folder.write_text("in the way")
        self.begin("--backup", players="1")
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.players("0")
        self.assertIn("Made the pending change: config", self.until_done())
        out = self.run_cli("status")  # with the warning, but without each change
        self.assertNotIn("Made the pending", out)
        self.assertIn("  1 pending change made\n", out)
        self.assertIn("no backup was made", out)
        self.assertIn("Players can join.", out)
        self.assertIn("no backup was made", self.run_cli("restart", "--backup"))
        self.assertTrue(self.server.control.is_running())

    def test_lost(self):
        self.begin(players="1")
        os.kill(self.server.waiting.get().pid, signal.SIGKILL)
        time.sleep(0.5)
        self.assertIn("is gone", self.run_cli("status"))
        self.assertIn("Nothing waits", self.run_cli("restart", "--cancel"))
        self.assertNotIn("gone", self.run_cli("status"))

    def test_too_late(self):
        self.begin(players="1")
        wait = self.server.waiting
        wait._save(waiting.replace(wait.get(), phase="working"))
        self.assertIn("Too late", self.run_cli("restart", "--cancel"))
        self.assertFalse(wait.cancel())
        os.kill(wait.get().pid, signal.SIGKILL)

    def test_forgotten_server(self):
        self.begin(players="1")
        found = self.server.waiting
        self.run_cli("servers", "forget", "s")
        self.assertFalse(found._is_alive())
        self.assertFalse(found.folder.exists())
        self.add("s")

    def test_options(self):
        for args, text in ((("--empty-for", "5m"), "only go with"), (("--within", "5m"), "only go with")):
            self.assertIn(text, self.run_cli("restart", *args))
        for text in ("5", "", "m", "1m1h", "-1m", "1d"):
            self.assertEqual(self.run_cli("restart", "--when-empty", f"--empty-for={text}")[-1], "2", text)

    def test_private(self):
        self.begin(players="1")
        folder = self.server.waiting.folder
        self.assertEqual([path.stat().st_mode & 0o77 for path in (folder, *folder.iterdir())], [0] * 5)
        self.assertEqual(json.loads((folder / "wait.json").read_text())["action"], "restart")

    def test_unit(self):
        ran = []

        def run(*command, linger="yes", code=0):
            ran.append(command)
            return mock.Mock(stdout=linger + "\n", returncode=code)
        with mock.patch.object(os, "geteuid", return_value=1000):
            with mock.patch.object(waiting, "_run", run):
                self.assertTrue(waiting._as_unit("x", ["python3", "a"]))
            self.assertEqual((ran[1][:2], ran[1][-3:]), (("systemd-run", "--user"), ("--", "python3", "a")))
            with mock.patch.object(waiting, "_run", lambda *command: run(*command, linger="no")):
                self.assertFalse(waiting._as_unit("x", ["python3"]))
            with mock.patch.object(waiting, "_run", lambda *command: run(*command, code=int("systemd-run" in command))):
                self.assertFalse(waiting._as_unit("x", ["python3"]))
        self.begin(players="1")
        self.run_cli("restart", "--cancel")
        with mock.patch.object(waiting, "LAUNCH_SECONDS", 0.5), mock.patch.object(waiting, "_as_unit", return_value=True):
            with self.assertRaisesRegex(Problem, "did not start"):
                waiting.launch(self.server.waiting, [], unit=True)
