import os
import sqlite3
import tarfile
import threading
import time
from unittest import mock

import helpers
from pzserver import Problem, Server, backup, profile
from pzserver.backup import Backups


class BackupTest(helpers.ProfileTest):
    def setUp(self):
        super().setUp()
        self.add()
        self.save = self.data / "Saves/Multiplayer/servertest"
        self.folder_of_backups = self.folder / "state/pz-server/backups/old"

    def state(self):
        """Everything that a backup holds."""
        return {str(p.relative_to(self.data)): p.read_bytes() for p in self.data.rglob("*")
                if p.is_file() and not str(p.relative_to(self.data)).startswith(("Logs", "pz-server", "."))
                and "bak-pz-server" not in p.name}

    def backups(self):
        return profile.load("old").backups

    def make_database(self, path, rows):
        path.unlink(missing_ok=True)
        with sqlite3.connect(path) as database:
            database.execute("create table t (x)")
            database.executemany("insert into t values (?)", [(i,) for i in range(rows)])
        database.close()

    def change_everything(self):
        self.ini.write_text("PVP=true\n")
        (self.save / "map/1/2.bin").unlink()
        helpers.write(self.save / "map/9/9.bin", "new")
        helpers.write(self.data / "db/servertest.db", "other")
        helpers.write(self.data / "db/servertest.db-journal", "stale")
        helpers.write(self.data / "Lua/new.txt", "new")
        helpers.make_mod(self.data / "mods/New", "New")

    def test_create_list_restore_delete(self):
        self.assertIn("No backups", self.run_cli("backups", "list"))
        self.save.joinpath("map/1/2.bin").chmod(0o644)
        before = self.state()
        name = self.run_cli("backups", "create").split()[1]
        backup, = self.backups().list()
        self.assertEqual((backup.name, backup.live), (name, False))
        self.assertEqual((backup.path.stat().st_mode & 0o777, backup.path.parent.stat().st_mode & 0o777), (0o600, 0o700))
        self.assertEqual({p.name for p in self.folder_of_backups.iterdir()}, {".lock", f"{name}.tar.gz"})
        self.change_everything()
        after = self.state()
        self.assertIn("Use --yes", self.run_cli("backups", "restore", name))
        self.assertIn("Nothing was changed", self.run_cli("backups", "restore", name, answer="n"))
        self.assertEqual(self.state(), after)
        self.assertIn(f"Restored {name}", self.run_cli("backups", "restore", name, answer="y"))
        self.assertEqual(self.state(), before)
        self.assertEqual(self.save.joinpath("map/1/2.bin").stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.ini.stat().st_mode & 0o777, 0o600)
        self.assertEqual([p for p in self.data.iterdir() if p.name.startswith(".")], [])
        kept = self.backups().list()[-1].name
        self.assertIn("before-restore", kept)
        self.run_cli("backups", "restore", kept, "--yes")
        self.assertEqual(self.state(), after)
        names = [backup.name for backup in self.backups().list()]
        self.assertEqual(len(names), 3)
        self.assertIn("no backup nope", self.run_cli("backups", "delete", names[0], "nope", "--yes"))
        self.assertEqual(len(self.backups().list()), 3)
        self.assertIn("Deleted", self.run_cli("backups", "delete", *names, "--yes"))
        self.assertIn("No backups", self.run_cli("backups", "list"))

    def test_running_server(self):
        self.assertIn("Players can join", self.run_cli("start"))
        self.make_database(self.save / "players.db", 10)
        helpers.write(self.save / "players.db-journal", "")
        out = self.run_cli("backups", "create")
        self.assertNotIn("Warning", out)
        backup, = self.backups().list()
        self.assertTrue(backup.live)
        with tarfile.open(backup.path) as archive:
            names = archive.getnames()
        self.assertIn("servertest/Saves/Multiplayer/servertest/saved.bin", names)  # it waited for the end of the save
        self.assertNotIn("servertest/Saves/Multiplayer/servertest/players.db-journal", names)
        self.assertIn("server is running", self.run_cli("backups", "restore", backup.name, "--yes"))
        self.assertTrue(profile.load("old").control.is_running())
        self.change_everything()
        self.assertIn("Players can join", self.run_cli("backups", "restore", backup.name, "--yes", "-r"))
        self.assertFalse((self.save / "map/9").exists())
        out = self.run_cli("backups", "create", "-r")
        self.assertIn("Players can join", out)
        self.assertEqual(self.backups().list()[-1].live, False)
        self.run_cli("stop")

    def test_warns_about_players(self):
        self.environment(FAKE_PLAYERS="3")
        self.run_cli("start")
        self.assertIn("players online: 3", self.run_cli("backups", "create"))

    def test_server_that_does_not_save(self):
        self.run_cli("start")
        with mock.patch.object(profile, "SAVED", "never"), mock.patch.object(profile, "SAVE_SECONDS", 1):
            self.assertIn("did not save", self.run_cli("backups", "create"))
        self.assertEqual(self.backups().list(), [])

    def test_files_that_change_during_the_copy(self):
        database, stop = self.save / "players.db", threading.Event()
        self.make_database(database, 0)

        def play():
            with sqlite3.connect(database, timeout=30) as connection:
                number = 0
                while not stop.is_set():
                    # Always two rows at once.
                    connection.executemany("insert into t values (?)", [(number,), (number,)])
                    connection.commit()
                    if number < 20:  # later it rests: a busy machine might never find it unchanged
                        helpers.write(self.save / "map/1/2.bin", "x" * number)
                    number += 1
                    time.sleep(0.05)
            connection.close()
        thread = threading.Thread(target=play)
        thread.start()
        try:
            made = self.backups().create(live=True)
        finally:
            stop.set()
            thread.join()
        with tarfile.open(made.path) as archive:
            archive.extract("servertest/Saves/Multiplayer/servertest/players.db", self.folder / "x", filter="data")
        copy = sqlite3.connect(self.folder / "x/servertest/Saves/Multiplayer/servertest/players.db")
        self.assertEqual(copy.execute("pragma integrity_check").fetchone(), ("ok",))
        self.assertEqual(copy.execute("select count(*) % 2 from t").fetchone(), (0,))
        copy.close()

    def test_failed_restore_changes_nothing(self):
        name = self.backups().create().name
        self.change_everything()
        before, rename, count = self.state(), os.rename, 0

        def fail(source, target):
            nonlocal count
            if str(self.data) in str(target):
                count += 1
                if count == 6:
                    raise OSError("disk on fire")
            rename(source, target)
        with mock.patch.object(backup.os, "rename", fail):
            self.assertIn("Everything is as it was", self.run_cli("backups", "restore", name, "--yes"))
        self.assertGreater(count, 6)
        self.assertEqual(self.state(), before)

    def test_broken_backup_is_found_before_the_stop(self):
        made = self.backups().create()
        made.path.write_bytes(made.path.read_bytes()[:-200])
        other = made.path.with_name("2020-01-01-000000.tar.gz")
        other.write_text("x")
        self.assertIn("cannot be read", self.run_cli("backups", "list"))
        self.run_cli("start")
        pid = profile.load("old").control.pid()
        for name in (made.name, "2020-01-01-000000"):
            self.assertIn("Cannot read", self.run_cli("backups", "restore", name, "--yes", "-r"))
        self.assertEqual(profile.load("old").control.pid(), pid)

    def test_refused(self):
        server = Server(self.program, self.data)
        for folder in (self.data / "b", self.program, self.data):
            with self.assertRaises(Problem):
                Backups(server, folder)
        name = self.backups().create().name
        with self.assertRaisesRegex(Problem, "backup of servertest, not of other"):
            other = Server(self.program, self.data, "other")
            with Backups(other, self.folder_of_backups).opened(name):
                pass
        with mock.patch.object(backup.shutil, "disk_usage", return_value=mock.Mock(free=1)):
            self.assertIn("Not enough space", self.run_cli("backups", "create"))
        with self.backups()._locked():
            self.assertIn("still running", self.run_cli("backups", "create"))
        locked = self.save / "map/locked"
        locked.mkdir(mode=0)
        self.addCleanup(lambda: locked.exists() and locked.chmod(0o700))
        self.assertIn("Permission denied", self.run_cli("backups", "create"))
        self.assertEqual(len(self.backups().list()), 1)

    def test_other_folder_and_new_server_from_a_backup(self):
        self.run_cli("servers", "edit", "old", "backups", str(self.folder / "elsewhere"))
        made = self.backups().create()
        self.assertEqual(made.path.parent, self.folder / "elsewhere/old")
        self.run_cli("backups", "get", made.name, str(self.folder))
        copy = self.folder / f"old-{made.name}.tar.gz"
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        out = self.run_cli("servers", "create", "new", "--from", str(copy), "--with-save", "--program", str(self.program))
        self.assertIn("Created", out)
        new = profile.load("new").server
        self.assertEqual((new.saves_path / "map/1/2.bin").read_bytes(), (self.save / "map/1/2.bin").read_bytes())
        self.assertTrue(new.db_path.is_file())

    def test_backups_stay_when_the_server_is_deleted(self):
        name = self.backups().create().name
        self.assertIn("kept too: 1 (", self.run_cli("servers", "delete", "old", "--force", answer="old"))
        self.assertFalse(self.data.exists())
        self.assertTrue((self.folder_of_backups / f"{name}.tar.gz").exists())
