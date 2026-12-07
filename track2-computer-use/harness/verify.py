"""Verify the harness.

python verify.py --quick   # pytest (unit + stub end-to-end), < ~60 s
python verify.py --full    # quick + `t2 tasks lint` over the public task set
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--full", action="store_true")
    args = ap.parse_args()
    env_args = ["-q", "-p", "no:cacheprovider", str(HERE / "tests")]
    if not args.full:
        env_args += ["-m", "not slow"]
    rc = subprocess.run([sys.executable, "-m", "pytest", *env_args], cwd=HERE).returncode
    if rc != 0:
        return rc
    if args.full:
        rc = subprocess.run(
            [
                sys.executable,
                "-m",
                "t2harness.cli",
                "tasks",
                "lint",
                str(HERE.parent / "tasks" / "public"),
            ],
            cwd=HERE,
        ).returncode
    return rc


if __name__ == "__main__":
    sys.exit(main())
