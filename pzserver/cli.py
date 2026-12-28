"""The command pz-server."""
import argparse
import getpass
import os
import sys
import time
from collections import deque

from . import __version__, profile
from .errors import Problem, StartTimeout
from .secret import HIDDEN, is_secret, redact

FOLLOW_SECONDS = 0.5


def say(text):
    print(text, flush=True)


def warn(text):
    print(f"Warning: {text}", file=sys.stderr, flush=True)


# Start and stop

def do_start(server, args):
    control = server.control
    if control.is_running():
        raise Problem("The server is already running.")
    say(f"Starting {server.title} ...")
    if server.run == "systemd":
        control.start()
        say("Started. It can take minutes until players can join.")
        return
    password = None
    if not server.server.db_path.exists():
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
            raise Problem("--force works only with run = \"direct\".")
        server.control.stop()
    else:
        ended = server.control.stop(force=force)
        if ended and ended != "quit":
            warn(f"it was ended with {ended}; the last changes may not be saved.")
    say("Stopped.")


def do_restart(server, args):
    do_stop(server, args)
    do_start(server, args)


def do_status(server, args):
    running = server.control.is_running()
    say(f"{server.title}: {'running' if running else 'stopped'}")
    if server.server.ini_path.exists():
        enabled = server.server.mod_list()
        say(f"mods: {len(enabled.mods)}")


def change(server, args, edit):
    """Runs edit() with the server stopped. With -r it is started afterwards, whatever happens."""
    running = server.control.is_running()
    if running and not args.restart:
        raise Problem("The server is running. Stop it first, or use -r to restart it.")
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
        for name in args.names:
            if is_number(name) and not os.path.isdir(name):
                raise Problem(f"There is no folder {name}. For a Workshop item, use: pz-server mods add {name}")
        new, copies = files.plan_local(old, *(os.path.expanduser(name) for name in args.names))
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
            try:
                status = os.stat(path)
            except FileNotFoundError:
                continue
            # A new start begins a new file, or empties this one.
            if status.st_ino != os.fstat(file.fileno()).st_ino or status.st_size < file.tell():
                file.close()
                file = open(path, encoding="utf-8", errors="replace")
                rest = ""


def positive(text):
    number = int(text)
    if number < 0:
        raise ValueError
    return number


def parser():
    top = argparse.ArgumentParser(prog="pz-server", description="Manage Project Zomboid servers.")
    top.add_argument("--version", action="version", version=f"pz-server {__version__}")
    top.add_argument("-s", "--server", metavar="NAME", help="which server; not needed if there is only one")
    groups = top.add_subparsers(dest="group", required=True, metavar="COMMAND")

    def add(where, name, action, text, restart=False):
        command = where.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".")
        command.set_defaults(action=action)
        if restart:
            command.add_argument("-r", "--restart", action="store_true",
                                 help="stop the server if needed, and start it afterwards")
        return command

    add(groups, "status", do_status, "show whether the server runs")
    add(groups, "start", do_start, "start the server")
    for name, action, text in (("stop", do_stop, "save and stop the server"),
                               ("restart", do_restart, "stop and start the server")):
        add(groups, name, action, text).add_argument(
            "--force", action="store_true", help="end it if it does not stop by itself; unsaved changes are lost")
    add(groups, "send", do_send, "send a console command").add_argument("text", nargs="+")
    log = add(groups, "log", do_log, "show the server's log")
    log.add_argument("-n", "--lines", type=positive, default=50, help="how many lines (default: 50)")
    log.add_argument("-f", "--follow", action="store_true", help="keep showing new lines")

    for group, text in (("config", "settings in the ini file"), ("sandbox", "sandbox options")):
        commands = groups.add_parser(group, help=text).add_subparsers(dest="command", required=True, metavar="COMMAND")
        add(commands, "list", do_list_settings, "show the settings").add_argument(
            "word", nargs="?", help="only settings with this word, with their descriptions")
        get = add(commands, "get", do_get, "show one setting")
        get.add_argument("name")
        get.add_argument("--show-secrets", action="store_true", help="show a password or token")
        change_one = add(commands, "set", do_set, "change one setting", restart=True)
        change_one.add_argument("name")
        change_one.add_argument("value", nargs="?", help="asked for if left out, which keeps passwords off the screen")

    mods = groups.add_parser("mods", help="mods").add_subparsers(dest="command", required=True, metavar="COMMAND")
    add(mods, "list", do_list_mods, "show the mods")
    add_item = add(mods, "add", do_change_mods, "add a mod from the Workshop; the server downloads it", restart=True)
    add_item.add_argument("item", metavar="WORKSHOP_ID")
    add_item.add_argument("names", nargs="*", metavar="MOD_ID",
                          help="needed if the item holds several mods or is not public")
    add(mods, "install", do_change_mods, "copy mods from folders to the server and enable them", restart=True
        ).add_argument("names", nargs="+", metavar="FOLDER")
    for name, text in (("enable", "enable mods that are already on the server"),
                       ("disable", "disable mods, but keep them on the server"),
                       ("remove", "disable mods and delete local ones from the server")):
        add(mods, name, do_change_mods, text, restart=True).add_argument(
            "names", nargs="+", metavar="ID", help="Workshop ID or Mod ID")
    add(mods, "order", do_change_mods, "load these mods first, in this order", restart=True).add_argument(
        "names", nargs="+", metavar="MOD_ID")
    return top


def run(argv=None):
    args = parser().parse_args(argv)
    try:
        args.action(profile.load(args.server), args)
    except Problem as problem:
        sys.exit(f"pz-server: {problem}")
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
