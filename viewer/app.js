// Highland Canopy viewer. No numbers are computed here: values come from data/, written by
// highland.viewer.build(). Display rounding only.

const LAYER_GROUPS = {
  s2: ["s2"],
  hillshade: ["hillshade"],
  patches: ["patches-fill", "patches-casing", "patches-line", "patches-weak"],
  below_floor: ["below-floor-line"],
  aoi: ["aoi-line"],
};
const OFF_BY_DEFAULT = new Set(["below_floor"]);
const PITCH_3D = 55;
const BACKGROUND = "#9a9a9a";

const $ = (id) => document.getElementById(id);
const el = (tag, text, attrs = {}) => {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
};
const num = (v, digits) => (v === null ? "not available" : v.toFixed(digits));
const pct = (v) => (v === null ? "not available" : `${Math.round(v * 100)} %`);
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function fail(text) {
  const message = $("message");
  message.textContent = text;
  message.hidden = false;
}

async function json(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
  return response.json();
}

function style(manifest) {
  const files = manifest.files;
  const url = (name) => `pmtiles://data/${files[name].file}`;
  const dem = () => ({
    type: "raster-dem",
    url: url("terrain"),
    encoding: files.terrain.encoding,
    tileSize: 256,
    bounds: files.terrain.bounds,
  });
  const colour = ["match", ["get", "year"]];
  for (const [year, hex] of Object.entries(manifest.years.colours)) colour.push(Number(year), hex);
  colour.push("#888888");
  const weak = ["in", ["get", "patch_id"], ["literal", manifest.weak_patch_ids]];
  const vector = (id, type, sourceLayer, paint, extra = {}) => ({
    id, type, source: "vectors", "source-layer": sourceLayer, paint, ...extra,
  });
  return {
    version: 8,
    sources: {
      terrain: dem(),
      "hillshade-dem": dem(),
      s2: { type: "raster", url: url("s2"), tileSize: 256, bounds: files.s2.bounds },
      vectors: { type: "vector", url: url("vectors") },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": BACKGROUND } },
      { id: "s2", type: "raster", source: "s2" },
      {
        id: "hillshade",
        type: "hillshade",
        source: "hillshade-dem",
        paint: {
          "hillshade-method": manifest.hillshade.method,
          "hillshade-illumination-direction": manifest.hillshade.direction_deg,
          "hillshade-illumination-altitude": manifest.hillshade.altitude_deg,
          "hillshade-illumination-anchor": manifest.hillshade.anchor,
          "hillshade-exaggeration": 0.35,
          // weak highlights, so the shading does not wash out the image beneath
          "hillshade-highlight-color": "rgba(255, 255, 255, 0.15)",
        },
      },
      vector("aoi-line", "line", "aoi", {
        "line-color": "#CC79A7", "line-width": 2, "line-dasharray": [3, 2],
      }),
      vector("below-floor-line", "line", "below_floor",
        { "line-color": "#d0d0d0", "line-width": 1.5 }, { layout: { visibility: "none" } }),
      vector("patches-fill", "fill", "patches", { "fill-color": colour, "fill-opacity": 0.45 }),
      // white casing under a year-coloured outline, so dark years stay visible on dark imagery
      vector("patches-casing", "line", "patches", { "line-color": "#ffffff", "line-width": 3.5 }),
      vector("patches-line", "line", "patches",
        { "line-color": colour, "line-width": 2 }, { filter: ["!", weak] }),
      vector("patches-weak", "line", "patches",
        { "line-color": colour, "line-width": 2, "line-dasharray": [2, 1.5] }, { filter: weak }),
      // hides the flat extension of the elevation data beyond the DEM
      vector("dem-outside", "fill", "dem_outside", { "fill-color": BACKGROUND }),
    ],
  };
}

function popupContent(p) {
  const box = el("div", null, { class: "popup" });
  box.append(el("h3", p.patch_id));
  if (p.weak) {
    box.append(el("p", "Weakly supported, check before relying on it (ADR 0029)", { class: "weak" }));
  }
  box.append(el("p", `Season-year label ${p.year}: event in ${p.year_from} or ${p.year_to}`));
  const list = el("dl");
  const add = (term, value) => list.append(el("dt", term), el("dd", value));
  const lower = p.at_aoi_edge || p.at_mask_edge;
  add("NBR drop", num(p.drop_mean, 2));
  add("Area", `${num(p.area_ha, 2)} ha${lower ? " (lower bound)" : ""}`);
  add("Mean slope", `${num(p.slope_mean, 1)}° (surface model; edges can inflate it)`);
  add("Terrain-shadow share", `${pct(p.shadow_share)} (the flag hardly fires here)`);
  add("Back above the detection level after 1 y / 2 y",
    `${pct(p.sh_above_lvl_1y)} / ${pct(p.sh_above_lvl_2y)} (not evidence of vegetation)`);
  add("Season-unconfirmed cells", pct(p.sh_season_unc));
  add("One-year-dip cells", pct(p.sh_dip));
  box.append(list);
  return box;
}

