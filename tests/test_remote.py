import os
import pty
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import FolderTest, make_mod, write
from pzserver import __version__

ROOT = Path(__file__).resolve().parents[1]
# Like sshd: a login on the other machine, where only its own home folder is known.
SSH = '''#!/bin/sh
[ "$1" = -t ] && shift
[ "$1" = -- ] && shift
host=$1; shift
[ "$host" = down ] && exit 255
[ -n "$NO_TERMINAL" ] && [ -t 0 ] && exec < /dev/null
export HOME="$REMOTE_HOME"; unset XDG_CONFIG_HOME
if [ "$host" = reader ]; then
    SSH_ORIGINAL_COMMAND="$*" exec "$HOME/.local/bin/pz-server" serve --read-only
fi
if [ "$host" = writer ]; then
    SSH_ORIGINAL_COMMAND="$*" exec "$HOME/.local/bin/pz-server" -s zomboid serve
fi
if [ "$host" = middle ]; then
    SSH_ORIGINAL_COMMAND="$*" exec "$HOME/.local/bin/pz-server" -s zomboid serve --no-passwords
fi
if [ "$host" = keeper ]; then
    SSH_ORIGINAL_COMMAND="$*" exec "$HOME/.local/bin/pz-server" serve --allow-backup-download --allow-backup-changes
fi
if [ "$host" = fetcher ]; then
    SSH_ORIGINAL_COMMAND="$*" exec "$HOME/.local/bin/pz-server" serve --read-only --allow-backup-download
fi
# Not a package that this machine really has.
exec sh -c "$(printf %s "$*" | sed "s#/usr/bin/pz-server#$HOME/usr/bin/pz-server#g")"
'''


