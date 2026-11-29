"""Pydantic schemas defining the VARTA REST API contract."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class AOIListItem(BaseModel):
    id: str
    name: str
    region: str
    center: list[float]
    zoom: float = 14.3
    before_period: str
    after_period: str
    critical_count: int
    total_buildings: int
    is_live: bool = False
    is_mock: bool = False


class AOIListResponse(BaseModel):
    aois: list[AOIListItem]


class AOISummaryKPIs(BaseModel):
    total_buildings: int
    critical_count: int
    high_count: int
    moderate_count: int
    estimated_affected_people: int
    max_pop_without_services: int = 0
    cloud_cover_after_pct: float
    dominant_mode: str


class AOISummaryResponse(BaseModel):
    id: str
    name: str
    region: str
    bounds: list[list[float]]
    center: list[float]
    zoom: float = 14.3
    before_period: str
    after_period: str
    is_live: bool = False
    is_mock: bool = False
    kpis: AOISummaryKPIs
    sources: dict[str, Any]
    overlays: dict[str, str]


class HealthResponse(BaseModel):
    status: str = Field(default="ok")
    service: str = Field(default="VARTA API")
    available_aois: list[str]

