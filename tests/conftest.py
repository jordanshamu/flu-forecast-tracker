from datetime import UTC, datetime
from pathlib import Path

import pytest

from flutrack.config import load_config
from flutrack.fixture import make_workspace, nhsn_server
from flutrack.locations import load_locations
from flutrack.paths import Paths

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def workspace(tmp_path) -> Paths:
    """A temporary copy of configs/ and data/reference/, with an empty README."""
    return make_workspace(tmp_path)


@pytest.fixture
def locations():
    return load_locations(Paths())


@pytest.fixture
def pipeline_cfg():
    return load_config(Paths(), "pipeline")


def clock_at(text: str):
    fixed = datetime.fromisoformat(text).replace(tzinfo=UTC)
    return lambda: fixed


PRELIM_EARLY = nhsn_server({"mpgq-jmmr": "nhsn_prelim_sim_through_2026-10-31.csv"})
PRELIM_FRESH = nhsn_server({"mpgq-jmmr": "nhsn_prelim_sim_through_2026-11-07.csv"})
OFFICIAL = nhsn_server({"ua7e-t2fy": "nhsn_official_sim_through_2026-12-05.csv"})
