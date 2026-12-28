from helpers import FolderTest, write
from pzserver import IniFile, Problem, SandboxFile, redact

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
