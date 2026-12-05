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
