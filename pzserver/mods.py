"""Mods: reading mod.info, and the lists in the ini (Mods= and WorkshopItems=)."""
import json
import re
import shutil
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .errors import Problem

DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
TEMP_PREFIX = ".pz-server-"


@dataclass(frozen=True)
class Mod:
    id: str
    name: str
    folder: Path
    info_path: Path
    requires: tuple = ()
    # Build 42 does not read a mod.info in the mod's own folder.
    build41_only: bool = False


@dataclass(frozen=True)
class ModList:
    """The enabled Mod IDs in load order, and the Workshop items that the server downloads."""
    mods: tuple = ()
    items: tuple = ()


def _version(name):
    """As the game reads it: the first two numbers count."""
    parts = name.split(".")
    return tuple(int(part) for part in (parts + ["0"])[:2]) if all(p.isdecimal() for p in parts) else None


def _info_paths(folder, game_version):
    limit = _version(game_version) if game_version else None
    if game_version and not limit:
        raise Problem(f"Not a game version: {game_version}")
    versions = [(_version(path.name), path) for path in folder.iterdir() if path.is_dir()]
    versions = [(v, path) for v, path in versions if v and v >= (42, 0) and (limit is None or v <= limit)]
    # The game looks only into the newest version folder that fits, then into common.
    newest = [max(versions)[1]] if versions else []
    return [path / "mod.info" for path in (*newest, folder / "common")]


def _read_info(path):
    values = {}
    for line in path.read_text("utf-8", errors="replace").splitlines():
        key, equals, value = line.partition("=")
        if equals and value.strip():
            values[key.strip()] = value.strip()
    return values


def _names(value):
    return tuple(name for name in (part.strip().lstrip("\\") for part in re.split("[,;]", value)) if name)


def read_mod(folder, game_version=None):
    """The mod in this folder (the one that holds 42/ and common/), or None if it is not a mod.

    game_version: ignore version folders that are newer, as the game does.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return None
    try:
        found = next((path for path in _info_paths(folder, game_version) if path.is_file()), None)
        path = found or folder / "mod.info"
        if not path.is_file():
            return None
        info = _read_info(path)
    except OSError as error:
        raise Problem(f"Cannot read the mod in {folder}: {error.strerror}") from None
    if "id" not in info:
        return None
    return Mod(info["id"], info.get("name", info["id"]), folder, path, _names(info.get("require", "")), not found)


def _mods_in(folder, game_version):
    if not folder.is_dir():
        return []
    mods = [read_mod(path, game_version) for path in sorted(folder.iterdir())
            if path.is_dir() and not path.name.startswith(".")]
    return [mod for mod in mods if mod]


def find_mods(folder, game_version=None):
    """The mods in a project (with Contents/mods), in a single mod's folder, or in a folder of mods."""
    folder = Path(folder)
    if (folder / "Contents" / "mods").is_dir():
        return _mods_in(folder / "Contents" / "mods", game_version)
    mod = read_mod(folder, game_version)
    return [mod] if mod else _mods_in(folder, game_version)


def copy_mod(mod, target):
    """Copies first and swaps afterwards, so that a failed copy leaves the old one in place."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.samefile(mod.folder):
        raise Problem(f"The mod is already in {target}.")
    temp = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=target.parent))
    try:
        shutil.copytree(mod.folder, temp / "new")
        if target.exists():
            target.rename(temp / "old")
        try:
            (temp / "new").rename(target)
        except OSError:
            if (temp / "old").exists():
                (temp / "old").rename(target)
            raise
    except (OSError, shutil.Error) as error:
        raise Problem(f"Cannot copy {mod.folder}: {error}") from None
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def published_ids(item):
    """The Mod IDs in the description of a Workshop item. Steam does not answer for unlisted items."""
    query = urllib.parse.urlencode({"itemcount": 1, "publishedfileids[0]": item}).encode()
    try:
        with urllib.request.urlopen(DETAILS_URL, query, timeout=20) as reply:
            details = json.load(reply)["response"]["publishedfiledetails"][0]
    except (OSError, ValueError, KeyError, IndexError) as error:
        raise Problem(f"Cannot ask Steam about item {item} ({error}). Give the Mod ID as well.") from None
    if details.get("result") != 1:
        raise Problem(f"Steam does not show item {item}: it is not public, or it does not exist. "
                      "Give the Mod ID as well.")
    found = re.findall(r"^\s*Mod ID:\s*(.+?)\s*$", details.get("description", ""), re.MULTILINE)
    return list(dict.fromkeys(found))
