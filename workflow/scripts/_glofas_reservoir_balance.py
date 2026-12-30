"""Estimate reservoir inlet and outlet discharge at explicitly matched LDD cells."""

import numpy as np
import pandas as pd
import xarray as xr
from _glofas_ldd import OFFSETS, topology_cells
from _glofas_residuals import routing_cases, timestep_seconds, travel_time_lags


def adjacent_inlets(
    ldd: np.ndarray, outlet: int, periodic_longitude: bool
) -> list[int]:
    """Find adjacent cells whose drainage direction points into the outlet."""
    rows, cols = ldd.shape
    if not 0 <= outlet < ldd.size:
        raise ValueError("Reservoir outlet lies outside the drainage grid")
    row, col = divmod(outlet, cols)
    inlets = set()
    for code, (dy, dx) in OFFSETS.items():
        r, c = row - dy, col - dx
        if periodic_longitude:
            c %= cols
        if 0 <= r < rows and 0 <= c < cols and ldd[r, c] == code:
            inlet = r * cols + c
            if inlet != outlet:
                inlets.add(inlet)
    return sorted(inlets)


def resolve_outlet_cell(
    ldd: np.ndarray,
    reservoirs: np.ndarray,
    area: np.ndarray,
    cell: int,
    periodic_longitude: bool,
    area_tolerance: float,
) -> tuple[int, str]:
    """Retain exact outlets or identify a unique compatible adjacent upstream outlet.

    Following the PyPSA-Zambia criterion, compare the candidate's drainage
    area with that of the initial cell. Never jump to an unconnected river
    or choose between multiple compatible reservoirs.
    """
    if ldd.shape != reservoirs.shape or ldd.shape != area.shape:
        raise ValueError("Reservoir, LDD and upstream-area grids must align")
    if not 0 <= cell < ldd.size or not 0 <= area_tolerance <= 1:
        raise ValueError("Invalid reservoir cell or area tolerance")

    def is_outlet(node):
        value = reservoirs.flat[node]
        return bool(np.isfinite(value) and value > 0 and value == int(value))

    if is_outlet(cell):
        return cell, "exact_outlet"
    initial_area = area.flat[cell]
    if not np.isfinite(initial_area) or initial_area <= 0:
        return cell, "missing_initial_area"
    candidates = [
        node
        for node in adjacent_inlets(ldd, cell, periodic_longitude)
        if is_outlet(node)
        and np.isfinite(area.flat[node])
        and area.flat[node] > 0
        and abs(area.flat[node] / initial_area - 1) <= area_tolerance + 1e-12
    ]
    if len(candidates) != 1:
        return (
            cell,
            "ambiguous_upstream_outlet" if candidates else "no_compatible_outlet",
        )
    return candidates[0], "upstream_outlet"


def aligned_static_map(data: xr.DataArray, topology: pd.DataFrame) -> np.ndarray:
    """Require the same full grid and row-major numbering as the LDD topology."""
    data = data.rename(
        {
            key: value
            for key, value in {"latitude": "lat", "longitude": "lon"}.items()
            if key in data.dims
        }
    )
    data = data.transpose("lat", "lon").sortby("lat", ascending=False).sortby("lon")
    meta = topology.attrs
    if list(data.shape) != list(meta["grid_shape"]):
        raise ValueError("Static map shape differs from the topology grid")
    spacing = meta["grid_spacing_degrees"]
    lat = meta["first_latitude"] - spacing * np.arange(data.sizes["lat"])
    lon = meta["first_longitude"] + spacing * np.arange(data.sizes["lon"])
    if not np.allclose(data.lat, lat, rtol=0, atol=1e-5) or not np.allclose(
        data.lon, lon, rtol=0, atol=1e-5
    ):
        raise ValueError("Static map coordinates differ from the topology grid")
    return data.values


def match_reservoir_outlets(
    topology: pd.DataFrame,
    inventory: pd.DataFrame,
    ldd: xr.DataArray,
    reservoir_map: xr.DataArray,
    reservoir_technology: str = "reservoir",
) -> pd.DataFrame:
    """Identify exact LISFLOOD reservoir outlets without relocating plants.

    Shared plant cells are represented once. Only cells whose members are
    all reservoir plants can match. Unmatched and mixed-technology cells
    retain ordinary discharge in the diagnostic, with explicit status.
    Repeated reservoir IDs at multiple occupied cells remain unresolved.
    """
    if (
        topology.attrs.get("topology_method") != "glofas_ldd"
        or topology.attrs.get("glofas_version") != "4.0"
    ):
        raise ValueError("Reservoir diagnostics require GloFAS v4 LDD topology")
    directions = aligned_static_map(ldd, topology)
    reservoirs = aligned_static_map(reservoir_map, topology)
    periodic = bool(
        np.isclose(directions.shape[1] * topology.attrs["grid_spacing_degrees"], 360)
    )
    inventory = inventory[["powerplant_id", "technology"]].copy()
    inventory["powerplant_id"] = inventory.powerplant_id.astype(str)
    if not inventory.powerplant_id.is_unique:
        raise ValueError("Duplicate inventory plant IDs")
    plants = topology[["powerplant_id", "drainage_node_id"]].merge(
        inventory, on="powerplant_id", how="left", validate="one_to_one"
    )
    if plants.technology.isna().any():
        raise ValueError("Missing technology for a topology member")
    records = []
    for node, group in plants.dropna(subset=["drainage_node_id"]).groupby(
        "drainage_node_id"
    ):
        node = int(node)
        if not 0 <= node < directions.size:
            raise ValueError("Occupied node lies outside the drainage grid")
        value = reservoirs.flat[node]
        rid = int(value) if np.isfinite(value) and value > 0 else None
        if rid is not None and value != rid:
            raise ValueError("Reservoir map contains a non-integer positive identifier")
        inlets = []
        if not group.technology.eq(reservoir_technology).all():
            status = "mixed_or_nonreservoir_technology"
        elif rid is None:
            status = "no_exact_outlet_match"
        else:
            inlets = adjacent_inlets(directions, node, periodic)
            status = "matched" if inlets else "no_inlet_cells"
        records.append(
            {
                "drainage_node_id": node,
                "reservoir_id": rid,
                "match_status": status,
                "inlet_node_ids": inlets,
            }
        )
    result = pd.DataFrame(
        records,
        columns=["drainage_node_id", "reservoir_id", "match_status", "inlet_node_ids"],
    )
    duplicate = result.reservoir_id.notna() & result.reservoir_id.duplicated(keep=False)
    result.loc[duplicate & result.match_status.eq("matched"), "match_status"] = (
        "ambiguous_reservoir_id"
    )
    result["inlet_node_ids"] = [
        ids if status == "matched" else []
        for ids, status in zip(result.inlet_node_ids, result.match_status, strict=True)
    ]
    return result.astype(
        {"drainage_node_id": "int64", "reservoir_id": "Int64", "match_status": "string"}
    )


