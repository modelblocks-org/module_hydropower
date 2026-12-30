"""Utility functions for the module."""

from snakemake.io import apply_wildcards


def prefer_existing(file_path):
    """Prevents re-downloads even in forced cases.

    Useful for protecting invariable files.
    """

    def resolve_output(wildcards):
        path = apply_wildcards(str(file_path), wildcards)
        return before_update(path) if exists(path) else path

    return resolve_output


def validate_year_config():
    for name, scenario in config["scenarios"].items():
        start = scenario["years"]["start"]
        end = scenario["years"]["end"]
        if not start < end:
            raise ValueError(
                f"Scenario '{name}': start year must be less than end year. "
                f"Found: '{start},{end}'. Remember: end year data is not included!"
            )


def get_scenario(wildcards) -> dict:
    """Configuration of the requested scenario."""
    return config["scenarios"][wildcards.scenario]


def get_basins_file(wildcards) -> str:
    """Global basins file at the Pfafstetter level of the scenario."""
    level = get_scenario(wildcards)["pfafstetter_level"]
    return f"<resources>/automatic/hydrobasins/global_{level}.parquet"


def get_yearly_cutout_files(inflow_source: str):
    """Yearly cutouts of an inflow source covering the years of the scenario."""

    def yearly_cutout_files(wildcards) -> list[str]:
        years = get_scenario(wildcards)["years"]
        return [
            f"<resources>/automatic/shapes/{wildcards.shapes}/cutout/{inflow_source}/{year}.nc"
            for year in range(years["start"], years["end"])
        ]

    return yearly_cutout_files


def get_generation_adjustement_file(wildcards) -> str:
    """Identify which generation adjustment file to use."""
    source = get_scenario(wildcards)["powerplants"]["generation_adjustement"]
    match source:
        case "EIA":
            return "<statistics_eia>"
        case "user":
            return "<statistics_user>"
        case _:
            raise ValueError(f"Invalid generation adjustment option {source}")


def get_inflow(wildcards) -> dict:
    """Return the validated inflow configuration."""
    return get_scenario(wildcards)["inflow"]


def get_local_era5_cutout_files(wildcards) -> list[str]:
    """ERA5 cutouts covering the full incremental catchments of a scenario."""
    years = get_scenario(wildcards)["years"]
    return [
        f"<resources>/automatic/shapes/{wildcards.shapes}/{wildcards.scenario}/local_catchment_cutout/era5/{year}.nc"
        for year in range(years["start"], years["end"])
    ]


def get_topology_method(wildcards) -> str:
    """Derive the hydraulic topology from the selected inflow source."""
    return "hydrobasins" if get_inflow(wildcards)["source"] == "era5" else "glofas_ldd"


def get_topology_data_file(wildcards) -> str:
    """Select the drainage data required by the inflow source."""
    if get_topology_method(wildcards) == "hydrobasins":
        return get_basins_file(wildcards)
    return "<resources>/automatic/glofas/ldd_v4.nc"


def get_snapping_settings(wildcards) -> dict:
    """Resolve automatic snapping to the geometric native cell."""
    settings = get_inflow(wildcards)["river_snapping"].copy()
    if settings["method"] == "auto":
        settings["method"] = "nearest"
    return settings


def uses_ldd_topology(wildcards) -> bool:
    """Use native GloFAS cells when explicitly requested or required by cascading."""
    inflow = get_inflow(wildcards)
    return inflow["source"] == "glofas" and (
        inflow["cascade"]
        or inflow["reservoir_aware"]
        or inflow["river_snapping"]["method"] != "auto"
    )


def get_snapping_upstream_area(wildcards) -> list[str]:
    """Retrieve upstream area for area-based snapping or reservoir matching."""
    inflow = get_inflow(wildcards)
    if (
        inflow["river_snapping"]["method"] in {"catchment_area", "merit_hydro"}
        or inflow["reservoir_aware"]
    ):
        return ["<resources>/automatic/glofas/uparea_v4.nc"]
    return []


def get_glofas_diagnostic_discharge(wildcards) -> list[str]:
    """Native daily node discharge for GloFAS selected cells."""
    years = get_scenario(wildcards)["years"]
    return [
        f"<resources>/automatic/shapes/{wildcards.shapes}/{wildcards.scenario}/glofas_native_discharge/{year}.parquet"
        for year in range(years["start"], years["end"])
    ]


def get_merit_tiles(wildcards) -> list[str]:
    """Require licensed, extracted MERIT Hydro data only for its snapping method."""
    return (
        ["<merit_hydro_tiles>"]
        if get_inflow(wildcards)["river_snapping"]["method"] == "merit_hydro"
        else []
    )


def get_hydraulic_overrides(wildcards) -> list[str]:
    """Require the optional reviewed hydraulic-parameter table when enabled."""
    return (
        ["<hydraulic_parameters_user>"]
        if get_scenario(wildcards)["hydraulic"]["use_user_parameters"]
        else []
    )


def get_glofas_reservoir_matches(wildcards) -> list[str]:
    """Request exact outlet matches for reservoir-aware extraction."""
    return (
        [
            "<resources>/automatic/shapes/{shapes}/{scenario}/cascade/glofas_reservoir_matches.parquet"
        ]
        if get_inflow(wildcards)["reservoir_aware"]
        else []
    )


def get_snapping_reference_basins(wildcards) -> list[str]:
    """Use existing continental archives for adaptive reference-area matching."""
    if get_inflow(wildcards)["river_snapping"]["method"] != "catchment_area":
        return []
    return expand(
        "<resources>/automatic/hydrobasins/{continent}.zip",
        continent=internal["continent_codes"],
    )


def get_topology_reservoir_map(wildcards) -> list[str]:
    """Match reservoir outlets before tracing the reservoir-aware topology."""
    return (
        ["<resources>/automatic/glofas/reservoirs_v4.nc"]
        if get_inflow(wildcards)["reservoir_aware"]
        else []
    )


def get_native_local_inflow(wildcards) -> str:
    """Choose the native routed local source according to the scenario."""
    inflow = get_inflow(wildcards)
    if not inflow["cascade"]:
        raise ValueError(
            f"Scenario {wildcards.scenario}: cascade outputs require inflow.cascade: true"
        )
    return (
        "<resources>/automatic/shapes/{shapes}/{scenario}/cascade/era5_routed_runoff.parquet"
        if inflow["source"] == "era5"
        else "<resources>/automatic/shapes/{shapes}/{scenario}/cascade/glofas_water_balance.parquet"
    )


def get_local_inflow_factors(wildcards) -> list[str]:
    """Request reviewed factors only when correction is enabled."""
    return (
        ["<local_inflow_factors>"]
        if get_inflow(wildcards)["bias_correction"] != "none"
        else []
    )


def get_cascade_distance_basins(wildcards) -> list[str]:
    """HydroBASINS outlet distances are needed only for ERA5 transfers."""
    return (
        [get_basins_file(wildcards)]
        if get_inflow(wildcards)["source"] == "era5"
        else []
    )
