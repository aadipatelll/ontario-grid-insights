from datetime import UTC, datetime, timedelta

import pandas as pd
from sqlalchemy import Engine, select

from pipeline.db import demand_hourly, quality_checks
from pipeline.load import upsert_frame
from pipeline.parsers import parse_demand_csv
from pipeline.quality import (
    check_duplicates,
    check_missing_hours,
    check_nulls,
    check_staleness,
    check_value_range,
    run_quality_checks,
)

START = datetime(2026, 1, 1, 5, tzinfo=UTC)


def _hours(n: int, start: datetime = START) -> pd.Series:
    return pd.Series(pd.date_range(start, periods=n, freq="h", tz="UTC"))


def test_missing_hours_passes_on_complete_series() -> None:
    result = check_missing_hours("demand", _hours(24), START)
    assert result.passed and result.severity == "info"


def test_missing_hours_flags_gaps() -> None:
    ts = _hours(24).drop([3, 4])
    result = check_missing_hours("demand", ts, START)
    assert not result.passed
    assert result.affected_rows == 2
    assert result.details["examples"][0] == "2026-01-01T08:00:00+00:00"


def test_missing_hours_flags_empty_window() -> None:
    assert (
        check_missing_hours("demand", pd.Series([], dtype="datetime64[ns, UTC]"), START).severity
        == "error"
    )


def test_duplicates_detected_on_composite_key() -> None:
    frame = pd.DataFrame({"ts": _hours(2).tolist() * 2, "fuel": ["GAS", "GAS", "GAS", "WIND"]})
    result = check_duplicates("generation", frame, ("ts", "fuel"))
    assert result.affected_rows == 2


def test_value_range_flags_negative_and_impossible_values() -> None:
    frame = pd.DataFrame({"ts": _hours(4), "ontario_demand_mw": [15000, -5, 99999, 20000]})
    result = check_value_range("demand", frame, "ontario_demand_mw", (1000, 30000))
    assert result.affected_rows == 2
    assert result.severity == "error"


def test_nulls_flagged() -> None:
    frame = pd.DataFrame({"ts": _hours(3), "output_mw": [1.0, None, 3.0]})
    assert check_nulls("generation", frame, "output_mw").affected_rows == 1


def test_staleness() -> None:
    now = START + timedelta(hours=10)
    assert check_staleness("demand", START + timedelta(hours=8), now, timedelta(hours=3)).passed
    stale = check_staleness("demand", START, now, timedelta(hours=3))
    assert not stale.passed and stale.details["age_hours"] == 10.0
    assert not check_staleness("demand", None, now, timedelta(hours=3)).passed


def test_run_quality_checks_stores_results(engine: Engine, demand_bytes: bytes) -> None:
    frame = parse_demand_csv(demand_bytes)
    upsert_frame(engine, demand_hourly, frame.drop(index=[10]), ["ts"])
    now = frame["ts"].max().to_pydatetime() + timedelta(hours=1)

    results = run_quality_checks(
        engine,
        now,
        window=timedelta(days=2),
        raw_frames={"demand": frame},
        datasets=("demand",),
    )
    by_name = {r.check_name: r for r in results}
    assert by_name["missing_hours"].affected_rows == 1
    assert by_name["duplicates"].passed
    assert by_name["range_ontario_demand_mw"].passed
    assert by_name["stale"].passed

    with engine.connect() as conn:
        stored = conn.execute(select(quality_checks)).mappings().all()
    assert len(stored) == len(results)
    assert {row["check_name"] for row in stored} == set(by_name)


def test_demand_is_stale_after_a_missed_daily_publication(engine: Engine, demand_bytes) -> None:
    frame = parse_demand_csv(demand_bytes)
    upsert_frame(engine, demand_hourly, frame, ["ts"])
    later = frame["ts"].max().to_pydatetime() + timedelta(hours=31)
    stale = run_quality_checks(engine, later, datasets=("demand",))[-1]
    assert stale.check_name == "stale" and not stale.passed
