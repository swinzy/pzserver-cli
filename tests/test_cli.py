import argparse
import contextlib
import io
import socket
import struct
import threading
from unittest import mock

from helpers import FolderTest, make_mod, write
from pzserver import cli, profile


class CliTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.environment(XDG_CONFIG_HOME=str(self.folder / "config"), PZ_ADMIN_PASSWORD="s3cret")
        self.profile("")
        write(self.data / "Server/servertest_SandboxVars.lua",
              "SandboxVars = {\n    -- 1 = High\n    -- 2 = Low\n    Zombies = 1,\n}\n")
        self.addCleanup(self.stop)

    def profile(self, more, name="test"):
        write(self.folder / f"config/pz-server/{name}.toml",
              f'program = "{self.program}"\ndata = "{self.data}"\n{more}')

    def stop(self):
        self.profile("")
        control = profile.load("test").control
        if control.is_running():
            control.kill()

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                cli.run(args)
            except SystemExit as error:
                out.write(str(error.code))
        return out.getvalue()

    def test_settings(self):
        self.assertIn("Password = <hidden>", self.run_cli("config", "list"))
        self.assertNotIn("hunter2", self.run_cli("config", "list") + self.run_cli("config", "get", "Password"))
        self.assertEqual(self.run_cli("config", "get", "Password", "--show-secrets"), "hunter2\n")
        self.assertIn("MaxPlayers: 32 -> 8", self.run_cli("config", "set", "MaxPlayers", "8"))
        self.assertNotIn("new-one", self.run_cli("config", "set", "Password", "new-one"))
        self.assertIn("Zombies = 1  (High)", self.run_cli("sandbox", "list", "zom"))
        self.assertIn("1 -> 2", self.run_cli("sandbox", "set", "Zombies", "2"))
        self.assertIn("one of these: 1 (High), 2 (Low)", self.run_cli("sandbox", "set", "Zombies", "3"))

    def test_help(self):
        def check(parser):
            self.assertIn("usage: ", parser.format_help())
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for name, command in action.choices.items():
                        with self.subTest(command=command.prog):
                            check(command)
        check(cli.parser())

    def test_restart(self):
        self.assertIn("Players can join", self.run_cli("start"))
        self.assertIn("running", self.run_cli("status"))
        self.assertIn("Stop it first", self.run_cli("config", "set", "PVP", "true"))
        self.assertIn("true or false", self.run_cli("config", "set", "-r", "PVP", "x"))
        self.assertNotIn("Stopping", self.run_cli("config", "set", "-r", "PVP", "false"))
        out = self.run_cli("config", "set", "-r", "PVP", "true")
        self.assertLess(out.index("Stopped."), out.index("PVP: false -> true"))
        self.assertTrue(out.endswith("Players can join.\n"), out)
        self.run_cli("send", "hello")
        self.assertIn("Stopped.", self.run_cli("stop"))
        self.assertIn("command hello", self.run_cli("log", "-n", "2"))

    def test_server_starts_again_after_a_failed_change(self):
        self.run_cli("start")
        with mock.patch("pzserver.ini.write_text", side_effect=cli.Problem("disk full")):
            out = self.run_cli("config", "set", "-r", "PVP", "true")
        self.assertIn("disk full", out)
        self.assertIn("running", self.run_cli("status"))

    def test_mods(self):
        source = make_mod(self.folder / "Mine", "MyMod", "Gone")
        out = self.run_cli("mods", "install", str(source))
        self.assertIn("+ MyMod", out)
        self.assertIn("MyMod requires Gone", out)
        self.assertIn("local        MyMod", self.run_cli("mods", "list"))
        self.assertTrue(self.run_cli("mods", "order", "MyMod").startswith("MyMod\nA\nB C\n"))
        self.assertIn("Nothing to change", self.run_cli("mods", "order", "MyMod"))
        self.assertIn("- MyMod", self.run_cli("mods", "disable", "MyMod"))
        self.assertIn("Nothing to change", self.run_cli("mods", "disable", "MyMod"))
        self.assertIn("MyMod (not enabled)", self.run_cli("mods", "list"))
        self.assertIn("+ MyMod", self.run_cli("mods", "enable", "MyMod"))
        self.assertIn("Deleted", self.run_cli("mods", "remove", "MyMod"))
        self.assertFalse((self.data / "mods/Mine").exists())
        self.assertTrue(source.exists())

    def test_add_and_install(self):
        one, two = make_mod(self.folder / "x/One", "One"), make_mod(self.folder / "x/Two", "Two")
        self.assertIn("mods install FOLDER", self.run_cli("mods", "add", str(one)))
        self.assertIn("mods add 1234567890", self.run_cli("mods", "install", "1234567890"))
        self.assertIn("No mods in", self.run_cli("mods", "install", str(one), str(self.data)))
        self.assertIn("same ID", self.run_cli("mods", "install", str(one), str(one)))
        self.assertFalse((self.data / "mods").exists())
        self.assertIn("+ One\n+ Two\n", self.run_cli("mods", "install", str(one), str(two)))
        self.assertIn("+ N\n+ 444\n", self.run_cli("mods", "add", "444", "N"))

    def test_profiles(self):
        for more, message in (("oops = 1", "unknown key"), ('port = "1"', "wrong type"), ('run = "docker"', "run has"),
                              ('run = "systemd"', "unit is missing"), ('unit = "x"', "not used"), ("a", "Cannot read")):
            self.profile(more)
            with self.subTest(more=more):
                self.assertIn(message, self.run_cli("status"))
        self.profile("")
        self.profile("", "second")
        self.assertIn("Choose a server with -s: second, test", self.run_cli("status"))
        self.assertIn("test: stopped", self.run_cli("-s", "test", "status"))

    def test_systemd_and_rcon(self):
        with socket.create_server(("127.0.0.1", 0)) as listener:
            with self.ini.open("a") as ini:
                ini.write(f"RCONPassword=pw\nRCONPort={listener.getsockname()[1]}\n")
            self.profile('run = "systemd"\nunit = "x.service"\n')
            received = []

            def packet(number, kind, body):
                return struct.pack("<iii", len(body) + 10, number, kind) + body + b"\0\0"

            def serve():
                connection, _ = listener.accept()
                with connection:
                    received.append(connection.recv(4096))
                    connection.sendall(packet(1, 0, b"") + packet(1, 2, b""))
                    received.append(connection.recv(4096))
                    connection.sendall(packet(2, 0, "é Password=abc".encode()))

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            done = mock.Mock(returncode=0, stdout="LoadState=loaded\nActiveState=active\n", stderr="")
            with mock.patch("pzserver.systemd.subprocess.run", return_value=done) as run:
                self.assertEqual(self.run_cli("send", "show", "it"), "é Password=<hidden>\n")
                self.assertIn("already running", self.run_cli("start"))
                self.assertIn("still active", self.run_cli("stop"))
                self.assertIn(["systemctl", "--user", "stop", "x.service"], [call.args[0] for call in run.mock_calls])
            thread.join(5)
        self.assertIn(b"pw", received[0])
        self.assertIn(b"show it", received[1])
