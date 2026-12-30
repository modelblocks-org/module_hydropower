"""Non-negative local inflow and effective reach delivery on a drainage graph."""

import numpy as np
from _glofas_residuals import incremental_discharge_components, timestep_seconds


def reconstruct_water_balance(outflow, downstream, lags, total_inflow=None):
    """Decompose each signed reach balance without creating additional water.

    Let A be the sum of delayed upstream outflows and Q the total receiving
    inflow proxy. The minimal non-negative decomposition is

        local = max(Q - A, 0)
        removal = max(A - Q, 0)
        delivery = min(Q, A) / A

    with delivery one when A is zero. Then Q = delivery * A + local.
    Removal is an effective net reach imbalance, not an observed physical loss.
    Routing, regulation, storage, abstractions and data errors can all produce
    this imbalance. Local input is the minimal lateral source compatible with
    this decomposition, not an independently measured natural runoff.

    Return volumes per native timestep and dimensionless delivery fractions.
    Missing warm-up arrivals remain missing. Reference reservoir inflows and
    outflows are not equated or adjusted. A consumer must use the delivery
    fraction on upstream transfers if it uses the reconstructed local input;
    it must not also impose the reference removal as an additional sink.
    """
    receiving, arrivals = incremental_discharge_components(
        outflow, downstream, lags, total_inflow
    )
    residual = receiving - arrivals
    seconds = timestep_seconds(outflow.index)
    local = residual.clip(lower=0)
    removal = -residual.clip(upper=0)
    retained = arrivals - removal
    delivery = retained.div(arrivals.where(arrivals.ne(0))).mask(arrivals.eq(0), 1.0)
    valid = residual.notna()
    if not ((delivery.ge(0) & delivery.le(1)) | ~valid).all().all():
        raise ValueError("Invalid reach delivery fraction")
    if not np.allclose(
        (arrivals * delivery + local).where(valid, 0),
        receiving.where(valid, 0),
        atol=1e-8,
        rtol=1e-12,
    ):
        raise ValueError("Reconstructed water balance does not close")
    result = {
        "local_inflow_m3": local * seconds,
        "upstream_arrival_m3": arrivals * seconds,
        "reach_net_removal_m3": removal * seconds,
        "delivery_fraction": delivery,
        "reference_receiving_inflow_m3": receiving * seconds,
        "reference_outflow_m3": outflow.astype(float) * seconds,
    }
    return result
