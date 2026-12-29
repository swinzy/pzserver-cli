"""The command pz-server."""
import argparse
import contextlib
import getpass
import os
import select
import shlex
import shutil
import signal
import sys
import tempfile
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from . import __version__, manage, profile
from . import files as filelib
from .errors import Problem, StartTimeout
from .export import PARTS, needs_stopped, write_export
from .mods import find_mods
from .remote import Remote, unpack_mods
from .secret import HIDDEN, is_secret, redact
from .startup import StartWatch
from .textfile import check_writable

FOLLOW_SECONDS = 0.5
# Console commands that can neither change a password nor give anyone rights.
HARMLESS_COMMANDS = ("players", "save", "servermsg")


def say(text, stream=None):
    print(text, file=stream or sys.stdout, flush=True)


def warn(text):
    say(f"Warning: {text}", sys.stderr)


class Unattended:
    """Finishes the work even if the terminal or the SSH connection goes away in the middle of it."""

    def __enter__(self):
        self._old = signal.signal(signal.SIGHUP, signal.SIG_IGN) if hasattr(signal, "SIGHUP") else None
        self._streams = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = (_Quiet(stream) for stream in self._streams)

    def __exit__(self, *error):
        sys.stdout, sys.stderr = self._streams
        if self._old is not None:
            signal.signal(signal.SIGHUP, self._old)


class _Quiet:
    def __init__(self, stream):
        self._stream = stream

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def write(self, text):
        try:
            return self._stream.write(text)
        except OSError:
            return len(text)

    def flush(self):
        try:
            self._stream.flush()
        except OSError:
            pass


# Start and stop

def do_start(server, args):
    control = server.control
    if control.is_running():
        raise Problem("The server is already running.")
    say(f"Starting {server.title} ...")
    if server.run != "direct":
        try:
            watch = StartWatch(control, server.server.console_log_path)
        except Problem as problem:
            control.start()
            warn(f"{problem}. So it is not known when players can join.")
            return
        control.start()
        try:
            watch.wait()
        except StartTimeout as problem:
            warn(problem)
            return
        say("Started. Players can join.")
        return
    password = None
    if not server.server.db_path.exists():
        if getattr(args, "no_passwords", False):
            raise Problem("A new server needs an admin password, which this key may not set.")
        # Only a new server asks for it. It is never an argument, because others could see it.
        password = os.environ.get("PZ_ADMIN_PASSWORD") or new_password()
    try:
        control.start(admin_password=password)
    except StartTimeout as problem:
        warn(problem)
        return
    say("Started. Players can join.")


def new_password():
    if not sys.stdin.isatty():
        raise Problem("A new server needs an admin password: set PZ_ADMIN_PASSWORD, or run this in a terminal.")
    first = getpass.getpass("New admin password: ")
    if first != getpass.getpass("Again: "):
        raise Problem("The two passwords differ.")
    return first


def do_stop(server, args):
    if not server.control.is_running():
        say("The server is not running.")
        return
    say(f"Stopping {server.title} ...")
    force = getattr(args, "force", False)
    if server.run == "systemd":
        if force:
            raise Problem("--force does not work with run = \"systemd\".")
        server.control.stop()
    else:
        ended = server.control.stop(force=force)
        if ended in ("SIGTERM", "SIGKILL"):
            warn(f"it was ended with {ended}; the last changes may not be saved.")
    say("Stopped.")


def do_restart(server, args):
    with Unattended():
        do_stop(server, args)
        do_start(server, args)


def do_status(server, args):
    running = server.control.is_running()
    say(f"{server.title}: {'running' if running else 'stopped'}")
    if running:
        with contextlib.suppress(Problem):  # still starting, or RCON is off
            players = server.players()
            if players is not None:
                say(f"players: {players}")
    if server.server.ini_path.exists():
        enabled = server.server.mod_list()
        say(f"mods: {len(enabled.mods)}")


def change(server, args, edit):
    """Runs edit() with the server stopped. With -r it is started afterwards, whatever happens."""
    running = server.control.is_running()
    if running and not args.restart:
        raise Problem("The server is running. Stop it first, or use -r to restart it.")
    for path in (server.server.ini_path, server.server.sandbox_path):
        check_writable(path)
    with Unattended():
        if running:
            do_stop(server, args)
        try:
            edit()
        finally:
            if args.restart:
                do_start(server, args)


# Settings

