import os

from helpers import FolderTest, write
from pzserver import IniFile, Problem, SandboxFile, Server, redact
from pzserver.files import ServerFiles

SANDBOX = '''SandboxVars = {
    VERSION = 6,
    -- How many. Default = Normal
    -- 1 = High
    -- 4 = Normal
    Zombies = 4,
    -- Min: 0.00 Max: 10.00 Default: 1.00
    Loot = 1.0,
    -- Min: 0 Max: 500 Default: 30
    Distance = 30,
    Items = "Base.Axe, {x} = \\"y\\"",
    ZombieLore = {
        Fast = true,
        Last = 1
    },
}
'''


class IniTest(FolderTest):
    def test_set_changes_one_line(self):
        before = self.ini.read_text()
        ini = IniFile(self.ini)
        ini.set("MaxPlayers", 16)
        backup = ini.save()
        self.assertEqual(self.ini.read_text(), before.replace("MaxPlayers=32", "MaxPlayers=16"))
        self.assertEqual(backup.read_text(), before)
        self.assertEqual({p.stat().st_mode & 0o777 for p in (backup, self.ini)}, {0o600})
        self.assertEqual(ini.get("Description"), "a = b # c")

    def test_line_ends_are_kept(self):
        for text in ("A=1\r\nB=2\r\n", "A=1\nB=2", "A=1\x0b\u2028x\nB=2\n"):
            self.ini.write_bytes(text.encode())
            ini = IniFile(self.ini)
            self.assertEqual(ini.text(), text)
            ini.set("B", "3")
            ini.set("C", "4", create=True)
            end = "\r\n" if "\r\n" in text else "\n"
            self.assertEqual(ini.text(), text.rstrip("\r\n").replace("B=2", "B=3") + f"{end}C=4{end}")

    def test_wrong_values(self):
        ini = IniFile(self.ini)
        for key, value in (("PVP", "yes"), ("MaxPlayers", "0"), ("MaxPlayers", "x"), ("MaxPlayers", "1.5"),
                           ("Missing", "1"), ("Password", "a\nOpen=true")):
            with self.subTest(key=key, value=value), self.assertRaises(Problem):
                ini.set(key, value)

    def test_double_key(self):
        write(self.ini, "A=1\nA=2\n")
        with self.assertRaises(Problem):
            IniFile(self.ini).get("A")

    def test_new_file_is_private(self):
        path = self.folder / "new/x.ini"
        ini = IniFile(path, create=True)
        ini.set("Password", "x", create=True)
        self.assertIsNone(ini.save())
        self.assertEqual((path.read_text(), path.stat().st_mode & 0o777), ("Password=x\n", 0o600))
        with self.assertRaises(Problem):
            IniFile(self.folder / "missing.ini")


class SandboxTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.path = write(self.folder / "s.lua", SANDBOX)
        self.file = SandboxFile(self.path)

    def test_read(self):
        self.assertEqual(self.file.items(), [
            ("Zombies", 4), ("Loot", 1.0), ("Distance", 30), ("Items", 'Base.Axe, {x} = "y"'),
            ("ZombieLore.Fast", True), ("ZombieLore.Last", 1)])
        self.assertEqual(self.file.choices("Zombies"), {1: "High", 4: "Normal"})

    def test_set_keeps_the_rest(self):
        for name, value, old, new in (("Zombies", "1", "Zombies = 4", "Zombies = 1"),
                                      ("Loot", "2", "Loot = 1.0", "Loot = 2.0"),
                                      ("ZombieLore.Fast", False, "Fast = true", "Fast = false"),
                                      ("Items", 'a"\\', '"Base.Axe, {x} = \\"y\\""', '"a\\"\\\\"')):
            with self.subTest(name=name):
                file = SandboxFile(self.path)
                file.set(name, value)
                self.assertEqual(file.text(), SANDBOX.replace(old, new))

    def test_wrong_values(self):
        for name, value in (("Zombies", 3), ("Zombies", "x"), ("Loot", 11), ("Loot", "nan"), ("Distance", "1.5"),
                            ("ZombieLore.Fast", 1), ("ZombieLore.Last", True), ("VERSION", 7), ("New", 1),
                            ("ZombieLore", 1)):
            with self.subTest(name=name, value=value), self.assertRaises(Problem):
                self.file.set(name, value)
        self.assertEqual(self.file.text(), SANDBOX)

    def test_create(self):
        self.file.set("ZombieLore.New", "a", create=True)
        self.file.set("My.Deep.Option", 2, create=True)
        self.file.set("Top", True, create=True)
        self.assertEqual([self.file.get(n) for n in ("ZombieLore.New", "My.Deep.Option", "Top", "ZombieLore.Last")],
                         ["a", 2, True, 1])
        for name in ("Zombies.X", "ZombieLore", "a b"):
            with self.subTest(name=name), self.assertRaises(Problem):
                self.file.set(name, 1, create=True)
        new = SandboxFile(self.folder / "new.lua", create=True)
        new.set("A.B", 1, create=True)
        self.assertEqual(new.text(), "SandboxVars = {\n    VERSION = 6,\n    A = {\n        B = 1,\n    },\n}\n")

    def test_broken_files(self):
        for text in ("", "SandboxVars = {", "SandboxVars = { A = f() }", "SandboxVars = { A = 1, A = 2 }",
                     "SandboxVars = { A = 1 } os.exit()", 'SandboxVars = { A = "x }'):
            with self.subTest(text=text), self.assertRaises(Problem):
                SandboxFile(write(self.path, text))


