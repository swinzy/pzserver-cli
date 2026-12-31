import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pzserver import cli, profile

os.environ.pop("PZ_SERVER", None)
SANDBOX = 'SandboxVars = {\n    Zombies = 1,\n    Bot = {\n        ApiKey = "abc",\n        Speed = 2,\n    },\n}\n'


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


class ProfileTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.home = self.folder / "home"
        self.home.mkdir()
        self.environment(HOME=str(self.home), XDG_CONFIG_HOME=str(self.folder / "config"),
                         XDG_DATA_HOME=str(self.folder / "share"),
                         XDG_STATE_HOME=str(self.folder / "state"), PZ_ADMIN_PASSWORD="s3cret")
        with self.ini.open("a") as ini:
            ini.write("DefaultPort=16261\nUDPPort=16262\nRCONPort=27015\nRCONPassword=rconpw\nDiscordToken=tok\n"
                      "# About it\n# Min: 0 Max: 9\nResetID=5\nServerPlayerID=6\n")
        write(self.data / "Server/servertest_SandboxVars.lua", SANDBOX)
        write(self.data / "Server/servertest_spawnregions.lua", '{ serverfile = "servertest_spawnpoints.lua" }\n')
        write(self.data / "Saves/Multiplayer/servertest/map/1/2.bin", "\0world token=x")
        write(self.data / "db/servertest.db", "s3cret\n")
        write(self.data / "Lua/mod.txt", "token = abc\nx = 1\n")
        write(self.data / "Logs/user.txt", "Password: abc\nhello\n")
        make_mod(self.data / "mods/Local", "Local")
        self.addCleanup(self.stop_all)

    def stop_all(self):
        for name in profile.names():
            with contextlib.suppress(cli.Problem, AttributeError):
                control = profile.load(name).control
                if control.is_running():
                    control.kill()

    def run_cli(self, *args, answer=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: answer is not None)), \
                mock.patch("builtins.input", return_value=answer):
            try:
                cli.run(args)
            except SystemExit as error:
                out.write(str(error.code))
        return out.getvalue()

    def add(self, name="old", *more):
        return self.run_cli("servers", "add", name, "--program", str(self.program), "--data", str(self.data), *more)
