import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def make_mod(folder, mod_id, require="", place="42"):
    info = f"name=Name of {mod_id}\nid={mod_id}\n" + (f"require={require}\n" if require else "")
    write(folder / place / "mod.info", info)
    return folder


class FolderTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.program, self.data = self.folder / "program", self.folder / "data"
        write(self.program / "ProjectZomboid64.json", json.dumps({
            "mainClass": "zombie/network/GameServer", "classpath": ["java/."],
            "vmArgs": ["-Xmx8g", "-Dzomboid.steam=1"]}))
        write(self.program / "start-server.sh", "")
        java = self.program / "jre64/bin/java"
        java.parent.mkdir(parents=True)
        shutil.copy(Path(__file__).with_name("fake_java.py"), java)
        java.chmod(0o755)
        self.ini = write(self.data / "Server/servertest.ini",
                         "# Players can hurt others\nPVP=false\n\n# Slots Min: 1 Max: 100 Default: 32\nMaxPlayers=32\n"
                         "Password=hunter2\nMods=\\A;\\B C\nWorkshopItems=111;222\nDescription=a = b # c\n")
        self.ini.chmod(0o600)

    def environment(self, **values):
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(values)
