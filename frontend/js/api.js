/** VARTA REST API client */

const API_BASE = "/api/v1";

export async function fetchAOIs() {
  const res = await fetch(`${API_BASE}/aois`);
  if (!res.ok) throw new Error(`Failed to fetch AOIs: ${res.status}`);
  const data = await res.json();
  return data.aois || [];
}

export async function fetchSummary(aoiId) {
  const res = await fetch(`${API_BASE}/aois/${encodeURIComponent(aoiId)}/summary`);
  if (!res.ok) throw new Error(`Failed to fetch summary: ${res.status}`);
  return res.json();
}

export async function fetchBuildings(aoiId) {
  const res = await fetch(`${API_BASE}/aois/${encodeURIComponent(aoiId)}/buildings`);
  if (!res.ok) throw new Error(`Failed to fetch buildings: ${res.status}`);
  return res.json();
}

export async function fetchShelters(aoiId) {
  const res = await fetch(`${API_BASE}/aois/${encodeURIComponent(aoiId)}/shelters`);
  if (!res.ok) throw new Error(`Failed to fetch shelters: ${res.status}`);
  return res.json();
}

export function getPdfReportUrl(aoiId) {
  return `${API_BASE}/aois/${encodeURIComponent(aoiId)}/report.pdf`;
}

export function getGeoJsonExportUrl(aoiId) {
  return `${API_BASE}/aois/${encodeURIComponent(aoiId)}/export.geojson`;
}

