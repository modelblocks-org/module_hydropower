"""Reusable collection of plot functions."""

from pathlib import Path
from typing import TYPE_CHECKING

import geopandas as gpd
from matplotlib.figure import Figure
from shapely.geometry import box

if TYPE_CHECKING:
    import atlite


def draw_empty(ax, title, message="No data available"):
    """Helper to render an empty-data placeholder."""
    ax.text(0.5, 0.5, message, ha="center", va="center", fontsize=12, alpha=0.7)
    ax.set_title(title)
    ax.set_axis_off()


def plot_cutout(
    cutout: "atlite.Cutout", shapes_file: str | Path, title: str, path: str | Path
):
    """Plot the area of the cutout over the shapes."""
    plot_areas(
        gpd.GeoSeries([box(*cutout.bounds)], crs=cutout.crs), shapes_file, title, path
    )


def plot_areas(areas: gpd.GeoSeries, shapes_file, title, path):
    """Plot sampled data areas over the requested shapes."""
    shapes = gpd.read_parquet(shapes_file).to_crs(areas.crs)

    # Using Figure sidelines the GUI backend, avoiding some odd dask interactions
    fig = Figure(layout="constrained")
    ax = fig.subplots()
    shapes.boundary.plot(ax=ax, color="black")
    areas.boundary.plot(ax=ax, color="red", linewidth=1)

    ax.set(title=title, xticks=[], yticks=[], xlabel="", ylabel="")
    fig.savefig(path, dpi=200, bbox_inches="tight", pad_inches="layout")
