"""Rules for processing powerstations."""


rule powerplants_adjust_location:
    input:
        basins=get_basins_file,
        powerplants="<powerplants>",
        shapes="<shapes>",
    output:
        adjusted_powerplants="<resources>/automatic/shapes/{shapes}/{scenario}/adjusted_powerplants.parquet",
        plot=report(
            "<resources>/automatic/shapes/{shapes}/{scenario}/adjusted_powerplants.png",
            caption="../report/adjustment.rst",
            category="Hydropower module",
        ),
    log:
        "<logs>/{shapes}/{scenario}/powerplants_adjust_location.log",
    conda:
        "../envs/module.yaml"
    params:
        crs=lookup(dpath="scenarios/{scenario}/crs", within=config),
        basin_adjustment=lookup(
            dpath="scenarios/{scenario}/powerplants/basin_adjustment", within=config
        ),
    message:
        "Adjusting hydro powerplant locations [{wildcards}]."
    script:
        "../scripts/powerplants_adjust_location.py"


rule powerplants_build_topology:
    input:
        adjusted_powerplants=rules.powerplants_adjust_location.output.adjusted_powerplants,
        topology_data=get_topology_data_file,
        upstream_area=get_snapping_upstream_area,
        merit_tiles=get_merit_tiles,
        reference_basins=get_snapping_reference_basins,
        reservoirs=get_topology_reservoir_map,
    output:
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
    log:
        "<logs>/{shapes}/{scenario}/powerplants_build_topology.log",
    conda:
        "../envs/module.yaml"
    params:
        method=get_topology_method,
        snapping=get_snapping_settings,
        technology_mapping=lookup(
            dpath="scenarios/{scenario}/powerplants/technology_mapping", within=config
        ),
    message:
        "Building candidate hydropower topology [{wildcards}]."
    script:
        "../scripts/powerplants_build_topology.py"


rule powerplants_build_hydraulic_resources:
    input:
        inventory="<powerplants>",
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
    output:
        resources="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydraulic_resources.parquet",
        members="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydraulic_resource_members.parquet",
    log:
        "<logs>/{shapes}/{scenario}/powerplants_build_hydraulic_resources.log",
    conda:
        "../envs/module.yaml"
    message:
        "Resolving explicitly shared hydraulic resources [{wildcards}]."
    script:
        "../scripts/powerplants_build_hydraulic_resources.py"


rule powerplants_build_local_catchments:
    input:
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
        basins=get_basins_file,
    output:
        catchments="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/local_catchments.parquet",
    log:
        "<logs>/{shapes}/{scenario}/powerplants_build_local_catchments.log",
    conda:
        "../envs/module.yaml"
    message:
        "Building incremental hydro catchments [{wildcards}]."
    script:
        "../scripts/powerplants_build_local_catchments.py"


rule powerplants_get_local_runoff_m3_era5:
    input:
        catchments="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/local_catchments.parquet",
        cutouts=get_local_era5_cutout_files,
    output:
        runoff="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/local_runoff_m3.parquet",
    log:
        "<logs>/{shapes}/{scenario}/powerplants_get_local_runoff_m3_era5.log",
    conda:
        "../envs/module.yaml"
    message:
        "Integrating incremental ERA5 runoff [{wildcards}]."
    script:
        "../scripts/powerplants_get_local_runoff_m3_era5.py"


rule powerplants_diagnose_era5_routing:
    input:
        basins=get_basins_file,
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
        baseline="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/local_runoff_m3.parquet",
        cutouts=get_local_era5_cutout_files,
    output:
        routed="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/era5_routed_runoff.parquet",
    log:
        "<logs>/{shapes}/{scenario}/diagnose_era5_routing.log",
    conda:
        "../envs/module.yaml"
    params:
        velocities=lookup(
            dpath="scenarios/{scenario}/inflow/diagnostic_velocities_m_s",
            within=config,
        ),
    message:
        "Diagnosing incremental ERA5 travel times [{wildcards}]."
    script:
        "../scripts/powerplants_diagnose_era5_routing.py"


