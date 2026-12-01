from datetime import UTC, date, datetime

import pandas as pd
import pytest

from pipeline.parsers import (
    FUELS,
    ParseError,
    hour_ending_to_utc,
    parse_demand_csv,
    parse_fuel_xml,
    parse_price_xml,
)


def test_hour_ending_converts_from_est_to_utc_hour_start() -> None:
    # Hour-ending 1 on Jan 1 covers 00:00-01:00 EST, i.e. starts 05:00 UTC.
    assert hour_ending_to_utc(date(2026, 1, 1), 1) == datetime(2026, 1, 1, 5, tzinfo=UTC)
    # Hour 24 is the last hour of the same day.
    assert hour_ending_to_utc(date(2026, 1, 1), 24) == datetime(2026, 1, 2, 4, tzinfo=UTC)


def test_hour_ending_ignores_daylight_saving() -> None:
    assert hour_ending_to_utc(date(2026, 7, 1), 1) == datetime(2026, 7, 1, 5, tzinfo=UTC)


@pytest.mark.parametrize("hour", [0, 25])
def test_hour_ending_rejects_out_of_range(hour: int) -> None:
    with pytest.raises(ParseError):
        hour_ending_to_utc(date(2026, 1, 1), hour)


def test_parse_demand_csv(demand_bytes: bytes) -> None:
    frame = parse_demand_csv(demand_bytes)
    assert list(frame.columns) == ["ts", "market_demand_mw", "ontario_demand_mw"]
    assert len(frame) == 48
    first = frame.iloc[0]
    assert first["ts"] == pd.Timestamp("2026-01-01T05:00Z")
    assert first["market_demand_mw"] == 19489
    assert first["ontario_demand_mw"] == 16526
    assert frame["ts"].is_monotonic_increasing


def test_parse_demand_csv_rejects_missing_header() -> None:
    with pytest.raises(ParseError, match="header"):
        parse_demand_csv(b"not,a,demand,report\n1,2,3,4\n")


def test_parse_demand_csv_rejects_non_numeric_values() -> None:
    raw = b"Date,Hour,Market Demand,Ontario Demand\n2026-01-01,1,abc,16526\n"
    with pytest.raises(ParseError):
        parse_demand_csv(raw)


def test_parse_fuel_xml(fuel_bytes: bytes) -> None:
    frame = parse_fuel_xml(fuel_bytes)
    assert set(frame["fuel"]) == set(FUELS)
    assert len(frame) == 3 * len(FUELS)
    nuclear = frame[(frame["fuel"] == "NUCLEAR") & (frame["ts"] == pd.Timestamp("2026-01-01T05Z"))]
    assert nuclear["output_mw"].item() == 9602
    gas = frame[(frame["fuel"] == "GAS") & (frame["ts"] == pd.Timestamp("2026-01-01T05Z"))]
    assert gas["output_quality"].item() == -1


def test_parse_fuel_xml_skips_non_generation_rows_and_keeps_missing_output() -> None:
    raw = b"""<Document xmlns="http://www.ieso.ca/schema"><DocBody><DailyData>
      <Day>2026-03-01</Day><HourlyData><Hour>5</Hour>
        <FuelTotal><Fuel>CONTROL ACTIONS</Fuel><EnergyValue><Output>1</Output></EnergyValue>
        </FuelTotal>
        <FuelTotal><Fuel>WIND</Fuel><EnergyValue><OutputQuality>-2</OutputQuality>
        </EnergyValue></FuelTotal>
      </HourlyData></DailyData></DocBody></Document>"""
    frame = parse_fuel_xml(raw)
    assert frame["fuel"].tolist() == ["WIND"]
    assert pd.isna(frame["output_mw"].item())


def test_parse_price_xml(price_bytes: bytes) -> None:
    frame = parse_price_xml(price_bytes)
    assert len(frame) == 24
    assert frame.iloc[0]["ts"] == pd.Timestamp("2026-11-29T05:00Z")
    assert frame.iloc[0]["zonal_price"] == pytest.approx(38.62)


@pytest.mark.parametrize(
    "raw",
    [
        b"<not-xml",
        b'<Document xmlns="http://www.ieso.ca/schema"><DocBody/></Document>',
        b'<Document xmlns="http://www.ieso.ca/schema"><DocBody>'
        b"<DeliveryDate>2026-11-29</DeliveryDate></DocBody></Document>",
    ],
)
def test_parse_price_xml_rejects_bad_documents(raw: bytes) -> None:
    with pytest.raises(ParseError):
        parse_price_xml(raw)


def test_xml_parsing_blocks_entity_expansion() -> None:
    bomb = b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]><d>&a;</d>'
    with pytest.raises(ParseError):
        parse_price_xml(bomb)
