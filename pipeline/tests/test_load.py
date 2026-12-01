import pandas as pd
import pytest
from sqlalchemy import Engine, create_engine, select

from pipeline.db import demand_hourly, generation_hourly, price_hourly
from pipeline.load import LoadError, count_rows, upsert_frame
from pipeline.parsers import parse_demand_csv, parse_fuel_xml, parse_price_xml


def test_loading_same_report_twice_is_idempotent(engine: Engine, demand_bytes: bytes) -> None:
    frame = parse_demand_csv(demand_bytes)
    assert upsert_frame(engine, demand_hourly, frame, ["ts"]) == 48
    assert upsert_frame(engine, demand_hourly, frame, ["ts"]) == 0
    assert count_rows(engine, demand_hourly) == 48


def test_revised_values_overwrite_existing_hour(engine: Engine, price_bytes: bytes) -> None:
    frame = parse_price_xml(price_bytes)
    upsert_frame(engine, price_hourly, frame, ["ts"])
    revised = frame.head(1).assign(zonal_price=99.5)
    assert upsert_frame(engine, price_hourly, revised, ["ts"]) == 0
    with engine.connect() as conn:
        prices = conn.execute(select(price_hourly.c.zonal_price)).scalars().all()
    assert len(prices) == 24
    assert 99.5 in prices


def test_duplicate_rows_within_one_frame_are_collapsed(engine: Engine, price_bytes: bytes) -> None:
    frame = parse_price_xml(price_bytes)
    doubled = pd.concat([frame, frame], ignore_index=True)
    assert upsert_frame(engine, price_hourly, doubled, ["ts"]) == 24


def test_composite_key_and_null_output(engine: Engine, fuel_bytes: bytes) -> None:
    frame = parse_fuel_xml(fuel_bytes)
    frame.loc[0, "output_mw"] = None
    assert upsert_frame(engine, generation_hourly, frame, ["ts", "fuel"]) == len(frame)
    assert upsert_frame(engine, generation_hourly, frame, ["ts", "fuel"]) == 0


def test_empty_frame_is_a_no_op(engine: Engine) -> None:
    assert (
        upsert_frame(engine, price_hourly, pd.DataFrame(columns=["ts", "zonal_price"]), ["ts"]) == 0
    )


def test_database_errors_raise_load_error(tmp_path, price_bytes: bytes) -> None:
    no_tables = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with pytest.raises(LoadError, match="price_hourly"):
        upsert_frame(no_tables, price_hourly, parse_price_xml(price_bytes), ["ts"])