class RemoteTest(FolderTest):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.built = Path(folder.name) / "pz-server"  # dist/ may be in use
        subprocess.run([sys.executable, ROOT / "build.py", cls.built], check=True, stdout=subprocess.DEVNULL)

    def setUp(self):
        super().setUp()
        self.home, self.there = self.folder / "home", self.folder / "there"
        write(self.folder / "bin/ssh", SSH).chmod(0o755)
        for name in ("main", "reader", "writer", "middle", "keeper", "fetcher", "down"):
            write(self.home / f".config/pz-server/{name}.toml", f'host = "ssh:{name}"\nserver = "zomboid"\n')
        write(self.there / ".config/pz-server/zomboid.toml", f'program = "{self.program}"\ndata = "{self.data}"\n')
        write(self.data / "Logs/big.txt", "".join(f"line {i}\n" for i in range(50)))
        self.environment(HOME=str(self.home), REMOTE_HOME=str(self.there), PZ_ADMIN_PASSWORD="s3cret",
                         PATH=f"{self.folder / 'bin'}:{os.environ['PATH']}")
        for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME"):
            os.environ.pop(name, None)
        self.addCleanup(lambda: subprocess.run(["pkill", "-KILL", "-f", f"cachedir={self.data}"]))

    def tool(self, server, *args, code=0, cwd=None):
        done = subprocess.run([sys.executable, self.built, *(["-s", server] if server else []), *args],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, cwd=cwd or self.folder)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def install(self):
        return self.tool(None, "hosts", "install", "main", "--yes")

    def test_install(self):
        self.assertIn("hosts install main", self.tool("main", "status", code=1))
        self.assertIn("connection to down failed", self.tool("down", "status", code=1))
        self.assertIn("Use --yes", self.tool(None, "hosts", "install", "main", code=1))
        self.assertIn("has no pz-server", self.install())
        self.assertIn(f"has pz-server {__version__}", self.install())
        self.assertIn("zomboid: stopped", self.tool("main", "status"))

    def test_packaged(self):
        self.install()
        package = self.there / "usr/bin/pz-server"
        package.parent.mkdir(parents=True)
        (self.there / ".local/bin/pz-server").rename(package)
        self.assertIn("servers edit main command /usr/bin/pz-server", self.tool("main", "status", code=1))
        out = self.tool(None, "hosts", "install", "main", "--yes", code=1)
        self.assertIn(f"has pz-server {__version__} from a package", out)
        self.assertIn("servers edit main command /usr/bin/pz-server", out)
        self.assertFalse((self.there / ".local/bin/pz-server").exists())
        self.tool(None, "servers", "edit", "main", "command", "/usr/bin/pz-server")
        self.assertIn("zomboid: stopped", self.tool("main", "status"))
        self.assertNotIn("servers edit", self.tool(None, "hosts", "install", "main", "--yes", code=1))

    def test_install_from_a_folder(self):
        """As from a package: there is no single file to copy, so it is made."""
        done = subprocess.run([sys.executable, "-m", "pzserver", "hosts", "install", "main", "--yes"],
                              capture_output=True, text=True, cwd=self.folder,
                              env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertEqual(done.returncode, 0, done.stderr)
        with zipfile.ZipFile(self.there / ".local/bin/pz-server") as archive:
            self.assertIn("MIT License", archive.read("LICENSE").decode())
        self.assertIn("zomboid: stopped", self.tool("main", "status"))

    def test_use(self):
        self.install()
        self.assertIn('MaxPlayers: 32 -> 8', self.tool("main", "config", "set", "MaxPlayers", "8"))
        self.tool("main", "config", "set", "Description", "a 'b' $HOME; \"c\" `id`")
        self.assertEqual(self.tool("main", "config", "get", "Description"), "a 'b' $HOME; \"c\" `id`\n")
        self.assertIn("There is no Nope", self.tool("main", "config", "get", "Nope", code=1))
        self.assertIn("Players can join", self.tool("main", "start"))
        make_mod(self.folder / "My Mod", "Mine")
        make_mod(self.folder / "p/Contents/mods/Two", "Two")
        write(self.folder / "p/.git/x", "")
        out = self.tool("main", "mods", "install", "My Mod", "p", "-r")
        self.assertIn("+ Mine\n+ Two\n", out)
        self.assertTrue(out.endswith("Players can join.\n"))
        self.assertEqual({p.name for p in (self.data / "mods").iterdir()}, {"My Mod", "Two"})
        self.assertIn("mods add 123", self.tool("main", "mods", "install", "123", code=1))
        self.tool("main", "stop")

    def test_files(self):
        self.install()
        out = self.folder / "out"
        out.mkdir()
        self.tool("main", "files", "get", "data/Server/servertest.ini", cwd=out)
        copy = out / "servertest.ini"
        self.assertEqual((copy.read_text().count("<hidden>"), copy.stat().st_mode & 0o777), (1, 0o600))
        self.assertIn("already exists", self.tool("main", "files", "get", "data/Server/servertest.ini", cwd=out, code=1))
        self.tool("main", "files", "get", "data/nope", cwd=out, code=1)
        self.assertEqual([p.name for p in out.iterdir()], ["servertest.ini"])
        self.assertEqual(self.tool("main", "files", "show", "--tail", "1", "data/Logs/big.txt"), "line 49\n")

    def test_files_of_mods(self):
        self.install()
        base = self.data / "mod_storage"
        tape = self.folder / "Home Video \u78c1\u5e26.txt"
        tape.write_bytes(b"tape\0" + os.urandom(3 << 20))
        self.assertIn("(3 MB)", self.tool("writer", "files", "put", str(tape), "data/mod_storage/vhs/"))
        self.assertEqual((base / "vhs" / tape.name).read_bytes(), tape.read_bytes())
        for key in ("main", "middle"):
            self.assertIn("already exists", self.tool(key, "files", "put", str(tape), "data/mod_storage/vhs", code=4))
            self.tool(key, "files", "put", str(tape), "data/mod_storage/vhs", "--replace")
            self.tool(key, "files", "put", str(tape), "data/Server/servertest.ini", "--replace", code=5)
            self.tool(key, "files", "remove", "data/Server/servertest.ini", "--yes", code=5)
        self.assertIn("may only read", self.tool("reader", "files", "put", str(tape), "data/mod_storage/new", code=5))
        self.assertIn("may only read", self.tool("reader", "files", "remove", "data/mod_storage/vhs", "-R", "-y", code=5))
        self.assertIn("connection", self.tool("down", "files", "put", str(tape), "data/mod_storage/new", code=6))
        self.assertIn("connection", self.tool("down", "files", "remove", "data/mod_storage/vhs", "-y", code=6))
        self.assertIn("Cannot read", self.tool("main", "files", "put", "nope", "data/mod_storage/new", code=1))
        # A key never makes the other machine read a file of its own, and a broken transfer leaves nothing.
        secret = write(self.there / "secret.txt", "x")
        for line, code in ((f"x files put {secret} data/mod_storage/new", 5),
                           (f"x files put --sent 9 {'0' * 64} a.txt data/mod_storage/new", 1),
                           (f"x files put --sent x y a.txt data/mod_storage/new", 1)):
            done = subprocess.run(["ssh", "--", "writer", line], capture_output=True, input=b"half")
            self.assertEqual(done.returncode, code, done.stderr)
        self.assertEqual([p.name for p in base.rglob("*")], ["vhs", tape.name])
        out = self.folder / "back.txt"
        self.assertNotIn("Warning", self.tool("main", "files", "get", f"data/mod_storage/vhs/{tape.name}", str(out)))
        self.assertEqual(out.read_bytes(), tape.read_bytes())
        write(base / "settings.txt", "a=1\ntoken=abc\n")
        self.assertIn("not the same", self.tool("main", "files", "get", "data/mod_storage/settings.txt"))
        self.assertIn("Use --yes", self.tool("middle", "files", "remove", "data/mod_storage/settings.txt", code=1))
        self.assertIn("Nothing was changed", self.typed("n", "middle", "files", "remove", "data/mod_storage/settings.txt", code=1))
        self.assertIn("Removed", self.typed("y", "middle", "files", "remove", "data/mod_storage/settings.txt"))
        self.tool("middle", "files", "remove", "--yes", f"data/mod_storage/vhs/{tape.name}")
        self.tool("middle", "files", "remove", "--yes", "-R", "data/mod_storage/vhs")
        self.assertEqual(list(base.iterdir()), [])
        old = self.there / ".local/bin/pz-server"
        old.write_text("#!/bin/sh\nexit 2\n")
        self.assertIn("may be older", self.tool("main", "files", "put", str(tape), "data/mod_storage/", code=2))

    def test_export(self):
        self.install()
        write(self.data / "Saves/Multiplayer/servertest/x.bin", "x")
        self.tool("main", "start")
        out = self.folder / "out"
        out.mkdir()
        self.assertIn("Nothing was exported", self.tool("main", "export", "saves", "-o", str(out), code=1))
        self.assertEqual(list(out.iterdir()), [])
        self.assertIn("Players can join", self.tool("main", "export", "settings", "saves", "-r", "-o", str(out)))
        file, = out.iterdir()
        with tarfile.open(file) as archive:
            names = archive.getnames()
        self.assertIn("zomboid/Saves/Multiplayer/servertest/x.bin", names)
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertIn("Export it first", self.tool(None, "servers", "create", "new", "--from", "main",
                                                   "--program", str(self.program), code=1))
        self.assertIn("Created", self.tool(None, "servers", "create", "new", "--from", str(file),
                                           "--program", str(self.program), "--with-save"))
        self.tool("main", "stop")

    def test_read_only(self):
        self.install()
        before = {p: p.read_bytes() for p in self.data.rglob("*") if p.is_file()}
        self.assertIn("zomboid: stopped", self.tool("reader", "status"))
        self.assertIn("Password = <hidden>", self.tool("reader", "config", "list"))
        self.assertIn("A", self.tool("reader", "mods", "list"))
        self.assertIn("Logs/", self.tool("reader", "files", "list", "data"))
        self.assertIn("line 0\n", self.tool("reader", "files", "get", "data/Logs/big.txt", "-"))
        mod = make_mod(self.folder / "M", "M")
        for args in (("start",), ("stop",), ("restart",), ("send", "quit"), ("config", "set", "PVP", "true"),
                     ("config", "get", "Password", "--show-secrets"), ("mods", "remove", "A"),
                     ("mods", "add", "1", "B"), ("mods", "install", str(mod)), ("mods", "order", "A"),
                     ("export",), ("export", "-o", "-"),
                     ("files", "show", "data/Server/servertest.ini", "--show-secrets"),
                     ("files", "get", "data/Server/servertest.ini", "-", "--show-secrets")):
            with self.subTest(args=args):
                self.assertIn("may only read", self.tool("reader", *args, code=1))
        # What someone could send without pz-server.
        for line in ("", "sh", "pz-server serve --read-only", "pz-server hosts install main --yes", "x; id", "x 'a",
                     "x servers list", "x servers forget zomboid", "x servers delete zomboid --force",
                     f"x -s zomboid files get data/Logs/big.txt {self.folder}/stolen"):
            with self.subTest(line=line):
                done = subprocess.run(["ssh", "--", "reader", line], capture_output=True, text=True)
                self.assertNotIn("uid=", done.stdout)
                self.assertFalse((self.folder / "stolen").exists())
                if "files get" not in line:
                    self.assertNotEqual(done.returncode, 0)
        self.assertEqual(before, {p: p.read_bytes() for p in self.data.rglob("*") if p.is_file()})
        self.assertIn("for this machine", self.tool("main", "servers", "delete", "zomboid", code=1))
        self.assertIn("zomboid: stopped", self.tool("main", "status"))

    def test_restricted_key_that_may_write(self):
        self.install()
        self.assertIn("32 -> 8", self.tool("writer", "config", "set", "MaxPlayers", "8"))
        self.assertIn("Players can join", self.tool("writer", "start"))
        self.assertIn("Players can join", self.tool("writer", "mods", "install", "-r", str(make_mod(self.folder / "M", "M"))))
        self.assertIn("Stopped", self.tool("writer", "stop"))
        out = self.folder / "out"
        out.mkdir()
        self.tool("writer", "export", "-o", str(out))
        self.assertEqual(len(list(out.iterdir())), 1)
        for args in (("config", "get", "Password", "--show-secrets"), ("export", "--with-secrets", "-o", str(out / "x"))):
            self.assertIn("may not see secrets", self.tool("writer", *args, code=1))
        stolen = self.folder / "stolen"
        for line in ("", "sh", "x; id", "x serve", "x hosts install main --yes", "x servers list",
                     "x servers delete zomboid --force", f"x mods install {self.folder}/M", "x -s other status",
                     f"x files get data/Logs/big.txt {stolen}", f"x export -o {stolen}"):
            with self.subTest(line=line):
                done = subprocess.run(["ssh", "--", "writer", line], capture_output=True)
                self.assertNotIn(b"uid=", done.stdout)
                self.assertEqual((done.returncode == 0, stolen.exists()), (str(stolen) in line, False))

    def test_restricted_key_without_passwords(self):
        self.install()
        with self.ini.open("a") as ini:
            ini.write("RCONPassword=pw1\nDiscordToken=\nWebhookAddress=\n")
        write(self.data / "Server/servertest_SandboxVars.lua",
              'SandboxVars = {\n    Zombies = 1,\n    Bot = {\n        ApiKey = "abc",\n    },\n}\n')
        write(self.data / "Saves/Multiplayer/servertest/x.bin", "x")
        self.assertIn("32 -> 8", self.tool("middle", "config", "set", "MaxPlayers", "8"))
        self.assertIn("1 -> 2", self.tool("middle", "sandbox", "set", "Zombies", "2"))
        self.assertIn("may not set", self.tool("middle", "start", code=1))  # there is no admin account yet
        write(self.data / "db/servertest.db", "s3cret\n")
        self.assertIn("Players can join", self.tool("middle", "start"))
        self.assertIn("running\nplayers: 0\n", self.tool("middle", "status"))
        self.assertIn("+ M", self.tool("middle", "mods", "install", "-r", str(make_mod(self.folder / "M", "M"))))
        self.assertIn("- M", self.tool("middle", "mods", "remove", "-r", "M"))
        for args in (("players",), ("save",), ("servermsg", "restart in 5 minutes")):
            self.tool("middle", "send", *args)
        name = self.tool("middle", "backups", "create").split("Backup ")[1].split()[0]
        self.tool("middle", "restart")
        self.tool("middle", "stop")
        self.tool("middle", "export", "-o", str(self.folder / "settings.tar.gz"))
        before = {p: p.read_bytes() for p in self.data.rglob("*") if p.is_file()}
        for args in (("config", "set", "Password", "x"), ("config", "set", "password", "x"),
                     ("config", "set", "RCONPassword", "x", "-r"), ("config", "set", "DiscordToken", "x"),
                     ("config", "set", "WebhookAddress", "x"), ("sandbox", "set", "Bot.ApiKey", "x"),
                     ("config", "set", "MaxPlayers", "8\nPassword=x"),
                     ("config", "get", "Password", "--show-secrets"),
                     ("files", "get", "--show-secrets", "data/Server/servertest.ini", "-"),
                     ("export", "--with-secrets", "-o", str(self.folder / "all")),
                     ("send", 'setpassword "admin" "x"'), ("send", "adduser", "a", "b"), ("send", "setaccesslevel", "a", "admin"),
                     ("send", "changeoption", "Password", "x"), ("send", "/setpassword", "admin", "x"),
                     ("send", "players\nsetpassword admin x"), ("send", "players\rsetpassword admin x"),
                     ("send", " setpassword", "admin", "x"), ("send", "playersx"), ("send", "quit"),
                     ("backups", "get", name, str(self.folder / "all")), ("backups", "restore", name, "--yes"),
                     ("backups", "delete", name, "--yes")):
            with self.subTest(args=args):
                self.tool("middle", *args, code=1)
        for line in ("", "sh", "x serve", "x servers list", "x hosts install main --yes", f"x mods install {self.folder}/M"):
            with self.subTest(line=line):
                self.assertNotEqual(subprocess.run(["ssh", "--", "middle", line], capture_output=True).returncode, 0)
        self.assertEqual(before, {p: p.read_bytes() for p in self.data.rglob("*") if p.is_file()})
        self.assertFalse((self.folder / "all").exists())
        self.assertIn(name, self.tool("middle", "backups", "list"))
        for options in (["--no-passwords", "--allow-backup-download"], ["--no-passwords", "--read-only"],
                        ["--no-passwords", "--allow-backup-changes"]):
            done = subprocess.run([self.there / ".local/bin/pz-server", "serve", *options], capture_output=True,
                                  env={**os.environ, "HOME": str(self.there), "SSH_ORIGINAL_COMMAND": "x status"})
            self.assertNotEqual(done.returncode, 0)

    def test_pending(self):
        self.install()
        write(self.data / "db/servertest.db", "s3cret\n")
        self.tool("main", "start")
        mod = str(make_mod(self.folder / "M", "M"))
        self.assertIn("may only read", self.tool("reader", "config", "set", "MaxPlayers", "9", "-p", code=1))
        self.assertIn("Pending changes: 1", self.tool("middle", "mods", "install", "--pending", mod))
        self.assertIn("may not set", self.tool("middle", "config", "set", "Password", "x", "--pending", code=1))
        self.assertIn("Pending changes: 2", self.tool("writer", "config", "set", "Password", "sesame", "--pending"))
        self.tool("writer", "config", "set", "MaxPlayers", "9", "--pending")
        for key in ("reader", "middle", "main"):
            out = self.tool(key, "pending", "list")
            self.assertIn("mods install M\n", out)
            self.assertNotIn("sesame", out)
        self.assertIn("may only read", self.tool("reader", "pending", "cancel", "--all", code=1))
        self.assertIn("Cancelled", self.tool("middle", "pending", "cancel", "3"))
        self.assertIn("Made the pending change: mods install M", self.tool("middle", "restart"))
        self.assertIn("local        M", self.tool("main", "mods", "list"))
        self.assertIn("MaxPlayers=32", self.ini.read_text())
        self.assertIn("Password=sesame", self.ini.read_text())
        self.tool("main", "stop")
        self.tool("middle", "config", "set", "MaxPlayers", "9", "--pending")
        two = str(make_mod(self.folder / "Two", "Two"))
        for key in ("middle", "writer", "main"):
            for args in (("config", "set", "PVP", "true"), ("mods", "install", two)):
                out = self.tool(key, *args, code=3)
                self.assertIn("  1  config set MaxPlayers 9\n", out)
                self.assertIn("Use --apply-pending", out)
        self.assertIn("PVP=false", self.ini.read_text())
        self.assertIn("Nothing was changed. To drop", self.typed("n", "middle", "config", "set", "PVP", "true", code=1))
        self.assertIn("PVP=false", self.ini.read_text())
        self.assertIn("PVP: false -> true", self.typed("y", "middle", "config", "set", "PVP", "true"))
        self.assertIn("MaxPlayers=9", self.ini.read_text())
        self.tool("middle", "config", "set", "MaxPlayers", "10", "--pending")
        self.assertIn("Copied Two", self.typed("y", "middle", "mods", "install", two))
        self.tool("middle", "config", "set", "MaxPlayers", "11", "--pending")
        self.assertIn("Copied Two", self.tool("middle", "mods", "install", two, "--apply-pending"))
        self.assertIn("MaxPlayers=11", self.ini.read_text())
        self.tool("middle", "start")
        self.tool("middle", "config", "set", "MaxPlayers", "12", "--pending")
        self.assertIn("may only read", self.tool("reader", "stop", "--apply-pending", code=1))
        self.assertIn("Made the pending", self.tool("middle", "stop", "--apply-pending"))
        self.assertIn("MaxPlayers=12", self.ini.read_text())

    def test_restart_when_empty(self):
        self.install()
        write(self.data / "db/servertest.db", "s3cret\n")
        write(self.data / "players", "1")
        self.tool("main", "start")
        self.assertIn("may only read", self.tool("reader", "restart", "--when-empty", code=1))
        self.assertIn("may not use --waiter", self.tool("middle", "restart", "--waiter", "x", code=1))
        self.assertIn("waits for an empty", self.tool("middle", "restart", "--when-empty", "--empty-for", "1s", "--backup"))
        self.tool("middle", "config", "set", "MaxPlayers", "9", "--pending")
        self.assertIn("waits for an empty", self.tool("reader", "status"))
        self.assertIn("may only read", self.tool("reader", "restart", "--cancel", code=1))
        self.assertIn("Cancelled", self.tool("middle", "restart", "--cancel"))
        self.tool("middle", "restart", "--when-empty", "--empty-for", "1s", "--backup")
        write(self.data / "players", "0")
        for _ in range(100):
            if "ended at" in (out := self.tool("reader", "status", "--full")):
                break
        self.assertIn("Made the pending change: config set MaxPlayers 9", out)
        self.assertIn("Players can join.", out)

    def typed(self, answer, server, *args, code=0):
        """Like tool(), in a terminal. As with a restricted key, the other machine has none."""
        main, end = pty.openpty()
        with open(main, "wb", buffering=0) as keys, open(end, "rb") as terminal:
            keys.write(f"{answer}\n".encode())
            done = subprocess.run([sys.executable, self.built, "-s", server, *args], stdin=terminal,
                                  capture_output=True, text=True, env={**os.environ, "NO_TERMINAL": "1"})
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def test_backups(self):
        self.install()
        world = write(self.data / "Saves/Multiplayer/servertest/x.bin", "old")
        out = self.folder / "out"
        out.mkdir()
        self.assertIn("may only read", self.tool("reader", "backups", "create", code=1))
        self.assertIn("may only read", self.tool("fetcher", "backups", "create", code=1))
        name = self.tool("writer", "backups", "create").split()[1]
        for key in ("reader", "writer", "keeper", "fetcher"):
            self.assertIn(name, self.tool(key, "backups", "list"))
        for key in ("reader", "writer"):
            self.assertIn("may not download", self.tool(key, "backups", "get", name, str(out), code=1))
            self.assertIn("may not restore or delete", self.tool(key, "backups", "restore", name, "--yes", code=1))
            self.assertIn("may not restore or delete", self.tool(key, "backups", "delete", name, "--yes", code=1))
        self.assertIn("may not restore or delete", self.tool("fetcher", "backups", "delete", name, "--yes", code=1))
        self.assertEqual(list(out.iterdir()), [])
        for number, key in enumerate(("fetcher", "keeper", "main")):
            target = out / f"{number}.tar.gz"
            self.tool(key, "backups", "get", name, str(target))
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            with tarfile.open(target) as archive:
                self.assertIn("servertest/Saves/Multiplayer/servertest/x.bin", archive.getnames())
        stolen = self.folder / "stolen"
        subprocess.run(["ssh", "--", "keeper", f"x backups get {name} {stolen}"], stdout=subprocess.DEVNULL)
        self.assertFalse(stolen.exists())
        self.assertIn("no backup nope", self.tool("main", "backups", "get", "nope", str(out / "n"), code=1))
        self.assertFalse((out / "n").exists())
        world.write_text("new")
        self.assertIn("Use --yes", self.tool("main", "backups", "restore", name, code=1))
        self.assertIn(f"Restored {name}", self.tool("keeper", "backups", "restore", name, "--yes"))
        self.assertEqual(world.read_text(), "old")
        self.assertIn("Deleted", self.tool("keeper", "backups", "delete", name, "--yes"))
        self.assertNotIn(f"{name} ", self.tool("main", "backups", "list"))

    def test_follow_ends_with_the_connection(self):
        write(self.data / "pz-server/server.log", "one\n")
        environment = {**os.environ, "HOME": str(self.there)}
        child = subprocess.Popen([sys.executable, self.built, "log", "-f"], env=environment,
                                 stdout=subprocess.PIPE)
        self.addCleanup(child.kill)
        self.assertEqual(child.stdout.readline(), b"one\n")
        with open(self.data / "pz-server/server.log", "a") as log:
            log.write("two\n")
        self.assertEqual(child.stdout.readline(), b"two\n")
        child.stdout.close()
        self.assertEqual(child.wait(5), 0)

    def test_read_only_one_server(self):
        self.install()
        environment = {**os.environ, "HOME": str(self.there), "SSH_ORIGINAL_COMMAND": "x -s zomboid status"}
        for server, code in (("zomboid", 0), ("other", 1)):
            done = subprocess.run([self.there / ".local/bin/pz-server", "-s", server, "serve", "--read-only"],
                                  env=environment, capture_output=True)
            self.assertEqual(done.returncode, code)


if __name__ == "__main__":
    unittest.main()
