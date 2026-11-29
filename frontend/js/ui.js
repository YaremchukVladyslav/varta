/** Sidebar, KPI, and building detail panel rendering helpers. */

const AOI_ENGLISH_NAMES = {
  borodianka_2022: "Borodianka",
  kharkiv_saltivka_2022: "Kharkiv",
};

const AOI_TOOLTIPS = {
  borodianka_2022: "Borodianka, Kyiv Oblast",
  kharkiv_saltivka_2022: "Kharkiv — Northern Saltivka",
};

const CATEGORY_LABELS_EN = {
  power_substation: "Power substation",
  power_plant: "Power plant",
  heat_plant: "Heating plant",
  boiler: "District boiler",
  water_works: "Water facility",
  water_tower: "Water tower",
  hospital: "Hospital",
  clinic: "Medical clinic",
  fire_station: "Fire station",
  police: "Police station",
  school: "School",
  kindergarten: "Kindergarten",
  university: "University / college",
  railway_station: "Railway station",
  shelter: "Civil shelter",
  bunker: "Bunker shelter",
  fuel: "Fuel station",
  supermarket: "Supermarket",
  pharmacy: "Pharmacy",
  residential_multi: "Apartment building",
  residential_house: "Private house",
  commercial: "Commercial / civic",
  building_other: "Utility / non-residential",
};

export function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("opacity-0");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.add("opacity-0"), 2300);
}

export function dismissHint() {
  const hint = document.getElementById("map-hint");
  if (!hint || hint.dataset.dismissed === "1") return;
  hint.dataset.dismissed = "1";
  hint.classList.add("opacity-0", "pointer-events-none");
}

function cleanDisplayName(props) {
  const raw = String(props.name || "").trim();
  const catEn = CATEGORY_LABELS_EN[props.category] || "Building";
  // Fallback to English category labels for unnamed OSM footprints
  if (
    !raw ||
    raw.startsWith("Багатоквартирний будинок #") ||
    raw.startsWith("Приватний житловий будинок #") ||
    raw.startsWith("Інша будівля / споруда #") ||
    raw.startsWith("Комерційна / громадська будівля #") ||
    raw.startsWith("Електропідстанція #")
  ) {
    const hashIdx = raw.indexOf("#");
    const num = hashIdx >= 0 ? ` ${raw.slice(hashIdx)}` : "";
    return `${catEn}${num}`;
  }
  return raw;
}

function humanImpactSubtitle(props) {
  const catEn = CATEGORY_LABELS_EN[props.category] || "Building";
  const served = Number(props.pop_served || 0);
  const res = Number(props.est_people || 0);
  if (props.service_radius_m > 0 && served > 0) {
    return `${catEn} · serves ~${served.toLocaleString()}`;
  }
  if (res > 0) {
    return `${catEn} · ~${res.toLocaleString()} residents`;
  }
  return `${catEn} · ${Math.round(props.footprint_area_m2 || 0)} m²`;
}

function buildEnglishRationale(props) {
  const catEn = CATEGORY_LABELS_EN[props.category] || "Building";
  const m = props.metrics || {};
  const sarDb = Number(m.sar_delta_db || 0);
  const dnbr = Number(m.dnbr || 0);
  const mode = props.sensor_mode === "SAR-Only All-Weather" ? "Sentinel-1 radar (cloud-penetrating mode)" : "combined Sentinel-1 radar and Sentinel-2 optical imagery";

  const sarPart = Math.abs(sarDb) >= 4.0
    ? `strong radar structural shift (${sarDb >= 0 ? "+" : ""}${sarDb.toFixed(1)} dB)`
    : `radar backscatter shift (${sarDb >= 0 ? "+" : ""}${sarDb.toFixed(1)} dB)`;

  const optPart = dnbr >= 0.15
    ? `confirmed optical burn/debris signature (dNBR +${dnbr.toFixed(2)})`
    : `optical surface change (dNBR ${dnbr >= 0 ? "+" : ""}${dnbr.toFixed(2)})`;

  const popPart = props.service_radius_m > 0 && props.pop_served > 0
    ? `Approximately ${Number(props.pop_served).toLocaleString()} residents live within its ${props.service_radius_m}m service area.`
    : props.est_people > 0
      ? `Estimated ${Number(props.est_people).toLocaleString()} residents (${props.est_levels || 1}-story footprint).`
      : `Non-residential structure (${Math.round(props.footprint_area_m2 || 0)} m²).`;

  return `${catEn} flagged via ${mode}: ${sarPart} and ${optPart}. ${popPart}`;
}

