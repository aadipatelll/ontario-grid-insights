from datetime import UTC, datetime

from sqlalchemy import Engine, select

from pipeline.db import demand_hourly, generation_hourly, ingestion_runs, price_hourly
from pipeline.download import DownloadError, ReportNotFoundError
from pipeline.ingest import run_ingest
from pipeline.load import count_rows

NOW = datetime(2026, 11, 29, 18, tzinfo=UTC)  # 13:00 EST on the price fixture's date


def _fake_fetch(demand: bytes, fuel: bytes, price: bytes):
    def fetch(url: str) -> bytes:
        if "Demand" in url:
            return demand
        if "GenOutputbyFuel" in url:
            return fuel
        if url.endswith("_20261129.xml"):
            return price
        raise ReportNotFoundError(url)  # tomorrow's prices not published yet

    return fetch


def test_run_ingest_end_to_end(
    engine: Engine, demand_bytes: bytes, fuel_bytes: bytes, price_bytes: bytes
) -> None:
    results, checks = run_ingest(engine, NOW, _fake_fetch(demand_bytes, fuel_bytes, price_bytes))

    assert [r.status for r in results] == ["success", "success", "success", "not_published"]
    assert count_rows(engine, demand_hourly) == 48
    assert count_rows(engine, generation_hourly) == 21
    assert count_rows(engine, price_hourly) == 24
    assert {c.dataset for c in checks} == {"demand", "price", "generation"}

    # Re-running the same hour adds nothing.
    results, _ = run_ingest(engine, NOW, _fake_fetch(demand_bytes, fuel_bytes, price_bytes))
    assert sum(r.rows_new for r in results) == 0
    assert count_rows(engine, demand_hourly) == 48


def test_failed_download_is_recorded_and_others_continue(
    engine: Engine, fuel_bytes: bytes, price_bytes: bytes
) -> None:
    def fetch(url: str) -> bytes:
        if "Demand" in url:
            raise DownloadError("network down")
        return _fake_fetch(b"", fuel_bytes, price_bytes)(url)

    results, _ = run_ingest(engine, NOW, fetch)
    assert results[0].status == "failed" and "network down" in (results[0].error or "")
    assert count_rows(engine, price_hourly) == 24

    with engine.connect() as conn:
        statuses = conn.execute(select(ingestion_runs.c.status)).scalars().all()
    assert statuses.count("failed") == 1


def test_bad_report_is_rejected_without_loading(
    engine: Engine, fuel_bytes: bytes, price_bytes: bytes
) -> None:
    results, _ = run_ingest(engine, NOW, _fake_fetch(b"garbage", fuel_bytes, price_bytes))
    assert results[0].status == "failed"
    assert count_rows(engine, demand_hourly) == 0
