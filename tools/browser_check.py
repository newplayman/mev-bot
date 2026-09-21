#!/usr/bin/env python3
"""Render the synthetic offline dashboard. Never connect to an RPC or a wallet.
Usage: ATS_CHROMIUM=/usr/bin/chromium python tools/browser_check.py
Requires Playwright and an installed Chromium. Screenshots stay in validation_logs.
"""
from __future__ import annotations
import json, os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
def main() -> None:
    checks: dict[str, bool] = {}
    errors: list[str] = []
    requests: list[str] = []
    out = ROOT / 'validation_logs'
    out.mkdir(exist_ok=True)
    with sync_playwright() as p:
        binary = os.environ.get('ATS_CHROMIUM')
        args = {'headless': True}
        if binary:
            args['executable_path'] = binary
        browser = p.chromium.launch(**args)
        page = browser.new_page(viewport={'width': 1440, 'height': 1100}, device_scale_factor=1)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('request', lambda r: requests.append(r.url))
        page.set_content((ROOT / 'ui/demo.html').read_text(), wait_until='load')
        page.wait_for_timeout(150)
        checks['desktop_no_overflow'] = page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        checks['two_separate_curves'] = page.locator('#curves svg').count() == 2
        checks['four_provider_rows'] = page.locator('#providers tr').count() == 4
        checks['demo_banner'] = 'DEMO_SYNTHETIC' in page.locator('#banner').inner_text()
        fixture = json.loads((ROOT / 'fixtures/dashboard.demo.json').read_text())
        expected_reasons = [reason for curve in fixture['curves'] for value, reason in zip(curve['values'], curve['reasons']) if value is None and reason]
        checks['unknown_reasons_visible'] = bool(expected_reasons) and all(reason in page.locator('#curves').inner_text() for reason in expected_reasons)
        page.screenshot(path=str(out / 'dashboard-desktop.png'), full_page=True)
        page.evaluate("""() => {const copy=JSON.parse(JSON.stringify(window.ATS_DEMO_DATA));copy.providers[0].id='<img src=x onerror=alert(1)>';render(copy);}""")
        checks['html_input_is_text'] = page.locator('#providers img').count() == 0 and '<img' in page.locator('#providers').inner_text()
        page.evaluate('render(window.ATS_DEMO_DATA)')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.wait_for_timeout(100)
        checks['mobile_no_overflow'] = page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(out / 'dashboard-mobile.png'), full_page=True)
        checks['no_external_http'] = not any(x.startswith(('http:', 'https:')) for x in requests)
        checks['no_js_errors'] = not errors
        browser.close()
    report = {'status': 'PASS' if all(checks.values()) else 'FAIL', 'engine': os.environ.get('ATS_CHROMIUM', 'Playwright Chromium'), 'checks': checks, 'errors': errors, 'note': 'Static synthetic demo only. Rust API server not compiled or tested.'}
    (ROOT / 'UI_VALIDATION.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not all(checks.values()):
        raise SystemExit(1)

if __name__ == '__main__':
    main()
