import sqlite3

import pytest
from conftest import TASKS

from t2harness.taskrunner.grader import bind_sql, compare_expect, grade_task, run_check
from t2harness.taskrunner.tasks import (
    InputError,
    find_task,
    inputs_for,
    load_inputs,
    render_instruction,
)
from t2harness.util import copy_sqlite

INPUTS = TASKS / "inputs" / "public_inputs.json"


def _apply(db, statements):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        for s in statements:
            conn.execute(s)
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------------- binding


def test_bind_sql_rewrites_dotted_params_outside_strings():
    sql = "SELECT COUNT(*) FROM t WHERE a = :x.y AND b = 'lit:not.param' AND c = :z"
    bound, params = bind_sql(sql, {"x": {"y": "v1"}, "z": 3})
    assert bound == "SELECT COUNT(*) FROM t WHERE a = ? AND b = 'lit:not.param' AND c = ?"
    assert params == ["v1", 3]


def test_bind_sql_missing_input():
    with pytest.raises(InputError):
        bind_sql("SELECT :a.b", {"a": {}})


def test_bind_sql_bools_and_reuse():
    bound, params = bind_sql("SELECT :f, :f", {"f": True})
    assert bound == "SELECT ?, ?" and params == [1, 1]


# ----------------------------------------------------------------------------- expect forms


@pytest.mark.parametrize(
    "expect,actual,baseline,ok",
    [
        (1, 1, None, True),
        (1, 2, None, False),
        (2000.0, 2000, None, True),
        ("Paid", "Paid", None, True),
        ("Paid", None, None, False),
        (None, None, None, True),
        (True, 1, None, True),
        ({"baseline_plus": 1}, 14, 13, True),
        ({"baseline_plus": -1}, 12, 13, True),
        ({"baseline_plus": 1}, 13, 13, False),
        ({"gte": 3}, 3, None, True),
        ({"gte": 3}, 2, None, False),
        ({"lte": 3}, 3, None, True),
        ({"lte": 3}, None, None, False),
        ({"one_of": ["Open", "Paid"]}, "Paid", None, True),
        ({"one_of": [1, 2]}, 3, None, False),
        ({"approx": 0, "tol": 0.005}, 0.004, None, True),
        ({"approx": 10, "tol": 0.01}, 10.02, None, False),
    ],
)
def test_compare_expect(expect, actual, baseline, ok):
    assert compare_expect(expect, actual, baseline)[0] is ok


def test_run_check_reports_sql_error(base_db):
    conn = sqlite3.connect(f"file:{base_db.as_posix()}?mode=ro", uri=True)
    r = run_check("bad", "SELECT nope FROM customers", 1, conn, conn, {})
    assert not r.passed and "sql error" in r.detail
    r = run_check("count", "SELECT COUNT(*) FROM customers", {"baseline_plus": 0}, conn, conn, {})
    assert r.passed and r.actual == 12
    conn.close()


# ----------------------------------------------------------------------------- end-to-end on tasks


def _simulate(task_id, base_db, tmp_path, statements):
    task = find_task(task_id, TASKS / "public")
    inputs = inputs_for(task, load_inputs(INPUTS))
    baseline = copy_sqlite(base_db, tmp_path / f"{task_id}-baseline.sqlite")
    _apply(baseline, task.setup_sql)
    after = copy_sqlite(baseline, tmp_path / f"{task_id}-after.sqlite")
    _apply(after, [s.format(**_flat(inputs)) for s in statements])
    return task, grade_task(task, after, baseline, inputs)


def _flat(inputs, prefix=""):
    out = {}
    for k, v in inputs.items():
        if isinstance(v, dict):
            out.update(_flat(v, f"{prefix}{k}_"))
        else:
            out[f"{prefix}{k}"] = v
    return out


def test_untouched_baseline_fails_every_task(base_db, tmp_path):
    for task_file in sorted((TASKS / "public").glob("T-*.yaml")):
        task, outcome = _simulate(task_file.stem, base_db, tmp_path, [])
        assert outcome.invariants_ok, task.id
        assert not outcome.passed, f"{task.id} passes on the untouched baseline"


def test_t001_correct_edit_passes(base_db, tmp_path):
    task, outcome = _simulate(
        "T-001",
        base_db,
        tmp_path,
        [
            "INSERT INTO contacts (customer_id, first_name, last_name, title, email, phone, is_primary, active) "
            "VALUES (1, '{contact_first_name}', '{contact_last_name}', '{contact_title}', '{contact_email}', '{contact_phone}', 0, 1)"
        ],
    )
    assert outcome.passed, outcome.to_dict()


