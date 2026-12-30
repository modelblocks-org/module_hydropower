"""Common node-level local inflow interface for ERA5 and GloFAS."""

import sys
from typing import TYPE_CHECKING, Any

import pandas as pd
from _hydro_bias import correct_local_inflow, topology_id

if TYPE_CHECKING:
    snakemake: Any


def prepare_local_inflow(topology, native, source, method="none", factors=None):
    """Preserve native intervals and expose corrected local source volumes.

    GloFAS delivery is an effective reference attenuation, not recalibrated
    by a local source factor. ERA5 assumes lossless transfers. Its within-
    catchment routing case does not specify delays between occupied nodes.
    No cumulative reference inflow or outflow is independently scaled.
    """
    if source == "glofas":
        if (
            topology.attrs.get("topology_method") != "glofas_ldd"
            or native.attrs.get("topology_method") != "glofas_ldd"
        ):
            raise ValueError("GloFAS local inflow requires LDD water balance")
        quantity = "glofas_effective_local_inflow"
        local = native.xs("local_inflow_m3", level="quantity")
        delivery = native.xs("delivery_fraction", level="quantity")
        reservoir_aware = native.attrs.get("reservoir_aware", False)
        timestep = 86400
    elif source == "era5":
        if (
            topology.attrs.get("topology_method") != "hydrobasins"
            or native.attrs.get("topology_method") != "hydrobasins"
        ):
            raise ValueError("ERA5 local inflow requires HydroBASINS routed runoff")
        quantity = "era5_routed_local_runoff"
        local = native
        delivery = native.where(native.isna(), 1.0)
        reservoir_aware = False
        timestep = 3600
    else:
        raise ValueError(f"Unsupported local inflow source: {source}")
    local = local.copy()
    local.columns = local.columns.astype(str)
    delivery = delivery.copy()
    delivery.columns = delivery.columns.astype(str)
    expected_nodes = set(topology.drainage_node_id.dropna().astype(int).astype(str))
    if (
        set(local.columns) != expected_nodes
        or not local.index.equals(delivery.index)
        or not local.columns.equals(delivery.columns)
    ):
        raise ValueError("Local inflow and delivery do not match topology nodes")
    for case in local.index.get_level_values("case").unique():
        times = pd.DatetimeIndex(local.loc[case].index)
        if (
            len(times) < 2
            or not ((times[1:] - times[:-1]).total_seconds() == timestep).all()
        ):
            raise ValueError("Native local inflow time axis has invalid intervals")
    if not (delivery.isna() | (delivery.ge(0) & delivery.le(1))).all().all():
        raise ValueError("Invalid delivery fraction")
    graph_id = topology_id(topology, quantity, reservoir_aware)
    corrected, scale, summary = correct_local_inflow(
        local, method, factors, quantity, graph_id
    )
    result = (
        pd.concat(
            {
                "local_inflow_m3": corrected,
                "original_local_inflow_m3": local,
                "delivery_fraction": delivery,
                "bias_factor": scale,
            },
            names=["quantity"],
        )
        .reorder_levels(["case", "quantity", "time"])
        .sort_index()
    )
    result.attrs = {
        "source": source,
        "source_quantity": quantity,
        "topology_id": graph_id,
        "timestep_seconds": timestep,
        "volume_units": "m3 per native timestep",
        "bias_correction": method,
        "reservoir_aware": bool(reservoir_aware),
        "independently_validated": False,
        "inter_node_delays": "cascade_transfers"
        if source == "glofas"
        else "not specified",
        "unassigned_powerplants": topology.loc[
            topology.drainage_node_id.isna(), "powerplant_id"
        ].tolist(),
    }
    return result, summary


def main() -> None:
    """Export the common interface and correction provenance."""
    factors = (
        pd.read_parquet(snakemake.input.factors[0]) if snakemake.input.factors else None
    )
    result, summary = prepare_local_inflow(
        pd.read_parquet(snakemake.input.topology),
        pd.read_parquet(snakemake.input.native),
        snakemake.params.source,
        snakemake.params.method,
        factors,
    )
    result.to_parquet(snakemake.output.inflow)
    summary.to_parquet(snakemake.output.summary, index=False)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    main()