function buildEnglishAction(tier) {
  if (tier === "critical") {
    return "Immediate emergency dispatch (DSNS / rescue crew): check for structural collapse, utility hazards, and civilian evacuation needs.";
  }
  if (tier === "high") {
    return "Priority field or drone inspection within 6 hours; verify structural safety and utility continuity.";
  }
  if (tier === "moderate") {
    return "Scheduled municipal damage inspection and documentation for recovery planning.";
  }
  return "No major structural anomaly detected at 10m resolution; routine monitoring.";
}

export function renderAoiSwitcher(aois, activeId, onSelect) {
  const container = document.getElementById("aoi-switcher");
  container.innerHTML = "";
  aois.forEach((aoi) => {
    const btn = document.createElement("button");
    btn.className = `aoi-btn ${aoi.id === activeId ? "active" : ""}`;
    const label = AOI_ENGLISH_NAMES[aoi.id] || aoi.name;
    const fullTitle = AOI_TOOLTIPS[aoi.id] || label;
    btn.title = `${fullTitle} (${aoi.critical_count} critical sites)`;
    btn.innerHTML = `
      <span class="truncate">${escapeHtml(label)}</span>
      <span class="text-[11px] font-semibold tabular-nums px-1.5 py-0.5 rounded bg-red-500/15 text-[#fca5a5] shrink-0">${aoi.critical_count}</span>
    `;
    btn.addEventListener("click", () => onSelect(aoi.id));
    container.appendChild(btn);
  });
}

export function renderSummary(summary) {
  const k = summary.kpis || {};
  const s = summary.sources || {};
  const total = Math.max(k.total_buildings || 1, 1);
  const crit = k.critical_count ?? 0;
  const high = k.high_count ?? 0;
  const mod = k.moderate_count ?? 0;
  const intact = Math.max(total - crit - high - mod, 0);

  document.getElementById("kpi-critical").textContent = crit;
  document.getElementById("kpi-assessed").textContent = (k.total_buildings ?? 0).toLocaleString();
  document.getElementById("kpi-people").textContent = (k.estimated_affected_people ?? 0).toLocaleString();

  document.getElementById("badge-cloud").textContent = `${k.cloud_cover_after_pct ?? 0}% cloud · Orbit #${s.sentinel1_relative_orbit ?? "—"}`;

  const wCrit = crit > 0 ? Math.max((crit / total) * 100, 5) : 0;
  const wHigh = high > 0 ? Math.max((high / total) * 100, 9) : 0;
  const wMod = mod > 0 ? Math.max((mod / total) * 100, 14) : 0;
  const wRest = Math.max(100 - wCrit - wHigh - wMod, 10);

  document.getElementById("severity-bar").innerHTML = `
    <div class="h-full bg-[#ef4444]" style="width:${wCrit}%" title="Critical: ${crit}"></div>
    <div class="h-full bg-[#f97316]" style="width:${wHigh}%" title="High: ${high}"></div>
    <div class="h-full bg-[#eab308]" style="width:${wMod}%" title="Moderate: ${mod}"></div>
    <div class="h-full bg-[#3f4652]" style="width:${wRest}%" title="Intact: ${intact}"></div>
  `;
  document.getElementById("severity-caption").innerHTML = `
    <span><strong class="text-[#fca5a5] font-semibold">${crit}</strong> critical</span>
    <span><strong class="text-[#fdba74] font-semibold">${high}</strong> high</span>
    <span><strong class="text-[#fde047] font-semibold">${mod}</strong> moderate</span>
  `;

  const bDate = s.sentinel2_before_date || "2021";
  const aDate = s.sentinel2_after_date || "2022";
  document.getElementById("label-before").textContent = `${bDate} · Before`;
  document.getElementById("label-after").textContent = `${aDate} · After`;

  const displayName = AOI_ENGLISH_NAMES[summary.id] || summary.name;
  document.getElementById("sources-content").innerHTML = `
    <div><span class="text-[#71717a]">Area:</span> ${escapeHtml(displayName)} (${escapeHtml(summary.region)})</div>
    <div><span class="text-[#e4e4e7]">Sentinel-2 Before:</span> ${escapeHtml(s.sentinel2_before_id || "N/A")} (${bDate})</div>
    <div><span class="text-[#e4e4e7]">Sentinel-2 After:</span> ${escapeHtml(s.sentinel2_after_id || "N/A")} (${aDate})</div>
    <div><span class="text-[#e4e4e7]">Sentinel-1 SAR:</span> ${escapeHtml(s.sentinel1_orbit_state || "N/A")} orbit #${s.sentinel1_relative_orbit ?? "—"} (${(s.sentinel1_before_ids || []).length}+${(s.sentinel1_after_ids || []).length} scenes)</div>
    <div><span class="text-[#e4e4e7]">OpenStreetMap:</span> ${(k.total_buildings ?? 0).toLocaleString()} footprints, ${s.osm_critical_infra_count ?? 0} critical facilities, ${s.osm_shelters_count ?? 0} shelters</div>
  `;
}

