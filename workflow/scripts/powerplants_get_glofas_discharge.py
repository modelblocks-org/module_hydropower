"""Sample native daily GloFAS v4 discharge at the assigned LDD cells."""

import sys
import tempfile
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd
import xarray as xr
from _glofas_ldd import topology_cells
from _glofas_reservoir_balance import sampling_cells
from atlite.datasets.glofas import retrieve_data

if TYPE_CHECKING:
    snakemake: Any


def _matching_indices(
    coords: np.ndarray, targets: np.ndarray, *, longitude: bool = False
) -> np.ndarray:
    """Match grid centres to within numerical precision, never another cell."""
    coords = np.asarray(coords, dtype=float)
    targets = np.asarray(targets, dtype=float)
    if longitude:
        coords = (coords + 180) % 360 - 180
        targets = (targets + 180) % 360 - 180
    index = pd.Index(coords)
    if not index.is_unique or not np.isfinite(coords).all():
        raise ValueError("Native discharge coordinates must be finite and unique")
    # Sort the coordinate axis temporarily for pandas nearest matching.
    order = np.argsort(coords)
    matches = pd.Index(coords[order]).get_indexer(
        targets, method="nearest", tolerance=1e-5
    )
    if (matches < 0).any():
        raise ValueError(
            "Native discharge grid does not contain every selected LDD cell centre"
        )
    return order[matches]


def sample_native_discharge(dataset: xr.Dataset, cells: pd.DataFrame) -> pd.DataFrame:
    """Select paired native grid indices; retain mean daily discharge in m3/s.

    Raw EWDS timestamps label the end of the preceding 24-hour averaging
    window. Shift them by one day to label the start of the flow day.
    Missing or negative discharge is rejected rather than sanitized.
    """
    aliases = {
        "latitude": "y",
        "lat": "y",
        "longitude": "x",
        "lon": "x",
        "valid_time": "time",
        "avg_dis": "discharge",
        "dis24": "discharge",
    }
    # Only rename actual dimension/variable names, not redundant lat/lon coords.
    dataset = dataset.rename(
        {
            key: value
            for key, value in aliases.items()
            if key in dataset.dims or key in dataset.data_vars
        }
    )
    data = dataset["discharge"]
    if set(data.dims) != {"time", "y", "x"}:
        raise ValueError(
            "Expected native daily discharge with time, latitude and longitude dimensions"
        )
    y = _matching_indices(data.y.values, cells["cell_latitude"].values)
    x = _matching_indices(data.x.values, cells["cell_longitude"].values, longitude=True)
    ids = cells.index.to_numpy(dtype=int)
    sampled = data.isel(
        y=xr.DataArray(y, dims="node", coords={"node": ids}),
        x=xr.DataArray(x, dims="node", coords={"node": ids}),
    ).transpose("time", "node")
    result = sampled.to_pandas().sort_index()
    result.index = pd.DatetimeIndex(result.index) - pd.Timedelta(days=1)
    if (
        result.index.has_duplicates
        or not np.isfinite(result.to_numpy()).all()
        or (result < 0).any().any()
    ):
        raise ValueError(
            "Native discharge is missing, negative, or has duplicate timestamps"
        )
    return result


def download_sampled_discharge(
    topology: pd.DataFrame, year: int, reservoir_matches: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Download one calendar year per tile, retaining only selected cell series.

    Use a native EWDS bounding box rather than the atlite generic grid, whose
    coordinate origin differs by half a cell. Request flow days directly;
    EWDS returns end-of-interval labels one day later.
    """
    cells = topology_cells(topology)
    if reservoir_matches is not None:
        cells = sampling_cells(cells, topology, reservoir_matches)
    unassigned = topology.loc[
        topology["drainage_node_id"].isna(), "powerplant_id"
    ].tolist()
    if unassigned:
        print(
            f"Plants excluded from the node diagnostic: {unassigned}", file=sys.stderr
        )
    # Use small geographic tiles to avoid downloading a single potentially
    # global bounding rectangle for a spatially dispersed inventory.
    tiles = cells.groupby(
        [
            np.floor((cells.cell_latitude + 90) / 5),
            np.floor((cells.cell_longitude + 180) / 5),
        ]
    )
    flow_days = pd.date_range(f"{year}-01-01", f"{year}-12-31", freq="D")
    all_tiles = []
    for _, tile in tiles:
        # Request a one-cell margin, constrained to valid GloFAS v4 centres.
        area = [
            min(89.975, float(tile.cell_latitude.max()) + 0.05),
            max(-179.975, float(tile.cell_longitude.min()) - 0.05),
            max(-59.975, float(tile.cell_latitude.min()) - 0.05),
            min(179.975, float(tile.cell_longitude.max()) + 0.05),
        ]
        with tempfile.TemporaryDirectory() as directory:
            with retrieve_data(
                product="cems-glofas-historical",
                tmpdir=directory,
                year=str(year),
                month=[f"{month:02d}" for month in range(1, 13)],
                day=[f"{day:02d}" for day in range(1, 32)],
                area=[round(value, 3) for value in area],
                system_version=["version_4_0"],
                data_format="netcdf",
            ) as dataset:
                yearly = sample_native_discharge(dataset, tile)
        if not yearly.index.equals(flow_days):
            raise ValueError(f"GloFAS request did not return every flow day of {year}")
        all_tiles.append(yearly)
    result = pd.concat(all_tiles, axis=1).sort_index(axis=1)
    result.columns = result.columns.astype(str)
    result.attrs = {
        "units": "m3/s",
        "glofas_version": "4.0",
        "time_label": "start_of_daily_mean_window",
        "includes_reservoir_inlets": reservoir_matches is not None,
        "unassigned_powerplants": unassigned,
    }
    return result


def main() -> None:
    """Download and save native discharge at selected cells."""
    topology = pd.read_parquet(snakemake.input.topology)
    matches = (
        pd.read_parquet(snakemake.input.reservoir_matches[0])
        if snakemake.input.reservoir_matches
        else None
    )
    result = download_sampled_discharge(
        topology, int(snakemake.wildcards.year), matches
    )
    result.to_parquet(snakemake.output.discharge)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    main()
