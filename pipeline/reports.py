"""Locations of the IESO public reports used by the pipeline (https://reports-public.ieso.ca)."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlalchemy import Table

from pipeline.db import demand_hourly, generation_hourly, price_hourly
from pipeline.parsers import parse_demand_csv, parse_fuel_xml, parse_price_xml

BASE_URL = "https://reports-public.ieso.ca/public"


@dataclass(frozen=True)
class ReportSpec:
    dataset: str
    table: Table
    keys: tuple[str, ...]
    parse: Callable[[bytes], pd.DataFrame]


DEMAND = ReportSpec("demand", demand_hourly, ("ts",), parse_demand_csv)
GENERATION = ReportSpec("generation", generation_hourly, ("ts", "fuel"), parse_fuel_xml)
PRICE = ReportSpec("price", price_hourly, ("ts",), parse_price_xml)


def demand_url(year: int | None = None) -> str:
    """Hourly Ontario & market demand. No year = the current year's continuously updated file."""
    suffix = "" if year is None else f"_{year}"
    return f"{BASE_URL}/Demand/PUB_Demand{suffix}.csv"


def generation_url(year: int | None = None) -> str:
    """Hourly generator output by fuel type for a delivery year."""
    suffix = "" if year is None else f"_{year}"
    return f"{BASE_URL}/GenOutputbyFuelHourly/PUB_GenOutputbyFuelHourly{suffix}.xml"


def price_url(delivery_date: date) -> str:
    """Day-ahead hourly Ontario Zonal Price for one delivery date (IESO keeps ~90 days)."""
    return (
        f"{BASE_URL}/DAHourlyOntarioZonalPrice/"
        f"PUB_DAHourlyOntarioZonalPrice_{delivery_date:%Y%m%d}.xml"
    )
