"""
Real Copernicus data fetcher via Microsoft Planetary Computer STAC API.
- Sentinel-2 L2A: B02, B03, B04, B08, B11, B12, SCL (handles ESA PB 04.00 -1000 offset)
- Sentinel-1 RTC: VV + VH, strict sat:orbit_state & preferred sat:relative_orbit match,
  multi-temporal median composite (up to 3 scenes before / 3 scenes after) for speckle suppression.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import planetary_computer
import pystac_client
import rasterio
from rasterio.transform import Affine, from_bounds
from rasterio.warp import Resampling, reproject, transform_bounds

from pipeline.config import AOIConfig, CRS_WEB, MPC_STAC_URL

S2_BANDS = ("B02", "B03", "B04", "B08", "B11", "B12")


def build_target_grid(
    bbox: tuple[float, float, float, float],
    metric_crs: str,
    res_m: float = 10.0,
) -> tuple[int, int, Affine]:
    """Creates a canonical EPSG:4326 grid covering exact `bbox` at ~10m spacing."""
    west, south, east, north = bbox
    mx0, my0, mx1, my1 = transform_bounds(CRS_WEB, metric_crs, west, south, east, north)
    width = max(64, int(round((mx1 - mx0) / res_m)))
    height = max(64, int(round((my1 - my0) / res_m)))
    transform = from_bounds(west, south, east, north, width, height)
    return width, height, transform


def read_cog_to_grid(
    href: str,
    width: int,
    height: int,
    dst_transform: Affine,
    resampling: Resampling = Resampling.bilinear,
) -> np.ndarray:
    """Windowed COG read directly onto our target EPSG:4326 grid."""
    dst = np.full((height, width), np.nan, dtype=np.float32)
    with rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.TIF,.tiff",
    ):
        with rasterio.open(href) as src:
            reproject(
                source=rasterio.band(src, 1),
                destination=dst,
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=src.nodata,
                dst_transform=dst_transform,
                dst_crs=CRS_WEB,
                dst_nodata=np.nan,
                resampling=resampling,
            )
    return dst


def _s2_has_pb4_offset(item) -> bool:
    """ESA Processing Baseline >= 04.00 (2022-01-25+) adds +1000 DN offset to L2A reflectance bands."""
    pb = item.properties.get("s2:processing_baseline")
    if pb is not None:
        try:
            return float(pb) >= 4.0
        except ValueError:
            pass
    return str(item.properties.get("datetime", "")) >= "2022-01-25"


def _fetch_best_s2(
    catalog: pystac_client.Client,
    bbox: tuple[float, float, float, float],
    date_range: str,
    width: int,
    height: int,
    transform: Affine,
) -> dict[str, Any]:
    """Selects cleanest full-coverage Sentinel-2 L2A scene by real AOI SCL cloud ratio."""
    items = list(
        catalog.search(
            collections=["sentinel-2-l2a"],
            bbox=list(bbox),
            datetime=date_range,
            query={"eo:cloud_cover": {"lt": 35}},
        ).items()
    )
    if not items:
        items = list(
            catalog.search(
                collections=["sentinel-2-l2a"],
                bbox=list(bbox),
                datetime=date_range,
                query={"eo:cloud_cover": {"lt": 75}},
            ).items()
        )
    if not items:
        raise RuntimeError(f"No Sentinel-2 L2A scenes found for {date_range} in {bbox}")

    items.sort(key=lambda it: float(it.properties.get("eo:cloud_cover", 100.0)))

    best_item = None
    best_scl = None
    best_cloud_pct = 101.0

    for item in items[:10]:
        signed = planetary_computer.sign(item)
        scl = read_cog_to_grid(
            signed.assets["SCL"].href,
            width,
            height,
            transform,
            resampling=Resampling.nearest,
        )
        valid = np.isfinite(scl) & (scl > 0)
        if float(valid.mean()) < 0.95:
            continue
        cloudy = np.isin(scl[valid], [0, 1, 3, 8, 9, 10])
        aoi_cloud = float(cloudy.mean() * 100.0)
        if aoi_cloud < best_cloud_pct:
            best_cloud_pct = aoi_cloud
            best_item = signed
            best_scl = np.nan_to_num(scl, nan=0.0).astype(np.uint8)
        if aoi_cloud <= 1.0:
            break

    if best_item is None or best_scl is None:
        raise RuntimeError(f"No >=95% coverage Sentinel-2 L2A scene found for {date_range}")

    pb4 = _s2_has_pb4_offset(best_item)
    bands: dict[str, np.ndarray] = {}
    for bname in S2_BANDS:
        arr = read_cog_to_grid(best_item.assets[bname].href, width, height, transform, Resampling.bilinear)
        if pb4:
            arr = np.maximum(arr - 1000.0, 0.0)
        bands[bname] = np.clip(np.nan_to_num(arr / 10000.0, nan=0.0), 0.0, 1.0).astype(np.float32)

    return {
        "id": best_item.id,
        "datetime": best_item.properties.get("datetime"),
        "tile_cloud_cover_pct": round(float(best_item.properties.get("eo:cloud_cover", 0.0)), 2),
        "aoi_cloud_pct": round(best_cloud_pct, 2),
        "processing_baseline": best_item.properties.get("s2:processing_baseline"),
        "bands": bands,
        "scl": best_scl,
    }


def _fetch_matched_s1(
    catalog: pystac_client.Client,
    bbox: tuple[float, float, float, float],
    before_range: str,
    after_range: str,
    width: int,
    height: int,
    transform: Affine,
    max_scenes: int = 3,
) -> dict[str, Any]:
    """
    Fetches Sentinel-1 RTC VV & VH median composites for before and after,
    strictly matching `sat:orbit_state` and preferring identical `sat:relative_orbit`.
    """
    b_items = [
        it
        for it in catalog.search(collections=["sentinel-1-rtc"], bbox=list(bbox), datetime=before_range).items()
        if "vv" in it.assets and "vh" in it.assets
    ]
    a_items = [
        it
        for it in catalog.search(collections=["sentinel-1-rtc"], bbox=list(bbox), datetime=after_range).items()
        if "vv" in it.assets and "vh" in it.assets
    ]
    if not b_items or not a_items:
        raise RuntimeError(f"Missing Sentinel-1 RTC items: before={len(b_items)}, after={len(a_items)}")

    b_by_rel: dict[tuple[str, int], list[Any]] = {}
    a_by_rel: dict[tuple[str, int], list[Any]] = {}
    for it in b_items:
        key = (str(it.properties.get("sat:orbit_state", "")), int(it.properties.get("sat:relative_orbit", -1)))
        b_by_rel.setdefault(key, []).append(it)
    for it in a_items:
        key = (str(it.properties.get("sat:orbit_state", "")), int(it.properties.get("sat:relative_orbit", -1)))
        a_by_rel.setdefault(key, []).append(it)

    candidates: list[tuple[int, str, int | None, list[Any], list[Any]]] = []
    for (orb_state, rel_orb), blist in b_by_rel.items():
        if not orb_state or (orb_state, rel_orb) not in a_by_rel:
            continue
        alist = a_by_rel[(orb_state, rel_orb)]
        score = min(len(blist), max_scenes) + min(len(alist), max_scenes) + 10
        candidates.append((score, orb_state, rel_orb, blist, alist))

    if not candidates:
        for orb_state in ("descending", "ascending"):
            blist = [it for it in b_items if it.properties.get("sat:orbit_state") == orb_state]
            alist = [it for it in a_items if it.properties.get("sat:orbit_state") == orb_state]
            if blist and alist:
                candidates.append((min(len(blist), max_scenes) + min(len(alist), max_scenes), orb_state, None, blist, alist))

    if not candidates:
        raise RuntimeError("No Sentinel-1 RTC before/after pair with matching sat:orbit_state.")

    candidates.sort(key=lambda x: x[0], reverse=True)

    for _, orb_state, rel_orb, blist, alist in candidates:
        blist_sorted = sorted(blist, key=lambda it: it.properties.get("datetime", ""))
        alist_sorted = sorted(alist, key=lambda it: it.properties.get("datetime", ""))

        def load_stack(items_list):
            ids, dts, vv_stack, vh_stack = [], [], [], []
            for it in items_list:
                signed = planetary_computer.sign(it)
                vv = read_cog_to_grid(signed.assets["vv"].href, width, height, transform, Resampling.bilinear)
                if float((np.isfinite(vv) & (vv > 0)).mean()) < 0.95:
                    continue
                vh = read_cog_to_grid(signed.assets["vh"].href, width, height, transform, Resampling.bilinear)
                ids.append(signed.id)
                dts.append(signed.properties.get("datetime"))
                vv_stack.append(vv)
                vh_stack.append(vh)
                if len(ids) >= max_scenes:
                    break
            return ids, dts, vv_stack, vh_stack

        b_ids, b_dts, b_vv, b_vh = load_stack(blist_sorted)
        a_ids, a_dts, a_vv, a_vh = load_stack(alist_sorted)

        if b_ids and a_ids:
            return {
                "orbit_state": orb_state,
                "relative_orbit": rel_orb,
                "before_ids": b_ids,
                "before_datetimes": b_dts,
                "after_ids": a_ids,
                "after_datetimes": a_dts,
                "before_vv": np.nanmedian(np.stack(b_vv, axis=0), axis=0).astype(np.float32),
                "before_vh": np.nanmedian(np.stack(b_vh, axis=0), axis=0).astype(np.float32),
                "after_vv": np.nanmedian(np.stack(a_vv, axis=0), axis=0).astype(np.float32),
                "after_vh": np.nanmedian(np.stack(a_vh, axis=0), axis=0).astype(np.float32),
            }

    raise RuntimeError("No >=95% coverage matched Sentinel-1 RTC pair found.")


def fetch_aoi_satellite_data(aoi: AOIConfig, res_m: float = 10.0) -> dict[str, Any]:
    """Fetches aligned Sentinel-2 L2A and Sentinel-1 RTC Before/After arrays for an AOI."""
    width, height, transform = build_target_grid(aoi.bbox, aoi.metric_crs, res_m=res_m)
    catalog = pystac_client.Client.open(MPC_STAC_URL)

    s2_before = _fetch_best_s2(catalog, aoi.bbox, aoi.before_range, width, height, transform)
    s2_after = _fetch_best_s2(catalog, aoi.bbox, aoi.after_range, width, height, transform)
    s1 = _fetch_matched_s1(catalog, aoi.bbox, aoi.before_range, aoi.after_range, width, height, transform)

    return {
        "width": width,
        "height": height,
        "transform": transform,
        "s2_before": s2_before,
        "s2_after": s2_after,
        "s1": s1,
    }

