# VARTA — Verified All-Weather Rapid Triage & Assessment

**12th CASSINI Hackathon · Challenge 2: Space-Enabled Crisis Response and Civil Resilience**

VARTA is an automated post-strike and disaster triage web platform built on open **Copernicus Sentinel-1 SAR**, **Sentinel-2 L2A**, **OpenStreetMap**, and **Galileo-compatible WGS84/GTRF** coordinates. It screens entire urban districts in **65–82 seconds** after satellite acquisition and ranks every building from `0` to `100` (**Rapid Triage Score, RTS**) by combining physical structural damage, infrastructure criticality, dependent population within utility service radii, and distance to civil shelters.

### Operational Scope

Traditional international crisis mapping workflows (such as UNOSAT or Copernicus EMS Rapid Mapping) rely on manual analyst interpretation and typically take **2–5 days** to publish damage maps, while optical satellites alone are blinded by night, cloud cover, and fire smoke. VARTA automates the initial regional screening step so emergency headquarters (DSNS, municipalities, utility operators, and humanitarian teams) can see within minutes which multi-story residential blocks, hospitals, water pumping stations, or substations require first-response crews or targeted drone inspection.

VARTA is **not** a replacement for emergency 101/112 dispatch on isolated single-building incidents and does **not** provide real-time video; open Sentinel missions operate at **10 m/pixel** spatial resolution with multi-day revisit intervals.

---

## EU Space & Geospatial Data Sources

1. **Copernicus Sentinel-1 RTC (`sentinel-1-rtc`):** C-band Synthetic Aperture Radar (`VV` and `VH` polarizations, Radiometrically Terrain Corrected) read via windowed Cloud-Optimized GeoTIFFs onto a `10 m` grid. Strict orbit matching (`sat:orbit_state` and `sat:relative_orbit`) and 3-scene pre/post median composites suppress speckle noise and viewing-geometry artifacts, detecting wall/roof collapse and debris day or night through clouds and smoke.
2. **Copernicus Sentinel-2 L2A (`sentinel-2-l2a`):** 6 surface-reflectance bands (`B02, B03, B04, B08, B11, B12`, accounting for the ESA Processing Baseline `>= 04.00` `-1000 DN` offset) plus the **Scene Classification Layer (`SCL`)** for exact per-AOI cloud/shadow masking (`SCL` classes `0, 1, 3, 8, 9, 10`). Pre-event and post-event optical composites are sub-pixel co-registered via phase correlation to compensate for pre-2022 ESA baseline geolocation shifts.
3. **OpenStreetMap (Overpass API):** Building footprints (`building=*`), civil protection shelters, and **19 critical/social infrastructure categories** (`hospital`, `power_plant`, `power_substation`, `heat_plant`, `water_works`, `boiler`, `fire_station`, `water_tower`, `shelter`, `bunker`, `school`, `kindergarten`, `clinic`, `railway_station`, `police`, `university`, `pharmacy`, `fuel`, `supermarket`) matched with strict `AND` tag rules and industrial/commercial footprint guards.
4. **Galileo Navigation Compatibility (`WGS84 / GTRF`):** Building and shelter centroids are exported at 6-decimal precision (`~0.11 m`) in `EPSG:4326` (aligned with the Galileo Terrestrial Reference Frame) for direct use in field receivers supporting **Galileo OSNMA** anti-spoofing authentication and **Galileo HAS** high-accuracy positioning.

---

## Methodology & Rapid Triage Score (RTS 0–100)

For each OSM building polygon buffered by `+6 m` in metric UTM (`EPSG:32636` / `EPSG:32637`), VARTA extracts 85th-percentile SAR and optical anomaly scores:

- **SAR structural score (`S_sar`):** 3×3 median-filtered `VV`/`VH` log-ratio in dB (`M_sar = 0.65 * |ΔVV_dB| + 0.35 * |ΔVH_dB|`), linearly scaled between a `1.2 dB` noise floor and `5.2 dB`.
- **Optical burn/debris score (`S_opt`):** weighted combination of `dNBR` (`62%`) and 6-band spectral RMSE (`38%`), multiplied by a `0.35` vegetation suppression factor where both pre- and post-event `NDVI > 0.45`.
- **Cloud-Adaptive Max-Complement Fusion (`D_fused`):**
  - Clear sky (`cloud_masked == False`): `0.60 * max(S_sar, S_opt) + 0.40 * (0.55 * S_sar + 0.45 * S_opt)` so structural collapse without fire (or roof fire without wall collapse) is preserved.
  - Obscured by clouds/smoke (`cloud_masked == True`): shifts automatically to `0.92 * S_sar + 0.08 * S_opt`.
  - Non-critical footprints `< 120 m²` receive a `0.85` sub-pixel reliability factor; agricultural fields outside a `+45 m` urban building buffer are masked out.
