"""Service layer for loading cached AOI datasets cleanly from data/processed/."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from pipeline.config import CRITICAL_INFRA_CATEGORIES, PROCESSED_DIR


def _aoi_dir(aoi_id: str) -> Path:
    safe_id = Path(aoi_id).name
    target = PROCESSED_DIR / safe_id
    if not target.exists() or not (target / "summary.json").exists():
        raise HTTPException(status_code=404, detail=f"AOI '{aoi_id}' not found in processed cache.")
    return target


def list_aois(include_mock: bool = False) -> list[dict[str, Any]]:
    if not PROCESSED_DIR.exists():
        return []
    items: list[dict[str, Any]] = []
    for child in sorted(PROCESSED_DIR.iterdir()):
        summary_path = child / "summary.json"
        if not child.is_dir() or not summary_path.exists():
            continue
        with summary_path.open("r", encoding="utf-8") as f:
            s = json.load(f)
        kpis = s.get("kpis", {})
        items.append(
            {
                "id": s["id"],
                "name": s["name"],
                "region": s.get("region", "Ukraine"),
                "center": s["center"],
                "zoom": s.get("zoom", 14.3),
                "before_period": s.get("before_period", ""),
                "after_period": s.get("after_period", ""),
                "critical_count": int(kpis.get("critical_count", 0)),
                "total_buildings": int(kpis.get("total_buildings", 0)),
                "is_live": bool(s.get("is_live", False)),
                "is_mock": bool(s.get("is_mock", False)),
            }
        )

    real_items = [x for x in items if not x["is_mock"]]
    if real_items and not include_mock:
        return sorted(real_items, key=lambda x: x["id"])

    items.sort(key=lambda x: (x["is_mock"], x["id"]))
    return items


def load_summary(aoi_id: str) -> dict[str, Any]:
    path = _aoi_dir(aoi_id) / "summary.json"
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_buildings(
    aoi_id: str,
    tier: str | None = None,
    category: str | None = None,
    group: str | None = None,
    min_rts: int | None = None,
) -> dict[str, Any]:
    path = _aoi_dir(aoi_id) / "buildings.geojson"
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"buildings.geojson missing for '{aoi_id}'.")
    with path.open("r", encoding="utf-8") as f:
        fc = json.load(f)

    if tier or category or group or min_rts is not None:
        filtered = []
        for feat in fc.get("features", []):
            p = feat.get("properties", {})
            if tier and p.get("priority_tier") != tier:
                continue
            if category and p.get("category") != category:
                continue
            if group == "infra" and p.get("category") not in CRITICAL_INFRA_CATEGORIES:
                continue
            if group == "residential" and p.get("category") not in {"residential_multi", "residential_house"}:
                continue
            if min_rts is not None and int(p.get("rts_score", 0)) < min_rts:
                continue
            filtered.append(feat)
        return {"type": "FeatureCollection", "features": filtered}
    return fc


def load_shelters(aoi_id: str) -> dict[str, Any]:
    path = _aoi_dir(aoi_id) / "shelters.geojson"
    if not path.exists():
        return {"type": "FeatureCollection", "features": []}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)
