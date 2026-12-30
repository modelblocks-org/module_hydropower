"""Read small windows of user-provided MERIT Hydro v1.0.1 upstream-area tiles."""

from pathlib import Path

import numpy as np
import rasterio
from _glofas_ldd import great_circle_km
from rasterio.windows import Window, from_bounds


class MeritUpstreamArea:
    """Find the nearest river pixel above an explicit area threshold.

    Tiles are original WGS84 GeoTIFF `upa` data in km2. Only small geographic
    windows are read; no global fine-resolution raster is built. Missing
    tiles and unresolved river locations are not replaced with GloFAS areas.
    """

    def __init__(self, directory: str | Path):
        """Index extracted upstream-area GeoTIFF metadata, not pixel arrays."""
        self.tiles = []
        for path in sorted(Path(directory).rglob("*_upa.tif")):
            with rasterio.open(path) as src:
                if (
                    src.crs is None
                    or src.crs.to_epsg() != 4326
                    or src.transform.b != 0
                    or src.transform.d != 0
                    or not np.allclose(src.res, [1 / 1200, 1 / 1200], rtol=0, atol=1e-8)
                ):
                    raise ValueError(
                        f"Expected a north-up WGS84 3-arcsecond MERIT upa tile: {path}"
                    )
                self.tiles.append((path, src.bounds))
        if not self.tiles:
            raise FileNotFoundError(
                f"No extracted MERIT *_upa.tif files in {directory}"
            )

    def lookup(
        self, latitude: float, longitude: float, radius_km: float, min_area_km2: float
    ) -> tuple[float, float] | None:
        """Return upstream area in km2 and geographic snapping distance in km."""
        if (
            not np.isfinite(radius_km)
            or radius_km <= 0
            or not np.isfinite(min_area_km2)
            or min_area_km2 <= 0
        ):
            raise ValueError("MERIT search radius and minimum area must be positive")
        if (
            not np.isfinite(latitude)
            or not np.isfinite(longitude)
            or abs(latitude) >= 90
        ):
            return None
        longitude = (longitude + 180) % 360 - 180
        angular = radius_km / 6371.0088
        dy = np.rad2deg(angular)
        dx = (
            180.0
            if angular >= np.deg2rad(90 - abs(latitude))
            else np.rad2deg(
                np.arcsin(
                    np.clip(np.sin(angular) / np.cos(np.deg2rad(latitude)), -1, 1)
                )
            )
        )
        # Unwrap each tile near the plant; handle neighbouring tiles across 180 degrees.
        found_tile = False
        candidates = []
        for path, bounds in self.tiles:
            if bounds.top < latitude - dy or bounds.bottom > latitude + dy:
                continue
            for shift in (-360, 0, 360):
                left = max(bounds.left, longitude - dx - shift)
                right = min(bounds.right, longitude + dx - shift)
                bottom = max(bounds.bottom, latitude - dy)
                top = min(bounds.top, latitude + dy)
                if left >= right or bottom >= top:
                    continue
                found_tile = True
                with rasterio.open(path) as src:
                    raw = from_bounds(left, bottom, right, top, src.transform)
                    x0 = max(0, int(np.floor(raw.col_off)))
                    y0 = max(0, int(np.floor(raw.row_off)))
                    x1 = min(src.width, int(np.ceil(raw.col_off + raw.width)))
                    y1 = min(src.height, int(np.ceil(raw.row_off + raw.height)))
                    window = Window(x0, y0, x1 - x0, y1 - y0)
                    values = (
                        src.read(1, window=window, masked=True)
                        .astype(float)
                        .filled(np.nan)
                    )
                    rr, cc = np.nonzero(np.isfinite(values) & (values >= min_area_km2))
                    if not len(rr):
                        continue
                    xs, ys = src.transform * (cc + x0 + 0.5, rr + y0 + 0.5)
                    distances = great_circle_km(latitude, longitude, ys, xs)
                    eligible = distances <= radius_km + 1e-9
                    if eligible.any():
                        best = eligible & np.isclose(
                            distances, distances[eligible].min(), rtol=0, atol=1e-8
                        )
                        candidates.extend(
                            (
                                float(distances[i]),
                                float(values[rr[i], cc[i]]),
                                float(ys[i]),
                                float((xs[i] + 180) % 360 - 180),
                            )
                            for i in np.flatnonzero(best)
                        )
        if not found_tile:
            raise FileNotFoundError(
                f"MERIT upa tiles missing near latitude={latitude}, longitude={longitude}"
            )
        if not candidates:
            return None
        best_distance = min(item[0] for item in candidates)
        tied = {item[1:] for item in candidates if abs(item[0] - best_distance) <= 1e-8}
        if len(tied) != 1:
            return None
        return next(iter(tied))[0], best_distance