def show_value(name, value):
    if is_secret(name) and str(value).strip():
        return HIDDEN
    return str(value).lower() if isinstance(value, bool) else str(value)


def do_list_settings(server, args):
    file = open_settings(server, args)
    word = (args.word or "").lower()
    found = 0
    for name, value in file.items():
        about = file.about(name)
        if word and word not in name.lower() and word not in about.lower():
            continue
        found += 1
        meaning = file.choices(name).get(value) if args.group == "sandbox" else None
        say(f"{name} = {show_value(name, value)}{f'  ({meaning})' if meaning else ''}")
        if word and about:
            say("".join(f"    {line}\n" for line in about.splitlines()).rstrip("\n"))
    if not found:
        raise Problem(f"Nothing found for {args.word}." if word else "There are no settings.")


def open_settings(server, args):
    return server.server.ini() if args.group == "config" else server.server.sandbox()


def do_get(server, args):
    value = open_settings(server, args).get(args.name)
    if is_secret(args.name) and args.show_secrets:
        say(str(value))
    else:
        say(show_value(args.name, value))


def do_set(server, args):
    file = open_settings(server, args)
    old = file.get(args.name)
    value = read_secret(args) if args.value is None else args.value
    file.set(args.name, value)  # shows mistakes before the server is stopped
    new = file.get(args.name)
    if new == old:
        say("Nothing to change.")
        return

    def edit():
        now = open_settings(server, args)  # the server writes the file when it stops
        if now.get(args.name) != old:
            raise Problem(f"{args.name} changed in the meantime. Nothing was changed, try again.")
        now.set(args.name, value)
        backup = now.save()
        say(f"{args.name}: {show_value(args.name, old)} -> {show_value(args.name, new)}")
        say(f"Previous file: {backup}")

    change(server, args, edit)


def read_secret(args):
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    return getpass.getpass(f"{args.name}: ") if is_secret(args.name) else input(f"{args.name}: ")


# Mods

def do_list_mods(server, args):
    server = server.server
    enabled = server.mod_list()
    left = list(enabled.mods)
    for item in enabled.items:
        inside = {mod.id: mod for mod in server.item_mods(item)}
        here = [name for name in enabled.mods if name in inside]
        left = [name for name in left if name not in here]
        say(f"{item:<12} {', '.join(here) or ('(not enabled)' if inside else '(not downloaded yet)')}")
    local = {mod.id for mod in server.local_mods()}
    for name in left:
        say(f"{'local' if name in local else '?':<12} {name}")
    for name in sorted(local - set(enabled.mods)):
        say(f"{'local':<12} {name} (not enabled)")
    warn_requirements(server, enabled)


def warn_requirements(server, enabled, extra=()):
    for name, needed in server.missing_requirements(enabled, extra):
        warn(f"{name} requires {needed}, which is not enabled.")


def is_number(text):
    return text.isascii() and text.isdecimal()


def do_install_mods(server, args):
    if not args.packed:
        for name in args.names:
            check_folder(name)
        args.names = [os.path.expanduser(name) for name in args.names]
        do_change_mods(server, args)
        return
    with tempfile.TemporaryDirectory(prefix="pz-server-") as temp:
        args.names = unpack_mods(temp)
        do_change_mods(server, args)


def check_folder(name):
    if is_number(name) and not os.path.isdir(name):
        raise Problem(f"There is no folder {name}. For a Workshop item, use: pz-server mods add {name}")


def do_change_mods(server, args):
    files = server.server
    old = files.mod_list()
    copies, deleted = [], []
    if args.command == "order":
        new = files.plan_order(old, args.names)
    elif args.command == "enable":
        new = files.plan_enable(old, args.names)
    elif args.command == "disable":
        new = files.plan_disable(old, args.names)
    elif args.command == "remove":
        new, deleted = files.plan_remove(old, args.names)
    elif args.command == "install":
        new, copies = files.plan_local(old, *args.names)
    else:
        if not is_number(args.item):
            raise Problem(f"Not a Workshop ID: {args.item}. For a mod in a folder, use: pz-server mods install FOLDER")
        new = files.plan_workshop(old, args.item, args.names)
    if new == old and not copies and not deleted:
        say("Nothing to change.")
        return
    for sign, these, those in (("-", (*old.mods, *old.items), (*new.mods, *new.items)),
                               ("+", (*new.mods, *new.items), (*old.mods, *old.items))):
        for name in these:
            if name not in those:
                say(f"{sign} {name}")
    if args.command == "order":
        say("\n".join(new.mods))
    warn_requirements(files, new, copies)
    downloaded = {mod.id: item for item in new.items for mod in files.item_mods(item)}
    for mod in copies:
        if mod.id in downloaded:
            warn(f"{mod.id} is also in Workshop item {downloaded[mod.id]}; the game may use that copy.")

    def edit():
        if files.mod_list() != old:
            raise Problem("The mods in the ini changed in the meantime. Nothing was changed, try again.")
        for mod in copies:
            files.copy_local(mod)
            say(f"Copied {mod.id} to {files.mods_path / mod.folder.name}")
        if new != old:
            say(f"Previous file: {files.save_mod_list(new, expected=old)}")
        for mod in deleted:
            files.delete_local(mod.id)
            say(f"Deleted {mod.folder}")

    change(server, args, edit)


