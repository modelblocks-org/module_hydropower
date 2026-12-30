"""Normalize user-supplied operational parameters for the cascade interface."""

from pathlib import Path

import numpy as np
import pandas as pd

PARAMETERS = ["net_head_m", "turbine_efficiency", "usable_volume_m3"]

WATER_DENSITY_20C_KG_M3 = 998.2
GRAVITY_M_S2 = 9.80665
JOULES_PER_MWH = 3.6e9


def energy_per_m3(net_head_m, turbine_efficiency):
    """Convert explicit net head and efficiency to electrical MWh per m3."""
    head = np.asarray(net_head_m, dtype=float)
    efficiency = np.asarray(turbine_efficiency, dtype=float)
    if (
        np.isinf(head).any()
        or np.isinf(efficiency).any()
        or (head <= 0).any()
        or ((efficiency <= 0) | (efficiency > 1)).any()
    ):
        raise ValueError("Net head must be positive and turbine efficiency in (0, 1]")
    return WATER_DENSITY_20C_KG_M3 * GRAVITY_M_S2 * head * efficiency / JOULES_PER_MWH


def hydraulic_attributes(powerplants, technology_mapping, supplied=None):
    """Align explicit physical parameters to plant IDs; do not infer missing data."""
    ids = powerplants.loc[
        powerplants.technology.isin(technology_mapping.values()), "powerplant_id"
    ].astype(str)
    result = pd.DataFrame(index=pd.Index(ids, name="powerplant_id"))
    columns = [*PARAMETERS, "hydraulic_parameter_source", "reservoir_id"]
    if supplied is not None:
        required = {"powerplant_id", *PARAMETERS, "hydraulic_parameter_source"}
        if not required.issubset(supplied):
            raise ValueError(
                f"Hydraulic parameters missing columns: {sorted(required - set(supplied))}"
            )
        supplied = supplied.set_index("powerplant_id")
        supplied.index = supplied.index.astype(str)
        if not supplied.index.is_unique or not supplied.index.isin(result.index).all():
            raise ValueError("Hydraulic parameters require unique known plant IDs")
        result = supplied.reindex(result.index)
    result = result.reindex(columns=list(dict.fromkeys([*columns, *result.columns])))
    result[PARAMETERS] = result[PARAMETERS].apply(pd.to_numeric, errors="raise")
    if (
        np.isinf(result[PARAMETERS].to_numpy(dtype=float)).any()
        or result.usable_volume_m3.lt(0).any()
    ):
        raise ValueError(
            "Physical parameters must be finite and usable volume non-negative"
        )
    documented = (
        result.hydraulic_parameter_source.fillna("").astype(str).str.strip().ne("")
    )
    if (result[PARAMETERS].notna().any(axis=1) & ~documented).any():
        raise ValueError("Supplied hydraulic parameters require explicit provenance")
    for column in PARAMETERS:
        source, quality = column + "_source", column + "_quality"
        present = result[column].notna()
        if source not in result:
            result[source] = result.hydraulic_parameter_source.where(present)
        if quality not in result:
            result[quality] = np.where(present, "reviewed", "missing")
        else:
            result[quality] = (
                result[quality].fillna("reviewed").where(present, "missing")
            )
    result["electric_mwh_per_m3"] = energy_per_m3(
        result.net_head_m, result.turbine_efficiency
    )
    result["usable_energy_mwh"] = result.usable_volume_m3 * result.electric_mwh_per_m3
    result["shared_reservoir"] = (
        result.reservoir_id.notna() & result.reservoir_id.duplicated(keep=False)
    )
    result.loc[result.shared_reservoir, "usable_energy_mwh"] = np.nan
    return result.reset_index()


def read_hydraulic_attributes(
    powerplants_file: Path, technology_mapping: dict, overrides_file: Path | None = None
):
    """Read and normalize the supplied physical parameters."""
    plants = pd.read_parquet(powerplants_file, columns=["powerplant_id", "technology"])
    supplied = pd.read_parquet(overrides_file) if overrides_file else None
    return hydraulic_attributes(plants, technology_mapping, supplied)
