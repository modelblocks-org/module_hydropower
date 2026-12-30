"""Explicit, topology-specific local water-volume corrections."""

import hashlib
import json
import warnings

import numpy as np
import pandas as pd

FACTOR_COLUMNS = [
    "quantity",
    "topology_id",
    "case",
    "drainage_node_id",
    "month",
    "factor",
    "reference_start",
    "reference_end",
    "reference_source",
]


def topology_id(topology, quantity, reservoir_aware=False):
    """Fingerprint the occupied drainage graph, independent of plant row order.

    Incremental inflow depends on the upstream partition, not just the
    receiving cell. Including the whole graph prevents accidental reuse
    after changing the represented network.
    """
    nodes = topology.dropna(subset=["drainage_node_id"])[
        ["drainage_node_id", "downstream_node_id"]
    ].drop_duplicates()
    if nodes.drainage_node_id.duplicated().any():
        raise ValueError("Inconsistent downstream assignments")
    nodes = nodes.sort_values("drainage_node_id")
    graph = [
        [int(node), None if pd.isna(target) else int(target)]
        for node, target in nodes.itertuples(index=False, name=None)
    ]
    metadata = {
        "quantity": quantity,
        "reservoir_aware": bool(reservoir_aware),
        "topology_method": topology.attrs.get("topology_method"),
        "glofas_version": topology.attrs.get("glofas_version"),
        "grid_shape": topology.attrs.get("grid_shape"),
        "first_latitude": topology.attrs.get("first_latitude"),
        "first_longitude": topology.attrs.get("first_longitude"),
        "grid_spacing_degrees": topology.attrs.get("grid_spacing_degrees"),
        "graph": graph,
    }
    return hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest()


def correct_local_inflow(local, method, factors, quantity, graph_id):
    """Scale non-negative local volumes only, keeping missing warm-up intact.

    No inferred factors or legacy generation multipliers are applied.
    Missing node/case factors leave that input unchanged, with a warning.
    A supplied incompatible factor is rejected instead of silently reused.
    """
    if method not in {"none", "annual", "monthly"}:
        raise ValueError(f"Unknown bias correction method: {method}")
    if list(local.index.names) != ["case", "time"] or not local.index.is_unique:
        raise ValueError("Local inflow requires unique case/time rows")
    if (
        not local.columns.is_unique
        or np.isinf(local.to_numpy()).any()
        or local.lt(0).any().any()
    ):
        raise ValueError("Local inflow must be non-negative with unique nodes")
    result = local.copy()
    result.columns = result.columns.astype(str)
    if not result.columns.is_unique:
        raise ValueError("Duplicate string node identifiers")
    scale = pd.DataFrame(1.0, index=result.index, columns=result.columns)
    provenance = {}
    if method != "none":
        if factors is None or factors.empty:
            raise ValueError(
                "Bias correction requires a non-empty external factor table"
            )
        missing = set(FACTOR_COLUMNS) - set(factors)
        if missing:
            raise ValueError(f"Missing correction columns: {sorted(missing)}")
        f = factors[FACTOR_COLUMNS].copy()
        for col in set(FACTOR_COLUMNS) - {"factor", "month"}:
            f[col] = f[col].astype("string").str.strip()
            if f[col].isna().any() or f[col].eq("").any():
                raise ValueError(f"Empty correction metadata: {col}")
        if not f.quantity.eq(quantity).all() or not f.topology_id.eq(graph_id).all():
            raise ValueError(
                "Correction quantity or topology does not match local inflow"
            )
        if not set(f.case).issubset(result.index.get_level_values("case")) or not set(
            f.drainage_node_id
        ).issubset(result.columns):
            raise ValueError("Correction targets an unknown case or node")
        f["month"] = pd.to_numeric(f.month, errors="raise")
        f["factor"] = pd.to_numeric(f.factor, errors="raise")
        if (
            not f.month.isin(range(13)).all()
            or not np.isfinite(f.factor).all()
            or f.factor.le(0).any()
        ):
            raise ValueError(
                "Factors must be finite and positive; months must be 0 to 12"
            )
        if f.duplicated(["case", "drainage_node_id", "month"]).any():
            raise ValueError("Duplicate correction factor")
        start = pd.to_datetime(f.reference_start, errors="raise")
        end = pd.to_datetime(f.reference_end, errors="raise")
        if start.isna().any() or end.isna().any() or start.gt(end).any():
            raise ValueError("Invalid correction reference period")
        months = [0] if method == "annual" else list(range(1, 13))
        f = f.loc[f.month.isin(months)]
        if f.empty:
            raise ValueError(f"No {method} correction factors supplied")
        for (case, node), group in f.groupby(["case", "drainage_node_id"]):
            if set(group.month) != set(months):
                raise ValueError(f"Incomplete {method} factors for {case}/{node}")
            selected = result.index.get_level_values("case") == case
            time = pd.DatetimeIndex(result.index.get_level_values("time")[selected])
            values = group.set_index("month").factor
            scale.loc[selected, node] = (
                values.loc[0]
                if method == "annual"
                else time.month.map(values).to_numpy()
            )
            provenance[case, node] = (
                group[
                    [
                        "month",
                        "factor",
                        "reference_start",
                        "reference_end",
                        "reference_source",
                    ]
                ]
                .sort_values("month")
                .to_json(orient="records")
            )
        absent = [
            (case, node)
            for case in result.index.get_level_values("case").unique()
            for node in result
            if (case, node) not in provenance
        ]
        if absent:
            warnings.warn(
                f"No {method} local inflow correction for {len(absent)} case/node pairs; retaining original volumes.",
                stacklevel=2,
            )
    corrected = result * scale
    if np.isinf(corrected.to_numpy()).any():
        raise ValueError("Corrected local inflow is not finite")
    records = []
    for case in result.index.get_level_values("case").unique():
        for node in result:
            records.append(
                {
                    "case": case,
                    "drainage_node_id": node,
                    "quantity": quantity,
                    "topology_id": graph_id,
                    "method": method if (case, node) in provenance else "none",
                    "factor_provenance": provenance.get((case, node), "[]"),
                }
            )
    return corrected, scale, pd.DataFrame(records)