# Console and log

def do_send(server, args):
    if not server.control.is_running():
        raise Problem("The server is not running.")
    reply = server.send(" ".join(args.text))
    if reply:
        say(redact(reply))


def nobody_reads():
    """Whether the other end of the output is gone, for example an SSH connection."""
    poll = select.poll()
    poll.register(sys.stdout, 0)
    return any(event & (select.POLLERR | select.POLLHUP) for _, event in poll.poll(0))


def do_log(server, args):
    path = server.log_path
    try:
        file = open(path, encoding="utf-8", errors="replace")
    except OSError as error:
        raise Problem(f"Cannot read the log {path}: {error.strerror}") from None
    with file:
        for line in deque(file, maxlen=args.lines):
            print(redact(line), end="")
        sys.stdout.flush()
        if not args.follow:
            return
        rest = ""
        while True:
            rest += file.readline()
            if rest.endswith("\n"):
                print(redact(rest), end="", flush=True)
                rest = ""
                continue
            time.sleep(FOLLOW_SECONDS)
            if nobody_reads():
                return
            try:
                status = os.stat(path)
            except FileNotFoundError:
                continue
            # A new start begins a new file, or empties this one.
            if status.st_ino != os.fstat(file.fileno()).st_ino or status.st_size < file.tell():
                file.close()
                file = open(path, encoding="utf-8", errors="replace")
                rest = ""


# Files

def do_list_files(server, args):
    for path, kind, size, changed in filelib.ServerFiles(server.server).list(args.path, args.recursive):
        mark = {"folder": "/", "link": "@"}.get(kind, "")
        print(f"{size:>12}  {datetime.fromtimestamp(changed):%Y-%m-%d %H:%M}  {path}{mark}")


def do_show_file(server, args):
    file, is_text = filelib.ServerFiles(server.server).open(args.path)
    with file:
        if not is_text:
            raise Problem(f"{args.path} is not a text file. Use: pz-server files get {args.path}")
        lines = file if args.show_secrets else filelib.clean_lines(file)
        if args.tail is not None:
            lines = deque(lines, maxlen=args.tail)
        for number, line in enumerate(lines):
            if args.head is not None and number >= args.head:
                break
            sys.stdout.write(line.decode("utf-8", errors="replace"))


def file_target(args):
    target = Path(args.target or ".").expanduser()
    return target / Path(args.path).name if target.is_dir() else target


def do_get_file(server, args):
    file, is_text = filelib.ServerFiles(server.server).open(args.path)
    with file:
        if args.target == "-":
            filelib.copy(file, is_text, sys.stdout.buffer, args.show_secrets)
            sys.stdout.buffer.flush()
            return
        target = file_target(args)
        filelib.save_as(target, lambda out: filelib.copy(file, is_text, out, args.show_secrets))
        say(str(target))


# Export

def export_target(args, title):
    target = Path(args.output or ".").expanduser()
    return target / f"{title}-{datetime.now():%Y-%m-%d-%H%M%S}.tar.gz" if target.is_dir() else target


def do_export(server, args):
    parts = tuple(dict.fromkeys(args.parts or ["settings"]))

    def pack(out):
        def write():
            write_export(server.server, out, server.title, parts, args.with_secrets, [server.log_path])
        if needs_stopped(parts, args.with_secrets):
            change(server, args, write)
        else:
            write()

    if args.output == "-":
        # The output is the file, so messages go to the other stream. The server starts again before the file is sent.
        out = sys.stdout.buffer
        with contextlib.redirect_stdout(sys.stderr), tempfile.TemporaryFile(dir=server.server.data) as file:
            pack(file)
            file.seek(0)
            shutil.copyfileobj(file, out)
            out.flush()
        return
    target = export_target(args, server.title)
    filelib.save_as(target, pack)
    say_exported(target, args)


