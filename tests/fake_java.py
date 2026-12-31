#!/usr/bin/env python3
"""Stands in for the game server: same arguments, prompts and log lines."""
import os
import signal
import sys
import time
from pathlib import Path

data = Path(next(a for a in sys.argv if a.startswith("-cachedir=")).partition("=")[2])
name = sys.argv[sys.argv.index("-servername") + 1]
PREFIX = "LOG  : General      f:0 st:301,386,004> "
mode = os.environ.get("FAKE_MODE", "")
print("args", " ".join(sys.argv[1:]), flush=True)
if mode == "crash":
    sys.exit("Exception: broken")
db = data / "db" / f"{name}.db"
if not db.exists():
    print("User 'admin' not found, creating it ", flush=True)
    print(PREFIX + "Enter new administrator password: ", flush=True)
    first = sys.stdin.readline()
    print(PREFIX + "Confirm the password: ", flush=True)
    while sys.stdin.readline() != first:
        print(PREFIX + "Wrong password, confirm the password: ", flush=True)
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_text(first)
if mode == "slow":
    time.sleep(1.5)
print(PREFIX + "*** SERVER STARTED ****", flush=True)
if mode == "stuck":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
for line in sys.stdin:
    print("command", line.strip(), flush=True)
    if line.strip() == "players":
        players = data / "players"  # a test can change it while the server runs
        number = players.read_text() if players.exists() else os.environ.get("FAKE_PLAYERS", "0")
        if number:
            print(f"Players connected ({number}): ", flush=True)
    if line.strip() == "save":
        print("World saved", flush=True)  # the real server says this before it begins
        time.sleep(0.5)
        for save in data.glob("Saves/Multiplayer/*"):
            (save / "saved.bin").write_text("saved")
        print("Saving took 1.0 ms", flush=True)
    if line.strip() == "quit" and mode != "stuck":
        ini = data / "Server" / f"{name}.ini"
        if ini.exists():
            ini.write_text(ini.read_text())  # the real server rewrites it too
        break
