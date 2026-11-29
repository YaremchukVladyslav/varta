/** Application state, filter controls, and guided tour controller. */

import {
  fetchAOIs,
  fetchBuildings,
  fetchShelters,
  fetchSummary,
  getGeoJsonExportUrl,
  getPdfReportUrl,
} from "./api.js?v=20";
import { VartaMapController } from "./map.js?v=20";
import {
  closeDetailPanel,
  dismissHint,
  openDetailPanel,
  renderAoiSwitcher,
  renderSummary,
  renderTopTargets,
  showToast,
  updateDynamicKPIs,
} from "./ui.js?v=20";

const INFRA_CATS = new Set([
  "power_substation", "power_plant", "heat_plant", "boiler",
  "water_works", "water_tower", "hospital", "clinic",
  "fire_station", "police", "school", "kindergarten",
  "university", "railway_station", "shelter", "bunker",
  "fuel", "supermarket", "pharmacy",
]);

const TOUR_STEPS = [
  {
    selector: "#swiper-handle",
    title: "1. Compare before & after",
    body: "Drag the slider to compare the calm pre-strike baseline against 3D damaged buildings and priority markers.",
    placement: "right",
    mode: "triage",
  },
  {
    selector: '[data-mode="sar"]',
    title: "2. See through clouds & smoke",
    body: "Switch between true 2021/2022 Sentinel-2 satellite imagery and Sentinel-1 radar, which detects collapsed buildings even at night or under heavy smoke.",
    placement: "bottom",
    mode: "sar",
  },
  {
    selector: "#top-targets-list",
    title: "3. Inspect ranked priority sites",
    body: "Every building is scored 0–100 by structural damage, facility importance, and residents affected. Click any row to fly there and see why.",
    placement: "right",
    mode: "triage",
  },
  {
    selector: "#export-actions",
    title: "4. Export a field-ready report",
    body: "Download a one-click PDF Situation Report with official Copernicus scene IDs and Galileo GPS coordinates for rescue crews.",
    placement: "right",
    mode: "triage",
  },
];

const state = {
  aois: [],
  activeAoiId: null,
  aoiRequestId: 0,
  summary: null,
  allBuildings: [],
  filteredBuildings: [],
  activeFilter: "all",
  selectedOsmId: null,
  tourIdx: -1,
};

let mapCtrl = null;
let highlightedEl = null;

function refreshList() {
  renderTopTargets(
    state.filteredBuildings,
    state.selectedOsmId,
    (feat) => handleSelectFeature(feat, true),
    (hoverFeat) => mapCtrl.hoverFeature(hoverFeat)
  );
}

function applyFilter() {
  const f = state.activeFilter;
  state.filteredBuildings = state.allBuildings.filter((feat) => {
    const p = feat.properties;
    if (f === "critical") return p.priority_tier === "critical" || p.rts_score >= 70;
    if (f === "infra") return INFRA_CATS.has(p.category);
    if (f === "residential") return p.category === "residential_multi" || p.category === "residential_house";
    return true;
  });

  mapCtrl.setBuildings({ type: "FeatureCollection", features: state.filteredBuildings });
  updateDynamicKPIs(state.filteredBuildings);
  refreshList();
}

function handleSelectFeature(feature, fly = false) {
  if (!feature) {
    state.selectedOsmId = null;
    mapCtrl.clearSelection();
    closeDetailPanel();
    refreshList();
    return;
  }

  dismissHint();
  state.selectedOsmId = feature.properties.osm_id;
  mapCtrl.selectFeature(feature, fly);
  refreshList();
  openDetailPanel(feature, (props, cleanName) => {
    const [lon, lat] = props.centroid || [0, 0];
    const txt = `${lat.toFixed(6)}, ${lon.toFixed(6)} | ${cleanName || props.name} (Score ${props.rts_score}/100)`;
    navigator.clipboard?.writeText(txt).catch(() => {});
    showToast(`Copied coordinates: ${lat.toFixed(5)}, ${lon.toFixed(5)}`);
  });
}

