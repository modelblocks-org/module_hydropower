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
