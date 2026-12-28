#!/usr/bin/env python3
"""Tests the package with a real game server: tests/real_game.py PROGRAM NEW_FOLDER PORT

PROGRAM is an installed server. Its data goes into NEW_FOLDER, which must not exist yet. Steam is off.
"""
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import make_mod  # noqa: E402
from pzserver import Problem, Process, Server  # noqa: E402

program, folder, port = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
folder.mkdir(parents=True)
password = secrets.token_urlsafe(12)
control = Process(program, folder / "data", "real", folder / "state", port, port + 1, steam=False)
server = Server(program, folder / "data", "real", control=control)


def step(text, start=[time.monotonic()]):
    print(f"{time.monotonic() - start[0]:6.1f} s  {text}", flush=True)


def snapshot():
    return {p: (p.lstat().st_size, p.lstat().st_mtime_ns) for p in program.rglob("*") if not p.is_dir()}


before = snapshot()
ini = server.ini(create=True)
for key, value in (("RCONPort", "0"), ("UPnP", "false"), ("Public", "false"), ("Open", "true"),
                   ("PauseEmpty", "false")):
    ini.set(key, value, create=True)
ini.save()
server.add_local(make_mod(folder / "source/TestMod", "Test Mod"))
try:
    try:
        control.start(240)
        raise SystemExit("FAILED: started without an admin password")
    except Problem as problem:
        assert "admin password" in str(problem), problem
    step("a new server without an admin password is refused and stopped")
    control.start(240, password)
    step("started; the admin password went in through the console")
    log = control.read_log()
    arguments = Path(f"/proc/{control.pid()}/cmdline").read_text()
    assert password not in arguments, "the password is in the arguments"
    leaks = [p.relative_to(folder) for p in folder.rglob("*")
             if p.is_file() and password.encode() in p.read_bytes()]
    assert not leaks, f"the password is in {leaks}"
    step("the password is neither in the arguments nor in any file")
    assert "Test Mod" in log, "the mod is not in the log"
    step(f"the mod with a space in its ID: {next(x for x in log.splitlines() if 'Test Mod' in x).strip()[:120]}")
    control.send("players")
    time.sleep(3)
    assert "Players connected" in control.read_log()
    step("console command answered")
    assert control.stop(120) == "quit"
    step("stopped with quit")
    sandbox = server.sandbox()
    print(f"          {len(sandbox.items())} sandbox options, {len(server.ini().items())} ini settings")
    sandbox.set("ZombieLore.Speed", 3)
    sandbox.save()
    ini = server.ini()
    ini.set("MaxPlayers", "7")
    ini.save()
    control.start(240)
    step("started again, without a password")
    assert control.stop(120) == "quit"
    assert server.sandbox().get("ZombieLore.Speed") == 3 and server.ini().get("MaxPlayers") == "7"
    assert server.mods() == ["Test Mod"]
    step("the settings are still there after the server rewrote its files")
finally:
    if control.is_running():
        control.stop(60, force=True)
after = snapshot()
changed = sorted(str(p.relative_to(program)) for p in before.keys() | after.keys() if before.get(p) != after.get(p))
step(f"files changed in the program folder: {', '.join(changed) or 'none'}")
