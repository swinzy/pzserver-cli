from unittest import mock

from helpers import FolderTest, make_mod
from pzserver import ModList, Problem, Server, find_mods, read_mod


class ReadTest(FolderTest):
    def test_version_folders(self):
        mod = make_mod(self.folder / "M", "Common", place="common")
        make_mod(mod, "Old", place="42")
        make_mod(mod, "New One", "\\A, \\B C", place="42.23.1")
        make_mod(mod, "Newer", place="43")
        make_mod(mod, "B41", place="41")
        self.assertEqual(read_mod(mod).id, "Newer")
        found = read_mod(mod, "42.23.0")
        self.assertEqual((found.id, found.requires, found.build41_only), ("New One", ("A", "B C"), False))
        self.assertEqual(found.info_path, mod / "42.23.1/mod.info")
        self.assertEqual(read_mod(mod, "42.20").id, "Old")

    def test_only_the_newest_version_folder_counts(self):
        mod = make_mod(self.folder / "M", "Common", place="common")
        make_mod(mod, "Old", place="42")
        (mod / "42.5").mkdir()
        self.assertEqual(read_mod(mod).id, "Common")

    def test_build_41(self):
        self.assertTrue(read_mod(make_mod(self.folder / "M", "Old", place=".")).build41_only)
        self.assertIsNone(read_mod(self.data))

    def test_find(self):
        project = self.folder / "project"
        for name in ("One", "Two"):
            make_mod(project / "Contents/mods" / name, name)
        for path in (project, project / "Contents/mods"):
            self.assertEqual([m.id for m in find_mods(path)], ["One", "Two"])
        self.assertEqual([m.id for m in find_mods(project / "Contents/mods/One")], ["One"])


class ServerTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.running = False
        control = mock.Mock(is_running=lambda: self.running)
        self.server = Server(self.program, self.data, control=control)
        for item, name in (("111", "A"), ("222", "B C"), ("333", "X"), ("333", "Y")):
            make_mod(self.server.workshop / item / "mods" / name, name)

    def test_workshop(self):
        with self.assertRaisesRegex(Problem, "2 known Mod IDs: X, Y"):
            self.server.add_workshop("333")
        with self.assertRaisesRegex(Problem, "has no mod Z"):
            self.server.add_workshop("333", ["Z"])
        self.server.add_workshop("333", ["\\Y"])
        self.assertEqual(self.server.mod_list(), ModList(("A", "B C", "Y"), ("111", "222", "333")))
        self.assertIn("Mods=\\A;\\B C;\\Y\n", self.ini.read_text())
        self.server.remove("222", "Y")
        self.assertEqual(self.server.mod_list(), ModList(("A",), ("111",)))
        with self.assertRaises(Problem):
            self.server.remove("222")

    def test_disable_keeps_the_item(self):
        self.server.add_workshop("333", ["X", "Y"])
        self.server.disable("333", "A")
        self.assertEqual(self.server.mod_list(), ModList(("B C",), ("111", "222", "333")))
        with self.assertRaisesRegex(Problem, "2 known Mod IDs: X, Y"):
            self.server.enable("333")
        self.server.enable("Y", "111", "B C")
        self.assertEqual(self.server.mod_list(), ModList(("B C", "Y", "A"), ("111", "222", "333")))
        make_mod(self.server.mods_path / "Old", "Old", place=".")
        for name in ("Nope", "Old"):
            with self.subTest(name=name), self.assertRaises(Problem):
                self.server.enable(name)
        self.server.remove("A", "333")
        self.assertEqual(self.server.mod_list(), ModList(("B C",), ("222",)))
        with self.assertRaisesRegex(Problem, "not on the server"):
            self.server.disable("Nope")

    def test_not_downloaded(self):
        with mock.patch("pzserver.mods.published_ids", return_value=["N"]):
            self.server.add_workshop("444")
        with self.assertRaisesRegex(Problem, "Cannot tell"):
            self.server.remove("444")
        self.server.remove("444", "N")
        self.assertEqual(self.server.mods(), ["A", "B C"])

    def test_order(self):
        self.server.save_mod_list(self.server.plan_order(self.server.mod_list(), ["B C"]))
        self.assertEqual(self.server.mods(), ["B C", "A"])
        self.server.set_mods(["A", "Q"])
        self.assertEqual(self.server.mod_list(), ModList(("A", "Q"), ("111", "222")))

    def test_local(self):
        source = make_mod(self.folder / "src/Mine", "MyMod", "A,Gone")
        (source / "old.txt").write_text("")
        self.server.add_local(source)
        (source / "old.txt").unlink()
        self.server.add_local(source)
        self.assertEqual([p.name for p in self.server.mods_path.iterdir()], ["Mine"])
        self.assertFalse((self.server.mods_path / "Mine/old.txt").exists())
        self.assertEqual(self.server.mods(), ["A", "B C", "MyMod"])
        self.assertEqual(self.server.missing_requirements(), [("MyMod", "Gone")])
        for other in (make_mod(self.folder / "src/Other", "MyMod"), make_mod(self.folder / "x/Mine", "Else"),
                      make_mod(self.folder / "src/Old", "Old", place=".")):
            with self.subTest(other=other), self.assertRaises(Problem):
                self.server.add_local(other)
        self.server.disable("MyMod")
        self.assertEqual(self.server.mods(), ["A", "B C"])
        self.assertTrue((self.server.mods_path / "Mine").exists())
        self.server.remove("MyMod")  # works for a disabled mod too
        self.assertFalse((self.server.mods_path / "Mine").exists())
        self.assertTrue(source.exists())

    def test_running_server_is_not_changed(self):
        before = self.ini.read_text()
        self.running = True
        ini = self.server.ini()
        ini.set("PVP", "true")
        source = make_mod(self.folder / "src/Mine", "MyMod")
        for action in (ini.save, lambda: self.server.set_mods([]), lambda: self.server.add_local(source)):
            with self.assertRaisesRegex(Problem, "running"):
                action()
        self.assertEqual(self.ini.read_text(), before)
        self.assertFalse(self.server.mods_path.exists())
