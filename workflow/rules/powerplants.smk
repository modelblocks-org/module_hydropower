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
        cutouts=get_yearly_cutout_files("glofas"),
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
