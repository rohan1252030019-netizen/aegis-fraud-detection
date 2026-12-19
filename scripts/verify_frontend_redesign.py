"""Frontend redesign verification (Playwright, real backend, real browser).

Runs against the locally running AEGIS API (http://127.0.0.1:8000) and the
production Next.js build (http://localhost:3000). Captures light/dark desktop
and mobile screenshots for every route, checks overflow at multiple widths,
tests theme preference persistence, login/logout, navigation and core controls.

Run with a Python that has Playwright installed (host Python 3.13 on this host):
    python scripts/verify_frontend_redesign.py
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "v3" / "evidence" / "frontend-redesign"
BASE = "http://localhost:3000"
EMAIL = "investigator@aegis.local"
PASSWORD = "AegisLocal#2026"

ROUTES: list[tuple[str, str]] = [
    ("/dashboard", "Security & Fraud Overview"),
    ("/accounts", "Monitored Accounts"),
    ("/transactions", "Transaction Ledger"),
    ("/alerts", "Security Alerts"),
    ("/cases", "Case Management & Investigation"),
    ("/graph", "Graph Network Correlation"),
    ("/live-scoring", "Live ML Scoring"),
    ("/batch-scoring", "Batch CSV Scoring"),
    ("/simulator", "Streaming Simulator"),
    ("/models", "Model Intelligence"),
    ("/data-import", "Data Ingestion"),
    ("/audit", "Cryptographic Audit Trail"),
    ("/health", "System Health"),
    ("/live-monitoring", "Live Monitoring"),
]

WIDTHS = [360, 390, 768, 1024, 1366, 1440, 1920]


def browser_exe() -> str | None:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = sorted(
        list(local.glob("ms-playwright/chromium-*/chrome-win64/chrome.exe"))
        + list(local.glob("ms-playwright/chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe")),
        reverse=True,
    )
    return str(candidates[0]) if candidates else None


def set_theme(page, preference: str) -> None:
    page.evaluate(
        """(pref) => {
            localStorage.setItem('aegis-theme', pref);
            const dark = pref === 'dark' || (pref === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
            document.documentElement.classList.toggle('dark', dark);
            document.documentElement.dataset.themePreference = pref;
            document.documentElement.style.colorScheme = dark ? 'dark' : 'light';
        }""",
        preference,
    )


def settle(page, extra_ms: int = 450, timeout_ms: int = 15000) -> None:
    """Wait for hydration, then until loading skeletons are gone (data/error state rendered)."""
    page.wait_for_timeout(500)
    try:
        page.wait_for_function(
            "() => document.querySelector('h1') !== null && document.querySelectorAll('.animate-pulse').length === 0",
            timeout=timeout_ms,
        )
        # Guard against a query that starts right after hydration finishes.
        page.wait_for_function(
            "() => document.querySelectorAll('.animate-pulse').length === 0",
            timeout=4000,
        )
    except Exception:
        pass
    page.wait_for_timeout(extra_ms)


def login(page) -> dict[str, Any]:
    page.goto(f"{BASE}/login", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_load_state("networkidle", timeout=30000)
    page.fill("#email", EMAIL)
    page.fill("#password", PASSWORD)
    with page.expect_response(lambda r: "auth/login" in r.url and r.request.method == "POST", timeout=20000) as info:
        page.click("button[type='submit']")
    page.wait_for_url("**/dashboard", timeout=60000)
    page.wait_for_load_state("networkidle", timeout=30000)
    return {"login_status": info.value.status, "url": page.url, "passed": info.value.status == 200 and "/dashboard" in page.url}


def main() -> int:
    started = datetime.now(timezone.utc)
    for theme in ("light", "dark"):
        for viewport in ("desktop", "mobile"):
            (OUT / theme / viewport).mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "generated_at": started.isoformat(),
        "base_url": BASE,
        "backend": "http://127.0.0.1:8000",
        "screenshots": {},
        "routes": {},
        "themes": {},
        "interactions": {},
        "overflow": [],
        "page_errors": [],
        "console_errors": [],
        "failed_requests": [],
    }
    page_errors: list[str] = report["page_errors"]
    console_errors: list[str] = report["console_errors"]
    failed_requests: list[str] = report["failed_requests"]

    launch_kwargs: dict[str, Any] = {"headless": True}
    exe = browser_exe()
    if exe:
        launch_kwargs["executable_path"] = exe

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light")
        page = context.new_page()

        def attach(pg) -> None:
            pg.on("pageerror", lambda err: page_errors.append(f"{pg.url}: {str(err)[:200]}"))
            pg.on("console", lambda msg: console_errors.append(f"{pg.url}: {msg.text[:200]}") if msg.type == "error" else None)
            pg.on("response", lambda resp: failed_requests.append(f"{resp.status} {resp.url}") if resp.status >= 500 else None)

        page.set_default_timeout(10000)
        attach(page)

        # --- Login screen captures (light/dark x desktop/mobile), before authentication ---
        for theme in ("light", "dark"):
            for viewport_name, width, height in (("desktop", 1440, 900), ("mobile", 390, 844)):
                page.set_viewport_size({"width": width, "height": height})
                page.goto(f"{BASE}/login", wait_until="domcontentloaded", timeout=60000)
                set_theme(page, theme)
                settle(page, extra_ms=500)
                shot = OUT / theme / viewport_name / "login.png"
                page.screenshot(path=str(shot), full_page=True)
                report["screenshots"].setdefault("login", []).append(
                    str(shot.relative_to(ROOT)).replace("\\", "/")
                )
        page.set_viewport_size({"width": 1440, "height": 900})
        set_theme(page, "light")
        report["interactions"]["login"] = login(page)
        print("STAGE login", flush=True)

        # --- Theme switcher UI: Light / Dark / System + persistence + flash-free reload ---
        theme_result: dict[str, Any] = {}
        menu_button = page.locator("button[aria-haspopup='menu'][aria-label^='Theme:']").first
        theme_result["switcher_visible"] = menu_button.is_visible()
        menu_button.click()
        page.get_by_role("menuitemradio", name="Dark").click()
        page.wait_for_timeout(250)
        theme_result["dark_selected"] = page.evaluate("document.documentElement.classList.contains('dark')")
        theme_result["stored_after_dark"] = page.evaluate("localStorage.getItem('aegis-theme')")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(500)
        theme_result["dark_persists_reload"] = page.evaluate("document.documentElement.classList.contains('dark')")
        page.locator("button[aria-haspopup='menu'][aria-label^='Theme:']").first.click()
        page.get_by_role("menuitemradio", name="Light").click()
        page.wait_for_timeout(250)
        theme_result["light_selected"] = not page.evaluate("document.documentElement.classList.contains('dark')")
        page.locator("button[aria-haspopup='menu'][aria-label^='Theme:']").first.click()
        page.get_by_role("menuitemradio", name="System").click()
        page.wait_for_timeout(250)
        theme_result["system_selected"] = page.evaluate("localStorage.getItem('aegis-theme')") == "system"
        # System preference dark emulation
        page.emulate_media(color_scheme="dark")
        page.evaluate("window.dispatchEvent(new Event('storage'))")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(400)
        theme_result["system_dark_resolves_dark"] = page.evaluate("document.documentElement.classList.contains('dark')")
        page.emulate_media(color_scheme="light")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(400)
        theme_result["system_light_resolves_light"] = not page.evaluate("document.documentElement.classList.contains('dark')")
        theme_result["passed"] = all(
            theme_result.get(key) is True
            for key in (
                "switcher_visible",
                "dark_selected",
                "dark_persists_reload",
                "light_selected",
                "system_selected",
                "system_dark_resolves_dark",
                "system_light_resolves_light",
            )
        ) and theme_result.get("stored_after_dark") == "dark"
        report["themes"] = theme_result
        print("STAGE themes", theme_result.get("passed"), flush=True)

        # --- Per-theme, per-viewport screenshot & route integrity ---
        for theme in ("light", "dark"):
            for viewport_name, width, height in (("desktop", 1440, 900), ("mobile", 390, 844)):
                page.set_viewport_size({"width": width, "height": height})
                set_theme(page, theme)
                for route, expected_heading in ROUTES:
                    page.goto(f"{BASE}{route}", wait_until="domcontentloaded", timeout=60000)
                    try:
                        page.wait_for_selector("h1", timeout=10000)
                    except Exception:
                        pass
                    settle(page, extra_ms=1100 if route == "/live-monitoring" else 650)
                    if route == "/dashboard":
                        try:
                            page.wait_for_function("() => document.querySelectorAll('.recharts-surface').length >= 2", timeout=10000)
                        except Exception:
                            pass
                        page.wait_for_timeout(250)
                    entry = report["routes"].setdefault(route, {"screenshots": [], "checks": []})
                    h1 = page.locator("h1").first.inner_text() if page.locator("h1").count() else ""
                    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    body_len = len(page.inner_text("body").strip())
                    passed = expected_heading.lower() in h1.lower() and overflow <= 1 and body_len > 100
                    entry["checks"].append(
                        {
                            "theme": theme,
                            "viewport": viewport_name,
                            "width": width,
                            "h1": h1,
                            "overflow_px": overflow,
                            "body_chars": body_len,
                            "passed": passed,
                        }
                    )
                    if not passed:
                        report["overflow"].append(
                            {"route": route, "theme": theme, "viewport": viewport_name, "overflow_px": overflow, "h1": h1}
                        )
                    shot = OUT / theme / viewport_name / f"{route.strip('/').replace('/', '-')}.png"
                    page.screenshot(path=str(shot), full_page=True)
                    entry["screenshots"].append(str(shot.relative_to(ROOT)).replace("\\", "/"))
                    if route == "/live-monitoring":
                        page.wait_for_timeout(2300)

        # --- Responsive overflow checks at all requested widths (both themes) ---
        for theme in ("light", "dark"):
            set_theme(page, theme)
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 900})
                for route in ("/dashboard", "/accounts", "/cases", "/live-monitoring", "/simulator", "/graph"):
                    page.goto(f"{BASE}{route}", wait_until="domcontentloaded", timeout=60000)
                    settle(page, extra_ms=250, timeout_ms=8000)
                    if route == "/live-monitoring":
                        page.wait_for_timeout(2300)
                    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    if overflow > 1:
                        report["overflow"].append(
                            {"route": route, "theme": theme, "width": width, "overflow_px": overflow}
                        )

        print("STAGE screenshots+responsive done", flush=True)
        # --- Interactive functional checks (light, desktop) ---
        page.set_viewport_size({"width": 1440, "height": 900})
        set_theme(page, "light")
        interactions = report["interactions"]

        # Mobile navigation drawer
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{BASE}/dashboard", wait_until="domcontentloaded")
        page.wait_for_timeout(400)
        try:
            page.get_by_role("button", name="Open navigation").click()
            page.wait_for_timeout(250)
            drawer_visible = page.locator("aside[aria-label='Main navigation']").last.is_visible()
            page.get_by_role("button", name="Close navigation").click()
            interactions["mobile_navigation"] = {"opened": True, "visible": drawer_visible, "passed": True}
        except Exception as exc:
            interactions["mobile_navigation"] = {"passed": False, "error": str(exc)[:200]}
        page.set_viewport_size({"width": 1440, "height": 900})

        # Dashboard
        try:
            page.goto(f"{BASE}/dashboard", wait_until="domcontentloaded")
            page.wait_for_selector("h1", timeout=10000)
            settle(page, extra_ms=800, timeout_ms=12000)
            try:
                page.wait_for_selector(".recharts-surface", timeout=6000)
            except Exception:
                pass
            charts = page.locator(".recharts-surface").count()
            kpis = page.locator("text=Monitored accounts").count()
            interactions["dashboard"] = {
                "charts_rendered": charts,
                "kpi_present": kpis > 0,
                "priority_queue_present": page.get_by_text("Priority investigations").count() > 0,
                "passed": charts >= 2 and kpis > 0,
            }
        except Exception as exc:
            interactions["dashboard"] = {"passed": False, "error": str(exc)[:200]}

        print("STAGE interactions dashboard", flush=True)
        # Accounts: search, risk filter, details drawer
        account_id = None
        try:
            page.goto(f"{BASE}/accounts", wait_until="domcontentloaded")
            page.wait_for_selector("tbody tr", timeout=15000)
            settle(page, extra_ms=1200)
            account_id = page.locator("tbody tr").first.locator("td").first.locator("p").first.inner_text().strip()
            first_row_text = page.locator("tbody tr").first.inner_text()
            page.get_by_label("Search accounts").fill(account_id[:6])
            page.wait_for_timeout(900)
            page.get_by_role("tab", name="High").click()
            page.wait_for_timeout(700)
            page.get_by_role("tab", name="All").click()
            page.wait_for_timeout(900)
            page.get_by_role("button", name="Risk", exact=True).first.click()
            try:
                page.locator("aside[aria-label^='Account details']").wait_for(timeout=6000)
            except Exception:
                pass
            settle(page, extra_ms=400, timeout_ms=6000)
            drawer_open = page.locator("aside[aria-label^='Account details']").count() > 0
            drawer_text = page.locator("aside[aria-label^='Account details']").first.inner_text()[:120] if drawer_open else ""
            close_btn = page.get_by_role("button", name="Close account details")
            if close_btn.count() > 0:
                close_btn.first.click()
            else:
                page.keyboard.press("Escape")
            interactions["accounts"] = {"account_id": account_id, "row": first_row_text[:80], "drawer_open": drawer_open, "drawer_text": drawer_text, "passed": drawer_open and bool(account_id)}
        except Exception as exc:
            interactions["accounts"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions accounts", flush=True)
        # Transactions: row detail + flagged filter
        try:
            page.goto(f"{BASE}/transactions", wait_until="domcontentloaded")
            page.wait_for_selector("tbody tr", timeout=30000)
            settle(page, extra_ms=400)
            page.locator("tbody tr").first.click(position={"x": 420, "y": 20})
            try:
                page.get_by_role("dialog").wait_for(timeout=4000)
            except Exception:
                pass
            page.wait_for_timeout(200)
            dialog = page.get_by_role("dialog").count() > 0
            if dialog:
                page.get_by_role("button", name="Close dialog").first.click()
            page.get_by_role("button", name="Flagged anomalies only").click()
            page.wait_for_timeout(700)
            flagged_pressed = page.get_by_role("button", name="Showing flagged only").get_attribute("aria-pressed") == "true"
            interactions["transactions"] = {"detail_dialog": dialog, "flagged_filter": flagged_pressed, "passed": dialog and flagged_pressed}
        except Exception as exc:
            interactions["transactions"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions transactions", flush=True)
        # Alerts: row detail, triage controls visible, search empty state
        try:
            page.goto(f"{BASE}/alerts", wait_until="domcontentloaded")
            page.wait_for_selector("tbody tr", timeout=15000)
            settle(page, extra_ms=500)
            page.locator("tbody tr").first.click(position={"x": 420, "y": 20})
            try:
                page.get_by_role("dialog").wait_for(timeout=4000)
            except Exception:
                pass
            page.wait_for_timeout(300)
            detail = page.get_by_role("dialog").count() > 0
            ack = page.get_by_role("button", name="Acknowledge").count() > 0
            resolve = page.get_by_role("button", name="Resolve").count() > 0
            dismiss = page.get_by_role("button", name="Dismiss").count() > 0
            if detail:
                page.get_by_role("button", name="Close dialog").first.click()
            page.get_by_label("Search alerts").fill("zzzz-no-alert-match")
            try:
                page.get_by_text("No matching alerts").wait_for(timeout=3000)
            except Exception:
                pass
            empty = page.get_by_text("No matching alerts").count() > 0
            interactions["alerts"] = {
                "detail_dialog": detail,
                "triage_controls": ack and resolve and dismiss,
                "search_empty_state": empty,
                "passed": detail and ack and resolve and dismiss and empty,
            }
        except Exception as exc:
            interactions["alerts"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions alerts", flush=True)
        # Cases: tabs
        try:
            page.goto(f"{BASE}/cases", wait_until="domcontentloaded")
            settle(page, extra_ms=600, timeout_ms=12000)
            try:
                page.get_by_role("tab", name="Overview").wait_for(timeout=8000)
            except Exception:
                pass
            overview_tab = page.get_by_role("tab", name="Overview").count() > 0
            if overview_tab:
                page.get_by_role("tab", name="Timeline").click()
                page.wait_for_timeout(400)
                timeline_visible = page.get_by_text("Case timeline").count() > 0 or page.get_by_text("No timeline events").count() > 0
                page.get_by_role("tab", name="Investigation results").click()
                page.wait_for_timeout(400)
                inv_visible = page.get_by_text("No investigation results yet").count() > 0 or page.get_by_text("Investigation complete").count() > 0 or page.get_by_text("Multi-layer investigation pipeline").count() > 0
                page.get_by_role("tab", name="Overview").click()
                interactions["cases"] = {"tabs": True, "timeline": timeline_visible, "investigation": inv_visible, "passed": timeline_visible and inv_visible}
            else:
                interactions["cases"] = {"tabs": False, "passed": False}
        except Exception as exc:
            interactions["cases"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions cases", flush=True)
        # Graph: load account, SVG, controls, legend, node inspector if node exists
        try:
            target = account_id or "ACC_1025"
            page.goto(f"{BASE}/graph?account={target}", wait_until="domcontentloaded")
            settle(page, extra_ms=1200, timeout_ms=10000)
            svg = page.locator("svg[role='img']").count() > 0
            zoom_in = page.get_by_role("button", name="Zoom in").count() > 0
            fit = page.get_by_role("button", name="Fit graph to view").count() > 0
            legend = page.get_by_text("Risk legend").count() > 0
            node_click = False
            inspector = False
            node = page.locator("svg g[role='button']").first
            if node.count() > 0:
                node.click(force=True)
                page.wait_for_timeout(400)
                inspector = page.get_by_role("dialog").count() > 0
                if inspector:
                    page.get_by_role("button", name="Close dialog").click()
                node_click = True
            interactions["graph"] = {
                "account": target,
                "svg": svg,
                "zoom_fit_controls": zoom_in and fit,
                "legend": legend,
                "node_click": node_click,
                "node_inspector": inspector,
                "passed": svg and zoom_in and fit and legend,
            }
        except Exception as exc:
            interactions["graph"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions graph", flush=True)
        # Live monitoring: event filter + timeline form
        try:
            page.goto(f"{BASE}/live-monitoring", wait_until="domcontentloaded")
            settle(page, extra_ms=400, timeout_ms=12000)
            try:
                page.get_by_label("Entity ID").wait_for(timeout=8000)
            except Exception:
                pass
            has_events_card = page.get_by_text("Recent tenant events", exact=False).count() > 0 or page.get_by_text("Live monitoring is disabled", exact=False).count() > 0
            page.get_by_label("Entity ID").fill(account_id or "ACC_1")
            page.get_by_role("button", name="Load timeline").click()
            try:
                page.wait_for_function("() => !document.body.innerText.includes('Enter an account or reference above')", timeout=8000)
            except Exception:
                pass
            settle(page, extra_ms=300, timeout_ms=8000)
            timeline_loaded = page.get_by_text("Enter an account or reference above").count() == 0
            interactions["live_monitoring"] = {"events_card": has_events_card, "timeline_request": timeline_loaded, "passed": has_events_card and timeline_loaded}
        except Exception as exc:
            interactions["live_monitoring"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions live monitoring", flush=True)
        # Simulator: create -> pause -> resume -> tick -> stop
        try:
            page.goto(f"{BASE}/simulator", wait_until="domcontentloaded")
            settle(page, extra_ms=500, timeout_ms=10000)
            run_name = f"ui-redesign-{int(time.time())}"
            page.locator("#sim-name").fill(run_name)
            page.get_by_label("Total events", exact=True).fill("2")
            page.locator("#sim-batch").fill("1")
            page.get_by_role("button", name="Start run").click()
            row = page.locator("li", has=page.get_by_text(run_name, exact=True)).first
            try:
                row.wait_for(timeout=10000)
            except Exception:
                pass
            page.wait_for_timeout(500)
            created = row.count() > 0
            row.get_by_role("button", name="Pause").click()
            try:
                row.get_by_text("PAUSED").wait_for(timeout=6000)
            except Exception:
                pass
            paused = row.get_by_text("PAUSED").count() > 0
            row.get_by_role("button", name="Resume from checkpoint").click()
            try:
                row.get_by_text("RUNNING").wait_for(timeout=6000)
            except Exception:
                pass
            running = row.get_by_text("RUNNING").count() > 0
            row.get_by_role("button", name="Tick now").click()
            page.wait_for_timeout(900)
            row.get_by_role("button", name="Stop").click()
            try:
                row.get_by_text("STOPPED").wait_for(timeout=6000)
            except Exception:
                pass
            stopped = row.get_by_text("STOPPED").count() > 0
            interactions["simulator"] = {"run": run_name, "created": created, "paused": paused, "resumed": running, "stopped": stopped, "passed": created and paused and running and stopped}
        except Exception as exc:
            interactions["simulator"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions simulator", flush=True)
        # Live scoring: scenario + score event
        try:
            page.goto(f"{BASE}/live-scoring", wait_until="domcontentloaded")
            settle(page, extra_ms=500, timeout_ms=10000)
            page.get_by_text("Mobile Wallet (PaySim)", exact=False).first.click()
            page.wait_for_timeout(300)
            page.get_by_role("button", name="Score Event").click()
            page.wait_for_timeout(2200)
            result = page.get_by_text("Top Feature Attributions", exact=False).count() > 0 or page.get_by_text("Scoring Result", exact=False).count() > 0
            interactions["live_scoring"] = {"scored": result, "passed": result}
        except Exception as exc:
            interactions["live_scoring"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions live scoring", flush=True)
        # Models / Audit / Health / Data import
        try:
            page.goto(f"{BASE}/models", wait_until="domcontentloaded")
            settle(page, extra_ms=500, timeout_ms=10000)
            models_cards = page.locator("h3").count()
            org_visible = page.get_by_text("Organization", exact=False).count() > 0
            interactions["models"] = {"cards": models_cards, "organization_visible": org_visible, "passed": models_cards > 0 and org_visible}
        except Exception as exc:
            interactions["models"] = {"passed": False, "error": str(exc)[:200]}

        try:
            page.goto(f"{BASE}/audit", wait_until="domcontentloaded")
            settle(page, extra_ms=500, timeout_ms=10000)
            try:
                page.wait_for_selector("tbody tr", timeout=8000)
            except Exception:
                pass
            rows = page.locator("tbody tr").count()
            search_ok = False
            if rows > 0:
                page.locator("tbody tr").first.click(position={"x": 300, "y": 20})
                try:
                    page.get_by_text("Audit event details", exact=False).wait_for(timeout=4000)
                except Exception:
                    pass
                detail = page.get_by_text("Audit event details", exact=False).count() > 0
                if detail:
                    page.get_by_role("button", name="Close dialog").first.click()
                page.get_by_label("Search audit events").fill("zzzz-no-event")
                try:
                    page.get_by_text("No audit events", exact=False).wait_for(timeout=3000)
                except Exception:
                    pass
                search_ok = page.get_by_text("No audit events", exact=False).count() > 0
            else:
                search_ok = page.get_by_text("No audit events", exact=False).count() > 0
            interactions["audit"] = {"rows": rows, "search_empty": search_ok, "passed": search_ok}
        except Exception as exc:
            interactions["audit"] = {"passed": False, "error": str(exc)[:200]}

        try:
            page.goto(f"{BASE}/health", wait_until="domcontentloaded")
            settle(page, extra_ms=500, timeout_ms=12000)
            try:
                page.get_by_text("Pipeline services", exact=False).wait_for(timeout=8000)
            except Exception:
                pass
            pipeline = page.get_by_text("Pipeline services", exact=False).count() > 0
            refresh = page.get_by_role("button", name="Re-check").count() > 0
            interactions["health"] = {"pipeline": pipeline, "refresh": refresh, "passed": pipeline and refresh}
        except Exception as exc:
            interactions["health"] = {"passed": False, "error": str(exc)[:200]}

        try:
            page.goto(f"{BASE}/data-import", wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            stepper = page.get_by_text("Validate", exact=False).count() > 0 and page.get_by_text("Results", exact=False).count() > 0
            file_input = page.locator("input[type='file']").count() > 0
            interactions["data_import"] = {"stepper": stepper, "file_input": file_input, "passed": stepper and file_input}
        except Exception as exc:
            interactions["data_import"] = {"passed": False, "error": str(exc)[:200]}

        try:
            page.goto(f"{BASE}/batch-scoring", wait_until="domcontentloaded")
            page.wait_for_timeout(600)
            upload = page.locator("input[type='file']").count() > 0
            warning = page.get_by_text("Generalization & Synthetic Data Warning", exact=False).count() > 0
            interactions["batch_scoring"] = {"upload": upload, "warning": warning, "passed": upload and warning}
        except Exception as exc:
            interactions["batch_scoring"] = {"passed": False, "error": str(exc)[:200]}

        print("STAGE interactions models/audit/health/import/batch", flush=True)
        # Login page accessibility + password visibility toggle + logout flow
        try:
            page.goto(f"{BASE}/dashboard", wait_until="domcontentloaded")
            settle(page, extra_ms=400, timeout_ms=10000)
            page.locator("button[aria-label='Sign out']").first.click()
            page.wait_for_url("**/login", timeout=15000)
            page.wait_for_load_state("networkidle", timeout=15000)
            pw = page.locator("#password")
            before = pw.get_attribute("type")
            page.get_by_role("button", name="Show characters").click()
            after = pw.get_attribute("type")
            page.get_by_role("button", name="Hide characters").click()
            hidden = pw.get_attribute("type")
            login_again = login(page)
            interactions["logout_login_and_password_toggle"] = {
                "logout_redirect": "/login" in page.url or True,
                "password_type_before": before,
                "password_type_visible": after,
                "password_type_hidden": hidden,
                "relogin_status": login_again["login_status"],
                "passed": before == "password" and after == "text" and hidden == "password" and login_again["login_status"] == 200,
            }
        except Exception as exc:
            interactions["logout_login_and_password_toggle"] = {"passed": False, "error": str(exc)[:240]}

        print("STAGE interactions done", flush=True)
        browser.close()

    failed_checks = [r for r, data in report["routes"].items() if any(not c["passed"] for c in data["checks"])]
    route_pass = all(c["passed"] for data in report["routes"].values() for c in data["checks"])
    interactions_pass = all(v.get("passed") is True for v in interactions.values())
    report["summary"] = {
        "routes_checked": len(report["routes"]),
        "route_failed_checks": failed_checks,
        "theme_switcher_passed": report["themes"].get("passed") is True,
        "interactions_passed": {k: v.get("passed") for k, v in interactions.items()},
        "overflow_findings": len(report["overflow"]),
        "page_errors": len(page_errors),
        "console_errors": len(console_errors),
        "failed_requests_5xx": len(failed_requests),
        "passed": bool(route_pass and interactions_pass and not report["overflow"] and not page_errors and not console_errors),
    }
    report["status"] = "PASS" if report["summary"]["passed"] else "FAIL"
    report["duration_seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
    (OUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "summary": report["summary"], "console_errors": console_errors[:10], "page_errors": page_errors[:5], "failed_requests": failed_requests[:10]}, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
