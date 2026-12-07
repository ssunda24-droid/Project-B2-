import copy
import json

import pytest

from t2harness import schemas
from t2harness.mapgrader import (
    element_key,
    grade,
    key_to_submission,
    load_key,
    normalize_name,
    role_class,
)
from t2harness.mapgrader.load import UrlExample, key_from_dict
from t2harness.mapgrader.report import render_markdown, write_reports
from t2harness.mapgrader.resolve import (
    FixtureLookupResolver,
    PatternSignatureResolver,
    build_resolver,
)


def _grade(key, sub, granularity="state", **kw):
    return grade(key, sub, granularity=granularity, resolver_mode="pattern", **kw)


# ----------------------------------------------------------------------------- normalisation


def test_normalize_and_role_class():
    assert normalize_name("  Customer  Name: *") == "customer name"
    assert normalize_name("Save") == "save"
    assert role_class("submit") == role_class("button") == role_class("link") == "action"
    assert role_class("textbox") == role_class("text") == role_class("password") == "text"
    assert role_class("combobox") == role_class("select")
    assert element_key("SUBMIT", "Sign In ") == ("action", "sign in")


# ----------------------------------------------------------------------------- key vs itself


def test_toyapp_key_validates_and_scores_1(toy_key_path):
    key = load_key(toy_key_path)
    sub = key_to_submission(key)
    schemas.validate("submission", sub)
    for g in ("page", "state"):
        r = _grade(key, sub, g)
        m = r.report["metrics"]
        assert r.map_score == 1.0, (g, m)
        assert m["state_recall"] == m["page_recall"] == 1.0
        assert m["element_recall"] == m["element_precision"] == 1.0
        assert m["transition_recall"] == m["transition_precision"] == 1.0
        assert m["over_split"] == m["under_split"] == 0
        assert m["purity"] == 1.0 and m["ari"] == 1.0
        assert m["mutation_label_accuracy"] == 1.0


def test_synthetic_key_validates_and_scores_1(synthetic_key):
    schemas.validate("answer-key", synthetic_key)
    key = key_from_dict(synthetic_key)
    assert len(key.page_nodes("admin")) == 30
    sub = key_to_submission(key)
    schemas.validate("submission", sub)
    for g in ("page", "state"):
        r = _grade(key, sub, g)
        assert r.map_score == 1.0, (g, r.report["metrics"])
    # fixture-only resolver also gives 1.0; pure pattern+signature (no fixtures) too
    r = grade(key, sub, granularity="state", resolver_mode="fixture")
    assert r.map_score == 1.0
    stripped = copy.deepcopy(synthetic_key)
    for n in stripped["nodes"]:
        n.pop("fixtures", None)
    r = grade(key_from_dict(stripped), sub, granularity="state", resolver_mode="pattern")
    assert r.report["metrics"]["state_recall"] == 1.0
    assert r.map_score == 1.0


# ----------------------------------------------------------------------------- perturbations


def test_drop_ten_percent_of_nodes(synthetic_key):
    key = key_from_dict(synthetic_key)
    ids = [n.id for n in key.page_nodes("admin")]
    dropped = {ids[3], ids[13], ids[23]}  # 3 of 30
    sub = key_to_submission(key, node_ids=[i for i in ids if i not in dropped] + ["_global"])
    r = _grade(key, sub, "state")
    m = r.report["metrics"]
    assert m["state_recall"] == pytest.approx(27 / 30)
    assert m["state_precision"] == 1.0
    assert m["element_recall"] < 1.0
    assert m["transition_recall"] < 1.0
    assert r.map_score < 1.0
    missed = [u["unit"] for u in r.report["state"]["units"] if not u["matched"]]
    assert set(missed) == dropped


