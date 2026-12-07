import hashlib
import json
import subprocess
import sys

import yaml
from conftest import FIXTURES, TASKS

from t2harness.taskrunner.lint import EXPECTED_DISTRIBUTION, lint_tasks
from t2harness.taskrunner.tasks import load_tasks

INPUTS = TASKS / "inputs" / "public_inputs.json"
GEN = TASKS / "inputs" / "gen_inputs.py"


def test_all_public_tasks_lint_clean(base_db):
    issues, summary = lint_tasks(TASKS / "public", base_db=base_db, inputs_path=INPUTS)
    errors = [str(i) for i in issues if i.level == "error"]
    assert not errors, "\n".join(errors)
    assert summary["tasks"] == 30
    assert summary["distribution"] == EXPECTED_DISTRIBUTION
    assert [str(i) for i in issues if i.level == "warning"] == []


def test_task_ids_contiguous_and_roles_allowed():
    tasks = load_tasks(TASKS / "public")
    assert [t.id for t in tasks] == [f"T-{i:03d}" for i in range(1, 31)]
    for t in tasks:
        assert t.snapshot == "base"
        assert 30 <= t.timeout_s <= 1800
        assert t.touches, t.id


def test_lint_catches_broken_task(base_db, tmp_path):
    src = yaml.safe_load((TASKS / "public" / "T-001.yaml").read_text(encoding="utf-8"))
    src["oracle"]["checks"][0]["sql"] = "SELECT COUNT(*) FROM no_such_table"
    src["oracle"]["checks"].append({"name": "always true", "sql": "SELECT 1", "expect": 1})
    src["touches"] = ["contacts", "users"]
    src["instruction"] = "Use {{contact.nickname}}"
    (tmp_path / "T-001.yaml").write_text(yaml.safe_dump(src), encoding="utf-8")
    trivial = dict(src)
    trivial["id"] = "T-002"
    trivial["instruction"] = "Nothing to do here"
    trivial["inputs_ref"] = None
    trivial["oracle"] = {
        "checks": [{"name": "always true", "sql": "SELECT 1", "expect": 1}],
        "python": None,
    }
    (tmp_path / "T-002.yaml").write_text(yaml.safe_dump(trivial), encoding="utf-8")
    (tmp_path / "T-003.yaml").write_text("id: T-003\ntitle: x\n", encoding="utf-8")
    issues, summary = lint_tasks(tmp_path, base_db=base_db, inputs_path=INPUTS)
    msgs = [str(i) for i in issues]
    assert any("no_such_table" in m for m in msgs)
    assert any("contact.nickname" in m or "input path" in m for m in msgs)
    assert any("passes on the untouched baseline" in m and "T-002" in m for m in msgs)
    assert any("schema" in m and "T-003" in m for m in msgs)
    assert summary["errors"] >= 4


def test_inputs_golden_hash_and_reproducible():
    committed = INPUTS.read_bytes()
    golden = (FIXTURES / "public_inputs.sha256").read_text().strip()
    assert hashlib.sha256(committed).hexdigest() == golden, (
        "public_inputs.json changed: regenerate + update the golden hash"
    )
    fresh = subprocess.run(
        [sys.executable, str(GEN), "--stdout"], capture_output=True, check=True
    ).stdout
    assert fresh.replace(b"\r\n", b"\n") == committed
    heldout = subprocess.run(
        [sys.executable, str(GEN), "--heldout", "--stdout"], capture_output=True, check=True
    ).stdout
    assert heldout != fresh
    doc = json.loads(heldout)
    assert doc["meta"]["seed"] == 991 and set(doc["tasks"]) == set(json.loads(fresh)["tasks"])


def test_inputs_have_no_collisions(base_db):
    sys.path.insert(0, str(TASKS / "inputs"))
    import gen_inputs

    doc = gen_inputs.generate(777)
    gen_inputs.check_collisions(doc["tasks"])  # asserts internally
    assert gen_inputs.check_db(doc["tasks"], base_db) == []
    names = [
        t["customer"]["name"]
        for t in doc["tasks"].values()
        if "customer" in t and "name" in t["customer"]
    ]
    assert len(names) == len(set(names)) == 2
    assert all(n not in gen_inputs.FIXTURE_CUSTOMERS for n in names)
    every = json.dumps(doc)
    assert "PO-77821" not in every and "Dana Whitcomb" not in every
    # every task with placeholders has its inputs, and dates have iso twins
    for t in load_tasks(TASKS / "public"):
        if t.inputs_ref:
            assert t.inputs_ref in doc["tasks"], t.id
    for tid, inp in doc["tasks"].items():
        for group in inp.values():
            for k, v in group.items():
                if k.endswith("_date") or k == "paid_on":
                    assert len(v) == 10 and v[2] == "/" and v[5] == "/", (tid, k, v)
                    assert group[f"{k}_iso"] == f"{v[6:]}-{v[:2]}-{v[3:5]}"
