#!/usr/bin/env python3
"""Builds dist/pz-server, or the file that is named: the whole tool as one file that Python runs directly."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pzserver.single import write_single_file  # noqa: E402

TARGET = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE / "dist" / "pz-server"

TARGET.parent.mkdir(exist_ok=True)
# Swapped in at the end, so that a running copy never sees half a file.
new = TARGET.with_name(f"{TARGET.name}.{os.getpid()}")
with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o777), "wb") as file:
    write_single_file(file)
new.replace(TARGET)
print(TARGET)