def test_merge_all_statuses_of_one_page_is_under_split(synthetic_key):
    key = key_from_dict(synthetic_key)
    sub = key_to_submission(key)
    detail = [n for n in sub["nodes"] if n["id"].startswith("things.detail[")]
    assert len(detail) == 4
    merged = {
        "id": "things.detail",
        "url_examples": [u for n in detail for u in n["url_examples"]],
        "elements": [],
    }
    seen = set()
    for n in detail:
        for e in n["elements"]:
            k = (e["role"], e["name"])
            if k not in seen:
                seen.add(k)
                merged["elements"].append(e)
    sub["nodes"] = [n for n in sub["nodes"] if not n["id"].startswith("things.detail[")] + [merged]
    for e in sub["edges"]:
        for k in ("from", "to"):
            if e[k].startswith("things.detail["):
                e[k] = "things.detail"
    r = _grade(key, sub, "state")
    m = r.report["metrics"]
    assert m["under_split"] == 1
    assert m["state_recall"] == pytest.approx(27 / 30)
    assert m["purity"] < 1.0 and m["ari"] < 1.0
    assert m["element_recall"] < 1.0  # only the claimed state's elements count at state level ...
    rp = _grade(key, sub, "page")
    assert rp.report["metrics"]["page_recall"] == 1.0
    assert rp.report["metrics"]["under_split"] == 0  # ... but it is a clean page match
    assert rp.report["metrics"]["element_recall"] == 1.0  # with every element pooled at page level
    assert rp.report["metrics"]["ari"] == 1.0
    assert rp.map_score == 1.0


def test_add_five_fake_pages_lowers_precision(synthetic_key):
    key = key_from_dict(synthetic_key)
    sub = key_to_submission(key)
    for i in range(5):
        sub["nodes"].append(
            {
                "id": f"fake{i}",
                "url_examples": [{"url": f"/nowhere/{i}"}],
                "elements": [{"role": "link", "name": f"Fake {i}"}],
            }
        )
    r = _grade(key, sub, "state")
    m = r.report["metrics"]
    assert m["state_recall"] == 1.0
    assert m["state_precision"] == pytest.approx(30 / 35)
    assert m["element_precision"] < 1.0
    unresolved = [a for a in r.report["state"]["assignments"] if a["kind"] == "unresolved"]
    assert len(unresolved) == 5
    assert r.map_score == pytest.approx(
        1 - 0.15 * (1 - (30 / 35 + (1 - 5 / (r.page.element_totals["student_entries"])) + 1) / 3),
        abs=0.02,
    )


def test_over_split_duplicates(synthetic_key):
    key = key_from_dict(synthetic_key)
    sub = key_to_submission(key)
    dup = copy.deepcopy(next(n for n in sub["nodes"] if n["id"] == "things.list"))
    dup["id"] = "things.list.again"
    dup["url_examples"] = [{"url": "/things?page=99"}]
    sub["nodes"].append(dup)
    r = _grade(key, sub, "state")
    assert r.report["metrics"]["over_split"] == 1
    assert r.report["metrics"]["state_precision"] == pytest.approx(30 / 31)
    rp = _grade(key, sub, "page")
    assert rp.report["metrics"]["over_split"] == 1


# ----------------------------------------------------------------------------- resolvers


def test_fixture_lookup_query_subset_and_method(toy_key_path):
    key = load_key(toy_key_path)
    res = FixtureLookupResolver(key)
    assert (
        res.resolve(UrlExample("/items?status=archived&page=2"), set(), "admin")
        == "items.list[empty]"
    )
    assert res.resolve(UrlExample("/items?sort=title"), set(), "admin") == "items.list"
    assert (
        res.resolve(UrlExample("/login", method="POST", form={"username": "x"}), set(), "admin")
        == "auth.login[error]"
    )
    assert res.resolve(UrlExample("/items/2"), set(), "admin") == "items.detail[status=closed]"
    assert res.resolve(UrlExample("/items/999"), set(), "admin") is None


def test_pattern_signature_resolver(toy_key_path):
    key = load_key(toy_key_path)
    res = PatternSignatureResolver(key)
    closed = {element_key("button", "Reopen item"), element_key("link", "Back to list")}
    opened = {element_key("button", "Close item"), element_key("link", "Back to list")}
    assert res.resolve(UrlExample("/items/999"), closed, "admin") == "items.detail[status=closed]"
    assert res.resolve(UrlExample("/items/999"), opened, "admin") == "items.detail[status=open]"
    # no elements: falls back to the page's default state when one exists, else lexical
    assert res.resolve(UrlExample("/items?status=zzz"), set(), "admin") == "items.list"
    assert res.resolve(UrlExample("/does/not/exist"), set(), "admin") is None
    # method narrows candidates
    assert (
        res.resolve(UrlExample("/items/new", method="POST"), set(), "admin")
        == "items.form[mode=new,validation=error]"
    )
    assert res.resolve(UrlExample("/items/new"), set(), "admin") == "items.form[mode=new]"


