"""Integrate ERA5 runoff depth over disjoint incremental catchments."""

import sys
from typing import TYPE_CHECKING, Any

import _inflow_m3
import geopandas as gpd
from _inflow_m3 import local_runoff_m3

if TYPE_CHECKING:
    snakemake: Any


def main() -> None:
    """Write incremental catchment runoff with explicit drainage-node IDs."""
    catchments = gpd.read_parquet(snakemake.input.catchments)
    cutout = _inflow_m3.open_cutout(snakemake.input.cutouts)
    local_runoff_m3(cutout, catchments).to_parquet(snakemake.output.runoff)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    main()
