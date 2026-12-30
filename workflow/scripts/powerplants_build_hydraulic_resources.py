"""Resolve candidate connections between explicitly identified hydraulic resources."""

import sys
from typing import TYPE_CHECKING, Any

import pandas as pd

if TYPE_CHECKING:
    snakemake: Any


def build_hydraulic_resources(
    inventory: pd.DataFrame, topology: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Group only explicitly declared parallel installations at one node.

    Resource identifiers are namespaced to avoid collisions between a plant ID
    and a declared shared resource ID. No capacity-proportional water allocation
    is imposed. A group with inconsistent technology or drainage assignments,
    or with a member missing from the topology, is not treated as resolved.
    Distinct resources occupying the same node remain ambiguous.
    """
    required = {"powerplant_id", "technology", "output_capacity_mw"}
    if not required.issubset(inventory):
        raise ValueError(
            f"Missing inventory columns: {sorted(required - set(inventory))}"
        )
    inventory = inventory.copy()
    topology = topology.copy()
    for frame in (inventory, topology):
        if frame.powerplant_id.isna().any():
            raise ValueError("Missing plant identifiers")
        frame["powerplant_id"] = frame.powerplant_id.astype(str)
        if not frame.powerplant_id.is_unique:
            raise ValueError("Duplicate plant identifiers")
    if not set(topology.powerplant_id).issubset(inventory.powerplant_id):
        raise ValueError("Topology contains unknown plant IDs")

    explicit = (
        inventory.get(
            "hydraulic_resource_id",
            pd.Series(pd.NA, index=inventory.index, dtype="string"),
        )
        .astype("string")
        .str.strip()
        .replace("", pd.NA)
    )
    inventory["hydraulic_resource_id"] = explicit
    inventory["resource_id"] = ("shared:" + explicit).fillna(
        "plant:" + inventory.powerplant_id
    )
    declared_count = inventory.groupby("resource_id").size()
    members = inventory.merge(
        topology[["powerplant_id", "drainage_node_id", "downstream_node_id"]],
        on="powerplant_id",
        how="inner",
        validate="one_to_one",
    )
    # All assigned nodes remain in the occupancy map, including incomplete
    # or inconsistent resources. This prevents a false bypass of those nodes.
    occupancy = (
        members.dropna(subset=["drainage_node_id"])
        .groupby("drainage_node_id")
        .resource_id.agg(set)
        .to_dict()
    )
    records = []
    for resource_id, group in members.groupby("resource_id", sort=True):
        nodes = group.drainage_node_id.dropna().unique()
        targets = group.downstream_node_id.drop_duplicates()
        node = (
            int(nodes[0])
            if len(nodes) == 1 and group.drainage_node_id.notna().all()
            else None
        )
        target = (
            int(targets.iloc[0])
            if len(targets) == 1 and pd.notna(targets.iloc[0])
            else None
        )
        if len(group) != declared_count[resource_id]:
            status = "incomplete_resource"
        elif not len(nodes):
            status = "unassigned_node"
        elif (
            node is None
            or len(targets) != 1
            or group.technology.nunique(dropna=False) != 1
        ):
            status = "inconsistent_resource"
        elif len(occupancy[node]) > 1:
            status = "ambiguous_source"
        else:
            status = "candidate"
        records.append(
            {
                "resource_id": resource_id,
                "hydraulic_resource_id": group.hydraulic_resource_id.iloc[0],
                "member_count": len(group),
                "declared_member_count": int(declared_count[resource_id]),
                "output_capacity_mw": group.output_capacity_mw.sum(min_count=1),
                "drainage_node_id": node,
                "downstream_node_id": target if node is not None else None,
                "downstream_resource_id": None,
                "status": status,
            }
        )
    columns = [
        "resource_id",
        "hydraulic_resource_id",
        "member_count",
        "declared_member_count",
        "output_capacity_mw",
        "drainage_node_id",
        "downstream_node_id",
        "downstream_resource_id",
        "status",
    ]
    resources = pd.DataFrame(records, columns=columns).set_index("resource_id")
    for resource_id, row in resources.loc[resources.status.eq("candidate")].iterrows():
        if pd.isna(row.downstream_node_id):
            resources.loc[resource_id, "status"] = "no_downstream_resource"
            continue
        targets = occupancy.get(row.downstream_node_id, set())
        if len(targets) != 1:
            resources.loc[resource_id, "status"] = "ambiguous_downstream"
            continue
        target_id = next(iter(targets))
        target_status = resources.loc[target_id, "status"]
        if target_id == resource_id or target_status in {
            "incomplete_resource",
            "inconsistent_resource",
            "unassigned_node",
            "ambiguous_source",
        }:
            resources.loc[resource_id, "status"] = "ambiguous_downstream"
            continue
        resources.loc[resource_id, "status"] = "connected"
        resources.loc[resource_id, "downstream_resource_id"] = target_id

    resources = resources.reset_index().astype(
        {
            "resource_id": "string",
            "hydraulic_resource_id": "string",
            "member_count": "int64",
            "declared_member_count": "int64",
            "output_capacity_mw": "float64",
            "drainage_node_id": "Int64",
            "downstream_node_id": "Int64",
            "downstream_resource_id": "string",
            "status": "string",
        }
    )
    members = (
        members[
            [
                "powerplant_id",
                "resource_id",
                "hydraulic_resource_id",
                "technology",
                "output_capacity_mw",
                "drainage_node_id",
            ]
        ]
        .sort_values("powerplant_id")
        .reset_index(drop=True)
    )
    metadata = dict(topology.attrs)
    metadata["shared_resource_policy"] = "explicit_parallel_installations_only"
    resources.attrs = metadata
    members.attrs = metadata
    return resources, members


def main() -> None:
    """Read the original inventory so optional resource IDs survive schema filtering."""
    resources, members = build_hydraulic_resources(
        pd.read_parquet(snakemake.input.inventory),
        pd.read_parquet(snakemake.input.topology),
    )
    resources.to_parquet(snakemake.output.resources, index=False)
    members.to_parquet(snakemake.output.members, index=False)


if __name__ == "__main__":
    sys.stderr = open(snakemake.log[0], "w", buffering=1)
    main()
