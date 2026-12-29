#!/usr/bin/env python3
"""Tests backups with a real game server: tests/real_backup.py PROGRAM NEW_FOLDER PORT [rcon]

PROGRAM is an installed server. Everything else goes into NEW_FOLDER, which must not exist yet. Steam is off.
"""
import hashlib
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
program, folder, port = Path(sys.argv[1]), Path(sys.argv[2]).resolve(), int(sys.argv[3])
folder.mkdir(parents=True)
os.environ.update(XDG_CONFIG_HOME=str(folder / "config"), XDG_STATE_HOME=str(folder / "state"),
                  XDG_DATA_HOME=str(folder / "share"), PZ_ADMIN_PASSWORD=secrets.token_urlsafe(12))
data = folder / "share/pz-server/real"
save = data / "Saves/Multiplayer/real"
began = time.monotonic()


def tool(*args, ok=True):
    done = subprocess.run([sys.executable, "-B", "-m", "pzserver", *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(f"{time.monotonic() - began:6.1f} s  {' '.join(args)}\n    " + done.stdout.strip().replace("\n", "\n    "), flush=True)
    assert (done.returncode == 0) == ok
    return done.stdout


def world():
    return {str(p.relative_to(save)): hashlib.sha256(p.read_bytes()).hexdigest() for p in save.rglob("*") if p.is_file()}


tool("servers", "create", "real", "--program", str(program), "--port", str(port), "--udp-port", str(port + 1),
     "--memory", "4g", "--steam", "false")
try:
    tool("start")
    if "rcon" in sys.argv:
        tool("stop")  # RCON needs a password in the ini, which the first start made
        tool("servers", "edit", "real", "console", "rcon")
        subprocess.run([sys.executable, "-B", "-m", "pzserver", "config", "set", "RCONPassword",
                        secrets.token_urlsafe(12)], cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
        tool("start")
    tool("config", "set", "PVP", "false", "-r")
    live = tool("backups", "create").split("Backup ")[1].split()[0]
    tool("stop")
    before = world()
    exact = tool("backups", "create").split("Backup ")[1].split()[0]
    tool("config", "set", "PVP", "true")
    (save / "map_meta.bin").write_bytes(b"broken")
    tool("backups", "restore", exact, "--yes")
    assert world() == before
    assert tool("config", "get", "PVP").strip() == "false"
    tool("backups", "restore", live, "--yes", "-r")
    log = (data / "server-console.txt").read_text("utf-8", "replace")
    print("    errors in the log:", [line for line in log.splitlines() if line.startswith("ERROR")][:8])
    tool("backups", "list")
    tool("stop")
finally:
    subprocess.run([sys.executable, "-m", "pzserver", "stop", "--force"], cwd=ROOT, stdout=subprocess.DEVNULL)
