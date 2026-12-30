"""Build disjoint incremental HydroBASINS catchments at occupied drainage nodes."""

import sys
from typing import TYPE_CHECKING, Any

import geopandas as gpd
import pandas as pd
from _hydro_topology import incremental_subbasins

if TYPE_CHECKING:
    snakemake: Any


def build_local_catchments(
    basins: gpd.GeoDataFrame, topology: pd.DataFrame
) -> gpd.GeoDataFrame:
    """Dissolve incremental subbasins into one disjoint catchment per node."""
    catchments = incremental_subbasins(basins, topology)
    return (
        catchments[["drainage_node_id", "geometry"]]
        .dissolve(by="drainage_node_id", as_index=False)
        .sort_values("drainage_node_id")
        .reset_index(drop=True)
    )


def main() -> None:
    """Write catchment polygons for the HydroBASINS candidate topology."""
    topology = pd.read_parquet(snakemake.input.topology)
    if topology.attrs.get("topology_method") != "hydrobasins":
        raise ValueError("Local catchments currently require hydrobasins topology")
    unassigned = topology.loc[topology["drainage_node_id"].isna(), "powerplant_id"]
    if not unassigned.empty:
        print(
            f"Plants without catchment assignment: {unassigned.to_list()}",
            file=sys.stderr,
        )
    catchments = build_local_catchments(
        gpd.read_parquet(snakemake.input.basins), topology
    )
    catchments.to_parquet(snakemake.output.catchments, index=False)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    main()