def test_build_resolver_modes(toy_key_path):
    key = load_key(toy_key_path)
    assert build_resolver(key, mode="pattern").name == "fixture+pattern"
    assert build_resolver(key, mode="fixture").name == "fixture"
    auto = build_resolver(key, mode="auto")
    assert auto.name in ("fixture+pattern", "meridian+fixture+pattern")


# ----------------------------------------------------------------------------- sample submission


def test_sample_submission_report(toy_key_path, toy_submission_path, tmp_path):
    r = grade(toy_key_path, toy_submission_path, granularity="page", resolver_mode="pattern")
    m = r.report["metrics"]
    assert r.report["submission"]["team"] == "sample-team"
    assert m["page_recall"] == 1.0
    assert m["page_precision"] == pytest.approx(
        4 / 6
    )  # 4 pages + 1 over-split + 1 unresolved (stylesheet ignored)
    assert m["state_recall"] == 0.5  # error, empty, closed, validation-error states missed
    assert m["over_split"] == 1 and m["under_split"] == 0
    assert m["mutation_label_accuracy"] == pytest.approx(0.75)
    assert "/static/style.css" in r.report["ignored_urls"]
    kinds = {a["student_node"]: a["kind"] for a in r.report["page"]["assignments"]}
    assert (
        kinds["stylesheet"] == "ignored"
        and kinds["help"] == "unresolved"
        and kinds["items-page2"] == "over-split"
    )
    assert 0.80 < r.map_score < 0.90 and not r.report["meets_floor"]
    json_path, md_path = write_reports(r, tmp_path)
    doc = json.loads(json_path.read_text(encoding="utf-8"))
    assert doc["map_score"] == r.map_score
    md = md_path.read_text(encoding="utf-8")
    assert "items.detail" in md and "MISSED" not in md.split("## Nodes")[1].split("## Student")[0]
    assert "Missing transitions" in md
    assert render_markdown(r.report) == md
    rs = grade(toy_key_path, toy_submission_path, granularity="state", resolver_mode="pattern")
    assert rs.report["metrics"]["under_split"] == 2  # items (list+empty) and item (open+closed)
    assert rs.map_score < r.map_score


def test_global_node_in_submission(toy_key_path):
    key = load_key(toy_key_path)
    sub = key_to_submission(key)
    # student puts chrome in a node called "_global" (as key_to_submission does) -> matched once, not a page
    assert any(n["id"] == "_global" for n in sub["nodes"])
    r = _grade(key, sub, "state")
    assert r.report["state"]["global_elements"]["matched"] == 2
    kinds = {a["student_node"]: a["kind"] for a in r.report["state"]["assignments"]}
    assert kinds["_global"] == "global"


def test_role_filtering(synthetic_key):
    doc = copy.deepcopy(synthetic_key)
    for n in doc["nodes"]:
        if n["id"].startswith("reports."):
            n["roles"] = ["admin", "viewer"]
        elif n["id"] != "_global":
            n["roles"] = ["admin"]
        else:
            n["roles"] = []
    key = key_from_dict(doc)
    assert len(key.page_nodes("viewer")) == 3
    sub = key_to_submission(key, role="viewer")
    r = grade(key, sub, granularity="state", role="viewer", resolver_mode="pattern")
    assert r.report["state"]["true_units"] == 3
    assert r.map_score == 1.0


def test_schema_errors_are_reported(tmp_path, toy_key_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"meta": {"team": "x"}, "nodes": []}), encoding="utf-8")
    with pytest.raises(schemas.SchemaError):
        grade(toy_key_path, bad, resolver_mode="pattern")
