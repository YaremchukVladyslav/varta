"""
Overpass API client for downloading OSM building footprints,
critical infrastructure (with strict AND tag matching), and civil shelters.
"""

from __future__ import annotations

import time
from typing import Any

import geopandas as gpd
import requests
from shapely.geometry import Point, Polygon

from pipeline.config import (
    CRS_WEB,
    INFRA_TAG_RULES,
    OVERPASS_ENDPOINTS,
)


def _rule_matches(tags: dict[str, Any], rule: dict[str, str | tuple[str, ...]]) -> bool:
    """Returns True only if ALL key/value conditions in `rule` match `tags` (strict AND)."""
    for key, expected in rule.items():
        val = tags.get(key)
        if val is None:
            return False
        if isinstance(expected, tuple):
            if val not in expected:
                return False
        else:
            if val != expected:
                return False
    return True


NON_RES_COMMERCIAL_KEYWORDS = (
    "магазин", "кафе", "управління", "фонд", "газета", "офіс", "тц",
    "автомойка", "автомийка", "мангал", "ринок", "базар", "банк",
    "ресторан", "бар", "готель", "клуб", "аптека", "пошта", "кінотеатр",
    "бібліотека", "музей", "адміністрац", "рада", "суд", "торгов",
    "office", "shop", "mall", "cafe", "club", "market", "bank", "hotel",
)

NON_RES_INDUSTRIAL_KEYWORDS = (
    "депо", "завод", "склад", "гараж", "ангар", "цех", "фабрик",
    "термінал", "сто", "шиномонтаж", "кооператив", "гк", "агк",
    "парашут", "елеватор", "база", "майстерн", "підприємств",
    "depot", "factory", "warehouse", "garage", "hangar", "industrial",
)


def _has_keyword(text: str, keywords: tuple[str, ...]) -> bool:
    if not text:
        return False
    low = text.lower()
    # Match whole word for very short tokens like "тц", "гк", "агк", "сто", "бар"
    tokens = set(
        low.replace('"', " ").replace("«", " ").replace("»", " ")
        .replace(",", " ").replace(".", " ").replace("-", " ").split()
    )
    for kw in keywords:
        if len(kw) <= 3:
            if kw in tokens:
                return True
        elif kw in low:
            return True
    return False


def classify_osm_tags(tags: dict[str, Any], area_m2: float = 0.0) -> tuple[str, bool]:
    """
    Classifies an OSM element into a VARTA category.
    Returns (category, is_critical_infra).
    Guards against misclassifying large non-residential `building=yes` footprints as apartments.
    """
    for category, rules in INFRA_TAG_RULES.items():
        if any(_rule_matches(tags, rule) for rule in rules):
            return category, True

    btype = str(tags.get("building", "")).lower()
    name_text = " ".join(
        str(tags.get(k, "") or "")
        for k in ("name:uk", "name", "description", "industrial", "office", "shop", "craft", "amenity", "leisure")
    ).strip()

    explicit_res_multi = btype in {"apartments", "dormitory"}
    explicit_res_house = btype in {"house", "detached", "semidetached_house", "terrace"}

    if explicit_res_multi:
        return "residential_multi", False
    if explicit_res_house:
        return "residential_house", False

    # Non-residential explicit building types or keyword / footprint guards for building=yes
    if btype in {"industrial", "warehouse", "garages", "garage", "shed", "service", "barn", "farm_auxiliary", "manufacture", "hangar"}:
        return "building_other", False
    if btype in {"commercial", "retail", "office", "public", "civic", "kiosk", "sports_hall", "train_station"} or tags.get("shop") or tags.get("office"):
        return "commercial", False

    if _has_keyword(name_text, NON_RES_INDUSTRIAL_KEYWORDS):
        return "building_other", False
    if _has_keyword(name_text, NON_RES_COMMERCIAL_KEYWORDS):
        return "commercial", False

    # Huge footprint (> 6000 m²) without explicit building=apartments is industrial/depot/mall, never residential
    if area_m2 > 6000.0:
        return "building_other", False

    if btype == "residential":
        return ("residential_multi", False) if area_m2 >= 400.0 else ("residential_house", False)

    if btype == "yes":
        if 400.0 <= area_m2 <= 6000.0:
            return "residential_multi", False
        if 45.0 <= area_m2 < 400.0:
            return "residential_house", False

    return "building_other", False


def _query_overpass(query: str, timeout: int = 90) -> dict[str, Any]:
    last_err: Exception | None = None
    headers = {"User-Agent": "VARTA-CASSINI-Hackathon/1.0 (crisis-response-research)"}
    for endpoint in OVERPASS_ENDPOINTS:
        for attempt in range(2):
            try:
                resp = requests.post(
                    endpoint,
                    data={"data": query},
                    headers=headers,
                    timeout=timeout,
                )
                if resp.status_code == 200:
                    return resp.json()
                last_err = RuntimeError(f"Overpass HTTP {resp.status_code} from {endpoint}")
            except Exception as exc:
                last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"All Overpass endpoints failed: {last_err}")


def _build_polygon_from_geom(geom_nodes: list[dict[str, float]]) -> Polygon | None:
    if not geom_nodes or len(geom_nodes) < 4:
        return None
    coords = [(pt["lon"], pt["lat"]) for pt in geom_nodes]
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    try:
        poly = Polygon(coords)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or not isinstance(poly, Polygon):
            return None
        return poly
    except Exception:
        return None


