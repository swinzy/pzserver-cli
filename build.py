#!/usr/bin/env python3
"""Builds dist/pz-server: the whole tool as one file that Python runs directly."""
import shutil
import tempfile
import zipapp
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET = HERE / "dist" / "pz-server"

with tempfile.TemporaryDirectory() as temp:
    shutil.copytree(HERE / "pzserver", Path(temp) / "pzserver", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(HERE / "pzserver" / "__main__.py", temp)
    shutil.copy(HERE / "LICENSE", temp)
    TARGET.parent.mkdir(exist_ok=True)
    zipapp.create_archive(temp, TARGET, interpreter="/usr/bin/env python3", compressed=True)
print(TARGET)
