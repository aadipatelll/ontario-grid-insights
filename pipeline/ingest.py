"""Download -> parse -> load for each report, with every attempt logged to ``ingestion_runs``."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pandas as pd
from sqlalchemy import Engine, insert
from sqlalchemy.exc import SQLAlchemyError

from pipeline.db import ingestion_runs
from pipeline.download import DownloadError, ReportNotFoundError, download_report
from pipeline.load import LoadError, upsert_frame
from pipeline.parsers import IESO_TZ, ParseError
from pipeline.quality import CheckResult, run_quality_checks
from pipeline.reports import (
    DEMAND,
    GENERATION,
    PRICE,
    ReportSpec,
    demand_url,
    generation_url,
    price_url,
)

logger = logging.getLogger(__name__)

Fetcher = Callable[[str], bytes]


@dataclass
class IngestResult:
    dataset: str
    url: str
    status: str  # "success" | "not_published" | "failed"
    rows_parsed: int = 0
    rows_new: int = 0
    error: str | None = None
    frame: pd.DataFrame | None = None


def _record_run(engine: Engine, result: IngestResult, started_at: datetime) -> None:
    try:
        with engine.begin() as conn:
            conn.execute(
                insert(ingestion_runs).values(
                    started_at=started_at,
                    finished_at=datetime.now(UTC),
                    dataset=result.dataset,
                    source_url=result.url,
                    status=result.status,
                    rows_parsed=result.rows_parsed,
                    rows_new=result.rows_new,
                    error=(result.error or "")[:1024] or None,
                )
            )
    except SQLAlchemyError:
        logger.exception("Could not record ingestion run for %s", result.url)


def ingest_report(
    engine: Engine, spec: ReportSpec, url: str, fetch: Fetcher = download_report
) -> IngestResult:
    """Ingest one report file. Errors are captured in the result rather than raised."""
    started_at = datetime.now(UTC)
    result = IngestResult(spec.dataset, url, "failed")
    try:
        frame = spec.parse(fetch(url))
        result.frame = frame
        result.rows_parsed = len(frame)
        result.rows_new = upsert_frame(engine, spec.table, frame, spec.keys)
        result.status = "success"
    except ReportNotFoundError as exc:
        result.status, result.error = "not_published", str(exc)
    except (DownloadError, ParseError, LoadError) as exc:
        result.error = str(exc)
        logger.error("Ingest of %s failed: %s", url, exc)
    logger.info(
        "%s %s: %s parsed=%d new=%d",
        spec.dataset,
        url,
        result.status,
        result.rows_parsed,
        result.rows_new,
    )
    _record_run(engine, result, started_at)
    return result


def latest_report_urls(now: datetime) -> list[tuple[ReportSpec, str]]:
    """Reports to poll each hour: current-year demand and fuel mix, today's and tomorrow's
    day-ahead prices (tomorrow's is published around midday Eastern time)."""
    today = now.astimezone(IESO_TZ).date()
    return [
        (DEMAND, demand_url()),
        (GENERATION, generation_url()),
        (PRICE, price_url(today)),
        (PRICE, price_url(today + timedelta(days=1))),
    ]


def _combine_frames(results: list[IngestResult]) -> dict[str, pd.DataFrame]:
    frames: dict[str, list[pd.DataFrame]] = {}
    for result in results:
        if result.frame is not None:
            frames.setdefault(result.dataset, []).append(result.frame)
    return {name: pd.concat(parts, ignore_index=True) for name, parts in frames.items()}


def run_ingest(
    engine: Engine, now: datetime | None = None, fetch: Fetcher = download_report
) -> tuple[list[IngestResult], list[CheckResult]]:
    """Hourly job: ingest the latest reports, then run and store data quality checks."""
    now = now or datetime.now(UTC)
    results = [ingest_report(engine, spec, url, fetch) for spec, url in latest_report_urls(now)]
    checks = run_quality_checks(engine, now, raw_frames=_combine_frames(results))
    return results, checks