export function updateDynamicKPIs(features) {
  const list = features || [];
  const total = list.length;
  let crit = 0;
  let high = 0;
  let mod = 0;
  let affected = 0;

  for (const f of list) {
    const p = f.properties || {};
    const t = p.priority_tier;
    if (t === "critical") {
      crit += 1;
      affected += Number(p.est_people || 0);
    } else if (t === "high") {
      high += 1;
      affected += Number(p.est_people || 0);
    } else if (t === "moderate") {
      mod += 1;
    }
  }

  const denom = Math.max(total, 1);
  const intact = Math.max(total - crit - high - mod, 0);

  document.getElementById("kpi-critical").textContent = crit.toLocaleString();
  document.getElementById("kpi-assessed").textContent = total.toLocaleString();
  document.getElementById("kpi-people").textContent = Math.round(affected).toLocaleString();

  const wCrit = crit > 0 ? Math.max((crit / denom) * 100, 5) : 0;
  const wHigh = high > 0 ? Math.max((high / denom) * 100, 9) : 0;
  const wMod = mod > 0 ? Math.max((mod / denom) * 100, 14) : 0;
  const wRest = total > 0 ? Math.max(100 - wCrit - wHigh - wMod, 8) : 100;

  document.getElementById("severity-bar").innerHTML = `
    <div class="h-full bg-[#ef4444] transition-all duration-200" style="width:${wCrit}%" title="Critical: ${crit}"></div>
    <div class="h-full bg-[#f97316] transition-all duration-200" style="width:${wHigh}%" title="High: ${high}"></div>
    <div class="h-full bg-[#eab308] transition-all duration-200" style="width:${wMod}%" title="Moderate: ${mod}"></div>
    <div class="h-full bg-[#3f4652] transition-all duration-200" style="width:${wRest}%" title="Intact: ${intact}"></div>
  `;
  document.getElementById("severity-caption").innerHTML = `
    <span><strong class="text-[#fca5a5] font-semibold">${crit}</strong> critical</span>
    <span><strong class="text-[#fdba74] font-semibold">${high}</strong> high</span>
    <span><strong class="text-[#fde047] font-semibold">${mod}</strong> moderate</span>
  `;
}

