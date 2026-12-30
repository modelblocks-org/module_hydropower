"""Diagnostics for incremental discharge on a resolved drainage network."""

from collections.abc import Mapping
from numbers import Integral

import numpy as np
import pandas as pd
from _hydro_topology import next_occupied_nodes


def timestep_seconds(index: pd.DatetimeIndex) -> float:
    """Require a regular, increasing time axis with at least two samples."""
    if not isinstance(index, pd.DatetimeIndex) or len(index) < 2 or index.hasnans:
        raise ValueError(
            "A regular datetime index with at least two samples is required"
        )
    steps = index[1:] - index[:-1]
    if steps[0] <= pd.Timedelta(0) or not (steps == steps[0]).all():
        raise ValueError("Discharge time axis must be regular and increasing")
    return steps[0].total_seconds()


def incremental_discharge_components(
    discharge: pd.DataFrame,
    downstream: Mapping[int, int | None],
    lag_steps: Mapping[int, int],
    total_inflow: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return receiving inflow and delayed upstream arrivals in m3/s.

    Inputs are mean discharge rates in m3/s. The input must contain
    one valid sampling location per resolved drainage node. When total_inflow
    is provided, discharge represents routed outflow and the residual starts
    from the separately estimated total inflow at each receiving node. The caller must
    resolve ambiguous sampling locations before using this diagnostic.

    Lags are integer multiples of the input timestep, explicitly supplied for
    every edge and keyed by its upstream node. No lag is inferred. Missing
    pre-period upstream observations remain NaN; there is no cyclic wrapping,
    clipping, interpolation, or mass-balance correction. Negative residuals
    are diagnostic values, not physically usable local inflows.
    """
    timestep_seconds(discharge.index)
    if not discharge.columns.is_unique or set(discharge.columns) != set(downstream):
        raise ValueError("Discharge columns must match the drainage nodes exactly")
    edges = {
        source: target for source, target in downstream.items() if target is not None
    }
    if set(lag_steps) != set(edges):
        raise ValueError(
            "Explicit lags are required for every edge and only those edges"
        )
    for lag in lag_steps.values():
        if isinstance(lag, bool) or not isinstance(lag, Integral) or lag < 0:
            raise ValueError("Travel-time lags must be non-negative integer timesteps")
    # Reject cycles and references outside the resolved graph.
    next_occupied_nodes(downstream, downstream)
    rates = discharge.astype(float)
    if not np.isfinite(rates.to_numpy()).all() or (rates < 0).any().any():
        raise ValueError("Input discharge must be finite and non-negative")
    if total_inflow is None:
        receiving = rates
    else:
        if (
            not total_inflow.index.equals(rates.index)
            or not total_inflow.columns.is_unique
            or set(total_inflow.columns) != set(rates.columns)
        ):
            raise ValueError(
                "Total inflow must match outflow timestamps and drainage nodes"
            )
        receiving = total_inflow.reindex(columns=rates.columns).astype(float)
        if not np.isfinite(receiving.to_numpy()).all() or (receiving < 0).any().any():
            raise ValueError("Total inflow must be finite and non-negative")
    arrivals = pd.DataFrame(0.0, index=rates.index, columns=rates.columns)
    for source, target in edges.items():
        arrivals[target] += rates[source].shift(lag_steps[source])
    return receiving, arrivals


def routing_cases(velocities):
    """Use consistent labels for the zero-lag and velocity sensitivity cases."""
    cases = {
        "zero_lag": None,
        **{f"velocity_{float(speed):g}_m_s": speed for speed in velocities},
    }
    if len(cases) != len(velocities) + 1:
        raise ValueError("Diagnostic velocities must be unique")
    return cases


def travel_time_lags(
    downstream: Mapping[int, int | None],
    distance_km: Mapping[int, float],
    velocity_m_s: float | None,
    seconds: float,
) -> dict[int, int]:
    """Convert grid path distance to integer lag for a sensitivity case.

    A null velocity denotes the zero-lag diagnostic. Positive velocities are
    explicitly chosen hypothetical effective wave speeds, not calibrated flow
    velocities. Round to the nearest timestep, with half steps rounded up.
    """
    edges = {source for source, target in downstream.items() if target is not None}
    if not np.isfinite(seconds) or seconds <= 0:
        raise ValueError("Timestep duration must be positive")
    if velocity_m_s is None:
        return dict.fromkeys(edges, 0)
    if not np.isfinite(velocity_m_s) or velocity_m_s <= 0:
        raise ValueError("Diagnostic velocity must be positive")
    if set(distance_km) != edges or any(
        not np.isfinite(d) or d <= 0 for d in distance_km.values()
    ):
        raise ValueError("Each connected node requires a positive finite path distance")
    return {
        node: int(np.floor(distance * 1000 / velocity_m_s / seconds + 0.5))
        for node, distance in distance_km.items()
    }
