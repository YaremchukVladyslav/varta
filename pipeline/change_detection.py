"""
Cloud-Adaptive Multi-Sensor Change Detection & Building-Level Zonal Aggregation.
- Sentinel-1 SAR: speckle-filtered VV & VH log-ratio (dB) -> structural anomaly score [0..1]
- Sentinel-2 MSI: dNBR + vegetation-suppressed spectral shift -> optical verification score [0..1]
- SCL Cloud Mask: automatically boosts SAR weight (0.92/0.08) where clouds/smoke obscure optics
- Object-Based Zonal Stats: aggregates 85th-percentile anomalies per OSM building polygon (+6m buffer)
"""

from __future__ import annotations

from typing import Any

import geopandas as gpd
import numpy as np
from rasterio.features import geometry_mask
from rasterio.transform import Affine
from rasterio.windows import Window, from_bounds as window_from_bounds, transform as window_transform
from scipy.ndimage import median_filter

from pipeline.config import CRS_WEB

EPS = 1e-5


def compute_change_rasters(sat_data: dict[str, Any]) -> dict[str, np.ndarray]:
    """Computes aligned pixel-level SAR, Optical, Cloud Mask, and Fused Damage rasters."""
    s1 = sat_data["s1"]
    b2 = sat_data["s2_before"]["bands"]
    a2 = sat_data["s2_after"]["bands"]
    scl_b = sat_data["s2_before"]["scl"]
    scl_a = sat_data["s2_after"]["scl"]

    # --- 1. Sentinel-1 SAR (3x3 median filter on linear gamma0 before dB log-ratio) ---
    b_vv = median_filter(np.nan_to_num(s1["before_vv"], nan=EPS), size=3)
    a_vv = median_filter(np.nan_to_num(s1["after_vv"], nan=EPS), size=3)
    b_vh = median_filter(np.nan_to_num(s1["before_vh"], nan=EPS), size=3)
    a_vh = median_filter(np.nan_to_num(s1["after_vh"], nan=EPS), size=3)

    delta_vv_db = 10.0 * np.log10((a_vv + EPS) / (b_vv + EPS))
    delta_vh_db = 10.0 * np.log10((a_vh + EPS) / (b_vh + EPS))

    # Signed change follows VV (strongest double-bounce response on urban walls)
    sar_delta_db = delta_vv_db.astype(np.float32)
    sar_mag_db = (0.65 * np.abs(delta_vv_db) + 0.35 * np.abs(delta_vh_db)).astype(np.float32)
    # 1.2 dB noise floor -> 5.2 dB severe structural change
    sar_score = np.clip((sar_mag_db - 1.2) / 4.0, 0.0, 1.0).astype(np.float32)

    # --- 2. Sentinel-2 Optical Verification (dNBR + non-veg spectral shift) ---
    nbr_b = (b2["B08"] - b2["B12"]) / (b2["B08"] + b2["B12"] + EPS)
    nbr_a = (a2["B08"] - a2["B12"]) / (a2["B08"] + a2["B12"] + EPS)
    dnbr = (nbr_b - nbr_a).astype(np.float32)

    ndvi_b = (b2["B08"] - b2["B04"]) / (b2["B08"] + b2["B04"] + EPS)
    ndvi_a = (a2["B08"] - a2["B04"]) / (a2["B08"] + a2["B04"] + EPS)
    # Suppress seasonal vegetation shifts where both before & after are lush greenery
    veg_penalty = np.where((ndvi_b > 0.45) & (ndvi_a > 0.45), 0.35, 1.0).astype(np.float32)

    # Multi-band spectral RMSE (captures concrete collapse/rubble brightening even without charring)
    sq_diffs = [(a2[k] - b2[k]) ** 2 for k in ("B02", "B03", "B04", "B08", "B11", "B12")]
    spec_rmse = np.sqrt(np.mean(sq_diffs, axis=0)).astype(np.float32)

    dnbr_score = np.clip((dnbr - 0.05) / 0.28, 0.0, 1.0)
    spec_score = np.clip((spec_rmse - 0.035) / 0.13, 0.0, 1.0)
    optical_score = np.clip((0.62 * dnbr_score + 0.38 * spec_score) * veg_penalty, 0.0, 1.0).astype(np.float32)

    # --- 3. SCL Cloud / Shadow Mask ---
    cloud_classes = [0, 1, 3, 8, 9, 10]
    cloud_mask = np.isin(scl_a, cloud_classes) | np.isin(scl_b, cloud_classes)

    # --- 4. Cloud-Adaptive Fusion Raster (Max-Complement so concrete collapse without soot isn't diluted) ---
    linear_fusion = 0.55 * sar_score + 0.45 * optical_score
    clear_fusion = 0.60 * np.maximum(sar_score, optical_score) + 0.40 * linear_fusion
    fused_raster = np.where(
        cloud_mask,
        0.92 * sar_score + 0.08 * optical_score,
        clear_fusion,
    ).astype(np.float32)

    return {
        "sar_delta_db": sar_delta_db,
        "sar_mag_db": sar_mag_db,
        "sar_score": sar_score,
        "dnbr": dnbr,
        "optical_score": optical_score,
        "cloud_mask": cloud_mask,
        "fused_raster": fused_raster,
        "after_vv_db": (10.0 * np.log10(a_vv + EPS)).astype(np.float32),
    }