def sampling_cells(
    occupied_cells: pd.DataFrame, topology: pd.DataFrame, matches: pd.DataFrame
) -> pd.DataFrame:
    """Extend sampling to the immediate inlets of matched reservoir outlets."""
    if not matches.drainage_node_id.is_unique or set(matches.drainage_node_id) != set(
        occupied_cells.index
    ):
        raise ValueError("Reservoir match records must cover every occupied node once")
    meta = topology.attrs
    rows, cols = meta["grid_shape"]
    extra = {
        int(node)
        for ids in matches.loc[matches.match_status.eq("matched"), "inlet_node_ids"]
        for node in ids
    }
    extra -= set(occupied_cells.index)
    extra = sorted(extra)
    if not extra:
        return occupied_cells.sort_index()
    if any(not 0 <= node < rows * cols for node in extra):
        raise ValueError("Reservoir inlet outside topology grid")
    rr, cc = np.divmod(np.asarray(extra, dtype=int), cols)
    additional = pd.DataFrame(
        {
            "cell_latitude": meta["first_latitude"] - meta["grid_spacing_degrees"] * rr,
            "cell_longitude": meta["first_longitude"]
            + meta["grid_spacing_degrees"] * cc,
        },
        index=pd.Index(extra, name=occupied_cells.index.name),
    )
    return pd.concat([occupied_cells, additional]).sort_index()


def separate_inflow_outflow(
    discharge: pd.DataFrame,
    occupied_nodes: pd.Index,
    matches: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return estimated total inflow and routed outflow on occupied nodes.

    At matched outlets, sum adjacent contributing discharge as an inlet
    estimate. Runoff within the outlet cell, evaporation and other reservoir
    water-balance terms are not measured by this estimate. Unmatched cells
    retain the original discharge proxy. Never copy a reservoir inflow to
    every parallel installation, and never replace a missing inlet by zero.
    """
    rates = discharge.copy()
    rates.columns = rates.columns.astype(int)
    if (
        not rates.columns.is_unique
        or not np.isfinite(rates.to_numpy(dtype=float)).all()
        or (rates < 0).any().any()
    ):
        raise ValueError(
            "Native discharge must be finite, non-negative and unique by cell"
        )
    if not set(occupied_nodes).issubset(rates):
        raise ValueError("Missing occupied-cell discharge")
    if matches is None and set(rates) != set(occupied_nodes):
        raise ValueError("Unexpected extra discharge columns without reservoir matches")
    outflow = rates.loc[:, occupied_nodes].copy()
    inflow = outflow.copy()
    if matches is not None:
        if not matches.drainage_node_id.is_unique or set(
            matches.drainage_node_id
        ) != set(occupied_nodes):
            raise ValueError("Reservoir matches must cover the occupied nodes exactly")
        for row in matches.loc[matches.match_status.eq("matched")].itertuples():
            inlets = list(row.inlet_node_ids)
            if (
                not inlets
                or len(set(inlets)) != len(inlets)
                or row.drainage_node_id in inlets
                or not set(inlets).issubset(rates)
            ):
                raise ValueError(
                    f"Missing or invalid inlet discharge for node {row.drainage_node_id}"
                )
            inflow[row.drainage_node_id] = rates[inlets].sum(axis=1)
    return inflow, outflow


def prepare_glofas_routing(topology, discharge, velocities_m_s, reservoir_matches=None):
    """Prepare native receiving inflows, releases and identical lag cases for diagnostics."""
    cells = topology_cells(topology)
    downstream = {
        int(node): int(target) if pd.notna(target) else None
        for node, target in cells.downstream_node_id.items()
    }
    distance = {
        node: float(cells.loc[node, "downstream_distance_km"])
        for node, target in downstream.items()
        if target is not None
    }
    inflow, discharge = separate_inflow_outflow(
        discharge, cells.index, reservoir_matches
    )
    seconds = timestep_seconds(discharge.index)
    if seconds != 86400:
        raise ValueError(
            "GloFAS residual diagnostics require native daily mean discharge"
        )
    cases = routing_cases(velocities_m_s)
    lags = {
        case: travel_time_lags(downstream, distance, speed, seconds)
        for case, speed in cases.items()
    }
    return inflow, discharge, downstream, cases, lags
