"""Shared steps to obtain the water inflow [m3] of each powerplant with atlite."""

import tempfile
from pathlib import Path

import _schemas
import atlite
import geopandas as gpd
import numpy as np
import pandas as pd
import xarray as xr
from atlite.gis import compute_indicatormatrix

# Equal-area CRS for integration in square metres, not square degrees.
AREA_CRS = "EPSG:6933"


def open_cutout(cutout_files: list[str]) -> atlite.Cutout:
    """Open yearly cutouts lazily as a single atlite cutout covering all their years.

    The data stays in the yearly files and is read in chunks as atlite needs it.
    Writing a combined file is avoided on purpose: re-compressing the data is very slow.

    Args:
        cutout_files (list[str]): yearly cutouts of the same inflow source and area.

    Returns:
        atlite.Cutout: cutout of all the years.
    """
    data = xr.open_mfdataset(sorted(cutout_files), combine="by_coords")
    # atlite only uses 'data' if its path does not exist: the file is never created
    cutout = atlite.Cutout(path=Path(tempfile.mkdtemp()) / "cutout.nc", data=data)
    assert cutout.crs.is_geographic
    return cutout


def read_powerplants_for_atlite(powerplants_file: str | Path, crs) -> pd.DataFrame:
    """Read the adjusted powerplants in the format expected by atlite.

    Args:
        powerplants_file (str | Path): adjusted powerplants file.
        crs: geographic CRS of the cutout (atlite does not support CRS conversion).

    Returns:
        pd.DataFrame: powerplants with 'lon' and 'lat' columns, indexed by 'plant'.
    """
    powerplants = gpd.read_parquet(powerplants_file)
    powerplants = _schemas.PowerplantSchema.validate(powerplants)
    powerplants = powerplants.to_crs(crs)

    powerplants["lon"] = powerplants.geometry.x
    powerplants["lat"] = powerplants.geometry.y
    return (
        powerplants.drop("geometry", axis="columns")
        .set_index("powerplant_id")
        .rename_axis("plant")
    )


def to_dataframe(inflow: xr.DataArray) -> pd.DataFrame:
    """Convert an atlite inflow array to a (time, powerplant_id) DataFrame."""
    return inflow.rename(plant="powerplant_id").to_pandas().T


def check_and_save(
    inflow: pd.DataFrame,
    powerplant_ids: pd.Index,
    dataset: str,
    inflow_file: str | Path,
):
    """Check the water inflow of every powerplant and save it.

    Args:
        inflow (pd.DataFrame): water inflow [m3 per timestep] (row: time, column: powerplant_id).
        powerplant_ids (pd.Index): powerplants that must be in the result.
        dataset (str): name of the source dataset.
        inflow_file (str | Path): resulting file.

    Raises:
        ValueError: the powerplants do not match, or some have no inflow at all.
    """
    if set(inflow.columns) != set(powerplant_ids):
        raise ValueError(
            f"Inflow powerplants do not match the requested ones. "
            f"Missing: {sorted(set(powerplant_ids) - set(inflow.columns))}. "
            f"Unexpected: {sorted(set(inflow.columns) - set(powerplant_ids))}."
        )
    no_flow = inflow.columns[~(inflow.fillna(0) > 0).any()]
    if not no_flow.empty:
        raise ValueError(f"No {dataset} inflow for powerplants: {no_flow.to_list()}")

    inflow = _schemas.PowerplantTimeseriesSchema.validate(inflow)
    inflow.attrs = {
        "long_name": "Water inflow",
        "units": "cubic_meter",
        "dataset": dataset,
    }
    inflow.to_parquet(inflow_file)


def local_runoff_m3(
    cutout: atlite.Cutout, catchments: gpd.GeoDataFrame
) -> pd.DataFrame:
    """Return raw runoff volumes per occupied drainage node and hour.

    Integrate hourly runoff depth [m] using cell-catchment intersection areas
    [m2]. Require full spatial coverage instead of extrapolating runoff from
    a partially covered basin. No smoothing, routing or normalisation is
    applied; these are runoff volumes, not routed discharge at the plant.
    """
    if catchments.empty or catchments["drainage_node_id"].duplicated().any():
        raise ValueError("Expected one non-empty catchment per drainage node")
    shapes = catchments.set_index("drainage_node_id").to_crs(AREA_CRS)
    if not shapes.geometry.is_valid.all() or shapes.geometry.is_empty.any():
        raise ValueError("Invalid or empty local catchment geometry")
    if not np.isclose(
        shapes.area.sum(), shapes.geometry.union_all().area, rtol=1e-6, atol=1.0
    ):
        raise ValueError("Local catchment polygons overlap")
    grid = cutout.grid.to_crs(AREA_CRS)
    areas = compute_indicatormatrix(grid, shapes, AREA_CRS, AREA_CRS).tocsr()
    areas = areas.multiply(grid.area.to_numpy()).tocsr()
    covered = np.asarray(areas.sum(axis=1)).ravel()
    expected = shapes.area.to_numpy()
    incomplete = ~np.isclose(covered, expected, rtol=1e-6, atol=1.0) | (expected <= 0)
    if incomplete.any():
        raise ValueError(
            f"Incomplete ERA5 catchment coverage: {shapes.index[incomplete].to_list()}"
        )
    if (
        np.asarray(areas.sum(axis=0)).ravel() > grid.area.to_numpy() * (1 + 1e-6) + 1
    ).any():
        raise ValueError("Local catchments overlap within ERA5 grid cells")
    time = pd.DatetimeIndex(cutout.data.time.values)
    if (
        time.empty
        or not time.is_unique
        or not time.is_monotonic_increasing
        or not (time[1:] - time[:-1] == pd.Timedelta(hours=1)).all()
    ):
        raise ValueError("ERA5 runoff requires a consecutive hourly time index")
    # atlite uses the same y/x grid order for spatial aggregation.
    index = shapes.index.astype(str).rename("drainage_node_id")
    source = cutout.data["runoff"].transpose("time", "y", "x")
    used = np.flatnonzero(np.asarray(areas.sum(axis=0)).ravel() > 0)
    weights = areas[:, used]
    # Integrate only contributing cells and validate raw depths before any
    # aggregation. Keep working memory bounded for multi-year cutouts.
    result = pd.DataFrame(index=time, columns=index, dtype=float)
    for start in range(0, len(time), 168):
        stop = min(start + 168, len(time))
        values = (
            source.isel(time=slice(start, stop))
            .to_numpy()
            .reshape(stop - start, -1)[:, used]
        )
        if not np.isfinite(values).all() or (values < 0).any():
            raise ValueError(
                "Non-finite or negative source ERA5 runoff in contributing cells"
            )
        result.iloc[start:stop] = (weights @ values.T).T
    if not np.isfinite(result.to_numpy()).all() or (result < 0).any().any():
        raise ValueError("Non-finite or negative local ERA5 runoff")
    result.attrs = {
        "long_name": "Unrouted incremental catchment runoff",
        "units": "m3 per hour",
        "dataset": "era5",
        "topology_method": "hydrobasins",
    }
    return result
