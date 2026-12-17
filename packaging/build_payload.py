"""Gather what the launcher carries into the root folder: the app code, its lockfile, VERSION and uv.

    python packaging/build_payload.py --version v1.3.0 --uv path/to/uv[.exe] --out build/payload
"""

import argparse
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parent.parent
_SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--uv", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)

    if args.out.exists():
        shutil.rmtree(args.out)
    app = args.out / "app"
    shutil.copytree(REPO / "backend", app / "backend", ignore=_SKIP)
    shutil.copytree(REPO / "desktop", app / "desktop", ignore=_SKIP)  # backend.updates uses desktop.update
    shutil.copytree(REPO / "frontend" / "dist", app / "frontend" / "dist")
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy2(REPO / name, app / name)
    (app / "VERSION").write_text(args.version, encoding="utf-8")
    (args.out / "uv").mkdir(parents=True)
    shutil.copy2(args.uv, args.out / "uv" / args.uv.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
