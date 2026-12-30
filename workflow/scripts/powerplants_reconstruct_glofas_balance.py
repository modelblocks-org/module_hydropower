"""Export a conservative, node-level inflow and transfer representation."""

import sys
from typing import TYPE_CHECKING, Any

import pandas as pd
from _glofas_balance import reconstruct_water_balance
from _glofas_reservoir_balance import prepare_glofas_routing

if TYPE_CHECKING:
    snakemake: Any


def reconstruct_glofas_balance(topology, discharge, velocities, reservoir_matches=None):
    """Build alternative lag cases on the same native cells as the topology.

    This produces a candidate effective water-balance representation, not a
    calibrated hydrological model or a per-plant allocation. Shared drainage
    nodes appear once. No global, country or plant bias factor is assumed.
    """
    inflow, outflow, downstream, cases, lag_cases = prepare_glofas_routing(
        topology, discharge, velocities, reservoir_matches
    )
    series = {}
    for case in cases:
        quantities = reconstruct_water_balance(
            outflow, downstream, lag_cases[case], inflow
        )
        series[case] = pd.concat(quantities, names=["quantity", "time"])
    result = pd.concat(series, names=["case", "quantity", "time"])
    result.columns = result.columns.astype(str)
    result.attrs = {
        "volume_units": "m3 per day",
        "delivery_fraction_units": "dimensionless",
        "topology_method": "glofas_ldd",
        "glofas_version": "4.0",
        "reservoir_aware": reservoir_matches is not None,
        "candidate_effective_balance": True,
        "independently_validated": False,
        "unassigned_powerplants": topology.loc[
            topology.drainage_node_id.isna(), "powerplant_id"
        ].tolist(),
        "transfer_convention": "Apply the receiving node delivery fraction to delayed upstream releases; do not also subtract reference removal.",
    }
    return result


def main() -> None:
    """Combine native discharge across years before computing travel delays."""
    topology = pd.read_parquet(snakemake.input.topology)
    discharge = pd.concat(
        [pd.read_parquet(path) for path in snakemake.input.discharge]
    ).sort_index()
    matches = (
        pd.read_parquet(snakemake.input.reservoir_matches[0])
        if snakemake.input.reservoir_matches
        else None
    )
    balance = reconstruct_glofas_balance(
        topology, discharge, snakemake.params.velocities, matches
    )
    balance.to_parquet(snakemake.output.balance)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    main()