async function selectAOI(aoiId) {
  const reqId = ++state.aoiRequestId;
  if (state.tourIdx >= 0) endTour();
  state.activeAoiId = aoiId;
  state.selectedOsmId = null;
  closeDetailPanel();
  renderAoiSwitcher(state.aois, aoiId, selectAOI);

  try {
    // Render summary KPIs immediately without waiting for full buildings payload
    const summaryPromise = fetchSummary(aoiId).then((s) => {
      if (reqId !== state.aoiRequestId) return s;
      state.summary = s;
      renderSummary(s);
      return s;
    });
    const [summary, buildingsFc, sheltersFc] = await Promise.all([
      summaryPromise,
      fetchBuildings(aoiId),
      fetchShelters(aoiId),
    ]);
    if (reqId !== state.aoiRequestId) return;
    state.allBuildings = buildingsFc.features || [];

    mapCtrl.loadAOI(summary, buildingsFc, sheltersFc);
    syncToolbarState();
    applyFilter();
  } catch (err) {
    if (reqId !== state.aoiRequestId) return;
    console.error(err);
    showToast(`Error loading ${aoiId}: ${err.message}`);
  }
}

/* -------------------- 4-Step Guided Tour -------------------- */
function endTour() {
  state.tourIdx = -1;
  if (highlightedEl) {
    highlightedEl.classList.remove("tour-highlight");
    highlightedEl = null;
  }
  document.getElementById("tour-backdrop").classList.add("hidden");
  document.getElementById("tour-popover").classList.add("hidden");
}

function syncToolbarState() {
  const mode = mapCtrl.activeMode;
  const heatBtn = document.getElementById("toggle-heatmap");
  if (heatBtn) {
    const heatDisabled = mode === "sar";
    heatBtn.disabled = heatDisabled;
    heatBtn.classList.toggle("active", !heatDisabled && Boolean(mapCtrl.showHeatmap));
  }
  const btn3d = document.getElementById("btn-3d");
  if (btn3d) {
    const is3dDisabled = mode === "optical";
    btn3d.disabled = is3dDisabled;
    btn3d.classList.toggle("active", !is3dDisabled && Boolean(mapCtrl.is3D));
  }
  document.getElementById("toggle-split")?.classList.toggle("active", Boolean(mapCtrl.splitEnabled));
}

function setModeUI(modeName) {
  mapCtrl.setMode(modeName);
  document.querySelectorAll(".mode-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === modeName);
  });
  syncToolbarState();
}

function renderTourStep(idx) {
  if (idx < 0 || idx >= TOUR_STEPS.length) {
    endTour();
    return;
  }
  state.tourIdx = idx;
  dismissHint();

  if (highlightedEl) {
    highlightedEl.classList.remove("tour-highlight");
    highlightedEl = null;
  }

  const step = TOUR_STEPS[idx];
  if (step.mode && mapCtrl.activeMode !== step.mode) {
    setModeUI(step.mode);
  }
  if (idx === 0 && !mapCtrl.splitEnabled) {
    const on = mapCtrl.toggleSplit(true);
    document.getElementById("toggle-split")?.classList.toggle("active", on);
  }

  const target = document.querySelector(step.selector);
  const backdrop = document.getElementById("tour-backdrop");
  const pop = document.getElementById("tour-popover");

  backdrop.classList.remove("hidden");
  pop.classList.remove("hidden");

  document.getElementById("tour-step-badge").textContent = `Step ${idx + 1} of ${TOUR_STEPS.length}`;
  document.getElementById("tour-title").textContent = step.title;
  document.getElementById("tour-body").textContent = step.body;
  document.getElementById("tour-prev").disabled = idx === 0;
  document.getElementById("tour-prev").style.opacity = idx === 0 ? "0.4" : "1";
  document.getElementById("tour-next").textContent = idx === TOUR_STEPS.length - 1 ? "Done" : "Next";

  if (target) {
    target.classList.add("tour-highlight");
    highlightedEl = target;
    const rect = target.getBoundingClientRect();
    const popW = 310;
    const popH = 165;
    let left = rect.right + 14;
    let top = rect.top;

    if (step.placement === "bottom") {
      left = Math.max(12, Math.min(window.innerWidth - popW - 12, rect.left + rect.width / 2 - popW / 2));
      top = rect.bottom + 12;
    } else {
      if (left + popW > window.innerWidth - 12) {
        left = Math.max(12, rect.left - popW - 14);
      }
      top = Math.max(60, Math.min(window.innerHeight - popH - 12, rect.top + rect.height / 2 - popH / 2));
    }
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }
}

