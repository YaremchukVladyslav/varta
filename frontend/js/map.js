/**
 * MapLibre GL JS dual-map controller:
 * synchronized Before/After split view, raster overlays, 3D footprints, and shelter routing.
 */

function createBasemapStyle(isBefore) {
  return {
    version: 8,
    sources: {
      "esri-imagery": {
        type: "raster",
        tiles: [
          "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        ],
        tileSize: 256,
        maxzoom: 17,
        attribution: "&copy; Esri, Maxar | &copy; OpenStreetMap | Copernicus Sentinel-1/2",
      },
      "esri-dark-ref": {
        type: "raster",
        tiles: [
          "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
        ],
        tileSize: 256,
        maxzoom: 16,
      },
    },
    layers: [
      {
        id: "esri-imagery-layer",
        type: "raster",
        source: "esri-imagery",
        paint: {
          "raster-brightness-max": isBefore ? 0.62 : 0.74,
          "raster-saturation": isBefore ? -0.32 : -0.18,
          "raster-contrast": 0.10,
        },
      },
      {
        id: "esri-dark-ref-layer",
        type: "raster",
        source: "esri-dark-ref",
        paint: {
          "raster-opacity": 0.70,
        },
      },
    ],
  };
}

const EMPTY_FC = { type: "FeatureCollection", features: [] };

export class VartaMapController {
  constructor({ onBuildingSelect }) {
    this.onBuildingSelect = onBuildingSelect;
    this.swiperPct = 34;
    this.splitEnabled = true;
    this.activeMode = "triage"; // "triage" | "optical" | "sar"
    this.showHeatmap = true;
    this.showBuildings = true;
    this.showShelters = true;
    this.is3D = true;
    this.currentBounds = null;
    this.urbanBounds = null;
    this.overlayUrls = {};
    this.imageCoords = null;
    this.loadedOverlays = new Set();
    this.pinMarkers = [];
    this.syncing = false;
    this.ready = false;

    this.beforeMap = new maplibregl.Map({
      container: "map-before",
      style: createBasemapStyle(true),
      center: [29.9275, 50.6485],
      zoom: 14.8,
      minZoom: 11.5,
      maxZoom: 18.2,
      pitch: 42,
      bearing: -8,
      maxPitch: 65,
      attributionControl: false,
    });

    this.afterMap = new maplibregl.Map({
      container: "map-after",
      style: createBasemapStyle(false),
      center: [29.9275, 50.6485],
      zoom: 14.8,
      minZoom: 11.5,
      maxZoom: 18.2,
      pitch: 42,
      bearing: -8,
      maxPitch: 65,
      attributionControl: false,
    });

    this._bindSync();
    this._bindSwiperDrag();
  }

  async waitUntilReady() {
    await Promise.all([
      new Promise((resolve) => (this.beforeMap.loaded() ? resolve() : this.beforeMap.once("load", resolve))),
      new Promise((resolve) => (this.afterMap.loaded() ? resolve() : this.afterMap.once("load", resolve))),
    ]);
    this._initVectorLayers(this.beforeMap, false);
    this._initVectorLayers(this.afterMap, true);
    this.ready = true;
    this._applyModeVisuals();
  }

  _bindSync() {
    const zeroPad = { top: 0, bottom: 0, left: 0, right: 0 };
    const sync = (src, dst) => {
      if (this.syncing) return;
      this.syncing = true;
      dst.jumpTo({
        center: src.getCenter(),
        zoom: src.getZoom(),
        bearing: src.getBearing(),
        pitch: src.getPitch(),
        padding: src.getPadding ? src.getPadding() : zeroPad,
      });
      this.syncing = false;
    };

    const stopOther = (other) => {
      if (!this.syncing) other.stop();
    };
    for (const evt of ["mousedown", "touchstart", "wheel"]) {
      this.beforeMap.getCanvas().addEventListener(evt, () => stopOther(this.afterMap), { passive: true });
      this.afterMap.getCanvas().addEventListener(evt, () => stopOther(this.beforeMap), { passive: true });
    }

    this.beforeMap.on("move", () => sync(this.beforeMap, this.afterMap));
    this.afterMap.on("move", () => sync(this.afterMap, this.beforeMap));
    this.beforeMap.on("resize", () => sync(this.beforeMap, this.afterMap));
    this.afterMap.on("resize", () => sync(this.afterMap, this.beforeMap));
  }

  _bindSwiperDrag() {
    const handle = document.getElementById("swiper-handle");
    const stage = document.getElementById("map-stage");
    let dragging = false;

    const updateFromClientX = (clientX) => {
      const rect = stage.getBoundingClientRect();
      const pct = Math.max(2, Math.min(98, ((clientX - rect.left) / rect.width) * 100));
      this.swiperPct = pct;
      this._applyClip();
    };

    handle.addEventListener("pointerdown", (e) => {
      dragging = true;
      handle.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    window.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      updateFromClientX(e.clientX);
    });
    window.addEventListener("pointerup", () => {
      dragging = false;
    });
  }

  _applyClip() {
    const afterEl = document.getElementById("map-after");
    const handle = document.getElementById("swiper-handle");
    const labels = document.getElementById("swiper-labels");

    // Clip top map according to current slider position
    if (this.splitEnabled) {
      afterEl.style.clipPath = `inset(0 0 0 ${this.swiperPct}%)`;
      handle.style.left = `${this.swiperPct}%`;
      handle.style.display = "flex";
      labels.style.display = "flex";
    } else {
      afterEl.style.clipPath = "inset(0 0 0 0%)";
      handle.style.display = "none";
      labels.style.display = "none";
    }
  }

  _initVectorLayers(map, isAfter) {
    map.addSource("buildings-src", { type: "geojson", data: EMPTY_FC });
    map.addSource("hover-src", { type: "geojson", data: EMPTY_FC });
    map.addSource("selected-src", { type: "geojson", data: EMPTY_FC });
    map.addSource("shelters-src", { type: "geojson", data: EMPTY_FC });
    map.addSource("route-src", { type: "geojson", data: EMPTY_FC });

    if (!isAfter) {
      map.addLayer({
        id: "buildings-fill",
        type: "fill",
        source: "buildings-src",
        paint: {
          "fill-color": "#94a3b8",
          "fill-opacity": 0.14,
        },
      });
      map.addLayer({
        id: "buildings-outline",
        type: "line",
        source: "buildings-src",
        paint: {
          "line-color": "rgba(203, 213, 225, 0.36)",
          "line-width": 0.8,
        },
      });
    } else {
      map.addLayer({
        id: "buildings-fill",
        type: "fill",
        source: "buildings-src",
        paint: {
          "fill-color": [
            "match",
            ["get", "priority_tier"],
            "critical", "#ef4444",
            "high", "#f97316",
            "moderate", "#eab308",
            "#64748b",
          ],
          "fill-opacity": [
            "match",
            ["get", "priority_tier"],
            "critical", 0.74,
            "high", 0.60,
            "moderate", 0.30,
            0.14,
          ],
        },
      });

      map.addLayer({
        id: "buildings-outline",
        type: "line",
        source: "buildings-src",
        paint: {
          "line-color": [
            "match",
            ["get", "priority_tier"],
            "critical", "#fecaca",
            "high", "#fed7aa",
            "moderate", "rgba(253, 224, 71, 0.62)",
            "rgba(148, 163, 184, 0.42)",
          ],
          "line-width": [
            "match",
            ["get", "priority_tier"],
            "critical", 2.0,
            "high", 1.35,
            "moderate", 0.9,
            0.7,
          ],
        },
      });

      map.addLayer({
        id: "buildings-3d",
        type: "fill-extrusion",
        source: "buildings-src",
        filter: ["in", ["get", "priority_tier"], ["literal", ["critical", "high", "moderate"]]],
        paint: {
          "fill-extrusion-color": [
            "match",
            ["get", "priority_tier"],
            "critical", "#dc2626",
            "high", "#ea580c",
            "#ca8a04",
          ],
          "fill-extrusion-height": [
            "max",
            ["*", ["coalesce", ["get", "est_levels"], 1], 4.2],
            ["match", ["get", "priority_tier"], "critical", 16, "high", 11, 5],
          ],
          "fill-extrusion-base": 0,
          "fill-extrusion-opacity": 0.84,
        },
      });
    }

    map.addLayer({
      id: "hover-outline",
      type: "line",
      source: "hover-src",
      paint: {
        "line-color": "#38bdf8",
        "line-width": 3.0,
      },
    });

    map.addLayer({
      id: "selected-outline",
      type: "line",
      source: "selected-src",
      paint: {
        "line-color": "#38bdf8",
        "line-width": 3.8,
      },
    });

    map.addLayer({
      id: "shelter-route",
      type: "line",
      source: "route-src",
      paint: {
        "line-color": "#10b981",
        "line-width": 3,
        "line-dasharray": [2, 2],
      },
    });

    map.addLayer({
      id: "shelters-circle",
      type: "circle",
      source: "shelters-src",
      paint: {
        "circle-radius": 6.5,
        "circle-color": "#10b981",
        "circle-stroke-color": "#ecfdf5",
        "circle-stroke-width": 2,
      },
    });

    const clickLayers = isAfter ? ["buildings-3d", "buildings-fill"] : ["buildings-fill"];
    clickLayers.forEach((lid) => {
      map.on("mouseenter", lid, () => {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", lid, () => {
        map.getCanvas().style.cursor = "";
      });
      map.on("click", lid, (e) => {
        if (!e.features || !e.features.length) return;
        const osmId = e.features[0].properties.osm_id;
        if (this.onBuildingSelect) this.onBuildingSelect(osmId);
      });
    });
  }

  _setImageOverlay(map, sourceId, layerId, url, coords, opacity, visible, brightnessMax = 1.0, beforeLayerId = "buildings-fill") {
    if (map.getLayer(layerId)) map.removeLayer(layerId);
    if (map.getSource(sourceId)) map.removeSource(sourceId);
    if (!url) return;

    map.addSource(sourceId, {
      type: "image",
      url: `${url}?v=16`,
      coordinates: coords,
    });
    map.addLayer(
      {
        id: layerId,
        type: "raster",
        source: sourceId,
        layout: { visibility: visible ? "visible" : "none" },
        paint: {
          "raster-opacity": opacity,
          "raster-brightness-max": brightnessMax,
          "raster-fade-duration": 0,
          "raster-resampling": "linear",
        },
      },
      map.getLayer(beforeLayerId) ? beforeLayerId : undefined
    );
  }

  _ensureOverlayLoaded(key) {
    if (this.loadedOverlays.has(key) || !this.imageCoords) return;
    const url = this.overlayUrls[key];
    if (!url) return;
    if (key === "before_rgb") {
      this._setImageOverlay(this.beforeMap, "img-before", "layer-before-rgb", url, this.imageCoords, 0.94, true, 0.92);
    } else if (key === "after_rgb") {
      this._setImageOverlay(this.afterMap, "img-after", "layer-after-rgb", url, this.imageCoords, 0.94, true, 0.92);
    } else if (key === "sar_change") {
      this._setImageOverlay(this.afterMap, "img-sar", "layer-sar", url, this.imageCoords, 0.95, true, 1.0);
    } else if (key === "fusion_heatmap") {
      this._setImageOverlay(this.afterMap, "img-fusion", "layer-fusion", url, this.imageCoords, 0.65, true, 1.0);
    }
    this.loadedOverlays.add(key);
  }

  _applyModeVisuals() {
    const setVis = (map, lid, vis) => {
      if (map.getLayer(lid)) map.setLayoutProperty(lid, "visibility", vis ? "visible" : "none");
    };
    const setOpacity = (map, lid, val) => {
      if (map.getLayer(lid)) map.setPaintProperty(lid, "raster-opacity", val);
    };

    const mode = this.activeMode;

    // Lazy-load optical and SAR overlays on demand
    if (mode === "optical") {
      this._ensureOverlayLoaded("before_rgb");
      this._ensureOverlayLoaded("after_rgb");
    } else if (mode === "sar") {
      this._ensureOverlayLoaded("sar_change");
    }
    if (this.showHeatmap) {
      this._ensureOverlayLoaded("fusion_heatmap");
    }

    // 1. Base imagery per mode
    setVis(this.beforeMap, "layer-before-rgb", mode === "optical");
    setVis(this.afterMap, "layer-after-rgb", mode === "optical");
    setVis(this.afterMap, "layer-sar", mode === "sar");
    if (mode === "sar") {
      setOpacity(this.afterMap, "layer-sar", 0.95);
    }

    // 2. Heatmap overlay (disabled in SAR view)
    const showHeatNow = this.showHeatmap && mode !== "sar";
    setVis(this.afterMap, "layer-fusion", showHeatNow);
    if (showHeatNow) {
      const heatOpacity = !this.showBuildings ? 0.90 : mode === "triage" ? 0.65 : 0.55;
      setOpacity(this.afterMap, "layer-fusion", heatOpacity);
    }

    // 3. Building footprints & 3D extrusions
    const show3d = this.showBuildings && this.is3D && mode === "triage";
    for (const m of [this.beforeMap, this.afterMap]) {
      setVis(m, "buildings-fill", this.showBuildings);
      setVis(m, "buildings-outline", this.showBuildings);
      setVis(m, "shelters-circle", this.showShelters);
      setVis(m, "shelter-route", this.showShelters);
    }
    setVis(this.afterMap, "buildings-3d", show3d);

    if (this.afterMap.getLayer("buildings-fill")) {
      const optOrSar = mode === "optical" || mode === "sar";
      this.afterMap.setPaintProperty(
        "buildings-fill",
        "fill-opacity",
        optOrSar
          ? ["match", ["get", "priority_tier"], "critical", 0.22, "high", 0.12, 0.0]
          : ["match", ["get", "priority_tier"], "critical", 0.74, "high", 0.60, "moderate", 0.30, 0.14]
      );
      this.afterMap.setPaintProperty(
        "buildings-outline",
        "line-color",
        optOrSar
          ? [
              "match",
              ["get", "priority_tier"],
              "critical", "#fca5a5",
              "high", "rgba(253,186,116,0.78)",
              "rgba(148,163,184,0.16)",
            ]
          : [
              "match",
              ["get", "priority_tier"],
              "critical", "#fecaca",
              "high", "#fed7aa",
              "moderate", "rgba(253, 224, 71, 0.62)",
              "rgba(148, 163, 184, 0.42)",
            ]
      );
    }

    this.pinMarkers.forEach((mk) => {
      mk.getElement().style.display = this.showBuildings ? "flex" : "none";
    });

    const resNote = document.getElementById("mode-res-badge");
    if (resNote) {
      const baseLabel = {
        triage: "Damage Map · Copernicus S1 + S2",
        optical: "Sentinel-2 L2A · Natural Color (10m/px)",
        sar: "Sentinel-1 SAR · All-Weather Radar",
      }[mode] || "";
      resNote.textContent = showHeatNow ? `${baseLabel} + Heatmap` : baseLabel;
    }

    this._applyClip();
  }

  _computeUrbanBounds(features, fallbackBounds) {
    if (!features || features.length < 10) return fallbackBounds;
    const lons = [];
    const lats = [];
    for (const f of features) {
      const c = f.properties && f.properties.centroid;
      if (c && c.length === 2) {
        lons.push(c[0]);
        lats.push(c[1]);
      }
    }
    if (lons.length < 10) return fallbackBounds;
    lons.sort((a, b) => a - b);
    lats.sort((a, b) => a - b);
    const p = (arr, q) => arr[Math.min(arr.length - 1, Math.max(0, Math.floor(arr.length * q)))];
    return [p(lons, 0.02), p(lats, 0.02), p(lons, 0.98), p(lats, 0.98)];
  }

  _renderTopPinMarkers(features) {
    this.pinMarkers.forEach((m) => m.remove());
    this.pinMarkers = [];

    const top5 = (features || []).slice(0, 5);
    const placed = [];

    top5.forEach((feat, i) => {
      const p = feat.properties;
      if (p.priority_tier !== "critical" && p.priority_tier !== "high") return;
      const c = p.centroid;
      if (!c || c.length !== 2) return;

      let offset = [0, 0];
      for (const prev of placed) {
        const dLon = Math.abs(c[0] - prev[0]);
        const dLat = Math.abs(c[1] - prev[1]);
        if (dLon < 0.0022 && dLat < 0.0016) {
          offset = [15, 8];
          break;
        }
      }
      placed.push(c);

      const el = document.createElement("button");
      el.type = "button";
      el.className = `map-rank-pin ${p.priority_tier === "critical" ? "pin-critical" : "pin-high"}`;
      el.innerHTML = `<span>${i + 1}</span>`;
      el.title = `#${i + 1} ${p.name} (Score ${p.rts_score}/100)`;
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (this.onBuildingSelect) this.onBuildingSelect(p.osm_id, true);
      });

      const marker = new maplibregl.Marker({ element: el, anchor: "center", offset })
        .setLngLat(c)
        .addTo(this.afterMap);
      this.pinMarkers.push(marker);
    });
  }

  loadAOI(summary, buildingsFc, sheltersFc) {
    const [[west, south], [east, north]] = summary.bounds;
    this.currentBounds = [west, south, east, north];
    this.urbanBounds = this._computeUrbanBounds(buildingsFc.features, this.currentBounds);

    this.imageCoords = [
      [west, north],
      [east, north],
      [east, south],
      [west, south],
    ];
    this.overlayUrls = summary.overlays || {};
    this.loadedOverlays.clear();

    // Reset raster overlays when switching AOI
    for (const [m, sid, lid] of [
      [this.beforeMap, "img-before", "layer-before-rgb"],
      [this.afterMap, "img-after", "layer-after-rgb"],
      [this.afterMap, "img-sar", "layer-sar"],
      [this.afterMap, "img-fusion", "layer-fusion"],
    ]) {
      if (m.getLayer(lid)) m.removeLayer(lid);
      if (m.getSource(sid)) m.removeSource(sid);
    }

    this.setBuildings(buildingsFc);
    this.setShelters(sheltersFc);
    this.clearSelection();
    this._applyModeVisuals();
    this.resetView(true);
  }

  resetView(instant = false) {
    const targetBox = this.urbanBounds || this.currentBounds;
    if (!targetBox) return;
    this.beforeMap.stop();
    const zeroPad = { top: 0, bottom: 0, left: 0, right: 0 };
    const cam = this.afterMap.cameraForBounds(targetBox, {
      padding: { top: 44, bottom: 86, left: 42, right: 56 },
    });
    const zoomBoost = this.activeMode === "optical" ? -0.15 : 0.20;
    const targetZoom = cam ? Math.min(cam.zoom + zoomBoost, 16.0) : 14.6;
    const targetPitch = this.is3D && this.activeMode !== "optical" ? 42 : 0;
    const targetBearing = this.is3D && this.activeMode !== "optical" ? -8 : 0;
    const center = cam ? cam.center : this.afterMap.getCenter();

    if (instant) {
      this.afterMap.jumpTo({ center, zoom: targetZoom, pitch: targetPitch, bearing: targetBearing, padding: zeroPad });
    } else {
      this.afterMap.flyTo({ center, zoom: targetZoom, pitch: targetPitch, bearing: targetBearing, padding: zeroPad, duration: 650 });
    }
  }

  setMode(modeName) {
    this.activeMode = modeName;
    this.beforeMap.stop();
    const zeroPad = { top: 0, bottom: 0, left: 0, right: 0 };
    if (modeName === "optical") {
      this.splitEnabled = true;
      if (this.swiperPct < 15 || this.swiperPct > 85) this.swiperPct = 50;
      const targetBox = this.urbanBounds || this.currentBounds;
      const cam = targetBox ? this.afterMap.cameraForBounds(targetBox, { padding: 40 }) : null;
      this.afterMap.easeTo({
        center: cam ? cam.center : this.afterMap.getCenter(),
        zoom: cam ? Math.min(cam.zoom - 0.15, 14.4) : 14.2,
        pitch: 0,
        bearing: 0,
        padding: zeroPad,
        duration: 550,
      });
    } else if (this.is3D && this.afterMap.getPitch() < 20) {
      this.afterMap.easeTo({ pitch: 42, bearing: -8, padding: zeroPad, duration: 550 });
    }
    this._applyModeVisuals();
    return this.splitEnabled;
  }

  toggleSplit(forced = null) {
    this.splitEnabled = forced !== null ? forced : !this.splitEnabled;
    if (this.splitEnabled && (this.swiperPct < 8 || this.swiperPct > 92)) {
      this.swiperPct = 45;
    }
    this._applyClip();
    return this.splitEnabled;
  }

  toggleHeatmap(forced = null) {
    if (this.activeMode === "sar" && forced === null) return false;
    this.showHeatmap = forced !== null ? forced : !this.showHeatmap;
    this._applyModeVisuals();
    return this.showHeatmap && this.activeMode !== "sar";
  }

  toggleBuildings() {
    this.showBuildings = !this.showBuildings;
    this._applyModeVisuals();
    return this.showBuildings;
  }

  toggleShelters() {
    this.showShelters = !this.showShelters;
    this._applyModeVisuals();
    return this.showShelters;
  }

  toggle3D() {
    if (this.activeMode === "optical") {
      this.beforeMap.stop();
      this.afterMap.easeTo({ pitch: 0, bearing: 0, duration: 250 });
      return false;
    }
    this.is3D = !this.is3D;
    this.beforeMap.stop();
    this.afterMap.easeTo({
      pitch: this.is3D ? 45 : 0,
      bearing: this.is3D ? -10 : 0,
      duration: 500,
    });
    this._applyModeVisuals();
    return this.is3D;
  }

  zoomBy(delta) {
    this.beforeMap.stop();
    const nextZoom = Math.max(11.5, Math.min(18.2, this.afterMap.getZoom() + delta));
    this.afterMap.easeTo({ zoom: nextZoom, duration: 250 });
  }

  setBuildings(fc) {
    for (const m of [this.beforeMap, this.afterMap]) {
      m.getSource("buildings-src")?.setData(fc);
    }
    this._renderTopPinMarkers(fc.features || []);
  }

  setShelters(fc) {
    for (const m of [this.beforeMap, this.afterMap]) {
      m.getSource("shelters-src")?.setData(fc);
    }
  }

  hoverFeature(feature) {
    const fc = feature ? { type: "FeatureCollection", features: [feature] } : EMPTY_FC;
    for (const m of [this.beforeMap, this.afterMap]) {
      m.getSource("hover-src")?.setData(fc);
    }
  }

  selectFeature(feature, fly = false) {
    const selFc = feature ? { type: "FeatureCollection", features: [feature] } : EMPTY_FC;
    let routeFc = EMPTY_FC;

    if (feature) {
      const p = feature.properties;
      const c = p.centroid;
      const sh = p.nearest_shelter && p.nearest_shelter.coordinates;
      if (c && c.length === 2 && sh && sh.length === 2) {
        routeFc = {
          type: "FeatureCollection",
          features: [
            {
              type: "Feature",
              geometry: { type: "LineString", coordinates: [c, sh] },
              properties: {},
            },
          ],
        };
      }
      if (fly && c && c.length === 2) {
        if (this.splitEnabled && this.swiperPct > 20) {
          this.swiperPct = 16;
          this._applyClip();
        }
        this.beforeMap.stop();
        this.afterMap.flyTo({
          center: c,
          offset: [-178, 0],
          padding: { top: 0, bottom: 0, left: 0, right: 0 },
          zoom: Math.max(this.afterMap.getZoom(), 16.3),
          pitch: this.is3D && this.activeMode === "triage" ? 48 : 0,
          duration: 700,
        });
      }
    }

    for (const m of [this.beforeMap, this.afterMap]) {
      m.getSource("selected-src")?.setData(selFc);
      m.getSource("route-src")?.setData(routeFc);
    }
  }

  clearSelection() {
    this.selectFeature(null, false);
  }
}