export function renderTopTargets(features, selectedOsmId, onClickTarget, onHoverTarget) {
  const container = document.getElementById("top-targets-list");
  document.getElementById("filter-count").textContent = `${features.length.toLocaleString()} shown`;
  container.innerHTML = "";

  const MAX_LIST_ITEMS = 100;
  const visibleItems = features.slice(0, MAX_LIST_ITEMS);
  if (!visibleItems.length) {
    container.innerHTML = `<div class="text-[12px] text-[#71717a] py-6 text-center">No buildings match this filter.</div>`;
    return;
  }

  visibleItems.forEach((feat, idx) => {
    const p = feat.properties;
    const item = document.createElement("div");
    item.className = `target-item ${p.osm_id === selectedOsmId ? "selected" : ""}`;
    const scoreColor = tierTextClass(p.priority_tier);
    const title = cleanDisplayName(p);
    const sub = humanImpactSubtitle(p);
    const isPinned = idx < 5 && (p.priority_tier === "critical" || p.priority_tier === "high");

    item.innerHTML = `
      <div class="flex items-center gap-2.5 min-w-0">
        <span class="rank-circle ${isPinned ? "is-top5" : ""}">${idx + 1}</span>
        <div class="min-w-0">
          <div class="text-[12.5px] font-medium text-[#f4f4f5] truncate leading-snug">${escapeHtml(title)}</div>
          <div class="text-[11px] text-[#8e95a2] truncate leading-tight mt-0.5">${escapeHtml(sub)}</div>
        </div>
      </div>
      <div class="shrink-0 text-right tabular-nums pl-1">
        <span class="text-[13.5px] font-semibold ${scoreColor}">${p.rts_score}</span>
      </div>
    `;
    item.addEventListener("mouseenter", () => onHoverTarget && onHoverTarget(feat));
    item.addEventListener("mouseleave", () => onHoverTarget && onHoverTarget(null));
    item.addEventListener("click", () => onClickTarget(feat));
    container.appendChild(item);
  });

  if (features.length > MAX_LIST_ITEMS) {
    const more = document.createElement("div");
    more.className = "text-[11px] text-[#71717a] py-2 text-center";
    more.textContent = `Top ${MAX_LIST_ITEMS} listed · All ${features.length.toLocaleString()} visible on map`;
    container.appendChild(more);
  }
}