rule powerplants_match_glofas_reservoirs:
    input:
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
        inventory="<powerplants>",
        ldd=rules.download_glofas_ldd.output.path,
        reservoirs=rules.download_glofas_reservoirs.output.path,
    output:
        matches="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/glofas_reservoir_matches.parquet",
    log:
        "<logs>/{shapes}/{scenario}/powerplants_match_glofas_reservoirs.log",
    conda:
        "../envs/module.yaml"
    params:
        reservoir_technology=lookup(
            dpath="scenarios/{scenario}/powerplants/technology_mapping/reservoir",
            within=config,
        ),
    message:
        "Identifying exact GloFAS reservoir outlets [{wildcards}]."
    script:
        "../scripts/powerplants_match_glofas_reservoirs.py"


rule powerplants_reconstruct_glofas_balance:
    input:
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
        discharge=get_glofas_diagnostic_discharge,
        reservoir_matches=get_glofas_reservoir_matches,
    output:
        balance="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/glofas_water_balance.parquet",
    log:
        "<logs>/{shapes}/{scenario}/reconstruct_glofas_balance.log",
    conda:
        "../envs/module.yaml"
    params:
        velocities=lookup(
            dpath="scenarios/{scenario}/inflow/diagnostic_velocities_m_s",
            within=config,
        ),
    message:
        "Reconstructing effective incremental GloFAS water balance [{wildcards}]."
    script:
        "../scripts/powerplants_reconstruct_glofas_balance.py"


rule powerplants_prepare_local_inflow:
    input:
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
        native=get_native_local_inflow,
        factors=get_local_inflow_factors,
    output:
        inflow="<cascade_local_inflow>",
        summary="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/cascade_local_inflow_summary.parquet",
    log:
        "<logs>/{shapes}/{scenario}/prepare_local_inflow.log",
    conda:
        "../envs/module.yaml"
    params:
        source=lookup(dpath="scenarios/{scenario}/inflow/source", within=config),
        method=lookup(
            dpath="scenarios/{scenario}/inflow/bias_correction", within=config
        ),
    message:
        "Preparing common local water inflow interface [{wildcards}]."
    script:
        "../scripts/powerplants_prepare_local_inflow.py"


rule powerplants_prepare_cascade_inputs:
    input:
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
        resources="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydraulic_resources.parquet",
        members="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydraulic_resource_members.parquet",
        powerplants="<powerplants>",
        overrides=get_hydraulic_overrides,
        inflow="<cascade_local_inflow>",
        basins=get_cascade_distance_basins,
    output:
        resources="<cascade_resources>",
        turbines="<cascade_turbines>",
        transfers="<cascade_transfers>",
    log:
        "<logs>/{shapes}/{scenario}/prepare_cascade_inputs.log",
    conda:
        "../envs/module.yaml"
    params:
        velocities=lookup(
            dpath="scenarios/{scenario}/inflow/diagnostic_velocities_m_s",
            within=config,
        ),
        technology_mapping=lookup(
            dpath="scenarios/{scenario}/powerplants/technology_mapping", within=config
        ),
    message:
        "Preparing physical hydraulic cascade inputs [{wildcards}]."
    script:
        "../scripts/powerplants_prepare_cascade_inputs.py"


rule powerplants_get_inflow_m3_era5:
    input:
        adjusted_powerplants=rules.powerplants_adjust_location.output.adjusted_powerplants,
        basins=get_basins_file,
        cutouts=get_yearly_cutout_files("era5"),
        shapes="<shapes>",
    output:
        inflow="<resources>/automatic/shapes/{shapes}/{scenario}/inflow_m3/era5.parquet",
        plot=report(
            "<resources>/automatic/shapes/{shapes}/{scenario}/inflow_m3/era5_cutout.png",
            caption="../report/cutout.rst",
            category="Hydropower module",
        ),
    log:
        "<logs>/{shapes}/{scenario}/powerplants_get_inflow_m3_era5.log",
    conda:
        "../envs/module.yaml"
    params:
        smoothing_hours=lookup(
            dpath="scenarios/{scenario}/inflow/smoothing_hours", within=config
        ),
    message:
        "Calculating hydro powerplant m3 inflow using ERA5 runoff [{wildcards}]."
    script:
        "../scripts/powerplants_get_inflow_m3_era5.py"