def say_exported(target, args):
    say(f"{target} ({show_size(target.stat().st_size)})")
    if args.with_secrets:
        warn("it holds passwords, tokens and player accounts. Do not share it.")
    elif "logs" in args.parts:
        warn("the logs hold player names, Steam IDs, IP addresses and chat.")


def show_size(size):
    for unit in ("B", "KB", "MB"):
        if size < 1000:
            return f"{size:.0f} {unit}"
        size /= 1000
    return f"{size:.1f} GB"


# Backups

def confirm(args, question):
    if args.yes:
        return
    if not sys.stdin.isatty():
        raise Problem("Use --yes to do this without being asked.")
    if input(f"{question} [y/N] ").lower() not in ("y", "yes"):
        raise Problem("Nothing was changed.")


def confirm_restore(args, title):
    confirm(args, f"Replace the world, characters, accounts, settings, passwords and local mods of {title} "
                  f"with the backup {args.name}?")


def confirm_delete(args, title):
    confirm(args, f"Delete for good these backups of {title}: {', '.join(args.names)}?")


def say_backup(backup):
    say(f"Backup {backup.name} ({show_size(backup.size)})")


def do_create_backup(server, args):
    if args.restart or not server.control.is_running():
        change(server, args, lambda: say_backup(server.backups.create()))
        return
    backups = server.backups
    with Unattended():
        players = server.players()
        if players != 0:
            warn(("it is not known if someone is playing." if players is None else f"players online: {players}.")
                 + " The world and the characters may be a few seconds apart. For an exact backup use -r, "
                   "which restarts the server.")
        say("Saving the world ...")
        server.save_world()
        say_backup(backups.create(live=True))


def do_list_backups(server, args):
    backups = server.backups.list()
    if not backups:
        say("No backups. Use: pz-server backups create")
        return
    wide = max(len(backup.name) for backup in backups)
    for backup in backups:
        note = "cannot be read" if backup.live is None else "server was running" if backup.live else ""
        say(f"{backup.name:<{wide}}  {show_size(backup.size):>7}  {note}".rstrip())
    say(f"Together: {show_size(sum(backup.size for backup in backups))}")


def do_restore_backup(server, args):
    server.backups.get(args.name)
    if server.control.is_running() and not args.restart:
        raise Problem("The server is running. Stop it first, or use -r to restart it.")
    confirm_restore(args, server.title)
    say("Checking the backup ...")

    def edit():
        kept = restore()
        say(f"Restored {args.name}." + (f" The state before is in the backup {kept.name}." if kept else ""))
    with Unattended(), server.backups.opened(args.name) as restore:
        change(server, args, edit)


def do_delete_backups(server, args):
    for name in args.names:
        server.backups.get(name)
    confirm_delete(args, server.title)
    server.backups.delete(*args.names)
    say("Deleted.")


def backup_target(args, title):
    target = Path(args.target or ".").expanduser()
    return target / f"{title}-{args.name}.tar.gz" if target.is_dir() else target


def do_get_backup(server, args):
    with open(server.backups.get(args.name).path, "rb") as file:
        if args.target == "-":
            shutil.copyfileobj(file, sys.stdout.buffer)
            sys.stdout.buffer.flush()
            return
        target = backup_target(args, server.title)
        filelib.save_as(target, lambda out: shutil.copyfileobj(file, out))
    say_copied(target)


def say_copied(target):
    say(f"{target} ({show_size(target.stat().st_size)})")
    warn("it holds passwords, tokens and player accounts. Do not share it.")


# The list of servers

def given_values(args):
    return {key: profile.value_of(key, text) for key in (*profile.KEYS, *profile.REMOTE_KEYS)
            if (text := getattr(args, f"set_{key}", None)) is not None}


def do_list_servers(args):
    rows = []
    for name in profile.names():
        try:
            server = profile.load(name)
            if isinstance(server, Remote):
                rows.append((name, "on another machine", f"ssh:{server.address}"))
                continue
            rows.append((name, "running" if server.control.is_running() else "stopped", str(server.server.data)))
        except Problem as problem:
            rows.append((name, "?", str(problem)))
    if not rows:
        say("No servers. Use: pz-server servers add, or servers create")
    wide = [max((len(row[i]) for row in rows), default=0) for i in (0, 1)]
    for name, state, where in rows:
        say(f"{name:<{wide[0]}}  {state:<{wide[1]}}  {where}")


