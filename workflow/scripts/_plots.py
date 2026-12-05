"""Reusable collection of plot functions."""

from pathlib import Path
from typing import TYPE_CHECKING

import geopandas as gpd
import matplotlib.pyplot as plt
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
    shapes = gpd.read_parquet(shapes_file).to_crs(cutout.crs)

    fig, ax = plt.subplots(layout="constrained")
    shapes.boundary.plot(ax=ax, color="black")
    gpd.GeoSeries([box(*cutout.bounds)], crs=cutout.crs).boundary.plot(
        ax=ax, color="red", linewidth=1
    )

    ax.set(title=title, xticks=[], yticks=[], xlabel="", ylabel="")
    fig.savefig(path, dpi=200, bbox_inches="tight", pad_inches="layout")
    plt.close(fig)
