"""Write exact reservoir-outlet match diagnostics for the occupied LDD nodes."""

import sys
from typing import TYPE_CHECKING, Any

import pandas as pd
import xarray as xr
from _glofas_ldd import read_glofas_static
from _glofas_reservoir_balance import match_reservoir_outlets

if TYPE_CHECKING:
    snakemake: Any


def main() -> None:
    """Identify inlets without changing the existing plant or resource topology."""
    topology = pd.read_parquet(snakemake.input.topology)
    inventory = pd.read_parquet(
        snakemake.input.inventory, columns=["powerplant_id", "technology"]
    )
    with (
        xr.open_dataset(snakemake.input.ldd) as ldd,
        xr.open_dataset(snakemake.input.reservoirs) as reservoirs,
    ):
        result = match_reservoir_outlets(
            topology,
            inventory,
            read_glofas_static(ldd, "ldd"),
            read_glofas_static(reservoirs, "res"),
            snakemake.params.reservoir_technology,
        )
    result.to_parquet(snakemake.output.matches, index=False)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    main()