def test_t001_collateral_change_fails_invariants(base_db, tmp_path):
    task, outcome = _simulate(
        "T-001",
        base_db,
        tmp_path,
        [
            "INSERT INTO contacts (customer_id, first_name, last_name, title, email, phone, is_primary, active) "
            "VALUES (1, '{contact_first_name}', '{contact_last_name}', '{contact_title}', '{contact_email}', '{contact_phone}', 0, 1)",
            "UPDATE customers SET notes = 'touched' WHERE id = 1",
        ],
    )
    assert outcome.checks_ok and not outcome.invariants_ok
    assert outcome.invariant_violations[0].startswith("customers:")


def test_t008_python_grader_totals(base_db, tmp_path):
    # 25 x 38.50 + 2 x 215 x 0.9 + 300 x 1.85 = 1904.50 ; tax 133.32 ; total 2037.82
    stmts = [
        "INSERT INTO orders (id, order_no, customer_id, contact_id, ship_to_address_id, status, po_number, priority, order_date, subtotal, tax, total, created_by, submitted_at, created_at, updated_at) "
        "VALUES (900, 'SO-2026-00900', 7, 7, 14, 'Submitted', '{order_po_number}', 'Normal', '2026-09-07', 1904.50, 133.32, 2037.82, 2, '2026-09-07 10:00:00', '2026-09-07 09:00:00', '2026-09-07 10:00:00')",
        "INSERT INTO order_lines (order_id, line_no, part_id, qty, unit_price, discount_pct, line_total, qty_shipped) VALUES (900, 1, 3, 25, 38.50, 0, 962.50, 0)",
        "INSERT INTO order_lines (order_id, line_no, part_id, qty, unit_price, discount_pct, line_total, qty_shipped) VALUES (900, 2, 9, 2, 215.00, 10, 387.00, 0)",
        "INSERT INTO order_lines (order_id, line_no, part_id, qty, unit_price, discount_pct, line_total, qty_shipped) VALUES (900, 3, 8, 300, 1.85, 0, 555.00, 0)",
    ]
    task, outcome = _simulate("T-008", base_db, tmp_path, stmts)
    assert outcome.passed, outcome.to_dict()
    names = [c.name for c in outcome.checks]
    assert "order tax (7%)" in names and "total is 2037.82" in names
    # wrong tax rounding is caught
    task, outcome = _simulate(
        "T-008",
        base_db,
        tmp_path,
        [*stmts, "UPDATE orders SET tax = 133.31, total = 2037.81 WHERE id = 900"],
    )
    assert not outcome.passed
    failed = {c.name for c in outcome.checks if not c.passed}
    assert "order tax (7%)" in failed


def test_t016_full_balance_payment(base_db, tmp_path):
    stmts = [
        "INSERT INTO payments (invoice_id, amount, method, paid_on, reference, recorded_by, created_at) "
        "VALUES (2, 2145.80, '{payment_method}', '{payment_paid_on_iso}', '{payment_reference}', 4, '2026-09-07 10:00:00')",
        "UPDATE invoices SET balance = 0, status = 'Paid' WHERE id = 2",
    ]
    task, outcome = _simulate("T-016", base_db, tmp_path, stmts)
    assert outcome.passed, outcome.to_dict()
    stmts_short = [s.replace("2145.80", "2000.00") for s in stmts[:1]] + [
        "UPDATE invoices SET balance = 145.80 WHERE id = 2"
    ]
    task, outcome = _simulate("T-016", base_db, tmp_path, stmts_short)
    assert not outcome.passed


def test_t030_undo_with_setup_sql(base_db, tmp_path):
    task = find_task("T-030", TASKS / "public")
    assert task.setup_sql and task.category == "undo"
    stmts = [
        "UPDATE parts SET on_hand_qty = 40 WHERE id = 1",
        "INSERT INTO stock_adjustments (part_id, delta, reason, note, user_id, created_at) VALUES (1, 5, 'Correction', '{stock_note}', 1, '2026-09-07 10:00:00')",
        "UPDATE customers SET status = 'Active', hold_reason = NULL WHERE id = 9",
    ]
    task, outcome = _simulate("T-030", base_db, tmp_path, stmts)
    assert outcome.passed, outcome.to_dict()


def test_render_instruction_uses_inputs():
    task = find_task("T-007", TASKS / "public")
    inputs = inputs_for(task, load_inputs(INPUTS))
    text = render_instruction(task.instruction, inputs)
    assert inputs["customer"]["name"] in text and "{{" not in text
    with pytest.raises(InputError):
        render_instruction("{{missing.path}}", {})
