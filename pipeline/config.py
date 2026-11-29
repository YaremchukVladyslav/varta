"""
Central configuration for the VARTA geospatial pipeline:
AOI presets, critical infrastructure parameters, OSM tag rules, and scoring constants.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
PROCESSED_DIR = DATA_DIR / "processed"
SMOKE_TEST_DIR = DATA_DIR / "smoke_test"

CRS_WEB = "EPSG:4326"
CRS_METRIC_KYIV = "EPSG:32636"     # UTM 36N (Kyiv / Borodianka)
CRS_METRIC_KHARKIV = "EPSG:32637"  # UTM 37N (Kharkiv)

MPC_STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
]


@dataclass(frozen=True)
class AOIConfig:
    id: str
    name: str
    region: str
    bbox: tuple[float, float, float, float]  # (west, south, east, north)
    before_range: str                        # "YYYY-MM-DD/YYYY-MM-DD"
    after_range: str
    metric_crs: str
    zoom: float = 14.3

    @property
    def center(self) -> list[float]:
        w, s, e, n = self.bbox
        return [round((w + e) / 2.0, 6), round((s + n) / 2.0, 6)]

    @property
    def bounds(self) -> list[list[float]]:
        w, s, e, n = self.bbox
        return [[w, s], [e, n]]


AOI_PRESETS: dict[str, AOIConfig] = {
    "borodianka_2022": AOIConfig(
        id="borodianka_2022",
        name="Бородянка (Київська обл.)",
        region="Kyiv Oblast, Ukraine",
        bbox=(29.905, 50.635, 29.950, 50.662),
        before_range="2021-04-01/2021-06-15",
        after_range="2022-04-01/2022-06-15",
        metric_crs=CRS_METRIC_KYIV,
        zoom=14.4,
    ),
    "kharkiv_saltivka_2022": AOIConfig(
        id="kharkiv_saltivka_2022",
        name="Харків — Північна Салтівка",
        region="Kharkiv Oblast, Ukraine",
        bbox=(36.340, 50.022, 36.390, 50.052),
        before_range="2021-04-15/2021-06-30",
        after_range="2022-04-15/2022-06-30",
        metric_crs=CRS_METRIC_KHARKIV,
        zoom=14.3,
    ),
}

# ---------------------------------------------------------------------------
# Critical infrastructure parameters
# category -> (criticality 1..10, service_radius_m, repair_complexity 1..5)
# ---------------------------------------------------------------------------
INFRA_PARAMS: dict[str, tuple[int, int, int]] = {
    "power_substation": (10, 800, 4),
    "power_plant": (10, 3000, 5),
    "heat_plant": (9, 1500, 5),
    "boiler": (8, 700, 3),
    "water_works": (9, 1200, 4),
    "water_tower": (7, 1000, 3),
    "hospital": (10, 2000, 4),
    "clinic": (6, 1000, 2),
    "fire_station": (8, 2000, 2),
    "police": (5, 1500, 2),
    "school": (6, 600, 3),
    "kindergarten": (6, 500, 2),
    "university": (4, 800, 3),
    "railway_station": (6, 1500, 4),
    "shelter": (8, 400, 1),
    "bunker": (8, 400, 1),
    "fuel": (3, 500, 2),
    "supermarket": (3, 500, 2),
    "pharmacy": (4, 500, 1),
    # Residential & general building fallback classes
    "residential_multi": (7, 0, 4),
    "residential_house": (4, 0, 2),
    "commercial": (4, 0, 2),
    "building_other": (3, 0, 2),
}
DEFAULT_INFRA_PARAMS: tuple[int, int, int] = (3, 0, 2)

CATEGORY_LABELS_UK: dict[str, str] = {
    "power_substation": "Електропідстанція",
    "power_plant": "Електростанція",
    "heat_plant": "ТЕЦ / Теплоцентраль",
    "boiler": "Котельня",
    "water_works": "Водоканал / Насосна станція",
    "water_tower": "Водонапірна вежа",
    "hospital": "Лікарня",
    "clinic": "Поліклініка / Амбулаторія",
    "fire_station": "Пожежна частина (ДСНС)",
    "police": "Відділок поліції",
    "school": "Школа / Ліцей",
    "kindergarten": "Дитячий садок",
    "university": "ВНЗ / Коледж",
    "railway_station": "Залізнична станція",
    "shelter": "Укриття",
    "bunker": "Бомбосховище",
    "fuel": "АЗС",
    "supermarket": "Супермаркет / Продукти",
    "pharmacy": "Аптека",
    "residential_multi": "Багатоквартирний будинок",
    "residential_house": "Приватний житловий будинок",
    "commercial": "Комерційна / громадська будівля",
    "building_other": "Інша будівля / споруда",
}

# Strict AND-filter rules for OSM tags.
# Each category maps to a list of rule dicts; a feature matches if any rule dict matches all its key-value pairs.
INFRA_TAG_RULES: dict[str, list[dict[str, str | tuple[str, ...]]]] = {
    "heat_plant": [
        {"power": "plant", "plant:source": ("gas", "coal", "district_heating", "oil")},
        {"building": "industrial", "industrial": "heat"},
    ],
    "power_plant": [{"power": "plant"}],
    "power_substation": [{"power": "substation"}],
    "boiler": [
        {"man_made": "boiler"},
        {"building": "service", "service": "heating"},
        {"building": "boiler_house"},
    ],
    "hospital": [{"amenity": "hospital"}],
    "clinic": [{"amenity": ("clinic", "doctors")}],
    "fire_station": [{"amenity": "fire_station"}],
    "police": [{"amenity": "police"}],
    "water_works": [{"man_made": ("water_works", "pumping_station")}],
    "water_tower": [{"man_made": "water_tower"}],
    "school": [{"amenity": "school"}],
    "kindergarten": [{"amenity": "kindergarten"}],
    "university": [{"amenity": ("university", "college")}],
    "railway_station": [{"railway": ("station", "halt")}],
    "shelter": [
        {"amenity": "shelter"},
        {"social_facility": "shelter"},
        {"emergency": "assembly_point"},
    ],
    "bunker": [{"building": "bunker"}, {"military": "bunker"}],
    "fuel": [{"amenity": "fuel"}],
    "supermarket": [{"shop": "supermarket"}],
    "pharmacy": [{"amenity": "pharmacy"}],
}

# Residential population estimation heuristics
RES_SHARE: dict[str, float] = {
    "apartments": 1.0,
    "residential": 1.0,
    "house": 1.0,
    "detached": 1.0,
    "semidetached_house": 1.0,
    "terrace": 1.0,
    "dormitory": 1.0,
    "yes": 0.6,
}

DEFAULT_LEVELS: dict[str, int] = {
    "apartments": 9,
    "residential": 5,
    "house": 1,
    "detached": 1,
    "semidetached_house": 2,
    "terrace": 2,
    "dormitory": 5,
    "yes": 3,
}

M2_PER_PERSON = 30.0

CRITICAL_INFRA_CATEGORIES = {
    "power_substation", "power_plant", "heat_plant", "boiler",
    "water_works", "water_tower", "hospital", "clinic",
    "fire_station", "police", "school", "kindergarten",
    "university", "railway_station", "shelter", "bunker",
    "fuel", "supermarket", "pharmacy",
}

