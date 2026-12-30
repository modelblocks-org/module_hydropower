"""Conservative travel-time sensitivity for incremental HydroBASINS runoff."""

import numpy as np
import pandas as pd


def subbasin_distances(subbasins: pd.DataFrame) -> pd.Series:
    """Approximate travel distance to the receiving basin outlet in km.

    DIST_MAIN is the HydroBASINS distance to the main river outlet.
    The difference along a connected path is used as in atlite. Runoff
    produced within the receiving basin is assumed to reach it immediately.
    """
    required = {"HYBAS_ID", "drainage_node_id", "DIST_MAIN"}
    if not required.issubset(subbasins):
        raise ValueError(
            f"Missing subbasin fields: {sorted(required - set(subbasins))}"
        )
    if subbasins.HYBAS_ID.isna().any() or not subbasins.HYBAS_ID.is_unique:
        raise ValueError("Subbasin IDs must be unique and non-null")
    distance = subbasins.set_index("HYBAS_ID").DIST_MAIN
    receivers = subbasins.set_index("HYBAS_ID").drainage_node_id
    if not receivers.isin(distance.index).all():
        raise ValueError("Missing receiving basin in the subbasin inventory")
    result = distance - receivers.map(distance)
    if not np.isfinite(result).all() or result.lt(0).any():
        raise ValueError("Invalid downstream DIST_MAIN differences")
    return result


def travel_lag_hours(distance: pd.Series, velocity_m_s: float | None) -> pd.Series:
    """Convert approximate basin path distances to integer hourly delays."""
    if not np.isfinite(distance).all() or distance.lt(0).any():
        raise ValueError("Invalid routing distances")
    if velocity_m_s is None:
        return pd.Series(0, index=distance.index, dtype=int)
    if not np.isfinite(velocity_m_s) or velocity_m_s <= 0:
        raise ValueError("Routing velocity must be positive")
    return np.floor(distance / (3.6 * velocity_m_s) + 0.5).astype(int)


def route_lagged_runoff(
    runoff: pd.DataFrame, groups: pd.DataFrame, velocity_m_s: float | None
) -> pd.DataFrame:
    """Shift hourly incremental volumes without cyclic wrap or water creation.

    Missing pre-period contributions are explicitly marked as NaN. Track
    known warm-up arrivals and post-period arrivals. Sources may already
    be grouped by lag, avoiding a time series for every subbasin.
    """
    time = runoff.index
    if (
        not isinstance(time, pd.DatetimeIndex)
        or len(time) < 2
        or not ((time[1:] - time[:-1]) == pd.Timedelta(hours=1)).all()
    ):
        raise ValueError("Routing requires consecutive hourly runoff")
    rates = runoff.copy()
    rates.columns = rates.columns.astype(str)
    if (
        not groups.index.is_unique
        or not rates.columns.is_unique
        or set(rates.columns) != set(groups.index.astype(str))
    ):
        raise ValueError("Runoff columns must match the subbasin inventory")
    if (
        groups.drainage_node_id.isna().any()
        or not np.isfinite(groups.lag).all()
        or groups.lag.lt(0).any()
        or not groups.lag.mod(1).eq(0).all()
    ):
        raise ValueError(
            "Routing requires non-negative integer lags and receiving nodes"
        )
    if not np.isfinite(rates.to_numpy()).all() or rates.lt(0).any().any():
        raise ValueError("Runoff must be finite and non-negative")
    # Aggregate first by receiving node and lag to avoid an extended array
    # per subbasin. Keep the output window unchanged.
    routed = {}
    n = len(time)
    for receiver, members in groups.groupby("drainage_node_id"):
        max_lag = int(members.lag.max())
        arrival = np.zeros(n, dtype=float)
        tail = 0.0
        source = 0.0
        for lag, group in members.groupby("lag"):
            volume = rates[group.index.astype(str)].sum(axis=1).to_numpy()
            source += float(volume.sum())
            lag = int(lag)
            if lag >= n:
                tail += float(volume.sum())
                continue
            arrival[lag:] += volume[: n - lag]
            if lag:
                tail += float(volume[n - lag :].sum())
        warmup = min(max_lag, n)
        known_warmup = float(arrival[:warmup].sum())
        complete_volume = float(arrival[warmup:].sum())
        if not np.isclose(
            source, known_warmup + complete_volume + tail, rtol=1e-10, atol=1e-6
        ):
            raise ValueError(f"Routing volume imbalance for node {receiver}")
        arrival[:warmup] = np.nan
        routed[str(receiver)] = arrival
    result = pd.DataFrame(routed, index=time)
    result.attrs = {
        "units": "m3 per hour",
        "diagnostic_only": True,
        "velocity_m_s": velocity_m_s,
    }
    return result
