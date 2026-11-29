"""
End-to-end VARTA Geospatial Pipeline Runner.
Processes real Copernicus Sentinel-1 RTC + Sentinel-2 L2A + OpenStreetMap data for:
  1. borodianka_2022       (Borodianka, Kyiv Oblast)
  2. kharkiv_saltivka_2022 (Kharkiv — Northern Saltivka)
Writes processed outputs to `data/processed/{aoi_id}/`.

Usage:
  python -m pipeline.run_analysis                 # runs both presets
  python -m pipeline.run_analysis --aoi borodianka_2022
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from pipeline.change_detection import compute_change_rasters, extract_building_zonal_metrics
from pipeline.config import AOI_PRESETS, AOIConfig, PROCESSED_DIR
from pipeline.fetch_osm import fetch_osm_layers
from pipeline.fetch_satellite import fetch_aoi_satellite_data
from pipeline.render_overlays import render_all_overlays
from pipeline.scoring import building_gdf_to_feature_collection, score_buildings_rts


def run_aoi(aoi: AOIConfig) -> dict[str, Any]:
    t0 = time.perf_counter()
    print(f"\n{'=' * 72}")
    print(f"[VARTA] Running full multi-sensor pipeline: {aoi.id} — {aoi.name}")
    print(f"        bbox={aoi.bbox} | before={aoi.before_range} | after={aoi.after_range}")
    print(f"{'=' * 72}")

    # 1. Fetch Satellite (Sentinel-2 L2A + Sentinel-1 RTC)
    print("[1/5] Fetching Copernicus Sentinel-2 L2A + Sentinel-1 RTC via MPC STAC...")
    sat_data = fetch_aoi_satellite_data(aoi, res_m=10.0)
    s2b = sat_data["s2_before"]
    s2a = sat_data["s2_after"]
    s1 = sat_data["s1"]
    print(f"      S2 Before: {s2b['id']} ({str(s2b['datetime'])[:10]}, AOI cloud={s2b['aoi_cloud_pct']}%)")
    print(f"      S2 After : {s2a['id']} ({str(s2a['datetime'])[:10]}, AOI cloud={s2a['aoi_cloud_pct']}%)")
    print(f"      S1 Orbit : {s1['orbit_state']} (rel={s1['relative_orbit']}), scenes={len(s1['before_ids'])}+{len(s1['after_ids'])}")

    # 2. Fetch OSM (Buildings, Critical Infra, Shelters)
    print("[2/5] Fetching OpenStreetMap buildings, critical infra & shelters via Overpass...")
    osm = fetch_osm_layers(aoi.bbox, metric_crs=aoi.metric_crs)
    buildings_gdf = osm["buildings"]
    shelters_gdf = osm["shelters"]
    infra_gdf = osm["infrastructure"]
    print(f"      OSM: {len(buildings_gdf)} buildings | {len(infra_gdf)} critical infra | {len(shelters_gdf)} shelters")

    # 3. Change Detection + Object-Based Zonal Stats
    print("[3/5] Computing Cloud-Adaptive SAR + Optical change rasters & zonal stats...")
    rasters = compute_change_rasters(sat_data)
    buildings_with_zonal = extract_building_zonal_metrics(
        buildings_gdf=buildings_gdf,
        rasters=rasters,
        transform=sat_data["transform"],
        width=sat_data["width"],
        height=sat_data["height"],
        metric_crs=aoi.metric_crs,
        buffer_m=6.0,
    )

    # 4. Rapid Triage Scoring (RTS 0-100 + cKDTree pop_served + shelters)
    print("[4/5] Computing Rapid Triage Score (RTS 0–100) + cKDTree service exposure...")
    scored = score_buildings_rts(buildings_with_zonal, shelters_gdf, metric_crs=aoi.metric_crs)
    fc = building_gdf_to_feature_collection(scored)

    # 5. Render Urban-Masked Overlays & Save Processed Cache
    out_dir = PROCESSED_DIR / aoi.id
    overlays_dir = out_dir / "overlays"
    out_dir.mkdir(parents=True, exist_ok=True)
    print("[5/5] Rendering 4 aligned overlays (+45m urban mask on SAR/Fusion) & writing cache...")
    render_all_overlays(
        sat_data=sat_data,
        rasters=rasters,
        buildings_gdf=buildings_gdf,
        metric_crs=aoi.metric_crs,
        out_dir=overlays_dir,
        buffer_m=45.0,
    )

    with (out_dir / "buildings.geojson").open("w", encoding="utf-8") as f:
        json.dump(fc, f, ensure_ascii=False, separators=(",", ":"))

    shelters_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": str(row["osm_id"]),
                "geometry": row.geometry.__geo_interface__,
                "properties": {
                    "osm_id": str(row["osm_id"]),
                    "name": str(row["name"]),
                    "category": str(row["category"]),
                },
            }
            for _, row in shelters_gdf.iterrows()
        ],
    }
    with (out_dir / "shelters.geojson").open("w", encoding="utf-8") as f:
        json.dump(shelters_fc, f, ensure_ascii=False, indent=2)

    props = [feat["properties"] for feat in fc["features"]]
    critical_count = sum(1 for p in props if p["priority_tier"] == "critical")
    high_count = sum(1 for p in props if p["priority_tier"] == "high")
    moderate_count = sum(1 for p in props if p["priority_tier"] == "moderate")
    est_affected = int(sum(p["est_people"] for p in props if p["priority_tier"] in {"critical", "high"}))
    max_without_svc = int(max((p["pop_served"] for p in props if p["priority_tier"] in {"critical", "high"}), default=0))
    sar_only_count = sum(1 for p in props if p["sensor_mode"] == "SAR-Only All-Weather")
    dominant_mode = "SAR-Only All-Weather" if sar_only_count > len(props) * 0.5 else "SAR + Optics Verified"

    elapsed = round(time.perf_counter() - t0, 1)
    summary = {
        "id": aoi.id,
        "name": aoi.name,
        "region": aoi.region,
        "bounds": aoi.bounds,
        "center": aoi.center,
        "zoom": aoi.zoom,
        "before_period": f"{str(s2b['datetime'])[:10]} (S2) / {str(s1['before_datetimes'][0])[:10]}..{str(s1['before_datetimes'][-1])[:10]} (S1)",
        "after_period": f"{str(s2a['datetime'])[:10]} (S2) / {str(s1['after_datetimes'][0])[:10]}..{str(s1['after_datetimes'][-1])[:10]} (S1)",
        "is_live": False,
        "is_mock": False,
        "processing_seconds": elapsed,
        "kpis": {
            "total_buildings": len(props),
            "critical_count": critical_count,
            "high_count": high_count,
            "moderate_count": moderate_count,
            "estimated_affected_people": est_affected,
            "max_pop_without_services": max_without_svc,
            "cloud_cover_after_pct": s2a["aoi_cloud_pct"],
            "dominant_mode": dominant_mode,
        },
        "sources": {
            "sentinel1_before_id": s1["before_ids"][0],
            "sentinel1_before_ids": s1["before_ids"],
            "sentinel1_after_id": s1["after_ids"][-1],
            "sentinel1_after_ids": s1["after_ids"],
            "sentinel1_orbit_state": s1["orbit_state"],
            "sentinel1_relative_orbit": s1["relative_orbit"],
            "sentinel2_before_id": s2b["id"],
            "sentinel2_before_date": str(s2b["datetime"])[:10],
            "sentinel2_before_cloud_pct": s2b["aoi_cloud_pct"],
            "sentinel2_after_id": s2a["id"],
            "sentinel2_after_date": str(s2a["datetime"])[:10],
            "sentinel2_after_cloud_pct": s2a["aoi_cloud_pct"],
            "osm_timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "osm_critical_infra_count": int(len(infra_gdf)),
            "osm_shelters_count": int(len(shelters_gdf)),
        },
        "overlays": {
            "before_rgb": f"/static/data/{aoi.id}/overlays/before_rgb.png",
            "after_rgb": f"/static/data/{aoi.id}/overlays/after_rgb.png",
            "sar_change": f"/static/data/{aoi.id}/overlays/sar_change.png",
            "fusion_heatmap": f"/static/data/{aoi.id}/overlays/fusion_heatmap.png",
        },
    }
    with (out_dir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"[DONE] {aoi.id} finished in {elapsed}s -> critical={critical_count}, high={high_count}, moderate={moderate_count}, affected={est_affected}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run VARTA multi-sensor geospatial pipeline.")
    parser.add_argument("--aoi", choices=list(AOI_PRESETS.keys()), help="Run a single preset AOI (default: all).")
    args = parser.parse_args()

    targets = [AOI_PRESETS[args.aoi]] if args.aoi else list(AOI_PRESETS.values())
    for aoi in targets:
        run_aoi(aoi)


if __name__ == "__main__":
    main()

