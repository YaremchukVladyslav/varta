"""
Renders 4 aligned georeferenced RGBA PNG overlays for MapLibre GL JS:
  - before_rgb.png / after_rgb.png (Sentinel-2 L2A natural color)
  - sar_change.png (SAR backscatter anomaly masked to +45m urban buffer)
  - fusion_heatmap.png (multi-sensor damage intensity masked to +45m urban buffer)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image
from rasterio.features import rasterize
from rasterio.transform import Affine
from scipy.ndimage import gaussian_filter, shift as nd_shift

from pipeline.config import CRS_WEB

UPSCALE_FACTOR = 2


def coregister_before_to_after(
    before_bands: dict[str, np.ndarray],
    after_bands: dict[str, np.ndarray],
    max_shift_px: float = 3.0,
) -> dict[str, np.ndarray]:
    """
    Sub-pixel phase-correlation alignment of pre-event Sentinel-2 bands (often ESA PB < 04.00
    prior to GRI refinement) onto the post-event GRI-aligned Sentinel-2 grid.
    """
    b_luma = 0.299 * before_bands["B04"] + 0.587 * before_bands["B03"] + 0.114 * before_bands["B02"]
    a_luma = 0.299 * after_bands["B04"] + 0.587 * after_bands["B03"] + 0.114 * after_bands["B02"]

    h, w = b_luma.shape
    shifts: list[tuple[float, float]] = []
    for gy in range(3):
        for gx in range(3):
            y0, y1 = int(h * (0.08 + 0.28 * gy)), int(h * (0.36 + 0.28 * gy))
            x0, x1 = int(w * (0.08 + 0.28 * gx)), int(w * (0.36 + 0.28 * gx))
            if (y1 - y0) < 24 or (x1 - x0) < 24:
                continue
            gy_b, gx_b = np.gradient(b_luma[y0:y1, x0:x1].astype(np.float64))
            gy_a, gx_a = np.gradient(a_luma[y0:y1, x0:x1].astype(np.float64))
            eb = np.hypot(gx_b, gy_b)
            ea = np.hypot(gx_a, gy_a)
            win = np.outer(np.hanning(eb.shape[0]), np.hanning(eb.shape[1]))
            eb = (eb - eb.mean()) * win
            ea = (ea - ea.mean()) * win
            fb = np.fft.fft2(eb)
            fa = np.fft.fft2(ea)
            cps = (fa * np.conj(fb)) / (np.abs(fa * np.conj(fb)) + 1e-12)
            corr = np.real(np.fft.ifft2(cps))
            py, px = np.unravel_index(np.argmax(corr), corr.shape)
            if corr[py, px] < 0.12:
                continue

            def _sub(arr: np.ndarray, idx: int, n: int) -> float:
                im1, ip1 = (idx - 1) % n, (idx + 1) % n
                d = 2.0 * (2.0 * arr[idx] - arr[im1] - arr[ip1])
                return 0.0 if abs(d) < 1e-9 else float((arr[im1] - arr[ip1]) / d)

            dy = float(py) + _sub(corr[:, px], int(py), corr.shape[0])
            dx = float(px) + _sub(corr[py, :], int(px), corr.shape[1])
            if dy > corr.shape[0] / 2:
                dy -= corr.shape[0]
            if dx > corr.shape[1] / 2:
                dx -= corr.shape[1]
            if abs(dx) <= max_shift_px and abs(dy) <= max_shift_px:
                shifts.append((dy, dx))

    if not shifts:
        return before_bands

    med_dy = float(np.median([s[0] for s in shifts]))
    med_dx = float(np.median([s[1] for s in shifts]))
    if abs(med_dy) < 0.05 and abs(med_dx) < 0.05:
        return before_bands

    return {
        k: nd_shift(arr, shift=(med_dy, med_dx), order=3, mode="nearest").astype(np.float32)
        for k, arr in before_bands.items()
    }


def _build_urban_mask(
    buildings_gdf: gpd.GeoDataFrame,
    width: int,
    height: int,
    transform: Affine,
    metric_crs: str,
    buffer_m: float = 45.0,
) -> np.ndarray:
    """Boolean mask (height, width) = True within `buffer_m` of any OSM building polygon."""
    if buildings_gdf is None or buildings_gdf.empty:
        return np.ones((height, width), dtype=bool)
    buffered = buildings_gdf.to_crs(metric_crs).geometry.buffer(buffer_m).to_crs(CRS_WEB)
    shapes = [(geom.__geo_interface__, 1) for geom in buffered if geom is not None and not geom.is_empty]
    if not shapes:
        return np.ones((height, width), dtype=bool)
    mask = rasterize(
        shapes=shapes,
        out_shape=(height, width),
        transform=transform,
        fill=0,
        dtype=np.uint8,
        all_touched=True,
    )
    return mask.astype(bool)


def make_feathered_alpha(width: int, height: int, feather_px: int = 24) -> np.ndarray:
    """Smooth vignette alpha ramp at outer perimeter so the AOI blends cleanly into the basemap."""
    y_dist = np.minimum(np.arange(height), np.arange(height)[::-1]).astype(np.float32)
    x_dist = np.minimum(np.arange(width), np.arange(width)[::-1]).astype(np.float32)
    edge_dist = np.minimum(y_dist[:, None], x_dist[None, :])
    ramp = np.clip(edge_dist / max(float(feather_px), 1.0), 0.0, 1.0)
    smooth = ramp * ramp * (3.0 - 2.0 * ramp)
    return (smooth * 255.0).astype(np.uint8)


def render_natural_s2_rgba(
    bands: dict[str, np.ndarray],
    out_path: Path,
    scale: int = UPSCALE_FACTOR,
) -> None:
    """Natural-color Sentinel-2 RGB rendering with Reinhard highlight compression and feathered alpha border."""
    rgb = np.stack([bands["B04"], bands["B03"], bands["B02"]], axis=-1)
    rgb = np.clip(np.nan_to_num(rgb, nan=0.0), 0.0, 1.0)

    # Soft atmospheric floor subtraction (subtle path radiance removal without crushing shadows)
    rgb = np.maximum(rgb - 0.008, 0.0)

    # Reinhard highlight roll-off: bright roofs (0.35-0.60) compress gently into ~0.72-0.82 instead of clipping at 1.0
    x = rgb * 4.2
    mapped = x / (1.0 + 0.85 * x)
    mapped = np.clip(mapped, 0.0, 1.0) ** 0.94

    # Slight natural desaturation (8%) so vegetation looks calm & true-to-eye on dark UI
    luma = (0.299 * mapped[..., 0] + 0.587 * mapped[..., 1] + 0.114 * mapped[..., 2])[..., None]
    calm_rgb = np.clip(mapped * 0.92 + luma * 0.08, 0.0, 1.0)

    # Cap max output brightness at 232/255 so no pixel ever glares on dark UI
    u8 = (calm_rgb * 232.0 + 6.0).clip(0, 238).astype(np.uint8)
    base_img = Image.fromarray(u8)

    up_w, up_h = base_img.width * scale, base_img.height * scale
    up_rgb = base_img.resize((up_w, up_h), resample=Image.Resampling.BICUBIC)

    alpha = Image.fromarray(make_feathered_alpha(up_w, up_h, feather_px=8 * scale))
    rgba = up_rgb.convert("RGBA")
    rgba.putalpha(alpha)
    rgba.save(out_path, optimize=True, compress_level=9)


def _render_masked_rgba(
    score: np.ndarray,
    urban_mask: np.ndarray,
    cmap_name: str,
    threshold: float,
    out_path: Path,
    max_alpha: float = 0.88,
) -> None:
    """Renders transparent RGBA heatmap strictly clipped to `urban_mask`."""
    smooth = gaussian_filter(np.nan_to_num(score, nan=0.0), sigma=0.7)
    norm = np.clip((smooth - threshold) / max(1.0 - threshold, 0.05), 0.0, 1.0)

    cmap = plt.get_cmap(cmap_name)
    rgba = cmap(norm)

    alpha = np.where(urban_mask & (smooth > threshold), (norm ** 0.70) * max_alpha, 0.0)
    rgba[..., 3] = alpha

    img = Image.fromarray((np.clip(rgba, 0.0, 1.0) * 255).astype(np.uint8))
    up = img.resize((img.width * UPSCALE_FACTOR, img.height * UPSCALE_FACTOR), resample=Image.Resampling.BICUBIC)
    up.save(out_path)


def render_all_overlays(
    sat_data: dict[str, Any],
    rasters: dict[str, np.ndarray],
    buildings_gdf: gpd.GeoDataFrame,
    metric_crs: str,
    out_dir: Path,
    buffer_m: float = 45.0,
) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    width = sat_data["width"]
    height = sat_data["height"]
    transform = sat_data["transform"]

    urban_mask = _build_urban_mask(buildings_gdf, width, height, transform, metric_crs, buffer_m=buffer_m)

    before_path = out_dir / "before_rgb.png"
    after_path = out_dir / "after_rgb.png"
    sar_path = out_dir / "sar_change.png"
    fusion_path = out_dir / "fusion_heatmap.png"

    aligned_before = coregister_before_to_after(sat_data["s2_before"]["bands"], sat_data["s2_after"]["bands"])
    render_natural_s2_rgba(aligned_before, before_path, scale=UPSCALE_FACTOR)
    render_natural_s2_rgba(sat_data["s2_after"]["bands"], after_path, scale=UPSCALE_FACTOR)
    _render_masked_rgba(rasters["sar_score"], urban_mask, "inferno", threshold=0.20, out_path=sar_path, max_alpha=0.88)
    _render_masked_rgba(
        rasters["fused_raster"], urban_mask, "YlOrRd", threshold=0.18, out_path=fusion_path, max_alpha=0.90
    )

    return {
        "before_rgb": before_path,
        "after_rgb": after_path,
        "sar_change": sar_path,
        "fusion_heatmap": fusion_path,
    }