export async function start(maplibregl, pmtiles) {
  if (!document.createElement("canvas").getContext("webgl2")) {
    fail("This map needs WebGL2, which this browser or device does not provide.");
    return;
  }
  let manifest;
  let patches;
  try {
    manifest = await json("data/manifest.json");
    patches = (await json(`data/${manifest.files.patches_index.file}`)).patches;
  } catch (error) {
    fail(`Could not load the map data (${error.message}).`);
    return;
  }

  document.title = manifest.title;
  $("title").textContent = manifest.title;
  $("footer").textContent = manifest.footer;
  for (const text of manifest.about) $("about").append(el("p", text));

  const protocol = new pmtiles.Protocol();
  maplibregl.addProtocol("pmtiles", protocol.tile);
  // the camera may go out to the edge of the grey mask; the first view fits the AOI
  const [west, south, east, north] = manifest.max_bounds;
  const map = new maplibregl.Map({
    container: "map",
    style: style(manifest),
    bounds: manifest.aoi_bounds,
    maxBounds: [[west, south], [east, north]],
    pitch: PITCH_3D,
    maxPitch: 70,
    attributionControl: {
      compact: true,
      customAttribution: [manifest.files.s2.attribution, manifest.files.terrain.attribution],
    },
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
  // a scale bar is only true without perspective: shown in the 2D top-down view alone
  const scaleBar = new maplibregl.ScaleControl();
  window.highland = { map, ready: false };

  // ---- view -----------------------------------------------------------------------------------
  let exaggeration = manifest.default_exaggeration;
  let flat = false;
  const applyTerrain = () => {
    map.setTerrain(flat ? null : { source: "terrain", exaggeration });
    $("exaggeration-text").textContent = flat
      ? `2D top-down view, no relief (3D vertical exaggeration: ${exaggeration}×)`
      : `Vertical exaggeration: ${exaggeration}×`;
  };
  for (const factor of manifest.exaggeration_options) {
    const button = el("button", `${factor}×`, {
      type: "button",
      "aria-pressed": String(factor === exaggeration),
      "aria-label": `Vertical exaggeration ${factor} times`,
    });
    button.addEventListener("click", () => {
      exaggeration = factor;
      for (const other of $("exaggeration").children) {
        other.setAttribute("aria-pressed", String(other === button));
      }
      applyTerrain();
    });
    $("exaggeration").append(button);
  }
  $("top-down").addEventListener("click", () => {
    flat = !flat;
    $("top-down").setAttribute("aria-pressed", String(flat));
    applyTerrain();
    if (flat) {
      map.addControl(scaleBar, "bottom-right"); // stacks above the attribution
      map.dragRotate.disable();
      map.touchPitch.disable();
    } else {
      map.removeControl(scaleBar);
      map.dragRotate.enable();
      map.touchPitch.enable();
    }
    map.easeTo({ pitch: flat ? 0 : PITCH_3D, bearing: 0, duration: reducedMotion() ? 0 : 500 });
  });

  // ---- layers and legends ---------------------------------------------------------------------
  for (const [key, ids] of Object.entries(LAYER_GROUPS)) {
    const legend = manifest.legends[key];
    const block = el("div", null, { class: "layer" });
    const label = el("label", null, { class: "check" });
    const box = el("input", null, { type: "checkbox", id: `layer-${key}`, autocomplete: "off" });
    box.checked = !OFF_BY_DEFAULT.has(key);
    box.addEventListener("change", () => {
      for (const id of ids) {
        map.setLayoutProperty(id, "visibility", box.checked ? "visible" : "none");
      }
    });
    label.append(box, ` ${legend.title}`);
    block.append(label);
    const details = el("div", null, { class: "legend" });
    if (key === "patches") {
      const scale = el("ul", null, { class: "scale", "aria-label": "Colour by season-year label" });
      for (const [year, hex] of Object.entries(manifest.years.colours)) {
        const item = el("li");
        const swatch = el("span", null, { class: "swatch" });
        swatch.style.background = hex;
        item.append(swatch, year);
        scale.append(item);
      }
      details.append(scale);
    } else {
      details.append(el("span", null, { class: `key key-${key}`, "aria-hidden": "true" }));
    }
    for (const note of legend.notes) details.append(el("p", note));
    block.append(details);
    $("layers").append(block);
  }

  // ---- popup and patch list -------------------------------------------------------------------
  const byId = new Map(patches.map((p) => [p.patch_id, p]));
  let popup = null;
  const openPopup = (patch, lngLat) => {
    if (popup) popup.remove();
    popup = new maplibregl.Popup({ maxWidth: "320px" })
      .setLngLat(lngLat)
      .setDOMContent(popupContent(patch))
      .addTo(map);
  };
  map.on("click", "patches-fill", (event) => {
    const patch = byId.get(event.features[0].properties.patch_id);
    if (patch) openPopup(patch, event.lngLat);
  });
  map.on("mouseenter", "patches-fill", () => { map.getCanvas().style.cursor = "pointer"; });
  map.on("mouseleave", "patches-fill", () => { map.getCanvas().style.cursor = ""; });

  const rows = new Map();
  for (const patch of patches) {
    const row = el("tr");
    const button = el("button", patch.patch_id, { type: "button", class: "link" });
    button.addEventListener("click", () => {
      const view = { center: [patch.lon, patch.lat], zoom: 15 };
      if (reducedMotion()) map.jumpTo(view);
      else map.flyTo(view);
      openPopup(patch, view.center);
    });
    const cell = el("td");
    cell.append(button);
    if (patch.weak) cell.append(el("span", " (check)", { class: "weak" }));
    const lower = patch.at_aoi_edge || patch.at_mask_edge;
    const area = el("td", `${lower ? "≥ " : ""}${num(patch.area_ha, 2)}`);
    if (lower) area.title = "Lower bound: touches the AOI or forest-mask edge";
    row.append(el("td", String(patch.year)), cell, area);
    rows.set(patch.patch_id, row);
    $("patch-list").tBodies[0].append(row);
  }

  // ---- year filter ----------------------------------------------------------------------------
  const { first, last, counts } = manifest.years;
  const from = $("year-from");
  const to = $("year-to");
  for (const input of [from, to]) Object.assign(input, { min: first, max: last });
  from.value = first;
  to.value = last;
  for (let year = first; year <= last; year += 1) {
    $("year-ticks").append(el("option", null, { value: year }));
  }
  $("year-counts").textContent = "Patches per label year: "
    + Object.entries(counts).filter(([, n]) => n > 0).map(([y, n]) => `${y}: ${n}`).join(", ");

  const applyYears = () => {
    const low = Number(from.value);
    const high = Number(to.value);
    const could = document.querySelector("input[name=mode]:checked").value === "could";
    // "could": the event lies in year_from..year_to; "label": the label year is year_to
    const inRange = (p) => (could
      ? p.year_from <= high && p.year_to >= low
      : p.year_to >= low && p.year_to <= high);
    const patchFilter = could
      ? ["all", ["<=", ["get", "year_from"], high], [">=", ["get", "year_to"], low]]
      : ["all", [">=", ["get", "year_to"], low], ["<=", ["get", "year_to"], high]];
    const weak = ["in", ["get", "patch_id"], ["literal", manifest.weak_patch_ids]];
    map.setFilter("patches-fill", patchFilter);
    map.setFilter("patches-casing", patchFilter);
    map.setFilter("patches-line", ["all", patchFilter, ["!", weak]]);
    map.setFilter("patches-weak", ["all", patchFilter, weak]);
    map.setFilter("below-floor-line", patchFilter);
    let shown = 0;
    for (const patch of patches) {
      const keep = inRange(patch);
      rows.get(patch.patch_id).hidden = !keep;
      if (keep) shown += 1;
    }
    if (popup) popup.remove();
    $("year-from-value").textContent = low;
    $("year-to-value").textContent = high;
    $("year-readout").textContent =
      `Showing ${shown} of ${patches.length} patches, ${low} to ${high}`;
  };
  from.addEventListener("input", () => {
    if (Number(from.value) > Number(to.value)) to.value = from.value;
    applyYears();
  });
  to.addEventListener("input", () => {
    if (Number(to.value) < Number(from.value)) from.value = to.value;
    applyYears();
  });
  for (const radio of document.querySelectorAll("input[name=mode]")) {
    radio.addEventListener("change", applyYears);
  }

  map.once("load", () => {
    // on narrow screens start with the licence text folded behind its "i" button
    if (window.matchMedia("(max-width: 700px)").matches) {
      map.getContainer().querySelector(".maplibregl-ctrl-attrib")
        ?.classList.remove("maplibregl-compact-show");
    }
    applyTerrain();
    applyYears();
    map.once("idle", () => { window.highland.ready = true; });
  });
}

$("panel-toggle").addEventListener("click", () => {
  const collapsed = document.body.classList.toggle("panel-collapsed");
  $("panel-toggle").setAttribute("aria-expanded", String(!collapsed));
  if (window.highland) window.highland.map.resize();
});
