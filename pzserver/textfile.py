"""Reading and replacing settings files without losing anything in them."""
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .errors import Problem

BACKUP_SUFFIX = ".bak-pz-server"
RANGE = re.compile(r"Min: (-?[\d.]+) Max: (-?[\d.]+)")


def read_text(path):
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise Problem(f"No such file: {path}") from None
    except UnicodeDecodeError:
        raise Problem(f"Not UTF-8: {path}") from None
    except OSError as error:
        raise Problem(f"Cannot read {path}: {error.strerror}") from None


def _put(data, target, like):
    """Writes next to the target, then swaps. The files hold passwords, so nobody else can read them in between."""
    handle, temp = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if like.exists():
            shutil.copymode(like, temp)
            owner = like.stat()
            if owner.st_uid != os.geteuid():
                # The server could no longer read its own file if it changed hands.
                os.chown(temp, owner.st_uid, owner.st_gid)
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def check_writable(path):
    """Finds out early whether write_text() would fail."""
    path = path.resolve()
    if path.exists() and os.geteuid() not in (0, path.stat().st_uid):
        raise Problem(f"{path} belongs to another user. Run this as the user that runs the server.")
    if path.parent.exists() and not os.access(path.parent, os.W_OK):
        raise Problem(f"You may not write to {path.parent}.")


def write_text(path, text, backup=True):
    """Replaces the file in one step, keeping its permissions. Returns the path of the backup, if one was made."""
    path = path.resolve()
    copy = path.with_name(path.name + BACKUP_SUFFIX)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        backup = backup and path.exists()
        if backup:
            _put(path.read_bytes(), copy, path)
        _put(text.encode("utf-8"), path, path)
    except OSError as error:
        raise Problem(f"Cannot write {path}: {error.strerror}") from None
    return copy if backup else None


@contextmanager
def copy_for_backup(*paths):
    """Several changes in here leave the files as they were before the first one as the backups."""
    old = {path: path.read_bytes() for path in (path.resolve() for path in paths) if path.exists()}
    try:
        yield
    finally:
        for path, data in old.items():
            if path.exists() and path.read_bytes() != data:
                _put(data, path.with_name(path.name + BACKUP_SUFFIX), path)


def line_end(text):
    return "\r\n" if "\r\n" in text else "\n"


def check_range(name, value, about):
    """Refuses a number outside the range that the game's own comment gives."""
    limits = RANGE.search(about)
    if not limits:
        return
    try:
        number = float(value)
        low, high = map(float, limits.groups())
    except ValueError:
        raise Problem(f"{name} has to be a number from {limits[1]} to {limits[2]}.") from None
    if not low <= number <= high:
        raise Problem(f"{name} has to be from {limits[1]} to {limits[2]}.")
    if "." not in limits[0] and not number.is_integer():
        raise Problem(f"{name} has to be a whole number.")
