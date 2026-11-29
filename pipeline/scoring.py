"""
Rapid Triage Score (RTS 0-100) calculation, building population estimation,
and cKDTree spatial aggregation for infrastructure service radii and shelters.
"""

from __future__ import annotations

from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from pipeline.config import (
    CATEGORY_LABELS_UK,
    CRS_WEB,
    DEFAULT_INFRA_PARAMS,
    DEFAULT_LEVELS,
    INFRA_PARAMS,
    M2_PER_PERSON,
    RES_SHARE,
)
from pipeline.fetch_osm import NON_RES_COMMERCIAL_KEYWORDS, NON_RES_INDUSTRIAL_KEYWORDS, _has_keyword


def _apply_non_residential_category_guard(b: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Re-checks generic `building=yes` footprints against non-residential keywords
    and maximum residential footprint area (> 6000 m²).
    """
    if b.empty or "category" not in b:
        return b
    out = b.copy()
    names = out["name"].fillna("").astype(str) if "name" in out else pd.Series("", index=out.index)
    btypes = out["building"].fillna("yes").astype(str).str.lower() if "building" in out else pd.Series("yes", index=out.index)
    areas = out["area_m2"].astype(float) if "area_m2" in out else pd.Series(0.0, index=out.index)

    new_cats = []
    for cat, name, btype, area in zip(out["category"], names, btypes, areas):
        if cat == "residential_multi" and btype not in {"apartments", "dormitory"}:
            if _has_keyword(name, NON_RES_INDUSTRIAL_KEYWORDS) or area > 6000.0:
                new_cats.append("building_other")
                continue
            if _has_keyword(name, NON_RES_COMMERCIAL_KEYWORDS):
                new_cats.append("commercial")
                continue
        elif cat == "building_other" and btype == "yes" and 45.0 <= area < 400.0:
            if not _has_keyword(name, NON_RES_INDUSTRIAL_KEYWORDS) and not _has_keyword(name, NON_RES_COMMERCIAL_KEYWORDS):
                new_cats.append("residential_house")
                continue
        new_cats.append(cat)
    out["category"] = new_cats
    return out


def estimate_population(
    buildings: gpd.GeoDataFrame,
    metric_crs: str = "EPSG:32636",
    target_total: float | None = None,
) -> gpd.GeoDataFrame:
    """
    Adds `levels_est`, `area_m2`, and `pop_est` using OSM height/levels + residential share heuristics.
    Non-residential categories (`commercial`, `building_other`, industrial/depots) receive 0 residential share.
    """
    b = buildings.copy()
    if b.empty:
        b["levels_est"] = pd.Series(dtype=float)
        b["pop_est"] = pd.Series(dtype=float)
        return b

    if "area_m2" not in b:
        b["area_m2"] = b.to_crs(metric_crs).geometry.area.round(1)

    b = _apply_non_residential_category_guard(b)

    btype = b["building"].fillna("yes").astype(str) if "building" in b else pd.Series("yes", index=b.index)

    levels = (
        pd.to_numeric(b["building:levels"], errors="coerce")
        if "building:levels" in b
        else pd.Series(np.nan, index=b.index)
    )
    if "height" in b:
        h = pd.to_numeric(
            b["height"].astype(str).str.replace("m", "", regex=False).str.replace(",", ".", regex=False).str.strip(),
            errors="coerce",
        )
        levels = levels.fillna((h / 3.0).round())

    default = btype.map(DEFAULT_LEVELS).fillna(1)
    # Detached houses (including building=yes < 400 m²) default to 1-2 floors, not 3
    if "category" in b:
        default = default.where(b["category"] != "residential_house", 1)
    b["levels_est"] = levels.fillna(default).clip(lower=1, upper=30).astype(int)

    share = btype.map(RES_SHARE).fillna(0.0)
    # Zero out residential occupancy for buildings explicitly classified as non-residential / huge non-apartments
    if "category" in b:
        non_res_mask = b["category"].isin(["commercial", "building_other"]) | (
            (b["area_m2"] > 6000.0) & (~btype.str.lower().isin(["apartments", "dormitory"]))
        )
        share = share.where(~non_res_mask, 0.0)

    b["pop_est"] = (b["area_m2"] * b["levels_est"] * share / M2_PER_PERSON).round(1)

    if target_total and b["pop_est"].sum() > 0:
        b["pop_est"] = (b["pop_est"] * target_total / b["pop_est"].sum()).round(1)

    return b


def compute_pop_served_and_shelters(
    buildings: gpd.GeoDataFrame,
    shelters: gpd.GeoDataFrame,
    metric_crs: str = "EPSG:32636",
) -> gpd.GeoDataFrame:
    """
    Uses scipy cKDTree in metric CRS to compute:
      - `pop_served`: residents inside `service_radius_m` for critical infrastructure (or own `pop_est` for residential)
      - `nearest_shelter_name`, `nearest_shelter_dist_m`, `nearest_shelter_coords`
    """
    b = buildings.copy()
    if b.empty:
        return b

    b_metric = b.to_crs(metric_crs)
    cent = b_metric.geometry.centroid
    xy_b = np.column_stack([cent.x.to_numpy(), cent.y.to_numpy()])
    pop_arr = b["pop_est"].to_numpy(dtype=float)

    tree = cKDTree(xy_b)

    params = b["category"].map(lambda c: INFRA_PARAMS.get(c, DEFAULT_INFRA_PARAMS))
    b["criticality_10"] = params.map(lambda p: int(p[0]))
    b["service_radius_m"] = params.map(lambda p: int(p[1]))
    b["repair_complexity"] = params.map(lambda p: int(p[2]))

    pop_served_list: list[int] = []
    for (x, y), radius, own_pop in zip(xy_b, b["service_radius_m"], pop_arr):
        if radius > 0:
            idx = tree.query_ball_point([x, y], float(radius))
            served = float(pop_arr[idx].sum()) if idx else float(own_pop)
            pop_served_list.append(int(round(max(served, own_pop))))
        else:
            pop_served_list.append(int(round(own_pop)))
    b["pop_served"] = pop_served_list

    # Nearest shelter lookup (or fallback to nearest school/hospital/safe building if OSM has 0 tagged shelters)
    shelter_candidates = shelters.copy() if shelters is not None and not shelters.empty else gpd.GeoDataFrame()
    if shelter_candidates.empty:
        # Fallback: intact schools/hospitals/civic buildings can serve as emergency gathering points
        fallback = b[b["category"].isin(["school", "hospital", "kindergarten", "fire_station"])].copy()
        if not fallback.empty:
            fallback["geometry"] = fallback.geometry.representative_point()
            shelter_candidates = fallback[["name", "geometry"]].copy()

    nearest_names: list[str] = []
    nearest_dists: list[int] = []
    nearest_coords: list[list[float]] = []

    if not shelter_candidates.empty:
        sh_web = shelter_candidates.to_crs(CRS_WEB)
        sh_metric = shelter_candidates.to_crs(metric_crs)
        xy_s = np.column_stack([sh_metric.geometry.x.to_numpy(), sh_metric.geometry.y.to_numpy()])
        s_tree = cKDTree(xy_s)
        dists, idxs = s_tree.query(xy_b, k=1)
        sh_names = sh_web["name"].fillna("Укриття").astype(str).tolist()
        sh_lon = sh_web.geometry.x.to_numpy()
        sh_lat = sh_web.geometry.y.to_numpy()

        for d, idx in zip(dists, idxs):
            i = int(idx)
            nearest_names.append(sh_names[i] or "Укриття")
            nearest_dists.append(int(round(float(d))))
            nearest_coords.append([round(float(sh_lon[i]), 6), round(float(sh_lat[i]), 6)])
    else:
        for _ in range(len(b)):
            nearest_names.append("Укриття не позначено в OSM")
            nearest_dists.append(1200)
            nearest_coords.append([])

    b["nearest_shelter_name"] = nearest_names
    b["nearest_shelter_dist_m"] = nearest_dists
    b["nearest_shelter_coords"] = nearest_coords
    return b


def score_buildings_rts(
    buildings: gpd.GeoDataFrame,
    shelters: gpd.GeoDataFrame,
    metric_crs: str = "EPSG:32636",
) -> gpd.GeoDataFrame:
    """
    Expects columns `sar_score` (0..1), `sar_delta_db` (float), `optical_score` (0..1),
    `dnbr` (float), `cloud_masked` (bool) already attached from zonal stats.
    Computes Cloud-Adaptive Fused Damage + RTS (0..100) + `priority_tier` + `why` + `recommended_action`.
    """
    b = estimate_population(buildings, metric_crs=metric_crs)
    b = compute_pop_served_and_shelters(b, shelters, metric_crs=metric_crs)
    if b.empty:
        return b

    # 1. Cloud-Adaptive Fusion (Max-Complement: preserves pure SAR structural collapse & pure optical burns)
    cloud = b["cloud_masked"].astype(bool)
    sar_s = b["sar_score"].clip(0.0, 1.0).to_numpy(dtype=float)
    opt_s = b["optical_score"].clip(0.0, 1.0).to_numpy(dtype=float)
    area_arr = b["area_m2"].to_numpy(dtype=float)
    sar_abs_db = np.abs(b["sar_delta_db"].to_numpy(dtype=float))

    linear_clear = 0.55 * sar_s + 0.45 * opt_s
    clear_fused = 0.60 * np.maximum(sar_s, opt_s) + 0.40 * linear_clear
    cloudy_fused = 0.92 * sar_s + 0.08 * opt_s
    fused_raw = np.clip(np.where(cloud, cloudy_fused, clear_fused), 0.0, 1.0)

    # Sub-pixel reliability dampening (<120 m² is ~1 Sentinel pixel) applies only to non-critical small buildings,
    # NOT critical infrastructure (shelters, substations, water works often have compact OSM footprints).
    crit10 = b["criticality_10"].to_numpy(dtype=float)
    small_non_critical = (area_arr < 120.0) & (crit10 < 7.0)
    small_reliability = np.where(small_non_critical, 0.85, 1.0)
    fused = np.clip(fused_raw * small_reliability, 0.0, 1.0)
    b["fused_damage"] = np.round(fused, 3)

    b["sensor_mode"] = np.where(cloud, "SAR-Only All-Weather", "SAR + Optics Verified")
    agreement = 1.0 - np.abs(sar_s - opt_s)
    b["confidence"] = np.round(
        np.where(cloud, 0.70 + 0.22 * sar_s, 0.60 + 0.36 * agreement) * np.where(small_non_critical, 0.92, 1.0),
        2,
    )

    # 2. Normalized sub-scores
    infra_crit = (crit10 / 10.0).clip(0.0, 1.0)

    log_served = np.log1p(b["pop_served"].to_numpy(dtype=float))
    max_log = float(log_served.max()) if len(log_served) else 0.0
    exposure = (log_served / max_log) if max_log > 0 else np.zeros_like(log_served)

    # Distance to nearest shelter normalized against 1000m threshold
    access_vuln = np.clip(b["nearest_shelter_dist_m"].to_numpy(dtype=float) / 1000.0, 0.0, 1.0)

    b["infra_criticality"] = np.round(infra_crit, 3)
    b["exposure_score"] = np.round(exposure, 3)
    b["access_vulnerability"] = np.round(access_vuln, 3)

    # 3. Rapid Triage Score (RTS 0..100): damage-first + dual-sensor confirmation + severe SAR boost on critical/multi-story
    dual_confirmed = (~cloud) & (sar_s >= 0.35) & (opt_s >= 0.20)
    confirm_bonus = np.where(dual_confirmed & (crit10 >= 7.0), 10.0, np.where(dual_confirmed, 6.0, 0.0))
    severe_sar_high_consequence = (sar_abs_db >= 5.0) & (crit10 >= 7.0)
    structural_bonus = np.where(severe_sar_high_consequence, 5.0, 0.0)

    raw_rts = (
        100.0 * (0.55 * fused + 0.25 * infra_crit + 0.15 * exposure + 0.05 * access_vuln)
        + confirm_bonus
        + structural_bonus
    )
    gated_rts = np.where(fused < 0.22, np.minimum(raw_rts * (fused / 0.22), 24.0), raw_rts)
    b["rts_score"] = np.rint(np.clip(gated_rts, 0.0, 100.0)).astype(int)

    # 4. Priority tier (Critical >= 70), human-readable `why`, and recommended action
    tiers: list[str] = []
    whys: list[str] = []
    actions: list[str] = []

    for row in b.itertuples():
        rts = int(row.rts_score)
        if rts >= 70:
            tier = "critical"
            action = "Негайний виїзд ДСНС / аварійної бригади; перевірка завалів, мереж та евакуація."
        elif rts >= 50:
            tier = "high"
            action = "Пріоритетна інспекція (дрон / польова група) протягом 6 год; оцінка життєзабезпечення."
        elif rts >= 25:
            tier = "moderate"
            action = "Плановий огляд та фіксація пошкоджень для громади та фонду відбудови."
        else:
            tier = "low"
            action = "Ознак суттєвих структурних руйнувань не виявлено; моніторинг."

        tiers.append(tier)
        actions.append(action)

        cat_label = CATEGORY_LABELS_UK.get(row.category, row.category)
        why_str = (
            f"{cat_label} ({row.sensor_mode}): "
            f"SAR Δ={row.sar_delta_db:+.1f} dB, dNBR={row.dnbr:+.2f}; "
            f"критичність {row.criticality_10}/10; "
            f"у зоні впливу ≈{row.pop_served} осіб; "
            f"складність відновлення {row.repair_complexity}/5."
        )
        whys.append(why_str)

    b["priority_tier"] = tiers
    b["why"] = whys
    b["recommended_action"] = actions
    return b


def _round_geom_coords(obj: Any) -> Any:
    if isinstance(obj, float):
        return round(obj, 6)
    if isinstance(obj, (list, tuple)):
        return [_round_geom_coords(x) for x in obj]
    return obj


def building_gdf_to_feature_collection(buildings: gpd.GeoDataFrame) -> dict[str, Any]:
    """Serializes scored GeoDataFrame (EPSG:4326) to the exact VARTA GeoJSON contract."""
    b_web = buildings.to_crs(CRS_WEB) if buildings.crs and str(buildings.crs) != CRS_WEB else buildings
    features: list[dict[str, Any]] = []

    for idx, row in b_web.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        cent = geom.centroid
        geom_dict = dict(geom.__geo_interface__)
        geom_dict["coordinates"] = _round_geom_coords(geom_dict.get("coordinates"))
        cat = str(row.get("category", "building_other"))
        cat_label = CATEGORY_LABELS_UK.get(cat, cat)
        raw_name = str(row.get("name", "") or "").strip()
        display_name = raw_name if raw_name else f"{cat_label} #{idx + 1}"

        shelter_coords = row.get("nearest_shelter_coords")
        if not isinstance(shelter_coords, list):
            shelter_coords = []

        features.append(
            {
                "type": "Feature",
                "id": str(row.get("osm_id", f"b_{idx}")),
                "geometry": geom_dict,
                "properties": {
                    "osm_id": str(row.get("osm_id", f"b_{idx}")),
                    "name": display_name,
                    "category": cat,
                    "category_label": cat_label,
                    "rts_score": int(row.get("rts_score", 0)),
                    "priority_tier": str(row.get("priority_tier", "low")),
                    "sensor_mode": str(row.get("sensor_mode", "SAR + Optics Verified")),
                    "confidence": float(row.get("confidence", 0.8)),
                    "criticality_10": int(row.get("criticality_10", 3)),
                    "service_radius_m": int(row.get("service_radius_m", 0)),
                    "repair_complexity": int(row.get("repair_complexity", 2)),
                    "pop_served": int(row.get("pop_served", 0)),
                    "why": str(row.get("why", "")),
                    "metrics": {
                        "sar_delta_db": round(float(row.get("sar_delta_db", 0.0)), 2),
                        "sar_score": round(float(row.get("sar_score", 0.0)), 3),
                        "dnbr": round(float(row.get("dnbr", 0.0)), 3),
                        "optical_score": round(float(row.get("optical_score", 0.0)), 3),
                        "fused_damage": round(float(row.get("fused_damage", 0.0)), 3),
                        "infra_criticality": round(float(row.get("infra_criticality", 0.3)), 3),
                        "exposure_score": round(float(row.get("exposure_score", 0.0)), 3),
                        "access_vulnerability": round(float(row.get("access_vulnerability", 0.0)), 3),
                        "cloud_masked": bool(row.get("cloud_masked", False)),
                    },
                    "footprint_area_m2": round(float(row.get("area_m2", 0.0)), 1),
                    "est_levels": int(row.get("levels_est", 1)),
                    "est_people": int(round(float(row.get("pop_est", 0.0)))),
                    "centroid": [round(float(cent.x), 6), round(float(cent.y), 6)],
                    "nearest_shelter": {
                        "name": str(row.get("nearest_shelter_name", "Укриття")),
                        "distance_m": int(row.get("nearest_shelter_dist_m", 0)),
                        "coordinates": shelter_coords,
                    },
                    "recommended_action": str(row.get("recommended_action", "")),
                },
            }
        )

    # Sort descending by rts_score so top priorities appear first
    features.sort(key=lambda f: f["properties"]["rts_score"], reverse=True)
    return {"type": "FeatureCollection", "features": features}