rule powerplants_get_inflow_m3_glofas:
    input:
        adjusted_powerplants=rules.powerplants_adjust_location.output.adjusted_powerplants,
        cutouts=branch(
            uses_ldd_topology, then=[], otherwise=get_yearly_cutout_files("glofas")
        ),
        topology=branch(
            uses_ldd_topology,
            then=rules.powerplants_build_topology.output.topology,
            otherwise=[],
        ),
        discharge=branch(
            uses_ldd_topology, then=get_glofas_diagnostic_discharge, otherwise=[]
        ),
        reservoir_matches=get_glofas_reservoir_matches,
        shapes="<shapes>",
    output:
        inflow="<resources>/automatic/shapes/{shapes}/{scenario}/inflow_m3/glofas.parquet",
        plot=report(
            "<resources>/automatic/shapes/{shapes}/{scenario}/inflow_m3/glofas_cutout.png",
            caption="../report/cutout.rst",
            category="Hydropower module",
        ),
    log:
        "<logs>/{shapes}/{scenario}/powerplants_get_inflow_m3_glofas.log",
    conda:
        "../envs/module.yaml"
    message:
        "Calculating hydro powerplant m3 inflow using GloFAS river discharge [{wildcards}]."
    script:
        "../scripts/powerplants_get_inflow_m3_glofas.py"


rule powerplants_get_inflow_mwh:
    input:
        inflow_m3=branch(
            lambda wc: get_scenario(wc)["inflow"]["source"] == "era5",
            then=rules.powerplants_get_inflow_m3_era5.output.inflow,
            otherwise=rules.powerplants_get_inflow_m3_glofas.output.inflow,
        ),
        adjusted_powerplants=rules.powerplants_adjust_location.output.adjusted_powerplants,
        statistics=get_generation_adjustement_file,
    output:
        inflow_mwh="<disaggregated_inflow>",
    log:
        "<logs>/{shapes}/{scenario}/powerplants_get_inflow_mwh.log",
    conda:
        "../envs/module.yaml"
    params:
        pu_factor_range=internal["pu_factor_range"],
        technology_mapping=lookup(
            dpath="scenarios/{scenario}/powerplants/technology_mapping", within=config
        ),
    message:
        "Estimating powerplant MWh inflow using annual statistics [{wildcards}]."
    script:
        "../scripts/powerplants_get_inflow_mwh.py"


rule powerplants_get_pu_per_shape:
    input:
        adjusted_powerplants=rules.powerplants_adjust_location.output.adjusted_powerplants,
        inflow_mwh="<disaggregated_inflow>",
    output:
        timeseries="<aggregated_inflow_pu>",
        figure=report(
            "<results>/{shapes}/{scenario}/aggregated/{plant_type}_inflow_pu.pdf",
            caption="../report/pu_per_shape.rst",
            category="Hydropower module",
        ),
    log:
        "<logs>/{shapes}/{scenario}/powerplants_get_pu_per_shape_{plant_type}.log",
    wildcard_constraints:
        plant_type="|".join(["run_of_river", "reservoir"]),
    conda:
        "../envs/module.yaml"
    params:
        technology_mapping=lookup(
            dpath="scenarios/{scenario}/powerplants/technology_mapping", within=config
        ),
    message:
        "Calculating aggregated p.u. powerplant timeseries [{wildcards}]."
    script:
        "../scripts/powerplants_get_pu_per_shape.py"