export function openDetailPanel(feature, onCopyCoords) {
  const panel = document.getElementById("detail-panel");
  const p = feature.properties;
  const m = p.metrics || {};

  document.getElementById("det-name").textContent = cleanDisplayName(p);
  const catEn = CATEGORY_LABELS_EN[p.category] || "Building";
  document.getElementById("det-category").textContent = `${catEn} · ${p.est_levels || 1} ${(p.est_levels || 1) === 1 ? "floor" : "floors"}`;

  const tierEl = document.getElementById("det-tier-badge");
  const tierName = (p.priority_tier || "low");
  tierEl.textContent = `${tierName.charAt(0).toUpperCase()}${tierName.slice(1)} priority`;
  tierEl.className = `text-[11px] font-medium px-2 py-0.5 rounded-md border ${tierBadgeClass(p.priority_tier)}`;

  const sensorEl = document.getElementById("det-sensor-badge");
  const isSarOnly = p.sensor_mode === "SAR-Only All-Weather";
  sensorEl.textContent = isSarOnly ? "Radar (All-weather)" : "Radar + Optical";
  sensorEl.className = "text-[11px] font-medium px-2 py-0.5 rounded-md bg-white/[0.05] text-[#d4d4d8] border border-white/[0.10]";

  const score = Number(p.rts_score || 0);
  const rtsEl = document.getElementById("det-rts");
  rtsEl.textContent = score;
  rtsEl.className = `absolute text-[15px] font-bold tabular-nums ${tierTextClass(p.priority_tier)}`;

  const ring = document.getElementById("det-rts-ring");
  const circumference = 144.5;
  ring.style.strokeDashoffset = String(circumference * (1 - Math.min(Math.max(score, 0), 100) / 100));
  ring.setAttribute("stroke", tierHex(p.priority_tier));

  document.getElementById("det-confidence").textContent = `${Math.round((p.confidence || 0.8) * 100)}% sensor confidence`;
  document.getElementById("det-sar-db").textContent = `${m.sar_delta_db >= 0 ? "+" : ""}${Number(m.sar_delta_db || 0).toFixed(1)} dB`;
  document.getElementById("det-dnbr").textContent = `${m.dnbr >= 0 ? "+" : ""}${Number(m.dnbr || 0).toFixed(2)}`;
  document.getElementById("det-area").textContent = `${Math.round(p.footprint_area_m2 || 0)} m²`;

  const bars = [
    { label: "Radar structural change (S1)", pct: Math.round((m.sar_score || 0) * 100), color: "bg-[#ef4444]" },
    { label: "Optical fire / debris signature (S2)", pct: Math.round((m.optical_score || 0) * 100), color: "bg-[#f97316]" },
    { label: `Facility importance (${p.criticality_10 || 3}/10)`, pct: Math.round((m.infra_criticality || 0) * 100), color: "bg-[#e4e4e7]" },
    { label: "People in impact zone", pct: Math.round((m.exposure_score || 0) * 100), color: "bg-[#a1a1aa]" },
  ];
  document.getElementById("det-xai-bars").innerHTML = bars
    .map(
      (b) => `
      <div>
        <div class="flex justify-between text-[11.5px] mb-1">
          <span class="text-[#d4d4d8]">${b.label}</span>
          <span class="tabular-nums text-[#8e95a2]">${b.pct}%</span>
        </div>
        <div class="h-1.5 w-full bg-white/[0.07] rounded-full overflow-hidden">
          <div class="h-full ${b.color} rounded-full" style="width: ${b.pct}%;"></div>
        </div>
      </div>`
    )
    .join("");

  document.getElementById("det-pop-served").textContent = (p.pop_served ?? 0).toLocaleString();
  document.getElementById("det-est-people").textContent = (p.est_people ?? 0).toLocaleString();
  document.getElementById("det-repair").textContent = `${p.repair_complexity ?? 2} / 5`;

  document.getElementById("det-why").textContent = buildEnglishRationale(p);
  document.getElementById("det-action").textContent = buildEnglishAction(p.priority_tier);

  const sh = p.nearest_shelter || {};
  const shRaw = String(sh.name || "Civil shelter");
  document.getElementById("det-shelter-name").textContent = shRaw === "Укриття" ? "Civil protection shelter" : shRaw;
  document.getElementById("det-shelter-dist").textContent = `${sh.distance_m ?? "—"} m away`;

  const copyBtn = document.getElementById("btn-copy-galileo");
  copyBtn.onclick = () => onCopyCoords(p, cleanDisplayName(p));

  panel.classList.remove("translate-x-full", "pointer-events-none");
  document.getElementById("map-stage")?.classList.add("drawer-open");
}

export function closeDetailPanel() {
  const panel = document.getElementById("detail-panel");
  panel.classList.add("translate-x-full", "pointer-events-none");
  document.getElementById("map-stage")?.classList.remove("drawer-open");
}

function tierHex(tier) {
  return (
    {
      critical: "#ef4444",
      high: "#f97316",
      moderate: "#eab308",
      low: "#64748b",
    }[tier] || "#64748b"
  );
}

function tierTextClass(tier) {
  return (
    {
      critical: "text-[#f87171]",
      high: "text-[#fb923c]",
      moderate: "text-[#facc15]",
      low: "text-[#8e95a2]",
    }[tier] || "text-[#8e95a2]"
  );
}

function tierBadgeClass(tier) {
  return (
    {
      critical: "bg-red-500/15 text-[#fca5a5] border-red-500/30",
      high: "bg-orange-500/15 text-[#fdba74] border-orange-500/30",
      moderate: "bg-yellow-500/15 text-[#fde047] border-yellow-500/30",
      low: "bg-white/[0.05] text-[#a1a1aa] border-white/[0.10]",
    }[tier] || "bg-white/[0.05] text-[#a1a1aa] border-white/[0.10]"
  );
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}