def do_add_server(args):
    manage.add(args.name, given_values(args))
    say(f"Added {args.name}. Its files were not changed.")


def do_create_server(args):
    say(f"Creating {args.name} ...")
    for note in manage.create(args.name, given_values(args), args.source, args.with_save):
        say(note)
    say(f"Created in {profile.load(args.name).server.data}\nStart it with: pz-server -s {args.name} start")


def do_edit_server(args):
    if len(args.changes) % 2:
        raise Problem("Give a value for each key. \"\" removes a key.")
    changes = {key: profile.value_of(key, text or "") if text else None
               for key, text in zip(args.changes[::2], args.changes[1::2])}
    for key in changes:
        if key not in profile.KEYS and key not in profile.REMOTE_KEYS:
            raise Problem(f"Unknown key {key}.")
    say(f"Changed {args.name}." if manage.edit(args.name, changes) else "Nothing to change.")


def do_forget_server(args):
    text = profile.forget(args.name)
    say(f"{args.name} is off the list. Its files stay where they are. The description was:\n{text.rstrip()}")


def do_delete_server(args):
    folder, unknown = manage.plan_delete(args.name, args.force)
    if not sys.stdin.isatty():
        raise Problem("Deleting asks for the name of the server, so run this in a terminal.")
    say(f"This deletes the world, settings, local mods and logs of {args.name} for good:\n"
        f"{folder} ({show_size(manage.size_of(folder))})")
    if unknown:
        say(f"Also in this folder, and not from the game: {', '.join(unknown)}")
    if input("Type the name of the server to delete it: ") != args.name:
        raise Problem("That is not the name. Nothing was deleted.")
    found = profile.load(args.name)
    left, backups = found.backups.list(), found.backups_path
    manage.delete(args.name, args.force)
    say("Deleted. The game server itself is still there.")
    if left:
        say(f"Backups are kept too: {len(left)} ({show_size(sum(backup.size for backup in left))}) in {backups}")


# Other machines

def without_server(argv):
    """The arguments from the command on, without the choice of the server before it."""
    argv = list(argv)
    while argv and argv[0].startswith("-"):
        option = argv.pop(0)
        if option in ("-s", "--server"):
            argv.pop(0)
    return argv


def run_remote(remote, args, argv):
    """Returns the exit code."""
    argv = without_server(argv)
    if args.action is do_install_mods:
        for name in args.names:
            check_folder(name)
        mods = []
        for name in args.names:
            found = find_mods(os.path.expanduser(name))
            if not found:
                raise Problem(f"No mods in {name}.")
            mods += found
        return remote.send_mods(mods, ["mods", "install", "--packed", *(["-r"] if args.restart else [])])
    if args.action is do_get_file and args.target != "-":
        def write(out):
            nonlocal code
            secrets = ["--show-secrets"] if args.show_secrets else []
            code = remote.run(["files", "get", *secrets, "--", args.path, "-"], stdout=out)
            if code:
                raise Problem("The file was not copied.")
        code, target = 0, file_target(args)
        filelib.save_as(target, write)
        say(str(target))
        return code
    if args.action is do_export and args.output != "-":
        def fetch(out):
            nonlocal code
            options = [*(["-r"] if args.restart else []), *(["--with-secrets"] if args.with_secrets else [])]
            code = remote.run(["export", *options, "-o", "-", *args.parts], stdout=out)
            if code:
                raise Problem("Nothing was exported.")
        code, target = 0, export_target(args, remote.title)
        filelib.save_as(target, fetch)
        say_exported(target, args)
        return code
    if args.action is do_get_backup and args.target != "-":
        def fetch_backup(out):
            nonlocal code
            code = remote.run(["backups", "get", "--", args.name, "-"], stdout=out)
            if code:
                raise Problem("The backup was not copied.")
        code, target = 0, backup_target(args, remote.title)
        filelib.save_as(target, fetch_backup)
        say_copied(target)
        return code
    # Asked here, because a restricted key gives no terminal there.
    if args.action is do_restore_backup:
        confirm_restore(args, remote.title)
        argv = ["backups", "restore", "--yes", *(["-r"] if args.restart else []), "--", args.name]
    if args.action is do_delete_backups:
        confirm_delete(args, remote.title)
        argv = ["backups", "delete", "--yes", "--", *args.names]
    # These may ask for a password.
    asks = args.action in (do_start, do_restart) or getattr(args, "restart", False) or \
        (args.action is do_set and args.value is None)
    code = remote.run(argv, terminal=asks and sys.stdin.isatty() and sys.stdout.isatty())
    if code == 2:
        warn(f"the other machine did not understand this. Its pz-server may be older: "
             f"pz-server hosts install {remote.title}")
    return code


