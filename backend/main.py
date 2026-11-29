"""
VARTA FastAPI backend.
Serves AOI data endpoints, GeoJSON exports, PDF Situation Reports (ReportLab),
processed Copernicus raster overlays, and the MapLibre GL JS web client.
"""

from __future__ import annotations

import json

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from backend.pdf_report import build_sitrep_pdf
from backend.schemas import AOIListResponse, AOISummaryResponse, HealthResponse
from backend.services import list_aois, load_buildings, load_shelters, load_summary
from pipeline.config import PROCESSED_DIR, ROOT_DIR

FRONTEND_DIR = ROOT_DIR / "frontend"

app = FastAPI(
    title="VARTA — Verified All-weather Rapid Triage & Assessment",
    description="EU Space (Copernicus Sentinel-1/2 + Galileo-ready) crisis infrastructure triage API",
    version="1.0.0",
)

app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/v1/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(available_aois=[item["id"] for item in list_aois()])


@app.get("/api/v1/aois", response_model=AOIListResponse)
def get_aois(include_mock: bool = Query(default=False)) -> AOIListResponse:
    return AOIListResponse(aois=list_aois(include_mock=include_mock))


@app.get("/api/v1/aois/{aoi_id}/summary", response_model=AOISummaryResponse)
def get_aoi_summary(aoi_id: str) -> dict:
    return load_summary(aoi_id)


@app.get("/api/v1/aois/{aoi_id}/buildings")
def get_aoi_buildings(
    aoi_id: str,
    tier: str | None = Query(default=None, description="critical | high | moderate | low"),
    category: str | None = Query(default=None),
    group: str | None = Query(default=None, description="infra | residential"),
    min_rts: int | None = Query(default=None, ge=0, le=100),
) -> dict:
    return load_buildings(aoi_id, tier=tier, category=category, group=group, min_rts=min_rts)


@app.get("/api/v1/aois/{aoi_id}/shelters")
def get_aoi_shelters(aoi_id: str) -> dict:
    return load_shelters(aoi_id)


@app.get("/api/v1/aois/{aoi_id}/export.geojson")
def export_aoi_geojson(aoi_id: str) -> Response:
    fc = load_buildings(aoi_id)
    content = json.dumps(fc, ensure_ascii=False, indent=2)
    return Response(
        content=content,
        media_type="application/geo+json",
        headers={"Content-Disposition": f'attachment; filename="varta_{aoi_id}_triage.geojson"'},
    )


@app.get("/api/v1/aois/{aoi_id}/report.pdf")
def export_aoi_pdf(aoi_id: str) -> Response:
    summary = load_summary(aoi_id)
    buildings_fc = load_buildings(aoi_id)
    pdf_bytes = build_sitrep_pdf(summary, buildings_fc)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="VARTA_SitRep_{aoi_id}.pdf"'},
    )


PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static/data", StaticFiles(directory=str(PROCESSED_DIR)), name="processed_data")

if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