- **Population & Service Exposure (`cKDTree`):** Resident counts are estimated from floor area and levels (`30 m²` per person, zeroed for industrial/commercial structures). A metric `scipy.spatial.cKDTree` sums all residents within each critical facility's service radius (`400–3000 m` -> `pop_served`) and locates the nearest shelter (`dist_shelter_m`).

```text
RTS_raw = 100 * (0.55 * D_fused + 0.25 * C_infra + 0.15 * P_exp + 0.05 * A_acc)
        + B_confirm + B_struct
```

- `B_confirm`: `+10` (for `criticality >= 7`) or `+6` when both SAR (`>= 0.35`) and optical (`>= 0.20`) confirm damage under clear skies.
- `B_struct`: `+5` when `|SAR Δ| >= 5.0 dB` on high-criticality structures (`criticality >= 7`).
- **Damage Gate:** if `D_fused < 0.22`, `RTS` is capped at `<= 24` so intact hospitals or substations are never flagged as damaged.
- **Priority Tiers:** `Critical` (`70–100`), `High` (`50–69`), `Moderate` (`25–49`), `Low` (`0–24`).

---

## Validation on 2022 Ground-Truth Districts

Both benchmark districts are processed from real Copernicus archives via Microsoft Planetary Computer STAC API and cached in `data/processed/` for instant inspection:

| Metric | Borodianka (`borodianka_2022`) | Kharkiv — Northern Saltivka (`kharkiv_saltivka_2022`) |
| :--- | :--- | :--- |
| **Bounding Box (WGS84)** | `[29.905, 50.635, 29.950, 50.662]` | `[36.340, 50.022, 36.390, 50.052]` |
| **Pipeline Runtime** | `81.5 s` | `64.9 s` |
| **Buildings Assessed (OSM)** | `1,788` | `1,624` |
| **Critical / High / Moderate** | `5` / `27` / `233` | `19` / `151` / `467` |
| **Est. Residents in Crit + High** | `2,881` | `29,574` |
| **Peak Service-Zone Impact (`pop_served`)** | `1,695` | `106,065` |
| **Sentinel-1 RTC Orbit (3+3 scenes)** | `descending`, rel. orbit `109` | `ascending`, rel. orbit `43` |
| **Sentinel-2 Before Scene** | `S2B_MSIL2A_20210510T090549_R050_T35UQS_20210511T111052` | `S2A_MSIL2A_20210625T083601_R064_T37UCR_20210626T040136` |
| **Sentinel-2 After Scene** | `S2B_MSIL2A_20220512T085559_R007_T35UPS_20240614T105815` | `S2B_MSIL2A_20220506T083559_R064_T37UCR_20240612T225239` |

Without manual labels, the pipeline ranks documented strike sites at the top of both districts — including collapsed residential blocks along **Tsentralna St. 228 & 361** and **School No. 1** (`RTS 79`) in Borodianka, as well as **Rodnyky residential complex** (`RTS 90`, `SAR Δ +10.55 dB`), **Nataliia Uzhvii St. 60** (`RTS 88`, `SAR Δ -8.07 dB`), **Metrobudivnykiv St. 25-A water pumping station** (`RTS 76`, `42,275` residents served), and **Substation #408** (`RTS 66`, `23,639` served) in Northern Saltivka.

---

## Web Interface & Field Exports

- **Three synchronized map modes:** `Damage Map` (high-resolution reference streets with 3D damaged building extrusions, heatmap, and top-5 numbered pins), `Satellite 2021 / 2022` (true `10 m/px` Sentinel-2 L2A before/after split comparison), and `Radar (Through Clouds)` (all-weather Sentinel-1 backscatter anomalies).
- **Live triage filtering:** instant filtering across `All`, `Critical`, `Infra` (19 utility/medical/civic categories), and `Housing` with real-time KPI recalculation.
- **Explainable building inspector:** factor breakdown (`Radar structural change`, `Optical fire / debris signature`, `Facility importance`, `People in impact zone`), raw `SAR Δ` (dB) and `dNBR` values, dashed route line to the nearest civil shelter, and one-click Galileo/WGS84 coordinate copy.
- **Field-ready exports:** server-generated 2-page **PDF Situation Report** (~200 KB, full Ukrainian/English Unicode support, optical before/after previews, top-10 target table, and official Copernicus Granule IDs) plus **GeoJSON export** for QGIS / ArcGIS.

---

## Repository Structure