def do_install_host(args):
    remote = profile.load(args.name)
    if not isinstance(remote, Remote):
        raise Problem(f"{args.name} is on this machine.")
    python, version = remote.look()
    if tuple(map(int, python.split("."))) < (3, 11):
        raise Problem(f"{remote.address} has Python {python}; pz-server needs 3.11 or later.")
    say(f"{remote.address} has {'pz-server ' + version if version else 'no pz-server'}.")
    if not args.yes:
        if not sys.stdin.isatty():
            raise Problem("Use --yes to copy without being asked.")
        if input(f"Copy pz-server {__version__} to {remote.address}:{remote.command}? [y/N] ").lower() not in ("y", "yes"):
            say("Nothing was copied.")
            return
    remote.install()
    say("Copied. Describe the server there with: pz-server servers add")


def serve(args):
    """Runs the one command that came over SSH, if the key may. The key's entry in authorized_keys starts this."""
    try:
        argv = shlex.split(os.environ.get("SSH_ORIGINAL_COMMAND", ""))[1:]  # the first word is the path of pz-server
    except ValueError:
        raise Problem("Cannot understand the command.") from None
    if not argv:
        raise Problem("This key only runs pz-server commands" + (" that read." if args.read_only else "."))
    wanted = parser().parse_args(argv)
    if getattr(wanted, "show_secrets", False) or getattr(wanted, "with_secrets", False):
        raise Problem("This key may only read, and without secrets." if args.read_only
                      else "This key may not see secrets.")
    if args.no_passwords:
        check_no_passwords(args, wanted)
    download, changes = wanted.action is do_get_backup, wanted.action in (do_restore_backup, do_delete_backups)
    if download and not args.allow_backup_download:
        raise Problem("This key may not download backups: they hold passwords and accounts.")
    if changes and not args.allow_backup_changes:
        raise Problem("This key may not restore or delete backups.")
    if args.read_only and not download and not getattr(wanted, "read_only", False):
        raise Problem("This key may only read, and without secrets.")
    # These could run or replace any program of this user.
    if wanted.group in ("servers", "hosts", "serve"):
        raise Problem(f"This key may not use \"{wanted.group}\".")
    if wanted.action is do_install_mods and not wanted.packed:
        raise Problem("This key may only install mods that it sends.")
    if args.server and wanted.server not in (None, args.server):
        raise Problem(f"This key may only use {args.server}.")
    server = profile.load(args.server or wanted.server)
    if isinstance(server, Remote):
        raise Problem(f"{server.title} is on another machine.")
    # Never write a file here that the other side names.
    if wanted.action in (do_get_file, do_get_backup):
        wanted.target = "-"
    if wanted.action is do_export:
        wanted.output = "-"
    wanted.action(server, wanted)


def check_no_passwords(args, wanted):
    """For a key that may change the server, but neither see nor set a password."""
    wanted.no_passwords = True
    if args.allow_backup_download:
        raise Problem("--no-passwords does not go with --allow-backup-download: backups hold all passwords.")
    if wanted.action is do_send:
        text = " ".join(wanted.text)
        if text.split(" ")[0] not in HARMLESS_COMMANDS or not text.isprintable():
            raise Problem(f"This key may only send these commands: {', '.join(HARMLESS_COMMANDS)}")
    elif wanted.action is do_set:
        if is_secret(wanted.name):
            raise Problem("This key may not set passwords and tokens.")
    elif not wanted.read_only and wanted.action not in (
            do_start, do_stop, do_restart, do_change_mods, do_install_mods, do_export, do_create_backup):
        raise Problem("This key may not do this, because it could reveal or change passwords.")


def positive(text):
    number = int(text)
    if number < 0:
        raise ValueError
    return number


