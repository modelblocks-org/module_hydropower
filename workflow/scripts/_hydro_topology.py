"""Utilities for reducing a directed drainage network to occupied nodes."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import geopandas as gpd
    import pandas as pd


def next_occupied_nodes(
    downstream: Mapping[int, int | None], occupied: Iterable[int]
) -> dict[int, int | None]:
    """Find the first occupied downstream node for every occupied node.

    ``downstream`` maps each node to its immediate downstream neighbour, or
    ``None`` for an outlet. Unoccupied intermediate nodes are traversed without
    imposing any administrative boundaries. Missing references and cycles in
    the relevant drainage network are rejected rather than treated as outlets.

    The returned graph is at drainage-node resolution; no ordering of multiple
    plants at the same node is inferred.
    """
    occupied = set(occupied)
    missing = occupied.difference(downstream)
    if missing:
        raise ValueError(
            f"Occupied nodes missing from drainage network: {sorted(missing)}"
        )

    # Cache paths through unoccupied nodes to avoid repeated traversal.
    resolved: dict[int, int | None] = {}
    result: dict[int, int | None] = {}
    for source in sorted(occupied):
        current = downstream[source]
        path: list[int] = []
        seen: set[int] = set()
        while current is not None and current not in occupied:
            if current in resolved:
                current = resolved[current]
                break
            if current in seen:
                raise ValueError(f"Cycle in drainage network at node {current}")
            if current not in downstream:
                raise ValueError(
                    f"Missing downstream node {current} from node {source}"
                )
            seen.add(current)
            path.append(current)
            current = downstream[current]
        result[source] = current
        resolved.update(dict.fromkeys(path, current))

    # Cycles involving occupied nodes can only be detected on the reduced graph.
    checked: set[int] = set()
    for source in result:
        current = source
        seen = set()
        while current is not None and current not in checked:
            if current in seen:
                raise ValueError(
                    f"Cycle in drainage network at occupied node {current}"
                )
            seen.add(current)
            current = result[current]
        checked.update(seen)

    return result


def plant_connections(
    downstream: Mapping[int, int | None], plant_nodes: Mapping[str, int | None]
) -> list[dict[str, str | int | None]]:
    """Resolve plant connections only where the drainage nodes are unambiguous.

    Return one record per plant, including the next occupied drainage node even
    if its plant cannot be identified uniquely. Never bypass an ambiguous node.
    Plants without a unique drainage node remain explicitly unresolved.
    """
    plants_by_node: dict[int, list[str]] = {}
    for plant, node in plant_nodes.items():
        if node is not None:
            plants_by_node.setdefault(node, []).append(plant)

    next_nodes = next_occupied_nodes(downstream, plants_by_node)
    records = []
    for plant, node in sorted(plant_nodes.items()):
        target_node = next_nodes.get(node) if node is not None else None
        target_plant = None
        if node is None:
            status = "unassigned_node"
        elif len(plants_by_node[node]) > 1:
            status = "ambiguous_source"
        elif target_node is None:
            status = "no_downstream_plant"
        elif len(plants_by_node[target_node]) > 1:
            status = "ambiguous_downstream"
        else:
            target_plant = plants_by_node[target_node][0]
            status = "connected"
        records.append(
            {
                "powerplant_id": plant,
                "drainage_node_id": node,
                "downstream_node_id": target_node,
                "downstream_powerplant_id": target_plant,
                "status": status,
            }
        )
    return records


def incremental_catchments(
    downstream: Mapping[int, int | None], occupied: Iterable[int]
) -> dict[int, int]:
    """Assign each contributing basin to the first occupied node downstream.

    Return a mapping from contributing basin to receiving drainage node.
    Occupied nodes are included in their own catchment, including nodes with
    ambiguous plant membership. Catchments do not overlap; basins downstream
    of the last occupied node or in unrelated river systems are excluded.
    """
    occupied = set(occupied)
    next_occupied_nodes(downstream, occupied)
    upstream: dict[int, list[int]] = {}
    for node, target in downstream.items():
        if target is not None:
            upstream.setdefault(target, []).append(node)
    result: dict[int, int] = {}
    for receiver in sorted(occupied):
        pending = [receiver]
        while pending:
            node = pending.pop()
            if node in result:
                raise ValueError(f"Repeated basin {node} in incremental catchments")
            result[node] = receiver
            pending.extend(n for n in upstream.get(node, []) if n not in occupied)
    return result


def hydrobasins_downstream(basins: pd.DataFrame) -> dict[int, int | None]:
    """Read and validate the HydroBASINS drainage graph."""
    if basins["HYBAS_ID"].isna().any() or basins["HYBAS_ID"].duplicated().any():
        raise ValueError("HydroBASINS requires unique, non-null HYBAS_ID values")
    if basins["NEXT_DOWN"].isna().any():
        raise ValueError("HydroBASINS contains missing NEXT_DOWN values")
    return {
        int(node): int(target) if target != 0 else None
        for node, target in zip(basins["HYBAS_ID"], basins["NEXT_DOWN"], strict=True)
    }


def incremental_subbasins(
    basins: gpd.GeoDataFrame, topology: pd.DataFrame
) -> gpd.GeoDataFrame:
    """Assign original subbasins to the first occupied downstream node."""
    occupied = set(topology["drainage_node_id"].dropna().astype(int))
    if not occupied:
        raise ValueError("No uniquely assigned drainage nodes for local catchments")
    assignment = incremental_catchments(hydrobasins_downstream(basins), occupied)
    fields = (
        ["HYBAS_ID", "DIST_MAIN", "geometry"]
        if "DIST_MAIN" in basins
        else ["HYBAS_ID", "geometry"]
    )
    selected = basins.loc[basins.HYBAS_ID.isin(assignment), fields].copy()
    selected["drainage_node_id"] = selected.HYBAS_ID.map(assignment)
    return selected
