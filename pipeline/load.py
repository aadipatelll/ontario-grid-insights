"""Idempotent loading: rows are upserted on their natural key, so re-running a load
never creates a second row for the same hour (revised IESO values overwrite old ones)."""

import math
from collections.abc import Sequence
from typing import Any

import pandas as pd
from sqlalchemy import Engine, Table, func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import SQLAlchemyError

CHUNK_SIZE = 1000


class LoadError(RuntimeError):
    """Raised when rows cannot be written to the database."""


def _insert_for(engine: Engine, table: Table) -> Any:
    dialect = engine.dialect.name
    if dialect == "postgresql":
        return postgresql.insert(table)
    if dialect == "sqlite":
        return sqlite.insert(table)
    raise LoadError(f"Unsupported database dialect: {dialect}")


def _to_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    records = frame.astype(object).to_dict(orient="records")
    for record in records:
        for key, value in record.items():
            if value is pd.NA or (isinstance(value, float) and math.isnan(value)):
                record[key] = None
            elif isinstance(value, pd.Timestamp):
                record[key] = value.to_pydatetime()
    return records


def count_rows(engine: Engine, table: Table) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(table)).scalar_one())


def upsert_frame(engine: Engine, table: Table, frame: pd.DataFrame, keys: Sequence[str]) -> int:
    """Insert-or-update ``frame`` into ``table`` keyed on ``keys``.

    Duplicate keys inside ``frame`` are collapsed first (last value wins). Returns the number
    of genuinely new rows written.
    """
    if frame.empty:
        return 0
    deduped = frame.drop_duplicates(subset=list(keys), keep="last")
    value_cols = [c for c in deduped.columns if c not in keys]
    records = _to_records(deduped)

    try:
        before = count_rows(engine, table)
        with engine.begin() as conn:
            for start in range(0, len(records), CHUNK_SIZE):
                stmt = _insert_for(engine, table).values(records[start : start + CHUNK_SIZE])
                updates = {col: stmt.excluded[col] for col in value_cols}
                if "updated_at" in table.c:
                    updates["updated_at"] = func.now()
                conn.execute(stmt.on_conflict_do_update(index_elements=list(keys), set_=updates))
        return count_rows(engine, table) - before
    except SQLAlchemyError as exc:
        raise LoadError(f"Failed to load {len(records)} rows into {table.name}: {exc}") from exc
