"""Drive the running demo (http://localhost:8000) with Playwright and save screenshots.
Usage: python scripts/demo_screenshots.py [base_url]   (set CHROMIUM_PATH to override the browser)"""
import os, re, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
OUT = Path(__file__).resolve().parents[1] / "results" / "fig"; OUT.mkdir(parents=True, exist_ok=True)
exe = os.environ.get("CHROMIUM_PATH") or next(iter(sorted(Path("/opt/pw-browsers").glob("chromium-*/chrome-linux64/chrome"))), None)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=str(exe) if exe else None)
    pg = b.new_page(viewport=dict(width=1366, height=768), device_scale_factor=2)
    pg.goto(BASE, wait_until="networkidle")
    pg.wait_for_selector(".claim", timeout=120_000)
    pg.wait_for_timeout(800)
    pg.screenshot(path=OUT / "demo_1_overview.png")

    # judge edits an amount inline -> rejected live
    txt = pg.locator(".claim .txt").nth(2)
    t = txt.inner_text()
    txt.click(); txt.evaluate("(el, v) => { el.textContent = v; }", re.sub(r"Rs [\d,]+\.\d+", "Rs 5,000,000.00", t, count=1))
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".claim.bad", timeout=30_000); pg.wait_for_timeout(400)
    pg.screenshot(path=OUT / "demo_2_claim_rejected.png")

    # remove the counterfactual transfers by clicking red edges -> live rescore
    ids = pg.evaluate("cy.edges('.cf').map(e => e.id())")
    for i in ids:
        pg.evaluate("id => cy.getElementById(id).emit('tap')", i)
        pg.wait_for_timeout(1500)
    pg.wait_for_timeout(500)
    pg.screenshot(path=OUT / "demo_3_counterfactual_rescore.png")

    pg.click("#killBtn"); pg.wait_for_selector(".killed", timeout=30_000); pg.wait_for_timeout(400)
    pg.screenshot(path=OUT / "demo_4_kill_switch.png")
    pg.click("#killBtn"); pg.wait_for_selector(".claim", timeout=30_000)

    pg.click(".tab[data-tab=replay]"); pg.wait_for_selector("#chainRows tr"); pg.click("#tamperBtn")
    pg.wait_for_timeout(800)
    pg.screenshot(path=OUT / "demo_5_regulator_replay.png")
    b.close()
print("saved to", OUT)
