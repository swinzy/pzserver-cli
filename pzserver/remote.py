"""A server on another machine: the same pz-server there does the work, over SSH."""
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from . import __version__
from .errors import ConnectionFailed, Problem
from .single import write_single_file

COMMAND = "~/.local/bin/pz-server"
PACKAGED = "/usr/bin/pz-server"  # from a package, such as an RPM
CONNECTION_FAILED, NOT_FOUND = 255, 127


class Remote:
    def __init__(self, title, host, server=None, command=COMMAND):
        kind, _, address = host.partition(":")
        if kind != "ssh" or not address or address.startswith("-") or re.search(r"\s", address):
            raise Problem('host has to look like "ssh:myserver"')
        if not re.fullmatch(r"[\w./~-]+", command):
            raise Problem("command has to be a plain path")
        self.title, self.address, self.server, self.command = title, address, server, command

    def _ssh(self, line, terminal=False, **options):
        try:
            return subprocess.run(["ssh", *(["-t"] if terminal else []), "--", self.address, line], **options)
        except OSError as error:
            raise Problem(f"Cannot run ssh: {error.strerror}") from None

    def _check(self, code):
        if code == CONNECTION_FAILED:
            raise ConnectionFailed(f"The SSH connection to {self.address} failed.")
        if code == NOT_FOUND:
            raise Problem(f"{self.command} is not on {self.address}. Copy it there with: "
                          f"pz-server hosts install {self.title}. If it is installed there from a package, use: "
                          f"pz-server servers edit {self.title} command {PACKAGED}")

    def run(self, argv, terminal=False, **options):
        """Runs pz-server there with these arguments. Returns its exit code."""
        server = ["-s", self.server] if self.server else []
        code = self._ssh(f"{self.command} {shlex.join([*server, *argv])}", terminal, **options).returncode
        self._check(code)
        return code

    def send_mods(self, mods, argv):
        """Runs pz-server there with these mods packed into its input."""
        with tempfile.TemporaryFile() as pack:
            with tarfile.open(fileobj=pack, mode="w:gz", dereference=True) as archive:
                for number, mod in enumerate(mods):
                    archive.add(mod.folder, f"{number}/{mod.folder.resolve().name}")
            pack.seek(0)
            return self.run(argv, stdin=pack)

    def look(self):
        """(Python version, version of pz-server or None, version of the packaged one or None) of the other machine."""
        done = self._ssh("python3 -c 'import sys; print(\"%d.%d\" % sys.version_info[:2])'; "
                         f"echo \"own $({self.command} --version 2>/dev/null)\"; "
                         f"echo \"packaged $({PACKAGED} --version 2>/dev/null)\"",
                         stdout=subprocess.PIPE, text=True)
        self._check(done.returncode)
        python = re.match(r"(\d+\.\d+)\n", done.stdout)
        if not python:
            raise Problem(f"There is no python3 on {self.address}.")
        found = dict(re.findall(r"^(own|packaged) pz-server (\S+)$", done.stdout, re.MULTILINE))
        return python[1], found.get("own"), found.get("packaged")

    def install(self):
        folder = os.path.dirname(self.command) or "."
        new = f"{self.command}.new"
        with tempfile.TemporaryFile() as file:
            write_single_file(file)
            file.seek(0)
            done = self._ssh(f"umask 022 && mkdir -p {folder} && cat > {new} && chmod 755 {new} && "
                             f"mv {new} {self.command} && {self.command} --version",
                             stdin=file, stdout=subprocess.PIPE, text=True)
        self._check(done.returncode)
        if done.returncode or done.stdout.strip() != f"pz-server {__version__}":
            raise Problem(f"The copy on {self.address} does not work. {done.stdout.strip()}".strip())


def unpack_mods(folder):
    """Puts the mods from this program's input into the folder. Returns their folders."""
    try:
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz") as archive:
            archive.extractall(folder, filter="data")
    except (tarfile.TarError, OSError, EOFError) as error:
        raise Problem(f"The mods did not arrive: {error}") from None
    return sorted(Path(folder).glob("*/*"))