```text
├── pipeline/                  # Offline/CLI Copernicus + OSM processing pipeline
│   ├── config.py              # AOI presets, 19 infrastructure classes, strict AND tag rules
│   ├── fetch_satellite.py     # Windowed Sentinel-1 RTC & Sentinel-2 L2A COG reader
│   ├── fetch_osm.py           # Overpass API client + industrial/commercial footprint guards
│   ├── change_detection.py    # SAR log-ratio, dNBR, SCL cloud mask, +6m zonal stats
│   ├── scoring.py             # Population model, cKDTree exposure, RTS (0-100)
│   ├── render_overlays.py     # Sub-pixel co-registered RGB & +45m urban-masked PNGs
│   ├── refresh_optical_rgb.py # Utility to re-render optical RGB overlays from Scene IDs
│   └── run_analysis.py        # End-to-end CLI runner writing data/processed/{aoi_id}/
├── backend/                   # FastAPI server + ReportLab PDF SitRep generator
│   ├── main.py                # REST API endpoints, GZip compression, static hosting
│   ├── services.py            # Cache loader and server-side building filters
│   ├── schemas.py             # Pydantic response models
│   ├── pdf_report.py          # 2-page Situation Report PDF builder (DejaVuSans TTF)
│   └── fonts/                 # Bundled Unicode TTF fonts for Ukrainian/English PDFs
├── frontend/                  # Zero-build MapLibre GL JS + Vanilla ES6 web interface
│   ├── index.html             # Layout, KPI sidebar, inspector drawer, guided tour
│   ├── css/styles.css         # Dark GIS styling (#111316)
│   └── js/                    # Dual-map split controller (map.js), UI (ui.js), state (app.js)
├── data/processed/            # Precomputed real Copernicus/OSM caches (Borodianka & Kharkiv)
├── requirements-web.txt       # Lightweight web/PDF runtime dependencies (Render cloud deploy)
├── requirements.txt           # Full geospatial dependencies (for re-running pipeline/)
├── render.yaml                # Render.com web service configuration
└── Dockerfile                 # Container definition for Docker deployments
```

---

## Deployment & Local Setup

### Cloud Deployment (Render.com)

The live web application is hosted on **Render** as a Python 3 web service serving the precomputed Copernicus/OSM caches (`data/processed/`) and generating PDF Situation Reports on demand:

- **Build Command:** `pip install -r requirements-web.txt`
- **Start Command:** `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
- *(Note: on Render's free instance tier, an idle container sleeps after 15 minutes of inactivity and takes ~30–40 seconds to wake on the first request; subsequent interactions and GZipped map loads take `< 0.4 s`.)*

### Run Locally (Web Server Only — ~10s Install)

Requires Python `3.11+` and zero external API keys:

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-web.txt

uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser.

### Re-run the Full Satellite & OSM Pipeline from Scratch (Optional)

Installs the full scientific geospatial stack (`rasterio`, `geopandas`, `scipy`, `pystac-client`, `planetary-computer`) and recomputes both districts from live STAC and Overpass archives (`~65–82 s` per district):

```bash
pip install -r requirements.txt
python -m pipeline.run_analysis --aoi borodianka_2022
python -m pipeline.run_analysis --aoi kharkiv_saltivka_2022
```

### REST API Endpoints

- `GET /api/v1/health` — service health check and available AOI IDs
- `GET /api/v1/aois` — configured districts and critical building counts
- `GET /api/v1/aois/{aoi_id}/summary` — KPIs, bounding box, overlay URLs, and Copernicus Scene IDs
- `GET /api/v1/aois/{aoi_id}/buildings?tier=&category=&group=&min_rts=` — ranked GeoJSON `FeatureCollection`
- `GET /api/v1/aois/{aoi_id}/shelters` — civil protection shelters GeoJSON
- `GET /api/v1/aois/{aoi_id}/export.geojson` — downloadable GeoJSON for QGIS / ArcGIS
- `GET /api/v1/aois/{aoi_id}/report.pdf` — generated 2-page PDF Situation Report with Galileo WGS84 coordinates

---

## Limitations & Next Steps

- **Current MVP constraints:** `10 m` Sentinel resolution detects major structural collapse and roof fires rather than window/facade shrapnel damage; open Sentinel revisit takes several days per identical orbit; population estimates depend on OpenStreetMap tag completeness where municipal registries are unavailable.
- **Post-hackathon roadmap:**
  1. District-level pilot deployment for high-density infrastructure zones in **Kyiv** (Sviatoshynskyi and Solomianskyi districts).
  2. Hybrid dispatcher mode combining immediate manual strike-point `cKDTree` impact estimation with automated post-overpass satellite verification.
  3. Commercial sub-meter SAR integration (e.g., ICEYE via STAC) in a **Tip & Cue** workflow triggered on high-RTS clusters, paired with official municipal shelter and damaged-property registries.
 

## 👨‍💻 Team — R&D CIT KAI

Developed by the **Student Research Society of the Department of Computer Information Technologies**, Faculty of Computer Science and Technology, **NU KAI** (Ukraine).

- **Mykola Kravchenko** [@nic_k] — Team Owner
- **Vladyslav Yaremchuk** [@yaremchuk_vladyslav]
- **Egor Serdiuk** [@\_ehor\_]

---

## 📄 License

Distributed under the MIT License. See `LICENSE` for more information.
