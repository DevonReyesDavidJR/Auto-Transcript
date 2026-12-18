"""Putting finished files where the person keeps them."""
import os
from pathlib import Path
import shutil


def place(src: Path, dest: Path) -> None:
    """Copy src to dest by way of dest.part, so a copy cut short (a full disk, a removed drive) never sits
    under the final name."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        shutil.copyfile(src, part)
        os.replace(part, dest)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
