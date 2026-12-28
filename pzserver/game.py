"""A server's own view of a shared game server, so that each server has its own Workshop downloads.

Two servers that download the same Workshop items into one folder at the same time disturb each other. The game wants
its files to be really inside its folder, so symbolic links do not work; hard links do, and take no space.
"""
import os
import shutil
from pathlib import Path

DOWNLOADS = "steamapps"


def link_game(program, target):
    """Makes the target match the program folder, except for the downloads. Returns the bytes that had to be copied."""
    program, target = Path(program), Path(target)
    (target / DOWNLOADS).mkdir(parents=True, exist_ok=True)
    return _match(program, target, skip=(DOWNLOADS,))


def _match(source, target, skip=()):
    copied = 0
    here = {entry.name: entry for entry in os.scandir(target) if entry.name not in skip}
    for entry in os.scandir(source):
        if entry.name in skip:
            continue
        old, new = here.pop(entry.name, None), target / entry.name
        if entry.is_dir(follow_symlinks=False):
            if old and not old.is_dir(follow_symlinks=False):
                os.unlink(new)
                old = None
            if not old:
                new.mkdir()
            copied += _match(entry.path, new)
        elif not old or not _is_same(entry, old):
            if old:
                _delete(old)
            copied += _put(entry, new)
    for old in here.values():  # an update of the game removed them
        _delete(old)
    return copied


def _is_same(one, two):
    a, b = one.stat(follow_symlinks=False), two.stat(follow_symlinks=False)
    return os.path.samestat(a, b) or \
        (a.st_mode, a.st_size, a.st_mtime_ns) == (b.st_mode, b.st_size, b.st_mtime_ns)


def _delete(entry):
    if entry.is_dir(follow_symlinks=False):
        shutil.rmtree(entry.path)
    else:
        os.unlink(entry.path)


def _put(entry, new):
    try:
        os.link(entry.path, new, follow_symlinks=False)
        return 0
    except OSError:
        # Another disk, or files of another user.
        shutil.copy2(entry.path, new, follow_symlinks=False)
        return entry.stat(follow_symlinks=False).st_size