def fetch_osm_layers(
    bbox: tuple[float, float, float, float],
    metric_crs: str = "EPSG:32636",
) -> dict[str, gpd.GeoDataFrame]:
    """
    Downloads buildings (polygons), critical infrastructure (points + polygons),
    and shelters (points) within bbox=(west, south, east, north) using a single Overpass query.
    """
    west, south, east, north = bbox
    bbox_str = f"{south},{west},{north},{east}"

    # Single compact Overpass QL query (strict AND filters for multi-tag items like boiler/heat_plant)
    query = f"""
    [out:json][timeout:60];
    (
      way["building"]({bbox_str});
      node["amenity"~"hospital|clinic|doctors|school|kindergarten|university|college|fire_station|police|shelter|fuel|pharmacy"]({bbox_str});
      way["amenity"~"hospital|clinic|doctors|school|kindergarten|university|college|fire_station|police|shelter|fuel|pharmacy"]({bbox_str});
      node["power"~"substation|plant"]({bbox_str});
      way["power"~"substation|plant"]({bbox_str});
      node["man_made"~"water_works|pumping_station|water_tower|boiler"]({bbox_str});
      way["man_made"~"water_works|pumping_station|water_tower|boiler"]({bbox_str});
      node["railway"~"station|halt"]({bbox_str});
      way["railway"~"station|halt"]({bbox_str});
      node["shop"="supermarket"]({bbox_str});
      way["shop"="supermarket"]({bbox_str});
      node["building"="bunker"]({bbox_str});
      node["emergency"="assembly_point"]({bbox_str});
    );
    out body geom;
    """

    payload = _query_overpass(query)
    elements = payload.get("elements", [])

    building_rows: list[dict[str, Any]] = []
    infra_rows: list[dict[str, Any]] = []
    shelter_rows: list[dict[str, Any]] = []
    seen_buildings: set[str] = set()
    seen_infra: set[str] = set()

    for el in elements:
        el_type = el.get("type")
        el_id = f"{el_type}/{el.get('id')}"
        tags = el.get("tags") or {}

        poly: Polygon | None = None
        point: Point | None = None

        if el_type == "way" and "geometry" in el:
            poly = _build_polygon_from_geom(el["geometry"])
            if poly is not None:
                point = poly.representative_point()
        elif el_type == "node" and "lat" in el and "lon" in el:
            point = Point(el["lon"], el["lat"])

        category, is_infra = classify_osm_tags(tags)

        # Building polygon layer
        if poly is not None and "building" in tags and el_id not in seen_buildings:
            seen_buildings.add(el_id)
            name = (
                tags.get("name:uk")
                or tags.get("name")
                or _format_address(tags)
                or ""
            )
            building_rows.append(
                {
                    "osm_id": el_id,
                    "name": name,
                    "building": tags.get("building", "yes"),
                    "building:levels": tags.get("building:levels"),
                    "height": tags.get("height"),
                    "amenity": tags.get("amenity", ""),
                    "power": tags.get("power", ""),
                    "man_made": tags.get("man_made", ""),
                    "shop": tags.get("shop", ""),
                    "addr_street": tags.get("addr:street", ""),
                    "addr_housenumber": tags.get("addr:housenumber", ""),
                    "raw_category": category,
                    "is_critical_infra": is_infra,
                    "geometry": poly,
                }
            )

        # Critical infrastructure point layer (includes both node and polygon-derived infra)
        if is_infra and point is not None and el_id not in seen_infra:
            seen_infra.add(el_id)
            infra_name = tags.get("name:uk") or tags.get("name") or _format_address(tags) or category
            infra_rows.append(
                {
                    "osm_id": el_id,
                    "name": infra_name,
                    "category": category,
                    "geometry": point,
                }
            )
            if category in {"shelter", "bunker"}:
                shelter_rows.append(
                    {
                        "osm_id": el_id,
                        "name": infra_name if infra_name != category else "Укриття",
                        "category": category,
                        "geometry": point,
                    }
                )

    buildings_gdf = _make_gdf(building_rows, CRS_WEB)
    if not buildings_gdf.empty:
        areas = buildings_gdf.to_crs(metric_crs).geometry.area
        buildings_gdf["area_m2"] = areas.round(1)
        # Re-classify with exact metric area AND full name/tag guards
        reclassified = [
            classify_osm_tags(
                {
                    "name": row["name"],
                    "building": row["building"],
                    "amenity": row["amenity"] or None,
                    "power": row["power"] or None,
                    "man_made": row["man_made"] or None,
                    "shop": row["shop"] or None,
                },
                area_m2=float(row["area_m2"]),
            )
            for _, row in buildings_gdf.iterrows()
        ]
        buildings_gdf["category"] = [c for c, _ in reclassified]
        buildings_gdf["is_critical_infra"] = [flag for _, flag in reclassified]
        # Preserve infra category if detected on full tags (e.g. plant:source / service)
        mask_orig_infra = buildings_gdf["raw_category"].isin(INFRA_TAG_RULES.keys())
        buildings_gdf.loc[mask_orig_infra, "category"] = buildings_gdf.loc[mask_orig_infra, "raw_category"]
        buildings_gdf.loc[mask_orig_infra, "is_critical_infra"] = True
        buildings_gdf = buildings_gdf.drop(columns=["raw_category"])
    else:
        buildings_gdf["area_m2"] = []
        buildings_gdf["category"] = []

    infra_gdf = _make_gdf(infra_rows, CRS_WEB)
    shelters_gdf = _make_gdf(shelter_rows, CRS_WEB)

    return {
        "buildings": buildings_gdf,
        "infrastructure": infra_gdf,
        "shelters": shelters_gdf,
    }


def _format_address(tags: dict[str, Any]) -> str:
    street = tags.get("addr:street", "")
    num = tags.get("addr:housenumber", "")
    if street and num:
        return f"{street}, {num}"
    return street or ""


def _make_gdf(rows: list[dict[str, Any]], crs: str) -> gpd.GeoDataFrame:
    if not rows:
        return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=crs)
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=crs)

