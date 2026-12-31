import os
import shutil
import tarfile
from pathlib import Path
from unittest import mock

from helpers import ProfileTest, make_mod, write
from pzserver import manage, profile


class ManageTest(ProfileTest):
    def snapshot(self, folder=None):
        return {p: p.read_bytes() for p in (folder or self.data).rglob("*") if p.is_file()}

    def ini_of(self, name):
        return dict(profile.load(name).server.ini().items())

    def test_default(self):
        other = self.folder / "other"
        shutil.copytree(self.data, other)
        self.add("one")
        self.assertIn("no default", self.run_cli("servers", "default"))
        self.assertNotIn("Server:", self.run_cli("config", "set", "MaxPlayers", "8"))
        self.run_cli("servers", "add", "two", "--program", str(self.program), "--data", str(other))
        self.assertIn("Choose a server with -s: one, two", self.run_cli("status"))
        self.assertIn("no server three", self.run_cli("servers", "default", "three"))
        self.assertIn("now go to two", self.run_cli("servers", "default", "two"))
        self.assertEqual(self.run_cli("servers", "default"), "two\n")
        self.assertRegex(self.run_cli("servers", "list"), r"one .*data\ntwo .*other  \(default\)\n")
        self.assertTrue(self.run_cli("status").startswith("two: stopped"))  # only reads, so no notice
        self.assertTrue(self.run_cli("config", "set", "MaxPlayers", "9").startswith("Server: two (default)\n"))
        self.assertIn("MaxPlayers=9", (other / "Server/servertest.ini").read_text())
        self.assertIn("MaxPlayers=8", self.ini.read_text())
        self.assertTrue(self.run_cli("-s", "one", "config", "set", "MaxPlayers", "7").startswith("MaxPlayers: 8 -> 7"))
        os.environ["PZ_SERVER"] = "one"  # setUp() restores the environment
        self.assertTrue(self.run_cli("config", "set", "MaxPlayers", "6").startswith("Server: one (PZ_SERVER)\n"))
        self.assertTrue(self.run_cli("-s", "two", "status").startswith("two"))
        self.assertIn("PZ_SERVER is set to one", self.run_cli("servers", "default"))
        os.environ["PZ_SERVER"] = "three"
        self.assertIn("no server three, which PZ_SERVER names", self.run_cli("stop"))
        os.environ["PZ_SERVER"] = ""
        self.assertIn("--clear goes alone", self.run_cli("servers", "default", "one", "--clear"))
        self.add("three")
        self.run_cli("servers", "forget", "two")
        self.assertIn("Choose a server with -s: one, three", self.run_cli("stop"))  # not another one by itself
        self.run_cli("servers", "default", "one")
        profile.path_of("one").unlink()
        self.assertIn("default server one is not on the list", self.run_cli("stop"))
        self.run_cli("servers", "default", "--clear")
        self.assertIn("three: stopped", self.run_cli("status"))

    def test_list_add_edit_forget(self):
        self.assertIn("No servers", self.run_cli("servers", "list"))
        self.assertIn("Added old", self.add())
        self.assertIn("already a server", self.add())
        self.assertIn("Not a usable name", self.add("../x"))
        self.assertIn("SteamCMD", self.run_cli("servers", "add", "x", "--program", "/nope", "--data", str(self.data)))
        self.assertIn("Servers in this folder: servertest", self.add("x", "--name", "other"))
        self.assertIn("Added far", self.run_cli("servers", "add", "far", "--host", "ssh:far"))
        write(self.folder / "config/pz-server/bad.toml", "oops")
        out = self.run_cli("servers", "list")
        self.assertRegex(out, r"bad +\? .*Cannot read")
        self.assertRegex(out, r"far +on another machine +ssh:far")
        self.assertRegex(out, rf"old +stopped +{self.data}")
        path = profile.path_of("old")
        path.write_text("# mine\n" + path.read_text().replace("\n", " # why\n", 1))
        self.assertIn("Changed", self.run_cli("servers", "edit", "old", "memory", "4g", "steam", "false"))
        self.assertIn("Changed", self.run_cli("servers", "edit", "old", "memory", "6g"))
        self.assertIn('memory = "6g"\nsteam = false\n', path.read_text())
        self.assertIn("Changed", self.run_cli("servers", "edit", "old", "memory", ""))
        self.assertNotIn("memory", path.read_text())
        self.assertTrue(path.read_text().startswith(f'# mine\nprogram = "{self.program}" # why\n'))
        self.assertIn("Nothing to change", self.run_cli("servers", "edit", "old", "steam", "false"))
        for change, message in ((("steam", "maybe"), "true or false"), (("oops", "1"), "unknown key"),
                                (("oops", ""), "nknown key"), (("run", "systemd", "steam", ""), "unit is missing"),
                                (("memory",), "value for each key"), (("name", "gone"), "Choose one with --name")):
            with self.subTest(change=change):
                self.assertIn(message, self.run_cli("servers", "edit", "old", *change))
        before = self.snapshot()
        self.assertIn("off the list", self.run_cli("servers", "forget", "old"))
        self.assertIn("off the list", self.run_cli("servers", "forget", "bad"))
        self.assertEqual((profile.names(), self.snapshot()), (["far"], before))

    def test_edit_while_running(self):
        self.add()
        self.run_cli("-s", "old", "start")
        self.assertIn("Stop it first", self.run_cli("servers", "edit", "old", "state", str(self.folder / "s")))
        self.assertIn("Changed", self.run_cli("servers", "edit", "old", "memory", "4g"))

    def test_create(self):
        self.assertIn("--program", self.run_cli("servers", "create", "new"))
        out = self.run_cli("servers", "create", "new", "--program", str(self.program), "--memory", "3g")
        self.assertIn("Created in", out)
        new = profile.load("new").server
        self.assertEqual((new.data, new.name), (self.folder / "share/pz-server/new", "new"))
        self.assertEqual([p.name for p in new.data.parent.iterdir()], ["new"])
        self.assertIn("Players can join", self.run_cli("start"))
        self.assertIn("-Xmx3g", self.run_cli("log"))
        self.run_cli("stop")
        # A second one takes the same game server, and other ports.
        self.run_cli("servers", "create", "two")
        one, two = self.ini_of("new"), self.ini_of("two")
        self.assertEqual(len({one[k] for k in ("DefaultPort", "UDPPort", "RCONPort")}
                             | {two[k] for k in ("DefaultPort", "UDPPort", "RCONPort")}), 6)
        self.assertIn("belongs to new", self.run_cli("servers", "create", "x", "--port", one["UDPPort"]))
        self.assertIn("already exists", self.run_cli("servers", "create", "x", "--data", str(self.data)))
        self.assertIn("needs --from", self.run_cli("servers", "create", "x", "--with-save"))
        self.assertIn("no server and no file", self.run_cli("servers", "create", "x", "--from", "nope"))
        self.assertEqual(profile.names(), ["new", "two"])
        self.assertEqual({p.name for p in new.data.parent.iterdir()}, {"new", "two"})

    def test_own_workshop(self):
        write(self.program / "steamapps/workshop/content/108600/1/x", "")
        write(self.program / "media/a/one.lua", "1")
        write(self.program / "media/two.lua", "2")
        self.run_cli("servers", "create", "new", "--program", str(self.program))
        new = profile.load("new")
        game = new.control.game
        self.assertTrue((game / "media/a/one.lua").samefile(self.program / "media/a/one.lua"))
        self.assertEqual(list((game / "steamapps").iterdir()), [])
        self.assertLess(manage.size_of(new.server.data), 20000)
        make_mod(new.server.workshop / "77/mods/W", "W")
        self.assertEqual([mod.id for mod in new.server.item_mods("77")], ["W"])
        # An update of the game.
        shutil.rmtree(self.program / "media/a")
        write(self.program / "media/a", "now a file")
        (self.program / "media/two.lua").unlink()
        write(self.program / "media/two.lua", "22")
        write(self.program / "media/b/three.lua", "3")
        self.run_cli("start")
        self.assertEqual({p.relative_to(game / "media").as_posix(): p.read_text()
                          for p in (game / "media").rglob("*") if p.is_file()},
                         {"a": "now a file", "two.lua": "22", "b/three.lua": "3"})
        self.assertEqual(Path(f"/proc/{new.control.pid()}/cwd").resolve(), game)
        self.assertTrue(new.server.item_mods("77"))
        self.run_cli("stop")
        with mock.patch("os.link", side_effect=OSError(18, "Invalid cross-device link")):
            self.assertIn("were copied", self.run_cli("servers", "create", "far"))
            self.assertEqual(manage.link_game(self.program, profile.load("far").control.game), 0)
        self.assertIn("Deleted", self.run_cli("servers", "delete", "new", answer="new"))
        self.assertEqual((self.program / "media/two.lua").read_text(), "22")

    def test_create_from_server(self):
        self.add()
        before = self.snapshot()
        out = self.run_cli("servers", "create", "copy", "--from", "old")
        self.assertIn("DiscordToken is empty now", out)
        ini, new = self.ini_of("copy"), profile.load("copy").server
        self.assertEqual((ini["MaxPlayers"], ini["Password"], ini["DiscordToken"]), ("32", "hunter2", ""))
        self.assertNotIn(ini["RCONPassword"], ("", "rconpw"))
        self.assertNotEqual((ini["DefaultPort"], ini["RCONPort"]), ("16261", "27015"))
        self.assertNotIn("ResetID", new.ini().text())
        self.assertNotIn("About it", new.ini().text())
        self.assertEqual(new.sandbox().get("Bot.Speed"), 2)
        self.assertIn('"copy_spawnpoints.lua"', (new.data / "Server/copy_spawnregions.lua").read_text())
        self.assertEqual([mod.id for mod in new.local_mods()], ["Local"])
        self.assertFalse(new.saves_path.exists() or new.db_path.exists())
        self.run_cli("servers", "create", "world", "--from", "old", "--with-save")
        world = profile.load("world").server
        self.assertTrue((world.saves_path / "map/1/2.bin").is_file() and world.db_path.is_file())
        self.assertEqual(self.ini_of("world")["ResetID"], "5")
        self.assertEqual(before, self.snapshot())
        self.run_cli("-s", "old", "start")
        self.assertIn("running", self.run_cli("servers", "create", "x", "--from", "old", "--with-save"))
        self.assertFalse((self.folder / "share/pz-server/x").exists())
        self.assertEqual({p.name for p in (self.folder / "share/pz-server").iterdir()}, {"copy", "world"})

    def exported(self, *args):
        target = self.folder / "out.tar.gz"
        target.unlink(missing_ok=True)
        out = self.run_cli("-s", "old", "export", *args, "-o", str(target))
        self.assertTrue(target.is_file(), out)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        with tarfile.open(target) as archive:
            return out, {entry.name.partition("/")[2]: archive.extractfile(entry).read() for entry in archive}

    def test_export(self):
        self.add()
        _, files = self.exported()
        self.assertEqual(set(files), {"pz-server.json", "Server/servertest.ini", "Server/servertest_SandboxVars.lua",
                                      "Server/servertest_spawnregions.lua", "mods/Local/42/mod.info"})
        everything = b"".join(files.values())
        for secret in (b"hunter2", b"rconpw", b"=tok", b"abc"):
            self.assertNotIn(secret, everything)
        self.assertIn(b'ApiKey = "<hidden>",', files["Server/servertest_SandboxVars.lua"])
        out, files = self.exported("logs", "saves")
        self.assertIn("Steam IDs", out)
        self.assertEqual(files["Saves/Multiplayer/servertest/map/1/2.bin"], b"\0world token=x")
        self.assertEqual((files["Lua/mod.txt"], files["Logs/user.txt"]),
                         (b"token = <hidden>\nx = 1\n", b"Password: <hidden>\nhello\n"))
        self.assertFalse({"db/servertest.db", "Server/servertest.ini"} & set(files))
        out, files = self.exported("--with-secrets")
        self.assertIn("Do not share", out)
        self.assertIn(b"hunter2", files["Server/servertest.ini"])
        self.assertIn("db/servertest.db", files)
        self.assertIn("has these parts", self.run_cli("-s", "old", "export", "world"))
        os.chdir(self.home)
        self.addCleanup(os.chdir, Path(__file__).parent)
        self.assertRegex(self.run_cli("export"), r"^old-\d{4}-\d\d-\d\d-\d{6}\.tar\.gz \(\d+ B\)\n$")

    def test_export_of_a_running_server(self):
        self.add()
        self.run_cli("start")
        self.exported("settings", "logs")
        target = self.folder / "s.tar.gz"
        for args in (("saves",), ("--with-secrets",)):
            self.assertIn("use -r", self.run_cli("export", *args, "-o", str(target)))
            self.assertFalse(target.exists())
        out, files = self.exported("saves", "-r")
        self.assertLess(out.index("Stopped."), out.index("Players can join"))
        self.assertIn("running", self.run_cli("status"))
        with mock.patch("pzserver.export._Pack.folder", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.run_cli("export", "saves", "-r", "-o", str(target)))
        self.assertFalse(target.exists())
        self.assertIn("running", self.run_cli("status"))

    def test_create_from_export(self):
        self.add()
        self.exported("settings", "saves")
        file = str(self.folder / "out.tar.gz")
        out = self.run_cli("servers", "create", "copy", "--from", file, "--with-save")
        for text in ("Anyone can join", "sandbox options were hidden", "accounts were not"):
            self.assertIn(text, out)
        ini = self.ini_of("copy")
        self.assertEqual((ini["Password"], ini["DiscordToken"], "<hidden>" in ini.values()), ("", "", False))
        self.assertTrue((profile.load("copy").server.saves_path / "map/1/2.bin").is_file())
        self.exported("--with-secrets")
        self.assertIn("no save", self.run_cli("servers", "create", "x", "--from", file, "--with-save"))
        self.assertNotIn("Anyone", self.run_cli("servers", "create", "full", "--from", file))
        self.assertEqual(self.ini_of("full")["Password"], "hunter2")
        self.exported("logs")
        self.assertIn("no settings", self.run_cli("servers", "create", "x", "--from", file))
        Path(file).write_text("no")
        self.assertIn("Cannot read the export", self.run_cli("servers", "create", "x", "--from", file))
        self.assertEqual({p.name for p in (self.folder / "share/pz-server").iterdir()}, {"copy", "full"})

    def test_delete(self):
        self.run_cli("servers", "create", "new", "--program", str(self.program))
        data = profile.load("new").server.data
        write(data / "notes.txt", "mine")
        (data / "mods").mkdir()
        outside = make_mod(self.folder / "dev", "Dev")
        (data / "mods/Dev").symlink_to(outside)
        before = self.snapshot(self.folder)
        self.assertIn("in a terminal", self.run_cli("servers", "delete", "new"))
        out = self.run_cli("servers", "delete", "new", answer="old")
        self.assertIn("Nothing was deleted", out)
        self.assertIn("not from the game: notes.txt", out)
        self.assertIn(str(data), out)
        self.assertEqual(before, self.snapshot(self.folder))
        self.run_cli("start")
        self.assertIn("Stop it first", self.run_cli("servers", "delete", "new", "--force", answer="new"))
        self.run_cli("stop")
        # A server that was forgotten and added again can still be deleted.
        self.run_cli("servers", "forget", "new")
        self.run_cli("servers", "add", "new", "--program", str(self.program), "--data", str(data), "--name", "new")
        self.assertIn("Deleted.", self.run_cli("servers", "delete", "new", answer="new"))
        self.assertEqual((profile.names(), list(data.parent.iterdir())), ([], []))
        self.assertTrue((outside / "42/mod.info").is_file() and (self.program / "jre64/bin/java").is_file())

    def test_delete_added_server(self):
        self.add()
        self.assertIn("use --force", self.run_cli("servers", "delete", "old", answer="old"))
        self.assertTrue(self.data.exists())
        self.assertIn("Deleted.", self.run_cli("servers", "delete", "old", "--force", answer="old"))
        self.assertFalse(self.data.exists())
        self.assertTrue(self.program.exists())

    def test_delete_refused(self):
        self.add()

        def refused(message, name="old"):
            before = self.snapshot(self.folder)
            self.assertIn(message, self.run_cli("servers", "delete", name, "--force", answer=name))
            self.assertEqual(before, self.snapshot(self.folder))

        path = profile.path_of("old")
        text = path.read_text()
        for more in ('run = "systemd"\nunit = "x.service"\n', 'run = "container"\ncontainer = "x"\n'):
            path.write_text(text + more)
            refused("start again with an empty world")
        path.write_text('host = "ssh:far"\n')
        refused("delete it there")
        path.write_text(text)
        self.add("second")
        refused("second uses it too")
        profile.path_of("second").write_text("oops")
        refused("Cannot read")
        self.run_cli("servers", "forget", "second")
        for extra in ("Server/other.ini", "Saves/Multiplayer/other/x", "Saves/Sandbox/me/x"):
            write(self.data / extra, "")
            refused("also holds other servers or saves")
            shutil.rmtree(self.data / extra) if (self.data / extra).is_dir() else (self.data / extra).unlink()
            if extra.startswith("Saves"):
                shutil.rmtree(self.data / extra.rpartition("/")[0])
                shutil.rmtree(self.data / "Saves/Sandbox", ignore_errors=True)
        with mock.patch.dict(os.environ, HOME=str(self.data / "Lua")):
            refused("home folder is in it")
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.data / "config")):
            self.add("inside")
            refused("settings of pz-server is in it", "inside")
        shutil.rmtree(self.data / "config")
        moved = self.data / "game"
        self.program.rename(moved)
        path.write_text(text.replace(str(self.program), str(moved)))
        refused("game server is in it")
        moved.rename(self.program)
        path.write_text(text)
        if os.geteuid():
            (self.data / "db").chmod(0o500)
            refused("may not delete what is in")
            (self.data / "db").chmod(0o700)
        with mock.patch("os.rename", side_effect=OSError(16, "Device or resource busy")):
            refused("resource busy")
        with mock.patch.object(manage.shutil, "rmtree", side_effect=OSError("no")):
            self.assertIn("The rest is in", self.run_cli("servers", "delete", "old", "--force", answer="old"))
