"""Smoke test of the built viewer in a real browser (local only: `pytest -m viewer`).

Needs `viewer/data/` and the pinned CDN files (`python -m highland.viewer vendor`, or network).
HIGHLAND_CHROMIUM: path of the browser executable if Playwright's own is not installed.
HIGHLAND_SCREENSHOTS: folder to save screenshots into.
"""

import json
import os
import re
import threading
import urllib.error
from pathlib import Path

import pytest

from highland import viewer as V

pytest.importorskip("playwright")
pytest.importorskip("pytest_playwright")

VIEWER = Path(__file__).resolve().parents[1] / "viewer"
pytestmark = [
    pytest.mark.viewer,
    pytest.mark.skipif(not (VIEWER / "data" / "manifest.json").exists(), reason="no viewer/data"),
]


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    exe = os.environ.get("HIGHLAND_CHROMIUM")
    return {**browser_type_launch_args, **({"executable_path": exe} if exe else {})}


@pytest.fixture(scope="module")
def vendor():
    try:
        return V.fetch_vendor()
    except (urllib.error.URLError, TimeoutError) as exc:
        pytest.skip(f"CDN files are not cached and cannot be downloaded: {exc}")


@pytest.fixture(scope="module")
def server():
    srv = V.make_server(VIEWER, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/"
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def viewer_page(context, server, vendor):
    errors: list[str] = []
    outside: list[str] = []

    def route(r):
        url = r.request.url
        pinned = url.split("?")[0]
        if pinned in vendor:
            kind = "text/css" if pinned.endswith(".css") else "text/javascript"
            r.fulfill(
                body=vendor[pinned].read_bytes(),
                content_type=kind,
                headers={"access-control-allow-origin": "*"},
            )
        elif url.startswith(server):
            r.continue_()
        else:
            outside.append(url)
            r.abort()

    context.route("**/*", route)
    page = context.new_page()
    page.set_viewport_size({"width": 1400, "height": 900})
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(server)
    _ready(page)
    yield page
    assert errors == []
    assert outside == []


def _ready(page):
    page.wait_for_function("window.highland && window.highland.ready", timeout=90_000)


def _settle(page):
    page.wait_for_function(
        "highland.map.loaded() && !highland.map.isMoving() && highland.map.areTilesLoaded()",
        timeout=60_000,
    )
    page.wait_for_timeout(600)


def _shot(page, name):
    folder = os.environ.get("HIGHLAND_SCREENSHOTS")
    if folder:
        _settle(page)
        page.screenshot(path=str(Path(folder) / f"{name}.png"))


def _rendered(page):
    return page.evaluate(
        "new Set(highland.map.queryRenderedFeatures({layers: ['patches-fill']})"
        ".map(f => f.properties.patch_id)).size"
    )


def _set_year(page, which, year):
    page.eval_on_selector(
        f"#year-{which}",
        "(el, v) => { el.value = v; el.dispatchEvent(new Event('input')); }",
        year,
    )


def _data(name):
    return json.loads((VIEWER / "data" / name).read_text())


def test_page_loads_with_footer_and_default_exaggeration(viewer_page):
    page = viewer_page
    manifest = _data("manifest.json")
    assert page.inner_text("#footer") == manifest["footer"]
    assert page.inner_text("h1") == manifest["title"] == page.title()
    bounds = page.evaluate("highland.map.getMaxBounds().toArray().flat()")
    assert bounds == pytest.approx(manifest["max_bounds"])
    assert page.is_visible("#footer")
    assert page.is_visible("#exaggeration-text")
    assert page.inner_text("#exaggeration-text") == "Vertical exaggeration: 1×"
    assert page.evaluate("highland.map.getTerrain().exaggeration") == 1
    assert _rendered(page) == manifest["n_patches"]
    assert manifest["drape"]["season"] in page.inner_text("#layers")
    _shot(page, "m18_1x")

    page.get_by_role("button", name="Vertical exaggeration 3 times").click()
    assert page.inner_text("#exaggeration-text") == "Vertical exaggeration: 3×"
    assert page.evaluate("highland.map.getTerrain().exaggeration") == 3
    _shot(page, "m18_3x")
    page.reload()
    _ready(page)
    assert page.inner_text("#exaggeration-text") == "Vertical exaggeration: 1×"


def test_every_layer_toggles(viewer_page):
    page = viewer_page
    groups = {
        "s2": ["s2"],
        "hillshade": ["hillshade"],
        "patches": ["patches-fill", "patches-casing", "patches-line", "patches-weak"],
        "below_floor": ["below-floor-line"],
        "aoi": ["aoi-line"],
    }

    def visible(layer):
        got = page.evaluate("id => highland.map.getLayoutProperty(id, 'visibility')", layer)
        return got != "none"

    for key, layers in groups.items():
        box = page.locator(f"#layer-{key}")
        was = box.is_checked()
        assert was == (key != "below_floor")
        assert all(visible(x) == was for x in layers)
        box.click()
        assert all(visible(x) != was for x in layers)
        box.click()
        assert all(visible(x) == was for x in layers)


def test_year_filter(viewer_page):
    page = viewer_page
    patches = _data("patches_index.json")["patches"]
    could = sum(p["year_from"] <= 2008 and p["year"] >= 2006 for p in patches)
    label = sum(2006 <= p["year"] <= 2008 for p in patches)
    assert 0 < label <= could < len(patches)

    _set_year(page, "to", 2008)
    _set_year(page, "from", 2006)
    _settle(page)
    assert _rendered(page) == could
    assert f"Showing {could} of {len(patches)} patches" in page.inner_text("#year-readout")
    assert page.locator("#patch-list tbody tr:visible").count() == could
    _shot(page, "m18_filtered_2006_2008")

    page.get_by_label("Label year only").check()
    _settle(page)
    assert _rendered(page) == label
    _set_year(page, "from", 2020)  # pushes "to" along
    assert page.inner_text("#year-to-value") == "2020"


def test_click_opens_popup_with_the_approved_fields(viewer_page):
    page = viewer_page
    patches = _data("patches_index.json")["patches"]
    patch = max((p for p in patches if not p["weak"]), key=lambda p: p["area_ha"])
    page.evaluate("p => highland.map.jumpTo({center: p, zoom: 15})", [patch["lon"], patch["lat"]])
    _settle(page)
    point = page.evaluate("p => highland.map.project(p)", [patch["lon"], patch["lat"]])
    canvas = page.locator("#map canvas").bounding_box()
    page.mouse.click(canvas["x"] + point["x"], canvas["y"] + point["y"])
    popup = page.locator(".maplibregl-popup-content")
    popup.wait_for()
    text = popup.inner_text()
    assert patch["patch_id"] in text
    assert f"Season-year label {patch['year']}" in text
    for field in ("NBR drop", "Area", "Mean slope", "Terrain-shadow share"):
        assert field in text
    assert f"{patch['drop_mean']:.2f}" in text
    assert f"{patch['area_ha']:.2f} ha" in text
    assert re.search(rf"{patch['slope_mean']:.1f}°", text)
    assert "Weakly supported" not in text
    _shot(page, "m18_popup")


def test_weak_patch_from_the_list_and_top_down_view(viewer_page):
    page = viewer_page
    weak = next(p for p in _data("patches_index.json")["patches"] if p["weak"])
    page.emulate_media(reduced_motion="reduce")
    page.get_by_role("button", name=weak["patch_id"]).click()
    assert "Weakly supported" in page.locator(".maplibregl-popup-content").inner_text()

    scale = page.locator(".maplibregl-ctrl-scale")
    assert scale.count() == 0  # no scale bar in the perspective view
    page.get_by_role("button", name="2D top-down").click()
    _settle(page)
    assert scale.is_visible()
    bar = scale.bounding_box()
    for other in ("#exaggeration-text", ".maplibregl-ctrl-attrib"):
        box = page.locator(other).bounding_box()
        assert (
            bar["x"] + bar["width"] <= box["x"]
            or box["x"] + box["width"] <= bar["x"]
            or bar["y"] + bar["height"] <= box["y"]
            or box["y"] + box["height"] <= bar["y"]
        ), f"scale bar overlaps {other}"
    assert page.evaluate("highland.map.getTerrain()") is None
    assert page.evaluate("highland.map.getPitch()") == 0
    assert "2D top-down" in page.inner_text("#exaggeration-text")
    page.locator(".maplibregl-popup-close-button").click()
    _shot(page, "m18_top_down_scale")
    page.get_by_role("button", name="2D top-down").click()
    assert scale.count() == 0
    assert page.evaluate("highland.map.getTerrain().exaggeration") == 1


def test_narrow_screen_starts_with_the_attribution_folded(viewer_page):
    page = viewer_page
    inner = page.locator(".maplibregl-ctrl-attrib-inner")
    assert inner.is_visible()  # wide screen: shown
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    _ready(page)
    assert not inner.is_visible()
    _shot(page, "m18_phone")
    page.locator(".maplibregl-ctrl-attrib-button").click()
    assert "Copernicus" in inner.inner_text()


def _centres_in_view(page):
    patches = _data("patches_index.json")["patches"]
    size = page.locator("#map canvas").bounding_box()
    points = page.evaluate(
        "ps => ps.map(p => highland.map.project(p))", [[p["lon"], p["lat"]] for p in patches]
    )
    return sum(0 <= q["x"] <= size["width"] and 0 <= q["y"] <= size["height"] for q in points)


@pytest.mark.parametrize(("width", "height", "centres"), [(1920, 1080, 22), (390, 844, 21)])
def test_patches_in_the_first_view(viewer_page, width, height, centres):
    """ADR 0030: what the first view shows on a wide screen and on a phone."""
    page = viewer_page
    page.set_viewport_size({"width": width, "height": height})
    page.reload()
    _ready(page)
    _settle(page)
    assert _centres_in_view(page) == centres
    if width == 1920:
        assert _rendered(page) == _data("manifest.json")["n_patches"] == 22
