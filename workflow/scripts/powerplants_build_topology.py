"""Build candidate hydropower connections from a selected drainage dataset."""

import shutil
import sys
import tempfile
import warnings
import zipfile
from collections.abc import Callable, Iterable
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any

import _schemas
import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import xarray as xr
from _glofas_ldd import (
    OFFSETS,
    containing_cell,
    downstream_path_km,
    great_circle_km,
    read_glofas_static,
    snap_catchment_area,
    trace_drainage,
)
from _glofas_reservoir_balance import aligned_static_map, resolve_outlet_cell
from _hydro_topology import (
    hydrobasins_downstream,
    next_occupied_nodes,
    plant_connections,
)
from _merit_hydro import MeritUpstreamArea

if TYPE_CHECKING:
    snakemake: Any


TOPOLOGY_DTYPES = {
    "powerplant_id": "string",
    "drainage_node_id": "Int64",
    "downstream_node_id": "Int64",
    "downstream_powerplant_id": "string",
    "status": "string",
}


def hydrobasins_topology(
    powerplants: gpd.GeoDataFrame,
    basins: gpd.GeoDataFrame,
    drainage_graph: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Map plants to unique basins and follow NEXT_DOWN to the next occupied basin.

    A zero NEXT_DOWN marks the end of the HydroBASINS drainage network. Multiple
    plants in one basin cannot be ordered using basin connectivity alone.
    Boundary points intersecting multiple basins are not assigned arbitrarily.
    A separate complete drainage graph permits reading only local polygons.
    """
    if (
        powerplants["powerplant_id"].isna().any()
        or powerplants["powerplant_id"].duplicated().any()
    ):
        raise ValueError("Powerplants require unique, non-null powerplant_id values")

    downstream = hydrobasins_downstream(
        basins if drainage_graph is None else drainage_graph
    )
    matches = gpd.sjoin(
        powerplants[["powerplant_id", "geometry"]].to_crs(basins.crs),
        basins[["HYBAS_ID", "geometry"]],
        how="left",
        predicate="intersects",
    )
    plant_nodes = {}
    for plant, group in matches.groupby("powerplant_id", sort=False):
        nodes = group["HYBAS_ID"].dropna().unique()
        plant_nodes[str(plant)] = int(nodes[0]) if len(nodes) == 1 else None

    records = plant_connections(downstream, plant_nodes)
    return pd.DataFrame(records, columns=list(TOPOLOGY_DTYPES)).astype(TOPOLOGY_DTYPES)


def reference_catchment_areas(
    powerplants: gpd.GeoDataFrame, basins: gpd.GeoDataFrame
) -> pd.Series:
    """Use HydroBASINS UP_AREA (km2), as in Zambia's catchment-area matching.

    A basin's area is defined at its outlet, not the exact plant location.
    Unique within-polygon assignments only; missing, boundary and ambiguous
    assignments remain missing, never an arbitrary reference area.
    """
    if "UP_AREA" not in basins:
        raise ValueError("HydroBASINS reference polygons require UP_AREA in km2")
    points = powerplants[["powerplant_id", "geometry"]].to_crs(basins.crs)
    joined = gpd.sjoin(
        points, basins[["UP_AREA", "geometry"]], how="left", predicate="within"
    )
    joined["powerplant_id"] = joined.powerplant_id.astype(str)
    unique = joined.loc[~joined.powerplant_id.duplicated(keep=False)].set_index(
        "powerplant_id"
    )
    reference = pd.to_numeric(unique.UP_AREA, errors="coerce")
    reference = reference.where(np.isfinite(reference) & reference.gt(0))
    return reference.reindex(powerplants.powerplant_id.astype(str))


def country_matching_coverage(
    inventory: pd.DataFrame, topology: pd.DataFrame, minimum: float
) -> pd.DataFrame:
    """Check reference-area matching coverage by plant count and capacity.

    The denominator is the adjusted conventional-hydro inventory. Dropped
    plants are governed separately by the existing basin-adjustment checks.
    Fallback and unassigned cells never qualify as area-compatible matches.
    """
    if not np.isfinite(minimum) or not 0 <= minimum <= 1:
        raise ValueError("Minimum country coverage must be within [0, 1]")
    required = {"powerplant_id", "country_id", "output_capacity_mw"}
    if not required.issubset(inventory):
        raise ValueError(
            "Country coverage requires plant IDs, country IDs and capacity"
        )
    plants = inventory[list(required)].copy()
    plants["powerplant_id"] = plants.powerplant_id.astype(str)
    if (
        plants.country_id.isna().any()
        or not plants.country_id.astype(str).str.fullmatch("[A-Z]{3}").all()
    ):
        raise ValueError("Country coverage requires valid three-letter country IDs")
    if (
        not np.isfinite(plants.output_capacity_mw).all()
        or plants.output_capacity_mw.lt(0).any()
    ):
        raise ValueError("Country coverage requires finite non-negative capacities")
    if not plants.powerplant_id.is_unique or not topology.powerplant_id.is_unique:
        raise ValueError("Country coverage requires unique plant IDs")
    if set(plants.powerplant_id) != set(topology.powerplant_id.astype(str)):
        raise ValueError(
            "Country coverage requires the same topology and inventory IDs"
        )
    status = topology.set_index(topology.powerplant_id.astype(str))
    plants["matched"] = (
        plants.powerplant_id.map(status.snapping_status).eq("matched")
        & plants.powerplant_id.map(status.drainage_node_id).notna()
    )
    plants["matched_capacity_mw"] = plants.output_capacity_mw.where(plants.matched, 0)
    coverage = plants.groupby("country_id").agg(
        plant_count=("powerplant_id", "size"),
        matched_count=("matched", "sum"),
        capacity_mw=("output_capacity_mw", "sum"),
        matched_capacity_mw=("matched_capacity_mw", "sum"),
    )
    coverage["plant_coverage"] = coverage.matched_count / coverage.plant_count
    coverage["capacity_coverage"] = (
        coverage.matched_capacity_mw / coverage.capacity_mw.replace(0, np.nan)
    )
    coverage["meets_minimum"] = coverage.plant_coverage.ge(minimum) & (
        coverage.capacity_coverage.ge(minimum) | coverage.capacity_mw.eq(0)
    )
    return coverage.reset_index()


REFERENCE_LEVELS = ("06", "08", "10", "12")


def archive_reference_areas(
    powerplants: gpd.GeoDataFrame, archives: list[Path], level: str
) -> pd.Series:
    """Read local reference polygons, one archive at a time.

    Extract only the required shapefile components to avoid relying on
    optional, sometimes invalid, SBN indexes. Never assemble fine-resolution
    global polygons in memory or write a global reference dataset.
    """
    points = powerplants.to_crs(4326)
    result = pd.Series(np.nan, index=points.powerplant_id.astype(str), dtype=float)
    seen = pd.Series(0, index=result.index, dtype=int)
    for archive in archives:
        with (
            zipfile.ZipFile(archive) as source,
            tempfile.TemporaryDirectory() as directory,
        ):
            names = [
                name
                for name in source.namelist()
                if Path(name).name.endswith(f"_lev{level}_v1c.shp")
            ]
            if len(names) != 1:
                raise ValueError(
                    f"{archive}: expected one HydroBASINS level {level} shapefile"
                )
            shape = Path(names[0])
            for suffix in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
                member = str(shape.with_suffix(suffix))
                if suffix == ".cpg" and member not in source.namelist():
                    continue
                with (
                    source.open(member) as src,
                    open(Path(directory) / Path(member).name, "wb") as dst,
                ):
                    shutil.copyfileobj(src, dst)
            path = Path(directory) / shape.name
            info = pyogrio.read_info(path)
            if info["crs"] is None:
                raise ValueError(f"{archive}: missing CRS")
            # HydroBASINS is geographic; reproject points to the actual CRS.
            local_points = points.to_crs(info["crs"])
            bounds = info.get("total_bounds")
            for _, country in local_points.groupby("country_id"):
                west, south, east, north = country.total_bounds
                if bounds is not None and (
                    east < bounds[0]
                    or west > bounds[2]
                    or north < bounds[1]
                    or south > bounds[3]
                ):
                    continue
                basins = gpd.read_file(
                    path, columns=["UP_AREA"], bbox=(west, south, east, north)
                )
                if basins.empty:
                    continue
                joined = gpd.sjoin(
                    country[["powerplant_id", "geometry"]],
                    basins,
                    how="inner",
                    predicate="within",
                )
                if joined.empty:
                    continue
                joined["powerplant_id"] = joined.powerplant_id.astype(str)
                counts = joined.groupby("powerplant_id").size()
                seen.loc[counts.index] += counts
                unique = joined.loc[
                    ~joined.powerplant_id.duplicated(keep=False)
                ].set_index("powerplant_id")
                result.loc[unique.index] = pd.to_numeric(
                    unique.UP_AREA, errors="coerce"
                )
    return result.where(seen.eq(1) & np.isfinite(result) & result.gt(0))


def choose_reference_levels(
    plants: gpd.GeoDataFrame,
    levels: Iterable[str],
    load_references: Callable[[gpd.GeoDataFrame, str], pd.Series],
    evaluate: Callable[[gpd.GeoDataFrame, pd.Series], pd.DataFrame],
    minimum: float,
) -> tuple[pd.Series, pd.DataFrame, pd.DataFrame]:
    """Select the first satisfactory level per country, or the best available.

    Rank unsuccessful candidates by the smaller of count and capacity
    coverage. Resolve ties in favour of the coarser level. Reuse the same
    matching criterion for evaluation and final global topology construction.
    """
    if not np.isfinite(minimum) or not 0 <= minimum <= 1:
        raise ValueError("Minimum country coverage must be within [0, 1]")
    if "country_id" not in plants or plants.country_id.isna().any():
        raise ValueError("Reference-level selection requires country IDs")
    chosen = {}
    best_score = {}
    best_references = {}
    history = []
    pending = set(plants.country_id)
    for level in sorted(set(levels), key=int):
        if not pending:
            break
        subset = plants.loc[plants.country_id.isin(pending)]
        references = load_references(subset, level)
        coverage = country_matching_coverage(
            subset, evaluate(subset, references), minimum
        )
        coverage["reference_level"] = level
        history.append(coverage)
        for row in coverage.itertuples(index=False):
            country = row.country_id
            score = (
                min(row.plant_coverage, row.capacity_coverage)
                if row.capacity_mw > 0
                else row.plant_coverage
            )
            if row.meets_minimum or score > best_score.get(country, -1):
                ids = subset.loc[subset.country_id.eq(country), "powerplant_id"].astype(
                    str
                )
                best_references[country] = references.reindex(ids)
                best_score[country] = score
                chosen[country] = row._asdict()
            if row.meets_minimum:
                pending.remove(country)
    if set(chosen) != set(plants.country_id):
        raise ValueError("No reference levels available for one or more countries")
    selected = (
        pd.DataFrame(list(chosen.values()))
        .sort_values("country_id")
        .reset_index(drop=True)
    )
    for row in selected.loc[~selected.meets_minimum].itertuples():
        warnings.warn(
            f"{row.country_id}: matching coverage below target {minimum:.1%}; "
            f"using level {row.reference_level} (plants {row.plant_coverage:.1%}, "
            f"capacity {row.capacity_coverage:.1%})",
            stacklevel=2,
        )
    return (
        pd.concat(best_references.values()),
        selected,
        pd.concat(history, ignore_index=True),
    )


def glofas_ldd_topology(
    powerplants: gpd.GeoDataFrame,
    directions: xr.DataArray,
    upstream_area: xr.DataArray | None = None,
    snapping: dict | None = None,
    merit: MeritUpstreamArea | None = None,
    reference_areas: pd.Series | None = None,
    reference_archives: list[Path] | None = None,
    reservoir_map: xr.DataArray | None = None,
    reservoir_technology: str = "reservoir",
) -> pd.DataFrame:
    """Assign plants to containing LDD cells and trace candidate cascades.

    Geometric assignment is the default. The other methods use the closest
    cell compatible with an independent reference drainage area.
    IDs refer to the full input grid, latitude descending, longitude ascending.
    """
    if (
        powerplants["powerplant_id"].isna().any()
        or powerplants["powerplant_id"].duplicated().any()
    ):
        raise ValueError("Powerplants require unique, non-null powerplant_id values")
    if set(directions.dims) != {"lat", "lon"}:
        raise ValueError("LDD requires lat and lon dimensions")
    directions = (
        directions.transpose("lat", "lon").sortby("lat", ascending=False).sortby("lon")
    )
    lat = directions.lat.values.astype(float)
    lon = directions.lon.values.astype(float)
    for axis, coords in (("latitude", -lat), ("longitude", lon)):
        if (
            len(coords) < 2
            or not np.isfinite(coords).all()
            or not np.allclose(np.diff(coords), 0.05, rtol=0, atol=1e-5)
        ):
            raise ValueError(
                f"Expected regular 0.05-degree GloFAS v4 {axis} coordinates"
            )
    ldd = directions.values
    snapping = snapping or {"method": "nearest"}
    method = snapping.get("method", "nearest")
    area = None
    if method in {"catchment_area", "merit_hydro"} or reservoir_map is not None:
        if upstream_area is None:
            raise ValueError(
                "Upstream-area snapping requires the GloFAS upstream-area map"
            )
        upstream_area = (
            upstream_area.transpose("lat", "lon")
            .sortby("lat", ascending=False)
            .sortby("lon")
        )
        if (
            upstream_area.shape != ldd.shape
            or not np.allclose(lat, upstream_area.lat.values, rtol=0, atol=1e-5)
            or not np.allclose(lon, upstream_area.lon.values, rtol=0, atol=1e-5)
        ):
            raise ValueError("LDD and upstream-area grid coordinates do not match")
        area = upstream_area.values
    if method not in {"nearest", "catchment_area", "merit_hydro"}:
        raise ValueError(f"Unsupported river snapping method: {method}")
    reservoirs = None
    periodic = bool(np.isclose(0.05 * len(lon), 360.0))
    if reservoir_map is not None:
        if "technology" not in powerplants:
            raise ValueError("Reservoir matching requires plant technology")
        grid = pd.DataFrame()
        grid.attrs = {
            "grid_shape": list(ldd.shape),
            "first_latitude": float(lat[0]),
            "first_longitude": float(lon[0]),
            "grid_spacing_degrees": 0.05,
        }
        reservoirs = aligned_static_map(reservoir_map, grid)

    if method == "merit_hydro" and merit is None:
        raise ValueError("MERIT Hydro snapping requires extracted upstream-area tiles")
    on_unmatched = snapping.get("on_unmatched", "nearest")
    if on_unmatched not in {"nearest", "raise"}:
        raise ValueError(f"Unknown unmatched-cell policy: {on_unmatched}")
    radius = snapping.get("search_radius_km", 15.0)
    tolerance = snapping.get("area_tolerance", 0.20)
    if (
        not np.isfinite(radius)
        or radius <= 0
        or not np.isfinite(tolerance)
        or not 0 <= tolerance <= 1
    ):
        raise ValueError("Invalid search radius or area tolerance")

    def match_area(point, expected):
        if (
            point is None
            or point.is_empty
            or point.geom_type != "Point"
            or pd.isna(expected)
            or not np.isfinite(expected)
            or expected <= 0
        ):
            return None
        return snap_catchment_area(
            ldd, area, lat, lon, point.y, point.x, float(expected), radius, tolerance
        )

    selected_levels = None
    coverage_history = None
    if method == "catchment_area":
        if reference_archives is not None:

            def evaluate(subset, references):
                cells = [
                    match_area(
                        plant.geometry, references.get(str(plant.powerplant_id), np.nan)
                    )
                    for plant in subset.to_crs(4326).itertuples()
                ]
                return pd.DataFrame(
                    {
                        "powerplant_id": subset.powerplant_id.astype(str).to_numpy(),
                        "drainage_node_id": pd.array(cells, dtype="Int64"),
                        "snapping_status": [
                            "matched" if cell is not None else "unmatched"
                            for cell in cells
                        ],
                    }
                )

            if not powerplants.empty:
                reference_areas, selected_levels, coverage_history = (
                    choose_reference_levels(
                        powerplants,
                        REFERENCE_LEVELS,
                        lambda plants, level: archive_reference_areas(
                            plants, reference_archives, level
                        ),
                        evaluate,
                        snapping.get("min_country_coverage", 0.90),
                    )
                )
            else:
                reference_areas = pd.Series(dtype=float)
        if reference_areas is None or not reference_areas.index.is_unique:
            raise ValueError(
                "Catchment-area matching requires unique plant reference areas"
            )
        reference_areas = reference_areas.copy()
        reference_areas.index = reference_areas.index.astype(str)
    plant_cells = {}
    diagnostics = {}
    merit_diagnostics = {}
    expected_areas = {}
    match_status = {}
    original_cells = {}
    outlet_status = {}
    for plant in powerplants.to_crs(4326).itertuples():
        plant_id = str(plant.powerplant_id)
        point = plant.geometry
        cell = None
        status = "invalid_geometry"
        if point is not None and not point.is_empty and point.geom_type == "Point":
            geometric = containing_cell(lat, lon, point.y, point.x)
            if method == "nearest":
                cell = geometric
                status = "nearest"
            else:
                expected = None
                if method == "catchment_area":
                    expected = reference_areas.get(plant_id, np.nan)
                else:
                    # Use a fixed fine-grid river search to obtain an independent
                    # reference area, not another user-selectable scoring formula.
                    reference = merit.lookup(point.y, point.x, 1, 10)
                    if reference is not None:
                        expected, merit_distance = reference
                        merit_diagnostics[plant_id] = (expected, merit_distance)
                if (
                    expected is not None
                    and pd.notna(expected)
                    and np.isfinite(expected)
                    and expected > 0
                ):
                    expected_areas[plant_id] = float(expected)
                    cell = match_area(point, expected)
                    status = "matched" if cell is not None else "no_compatible_cell"
                else:
                    status = "missing_reference_area"
                if cell is None and on_unmatched == "nearest":
                    cell = geometric
                    status = "fallback_nearest_" + status
        if cell is not None:
            code = ldd.flat[cell]
            if code != 5 and code not in OFFSETS:
                cell = None
                status = "invalid_ldd_cell"
        elif status == "nearest":
            status = "unassigned_nearest"
        if cell is None and method != "nearest" and on_unmatched == "raise":
            raise ValueError(f"Unmatched plant {plant_id}: {status}")
        if reservoirs is not None:
            original_cells[plant_id] = cell
            result = "not_reservoir"
            if plant.technology == reservoir_technology:
                result = "unassigned_cell"
                if cell is not None:
                    candidate, result = resolve_outlet_cell(
                        ldd, reservoirs, area, cell, periodic, tolerance
                    )
                    if (
                        candidate != cell
                        and method != "nearest"
                        and status == "matched"
                    ):
                        # Do not undo the independent reference-area match or
                        # exceed its configured displacement bound.
                        r, c = divmod(candidate, len(lon))
                        if (
                            abs(
                                area.flat[candidate] / (expected_areas[plant_id] * 1e6)
                                - 1
                            )
                            > tolerance + 1e-12
                            or great_circle_km(point.y, point.x, lat[r], lon[c])
                            > radius + 1e-9
                        ):
                            candidate = cell
                            result = "outside_reference_constraints"
                    cell = candidate
            outlet_status[plant_id] = result
        plant_cells[plant_id] = cell
        match_status[plant_id] = status
        if cell is not None:
            r, c = divmod(cell, len(lon))
            diagnostics[plant_id] = (
                float(lat[r]),
                float(lon[c]),
                float(great_circle_km(point.y, point.x, lat[r], lon[c])),
                float(area[r, c]) if area is not None else np.nan,
            )

    occupied = {cell for cell in plant_cells.values() if cell is not None}
    graph = trace_drainage(ldd, occupied, periodic_longitude=periodic)
    next_nodes = next_occupied_nodes(graph, occupied)
    distances = downstream_path_km(graph, next_nodes, lat, lon)
    records = plant_connections(graph, plant_cells)
    topology = pd.DataFrame(records, columns=list(TOPOLOGY_DTYPES)).astype(
        TOPOLOGY_DTYPES
    )
    for i, col in enumerate(
        ("cell_latitude", "cell_longitude", "snap_distance_km", "upstream_area_m2")
    ):
        topology[col] = (
            topology["powerplant_id"]
            .map({k: v[i] for k, v in diagnostics.items()})
            .astype(float)
        )
    topology["downstream_distance_km"] = (
        topology["drainage_node_id"].map(distances).astype(float)
    )
    topology["snapping_status"] = topology.powerplant_id.map(match_status).astype(
        "string"
    )
    if method != "nearest":
        topology["reference_area_km2"] = topology.powerplant_id.map(
            expected_areas
        ).astype(float)
        topology["upstream_area_ratio"] = (
            topology.upstream_area_m2 / 1e6 / topology.reference_area_km2
        )
    if method == "merit_hydro":
        for i, col in enumerate(("merit_upstream_area_km2", "merit_snap_distance_km")):
            topology[col] = topology.powerplant_id.map(
                {k: v[i] for k, v in merit_diagnostics.items()}
            ).astype(float)
    if reservoirs is not None:
        topology["pre_reservoir_node_id"] = topology.powerplant_id.map(
            original_cells
        ).astype("Int64")
        topology["reservoir_outlet_status"] = topology.powerplant_id.map(
            outlet_status
        ).astype("string")
    topology.attrs = {
        "grid_shape": list(ldd.shape),
        "first_latitude": float(lat[0]),
        "first_longitude": float(lon[0]),
        "grid_spacing_degrees": 0.05,
        "cell_assignment": method,
        "river_snapping": snapping,
        "reservoir_outlet_matching": reservoir_map is not None,
    }
    if selected_levels is not None:
        levels = selected_levels.set_index("country_id").reference_level
        countries = powerplants.set_index(
            powerplants.powerplant_id.astype(str)
        ).country_id
        topology["reference_pfafstetter_level"] = (
            topology.powerplant_id.map(countries).map(levels).astype("string")
        )
        topology.attrs["reference_level_selection"] = (
            selected_levels.astype(object)
            .where(pd.notna(selected_levels), None)
            .to_dict("records")
        )
        topology.attrs["reference_level_trials"] = (
            coverage_history.astype(object)
            .where(pd.notna(coverage_history), None)
            .to_dict("records")
        )
    return topology


def powerplants_build_topology(
    powerplants: gpd.GeoDataFrame,
    topology_data_file: Path,
    technology_mapping: dict[str, str],
    method: str,
    upstream_area_file: Path | None = None,
    snapping: dict | None = None,
    merit_directory: Path | None = None,
    reference_basins_file: Path | None = None,
    reference_archives: list[Path] | None = None,
    reservoir_file: Path | None = None,
) -> pd.DataFrame:
    """Build candidate connections for the provided conventional hydro inventory."""
    if method == "hydrobasins":
        topology = hydrobasins_topology(
            powerplants, gpd.read_parquet(topology_data_file)
        )
    elif method == "glofas_ldd":
        with xr.open_dataset(topology_data_file, mask_and_scale=False) as dataset:
            if upstream_area_file is None:
                if reservoir_file is not None:
                    raise ValueError("Reservoir matching requires upstream-area data")
                topology = glofas_ldd_topology(
                    powerplants, read_glofas_static(dataset, "ldd"), snapping=snapping
                )
            else:
                reference_areas = None
                if reference_basins_file is not None:
                    reference_areas = reference_catchment_areas(
                        powerplants,
                        gpd.read_parquet(
                            reference_basins_file, columns=["UP_AREA", "geometry"]
                        ),
                    )
                with ExitStack() as stack:
                    area = stack.enter_context(xr.open_dataset(upstream_area_file))
                    reservoir = (
                        stack.enter_context(xr.open_dataset(reservoir_file))
                        if reservoir_file is not None
                        else None
                    )
                    topology = glofas_ldd_topology(
                        powerplants,
                        read_glofas_static(dataset, "ldd"),
                        read_glofas_static(area, "uparea"),
                        snapping,
                        MeritUpstreamArea(merit_directory)
                        if merit_directory is not None
                        else None,
                        reference_areas,
                        reference_archives,
                        read_glofas_static(reservoir, "res")
                        if reservoir is not None
                        else None,
                        technology_mapping["reservoir"],
                    )
        topology.attrs["glofas_version"] = "4.0"
    else:
        raise ValueError(f"Unsupported topology method: {method}")
    topology.attrs["topology_method"] = method
    if method == "glofas_ldd" and (snapping or {}).get("method") == "catchment_area":
        minimum = snapping.get("min_country_coverage", 0.90)
        coverage = country_matching_coverage(powerplants, topology, minimum)
        print(
            "Reference-area matching coverage by country:\n"
            + coverage.to_string(index=False),
            file=sys.stderr,
        )
        failed = coverage.loc[~coverage.meets_minimum, "country_id"].tolist()
        if failed and reference_archives is None:
            warnings.warn(
                f"Reference-area matching coverage below {minimum:.1%} for {failed}; keeping the supplied reference level.",
                stacklevel=2,
            )
        if "reference_level_trials" in topology.attrs:
            print(
                "Reference-level trials:\n"
                + pd.DataFrame(topology.attrs["reference_level_trials"]).to_string(
                    index=False
                ),
                file=sys.stderr,
            )
        topology.attrs["country_matching_coverage"] = (
            coverage.astype(object).where(pd.notna(coverage), None).to_dict("records")
        )
    return topology


def main() -> None:
    """Build and save the candidate hydropower topology."""
    technology_mapping = snakemake.params.technology_mapping
    original = gpd.read_parquet(snakemake.input.adjusted_powerplants)
    powerplants = _schemas.PowerplantSchema.validate(original)
    if "country_id" in original:
        powerplants = powerplants.assign(country_id=original.country_id)
    powerplants = powerplants[
        powerplants["technology"].isin(technology_mapping.values())
    ]
    topology = powerplants_build_topology(
        powerplants=powerplants,
        topology_data_file=snakemake.input.topology_data,
        technology_mapping=snakemake.params.technology_mapping,
        method=snakemake.params.method,
        upstream_area_file=snakemake.input.upstream_area[0]
        if snakemake.input.upstream_area
        else None,
        snapping=snakemake.params.snapping,
        reference_archives=list(snakemake.input.reference_basins) or None,
        reservoir_file=snakemake.input.reservoirs[0]
        if snakemake.input.reservoirs
        else None,
        merit_directory=snakemake.input.merit_tiles[0]
        if snakemake.input.merit_tiles
        else None,
    )
    topology.to_parquet(snakemake.output.topology, index=False)
    print(topology["status"].value_counts().to_string(), file=sys.stderr)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    main()
