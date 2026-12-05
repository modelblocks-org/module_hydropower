"""Schemas for key files."""

import pandas as pd
from pandera.pandas import DataFrameModel, Field, check, dataframe_check
from pandera.typing.geopandas import GeoSeries
from pandera.typing.pandas import Index, Series


class ShapeSchema(DataFrameModel):
    class Config:
        coerce = True
        strict = "filter"

    shape_id: Series[str] = Field(unique=True)
    "Unique ID for this shape."
    country_id: Series[str] = Field(str_length={"min_value": 3, "max_value": 3})
    "ISO alpha-3 code."
    shape_class: Series[str] = Field(isin=["land", "maritime"])
    "Shape classifier"
    geometry: GeoSeries
    "Shape polygon."

    index: Index[int] = Field(unique=True)

    @check("geometry", element_wise=True)
    def geom_not_empty(cls, geom):
        return (geom is not None) and (not geom.is_empty) and geom.is_valid


class EIAGenerationSchema(DataFrameModel):
    class Config:
        coerce = True
        strict = True
        unique = ["country_id", "year", "category"]

    country_id: Series[str]
    "EIA country or territory code, including historical and non-ISO codes"
    year: Series[int]
    "Sample year"
    category: Series[str] = Field(isin=["hydropower"])
    generation_mwh: Series[float] = Field(ge=0, nullable=True)
    "Hydropower generation for the given year"

    index: Index[int] = Field(unique=True)


class PowerplantSchema(DataFrameModel):
    class Config:
        coerce = True
        strict = "filter"

    index: Index[int] = Field(unique=True)

    powerplant_id: Series[str] = Field(unique=True)
    "Unique ID for the powerplant."
    output_capacity_mw: Series[float] = Field(ge=0)
    "Powerplant output capacity in Megawatts."
    technology: Series[str]
    "Powerplant technology (e.g., run of river, basin)."
    # Temporal aspects
    start_year: Series[float] = Field(ge=0)
    "Installation year."
    end_year: Series[float] = Field(ge=0)
    "Expected decommissioning year."
    # Location
    geometry: GeoSeries
    "Powerplant point data."


class PowerplantTimeseriesSchema(DataFrameModel):
    """Wide timeseries with one column per powerplant (e.g., water or energy inflow)."""

    class Config:
        coerce = True
        strict = False

    index: Index[pd.Timestamp] = Field(unique=True)
    "Timesteps."
    powerplant: Series[float] = Field(alias=".*", regex=True, ge=0, nullable=False)
    "Value of each powerplant, one column per 'powerplant_id'."

    @dataframe_check
    @classmethod
    def index_is_sorted(cls, df: pd.DataFrame) -> bool:
        return df.index.is_monotonic_increasing
