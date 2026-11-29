"""
Re-renders `before_rgb.png` and `after_rgb.png` from Sentinel-2 L2A reflectance
using the Scene IDs stored in `summary.json`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import planetary_computer
import pystac_client
from rasterio.warp import Resampling

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from pipeline.config import AOI_PRESETS, MPC_STAC_URL, PROCESSED_DIR
from pipeline.fetch_satellite import _s2_has_pb4_offset, build_target_grid, read_cog_to_grid
from pipeline.render_overlays import UPSCALE_FACTOR, coregister_before_to_after, render_natural_s2_rgba


def refresh_optical() -> None:
    catalog = pystac_client.Client.open(MPC_STAC_URL)
    for aoi_id, aoi in AOI_PRESETS.items():
        aoi_dir = PROCESSED_DIR / aoi_id
        summary = json.loads((aoi_dir / "summary.json").read_text(encoding="utf-8"))
        src = summary["sources"]
        width, height, transform = build_target_grid(aoi.bbox, aoi.metric_crs, res_m=10.0)

        loaded: dict[str, dict[str, np.ndarray]] = {}
        for key, tag in (("sentinel2_before_id", "before"), ("sentinel2_after_id", "after")):
            scene_id = src[key]
            items = list(catalog.search(collections=["sentinel-2-l2a"], ids=[scene_id]).items())
            if not items:
                raise RuntimeError(f"Scene {scene_id} not found in MPC STAC")
            signed = planetary_computer.sign(items[0])
            pb4 = _s2_has_pb4_offset(signed)
            bands = {}
            for bname in ("B04", "B03", "B02"):
                arr = read_cog_to_grid(signed.assets[bname].href, width, height, transform, Resampling.bilinear)
                if pb4:
                    arr = np.maximum(arr - 1000.0, 0.0)
                bands[bname] = np.clip(np.nan_to_num(arr / 10000.0, nan=0.0), 0.0, 1.0).astype(np.float32)
            loaded[tag] = bands

        aligned_before = coregister_before_to_after(loaded["before"], loaded["after"])
        render_natural_s2_rgba(aligned_before, aoi_dir / "overlays" / "before_rgb.png", scale=UPSCALE_FACTOR)
        render_natural_s2_rgba(loaded["after"], aoi_dir / "overlays" / "after_rgb.png", scale=UPSCALE_FACTOR)
        print(f"[OK] Refreshed and co-registered {aoi_id} optical overlays")


if __name__ == "__main__":
    refresh_optical()

