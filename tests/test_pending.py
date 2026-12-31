import os
from unittest import mock

from helpers import ProfileTest, make_mod, write
from pzserver import Problem, cli, profile
from pzserver.systemd import SystemdUnit


class PendingTest(ProfileTest):
    def setUp(self):
        super().setUp()
        self.add("s")

    @property
    def server(self):
        return profile.load("s")

    def get(self, name, group="config"):
        return self.run_cli(group, "get", name).strip()

    def test_changes_wait_for_the_restart(self):
        self.run_cli("start")
        before = self.ini.read_bytes()
        self.assertIn("--pending", self.run_cli("config", "set", "MaxPlayers", "8"))
        self.assertIn("32 -> 8", self.run_cli("config", "set", "MaxPlayers", "8", "--pending"))
        self.assertIn("8 -> 9", self.run_cli("config", "set", "MaxPlayers", "9", "--pending"))  # on top of the first
        self.assertIn("Nothing to change", self.run_cli("config", "set", "MaxPlayers", "9", "--pending"))
        self.assertIn("1 -> 3", self.run_cli("sandbox", "set", "Zombies", "3", "-p"))
        mod = make_mod(self.folder / "Mine", "Mine")
        self.assertIn("+ Mine", self.run_cli("mods", "install", str(mod), "--pending"))
        out = self.run_cli("mods", "order", "Mine", "B C", "--pending")
        self.assertIn("Mine\nB C\nA\n", out)
        self.assertIn("Pending changes: 5. They take effect when the server next starts.", out)
        (mod / "42/mod.info").unlink()  # the copy was made when it was queued
        self.assertEqual(self.ini.read_bytes(), before)
        self.assertFalse((self.data / "mods/Mine").exists())
        out = self.run_cli("status")
        self.assertIn("pending changes: 5", out)
        self.assertIn("4  mods install Mine", out)
        out = self.run_cli("restart")
        self.assertLess(out.index("Stopped."), out.index("Made the pending change: config set MaxPlayers 8"))
        self.assertTrue(out.endswith("Players can join.\n"), out)
        self.assertEqual((self.get("MaxPlayers"), self.get("Zombies", "sandbox")), ("9", "3"))
        self.assertEqual(self.server.server.mods(), ["Mine", "B C", "A"])
        self.assertTrue((self.data / "mods/Mine/42/mod.info").exists())
        self.assertEqual(self.ini.with_name("servertest.ini.bak-pz-server").read_bytes(), before)
        self.assertIn("No pending", self.run_cli("pending", "list"))
        self.assertNotIn("pending", self.run_cli("status"))
        self.assertEqual([path.name for path in self.server.pending.folder.iterdir()
                          if path.name.startswith(("mods-", ".trial"))], [])

    def test_mistakes_show_when_queued(self):
        for args, text in ((("config", "set", "PVP", "x"), "true or false"), (("config", "set", "Nope", "1"), "no Nope"),
                           (("mods", "enable", "Nope"), "not on the server"), (("mods", "order", "Nope"), "Not enabled"),
                           (("mods", "install", str(self.folder / "none")), "No mods in"),
                           (("config", "set", "PVP", "true", "-r"), "not allowed with")):
            with self.subTest(args=args):
                self.assertIn(text, self.run_cli(*args, "--pending"))
        self.assertEqual(self.server.pending.list(), [])

    def test_failed_change_stays_and_the_server_starts(self):
        self.run_cli("mods", "enable", "Local", "--pending")
        self.run_cli("config", "set", "MaxPlayers", "9", "--pending")
        (self.data / "mods/Local/42/mod.info").unlink()
        out = self.run_cli("start")
        self.assertIn("still pending: mods enable Local: Local is not on the server", out)
        self.assertIn("Players can join", out)
        self.assertEqual(self.get("MaxPlayers"), "9")
        out = self.run_cli("pending", "list")
        self.assertIn("1  mods enable Local\n     could not be made the last time: Local is not", out)
        self.assertNotIn("MaxPlayers", out)
        make_mod(self.data / "mods/Local", "Local")
        self.run_cli("restart")
        self.assertIn("Local", self.server.server.mods())
        self.assertEqual(self.server.pending.list(), [])

    def test_broken_list_does_not_stop_the_start(self):
        write(self.server.pending.folder / "changes.json", "[{]")
        out = self.run_cli("start")
        self.assertIn("the pending changes were not made", out)
        self.assertIn("Players can join", out)

    def test_newer_change_comes_after_the_pending_ones(self):
        self.run_cli("start")
        self.run_cli("mods", "disable", "A", "--pending")
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        out = self.run_cli("config", "set", "MaxPlayers", "10", "-r")
        self.assertIn("MaxPlayers: 8 -> 10", out)
        self.assertEqual(self.get("MaxPlayers"), "10")
        self.run_cli("mods", "enable", "Local", "--pending")
        self.assertIn("Deleted " + str(self.data / "mods/Local"), self.run_cli("mods", "remove", "Local", "-r"))
        self.assertEqual(self.server.server.mods(), ["B C"])
        self.assertFalse((self.data / "mods/Local").exists())
        self.run_cli("stop")
        self.run_cli("config", "set", "MaxPlayers", "11", "--pending")
        self.run_cli("config", "set", "PVP", "true", "--apply-pending")  # stopped: at once, and the older one too
        self.assertEqual((self.get("MaxPlayers"), self.get("PVP")), ("11", "true"))

    def test_restart_lists_the_pending_changes_before_it_stops(self):
        self.run_cli("start")
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        out = self.run_cli("config", "set", "PVP", "true", "-r")
        self.assertLess(out.index("will be made too:\n  1  config set MaxPlayers 8"), out.index("Stopping"))

    def test_asks_before_making_pending_changes_on_a_stopped_server(self):
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        before = self.ini.read_bytes()
        mod = str(make_mod(self.folder / "Mine", "Mine"))
        for args in (("config", "set", "PVP", "true"), ("config", "set", "Password"), ("sandbox", "set", "Zombies", "3"),
                     ("mods", "enable", "Local"), ("mods", "install", mod), ("mods", "remove", "Local")):
            with self.subTest(args=args):
                out = self.run_cli(*args)  # a script
                self.assertIn("  1  config set MaxPlayers 8\n", out)
                self.assertIn("Use --apply-pending", out)
                self.assertTrue(out.endswith("\n3"), out)
                out = self.run_cli(*args, answer="n")
                self.assertIn("  1  config set MaxPlayers 8\n", out)
                self.assertIn("Nothing was changed. To drop them first, use: pz-server pending cancel", out)
                self.assertIn("--pending", out)
        self.assertEqual(self.ini.read_bytes(), before)
        self.assertTrue((self.data / "mods/Local").exists())
        self.assertEqual(len(self.server.pending.list()), 1)
        out = self.run_cli("config", "set", "PVP", "true", answer="y")
        self.assertEqual((self.get("MaxPlayers"), self.get("PVP")), ("8", "true"), out)
        self.assertNotIn("wait for", self.run_cli("config", "set", "PVP", "false"))  # nothing waits any more

    def test_stop_and_apply(self):
        self.run_cli("start")
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.run_cli("mods", "enable", "Local", "--pending")
        (self.data / "mods/Local/42/mod.info").unlink()
        with mock.patch("pzserver.process.Process.stop", side_effect=Problem("it hangs")):
            self.assertIn("it hangs", self.run_cli("stop", "--apply-pending"))
        self.assertEqual((self.get("MaxPlayers"), len(self.server.pending.list())), ("32", 2))
        out = self.run_cli("stop", "--apply-pending")
        self.assertLess(out.index("Stopped."), out.index("Made the pending change: config set MaxPlayers 8"), out)
        self.assertIn("still pending: mods enable Local", out)
        self.assertNotIn("Starting", out)
        self.assertEqual((self.get("MaxPlayers"), len(self.server.pending.list())), ("8", 1))
        self.run_cli("pending", "cancel", "--all")
        self.run_cli("config", "set", "MaxPlayers", "9", "--pending")
        self.assertIn("not running", out := self.run_cli("stop", "--apply-pending"))
        self.assertIn("Made the pending change", out)
        self.assertIn("PVP: false -> true", self.run_cli("config", "set", "PVP", "true"))  # nothing to ask
        self.run_cli("start")
        self.run_cli("config", "set", "MaxPlayers", "10", "--pending")
        self.run_cli("stop")
        self.assertEqual((self.get("MaxPlayers"), len(self.server.pending.list())), ("9", 1))

    def test_apply_pending_with_other_options(self):
        self.assertIn("Use one of them", self.run_cli("config", "set", "PVP", "true", "-p", "--apply-pending"))
        self.assertEqual(self.server.pending.list(), [])
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.assertIn("Players can join", self.run_cli("config", "set", "PVP", "true", "-r", "--apply-pending"))
        self.assertEqual((self.get("MaxPlayers"), self.get("PVP")), ("8", "true"))

    def test_no_question_for_other_commands(self):
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.assertIn("Pending changes: 2", self.run_cli("config", "set", "PVP", "true", "--pending"))
        self.assertIn("Backup ", self.run_cli("backups", "create"))
        self.assertIn("Nothing to change", self.run_cli("config", "set", "MaxPlayers", "8"))
        self.assertIn("Made the pending change", self.run_cli("start"))

    def test_trying_leaves_the_mods_alone(self):
        self.run_cli("mods", "remove", "Local", "--pending")
        self.run_cli("config", "set", "PVP", "true", "--pending")
        self.assertTrue((self.data / "mods/Local/42/mod.info").exists())
        self.run_cli("pending", "apply")
        self.assertFalse((self.data / "mods/Local").exists())

    def test_cancel(self):
        self.run_cli("mods", "install", str(make_mod(self.folder / "Mine", "Mine")), "--pending")
        self.run_cli("config", "set", "PVP", "true", "--pending")
        self.assertIn("Give the numbers", self.run_cli("pending", "cancel"))
        self.assertIn("no pending change 7", self.run_cli("pending", "cancel", "1", "7"))
        self.assertIn("Cancelled: mods install Mine", self.run_cli("pending", "cancel", "1"))
        self.assertFalse(list(self.server.pending.folder.glob("mods-*")))
        self.assertIn("Cancelled: config set PVP true", self.run_cli("pending", "cancel", "--all"))
        self.run_cli("start")
        self.assertEqual(self.get("PVP"), "false")

    def test_passwords(self):
        out = self.run_cli("config", "set", "Password", "sesame", "--pending")
        out += self.run_cli("status") + self.run_cli("pending", "list")
        out += self.run_cli("pending", "apply")
        self.assertNotIn("sesame", out)
        self.assertEqual(self.run_cli("config", "get", "Password", "--show-secrets"), "sesame\n")
        folder = self.server.pending.folder
        self.assertEqual((folder.stat().st_mode & 0o777, (folder / "changes.json").stat().st_mode & 0o777), (0o700, 0o600))

    def test_workshop_ids_are_asked_for_when_queued(self):
        with mock.patch("pzserver.mods.published_ids", return_value=["New"]) as ask:
            self.assertIn("+ New", self.run_cli("mods", "add", "333", "--pending"))
            self.assertEqual(ask.call_count, 1)
        with mock.patch("pzserver.mods.published_ids", side_effect=Problem("offline")):
            self.run_cli("pending", "apply")
        self.assertEqual(self.server.server.mod_list().items, ("111", "222", "333"))
        self.assertIn("New", self.server.server.mods())

    def test_backups(self):
        name = self.run_cli("backups", "create").split("Backup ")[1].split()[0]
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.run_cli("backups", "create")
        self.assertEqual(self.get("MaxPlayers"), "32")
        out = self.run_cli("backups", "restore", name, "-r", "--yes")
        self.assertIn("Cancelled the pending change: config set MaxPlayers 8", out)
        self.assertEqual(self.get("MaxPlayers"), "32")

    def test_apply_needs_a_stopped_server(self):
        self.run_cli("start")
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.assertIn("The server is running", self.run_cli("pending", "apply"))
        with self.assertRaisesRegex(Problem, "running"):
            self.server.pending.apply()

    def test_forgotten_server(self):
        self.run_cli("config", "set", "MaxPlayers", "8", "--pending")
        self.run_cli("servers", "forget", "s")
        self.add("s")
        self.assertIn("No pending", self.run_cli("pending", "list"))

    def test_start_of_a_unit(self):
        show = {"LoadState": "loaded", "ActiveState": "activating", "SubState": "start-pre", "InvocationID": "abc",
                "ExecStartPre": "{ path=/x/pz-server ; argv[]=/x/pz-server -s s pending apply ; }"}
        done = mock.Mock(returncode=0, stderr="")
        with mock.patch("subprocess.run", return_value=done):
            for changed, own, running in (({}, "abc", False), ({}, "other", True), ({}, None, True),
                                          ({"SubState": "start"}, "abc", True), ({"InvocationID": ""}, None, True)):
                with self.subTest(changed=changed, own=own):
                    done.stdout = "".join(f"{key}={value}\n" for key, value in {**show, **changed}.items())
                    self.environment(INVOCATION_ID=own or "")
                    if own is None:
                        del os.environ["INVOCATION_ID"]
                    self.assertEqual(SystemdUnit("u").is_running(), running)
                    self.assertTrue(SystemdUnit("u").applies_pending())


class NoticeTest(ProfileTest):
    def test_other_ways_to_restart(self):
        self.add("s")
        server = profile.load("s")
        for run, applies, text in (("systemd", False, "but not if something else"), ("systemd", True, "next starts"),
                                   ("container", False, "but not if something else")):
            server.run, server.control = run, mock.Mock(applies_pending=lambda: applies)
            self.assertIn(text, cli.when_applied(server))
