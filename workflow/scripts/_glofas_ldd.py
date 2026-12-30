"""Trace GloFAS/LISFLOOD drainage directions on a regular geographic grid."""

from collections.abc import Mapping

import numpy as np
import pandas as pd
import xarray as xr
from _hydro_topology import plant_connections

CELL_COLUMNS = [
    "cell_latitude",
    "cell_longitude",
    "downstream_node_id",
    "downstream_distance_km",
]

# PCRaster LDD directions on a north-to-south, west-to-east array.
OFFSETS = {
    1: (1, -1),
    2: (1, 0),
    3: (1, 1),
    4: (0, -1),
    6: (0, 1),
    7: (-1, -1),
    8: (-1, 0),
    9: (-1, 1),
}


def trace_drainage(
    ldd: np.ndarray, occupied: set[int], *, periodic_longitude: bool = False
) -> dict[int, int | None]:
    """Trace only downstream paths relevant to occupied cells.

    Node IDs are row-major indices on the full input grid. A pit (5) ends a
    path; missing cells, invalid directions, truncated paths and cycles are
    errors, not artificial outlets. Longitude wraps only on a full global grid.
    """
    if ldd.ndim != 2 or not ldd.size:
        raise ValueError("LDD must be a non-empty two-dimensional array")
    rows, cols = ldd.shape
    graph: dict[int, int | None] = {}
    for source in sorted(occupied):
        if not 0 <= source < ldd.size:
            raise ValueError(f"Occupied cell outside LDD grid: {source}")
        node = source
        seen: set[int] = set()
        while node not in graph:
            row, col = divmod(node, cols)
            code = ldd[row, col]
            if code == 5:
                graph[node] = None
                break
            if code not in OFFSETS:
                raise ValueError(
                    f"Missing or invalid LDD direction at cell {node}: {code}"
                )
            dy, dx = OFFSETS[code]
            r, c = row + dy, col + dx
            if periodic_longitude:
                c %= cols
            if not (0 <= r < rows and 0 <= c < cols):
                raise ValueError(f"LDD path leaves grid at cell {node}")
            target = r * cols + c
            graph[node] = target
            seen.add(node)
            if target in seen:
                raise ValueError(f"Cycle in LDD at cell {target}")
            node = target
    return graph


def grid_topology(
    ldd: np.ndarray,
    plant_cells: Mapping[str, int | None],
    *,
    periodic_longitude: bool = False,
) -> list[dict[str, str | int | None]]:
    """Return plant connections on the LDD grid without resolving shared cells."""
    occupied = {cell for cell in plant_cells.values() if cell is not None}
    graph = trace_drainage(ldd, occupied, periodic_longitude=periodic_longitude)
    return plant_connections(graph, plant_cells)


def containing_cell(
    lat: np.ndarray, lon: np.ndarray, latitude: float, longitude: float
) -> int | None:
    """Assign a point to its containing grid cell, leaving boundary ties unresolved.

    Latitude must descend and longitude must ascend on a regular grid. This is
    a baseline geometric assignment, not hydrological river snapping.
    """
    dy = (lat[0] - lat[-1]) / (len(lat) - 1)
    dx = (lon[-1] - lon[0]) / (len(lon) - 1)
    if not np.isfinite(latitude) or not np.isfinite(longitude):
        return None
    if np.isclose(dx * len(lon), 360.0):
        west = lon[0] - dx / 2
        longitude = (longitude - west) % 360 + west
    y = (lat[0] - latitude) / dy + 0.5
    x = (longitude - lon[0]) / dx + 0.5
    if not (0 <= y < len(lat) and 0 <= x < len(lon)):
        return None
    if abs(y - round(y)) < 1e-8 or abs(x - round(x)) < 1e-8:
        return None
    return int(y) * len(lon) + int(x)


