"""Get a cutout with runoff (ERA5) or river discharge (GloFAS) data."""

import sys
from typing import TYPE_CHECKING, Any

import atlite
import geopandas as gpd
from pyproj import CRS

if TYPE_CHECKING:
    snakemake: Any


def download_cutout(
    input_shapes: str,
    crs: str,
    module: str,
    feature: str,
    dx: float,
    year: int,
    output_netcdf: str,
):
    """Download one feature of an atlite dataset module for the area of the shapes.

    The cutout is padded by one grid cell to diminish issues near its border.

    Args:
        input_shapes (str): user shapes.
        crs (str): geographic CRS of the dataset.
        module (str): atlite dataset module ('era5' or 'glofas').
        feature (str): atlite feature to download ('runoff' or 'discharge').
        dx (float): grid spacing of the cutout [deg].
        year (int): year to download.
        output_netcdf (str): resulting cutout file.
    """
    # Run quick checks before executing the download
    assert CRS(crs).is_geographic

    shapes = gpd.read_parquet(input_shapes)
    shapes = shapes.to_crs(crs)
    bounds = shapes.total_bounds

    cutout = atlite.Cutout(
        path=output_netcdf,
        module=[module],
        x=slice(bounds[0] - dx, bounds[2] + dx),
        y=slice(bounds[1] - dx, bounds[3] + dx),
        dx=dx,
        dy=dx,
        time=slice(f"{year}-01-01", f"{year}-12-31"),
    )
    cutout.prepare(features=[feature])
    assert cutout.crs == crs


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    download_cutout(
        input_shapes=snakemake.input.shapes,
        crs=snakemake.params.crs,
        module=snakemake.wildcards.inflow_source,
        feature=snakemake.params.feature,
        dx=snakemake.params.dx,
        year=int(snakemake.wildcards.year),
        output_netcdf=snakemake.output.cutout,
    )
