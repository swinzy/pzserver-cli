#!/usr/bin/env python3
"""Builds dist/pz-server, or the file that is named: the whole tool as one file that Python runs directly."""
import os
import shutil
import sys
import tempfile
import zipapp
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE / "dist" / "pz-server"

with tempfile.TemporaryDirectory() as temp:
    shutil.copytree(HERE / "pzserver", Path(temp) / "pzserver", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(HERE / "pzserver" / "__main__.py", temp)
    shutil.copy(HERE / "LICENSE", temp)
    TARGET.parent.mkdir(exist_ok=True)
    # Swapped in at the end, so that a running copy never sees half a file.
    new = TARGET.with_name(f"{TARGET.name}.{os.getpid()}")
    zipapp.create_archive(temp, new, interpreter="/usr/bin/env python3", compressed=True)
    new.replace(TARGET)
print(TARGET)
