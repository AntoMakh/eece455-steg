"""Browser routing regression checks; optional browser-benchmark dependency."""

import io
from pathlib import Path
import shutil

from PIL import Image
import pytest

playwright = pytest.importorskip("playwright.sync_api")
CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser")
pytestmark = pytest.mark.skipif(not CHROMIUM, reason="Chromium is not installed")
WEB = Path(__file__).resolve().parents[1] / "web"


def test_diffusion_check_selects_the_requested_model_and_key_overrides_selection():
    calls = []

    def serve(route):
        path = route.request.url.removeprefix("http://review.local").split("#")[0]
        if path.startswith("/api/"):
            data = route.request.post_data_json
            calls.append((path, data))
            metrics = {"noise_std": 1.0, "carrier_positive_fraction": 0.5,
                       "carrier_kurtosis": 3.0, "neighbor_correlation": 0.0,
                       "reconstruction_psnr": 30.0, "ks_statistic": 0.01,
                       "dct_positive_fraction": 0.5}
            route.fulfill(json={"subject": data.get("subject", "face"),
                                "summary": "Model statistics", "keyless": metrics,
                                "keyed": None})
        elif path == "/accounts.js":
            # Authentication is outside this routing test; use the real Studio scripts.
            route.fulfill(body="", content_type="application/javascript")
        else:
            file = WEB / ("index.html" if path == "/app" else path.lstrip("/"))
            route.fulfill(path=str(file)) if file.is_file() else route.fulfill(status=404)

    png = io.BytesIO()
    Image.new("RGB", (256, 256)).save(png, format="PNG")
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.route("http://review.local/**", serve)
            page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
            page.goto("http://review.local/app#analyze")
            page.evaluate("document.body.dataset.auth = 'ready'; window.LackryptRelay.route()")
            page.locator("#image-analysis-file").set_input_files({
                "name": "hd.png", "mimeType": "image/png", "buffer": png.getvalue(),
            })
            page.locator("#diffusion-check-submit").click()
            assert "Choose the source model" in page.locator("#diffusion-check-status").inner_text()
            assert calls == []

            for selected in ("hd-bedroom", "hd-face", "hd-church", "diffusion"):
                page.locator("#diffusion-check-model").select_option(selected)
                with page.expect_response("**/api/*/detect"):
                    page.locator("#diffusion-check-submit").click()
                page.wait_for_function("document.getElementById('diffusion-check-status').textContent === 'Diffusion check complete.'")
                endpoint, payload = calls[-1]
                assert "key" not in payload
                if selected.startswith("hd-"):
                    assert endpoint == "/api/diffusion-hd/detect"
                    assert payload["subject"] == selected[3:]
                    assert "HD · " + selected[3:] in page.locator("#diffusion-check-metrics").inner_text()
                else:
                    assert endpoint == "/api/diffusion/detect"
                    assert "subject" not in payload

            for selected, key, endpoint in (
                ("diffusion", "hd-face:" + "ab" * 32, "/api/diffusion-hd/detect"),
                ("hd-church", "ab" * 32, "/api/diffusion/detect"),
            ):
                page.locator("#diffusion-check-model").select_option(selected)
                page.locator("#diffusion-check-key").fill(key)
                with page.expect_response("**/api/*/detect"):
                    page.locator("#diffusion-check-submit").click()
                page.wait_for_function("!document.getElementById('diffusion-check-fields').disabled")
                assert calls[-1][0] == endpoint
                assert calls[-1][1]["key"] == key
                assert "subject" not in calls[-1][1]
        finally:
            browser.close()