def parser():
    top = argparse.ArgumentParser(prog="pz-server", description="Manage Project Zomboid servers.",
                                  allow_abbrev=False)
    top.add_argument("--version", action="version", version=f"pz-server {__version__}")
    top.add_argument("-s", "--server", metavar="NAME", help="which server; not needed if there is only one")
    groups = top.add_subparsers(dest="group", required=True, metavar="COMMAND")

    def add(where, name, action, text, restart=False, read_only=False):
        command = where.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".")
        command.set_defaults(action=action, read_only=read_only)
        if restart:
            command.add_argument("-r", "--restart", action="store_true",
                                 help="stop the server if needed, and start it afterwards")
        return command

    add(groups, "status", do_status, "show whether the server runs", read_only=True)
    add(groups, "start", do_start, "start the server")
    for name, action, text in (("stop", do_stop, "save and stop the server"),
                               ("restart", do_restart, "stop and start the server")):
        add(groups, name, action, text).add_argument(
            "--force", action="store_true", help="end it if it does not stop by itself; unsaved changes are lost")
    add(groups, "send", do_send, "send a console command").add_argument("text", nargs="+")
    log = add(groups, "log", do_log, "show the server's log", read_only=True)
    log.add_argument("-n", "--lines", type=positive, default=50, help="how many lines (default: 50)")
    log.add_argument("-f", "--follow", action="store_true", help="keep showing new lines")

    for group, text in (("config", "settings in the ini file"), ("sandbox", "sandbox options")):
        commands = groups.add_parser(group, help=text).add_subparsers(dest="command", required=True, metavar="COMMAND")
        add(commands, "list", do_list_settings, "show the settings", read_only=True).add_argument(
            "word", nargs="?", help="only settings with this word, with their descriptions")
        get = add(commands, "get", do_get, "show one setting", read_only=True)
        get.add_argument("name")
        get.add_argument("--show-secrets", action="store_true", help="show a password or token")
        change_one = add(commands, "set", do_set, "change one setting", restart=True)
        change_one.add_argument("name")
        change_one.add_argument("value", nargs="?", help="asked for if left out, which keeps passwords off the screen")

    mods = groups.add_parser("mods", help="mods").add_subparsers(dest="command", required=True, metavar="COMMAND")
    add(mods, "list", do_list_mods, "show the mods", read_only=True)
    add_item = add(mods, "add", do_change_mods, "add a mod from the Workshop; the server downloads it", restart=True)
    add_item.add_argument("item", metavar="WORKSHOP_ID")
    add_item.add_argument("names", nargs="*", metavar="MOD_ID",
                          help="needed if the item holds several mods or is not public")
    install = add(mods, "install", do_install_mods, "copy mods from folders to the server and enable them", restart=True)
    install.add_argument("names", nargs="*", metavar="FOLDER")
    install.add_argument("--packed", action="store_true", help=argparse.SUPPRESS)  # they come in over SSH
    for name, text in (("enable", "enable mods that are already on the server"),
                       ("disable", "disable mods, but keep them on the server"),
                       ("remove", "disable mods and delete local ones from the server")):
        add(mods, name, do_change_mods, text, restart=True).add_argument(
            "names", nargs="+", metavar="ID", help="Workshop ID or Mod ID")
    add(mods, "order", do_change_mods, "load these mods first, in this order", restart=True).add_argument(
        "names", nargs="+", metavar="MOD_ID")

    files = groups.add_parser("files", help="the server's files").add_subparsers(
        dest="command", required=True, metavar="COMMAND")
    listing = add(files, "list", do_list_files, "show a folder", read_only=True)
    listing.add_argument("path", nargs="?", default="", metavar="PATH", help="starts with data/ or program/")
    listing.add_argument("-R", "--recursive", action="store_true", help="also show what is in its folders")
    show = add(files, "show", do_show_file, "show a text file", read_only=True)
    show.add_argument("path", metavar="PATH")
    part = show.add_mutually_exclusive_group()
    part.add_argument("--head", type=positive, metavar="LINES", help="only the first lines")
    part.add_argument("--tail", type=positive, metavar="LINES", help="only the last lines")
    get_file = add(files, "get", do_get_file, "copy a file from the server to this machine", read_only=True)
    get_file.add_argument("path", metavar="PATH")
    get_file.add_argument("target", nargs="?", metavar="TARGET", help="a folder or a new file; - for the output")
    for command in (show, get_file):
        command.add_argument("--show-secrets", action="store_true", help="do not hide passwords and tokens")

    export = add(groups, "export", do_export, "pack settings, logs or saves into one file", restart=True)
    export.add_argument("parts", nargs="*", metavar="PART", help=f"{', '.join(PARTS)} (default: settings)")
    export.add_argument("-o", "--output", metavar="FILE", help="a folder or a new file; - for the output")
    export.add_argument("--with-secrets", action="store_true",
                        help="also passwords, tokens and player accounts, for a full backup")

    backups = groups.add_parser("backups", help="full backups, kept on the server's machine").add_subparsers(
        dest="command", required=True, metavar="COMMAND")
    add(backups, "create", do_create_backup, "make a backup, also while the server runs", restart=True)
    add(backups, "list", do_list_backups, "show the backups", read_only=True)
    get_backup = add(backups, "get", do_get_backup, "copy a backup to this machine")
    restore = add(backups, "restore", do_restore_backup, "bring the server back to a backup", restart=True)
    for command in (get_backup, restore):
        command.add_argument("name", metavar="BACKUP")
    get_backup.add_argument("target", nargs="?", metavar="TARGET", help="a folder or a new file; - for the output")
    delete_backups = add(backups, "delete", do_delete_backups, "delete backups for good")
    delete_backups.add_argument("names", nargs="+", metavar="BACKUP")
    for command in (restore, delete_backups):
        command.add_argument("-y", "--yes", action="store_true", help="do not ask")

    servers = groups.add_parser("servers", help="the list of servers").add_subparsers(
        dest="command", required=True, metavar="COMMAND")
    add(servers, "list", do_list_servers, "show all servers")
    known = add(servers, "add", do_add_server, "add an existing server to the list")
    new = add(servers, "create", do_create_server, "make a new server")
    change_server = add(servers, "edit", do_edit_server, "change how a server is described")
    forget = add(servers, "forget", do_forget_server, "take a server off the list, but keep its files")
    delete = add(servers, "delete", do_delete_server, "delete a server and its files for good")
    for command in (known, new, change_server, forget, delete):
        command.add_argument("name", metavar="SERVER")
    for command, keys in ((known, (*profile.KEYS, *profile.REMOTE_KEYS)), (new, manage.CREATE_KEYS)):
        for key in keys:
            command.add_argument(f"--{key.replace('_', '-')}", dest=f"set_{key}", metavar="VALUE",
                                 help=profile.ABOUT[key])
    new.add_argument("--from", dest="source", metavar="SERVER|FILE",
                     help="copy settings and mods from this server or export")
    new.add_argument("--with-save", action="store_true", help="also copy the world and the player accounts")
    change_server.add_argument("changes", nargs="+", metavar="KEY VALUE", help="\"\" as the value removes the key")
    delete.add_argument("--force", action="store_true", help="also a server that was added, not created")

    hosts = groups.add_parser("hosts", help="other machines").add_subparsers(
        dest="command", required=True, metavar="COMMAND")
    host = hosts.add_parser("install", help="copy pz-server to the machine of a server")
    host.add_argument("name", metavar="SERVER")
    host.add_argument("-y", "--yes", action="store_true", help="do not ask")
    only = groups.add_parser("serve", help="run the command of a restricted SSH key")
    only.add_argument("--allow-backup-download", action="store_true",
                      help="also download backups, with all passwords and accounts")
    limit = only.add_mutually_exclusive_group()
    limit.add_argument("--read-only", action="store_true", help="only commands that change nothing")
    limit.add_argument("--no-passwords", action="store_true",
                       help="also changes, but no passwords, and only harmless console commands")
    limit.add_argument("--allow-backup-changes", action="store_true", help="also restore and delete backups")
    return top


def run(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = parser().parse_args(argv)
    try:
        if args.group in ("hosts", "servers") and args.server:
            raise Problem(f"\"{args.group}\" is for this machine. Leave out -s, and name the server at the end.")
        if args.group == "hosts":
            do_install_host(args)
        elif args.group == "serve":
            serve(args)
        elif args.group == "servers":
            args.action(args)
        else:
            if args.group == "mods" and args.command == "install" and bool(args.names) == args.packed:
                raise Problem("Name the folders of the mods.")
            if args.group == "export" and set(args.parts) - set(PARTS):
                raise Problem(f"An export has these parts: {', '.join(PARTS)}")
            server = profile.load(args.server)
            if isinstance(server, Remote):
                sys.exit(run_remote(server, args, argv))
            args.action(server, args)
    except Problem as problem:
        sys.exit(f"pz-server: {problem}")
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