class SecretTest(FolderTest):
    def test_redact(self):
        self.assertEqual(redact("* RCONPassword=abc def\nPVP=true\nDiscordToken = x\nPassword=\nTrepass=true"),
                         "* RCONPassword=<hidden>\nPVP=true\nDiscordToken = <hidden>\nPassword=\nTrepass=true")

    def test_other_forms(self):
        for text, hidden in (('"token": "abc",', True), ("rcon_pass: x", True), ("ApiKey=x", True),
                             ("SafehouseAllowTrepass=true", False), ("Passenger=2", False), ("Compass=true", False), ("RconPass=x", True)):
            with self.subTest(text=text):
                self.assertEqual("<hidden>" in redact(text), hidden)


class LogSecretsTest(FolderTest):
    def test_passwords_in_the_games_logs(self):
        console = 'LOG  : General      f:0 st:1,2,3> command entered via server console (System.in): '
        for line, kept in ((console + '"setpassword "tester" "PW x""', "tester"),
                           (console + '"adduser tester PW"', "tester"),
                           (console + '"adduser "big tester" "PW""', "big tester"),
                           (console + '"changeoption RCONPassword PW"', "RCONPassword"),
                           (console + '"changeoption "DiscordToken" "PW""', "DiscordToken"),
                           ("[29-12-26 16:00] admin created user tester with password PW x.", "tester"),
                           ("Option : RCONPassword is now : PW.", "RCONPassword"),
                           ("admin changed option RCONPassword=PW.", "RCONPassword"),
                           ("Your new password is PW", "Your new"),
                           ("Command line admin password: PW", "Command line"),
                           ("arguments: -adminpassword PW", "arguments")):
            with self.subTest(line=line):
                text = redact(f"before\n{line}\nafter\n")
                self.assertNotIn("PW", text)
                self.assertIn(kept, text)
                self.assertTrue(text.startswith("before\n") and text.endswith("<hidden>\nafter\n"))
        for line in (console + '"changeoption PVP true"', "Option : PVP is now : true.", console + '"players"',
                     "admin created user tester without password", "User tester is now admin",
                     "admin changing password for the tester"):
            self.assertEqual(redact(line), line)


class ServerFilesTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.files = ServerFiles(Server(self.program, self.data))
        self.outside = write(self.folder / "outside/secret.txt", "x")
        write(self.data / "db/servertest.db", "x")
        write(self.data / "db/notes.txt", "x")
        write(self.data / "backups/startup/backup_1.zip", "x")
        write(self.data / "backups/notes.txt", "x")
        write(self.data / "Lua/old.tar.gz", "x")
        write(self.data / "Lua/server.key", "x")
        write(self.data / ".env", "x")
        os.symlink(self.outside, self.data / "link.txt")
        os.symlink(self.outside.parent, self.data / "linked")
        os.mkfifo(self.data / "console")

    def test_list(self):
        names = [entry[0] for entry in self.files.list("", True)]
        self.assertIn("data/Server/servertest.ini", names)
        self.assertIn("program/start-server.sh", names)
        self.assertIn("data/link.txt", names)
        for hidden in ("data/db", "data/backups", "data/Lua/old.tar.gz", "data/.env", "data/Lua/server.key", "data/linked/secret.txt"):
            self.assertNotIn(hidden, names)

    def test_not_shown(self):
        for path in ("data/link.txt", "data/linked/secret.txt", "data/../outside/secret.txt", "data/db/notes.txt",
                     "data/db/servertest.db", "data/backups/startup/backup_1.zip", "data/backups/notes.txt",
                     "data/Lua/old.tar.gz", "data/.env", "data/Lua/server.key", "data/console", "data/Server",
                     "data", "", "/etc/passwd", "etc/passwd", "data/x\0y", "data/nope"):
            with self.subTest(path=path), self.assertRaises(Problem):
                self.files.open(path)[0].close()

    def test_hidden_through_the_other_root(self):
        files = ServerFiles(Server(self.folder, self.data))
        with self.assertRaises(Problem):
            files.open("program/data/db/notes.txt")
