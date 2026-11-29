"""
VARTA 1-Click Situation Report (PDF) Generator via ReportLab.
Supports full Ukrainian/Cyrillic Unicode rendering via bundled DejaVuSans TTF fonts.
Includes:
  - Header & AOI metadata + official Copernicus Sentinel-1 & Sentinel-2 Granule IDs
  - Executive KPI summary cards
  - Side-by-side optical Before / After visual verification thumbnails
  - Top-10 Priority Targets table with RTS, Sensor Mode, People/Served, Galileo WGS84 coords & Action
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image as RLImage,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from pipeline.config import PROCESSED_DIR

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
_FONTS_REGISTERED = False


def _ensure_unicode_fonts() -> tuple[str, str]:
    """Registers DejaVuSans & DejaVuSans-Bold for full Cyrillic support on Linux and Windows."""
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return "VartaSans", "VartaSansBold"

    candidates_regular = [
        FONTS_DIR / "DejaVuSans.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
    ]
    candidates_bold = [
        FONTS_DIR / "DejaVuSans-Bold.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
    ]

    reg_path = next((p for p in candidates_regular if p.exists()), None)
    bold_path = next((p for p in candidates_bold if p.exists()), None)

    if reg_path is None:
        try:
            import matplotlib

            mpl_fonts = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
            candidates_regular.append(mpl_fonts / "DejaVuSans.ttf")
            candidates_bold.append(mpl_fonts / "DejaVuSans-Bold.ttf")
        except Exception:
            pass
        reg_path = next((p for p in candidates_regular if p.exists()), None)
        bold_path = next((p for p in candidates_bold if p.exists()), None)

    bold_path = bold_path or reg_path
    if reg_path is None:
        raise RuntimeError("No Cyrillic-capable Unicode TTF font found for PDF report generation.")

    pdfmetrics.registerFont(TTFont("VartaSans", str(reg_path)))
    pdfmetrics.registerFont(TTFont("VartaSansBold", str(bold_path)))
    _FONTS_REGISTERED = True
    return "VartaSans", "VartaSansBold"


CATEGORY_LABELS_EN: dict[str, str] = {
    "power_substation": "Power substation",
    "power_plant": "Power plant",
    "heat_plant": "Heating plant",
    "boiler": "District boiler",
    "water_works": "Water facility",
    "water_tower": "Water tower",
    "hospital": "Hospital",
    "clinic": "Medical clinic",
    "fire_station": "Fire station",
    "police": "Police station",
    "school": "School",
    "kindergarten": "Kindergarten",
    "university": "University / college",
    "railway_station": "Railway station",
    "shelter": "Civil shelter",
    "bunker": "Bunker shelter",
    "fuel": "Fuel station",
    "supermarket": "Supermarket",
    "pharmacy": "Pharmacy",
    "residential_multi": "Apartment building",
    "residential_house": "Private house",
    "commercial": "Commercial / civic",
    "building_other": "Utility / non-residential",
}

_GENERIC_UK_PREFIXES = (
    "Багатоквартирний будинок #",
    "Приватний житловий будинок #",
    "Інша будівля / споруда #",
    "Комерційна / громадська будівля #",
    "Електропідстанція #",
)


def _xml_esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _clean_pdf_name(props: dict[str, Any]) -> str:
    raw = str(props.get("name") or "").strip()
    cat_en = CATEGORY_LABELS_EN.get(str(props.get("category", "")), "Building")
    if not raw or any(raw.startswith(pref) for pref in _GENERIC_UK_PREFIXES):
        hash_idx = raw.find("#")
        suffix = f" {raw[hash_idx:]}" if hash_idx >= 0 else ""
        return _xml_esc(f"{cat_en}{suffix}")
    return _xml_esc(raw)


def _english_action(tier: str) -> str:
    if tier == "critical":
        return "Immediate emergency dispatch (DSNS / rescue crew); inspect collapse, utilities, and evacuation."
    if tier == "high":
        return "Priority field or drone inspection within 6h; assess structural safety and utilities."
    if tier == "moderate":
        return "Scheduled municipal inspection and damage documentation for recovery."
    return "No major structural anomaly at 10m resolution; routine monitoring."


def _tier_color(tier: str) -> colors.Color:
    return {
        "critical": colors.HexColor("#dc2626"),
        "high": colors.HexColor("#ea580c"),
        "moderate": colors.HexColor("#ca8a04"),
        "low": colors.HexColor("#475569"),
    }.get(tier, colors.HexColor("#475569"))


def build_sitrep_pdf(summary: dict[str, Any], buildings_fc: dict[str, Any]) -> bytes:
    font_reg, font_bold = _ensure_unicode_fonts()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=f"VARTA SitRep — {summary.get('name', summary['id'])}",
        author="VARTA EU Space Crisis Response",
    )

    styles = getSampleStyleSheet()
    s_title = ParagraphStyle("VTitle", parent=styles["Normal"], fontName=font_bold, fontSize=15, leading=19, textColor=colors.white)
    s_sub = ParagraphStyle("VSub", parent=styles["Normal"], fontName=font_reg, fontSize=8.5, leading=11, textColor=colors.HexColor("#cbd5e1"))
    s_h2 = ParagraphStyle("VH2", parent=styles["Normal"], fontName=font_bold, fontSize=10.5, leading=13, textColor=colors.HexColor("#0f172a"), spaceBefore=6, spaceAfter=4)
    s_body = ParagraphStyle("VBody", parent=styles["Normal"], fontName=font_reg, fontSize=8.0, leading=10.5, textColor=colors.HexColor("#1e293b"))
    s_small = ParagraphStyle("VSmall", parent=styles["Normal"], fontName=font_reg, fontSize=7.0, leading=9.2, textColor=colors.HexColor("#334155"))
    s_small_bold = ParagraphStyle("VSmallB", parent=s_small, fontName=font_bold, textColor=colors.HexColor("#0f172a"))
    s_kpi_val = ParagraphStyle("VKpiV", parent=styles["Normal"], fontName=font_bold, fontSize=13, leading=15, alignment=1, textColor=colors.HexColor("#0f172a"))
    s_kpi_lbl = ParagraphStyle("VKpiL", parent=styles["Normal"], fontName=font_reg, fontSize=7.2, leading=9, alignment=1, textColor=colors.HexColor("#475569"))
    s_th = ParagraphStyle("VTh", parent=styles["Normal"], fontName=font_bold, fontSize=7.2, leading=9, textColor=colors.white)

    story: list[Any] = []
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # 1. Dark Tactical Banner Header
    banner_data = [
        [
            Paragraph("VARTA — RAPID TRIAGE SITUATION REPORT (SitRep)", s_title),
            Paragraph(f"EU SPACE PROGRAMME<br/>Copernicus S1/S2 • Galileo HAS/OSNMA-Ready<br/>Generated: {now_utc}", s_sub),
        ]
    ]
    banner = Table(banner_data, colWidths=[118 * mm, 68 * mm])
    banner.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0f172a")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("ROUNDEDCORNERS", [4, 4, 4, 4]),
            ]
        )
    )
    story.append(banner)
    story.append(Spacer(1, 4 * mm))

    # 2. AOI & Copernicus Provenance Block
    src = summary.get("sources", {})
    kpis = summary.get("kpis", {})
    bounds = summary.get("bounds", [[0, 0], [0, 0]])
    bbox_txt = f"[{bounds[0][0]:.4f}, {bounds[0][1]:.4f}, {bounds[1][0]:.4f}, {bounds[1][1]:.4f}]"

    meta_rows = [
        [
            Paragraph(f"<b>Area of Interest:</b> {summary.get('name', '')} ({summary.get('region', '')})", s_body),
            Paragraph(f"<b>Bounding Box (WGS84):</b> {bbox_txt}", s_body),
        ],
        [
            Paragraph(f"<b>Sentinel-2 Before:</b> {src.get('sentinel2_before_id', 'N/A')} ({src.get('sentinel2_before_date', '')}, cloud {src.get('sentinel2_before_cloud_pct', 0)}%)", s_small),
            Paragraph(f"<b>Sentinel-2 After:</b> {src.get('sentinel2_after_id', 'N/A')} ({src.get('sentinel2_after_date', '')}, cloud {src.get('sentinel2_after_cloud_pct', 0)}%)", s_small),
        ],
        [
            Paragraph(f"<b>Sentinel-1 RTC Before:</b> {src.get('sentinel1_before_id', 'N/A')}", s_small),
            Paragraph(f"<b>Sentinel-1 RTC After:</b> {src.get('sentinel1_after_id', 'N/A')} | Orbit: {src.get('sentinel1_orbit_state', 'N/A')} (rel {src.get('sentinel1_relative_orbit', '-')})", s_small),
        ],
    ]
    meta_tbl = Table(meta_rows, colWidths=[93 * mm, 93 * mm])
    meta_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#cbd5e1")),
                ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2e8f0")),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(meta_tbl)
    story.append(Spacer(1, 3.5 * mm))

    # 3. KPI Cards Row
    kpi_cards = [
        [
            Paragraph(f"<font color='#dc2626'>{kpis.get('critical_count', 0)}</font>", s_kpi_val),
            Paragraph(f"<font color='#ea580c'>{kpis.get('high_count', 0)}</font>", s_kpi_val),
            Paragraph(f"{kpis.get('total_buildings', 0)}", s_kpi_val),
            Paragraph(f"{kpis.get('estimated_affected_people', 0):,}", s_kpi_val),
            Paragraph(f"{kpis.get('max_pop_without_services', 0):,}", s_kpi_val),
        ],
        [
            Paragraph("Critical Sites<br/>(RTS 70–100)", s_kpi_lbl),
            Paragraph("High Priority<br/>(RTS 50–69)", s_kpi_lbl),
            Paragraph("Buildings Assessed<br/>(OSM Footprints)", s_kpi_lbl),
            Paragraph("Est. Residents in<br/>Critical/High Zones", s_kpi_lbl),
            Paragraph("Peak Service Impact<br/>(cKDTree Pop Served)", s_kpi_lbl),
        ],
    ]
    kpi_tbl = Table(kpi_cards, colWidths=[37.2 * mm] * 5)
    kpi_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ffffff")),
                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#cbd5e1")),
                ("LINEBEFORE", (1, 0), (-1, -1), 0.4, colors.HexColor("#e2e8f0")),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 6),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    story.append(kpi_tbl)
    story.append(Spacer(1, 3.5 * mm))

    # 4. Side-by-side Sentinel-2 Before / After thumbnails
    aoi_dir = PROCESSED_DIR / Path(summary["id"]).name / "overlays"
    before_img_p = aoi_dir / "before_rgb.png"
    after_img_p = aoi_dir / "after_rgb.png"
    if before_img_p.exists() and after_img_p.exists():
        def _pdf_thumb(img_path: Path) -> io.BytesIO:
            with PILImage.open(img_path) as im:
                rgba = im.convert("RGBA")
                bg = PILImage.new("RGB", rgba.size, (15, 23, 42))
                bg.paste(rgba, mask=rgba.split()[3])
                bg.thumbnail((640, 640), PILImage.Resampling.LANCZOS)
                out = io.BytesIO()
                bg.save(out, format="JPEG", quality=90, optimize=True)
                out.seek(0)
                return out

        img_w = 88 * mm
        img_h = 54 * mm
        vis_tbl = Table(
            [
                [
                    RLImage(_pdf_thumb(before_img_p), width=img_w, height=img_h, kind="proportional"),
                    RLImage(_pdf_thumb(after_img_p), width=img_w, height=img_h, kind="proportional"),
                ],
                [
                    Paragraph(f"Sentinel-2 L2A Before ({src.get('sentinel2_before_date', 'Baseline')})", s_kpi_lbl),
                    Paragraph(f"Sentinel-2 L2A After ({src.get('sentinel2_after_date', 'Post-Event')}) — {kpis.get('dominant_mode', '')}", s_kpi_lbl),
                ],
            ],
            colWidths=[93 * mm, 93 * mm],
        )
        vis_tbl.setStyle(
            TableStyle(
                [
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(vis_tbl)
        story.append(Spacer(1, 3 * mm))

    # 5. Top-10 Priority Sites Table
    story.append(Paragraph("Top-10 Priority Sites for Emergency Response (DSNS / Municipality)", s_h2))

    features = buildings_fc.get("features", [])[:10]
    table_data: list[list[Any]] = [
        [
            Paragraph("#", s_th),
            Paragraph("Object &amp; Category (OSM)", s_th),
            Paragraph("RTS", s_th),
            Paragraph("Sensor Mode &amp; Evidence", s_th),
            Paragraph("People /<br/>Served", s_th),
            Paragraph("Galileo WGS84<br/>Coordinates", s_th),
            Paragraph("Recommended Action", s_th),
        ]
    ]

    for idx, feat in enumerate(features, start=1):
        p = feat.get("properties", {})
        m = p.get("metrics", {})
        cent = p.get("centroid", [0.0, 0.0])
        lat_lon = f"{cent[1]:.5f}, {cent[0]:.5f}" if len(cent) == 2 else "N/A"
        tier_str = str(p.get("priority_tier", "low"))
        tier_hex = _tier_color(tier_str).hexval().replace("0x", "#")
        cat_en = _xml_esc(CATEGORY_LABELS_EN.get(str(p.get("category", "")), str(p.get("category", "Building"))))
        obj_html = f"<b>{_clean_pdf_name(p)}</b><br/><font color='#475569'>{cat_en}</font>"
        sensor_html = (
            f"<b>{p.get('sensor_mode', '')}</b><br/>"
            f"SAR Δ={m.get('sar_delta_db', 0):+.1f} dB | dNBR={m.get('dnbr', 0):+.2f}<br/>"
            f"Repair: {p.get('repair_complexity', '-')}/5"
        )
        pop_html = f"{p.get('est_people', 0)} /<br/><b>{p.get('pop_served', 0)}</b>"
        sh = p.get("nearest_shelter", {})
        coord_html = f"<b>{lat_lon}</b><br/><font color='#0f766e'>Shelter: {sh.get('distance_m', '-')}m</font>"

        table_data.append(
            [
                Paragraph(str(idx), s_small_bold),
                Paragraph(obj_html, s_small),
                Paragraph(f"<font color='{tier_hex}'><b>{p.get('rts_score', 0)}</b></font>", s_small_bold),
                Paragraph(sensor_html, s_small),
                Paragraph(pop_html, s_small),
                Paragraph(coord_html, s_small),
                Paragraph(_english_action(tier_str), s_small),
            ]
        )

    col_widths = [7 * mm, 41 * mm, 11 * mm, 35 * mm, 16 * mm, 30 * mm, 46 * mm]
    t = Table(table_data, colWidths=col_widths, repeatRows=1, splitByRow=1, splitInRow=0)
    t_style = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#94a3b8")),
        ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3.5),
        ("TOPPADDING", (0, 0), (-1, -1), 3.0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.0),
    ]
    for r_idx in range(1, len(table_data)):
        t_style.append(("NOSPLIT", (0, r_idx), (-1, r_idx)))
    t.setStyle(TableStyle(t_style))
    story.append(t)
    story.append(Spacer(1, 3.5 * mm))

    # 6. Methodology & Galileo Note Footer
    footer_txt = (
        "<b>Methodology &amp; Field Guidance:</b> VARTA fuses Copernicus Sentinel-1 RTC (C-band SAR VV/VH log-ratio, all-weather) "
        "with Sentinel-2 L2A (dNBR + spectral change + SCL cloud-adaptive Max-Complement weighting) aggregated over OpenStreetMap building footprints "
        "(10m rapid screening). Rapid Triage Score (RTS 0–100) integrates fused damage (55%), infrastructure criticality (25%), "
        "cKDTree service-radius population exposure (15%), shelter access vulnerability (5%), plus dual-sensor confirmation bonus. Coordinates are WGS84/GTRF "
        "formatted for Galileo HAS / OSNMA-capable response navigation terminals. Intended for rapid triage prioritization; "
        "confirm structural safety on-site."
    )
    story.append(Paragraph(footer_txt, s_small))

    doc.build(story)
    return buf.getvalue()

