"""Reading the files of a server without its secrets, and changing those that mods keep."""
import fnmatch
import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path

from .errors import AlreadyExists, NotAllowed, Problem
from .secret import redact

HIDDEN_FILES = (".env", ".env.*", "*.env", "*.db", "*.db-*", "*.sqlite", "*.sqlite3", "*.key", "*.pem", "*.p12",
                "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*", "*.pass", "*.secret", "*.secrets",
                # Copies of a database, and archives: the game's own backups hold the accounts and all settings.
                "*.db.*", "*.db_*", "*.db~", "*.sqlite.*", "*.sqlite3.*",
                "*.zip", "*.7z", "*.rar", "*.tar", "*.tar.*", "*.tgz", "*.gz", "*.bz2", "*.xz", "*.zst")
SNIFF_BYTES = 8192
CHUNK_BYTES = 1 << 20
MOD_DATA = "data/mod_storage"  # the only place where files may be put and removed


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

    def _in_mod_data(self, text):
        """The path of something below mod_storage that may be changed; it does not have to exist."""
        base, path = self._roots["data"] / "mod_storage", None
        if text.startswith(f"{MOD_DATA}/") and text.isprintable():
            path = self._roots["data"] / text.removeprefix("data/")
            try:
                folder = path.parent.resolve()  # neither ".." nor a link may lead outside
            except (OSError, RuntimeError):
                folder = None
            # The name itself may be a link: then the link is replaced or removed, not what it leads to.
            path = folder / path.name if folder and folder.is_relative_to(base) else None
        if path is None or path == base or text.rstrip("/").endswith("/.."):
            raise NotAllowed(f"Files can only be put into {MOD_DATA}/ and removed from there: {text}")
        return path

    def put(self, source, text, name, size, sha256, replace=False):
        """Writes the binary file source into mod_storage, in one step. Returns its path there.

        text: the new file, or its folder; then it is called name. size, sha256: what has to arrive.
        """
        if text.rstrip("/") == MOD_DATA:
            text = MOD_DATA + "/"
        if text.endswith("/") or (text != MOD_DATA + "/" and os.path.isdir(self._in_mod_data(text))):
            if "/" in name or name in ("", ".", ".."):
                raise NotAllowed(f"Not a name for a file: {name!r}")
            text = f"{text.rstrip('/')}/{name}"
        target = self._in_mod_data(text)
        if os.path.isdir(target) and not target.is_symlink():
            raise Problem(f"There is a folder with this name: {text}")
        exists = AlreadyExists(f"{text} already exists. To replace it, use --replace.")
        if os.path.lexists(target) and not replace:
            raise exists
        made, temp = [], None
        try:
            for folder in reversed([target.parent, *target.parent.parents]):
                if not folder.exists():
                    folder.mkdir()
                    made.append(folder)
                    _share(folder, folder.parent, 0o777)
            if shutil.disk_usage(target.parent).free < size:
                raise Problem(f"Not enough space on the disk for {text}.")
            handle, temp = tempfile.mkstemp(prefix=".pz-server-", suffix=".part", dir=target.parent)
            with os.fdopen(handle, "wb") as out:
                _receive(source, out, size, sha256)
            _share(temp, target if target.is_file() and not target.is_symlink() else target.parent, 0o666)
            if replace:
                os.replace(temp, target)
            else:
                os.link(temp, target)  # unlike a rename, this fails if the name was taken in the meantime
                os.unlink(temp)
        except BaseException as error:
            if temp:
                Path(temp).unlink(missing_ok=True)
            for folder in reversed(made):
                try:
                    folder.rmdir()
                except OSError:
                    break
            if isinstance(error, FileExistsError):
                raise exists from None
            if isinstance(error, OSError):
                raise Problem(f"Cannot write {text}: {error.strerror}") from None
            raise
        return text

    def check_remove(self, *texts, recursive=False):
        """Raises Problem if remove() would not do it."""
        for text in texts:
            path = self._in_mod_data(text)
            if not os.path.lexists(path):
                raise Problem(f"No such file: {text}")
            if path.is_dir() and not path.is_symlink() and not recursive:
                raise Problem(f"{text} is a folder. To remove it with everything in it, use --recursive.")

    def remove(self, *texts, recursive=False):
        """Deletes files in mod_storage for good; with recursive also folders. Nothing if one of them cannot be."""
        self.check_remove(*texts, recursive=recursive)
        for text in texts:
            path = self._in_mod_data(text)
            try:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)  # named twice, or in a folder that is gone by now
            except OSError as error:
                raise Problem(f"Cannot remove {text}: {error.strerror}") from None


def _share(path, like, mask):
    """Whoever can read "like" can also read the new path: the game may run as another user than this program."""
    status = os.stat(like)
    os.chmod(path, stat.S_IMODE(status.st_mode) & mask | 0o600)
    if status.st_uid != os.geteuid() and os.geteuid() == 0:
        os.chown(path, status.st_uid, status.st_gid)


def _receive(source, out, size, sha256):
    left, digest = size, hashlib.sha256()
    while left >= 0 and (chunk := source.read(CHUNK_BYTES)):
        left -= len(chunk)
        digest.update(chunk)
        out.write(chunk)
    if left or digest.hexdigest() != sha256:
        raise Problem("The file did not arrive completely. Nothing was changed.")
    out.flush()
    os.fsync(out.fileno())


def measure(file):
    """(size, sha256) of an open binary file, which is at its start afterwards."""
    size, digest = 0, hashlib.sha256()
    while chunk := file.read(CHUNK_BYTES):
        size += len(chunk)
        digest.update(chunk)
    file.seek(0)
    return size, digest.hexdigest()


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
    """Returns whether something was hidden, so that the copy differs."""
    hidden = False
    if is_text and not show_secrets:
        for line in file:
            clean = redact(line.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")
            hidden = hidden or clean != line
            out.write(clean)
    else:
        shutil.copyfileobj(file, out, CHUNK_BYTES)
    return hidden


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
