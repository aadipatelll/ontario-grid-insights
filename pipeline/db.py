"""Database schema and engine helpers.

All timestamps are stored in UTC and mark the *start* of the hour. IESO reports use
hour-ending numbering (1-24) in Eastern Standard Time all year (no daylight saving).
"""

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Engine,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    func,
)

from pipeline.config import get_settings

metadata = MetaData()

demand_hourly = Table(
    "demand_hourly",
    metadata,
    Column("ts", DateTime(timezone=True), primary_key=True),
    Column("market_demand_mw", Float, nullable=False),
    Column("ontario_demand_mw", Float, nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

price_hourly = Table(
    "price_hourly",
    metadata,
    Column("ts", DateTime(timezone=True), primary_key=True),
    Column("zonal_price", Float, nullable=False, comment="Day-ahead Ontario Zonal Price, $/MWh"),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

generation_hourly = Table(
    "generation_hourly",
    metadata,
    Column("ts", DateTime(timezone=True), primary_key=True),
    Column("fuel", String(16), primary_key=True),
    Column("output_mw", Float, nullable=True),
    Column("output_quality", Integer, nullable=True, comment="IESO quality flag, 0 = normal"),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

quality_checks = Table(
    "quality_checks",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_at", DateTime(timezone=True), nullable=False, index=True),
    Column("dataset", String(32), nullable=False),
    Column("check_name", String(32), nullable=False),
    Column("passed", Boolean, nullable=False),
    Column("severity", String(8), nullable=False),
    Column("affected_rows", Integer, nullable=False),
    Column("details", JSON, nullable=False),
)

ingestion_runs = Table(
    "ingestion_runs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True), nullable=False),
    Column("dataset", String(32), nullable=False),
    Column("source_url", String(512), nullable=False),
    Column("status", String(16), nullable=False),
    Column("rows_parsed", Integer, nullable=False, default=0),
    Column("rows_new", Integer, nullable=False, default=0),
    Column("error", String(1024), nullable=True),
)


def get_engine(url: str | None = None) -> Engine:
    return create_engine(url or get_settings().database_url, pool_pre_ping=True)


def init_db(engine: Engine) -> None:
    """Create any missing tables. Safe to run repeatedly."""
    metadata.create_all(engine)