function bindEvents() {
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      dismissHint();
      setModeUI(btn.dataset.mode);
    });
  });

  document.getElementById("toggle-split")?.addEventListener("click", (e) => {
    dismissHint();
    const on = mapCtrl.toggleSplit();
    e.currentTarget.classList.toggle("active", on);
  });

  document.getElementById("toggle-heatmap")?.addEventListener("click", () => {
    if (mapCtrl.activeMode === "sar") return;
    dismissHint();
    mapCtrl.toggleHeatmap();
    syncToolbarState();
  });

  document.getElementById("toggle-buildings")?.addEventListener("click", (e) => {
    const on = mapCtrl.toggleBuildings();
    e.currentTarget.classList.toggle("active", on);
  });

  document.getElementById("toggle-shelters")?.addEventListener("click", (e) => {
    const on = mapCtrl.toggleShelters();
    e.currentTarget.classList.toggle("active", on);
  });

  document.getElementById("btn-3d")?.addEventListener("click", () => {
    if (mapCtrl.activeMode === "optical") return;
    mapCtrl.toggle3D();
    syncToolbarState();
  });
  document.getElementById("btn-zoom-in")?.addEventListener("click", () => mapCtrl.zoomBy(0.75));
  document.getElementById("btn-zoom-out")?.addEventListener("click", () => mapCtrl.zoomBy(-0.75));
  document.getElementById("btn-reset-view")?.addEventListener("click", () => mapCtrl.resetView());

  document.getElementById("swiper-handle")?.addEventListener("pointerdown", () => dismissHint());
  document.getElementById("btn-dismiss-hint")?.addEventListener("click", () => dismissHint());

  document.querySelectorAll(".filter-tab").forEach((chip) => {
    chip.addEventListener("click", () => {
      dismissHint();
      state.activeFilter = chip.dataset.filter;
      document.querySelectorAll(".filter-tab").forEach((c) => c.classList.toggle("active", c === chip));
      applyFilter();
    });
  });

  document.getElementById("btn-close-detail").addEventListener("click", () => handleSelectFeature(null));

  document.getElementById("btn-download-pdf").addEventListener("click", () => {
    if (!state.activeAoiId) return;
    showToast("Preparing Situation Report PDF...");
    window.open(getPdfReportUrl(state.activeAoiId), "_blank");
  });

  document.getElementById("btn-export-geojson").addEventListener("click", () => {
    if (!state.activeAoiId) return;
    window.location.href = getGeoJsonExportUrl(state.activeAoiId);
  });

  const aboutModal = document.getElementById("about-modal");
  const closeAbout = () => {
    aboutModal.classList.add("hidden");
    aboutModal.classList.remove("flex");
  };
  document.getElementById("btn-about")?.addEventListener("click", () => {
    endTour();
    aboutModal.classList.remove("hidden");
    aboutModal.classList.add("flex");
  });
  document.getElementById("btn-close-about")?.addEventListener("click", closeAbout);
  aboutModal.addEventListener("click", (e) => {
    if (e.target === aboutModal) closeAbout();
  });

  document.getElementById("btn-tour")?.addEventListener("click", () => {
    closeAbout();
    renderTourStep(0);
  });
  document.getElementById("tour-skip")?.addEventListener("click", endTour);
  document.getElementById("tour-prev")?.addEventListener("click", () => renderTourStep(state.tourIdx - 1));
  document.getElementById("tour-next")?.addEventListener("click", () => renderTourStep(state.tourIdx + 1));

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (state.tourIdx >= 0) endTour();
      else if (!aboutModal.classList.contains("hidden")) closeAbout();
      else handleSelectFeature(null);
    }
  });
}

async function init() {
  mapCtrl = new VartaMapController({
    onBuildingSelect: (osmId, fly = false) => {
      const feat = state.allBuildings.find((f) => f.properties.osm_id === osmId);
      if (feat) handleSelectFeature(feat, fly);
    },
  });

  bindEvents();
  await mapCtrl.waitUntilReady();

  state.aois = await fetchAOIs();
  if (!state.aois.length) {
    showToast("No processed AOIs found.");
    return;
  }

  const defaultAoi = state.aois.find((a) => a.id === "borodianka_2022") || state.aois[0];
  await selectAOI(defaultAoi.id);
}

init();
