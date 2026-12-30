"""Calculate the water inflow of relevant powerplants from GloFAS river discharge."""

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import _inflow_m3
import _plots
import geopandas as gpd
import pandas as pd
from _glofas_ldd import topology_cells
from _glofas_reservoir_balance import sampling_cells, separate_inflow_outflow
from shapely.geometry import box

if TYPE_CHECKING:
    snakemake: Any

DATASET = "glofas"
SECONDS_PER_HOUR = 3600


def snapped_hourly_inflow(topology, discharge, plant_ids, reservoir_matches=None):
    """Use total discharge at the selected cells, preserving daily water volumes.

    This is the independent-plant profile, not the incremental cascade inflow.
    Repeating daily mean rates avoids inventing intra-day discharge dynamics.
    """
    cells = topology_cells(topology)
    nodes = topology.set_index("powerplant_id").drainage_node_id.reindex(plant_ids)
    if nodes.isna().any():
        raise ValueError(
            f"No valid GloFAS cell for plants: {nodes.index[nodes.isna()].tolist()}"
        )
    inflow, _ = separate_inflow_outflow(discharge, cells.index, reservoir_matches)
    daily = inflow.loc[:, nodes.astype(int).tolist()].astype(float)
    daily.columns = plant_ids
    days = pd.date_range(daily.index.min(), daily.index.max(), freq="D")
    if daily.empty or not daily.index.equals(days):
        raise ValueError("Snapped GloFAS discharge must cover consecutive flow days")
    hours = pd.date_range(days[0], days[-1] + pd.Timedelta(hours=23), freq="h")
    hourly = daily.reindex(hours.normalize()) * SECONDS_PER_HOUR
    hourly.index = hours
    return hourly


def powerplants_get_inflow_m3_glofas(
    powerplants_file: Path,
    cutout_files: list[str],
    shapes_file: Path,
    inflow_file: Path,
    plot_file: Path,
    topology_file: Path | None = None,
    discharge_files: list[str] | None = None,
    reservoir_matches_file: Path | None = None,
):
    """Get independent plant profiles from legacy cutouts or selected native LDD cells.

    The legacy atlite interpolation is unchanged. The opt-in LDD path
    uses daily mean rates repeated hourly at the exact selected cells.

    Args:
        powerplants_file (Path): adjusted powerplants file.
        cutout_files (list[str]): yearly atlite GloFAS cutouts fitting the user shapes.
        shapes_file (Path): user shapes (for the cutout plot).
        inflow_file (Path): resulting water inflow per powerplant [m3 per hour].
        plot_file (Path): plot of the sampled areas over the shapes.
        topology_file (Path | None): optional LDD topology.
        discharge_files (list[str] | None): native discharge sampled on the topology.
        reservoir_matches_file (Path | None): optional reservoir inlet mappings.
    """
    if topology_file is not None:
        topology = pd.read_parquet(topology_file)
        discharge = pd.concat(
            [pd.read_parquet(path) for path in discharge_files]
        ).sort_index()
        matches = (
            pd.read_parquet(reservoir_matches_file)
            if reservoir_matches_file is not None
            else None
        )
        powerplants = _inflow_m3.read_powerplants_for_atlite(
            powerplants_file, "EPSG:4326"
        )
        inflow_df = snapped_hourly_inflow(
            topology, discharge, powerplants.index, matches
        )
        cells = topology_cells(topology)
        if matches is not None:
            cells = sampling_cells(cells, topology, matches)
        areas = gpd.GeoSeries(
            [
                box(
                    row.cell_longitude - 0.025,
                    row.cell_latitude - 0.025,
                    row.cell_longitude + 0.025,
                    row.cell_latitude + 0.025,
                )
                for row in cells.itertuples()
            ],
            crs="EPSG:4326",
        )
        _plots.plot_areas(areas, shapes_file, "GloFAS sampled cells", plot_file)
    else:
        cutout = _inflow_m3.open_cutout(cutout_files)
        _plots.plot_cutout(cutout, shapes_file, "GloFAS cutout", plot_file)
        powerplants = _inflow_m3.read_powerplants_for_atlite(
            powerplants_file, cutout.crs
        )
        discharge = cutout.hydro(plants=powerplants, module=DATASET)
        inflow_df = _inflow_m3.to_dataframe(discharge) * SECONDS_PER_HOUR

    _inflow_m3.check_and_save(inflow_df, powerplants.index, DATASET, inflow_file)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    powerplants_get_inflow_m3_glofas(
        powerplants_file=snakemake.input.adjusted_powerplants,
        cutout_files=snakemake.input.cutouts,
        shapes_file=snakemake.input.shapes,
        inflow_file=snakemake.output.inflow,
        plot_file=snakemake.output.plot,
        topology_file=snakemake.input.topology[0] if snakemake.input.topology else None,
        discharge_files=snakemake.input.discharge,
        reservoir_matches_file=snakemake.input.reservoir_matches[0]
        if snakemake.input.reservoir_matches
        else None,
    )
