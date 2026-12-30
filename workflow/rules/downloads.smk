"""Rules to used to download automatic resource files."""


rule download_eia:
    output:
        zipfile="<resources>/automatic/eia/EIA-INTL.zip",
    log:
        "<logs>/download_eia.log",
    localrule: True
    conda:
        "../envs/module.yaml"
    params:
        url=internal["resources"]["automatic"]["EIA"],
    message:
        "Download the EIA International energy statistics in bulk."
    shell:
        'curl -fsSLo {output.zipfile:q} "{params.url}" 2>{log:q}'


rule download_basin:
    output:
        path="<resources>/automatic/hydrobasins/{continent}.zip",
    log:
        "<logs>/download_basin_{continent}.log",
    wildcard_constraints:
        continent="|".join(internal["continent_codes"]),
    localrule: True
    conda:
        "../envs/module.yaml"
    params:
        url=lambda wc: internal["resources"]["automatic"]["HydroBASINS"].format(
            continent=wc.continent
        ),
    message:
        "Downloading HydroBASINS [{wildcards}]."
    shell:
        'curl -fsSLo {output.path:q} "{params.url}" 2>{log:q}'


rule download_cutout:
    input:
        shapes="<shapes>",
    output:
        cutout="<resources>/automatic/shapes/{shapes}/cutout/{inflow_source}/{year}.nc",
    log:
        "<logs>/{shapes}/download_cutout_{inflow_source}_{year}.log",
    localrule: True
    conda:
        "../envs/module.yaml"
    params:
        crs=internal["era5_crs"],
        feature=lambda wc: internal["cutout"][wc.inflow_source]["feature"],
        dx=lambda wc: internal["cutout"][wc.inflow_source]["dx"],
    message:
        "Downloading cutout [{wildcards}]."
    script:
        "../scripts/download_cutout.py"


rule download_local_catchment_cutout:
    input:
        shapes="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/local_catchments.parquet",
    output:
        cutout="<resources>/automatic/shapes/{shapes}/{scenario}/local_catchment_cutout/{inflow_source}/{year}.nc",
    log:
        "<logs>/{shapes}/{scenario}/download_local_catchment_cutout_{inflow_source}_{year}.log",
    wildcard_constraints:
        inflow_source="era5",
    localrule: True
    conda:
        "../envs/module.yaml"
    params:
        crs=internal["era5_crs"],
        feature=internal["cutout"]["era5"]["feature"],
        dx=internal["cutout"]["era5"]["dx"],
    message:
        "Downloading ERA5 cutout covering incremental catchments [{wildcards}]."
    script:
        "../scripts/download_cutout.py"


rule download_glofas_ldd:
    output:
        path="<resources>/automatic/glofas/ldd_v4.nc",
    log:
        "<logs>/download_glofas_ldd.log",
    localrule: True
    conda:
        "../envs/module.yaml"
    params:
        url=internal["resources"]["automatic"]["GloFAS_LDD_v4"],
    message:
        "Downloading GloFAS v4 local drainage directions."
    shell:
        'curl -fsSLo {output.path:q} "{params.url}" 2>{log:q}'


rule download_glofas_uparea:
    output:
        path="<resources>/automatic/glofas/uparea_v4.nc",
    log:
        "<logs>/download_glofas_uparea.log",
    localrule: True
    conda:
        "../envs/module.yaml"
    params:
        url=internal["resources"]["automatic"]["GloFAS_Uparea_v4"],
    message:
        "Downloading GloFAS v4 upstream area."
    shell:
        'curl -fsSLo {output.path:q} "{params.url}" 2>{log:q}'


rule download_glofas_reservoirs:
    output:
        path="<resources>/automatic/glofas/reservoirs_v4.nc",
    log:
        "<logs>/download_glofas_reservoirs.log",
    localrule: True
    conda:
        "../envs/module.yaml"
    params:
        url=internal["resources"]["automatic"]["GloFAS_Reservoirs_v4"],
    message:
        "Downloading GloFAS v4 reservoir identifiers."
    shell:
        'curl -fsSLo {output.path:q} "{params.url}" 2>{log:q}'


rule powerplants_download_glofas_native_discharge:
    input:
        topology="<resources>/automatic/shapes/{shapes}/{scenario}/cascade/hydro_topology.parquet",
        reservoir_matches=get_glofas_reservoir_matches,
    output:
        discharge="<resources>/automatic/shapes/{shapes}/{scenario}/glofas_native_discharge/{year}.parquet",
    log:
        "<logs>/{shapes}/{scenario}/download_glofas_native_discharge_{year}.log",
    localrule: True
    conda:
        "../envs/module.yaml"
    message:
        "Sampling native daily GloFAS v4 discharge [{wildcards}]."
    script:
        "../scripts/powerplants_get_glofas_discharge.py"
