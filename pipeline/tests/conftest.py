import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine

from pipeline.db import metadata

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    """Fresh database per test: Postgres if TEST_DATABASE_URL is set (CI), else SQLite."""
    url = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    eng = create_engine(url)
    metadata.drop_all(eng)
    metadata.create_all(eng)
    yield eng
    metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def demand_bytes() -> bytes:
    return (FIXTURES / "PUB_Demand_sample.csv").read_bytes()


@pytest.fixture
def fuel_bytes() -> bytes:
    return (FIXTURES / "PUB_GenOutputbyFuelHourly_sample.xml").read_bytes()


@pytest.fixture
def price_bytes() -> bytes:
    return (FIXTURES / "PUB_DAHourlyOntarioZonalPrice_20261129.xml").read_bytes()