def great_circle_km(latitude, longitude, latitudes, longitudes):
    """Return spherical distances in km, including across the antimeridian."""
    phi = np.deg2rad(latitude)
    other = np.deg2rad(latitudes)
    dlon = np.deg2rad(np.asarray(longitudes) - longitude)
    a = (
        np.sin((other - phi) / 2) ** 2
        + np.cos(phi) * np.cos(other) * np.sin(dlon / 2) ** 2
    )
    return 6371.0088 * 2 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def snap_catchment_area(
    ldd: np.ndarray,
    uparea: np.ndarray,
    lat: np.ndarray,
    lon: np.ndarray,
    latitude: float,
    longitude: float,
    reference_area_km2: float,
    search_radius_km: float,
    area_tolerance: float,
) -> int | None:
    """Choose the closest valid cell compatible with an independent drainage area.

    Follow the catchment-area matching criterion tested in PyPSA-Zambia:
    abs(GloFAS area / reference area - 1) <= area_tolerance. Restrict the
    search to a spherical radius, including the dateline. Exact distance ties
    remain unresolved rather than selecting a cell by array iteration order.
    """
    if uparea.shape != ldd.shape or ldd.shape != (len(lat), len(lon)):
        raise ValueError("LDD and upstream area must share the same grid")
    if not np.isfinite(search_radius_km) or search_radius_km <= 0:
        raise ValueError("Search radius must be positive and finite")
    if not np.isfinite(area_tolerance) or not 0 <= area_tolerance <= 1:
        raise ValueError("Area tolerance must be within [0, 1]")
    if (
        not np.isfinite(reference_area_km2)
        or reference_area_km2 <= 0
        or not np.isfinite(latitude)
        or not np.isfinite(longitude)
        or abs(latitude) > 90
    ):
        return None
    angular = search_radius_km / 6371.0088
    rows = np.flatnonzero(np.abs(lat - latitude) <= np.rad2deg(angular) + 1e-10)
    if not len(rows):
        return None
    if angular >= np.deg2rad(90 - abs(latitude)):
        cols = np.arange(len(lon))
    else:
        bound = np.rad2deg(
            np.arcsin(np.clip(np.sin(angular) / np.cos(np.deg2rad(latitude)), -1, 1))
        )
        cols = np.flatnonzero(
            np.abs((lon - longitude + 180) % 360 - 180) <= bound + 1e-10
        )
    rr, cc = np.meshgrid(rows, cols, indexing="ij")
    area = uparea[rr, cc]
    distances = great_circle_km(latitude, longitude, lat[rr], lon[cc])
    valid = (
        np.isin(ldd[rr, cc], list(OFFSETS) + [5])
        & np.isfinite(area)
        & (area > 0)
        & (np.abs(area / (reference_area_km2 * 1e6) - 1) <= area_tolerance + 1e-12)
        & (distances <= search_radius_km + 1e-9)
    )
    if not valid.any():
        return None
    nearest = valid & np.isclose(distances, distances[valid].min(), rtol=0, atol=1e-8)
    if nearest.sum() != 1:
        return None
    return int(rr[nearest][0] * len(lon) + cc[nearest][0])


def downstream_path_km(
    graph: Mapping[int, int | None],
    next_nodes: Mapping[int, int | None],
    lat: np.ndarray,
    lon: np.ndarray,
) -> dict[int, float]:
    """Measure distance along LDD cell-centre paths to the next occupied node.

    This is grid-scale channel distance, not measured channel length. Paths
    ending at an outlet without another plant have no inter-node distance.
    """
    distances = {}
    for source, target in next_nodes.items():
        if target is None:
            continue
        path = [source]
        while path[-1] != target:
            nxt = graph[path[-1]]
            if nxt is None:
                raise ValueError(f"LDD path from {source} does not reach {target}")
            path.append(nxt)
        rows, cols = np.divmod(path, len(lon))
        distance = great_circle_km(
            lat[rows[:-1]], lon[cols[:-1]], lat[rows[1:]], lon[cols[1:]]
        )
        distances[source] = float(distance.sum())
    return distances


def read_glofas_static(dataset: xr.Dataset, variable: str) -> xr.DataArray:
    """Accept native ECMWF variable and dimension names or GDAL exports."""
    name = variable if variable in dataset.data_vars else "Band1"
    if name not in dataset.data_vars:
        raise ValueError(f"Missing GloFAS static variable: {variable}")
    data = dataset[name]
    aliases = {"latitude": "lat", "longitude": "lon"}
    return data.rename(
        {key: value for key, value in aliases.items() if key in data.dims}
    )


def topology_cells(topology: pd.DataFrame) -> pd.DataFrame:
    """Deduplicate assigned drainage cells without resolving shared plants."""
    if (
        topology.attrs.get("topology_method") != "glofas_ldd"
        or topology.attrs.get("glofas_version") != "4.0"
    ):
        raise ValueError(
            "Native GloFAS discharge diagnostics require GloFAS v4 LDD topology"
        )
    assigned = topology.dropna(subset=["drainage_node_id"])
    cells = assigned[["drainage_node_id", *CELL_COLUMNS]].drop_duplicates()
    if cells["drainage_node_id"].duplicated().any():
        raise ValueError("Inconsistent topology records for a shared drainage node")
    if cells.empty:
        raise ValueError("No assigned GloFAS drainage cells")
    if not np.isfinite(
        cells[["cell_latitude", "cell_longitude"]].to_numpy(dtype=float)
    ).all():
        raise ValueError("Assigned GloFAS cells require finite geographic coordinates")
    cells = cells.set_index("drainage_node_id").sort_index()
    cells.index = cells.index.astype(int)
    return cells
