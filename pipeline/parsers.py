"""Parsers that turn raw IESO report files into tidy, UTC-indexed DataFrames.

Each parser returns rows exactly as reported (duplicates included) so the quality checks
can see them; de-duplication happens in the loader.
"""

import io
from datetime import UTC, date, datetime, timedelta, timezone
from xml.etree.ElementTree import Element

import pandas as pd
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

IESO_TZ = timezone(timedelta(hours=-5), name="EST")  # IESO reports never shift for DST
NS = {"i": "http://www.ieso.ca/schema"}
FUELS = ("NUCLEAR", "HYDRO", "GAS", "WIND", "SOLAR", "BIOFUEL", "OTHER")


class ParseError(ValueError):
    """Raised when a report does not match the expected format."""


def hour_ending_to_utc(day: date, hour_ending: int) -> datetime:
    """Convert an IESO (date, hour-ending 1-24, EST) pair to the UTC start of that hour."""
    if not 1 <= hour_ending <= 24:
        raise ParseError(f"Hour must be 1-24, got {hour_ending}")
    local_start = datetime(day.year, day.month, day.day, tzinfo=IESO_TZ)
    return (local_start + timedelta(hours=hour_ending - 1)).astimezone(UTC)


def _timestamps(days: pd.Series, hours: pd.Series) -> pd.Series:
    if hours.lt(1).any() or hours.gt(24).any():
        raise ParseError("Hour values must be between 1 and 24")
    local = pd.to_datetime(days, format="%Y-%m-%d") + pd.to_timedelta(hours - 1, unit="h")
    return local.dt.tz_localize(IESO_TZ).dt.tz_convert("UTC")


def parse_demand_csv(raw: bytes) -> pd.DataFrame:
    """Parse ``PUB_Demand*.csv`` into columns ts, market_demand_mw, ontario_demand_mw."""
    text = raw.decode("utf-8-sig", errors="replace")
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("\\")]
    if not lines or not lines[0].startswith("Date,Hour"):
        raise ParseError("Demand report is missing its 'Date,Hour,...' header")
    try:
        frame = pd.read_csv(io.StringIO("\n".join(lines)))
        frame = frame.rename(
            columns={"Market Demand": "market_demand_mw", "Ontario Demand": "ontario_demand_mw"}
        )
        frame["ts"] = _timestamps(frame["Date"], frame["Hour"].astype(int))
        frame["market_demand_mw"] = pd.to_numeric(frame["market_demand_mw"], errors="raise")
        frame["ontario_demand_mw"] = pd.to_numeric(frame["ontario_demand_mw"], errors="raise")
    except (KeyError, ValueError, TypeError) as exc:
        raise ParseError(f"Malformed demand report: {exc}") from exc
    return frame[["ts", "market_demand_mw", "ontario_demand_mw"]].reset_index(drop=True)


def _parse_xml(raw: bytes) -> Element:
    try:
        return ElementTree.fromstring(raw)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise ParseError(f"Invalid XML: {exc}") from exc


def _required_text(node: Element, path: str) -> str:
    found = node.find(path, NS)
    if found is None or found.text is None:
        raise ParseError(f"Missing <{path}> element")
    return found.text.strip()


def _optional_float(node: Element, path: str) -> float | None:
    found = node.find(path, NS)
    if found is None or found.text is None or not found.text.strip():
        return None
    return float(found.text)


def parse_fuel_xml(raw: bytes) -> pd.DataFrame:
    """Parse ``PUB_GenOutputbyFuelHourly*.xml`` into ts, fuel, output_mw, output_quality."""
    root = _parse_xml(raw)
    rows: list[dict[str, object]] = []
    try:
        for day_node in root.iterfind("i:DocBody/i:DailyData", NS):
            day = date.fromisoformat(_required_text(day_node, "i:Day"))
            for hour_node in day_node.iterfind("i:HourlyData", NS):
                ts = hour_ending_to_utc(day, int(_required_text(hour_node, "i:Hour")))
                for fuel_node in hour_node.iterfind("i:FuelTotal", NS):
                    fuel = _required_text(fuel_node, "i:Fuel").upper()
                    if fuel not in FUELS:  # e.g. "CONTROL ACTIONS" is not generation
                        continue
                    quality = _optional_float(fuel_node, "i:EnergyValue/i:OutputQuality")
                    rows.append(
                        {
                            "ts": ts,
                            "fuel": fuel,
                            "output_mw": _optional_float(fuel_node, "i:EnergyValue/i:Output"),
                            "output_quality": None if quality is None else int(quality),
                        }
                    )
    except ValueError as exc:
        raise ParseError(f"Malformed fuel report: {exc}") from exc
    if not rows:
        raise ParseError("Fuel report contains no hourly data")
    frame = pd.DataFrame(rows)
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
    frame["output_quality"] = frame["output_quality"].astype("Int64")
    return frame


def parse_price_xml(raw: bytes) -> pd.DataFrame:
    """Parse ``PUB_DAHourlyOntarioZonalPrice*.xml`` into ts, zonal_price ($/MWh)."""
    root = _parse_xml(raw)
    try:
        day = date.fromisoformat(_required_text(root, "i:DocBody/i:DeliveryDate"))
        rows = [
            {
                "ts": hour_ending_to_utc(day, int(_required_text(node, "i:PricingHour"))),
                "zonal_price": float(_required_text(node, "i:ZonalPrice")),
            }
            for node in root.iterfind("i:DocBody/i:HourlyPriceComponents", NS)
        ]
    except ValueError as exc:
        raise ParseError(f"Malformed price report: {exc}") from exc
    if not rows:
        raise ParseError("Price report contains no hourly prices")
    frame = pd.DataFrame(rows)
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
    return frame
