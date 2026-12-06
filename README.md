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
