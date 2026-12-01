"""Data quality checks.

Pure check functions take DataFrames and return ``CheckResult`` objects; ``run_quality_checks``
applies them to the most recent window of stored data and records the results.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import Engine, Table, insert, select

from pipeline.db import demand_hourly, generation_hourly, price_hourly, quality_checks

MAX_EXAMPLES = 10


@dataclass(frozen=True)
class CheckResult:
    dataset: str
    check_name: str
    passed: bool
    severity: str  # "info" when passed, otherwise "warn" or "error"
    affected_rows: int
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DatasetRules:
    table: Table
    keys: tuple[str, ...]
    value_bounds: dict[str, tuple[float, float]]
    max_age: timedelta


# Bounds are physically plausible limits, not typical ranges: Ontario's all-time peak
# demand is ~27 GW, and the market price is capped at +/- $2,000/MWh.
# Staleness limits follow IESO's publishing cadence: the demand and fuel-mix reports are
# refreshed once a day (~07:30 ET), while day-ahead prices always cover the current hour.
RULES: dict[str, DatasetRules] = {
    "demand": DatasetRules(
        demand_hourly,
        ("ts",),
        {"ontario_demand_mw": (1_000, 30_000), "market_demand_mw": (1_000, 35_000)},
        max_age=timedelta(hours=30),
    ),
    "price": DatasetRules(
        price_hourly, ("ts",), {"zonal_price": (-2_000, 2_000)}, max_age=timedelta(hours=1)
    ),
    "generation": DatasetRules(
        generation_hourly, ("ts", "fuel"), {"output_mw": (0, 15_000)}, max_age=timedelta(hours=48)
    ),
}


def _result(dataset: str, name: str, affected: int, severity: str, **details: Any) -> CheckResult:
    passed = affected == 0
    return CheckResult(dataset, name, passed, "info" if passed else severity, affected, details)


def _iso(values: pd.Series | pd.Index) -> list[str]:
    return [pd.Timestamp(v).isoformat() for v in list(values)[:MAX_EXAMPLES]]


def check_missing_hours(dataset: str, ts: pd.Series, start: datetime) -> CheckResult:
    """Every hour from ``start`` to the latest observed hour should be present."""
    observed = pd.DatetimeIndex(pd.to_datetime(ts, utc=True)).unique()
    if observed.empty:
        return _result(dataset, "missing_hours", 1, "error", reason="no data in window")
    expected = pd.date_range(pd.Timestamp(start).ceil("h"), observed.max(), freq="h", tz="UTC")
    missing = expected.difference(observed)
    return _result(dataset, "missing_hours", len(missing), "warn", examples=_iso(missing))


def check_duplicates(dataset: str, frame: pd.DataFrame, keys: tuple[str, ...]) -> CheckResult:
    dupes = frame[frame.duplicated(subset=list(keys), keep=False)]
    examples = _iso(dupes["ts"].drop_duplicates()) if "ts" in dupes else []
    return _result(dataset, "duplicates", len(dupes), "warn", keys=list(keys), examples=examples)


def check_value_range(
    dataset: str, frame: pd.DataFrame, column: str, bounds: tuple[float, float]
) -> CheckResult:
    """Flag negative/impossible values outside ``bounds`` (nulls are checked separately)."""
    low, high = bounds
    values = pd.to_numeric(frame[column], errors="coerce")
    bad = frame[(values < low) | (values > high)]
    return _result(
        dataset,
        f"range_{column}",
        len(bad),
        "error",
        bounds=[low, high],
        examples=_iso(bad["ts"]) if "ts" in bad else [],
    )


def check_nulls(dataset: str, frame: pd.DataFrame, column: str) -> CheckResult:
    nulls = frame[frame[column].isna()]
    return _result(dataset, f"nulls_{column}", len(nulls), "warn", examples=_iso(nulls["ts"]))


def check_staleness(
    dataset: str, latest: datetime | None, now: datetime, max_age: timedelta
) -> CheckResult:
    if latest is None:
        return _result(dataset, "stale", 1, "error", reason="table is empty")
    age = now - pd.Timestamp(latest).to_pydatetime()
    return _result(
        dataset,
        "stale",
        int(age > max_age),
        "error",
        latest=pd.Timestamp(latest).isoformat(),
        age_hours=round(age.total_seconds() / 3600, 1),
        max_age_hours=max_age.total_seconds() / 3600,
    )


def _read_window(engine: Engine, table: Table, start: datetime) -> pd.DataFrame:
    with engine.connect() as conn:
        rows = conn.execute(select(table).where(table.c.ts >= start)).mappings().all()
    frame = pd.DataFrame(rows, columns=[c.name for c in table.columns])
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
    return frame


def _latest_ts(engine: Engine, table: Table) -> datetime | None:
    with engine.connect() as conn:
        latest = conn.execute(select(table.c.ts).order_by(table.c.ts.desc()).limit(1)).scalar()
    if latest is None:
        return None
    stamp = pd.Timestamp(latest)  # SQLite returns naive values; Postgres returns aware ones
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return stamp.to_pydatetime()


def evaluate_dataset(
    engine: Engine,
    dataset: str,
    now: datetime,
    window: timedelta,
    raw_frame: pd.DataFrame | None = None,
) -> list[CheckResult]:
    rules = RULES[dataset]
    start = now - window
    stored = _read_window(engine, rules.table, start)
    results = [check_missing_hours(dataset, stored["ts"], start)]
    if raw_frame is not None:
        results.append(check_duplicates(dataset, raw_frame, rules.keys))
    for column, bounds in rules.value_bounds.items():
        results.append(check_value_range(dataset, stored, column, bounds))
        results.append(check_nulls(dataset, stored, column))
    results.append(check_staleness(dataset, _latest_ts(engine, rules.table), now, rules.max_age))
    return results


def save_results(engine: Engine, results: list[CheckResult], run_at: datetime) -> None:
    if not results:
        return
    with engine.begin() as conn:
        conn.execute(insert(quality_checks), [{**asdict(r), "run_at": run_at} for r in results])


def run_quality_checks(
    engine: Engine,
    now: datetime,
    *,
    window: timedelta = timedelta(days=7),
    raw_frames: dict[str, pd.DataFrame] | None = None,
    datasets: tuple[str, ...] = tuple(RULES),
) -> list[CheckResult]:
    """Run all checks for ``datasets`` and persist the results with a shared ``run_at``."""
    raw_frames = raw_frames or {}
    results = [
        result
        for dataset in datasets
        for result in evaluate_dataset(engine, dataset, now, window, raw_frames.get(dataset))
    ]
    save_results(engine, results, now)
    return results
