from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
HARNESS = HERE.parent
TRACK2 = HARNESS.parent
TOYAPP = TRACK2 / "answer-key" / "sample" / "toyapp"
TASKS = TRACK2 / "tasks"
AGENTS = TRACK2 / "agents"

for p in (str(HARNESS), str(FIXTURES)):
    if p not in sys.path:
        sys.path.insert(0, p)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "slow: needs a browser or takes more than a few seconds")


@pytest.fixture(scope="session")
def base_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Synthetic base.sqlite built from schema.sql + SPEC section 4 fixtures."""
    from make_base_db import build

    return build(tmp_path_factory.mktemp("base") / "base.sqlite")


@pytest.fixture(scope="session")
def toy_key_path() -> Path:
    return TOYAPP / "toyapp.map.json"


@pytest.fixture(scope="session")
def toy_submission_path() -> Path:
    return TOYAPP / "sample_submission.json"


@pytest.fixture(scope="session")
def synthetic_key() -> dict:
    from synthetic_key import make_key

    return make_key()


@pytest.fixture
def stub_control(base_db: Path):
    from stub_control import StubControl

    with StubControl(base_db) as ctl:
        yield ctl
