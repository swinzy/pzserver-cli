"""Makes the single file that Python runs directly: for dist/, and for other machines."""
import shutil
import tempfile
import zipapp
from pathlib import Path

HERE = Path(__file__).resolve().parent


def write_single_file(target):
    """target: an open binary file."""
    if HERE.parent.is_file():  # this program runs from one already
        with open(HERE.parent, "rb") as file:
            shutil.copyfileobj(file, target)
        return
    with tempfile.TemporaryDirectory(prefix="pz-server-") as temp:
        shutil.copytree(HERE, Path(temp) / "pzserver", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(HERE / "__main__.py", temp)
        shutil.copy(HERE.parent / "LICENSE", temp)  # has to go with every copy
        zipapp.create_archive(temp, target, interpreter="/usr/bin/env python3", compressed=True)
