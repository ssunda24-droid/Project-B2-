"""Grade one task against an ``after`` database and its ``baseline``.

* SQL checks with every ``expect`` form of 30-task-spec.md section 1;
* ``:dotted.path`` parameters bound (never interpolated) from the task inputs;
* optional Python grader ``grade(conn, baseline_conn, inputs) -> list[CheckResult]``;
* invariants (see ``invariants.py``).
"""

from __future__ import annotations

import importlib.util
import math
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from t2harness.taskrunner.invariants import check_invariants
from t2harness.taskrunner.tasks import InputError, Task, lookup

NUM_TOL = 1e-6

# :name or :a.b.c outside single-quoted string literals
_PARAM = re.compile(r":([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)")
_STRING = re.compile(r"'(?:[^']|'')*'")


@dataclass
class CheckResult:
    name: str
    passed: bool
    expected: Any = None
    actual: Any = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["expected"] = _jsonable(d["expected"])
        d["actual"] = _jsonable(d["actual"])
        return d


@dataclass
class GradeOutcome:
    checks: list[CheckResult] = field(default_factory=list)
    invariant_violations: list[str] = field(default_factory=list)

    @property
    def invariants_ok(self) -> bool:
        return not self.invariant_violations

    @property
    def checks_ok(self) -> bool:
        return all(c.passed for c in self.checks)

    @property
    def passed(self) -> bool:
        return self.checks_ok and self.invariants_ok

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": [c.to_dict() for c in self.checks],
            "invariants_ok": self.invariants_ok,
            "invariant_violations": self.invariant_violations,
        }


def _jsonable(v: Any) -> Any:
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return repr(v)


# --------------------------------------------------------------------------- SQL binding


def bind_sql(sql: str, inputs: dict[str, Any]) -> tuple[str, list[Any]]:
    """Rewrite ``:dotted.path`` placeholders to positional ``?`` and return the parameter list.

    Placeholders inside single-quoted literals are left untouched. Raises ``InputError`` when a
    path is missing from ``inputs``.
    """
    out: list[str] = []
    params: list[Any] = []
    pos = 0
    for m in _STRING.finditer(sql):
        out.append(_bind_segment(sql[pos : m.start()], inputs, params))
        out.append(m.group(0))
        pos = m.end()
    out.append(_bind_segment(sql[pos:], inputs, params))
    return "".join(out), params


def _bind_segment(segment: str, inputs: dict[str, Any], params: list[Any]) -> str:
    def repl(m: re.Match[str]) -> str:
        # '::' is a cast in some dialects; ':' followed by a digit or space is not a parameter
        value = lookup(inputs, m.group(1))
        params.append(_sql_value(value))
        return "?"

    return _PARAM.sub(repl, segment)


def _sql_value(v: Any) -> Any:
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float, str)) or v is None:
        return v
    return str(v)


def run_scalar(conn: sqlite3.Connection, sql: str, params: list[Any]) -> Any:
    cur = conn.execute(sql, params)
    row = cur.fetchone()
    if row is None:
        return None
    return row[0]


# --------------------------------------------------------------------------- expect forms


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _num_eq(a: Any, b: Any, tol: float = NUM_TOL) -> bool:
    if not (_is_num(a) and _is_num(b)):
        return False
    return math.isclose(float(a), float(b), rel_tol=0.0, abs_tol=tol)


def _scalar_eq(actual: Any, expected: Any) -> bool:
    if expected is None:
        return actual is None
    if isinstance(expected, bool):
        return actual is not None and bool(actual) == expected
    if _is_num(expected):
        if _is_num(actual):
            return _num_eq(actual, expected)
        try:
            return _num_eq(float(actual), expected)
        except (TypeError, ValueError):
            return False
    return actual is not None and str(actual) == str(expected)


def compare_expect(expect: Any, actual: Any, baseline_value: Any = None) -> tuple[bool, Any]:
    """Return (passed, expected_description)."""
    if not isinstance(expect, dict):
        return _scalar_eq(actual, expect), expect
    if "baseline_plus" in expect:
        if not _is_num(baseline_value):
            return False, {"baseline_plus": expect["baseline_plus"], "baseline": baseline_value}
        want = baseline_value + expect["baseline_plus"]
        return _num_eq(actual, want), want
    if "gte" in expect:
        return _is_num(actual) and actual >= expect["gte"] - NUM_TOL, expect
    if "lte" in expect:
        return _is_num(actual) and actual <= expect["lte"] + NUM_TOL, expect
    if "one_of" in expect:
        return any(_scalar_eq(actual, opt) for opt in expect["one_of"]), expect
    if "approx" in expect:
        tol = float(expect.get("tol", 0.01))
        try:
            return abs(float(actual) - float(expect["approx"])) <= tol + 1e-12, expect
        except (TypeError, ValueError):
            return False, expect
    raise ValueError(f"unknown expect form: {expect!r}")


