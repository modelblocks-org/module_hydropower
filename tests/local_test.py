"""A collection of heavier tests to run locally.

Useful for debugging or testing new features.

Important things to consider:
 - These tests should be run individually to avoid excessive workloads.
 - Should only be run locally, as they are likely too heavy for Github's CI.
"""

import subprocess
from pathlib import Path

import pytest
import yaml

TECHNOLOGIES = ["reservoir", "run_of_river"]
SHAPES = ["MEX", "MNE", "europe"]
with open(Path(__file__).parents[1] / "config/config.yaml") as f:
    SCENARIOS = list(yaml.safe_load(f)["scenarios"])


def build_request(shapes: str, scenario: str):
    """Construct a request for the given shapes and scenario."""
    return " ".join(
        [
            f"results/{shapes}/{scenario}/aggregated/{tech}_inflow_pu.parquet"
            for tech in TECHNOLOGIES
        ]
    )


@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("shapes", SHAPES)
def test_full_run(user_path: Path, shapes: str, scenario: str):
    """Test a full request of categories a given setup can give."""
    request = build_request(shapes, scenario)

    assert subprocess.run(
        f"snakemake --use-conda --cores 4 {request}",
        shell=True,
        check=True,
        cwd=user_path.parent.parent,
    )
    assert subprocess.run(
        f"snakemake --use-conda --cores 4 {request} --report results/{shapes}/{scenario}/report.html",
        shell=True,
        check=True,
        cwd=user_path.parent.parent,
    )
    assert subprocess.run(
        f"snakemake --use-conda --cores 4 {request} --rulegraph | dot -Tpng > results/{shapes}/{scenario}/rulegraph.png",
        shell=True,
        check=True,
        cwd=user_path.parent.parent,
    )
