"""Reading the files of a server, without its secrets."""
import fnmatch
import os
import stat
from pathlib import Path

from .errors import Problem
from .secret import redact

HIDDEN_FILES = (".env", ".env.*", "*.env", "*.db", "*.db-*", "*.sqlite", "*.sqlite3", "*.key", "*.pem", "*.p12",
                "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*", "*.pass", "*.secret", "*.secrets",
                # Copies of a database, and archives: the game's own backups hold the accounts and all settings.
                "*.db.*", "*.db_*", "*.db~", "*.sqlite.*", "*.sqlite3.*",
                "*.zip", "*.7z", "*.rar", "*.tar", "*.tar.*", "*.tgz", "*.gz", "*.bz2", "*.xz", "*.zst")
SNIFF_BYTES = 8192


class ServerFiles:
    """Paths start with data/ or program/."""

    def __init__(self, server):
        self._roots = {"data": server.data.resolve(), "program": server.program.resolve()}
        self._private = (server.db_path.parent.resolve(), (server.data / "backups").resolve())

    def _is_hidden(self, path):
        parts = [part for root in self._roots.values() if path.is_relative_to(root)
                 for part in path.relative_to(root).parts]
        return any(path.is_relative_to(folder) for folder in self._private) or any(
            fnmatch.fnmatchcase(part.lower(), pattern) for part in parts for pattern in HIDDEN_FILES)

    def _resolve(self, text):
        root, _, rest = text.strip("/").partition("/")
        if root not in self._roots:
            raise Problem(f"A path starts with data/ or program/: {text}")
        try:
            path = (self._roots[root] / rest).resolve()
        except (OSError, RuntimeError, ValueError):
            raise Problem(f"No such file: {text}") from None
        # A link may lead outside.
        if not any(path.is_relative_to(folder) for folder in self._roots.values()) or self._is_hidden(path) \
                or not path.exists():
            raise Problem(f"No such file, or it is not shown: {text}")
        return path

    def list(self, text="", recursive=False):
        """[(path, "file", "folder" or "link", size, time)]"""
        if not text.strip("/"):
            return [entry for root in self._roots
                    for entry in ([(root, "folder", 0, self._roots[root].stat().st_mtime)]
                                  if self._roots[root].exists() else [])
                    + (self.list(root, True) if recursive else [])]
        folder, result = self._resolve(text), []
        if not folder.is_dir():
            raise Problem(f"Not a folder: {text}")
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError as error:
            raise Problem(f"Cannot read {text}: {error.strerror}") from None
        for entry in entries:
            if self._is_hidden(folder / entry.name):
                continue
            try:
                status = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            name = f"{text.strip('/')}/{entry.name}"
            kind = "link" if entry.is_symlink() else "folder" if entry.is_dir() else "file"
            result.append((name, kind, status.st_size, status.st_mtime))
            if recursive and kind == "folder":
                try:
                    result += self.list(name, True)
                except Problem:
                    pass  # not readable, or gone in the meantime
        return result

    def open(self, text):
        """(binary file, whether it is text)"""
        path = self._resolve(text)
        try:
            # O_NONBLOCK: a console is a pipe, and opening it would wait.
            handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as error:
            raise Problem(f"Cannot read {text}: {error.strerror}") from None
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            os.close(handle)
            raise Problem(f"Not a file: {text}")
        file = os.fdopen(handle, "rb")
        return file, looks_like_text(file)


def looks_like_text(file):
    """Leaves the file at its start."""
    file.seek(0)
    is_text = b"\0" not in file.read(SNIFF_BYTES)
    file.seek(0)
    return is_text


def clean_lines(file):
    """The lines of a text file with its secrets hidden, as bytes."""
    for line in file:
        # Bytes that are not UTF-8 come out as they were.
        yield redact(line.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")


def copy(file, is_text, out, show_secrets=False):
    if is_text and not show_secrets:
        out.writelines(clean_lines(file))
    else:
        while chunk := file.read(1 << 20):
            out.write(chunk)


def save_as(target, write):
    """Calls write(file) for a new file that only the owner can read; removes it again if that fails."""
    target = Path(target)
    try:
        handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise Problem(f"{target} already exists.") from None
    except OSError as error:
        raise Problem(f"Cannot write {target}: {error.strerror}") from None
    try:
        with os.fdopen(handle, "wb") as out:
            write(out)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
