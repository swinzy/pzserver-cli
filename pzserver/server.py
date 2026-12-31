"""One server: its files, its mods, and how it is controlled."""
import shutil
from pathlib import Path

from . import mods as modlib
from .errors import Problem
from .ini import IniFile
from .mods import ModList
from .sandbox import SandboxFile

APP_ID = "108600"


def workshop_folder(program):
    return Path(program) / "steamapps/workshop/content" / APP_ID


class Server:
    def __init__(self, program, data, name="servertest", workshop=None, control=None):
        """data: the folder given with -cachedir. workshop: the folder of the downloaded Workshop items.

        control: a Process or SystemdUnit. With it, nothing can be saved while the server runs.
        """
        self.program, self.data, self.name = Path(program), Path(data), name
        self.workshop = Path(workshop) if workshop else workshop_folder(self.program)
        self.control = control
        self.ini_path = self.data / "Server" / f"{name}.ini"
        self.sandbox_path = self.data / "Server" / f"{name}_SandboxVars.lua"
        self.saves_path = self.data / "Saves" / "Multiplayer" / name
        self.db_path = self.data / "db" / f"{name}.db"
        self.logs_path = self.data / "Logs"
        self.console_log_path = self.data / "server-console.txt"
        self.mods_path = self.data / "mods"

    def settings_paths(self):
        """The settings files that exist: ini, sandbox options, spawn points and spawn regions."""
        ends = (".ini", "_SandboxVars.lua", "_spawnpoints.lua", "_spawnregions.lua")
        return [path for path in (self.data / "Server" / f"{self.name}{end}" for end in ends) if path.is_file()]

    def check_stopped(self):
        # The server writes its settings files when it stops, and would undo the change.
        if self.control and self.control.is_running():
            raise Problem("The server is running. Stop it first.")

    def ini(self, create=False):
        return IniFile(self.ini_path, create, self.check_stopped)

    def sandbox(self, create=False):
        return SandboxFile(self.sandbox_path, create, self.check_stopped)

    # The enabled mods

    def mod_list(self):
        ini = self.ini()
        return ModList(*(tuple(v for v in (part.strip().lstrip("\\") for part in ini.get(key).split(";")) if v)
                         if key in ini else () for key in ("Mods", "WorkshopItems")))

    def save_mod_list(self, new, expected=None):
        """expected: refuse if the lists in the file are no longer these. Returns the path of the backup."""
        for name in (*new.mods, *new.items):
            if not name.strip() or any(char in name for char in ";\r\n"):
                raise Problem(f"Not a valid ID: {name!r}")
        self.check_stopped()
        if expected is not None and self.mod_list() != expected:
            raise Problem("The mods in the ini changed in the meantime. Nothing was changed, try again.")
        ini = self.ini()
        ini.set("Mods", ";".join("\\" + name for name in new.mods), create=True)
        ini.set("WorkshopItems", ";".join(new.items), create=True)
        return ini.save()

    def mods(self):
        """The enabled Mod IDs in load order."""
        return list(self.mod_list().mods)

    def set_mods(self, ids):
        """Enables exactly these mods, in this order."""
        self.save_mod_list(ModList(tuple(dict.fromkeys(ids)), self.mod_list().items))

    # Mods on the disk

    def item_mods(self, item):
        """The mods in a downloaded Workshop item; empty if it is not downloaded."""
        return modlib.find_mods(self.workshop / item / "mods")

    def local_mods(self):
        return modlib.find_mods(self.mods_path)

    def missing_requirements(self, mod_list=None, extra=()):
        """[(mod ID, required mod ID)] of enabled mods; mods that are not on the disk are left out.

        extra: mods that are about to be copied.
        """
        mod_list = mod_list or self.mod_list()
        known = {mod.id: mod for mod in self.local_mods()}
        for item in mod_list.items:
            known.update({mod.id: mod for mod in self.item_mods(item)})
        known.update({mod.id: mod for mod in extra})
        return [(name, needed) for name in mod_list.mods if name in known
                for needed in known[name].requires if needed not in mod_list.mods]

    # Changes to the lists. The plan_ methods change nothing, so mistakes show before the server is stopped.

    def workshop_ids(self, item, ids=()):
        """The Mod IDs to enable for this Workshop item. Asks Steam if they are neither given nor on the disk."""
        if not (item.isascii() and item.isdecimal()):
            raise Problem(f"Not a Workshop ID: {item}")
        ids = [name.lstrip("\\") for name in ids]
        inside = [mod.id for mod in self.item_mods(item) if not mod.build41_only]
        if not ids:
            ids = inside or modlib.published_ids(item)
            if len(ids) != 1:
                names = f": {', '.join(ids)}" if ids else ""
                raise Problem(f"Workshop item {item} has {len(ids)} known Mod IDs{names}. Name the ones to enable.")
        elif inside and set(ids) - set(inside):
            raise Problem(f"Workshop item {item} has no mod {', '.join(sorted(set(ids) - set(inside)))}. "
                          f"It has: {', '.join(inside)}.")
        return ids

    def plan_workshop(self, mod_list, item, ids=()):
        ids = self.workshop_ids(item, ids)
        return ModList(tuple(dict.fromkeys((*mod_list.mods, *ids))), tuple(dict.fromkeys((*mod_list.items, item))))

    def plan_local(self, mod_list, *folders):
        """(new list, mods to copy). Each folder is a project, a mod, or a folder of mods."""
        found = []
        for folder in folders:
            mods = modlib.find_mods(folder)
            if not mods:
                raise Problem(f"No mods in {folder}.")
            found += mods
        for mod in found:
            self._check_local(mod)
        for key in (lambda mod: mod.id, lambda mod: mod.folder.name):
            if len({key(mod) for mod in found}) != len(found):
                raise Problem("Two of these mods have the same ID or folder name.")
        return ModList(tuple(dict.fromkeys((*mod_list.mods, *(m.id for m in found)))), mod_list.items), found

    def _check_local(self, mod):
        if mod.build41_only:
            raise Problem(f"{mod.id} is for Build 41 only: its mod.info is neither in a version folder nor in common.")
        for other in self.local_mods():
            if (other.id == mod.id) != (other.folder.name == mod.folder.name):
                raise Problem(f"{other.folder} already holds the mod {other.id}, so {mod.folder} cannot be added.")

    def _named_mods(self, mod_list, names):
        """The mods meant by these Workshop IDs and Mod IDs, enabled or not."""
        names = [name.lstrip("\\") for name in names]
        inside = {item: {mod.id for mod in self.item_mods(item)} for item in mod_list.items}
        known = {*mod_list.mods, *(mod.id for mod in self.local_mods()), *(n for ids in inside.values() for n in ids)}
        found = set()
        for name in names:
            if name in inside:
                # Without the files nothing tells which Mod IDs belong to the item.
                if not inside[name] and not set(names) & set(mod_list.mods):
                    raise Problem(f"Cannot tell which mods belong to {name}. Name their Mod IDs as well.")
                found |= inside[name]
            elif name in known:
                found.add(name)
            else:
                raise Problem(f"{name} is not on the server.")
        return found

    def plan_enable(self, mod_list, names):
        """Puts mods that are already on the server at the end of the load order."""
        inside = {item: self.item_mods(item) for item in mod_list.items}
        known = {mod.id: mod for mods in (self.local_mods(), *inside.values()) for mod in mods}
        wanted = []
        for name in (name.lstrip("\\") for name in names):
            if name in inside:
                ids = [mod.id for mod in inside[name] if not mod.build41_only]
                if len(ids) != 1:
                    raise Problem(f"Workshop item {name} has {len(ids)} known Mod IDs"
                                  f"{': ' + ', '.join(ids) if ids else ''}. Name the ones to enable.")
                wanted += ids
            elif name in mod_list.mods:
                continue
            elif name not in known:
                raise Problem(f"{name} is not on the server. Add it first.")
            elif known[name].build41_only:
                raise Problem(f"{name} is for Build 41 only.")
            else:
                wanted.append(name)
        return ModList(tuple(dict.fromkeys((*mod_list.mods, *wanted))), mod_list.items)

    def plan_disable(self, mod_list, names):
        """Takes mods out of the load order. Their Workshop items and local copies stay."""
        found = self._named_mods(mod_list, names)
        return ModList(tuple(name for name in mod_list.mods if name not in found), mod_list.items)

    def plan_remove(self, mod_list, names):
        """(new list, local mods to delete)."""
        found = self._named_mods(mod_list, names)
        left = tuple(name for name in mod_list.mods if name not in found)
        items = []
        for item in mod_list.items:
            inside = {mod.id for mod in self.item_mods(item)}
            # Drop an item once none of its mods is enabled any more.
            if item not in names and not (inside & found and not inside & set(left)):
                items.append(item)
        return ModList(left, tuple(items)), [mod for mod in self.local_mods() if mod.id in found]

    @staticmethod
    def plan_order(mod_list, names):
        """The named mods first, in this order; the others keep theirs."""
        names = [name.lstrip("\\") for name in names]
        unknown = [name for name in names if name not in mod_list.mods]
        if unknown:
            raise Problem(f"Not enabled on the server: {', '.join(unknown)}")
        return ModList(tuple(dict.fromkeys((*names, *mod_list.mods))), mod_list.items)

    # Changes in one step

    def copy_local(self, mod):
        """Puts a mod into the server's mods folder, in place of an older copy, without enabling it."""
        self.check_stopped()
        self._check_local(mod)
        modlib.copy_mod(mod, self.mods_path / mod.folder.name)

    def add_workshop(self, item, ids=()):
        self.save_mod_list(self.plan_workshop(self.mod_list(), item, ids))

    def add_local(self, folder):
        self.check_stopped()
        new, found = self.plan_local(self.mod_list(), folder)
        for mod in found:
            self.copy_local(mod)
        self.save_mod_list(new)

    def enable(self, *names):
        """Enables mods that are already on the server."""
        self.save_mod_list(self.plan_enable(self.mod_list(), names))

    def disable(self, *names):
        """Keeps the Workshop items and local copies."""
        self.save_mod_list(self.plan_disable(self.mod_list(), names))

    def remove(self, *names):
        """Also deletes the copies in the server's mods folder."""
        new, local = self.plan_remove(self.mod_list(), names)
        self.save_mod_list(new)
        for mod in local:
            self.delete_local(mod.id)

    def delete_local(self, name):
        """Deletes the copy in the server's mods folder."""
        self.check_stopped()
        for mod in self.local_mods():
            if mod.id == name:
                if mod.folder.is_symlink():
                    mod.folder.unlink()
                else:
                    shutil.rmtree(mod.folder)
                return
        raise Problem(f"There is no mod {name} in {self.mods_path}.")
