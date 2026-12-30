# Hydropower timeseries

A module to calculate hydropower inflow timeseries for facilities around the globe, based on Euro-Calliope methods.

<!-- Place an attractive image of module outputs here -->
<p align="center">
  <img src="./figures/reservoir_inflow_pu.png" width="80%">
</p>


> [!NOTE]
> This module needs a valid API key for the Copernicus Climate Change Service [Climate Data Store](https://cds.climate.copernicus.eu/how-to-api) (CDS) on your computer.
> Please follow their instructions on how to obtain your API key.
> Additionally, you may need to accept the licences of the [GloFAS historical dataset](https://ewds.climate.copernicus.eu/datasets/cems-glofas-historical), with the same CDS account.

> [!CAUTION]
> Please be aware of the following limitations.
>
> 1. The module assumes the polygons and and powerplants provided by the user correspond to national totals, meaning that (for now) the module **will not adequately process subnational cases unless the total national polygon is provided**.
> 2. The module adjusts inflow timeseries using aggregate national yearly energy generation statistics, which is later disaggregated per powerplant according to its national capacity share.
> This approach is a **heuristic**.


## About
<!-- Please do not modify this templated section -->

This is a modular `snakemake` workflow created as part of the [Modelblocks project](https://www.modelblocks.org/). It can be imported directly into any `snakemake` workflow.

For more information, please consult the Modelblocks [documentation](https://modelblocks.readthedocs.io/en/latest/),
the [integration example](./tests/integration/Snakefile),
and the `snakemake` [documentation](https://snakemake.readthedocs.io/en/stable/snakefiles/modularization.html).

## Overview
<!-- Please describe the processing stages of this module here -->

Data processing steps:

<p align="center">
  <img src="./figures/rulegraph.png" width="50%">
</p>

1. A global dataset of hydro basins is created for a requested Pfafstetter level using data from the [HydroBASINS](https://www.hydrosheds.org/products/hydrobasins) dataset.
2. Individual powerplant locations (provided by the user) are adjusted using a buffer distance to ensure their location is within the nearest basin.

<p align="center">
  <img src="./figures/adjusted_powerplants.png" width="60%">
</p>

3. If requested, [EIA](https://www.eia.gov/international/) statistics of national hydropower generation are downloaded and harmonised to a standardised schema.
Some non-standard EIA codes (i.e., not ISO 3166) are remapped (see the [defaults](./workflow/internal/settings.yaml)), which users can adjust via `remap_iso_a3`.
Users may decide to replace this data with their own, or to adjust it slightly (see the [interfacing](#input--output-structure)).
4. User provided shapes, powerplants and configuration are used to construct inflow timeseries per powerplant via the [`atlite` library](https://github.com/PyPSA/atlite) using the gridcell nearest to each powerplant. Two methods are available:
    - [ECMWF Reanalysis v5 (ERA5)](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels?tab=overview): hourly runoff aggregated over the HydroBASINS upstream of each powerplant, smoothed over a given number of hours (e.g., 72h).
    - [Global Flood Awareness System (GloFAS)](https://ewds.climate.copernicus.eu/datasets/cems-glofas-historical): daily river discharge reanalysis, interpolated to hourly values.
5. Inflow timeseries are combined and aggregated to the requested resolution, using the national generation statistics as a guiding normalisation heuristic for total generation.
6. Per-unit inflow timeseries ($PU_{t,r}$) are produced for each region with available capacity.
The relation is $InflowMWh_{t,r} = PU_{t,r} \cdot Cap_{r}$, where $Cap_r$ is the capacity per region.
    - For run of river powerplants, the timeseries are capped so they may not exceed available capacity.
    - For reservoirs, the timeseries are capped so inflow cannot exceed 10 times the available capacity.

<p align="center">
  <img src="./figures/reservoir_inflow_pu.png" width="60%">
</p>


### Optional hydraulic topology

The public cascade interface consists of `cascade_local_inflow`, `cascade_resources`, `cascade_turbines` and `cascade_transfers`. Intermediate topology, hydrological and diagnostic files remain accessible under `<resources>/automatic/shapes/{shapes}/{scenario}/cascade/`, but are not part of the public interface.

Set `inflow.cascade: true` and request the cascade outputs to enable the physical cascade interface. The intermediate `hydro_topology.parquet` contains candidate downstream connections at plant level. For ERA5, the topology is derived from HydroBASINS.
The method follows `NEXT_DOWN` in the global HydroBASINS network at the configured
Pfafstetter level until the next occupied basin. It does not impose country or shape
boundaries between plants in the input inventory. Plants outside that inventory are
not represented. Only the mapped run-of-river and reservoir technologies are included.

The output contains one row per plant and the following fields:

| Field | Description |
| --- | --- |
| `powerplant_id` | Original plant identifier |
| `drainage_node_id` | HydroBASINS identifier of the assigned basin, if unique |
| `downstream_node_id` | Next occupied basin, if any |
| `downstream_powerplant_id` | Downstream plant identifier, only for a resolved connection |
| `status` | Resolution status of the candidate connection |

Status values are `connected`, `no_downstream_plant`, `ambiguous_source`,
`ambiguous_downstream`, and `unassigned_node`. A basin containing multiple plants
is not ordered or bypassed. A point on a shared basin boundary is left unresolved.
A missing downstream reference or a cycle along a relevant path raises an error.
These are candidate connections, not verified river reaches: different tributaries
can occupy the same coarse basin. The result uses the full supplied inventory,
without year-specific operational filtering. It does not yet modify inflow or
energy normalisation, and existing inflow requests do not require this output.

#### GloFAS LDD alternative

For GloFAS, the cascade topology follows the GloFAS v4 drainage grid instead of HydroBASINS `NEXT_DOWN`. The static 0.05-degree LDD map is retrieved
from the [ECMWF auxiliary data](https://confluence.ecmwf.int/spaces/CEMS/pages/242067380/Auxiliary+Data).
PCRaster direction codes follow the [LISFLOOD static map documentation](https://ec-jrc.github.io/lisflood-code/4_Static-Maps_topography/).
The baseline (`river_snapping.method: nearest`) assigns the same adjusted plant
inventory to containing grid cells. Alternatively, `catchment_area` follows
the matching criterion implemented and tested in PyPSA-Zambia: use the
`UP_AREA` field (km²) of the uniquely containing HydroBASINS polygon as a
reference, with reference resolution selected separately for each country. Among valid GloFAS LDD cells within
`search_radius_km` (default 15 km), select the closest cell whose upstream area
differs from the reference by no more than `area_tolerance` (default 0.20).
This is a catchment-outlet area proxy, not a measured drainage area at the plant.
The reference resolution matters: the Zambia/Japan validation favours level
10 over level 06 for matching coverage, without proving correct river identity.

For `catchment_area`, `min_country_coverage` (default 0.90) is a target for
both matched plant-count and installed-MW fractions in every country.
Nearest-cell fallbacks and unassigned plants do not count as successful
matches. The denominator is the adjusted conventional-hydro inventory;
the existing location-adjustment limits separately govern dropped plants.
For a country with zero installed MW, only the plant-count target applies.

The workflow evaluates reference levels 06, 08, 10 and 12 in increasing
detail. For each country, it retains the first level meeting both targets.
If none meets them, it retains the level maximizing the smaller of the two
coverage fractions (ties favour the coarser level) and emits a warning.
Unmatched plants follow `on_unmatched` (nearest by default; raise is an
explicit strict override). A target of zero selects the first level.
The search never relaxes the area tolerance or distance bound. Reference
selection does not change `pfafstetter_level` used for basin topology and
location adjustment. The selected references are combined before tracing a
single drainage graph across all countries. Per-plant selected levels and
per-country trial and selection summaries are saved in the topology file.

The third option, `merit_hydro`, obtains an independent reference area from
the nearest MERIT Hydro v1.0.1 river pixel within 1 km and with at least 10 km²
upstream area. It applies the same GloFAS area-compatibility and distance
criterion as `catchment_area`, rather than introducing an additional scoring
formula. This is inspired by the method proposed in
[pypsa-earth-hydro #1](https://github.com/pypsa-meets-earth/pypsa-earth-hydro/pull/1).
The MERIT thresholds are provisional implementation constants, not calibrated
global parameters.

For either reference-area method, `on_unmatched: nearest` falls back to the
containing cell with explicit status; `raise` rejects unmatched plants.
Exact distance ties remain unresolved by reference-area matching. Selected
cell coordinates, displacement, reference and selected upstream areas, area
ratio and matching status are exported. No largest-area maximization is
used. Choosing the closest compatible cell naturally retains an already
compatible geometric outlet; no separate outlet-preservation switch is needed.

Obtain the original MERIT `upa` tiles following registration at the
[MERIT Hydro data provider](https://global-hydrodynamics.github.io/MERIT_Hydro/),
extract the required `*_upa.tif` files (including neighbouring tiles for complete
search-window coverage), and point `merit_hydro_tiles` to their directory.
Only small raster windows are read. The data are dual-licensed CC BY-NC 4.0 or
ODbL 1.0; check the chosen license's terms for derived data. No restricted data
or credentials are included in the repository.

Plants in the same grid cell remain ambiguous. Relevant downstream paths are
traced without constructing a graph for the entire global raster.
Node IDs are zero-based row-major indices of the full map with latitude decreasing
and longitude increasing. Grid origin, spacing, shape and GloFAS version are
recorded in the output metadata. The LDD and HydroBASINS IDs are not interchangeable.
The static map version matches the existing GloFAS v4 inflow source. Local ERA5
catchments currently require `hydrobasins`; no LDD runoff integration or automatic
travel-time estimation for operational inflows is implied by selecting the LDD topology.

When `inflow.source: glofas` and either cascading, explicit river snapping or reservoir-aware extraction is enabled, the existing independent-plant inflow output also uses the
exact selected native cells (including estimated reservoir inlets when
enabled), rather than a second nearest-cell lookup in an atlite cutout.
Native daily mean rates are held constant over each flow day to conserve
daily water volume at hourly resolution. The usual national generation
normalisation and regional aggregation remain unchanged. This is not
a mass-balanced cascade profile: plants at the same cell can still have
the same independent-plant flow proxy. Use `cascade_local_inflow` and
the resource membership tables for coupled hydraulic resources.
With `inflow.cascade: false`, `inflow.river_snapping.method: auto` and `inflow.reservoir_aware: false` (the defaults), the original atlite GloFAS workflow remains unchanged. Automatic snapping resolves to native nearest-cell assignment when cascading or reservoir-aware extraction is enabled. Explicit river snapping can also be used independently of cascading.

### Native GloFAS discharge and routing

The workflow samples native daily GloFAS v4 discharge at the same grid cells used for the topology. Upstream travel times are derived from LDD path distances and optional effective flow velocities. Missing pre-period arrivals are retained rather than wrapped cyclically.

#### Reservoir-aware GloFAS extraction

Set `inflow.reservoir_aware: true` to identify LISFLOOD
reservoir outlets before tracing the LDD topology. The version-pinned JRC
[static maps v1.1.1](https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/CEMS-GLOFAS/LISFLOOD_static_and_parameter_maps_for_GloFAS/v1.1.1_OS-LISFLOOD-v4.x/)
(CC BY 4.0) supply reservoir identifiers, drainage directions and upstream area.
The diagnostic requires LDD topology and native GloFAS v4 discharge.

Retain an exact outlet or relocate to a unique directly contributing
adjacent outlet whose upstream area is compatible with the initial cell,
following PyPSA-Zambia's reservoir matching criterion and the existing
`area_tolerance`. For successful independent reference-area matches, the
relocated cell must also satisfy the original reference tolerance and search
radius. Ambiguous or incompatible candidates leave the original cell
unchanged. The topology records the original cell and outlet-match status.

At a matched outlet containing only reservoir plants, estimate the receiving
node's total inflow from adjacent cells draining directly into its outlet.
Subtract delayed **routed upstream outflow**, not upstream reservoir inflow.
The outlet discharge remains the routed outflow. Shared cells are sampled once.
Unmatched or inconsistent cells keep the ordinary discharge proxy with an
explicit status. The final sampled cells and drainage graph use the same
resolved outlet locations.

The inlet sum omits runoff generated within the outlet cell, evaporation and
other balance terms. The difference between inlet and outlet volumes is not
a measured change in storage. This is a sensitivity diagnostic, not yet
physically admissible local inflow for optimization. It does not change legacy
inflow or generation normalization. The intermediate `glofas_reservoir_matches.parquet` records exact-match coverage and contributing cell IDs.

This approach follows the methodological distinction in PyPSA-Zambia's
reservoir-aware extraction, with independently implemented node-level
diagnostics and no fixed plant-level flow allocation.

### Effective incremental water balance (GloFAS)

The intermediate `glofas_water_balance` is used to
construct a non-negative, node-level candidate representation from native
GloFAS discharge. For each receiving node and time step let A be the sum
of delayed upstream reference releases and Q its estimated total receiving
inflow. The minimal non-negative decomposition is

- Local inflow L = max(Q - A, 0).
- Effective net reach removal R = max(A - Q, 0).
- Delivery fraction D = min(A, Q) / A, or one if A is zero.

Thus Q = D A + L and R = (1 - D) A. This preserves the reference
receiving inflow exactly, rather than silently clipping a negative residual
and increasing available water. Shared nodes have a single water balance.
The reference reservoir inflow and outflow remain distinct.

This decomposition is an accounting convention, not a measured physical
loss model. Storage, routing, abstractions, regulation and input errors can
all appear as effective attenuation. It is not unique if both a positive
lateral source and a reach sink coexist. A consuming model must use L and
the receiving-node delivery fraction together, applying D to its delayed
upstream releases, without also subtracting the historical removal R.
This interpretation extrapolates an effective historical transfer fraction
to modelled releases and needs independent validation. No such fraction
is required for upstream-free nodes, where D is one.

All quantities except D are cubic metres per native daily interval.
The existing diagnostic velocity cases are reused; missing warm-up
remains missing. The water balance does not represent reservoir storage changes or evaporation separately.
The output does not resolve ambiguous hydraulic resources, allocate shared
water to individual turbines, impose an operational travel speed, or
modify legacy energy inflows. No regional or station-derived bias
coefficient is applied automatically.

### Optional incremental catchment runoff (ERA5)

The intermediate `local_catchments.parquet` contains disjoint upstream catchment polygons, one per assigned drainage node. Each contributing HydroBASINS polygon is allocated to the
first occupied basin downstream, so its runoff is counted only once. The catchments
can extend across national boundaries and a shared drainage node has one catchment
rather than an invented allocation among its plants.

The intermediate `local_runoff_m3.parquet` integrates hourly runoff depth over
these catchments in cubic metres. The separate cutout covers their complete extent,
including contributions outside the requested shapes. Cell intersections are measured
in square metres in an equal-area CRS; incomplete coverage raises an error rather
than extrapolating. The output is indexed by time and drainage node ID, not plant ID.
These are raw, unrouted runoff volumes; travel times, smoothing and energy conversion
are not applied. The legacy energy-inflow workflow remains unchanged.

The intermediate `era5_routed_runoff` describes
incremental runoff propagation for the same HydroBASINS topology. Travel
distances use the difference in HydroBASINS DIST_MAIN between each contributing
subbasin and its receiving basin, as in atlite. The receiving subbasin itself
has zero delay. The existing `inflow.diagnostic_velocities_m_s` controls
hypothetical velocity cases; zero lag is always included. Volumes are
integrated by groups with equal delays within each receiving catchment,
and verified against the unrouted catchment volume at every timestep.

The diagnostic never cyclically wraps runoff. Missing pre-period contributions
remain NaN. Volume conservation is checked across known warm-up arrivals, within-period arrivals and post-period arrivals. These are local runoff travel-time
sensitivities, not a model of routed reservoir releases. The assumed speed,
runoff bias and correspondence between subbasin outlets and plant locations
require further validation before operational use. The original inflow workflow
is unchanged.


### Common local inflow interface and bias correction

Request `cascade_local_inflow` for a common node-level representation of ERA5 and GloFAS local inflows. The
time axis remains native (hourly ERA5, daily GloFAS). For each routing
case the output includes original and corrected local water volumes,
the applied multiplicative factor, and the receiving-node delivery
fraction. For ERA5, lossless delivery is assumed and inter-node travel
delays are not yet specified; the ERA5 routing cases describe travel
within each incremental catchment. GloFAS retains the effective delivery
fractions and the edge delays from its water-balance diagnostic.

Select `inflow.bias_correction: none` (default), `annual` or `monthly`.
The latter two require the user-supplied `local_inflow_factors` Parquet file with columns `quantity`, `topology_id`, `case`, `drainage_node_id`, `month`, `factor`, `reference_start`, `reference_end` and `reference_source`.

Generate the uncorrected summary first to obtain the exact quantity,
topology identifier, routing case and drainage-node IDs. The quantity
is either `era5_routed_local_runoff` or `glofas_effective_local_inflow`.
Use month 0 for an annual factor or all twelve calendar months for a
monthly factor. Supply positive finite factors with documented reference
period and source. These factors must have been reviewed for the same
local inflow quantity, occupied upstream graph and routing case. A
graph fingerprint prevents accidental reuse when the occupied drainage
network changes. It is not proof of hydrological equivalence or validation.

Uncovered case/node pairs retain their original volumes with a warning.
Duplicate factors, incompatible quantities or graph IDs, unknown nodes
or cases, and incomplete monthly groups are rejected. No country-specific
factors are bundled. Corrections apply to local arrivals by their calendar
month, not to cumulative river discharge, reservoir release or generation.
The original reference GloFAS water balance remains unchanged; corrected
local inputs and original delivery fractions are separate candidate
inputs to a future optimization model, which must recompute routed
water balances from its own releases. The intermediate summary records factor provenance. Water volume changes can be calculated from the original and corrected local inflow.
Missing warm-up values are preserved. Legacy energy inflows are unchanged.

### Physical cascade inputs for energy-system optimization

Request `cascade_resources`, `cascade_turbines` and `cascade_transfers` together with `cascade_local_inflow`.
These tables implement the data interface for the water-bus, storage,
turbine and spill representation used in PyPSA-Zambia, without
requiring PyPSA or creating optimization variables in this module.

- Each resolved hydraulic resource has a single usable storage volume
  (m3) and one local inflow column indexed by drainage node. Parallel
  installations use the same resource. A reviewed usable volume may
  be supplied once or repeated consistently on its members; volumes
  are never added together. Run-of-river defaults to zero storage if
  no reviewed pondage volume is supplied.
- Each turbine has an independent electrical capacity (MW), net head
  (m), efficiency, electric conversion (MWh/m3), and maximum turbine
  flow (m3/s). Reported total reservoir volume and unreviewed head
  are not substitutes for these operational parameters.
- Each connected edge specifies the upstream and downstream resource
  IDs, travel distance (km), native integer delay and receiving-node
  delivery fraction column in the local inflow table. Both turbine
  water and spill follow this edge; a terminal resource releases
  outside the represented network. ERA5 inter-node distances are
  HydroBASINS DIST_MAIN differences; GloFAS uses native LDD path
  lengths. The same hypothetical velocity cases and nearest-timestep
  rounding are used as for local runoff diagnostics.

For one native timestep, define local inflow L, upstream arrivals A
(including both turbine release and spill), receiving delivery fraction
D, turbine releases U, spill W, and storage S, all volumes in m3
except D. The consuming model implements:

```text
S[t] = S[t-1] + L[t] + D[t] * A[t] - sum(U[t]) - W[t]
0 <= S[t] <= usable_volume_m3
electric_generation_mwh[t] = U[t] * electric_mwh_per_m3
0 <= U[t] <= max_turbine_flow_m3_s * timestep_seconds
```

Arrivals use delayed upstream releases. No head ratio is required in
a water-volume formulation. An energy-based hydraulic carrier, such
as Zambia's existing implementation, must convert water volumes and
apply the appropriate head ratio at transfers instead.

The outputs report missing parameters, unassigned plants, ambiguous
resource mappings, unresolved edges, and incomplete time steps. Do
not interpret missing values as zero or bypass unresolved nodes.
Shared storage cannot be inferred merely from proximity or source
reservoir metadata; reported reservoir IDs shared across distinct
resources are flagged for review. A complete-input flag is not an
optimization-feasibility certificate. The consuming model must
explicitly choose initial and terminal storage, initial water in transit
and the treatment of releases arriving after the modeled horizon.
There is no implicit cyclic wrapping. Fixed head and turbine efficiency
are assumed, and evaporation, minimum releases, water allocation and
reservoir operating rules are not inferred. No solver or country-specific
calibration is required by these preprocessing outputs.

### Explicitly shared hydraulic resources

An optional `hydraulic_resource_id` column in the original powerplant inventory
identifies parallel installations drawing on the same hydraulic resource (as in
PyPSA-Zambia). The intermediate files `hydraulic_resources.parquet` and `hydraulic_resource_members.parquet` contain the resource-level candidate topology and plant membership table. IDs are namespaced as `shared:<declared ID>` or `plant:<plant ID>`.
The original plant topology is unchanged.

A declared group is resolved only if all its supplied members are represented
in the topology, have a common assigned drainage node and consistent technology.
Different resources in the same drainage node remain ambiguous. Missing members,
different nodes and inconsistent technology remain explicit unresolved statuses,
rather than being bypassed. Group membership must be independently reviewed;
this is not an automatic detection of parallel installations or proof that
hydraulic head and storage are equivalent.

There is one candidate water resource for the parallel installations, with
individual electrical capacity retained in the membership table. No fixed
capacity-proportional water split is imposed: the consuming model can represent
joint water availability and individual turbine constraints. This output does
not change the legacy inflow calculation or provide usable storage by itself.

### Optional hydraulic attributes

Physical parameters are normalized when preparing the cascade interface, rather
than materialized as a separate intermediate table.

The consuming workflow supplies operational parameters through
`hydraulic_parameters_user` when `hydraulic.use_user_parameters: true`.
The Parquet file contains `powerplant_id`, `net_head_m`, `turbine_efficiency`,
`usable_volume_m3` and `hydraulic_parameter_source`. Optional `reservoir_id`
and per-quantity `_source` and `_quality` fields preserve shared-reservoir
identity and the distinction between reviewed and estimated inputs.
Missing values remain explicit. A consuming model may supply its existing
documented estimates; the module neither imputes hydraulic head nor treats
total reservoir volume as usable storage. The inventory producer is responsible
for matching plant databases. For shared resources, provide one consistent
usable volume rather than a separate full volume for each turbine.

The module converts supplied net head and turbine efficiency to MWh/m³
using water density 998.2 kg/m³ at 20 °C and gravity 9.80665 m/s². These inputs affect
only the optional physical cascade tables, not the legacy energy profiles.
The head and dam interface discussed in issue #35 is intentionally outside
this change.

## Configuration
<!-- Please describe how to configure this module below -->

Please consult the configuration [README](./config/README.md) and the [configuration example](./config/config.yaml) for a general overview on the configuration options of this module.

## Input / output structure
<!-- Please describe input / output file placement below -->

As input, you need a file with the polygons to aggregate into (the 'shapes'), and a file specifying national hydropower plants (either RoR or reservoir). These files should follow the `pandera` schemas specified in [_schemas.py](./workflow/scripts/_schemas.py), and can be created using other Modelblocks modules.

If [configured](#configuration), the internally created EIA generation statistics file can be replaced or adjusted by the user.

<p align="center">
  <img src="./figures/generation.drawio.png" width="50%">
</p>


Outputs include aggregated timeseries per hydropower plant type, disaggregated inflow timeseries (per point powerplant), and EIA national generation statistics.

Please consult the [interface file](./INTERFACE.yaml) for more information.

## Development
<!-- Please do not modify this templated section -->

We use [`pixi`](https://pixi.sh/) as our package manager for development.
Once installed, run the following to clone this repository and install all dependencies.

```shell
git clone git@github.com:modelblocks-org/module_hydropower.git
cd module_hydropower
pixi install --all
```

Please be aware that this is a multi-environment project (see [pixi.toml](./pixi.toml) for details).
- `default`: used for development and integration testing.
Because it contains `Snakemake`, `conda` and `pytest` as dependencies it **should not be used** in `Snakemake` rules.
- `module`: contains minimal dependencies used in `Snakemake` rules.
If modified, be sure to export it to `Snakemake` so it can be recreated by module users:

```shell
# create module.yaml and conda-spec pin files in workflow/envs/
pixi run export-snakemake-env module
```


## Testing
<!-- Please do not modify this templated section -->

For testing, simply run:

```shell
pixi run test-integration
```

To test a minimal example of a workflow using this module:

```shell
pixi shell    # activate this project's environment
cd tests/integration/  # navigate to the integration example
snakemake --use-conda --cores 2  # run the workflow!
```

## References
<!-- Please provide thorough referencing below -->

This module is based on the following research and datasets:

* **Basins: HydroSHEDS.**
Lehner, B., Grill G. (2013). Global river hydrography and network routing: baseline data and new approaches to study the world’s large river systems. Hydrological Processes, 27(15): 2171–2186. <https://doi.org/10.1002/hyp.9740>
    - Please consult the [declaration statement](./workflow/internal/HydroSHEDS.txt) in this repository for further details.
* **Inflow timeseries dataset.**
Hersbach H, Bell B, Berrisford P, et al. The ERA5 global reanalysis. Q J R Meteorol Soc. 2020;146:1999–2049. <https://doi.org/10.1002/qj.3803>
* **River discharge dataset (`glofas` inflow source).**
Copernicus Emergency Management Service (2019). River discharge historical data from the Global Flood Awareness System (GloFAS), v4.0. Early Warning Data Store (EWDS). <https://doi.org/10.24381/cds.a4fdd6b9>
* **Inflow timeseries processing.**
Hofmann et al., (2021). atlite: A Lightweight Python Package for Calculating Renewable Power Potentials and Time Series. Journal of Open Source Software, 6(62), 3294, <https://doi.org/10.21105/joss.03294>
* **Reference source code for national adjustment heuristic.**
Tröndle, T., & Pickering, B. (2021). Euro-Calliope (Version 1.2.0.dev) [Computer software]. <https://doi.org/10.5281/zenodo.3949793>
    - MIT licensed. Please consult our source code for details.
* **National hydropower generation dataset.** U.S. Energy Information Administration (Oct 2008). <https://www.eia.gov/international/overview/world>

* **GloFAS v4 drainage directions, upstream area and reservoir identifiers.** European Commission Joint Research Centre (JRC), LISFLOOD static and parameter maps for GloFAS, v1.1.1, CC BY 4.0. [Version-pinned data repository](https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/CEMS-GLOFAS/LISFLOOD_static_and_parameter_maps_for_GloFAS/v1.1.1_OS-LISFLOOD-v4.x/).
* **GloFAS drainage-network documentation.** [ECMWF auxiliary data](https://confluence.ecmwf.int/spaces/CEMS/pages/242067380/Auxiliary+Data) and [LISFLOOD static maps](https://ec-jrc.github.io/lisflood-code/4_Static-Maps_topography/).
* **Optional upstream-area reference dataset.** MERIT Hydro v1.0.1. [Dataset provider and licensing information](https://global-hydrodynamics.github.io/MERIT_Hydro/).

Additionally, this module relies on the following for testing and stable integration:
* **Data stability aid.** Ruiz Manuel, I., & Pfenninger, S. (2026). Modelblocks - module hydropower (v0.1.0) [Data set]. Zenodo. <https://doi.org/10.5281/zenodo.19401947>

## Contributors ✨

Thanks goes to these wonderful people, sorted alphabetically ([emoji key](https://allcontributors.org/en/reference/emoji-key/)):

<!-- ALL-CONTRIBUTORS-LIST:START - Do not remove or modify this section -->
<!-- prettier-ignore-start -->
<!-- markdownlint-disable -->
<table>
  <tbody>
    <tr>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/brynpickering"><img src="https://avatars.githubusercontent.com/u/17178478?v=4&size=100" width="100px" height="100px" alt="Bryn Pickering"/><br /><sub><b>Bryn Pickering</b></sub></a><br /><a href="https://github.com/modelblocks-org/module_hydropower/commits?author=brynpickering" title="Code">💻</a> <a href="#ideas-brynpickering" title="Ideas, Planning, & Feedback">🤔</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://github.com/Asdominet34"><img src="https://avatars.githubusercontent.com/u/136929690?v=4&size=100" width="100px" height="100px" alt="Davide Selva"/><br /><sub><b>Davide Selva</b></sub></a><br /><a href="https://github.com/modelblocks-org/module_hydropower/commits?author=Asdominet34" title="Code">💻</a> <a href="#ideas-Asdominet34" title="Ideas, Planning, & Feedback">🤔</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://orcid.org/0000-0003-2288-6423"><img src="https://avatars.githubusercontent.com/u/72193617?v=4&size=100" width="100px" height="100px" alt="Ivan Ruiz Manuel"/><br /><sub><b>Ivan Ruiz Manuel</b></sub></a><br /><a href="https://github.com/modelblocks-org/module_hydropower/commits?author=irm-codebase" title="Code">💻</a> <a href="#ideas-irm-codebase" title="Ideas, Planning, & Feedback">🤔</a> <a href="https://github.com/modelblocks-org/module_hydropower/commits?author=irm-codebase" title="Documentation">📖</a> <a href="https://github.com/modelblocks-org/module_hydropower/pulls?q=is%3Apr+reviewed-by%3Airm-codebase" title="Reviewed Pull Requests">👀</a> <a href="#maintenance-irm-codebase" title="Maintenance">🚧</a></td>
      <td align="center" valign="top" width="14.28%"><a href="https://cp.ethz.ch/people/person-detail.tim-troendle.html"><img src="https://avatars.githubusercontent.com/u/3090386?v=4&size=100" width="100px" height="100px" alt="Tim Tröndle"/><br /><sub><b>Tim Tröndle</b></sub></a><br /><a href="https://github.com/modelblocks-org/module_hydropower/commits?author=timtroendle" title="Code">💻</a> <a href="#ideas-timtroendle" title="Ideas, Planning, & Feedback">🤔</a></td>
    </tr>
  </tbody>
</table>

<!-- markdownlint-restore -->
<!-- prettier-ignore-end -->

<!-- ALL-CONTRIBUTORS-LIST:END -->

This project follows the [all-contributors](https://github.com/all-contributors/all-contributors) specification. Contributions of any kind welcome!