def extract_building_zonal_metrics(
    buildings_gdf: gpd.GeoDataFrame,
    rasters: dict[str, np.ndarray],
    transform: Affine,
    width: int,
    height: int,
    metric_crs: str,
    buffer_m: float = 6.0,
) -> gpd.GeoDataFrame:
    """
    Fast per-building zonal statistics on buffered OSM footprints (+6m in metric CRS to
    capture 10m pixel alignment & SAR double-bounce facade returns).
    Uses 85th percentile inside each footprint so partial collapse of large blocks isn't diluted.
    """
    b = buildings_gdf.copy()
    if b.empty:
        for col in ("sar_delta_db", "sar_score", "dnbr", "optical_score", "cloud_masked"):
            b[col] = []
        return b

    buffered_web = b.to_crs(metric_crs).geometry.buffer(buffer_m).to_crs(CRS_WEB)

    sar_delta_arr = rasters["sar_delta_db"]
    sar_score_arr = rasters["sar_score"]
    dnbr_arr = rasters["dnbr"]
    opt_score_arr = rasters["optical_score"]
    cloud_arr = rasters["cloud_mask"]

    out_sar_db: list[float] = []
    out_sar_score: list[float] = []
    out_dnbr: list[float] = []
    out_opt_score: list[float] = []
    out_cloud: list[bool] = []

    full_win = Window(0, 0, width, height)

    for geom in buffered_web:
        if geom is None or geom.is_empty:
            out_sar_db.append(0.0)
            out_sar_score.append(0.0)
            out_dnbr.append(0.0)
            out_opt_score.append(0.0)
            out_cloud.append(False)
            continue

        minx, miny, maxx, maxy = geom.bounds
        try:
            win = window_from_bounds(minx, miny, maxx, maxy, transform=transform)
            win = win.round_offsets().round_lengths().intersection(full_win)
        except Exception:
            win = None

        if win is None or win.width < 1 or win.height < 1:
            out_sar_db.append(0.0)
            out_sar_score.append(0.0)
            out_dnbr.append(0.0)
            out_opt_score.append(0.0)
            out_cloud.append(False)
            continue

        r0, r1 = int(win.row_off), int(win.row_off + win.height)
        c0, c1 = int(win.col_off), int(win.col_off + win.width)
        sub_h, sub_w = r1 - r0, c1 - c0
        sub_tr = window_transform(win, transform)

        inside = geometry_mask(
            [geom.__geo_interface__],
            out_shape=(sub_h, sub_w),
            transform=sub_tr,
            invert=True,
            all_touched=True,
        )
        if not np.any(inside):
            inside = np.ones((sub_h, sub_w), dtype=bool)

        s_db_vals = sar_delta_arr[r0:r1, c0:c1][inside]
        s_sc_vals = sar_score_arr[r0:r1, c0:c1][inside]
        dnbr_vals = dnbr_arr[r0:r1, c0:c1][inside]
        o_sc_vals = opt_score_arr[r0:r1, c0:c1][inside]
        cl_vals = cloud_arr[r0:r1, c0:c1][inside]

        # Pick signed dB at strongest anomaly pixel so direction (collapse drop vs rubble surge) is meaningful
        peak_idx = int(np.argmax(np.abs(s_db_vals)))
        out_sar_db.append(round(float(s_db_vals[peak_idx]), 2))
        out_sar_score.append(round(float(np.percentile(s_sc_vals, 85)), 3))
        out_dnbr.append(round(float(np.percentile(dnbr_vals, 85)), 3))
        out_opt_score.append(round(float(np.percentile(o_sc_vals, 85)), 3))
        out_cloud.append(bool(np.mean(cl_vals) > 0.40))

    b["sar_delta_db"] = out_sar_db
    b["sar_score"] = out_sar_score
    b["dnbr"] = out_dnbr
    b["optical_score"] = out_opt_score
    b["cloud_masked"] = out_cloud
    return b

