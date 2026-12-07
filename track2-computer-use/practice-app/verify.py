"""Verify the practice app.

    python verify.py --quick   # seed determinism, pytest (minus slow), answer-key build + schema validation
    python verify.py --full    # everything above plus the Playwright crawl (answer key vs live app)

Exit code 0 on success, 1 on failure. Discovered by scripts/verify_all.py.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCHEMA = ROOT / "harness" / "schemas" / "answer-key.schema.json"
KEY = ROOT / "answer-key" / "generated" / "meridian.map.json"


def step(name: str):
    print(f"\n=== {name} ===", flush=True)


def check_seed() -> bool:
    step("seed determinism")
    from meridian.config import PACKAGE_DIR
    from meridian.seed.generate import generate

    manifest_path = PACKAGE_DIR / "data" / "snapshots" / "seed_manifest.json"
    if not manifest_path.exists():
        print("seed_manifest.json missing; run `meridian seed`")
        return False
    committed = json.loads(manifest_path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as d:
        fresh = generate(Path(d))
    if fresh["sha256"] != committed["sha256"]:
        bad = [t for t in fresh["sha256"] if fresh["sha256"][t] != committed["sha256"].get(t)]
        print(f"per-table hashes differ from the committed manifest: {bad}")
        if fresh.get("faker_version") != committed.get("faker_version"):
            print(
                f"(Faker {fresh.get('faker_version')} installed, manifest generated with {committed.get('faker_version')})"
            )
        return False
    print(
        f"OK: {sum(fresh['counts'].values())} rows in {len(fresh['counts'])} tables match the committed manifest"
    )
    return True


def check_pytest(full: bool) -> bool:
    step("pytest" + (" (including slow crawl)" if full else " (minus slow)"))
    args = [sys.executable, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"]
    if not full:
        args += ["-m", "not slow"]
    proc = subprocess.run(args, cwd=HERE)
    return proc.returncode == 0


def check_answer_key() -> bool:
    step("answer key build + schema validation")
    import jsonschema

    from meridian.answerkey.builder import build_answer_key

    key = build_answer_key()
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(key)
    c = key["meta"]["counts"]
    print(
        f"OK: {c['pages']} pages, {c['states']} states, {c['elements']} elements, {c['edges']} edges; schema valid"
    )
    if KEY.exists():
        committed = json.loads(KEY.read_text(encoding="utf-8"))
        a = {**committed, "meta": {**committed["meta"], "generated_at": None}}
        b = {**key, "meta": {**key["meta"], "generated_at": None}}
        if a != b:
            print(f"committed key {KEY} is stale: run `meridian answer-key build`")
            return False
        print("OK: committed meridian.map.json matches a fresh build")
    else:
        print(f"note: {KEY} not found (run `meridian answer-key build`)")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--full", action="store_true")
    args = ap.parse_args()
    full = bool(args.full)
    started = time.time()
    results = {
        "seed": check_seed(),
        "answer-key": check_answer_key(),
        "pytest": check_pytest(full),
    }
    print("\n" + "-" * 50)
    for k, v in results.items():
        print(f"{k:<12} {'PASS' if v else 'FAIL'}")
    print(f"total {time.time() - started:.1f}s")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