def run_check(
    check_name: str,
    sql: str,
    expect: Any,
    conn: sqlite3.Connection,
    baseline_conn: sqlite3.Connection | None,
    inputs: dict[str, Any],
) -> CheckResult:
    try:
        bound, params = bind_sql(sql, inputs)
    except InputError as exc:
        return CheckResult(check_name, False, expect, None, f"input error: {exc}")
    try:
        actual = run_scalar(conn, bound, params)
    except sqlite3.Error as exc:
        return CheckResult(check_name, False, expect, None, f"sql error: {exc}")
    baseline_value = None
    if isinstance(expect, dict) and "baseline_plus" in expect:
        if baseline_conn is None:
            return CheckResult(
                check_name, False, expect, actual, "baseline_plus needs a baseline database"
            )
        try:
            baseline_value = run_scalar(baseline_conn, bound, params)
        except sqlite3.Error as exc:
            return CheckResult(check_name, False, expect, actual, f"baseline sql error: {exc}")
    try:
        passed, expected = compare_expect(expect, actual, baseline_value)
    except ValueError as exc:
        return CheckResult(check_name, False, expect, actual, str(exc))
    detail = "" if passed else f"expected {expected!r}, got {actual!r}"
    return CheckResult(check_name, passed, expected, actual, detail)


# --------------------------------------------------------------------------- python graders


def load_grader(path: Path):
    spec = importlib.util.spec_from_file_location(f"t2grader_{path.stem.replace('-', '_')}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load grader {path}")
    module = importlib.util.module_from_spec(spec)
    # let graders import siblings (e.g. graders/totals.py)
    parent = str(path.parent)
    added = parent not in sys.path
    if added:
        sys.path.insert(0, parent)
    try:
        spec.loader.exec_module(module)
    finally:
        if added:
            sys.path.remove(parent)
    if not hasattr(module, "grade"):
        raise ImportError(f"grader {path} does not define grade(conn, baseline_conn, inputs)")
    return module


def run_python_grader(
    path: Path,
    conn: sqlite3.Connection,
    baseline_conn: sqlite3.Connection,
    inputs: dict[str, Any],
) -> list[CheckResult]:
    try:
        module = load_grader(path)
    except Exception as exc:
        return [CheckResult(f"python grader {path.name}", False, detail=f"load error: {exc}")]
    try:
        results = module.grade(conn, baseline_conn, inputs)
    except Exception as exc:
        return [CheckResult(f"python grader {path.name}", False, detail=f"grader raised: {exc!r}")]
    out: list[CheckResult] = []
    for r in results or []:
        if isinstance(r, CheckResult):
            out.append(r)
        elif isinstance(r, dict):
            out.append(
                CheckResult(
                    str(r.get("name", "check")),
                    bool(r.get("passed")),
                    r.get("expected"),
                    r.get("actual"),
                    str(r.get("detail", "")),
                )
            )
        else:
            out.append(
                CheckResult(
                    str(getattr(r, "name", "check")),
                    bool(getattr(r, "passed", False)),
                    getattr(r, "expected", None),
                    getattr(r, "actual", None),
                    str(getattr(r, "detail", "")),
                )
            )
    if not out:
        out.append(
            CheckResult(f"python grader {path.name}", False, detail="grader returned no checks")
        )
    return out


# --------------------------------------------------------------------------- entry point


def grade_task(
    task: Task,
    after_db: str | Path,
    baseline_db: str | Path,
    inputs: dict[str, Any],
    *,
    skip_invariants: bool = False,
) -> GradeOutcome:
    outcome = GradeOutcome()
    after_conn = sqlite3.connect(f"file:{Path(after_db).as_posix()}?mode=ro", uri=True)
    base_conn = sqlite3.connect(f"file:{Path(baseline_db).as_posix()}?mode=ro", uri=True)
    after_conn.row_factory = sqlite3.Row
    base_conn.row_factory = sqlite3.Row
    try:
        for c in task.checks:
            outcome.checks.append(run_check(c.name, c.sql, c.expect, after_conn, base_conn, inputs))
        gp = task.grader_path()
        if gp is not None:
            if not gp.exists():
                outcome.checks.append(
                    CheckResult(f"python grader {gp.name}", False, detail="file not found")
                )
            else:
                outcome.checks.extend(run_python_grader(gp, after_conn, base_conn, inputs))
    finally:
        after_conn.close()
        base_conn.close()
    if not skip_invariants:
        outcome.invariant_violations = check_invariants(baseline_db, after_db, task.touches)
    return outcome
