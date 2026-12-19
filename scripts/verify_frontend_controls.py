"""Deep interactive-control verification (Playwright, real backend, real browser).

Complements scripts/verify_frontend_redesign.py by exercising mutation and
workflow controls end-to-end against the local AEGIS API/ML stack:
login error handling, sidebar collapse persistence, profile menu, Quick Find and
deep links, pagination/risk tabs, graph zoom/center/inspector links, transaction
filters, alert triage (ack/resolve), case note/save controls, live-monitoring
filter/timeline/technical details, simulator validation/apply controls/actions,
live + batch scoring, CSV ingestion, audit search/filter/verify/export/dialog,
models and health refresh.

Run with a Python that has Playwright installed (host Python 3.13):
    python scripts/verify_frontend_controls.py
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "v3" / "evidence" / "frontend-redesign"
SHOTS = OUT / "controls"
BASE = "http://localhost:3000"
EMAIL = "investigator@aegis.local"
PASSWORD = "AegisLocal#2026"


def browser_exe() -> str | None:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = sorted(
        list(local.glob("ms-playwright/chromium-*/chrome-win64/chrome.exe"))
        + list(local.glob("ms-playwright/chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe")),
        reverse=True,
    )
    return str(candidates[0]) if candidates else None


def settle(page, extra_ms: int = 450, timeout_ms: int = 15000) -> None:
    page.wait_for_timeout(450)
    try:
        page.wait_for_function(
            "() => document.querySelector('h1') !== null && document.querySelectorAll('.animate-pulse').length === 0",
            timeout=timeout_ms,
        )
        page.wait_for_function("() => document.querySelectorAll('.animate-pulse').length === 0", timeout=4000)
    except Exception:
        pass
    page.wait_for_timeout(extra_ms)


def zoom_label(pg) -> str:
    loc = pg.get_by_text(re.compile(r"^\d+%$"))
    return loc.first.inner_text() if loc.count() else ""


def goto(page, path: str, wait: str = "domcontentloaded") -> None:
    page.goto(f"{BASE}{path}", wait_until=wait, timeout=60000)


def login(page, email: str = EMAIL, password: str = PASSWORD) -> None:
    goto(page, "/login")
    page.wait_for_load_state("networkidle", timeout=30000)
    page.fill("#email", email)
    page.fill("#password", password)
    with page.expect_response(lambda r: "auth/login" in r.url and r.request.method == "POST", timeout=30000):
        page.click("button[type='submit']")
    page.wait_for_url("**/dashboard", timeout=60000)
    settle(page, extra_ms=600)


def main() -> int:
    started = datetime.now(timezone.utc)
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(os.environ.get("TEMP", str(ROOT))) / "opencode"
    tmp.mkdir(parents=True, exist_ok=True)

    results: dict[str, Any] = {}
    errors: list[str] = []
    page_errors: list[str] = []
    console_errors: list[str] = []

    def record(name: str, passed: bool, **details: Any) -> None:
        results[name] = {"passed": bool(passed), **details}
        print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" :: {json.dumps(details, default=str)[:240]}" if not passed else ""), flush=True)

    launch: dict[str, Any] = {"headless": True}
    exe = browser_exe()
    if exe:
        launch["executable_path"] = exe

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch)
        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            color_scheme="light",
            accept_downloads=True,
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = ctx.new_page()
        page.set_default_timeout(10000)
        page.on("pageerror", lambda err: page_errors.append(f"{page.url}: {str(err)[:250]}"))
        page.on("console", lambda msg: console_errors.append(f"{page.url}: {msg.text[:250]}") if msg.type == "error" else None)

        # ------------------------------------------------------------------ 0. login error handling
        try:
            goto(page, "/login")
            page.wait_for_load_state("networkidle", timeout=30000)
            page.fill("#email", EMAIL)
            page.fill("#password", "Definitely-Wrong-Password-1")
            with page.expect_response(lambda r: "auth/login" in r.url and r.request.method == "POST", timeout=20000) as info:
                page.click("button[type='submit']")
            page.wait_for_timeout(600)
            alert_text = ""
            alert = page.locator("[role='alert']").first
            try:
                alert.wait_for(timeout=6000)
                alert_text = alert.inner_text()
            except Exception:
                pass
            record(
                "login_error_handling",
                info.value.status in (400, 401, 403) and len(alert_text.strip()) > 0 and "/login" in page.url,
                http_status=info.value.status,
                alert_text=alert_text[:160],
            )
            page.screenshot(path=str(SHOTS / "login-error.png"))
            login(page)
        except Exception as exc:
            record("login_error_handling", False, error=str(exc)[:300])
            try:
                login(page)
            except Exception as exc2:
                print("FATAL: could not log in:", exc2)
                browser.close()
                return 1

        # ------------------------------------------------------------------ 1. sidebar collapse persistence
        try:
            goto(page, "/dashboard")
            settle(page, extra_ms=700)
            aside = page.locator("aside[aria-label='Main navigation']").first
            width_before = aside.evaluate("el => Math.round(el.getBoundingClientRect().width)")
            page.get_by_role("button", name="Collapse sidebar").click()
            page.wait_for_timeout(500)
            width_collapsed = aside.evaluate("el => Math.round(el.getBoundingClientRect().width)")
            stored_collapsed = page.evaluate("localStorage.getItem('aegis-sidebar-collapsed')")
            expand_visible = page.get_by_role("button", name="Expand sidebar").count() > 0
            page.reload(wait_until="domcontentloaded")
            settle(page, extra_ms=500)
            width_after_reload = page.locator("aside[aria-label='Main navigation']").first.evaluate("el => Math.round(el.getBoundingClientRect().width)")
            expand_after_reload = page.get_by_role("button", name="Expand sidebar").count() > 0
            page.get_by_role("button", name="Expand sidebar").click()
            page.wait_for_timeout(500)
            width_expanded = page.locator("aside[aria-label='Main navigation']").first.evaluate("el => Math.round(el.getBoundingClientRect().width)")
            stored_expanded = page.evaluate("localStorage.getItem('aegis-sidebar-collapsed')")
            record(
                "sidebar_collapse_persistence",
                width_before == 264 and width_collapsed == 76 and stored_collapsed == "1" and expand_visible
                and width_after_reload == 76 and expand_after_reload and width_expanded == 264 and stored_expanded is None,
                width_before=width_before,
                width_collapsed=width_collapsed,
                width_after_reload=width_after_reload,
                width_expanded=width_expanded,
            )
        except Exception as exc:
            record("sidebar_collapse_persistence", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 2. profile menu + Quick Find
        try:
            page.get_by_role("button", name="Open profile menu").click()
            menu = page.get_by_role("menu", name="Profile menu")
            menu.wait_for(timeout=5000)
            menu_text = menu.inner_text()
            health_item = menu.get_by_role("menuitem", name="System health").count()
            signout_item = menu.get_by_role("menuitem", name="Sign out").count()
            page.get_by_role("button", name="Open profile menu").click()
            page.wait_for_timeout(300)
            menu_closed = page.get_by_role("menu", name="Profile menu").count() == 0

            page.get_by_role("button", name="Open search").click()
            dialog = page.get_by_role("dialog", name="Quick find")
            dialog.wait_for(timeout=5000)
            search = dialog.get_by_label("Search pages and views")
            search.fill("alerts")
            page.wait_for_timeout(300)
            option_texts = dialog.get_by_role("option").all_inner_texts()
            page.screenshot(path=str(SHOTS / "quick-find.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            dialog_closed = page.get_by_role("dialog", name="Quick find").count() == 0

            # Fallback deep link: a query that matches no nav page -> /accounts?search=... (non ACC_ prefix)
            page.get_by_role("button", name="Open search").click()
            dialog = page.get_by_role("dialog", name="Quick find")
            dialog.wait_for(timeout=5000)
            dialog.get_by_label("Search pages and views").fill("UI_0010")
            page.wait_for_timeout(200)
            page.keyboard.press("Enter")
            page.wait_for_url("**/accounts?search=UI_0010", timeout=15000)
            page.wait_for_selector("tbody tr", timeout=15000)
            settle(page, extra_ms=700)
            search_value = page.get_by_label("Search accounts").input_value()
            first_row = page.locator("tbody tr").first.inner_text()
            # Typed ACC_* account id routes straight to the graph (account shortcut).
            page.get_by_role("button", name="Open search").click()
            dialog = page.get_by_role("dialog", name="Quick find")
            dialog.wait_for(timeout=5000)
            dialog.get_by_label("Search pages and views").fill("ACC_UI_0010")
            page.wait_for_timeout(200)
            page.keyboard.press("Enter")
            page.wait_for_url("**/graph?account=ACC_UI_0010", timeout=15000)
            try:
                page.get_by_text("Focus:", exact=False).first.wait_for(timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(500)
            graph_focus = page.get_by_text("Focus:", exact=False).first.inner_text() if page.get_by_text("Focus:", exact=False).count() else ""
            record(
                "profile_menu_and_quick_find",
                "investigator@aegis.local" in menu_text and "ADMIN" in menu_text.upper() and health_item == 1 and signout_item == 1
                and menu_closed and any("Alert" in t for t in option_texts) and dialog_closed
                and search_value == "UI_0010" and "ACC_UI_0010" in first_row
                and "ACC_UI_0010" in graph_focus,
                menu_has_email="investigator@aegis.local" in menu_text,
                options=option_texts[:4],
                deep_link_search_value=search_value,
                deep_link_first_row=first_row[:60],
                graph_focus=graph_focus,
            )
        except Exception as exc:
            record("profile_menu_and_quick_find", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 3. accounts deep link, risk tabs, pagination
        try:
            goto(page, "/accounts?search=ACC_UI")
            page.wait_for_selector("tbody tr", timeout=15000)
            settle(page, extra_ms=600)
            deep_value = page.get_by_label("Search accounts").input_value()
            deep_rows = page.locator("tbody tr").count()
            deep_first = page.locator("tbody tr").first.inner_text()
            # Clear search and test pagination across the full account list.
            page.get_by_label("Search accounts").fill("")
            page.wait_for_timeout(1400)
            settle(page, extra_ms=500)
            range_before = page.get_by_text("Showing", exact=False).first.inner_text()
            page.get_by_role("button", name="Next page of accounts").click()
            page.wait_for_timeout(1200)
            settle(page, extra_ms=500)
            range_page2 = page.get_by_text("Showing", exact=False).first.inner_text()
            page.get_by_role("button", name="Previous page of accounts").click()
            page.wait_for_timeout(1000)
            settle(page, extra_ms=400)
            range_back = page.get_by_text("Showing", exact=False).first.inner_text()
            # Risk tab filter: Critical rows only.
            page.get_by_role("tab", name="Critical").click()
            page.wait_for_timeout(1200)
            settle(page, extra_ms=500)
            crit_rows = page.locator("tbody tr").count()
            crit_ok = crit_rows > 0 and all(
                "critical" in page.locator("tbody tr").nth(i).inner_text().lower() for i in range(min(crit_rows, 6))
            )
            page.get_by_role("tab", name="All").click()
            page.wait_for_timeout(1000)
            settle(page, extra_ms=300)
            record(
                "accounts_deep_link_tabs_pagination",
                deep_value == "ACC_UI" and deep_rows > 0 and "ACC_UI" in deep_first
                and "1 to 20 of" in range_before and "21 to 40 of" in range_page2 and "1 to 20 of" in range_back
                and crit_ok,
                deep_value=deep_value,
                deep_rows=deep_rows,
                range_before=range_before,
                range_page2=range_page2,
                critical_rows=crit_rows,
            )
        except Exception as exc:
            record("accounts_deep_link_tabs_pagination", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 4. graph zoom / center / inspector deep link
        try:
            goto(page, "/graph?account=ACC_UI_0010")
            settle(page, extra_ms=1400, timeout_ms=12000)
            node = page.locator("svg g[role='button']").first
            try:
                node.wait_for(timeout=10000)
            except Exception:
                pass
            node_count = page.locator("svg g[role='button']").count()
            zoom_text = zoom_label(page)
            page.get_by_role("button", name="Zoom in").click()
            page.wait_for_timeout(500)
            zoom_after_in = zoom_label(page)
            page.get_by_role("button", name="Reset zoom").click()
            page.wait_for_timeout(500)
            zoom_after_reset = zoom_label(page)
            page.get_by_role("button", name="Fit graph to view").click()
            page.wait_for_timeout(600)
            zoom_after_fit = zoom_label(page)
            centered = False
            inspector_open = False
            view_account_href = ""
            acct_ok = False
            acct_search = ""

            def open_node_inspector() -> bool:
                for _attempt in range(4):
                    try:
                        page.locator("svg g[role='button']").first.click(force=True)
                        page.get_by_role("dialog").wait_for(timeout=2500)
                        return True
                    except Exception:
                        page.wait_for_timeout(600)
                return False

            if node_count > 0:
                inspector_open = open_node_inspector()
                if inspector_open:
                    dialog = page.get_by_role("dialog")
                    dialog.get_by_role("button", name="Center on Node").click()
                    try:
                        page.wait_for_function("() => !document.querySelector('[role=dialog]')", timeout=5000)
                    except Exception:
                        page.wait_for_timeout(500)
                    settle(page, extra_ms=600, timeout_ms=8000)
                    centered = page.get_by_role("dialog").count() == 0 and page.get_by_text("Focus:", exact=False).count() > 0
                    second_open = open_node_inspector()
                    if second_open:
                        link = page.get_by_role("link", name="View account")
                        try:
                            link.first.wait_for(timeout=4000)
                        except Exception:
                            pass
                        if link.count():
                            view_account_href = link.first.get_attribute("href") or ""
                            link.first.click()
                            page.wait_for_url("**/accounts?search=*", timeout=15000)
                            page.wait_for_selector("tbody tr", timeout=15000)
                            settle(page, extra_ms=700)
                            acct_search = page.get_by_label("Search accounts").input_value()
                            acct_ok = acct_search.startswith("ACC") and acct_search in page.locator("tbody tr").first.inner_text()
            record(
                "graph_zoom_center_and_account_link",
                node_count > 0 and zoom_text.strip() == "100%" and zoom_after_in.strip() != "100%"
                and zoom_after_reset.strip() == "100%" and re.match(r"^\d+%$", zoom_after_fit.strip()) is not None
                and inspector_open and centered and acct_ok,
                node_count=node_count,
                zoom_text=zoom_text,
                zoom_after_in=zoom_after_in,
                zoom_after_reset=zoom_after_reset,
                zoom_after_fit=zoom_after_fit,
                inspector_open=inspector_open,
                centered=centered,
                view_account_href=view_account_href,
                account_deep_link_search=acct_search if node_count > 0 else "",
            )
        except Exception as exc:
            record("graph_zoom_center_and_account_link", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 5. transactions filters
        tx_stage = "init"
        try:
            def is_tx_get(resp) -> bool:
                return "/api/v1/transactions" in resp.url and resp.request.method == "GET" and resp.status == 200

            goto(page, "/transactions")
            tx_stage = "wait_initial_rows"
            page.wait_for_selector("tbody tr", timeout=30000)
            tx_stage = "settle_initial"
            settle(page, extra_ms=500)
            # Toggle flagged-only ON and wait for the flagged query response.
            tx_stage = "flagged_on"
            with page.expect_response(lambda r: is_tx_get(r) and "is_flagged=true" in r.url, timeout=60000):
                page.get_by_role("button", name="Flagged anomalies only").click()
            page.wait_for_timeout(500)
            pressed_on = page.get_by_role("button", name="Showing flagged only").get_attribute("aria-pressed")
            # Toggle flagged-only OFF (the unfiltered list may be served from cache without a new request).
            tx_stage = "flagged_off"
            page.get_by_role("button", name="Showing flagged only").click()
            page.wait_for_timeout(600)
            pressed_off = page.get_by_role("button", name="Flagged anomalies only").get_attribute("aria-pressed")
            # Account filter: wait for the filtered API response, then for the table to re-render.
            tx_stage = "account_filter"
            filter_input = page.get_by_label("Filter transactions by account")
            with page.expect_response(lambda r: is_tx_get(r) and "account_id=ACC_1001" in r.url, timeout=90000) as acc_resp:
                filter_input.fill("ACC_1001")
            page.wait_for_timeout(800)
            try:
                page.wait_for_function(
                    "() => { const rows = [...document.querySelectorAll('tbody tr')]; return rows.length > 0 && rows.some(r => r.innerText.includes('ACC_1001')); }",
                    timeout=30000,
                )
            except Exception:
                pass
            settle(page, extra_ms=400, timeout_ms=15000)
            tx_stage = "read_rows"
            data_rows = page.evaluate(
                "() => [...document.querySelectorAll('tbody tr')].filter(r => !r.querySelector('td[colspan]')).map(r => r.innerText)"
            )
            filter_rows = len(data_rows)
            filter_first = data_rows[0] if data_rows else ""
            record(
                "transactions_filters",
                pressed_on == "true" and pressed_off == "false" and filter_rows > 0 and "ACC_1001" in filter_first,
                pressed_on=pressed_on,
                pressed_off=pressed_off,
                filter_rows=filter_rows,
                filter_first=filter_first[:120],
            )
        except Exception as exc:
            record("transactions_filters", False, stage=tx_stage, error=str(exc)[:300])

        # ------------------------------------------------------------------ 6. alert triage (ack -> resolve)
        try:
            goto(page, "/alerts")
            page.wait_for_selector("tbody tr", timeout=15000)
            settle(page, extra_ms=700)
            target_row = page.locator("tbody tr", has_text="New").first
            if target_row.count() == 0:
                target_row = page.locator("tbody tr").first
            target_row.click(position={"x": 420, "y": 20})
            dialog = page.get_by_role("dialog")
            dialog.wait_for(timeout=6000)
            dialog_text_before = dialog.inner_text()
            page.get_by_role("button", name="Acknowledge").click()
            page.wait_for_timeout(900)
            try:
                page.wait_for_function("() => document.body.innerText.includes('Alert acknowledged')", timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(600)
            dialog_after_ack = page.get_by_role("dialog").inner_text()
            ack_ok = "Acknowledged" in dialog_after_ack
            page.get_by_role("button", name="Resolve").click()
            page.wait_for_timeout(900)
            try:
                page.wait_for_function("() => document.body.innerText.includes('Alert resolved')", timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(600)
            dialog_after_resolve = page.get_by_role("dialog").inner_text()
            resolve_ok = "Resolved" in dialog_after_resolve
            page.screenshot(path=str(SHOTS / "alert-triage.png"))
            # Close and confirm the row reflects the new status after invalidation.
            dialog.get_by_role("button", name="Close", exact=True).click()
            page.wait_for_timeout(900)
            settle(page, extra_ms=500)
            first_row_after = page.locator("tbody tr").first.inner_text()
            record(
                "alerts_triage_ack_resolve",
                ack_ok and resolve_ok,
                ack_ok=ack_ok,
                resolve_ok=resolve_ok,
                row_status_reflected=("resolved" in first_row_after.lower()),
                dialog_before=dialog_text_before[:120],
            )
        except Exception as exc:
            record("alerts_triage_ack_resolve", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 7. cases note + save status
        try:
            goto(page, "/cases")
            settle(page, extra_ms=900, timeout_ms=12000)
            note_text = f"UI control verification note {int(time.time())}"
            note_input = page.get_by_label("Investigation note")
            note_input.fill(note_text)
            page.get_by_role("button", name="Add Note").click()
            try:
                page.get_by_text("Investigation note added.", exact=False).wait_for(timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(600)
            note_added_msg = page.get_by_text("Investigation note added.", exact=False).count() > 0
            note_visible = page.get_by_text(note_text, exact=False).count() > 0
            page.get_by_role("button", name="Save Status / Assignee").click()
            try:
                page.get_by_text("Case status and assignment saved.", exact=False).wait_for(timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(400)
            saved_msg = page.get_by_text("Case status and assignment saved.", exact=False).count() > 0
            page.get_by_role("tab", name="Timeline").click()
            page.wait_for_timeout(700)
            timeline_has_note = page.get_by_text(note_text, exact=False).count() > 0
            page.screenshot(path=str(SHOTS / "case-note-timeline.png"), full_page=True)
            page.get_by_role("tab", name="Overview").click()
            record(
                "cases_note_and_save_controls",
                note_added_msg and note_visible and saved_msg and timeline_has_note,
                note_added_msg=note_added_msg,
                note_visible=note_visible,
                saved_msg=saved_msg,
                timeline_has_note=timeline_has_note,
            )
        except Exception as exc:
            record("cases_note_and_save_controls", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 8. live monitoring filter / timeline / details
        try:
            goto(page, "/live-monitoring")
            settle(page, extra_ms=900, timeout_ms=12000)
            type_select = page.get_by_label("Filter events by type")
            option_values = type_select.locator("option").evaluate_all("els => els.map(e => e.value)")
            filter_ok = False
            if len(option_values) > 1:
                type_select.select_option(option_values[1])
                page.wait_for_timeout(600)
                heading = page.get_by_text("Recent tenant events", exact=False).first.inner_text()
                raw_matches = page.get_by_text(option_values[1], exact=False).count()
                type_select.select_option("ALL")
                page.wait_for_timeout(300)
                filter_ok = (
                    type_select.input_value() == "ALL"
                    and re.match(r"^Recent tenant events \(\d+\)$", heading.strip()) is not None
                    and raw_matches > 0
                )
                filter_values = {"selected_then": option_values[1], "heading": heading, "raw_type_matches": raw_matches}
            else:
                filter_values = {}
                filter_ok = True
            page.get_by_label("Entity ID").fill("SIM-ACC-121")
            page.get_by_role("button", name="Load timeline").click()
            try:
                page.get_by_text("Events (1)", exact=False).first.wait_for(timeout=10000)
            except Exception:
                pass
            page.wait_for_timeout(500)
            events_visible = page.get_by_text("Events (1)", exact=False).count() > 0
            evidence_visible = page.get_by_text("Evidence (", exact=False).count() > 0
            # Expand technical details disclosures.
            for summary in page.locator("summary").all():
                try:
                    if not summary.evaluate("el => el.parentElement.open"):
                        summary.click()
                except Exception:
                    pass
            page.wait_for_timeout(400)
            tech_visible = page.get_by_text("transaction.ingested", exact=False).count() > 0 and page.locator("details[open]").count() > 0
            page.get_by_role("button", name="Refresh snapshot").click()
            page.wait_for_timeout(900)
            record(
                "live_monitoring_filter_timeline_details",
                filter_ok and events_visible and evidence_visible and tech_visible,
                type_options=option_values,
                filter_ok=filter_ok,
                filter_values=filter_values,
                events_visible=events_visible,
                evidence_visible=evidence_visible,
                details_open=page.locator("details[open]").count(),
            )
        except Exception as exc:
            record("live_monitoring_filter_timeline_details", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 9. simulator validation + controls + lifecycle
        try:
            goto(page, "/simulator")
            settle(page, extra_ms=700, timeout_ms=12000)
            # Validation: empty name.
            page.locator("#sim-name").fill("")
            page.get_by_role("button", name="Start run").click()
            page.wait_for_timeout(500)
            validation_ok = page.get_by_text("Run name is required.", exact=False).count() > 0
            run_name = f"ctrl-sim-{int(time.time())}"
            page.locator("#sim-name").fill(run_name)
            page.get_by_label("Total events", exact=True).fill("3")
            page.locator("#sim-batch").fill("1")
            page.get_by_role("button", name="Start run").click()
            row = page.locator("li", has=page.get_by_text(run_name, exact=True)).first
            try:
                row.wait_for(timeout=10000)
            except Exception:
                pass
            page.wait_for_timeout(600)
            created = row.count() > 0
            tps_input = row.get_by_label(f"TPS for {run_name}")
            tps_input.fill("12")
            row.get_by_role("button", name="Apply controls").click()
            try:
                page.get_by_text("Simulation controls updated.", exact=False).wait_for(timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(1000)
            controls_msg = page.get_by_text("Simulation controls updated.", exact=False).count() > 0
            try:
                row.get_by_text("TPS 12", exact=False).wait_for(timeout=6000)
            except Exception:
                pass
            tps_updated = "TPS 12" in row.inner_text()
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
            resumed = row.get_by_text("RUNNING").count() > 0
            row.get_by_role("button", name="Tick now").click()
            page.wait_for_timeout(1200)
            tick_feedback = page.get_by_text("Tick", exact=False).count() > 0
            row.get_by_role("button", name="Stop").click()
            try:
                row.get_by_text("STOPPED").wait_for(timeout=6000)
            except Exception:
                pass
            stopped = row.get_by_text("STOPPED").count() > 0
            page.screenshot(path=str(SHOTS / "simulator-controls.png"), full_page=True)
            record(
                "simulator_validation_controls_lifecycle",
                validation_ok and created and controls_msg and tps_updated and paused and resumed and tick_feedback and stopped,
                validation_ok=validation_ok,
                created=created,
                controls_msg=controls_msg,
                tps_updated=tps_updated,
                paused=paused,
                resumed=resumed,
                tick_feedback=tick_feedback,
                stopped=stopped,
            )
        except Exception as exc:
            record("simulator_validation_controls_lifecycle", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 10. live scoring reset/scenario/score
        try:
            goto(page, "/live-scoring")
            settle(page, extra_ms=700)
            textarea = page.locator("textarea").first
            initial_json = textarea.input_value()
            textarea.fill('{"temp": 1}')
            page.get_by_role("button", name="Reset Preset").click()
            page.wait_for_timeout(400)
            reset_json = textarea.input_value()
            reset_ok = reset_json == initial_json and "customer_age" in initial_json
            page.get_by_text("Account Onboarding (BAF)", exact=False).first.click()
            page.wait_for_timeout(500)
            baf_json = textarea.input_value()
            scenario_ok = "credit_risk_score" in baf_json
            page.get_by_text("Mobile Wallet (PaySim)", exact=False).first.click()
            page.wait_for_timeout(400)
            page.get_by_role("button", name="Score Event").click()
            try:
                page.get_by_text("Top Feature Attributions", exact=False).first.wait_for(timeout=20000)
            except Exception:
                pass
            page.wait_for_timeout(600)
            scored = page.get_by_text("Top Feature Attributions", exact=False).count() > 0 or page.get_by_text("Scoring Result", exact=False).count() > 0
            score_text = page.locator("text=/\\d+(\\.\\d+)?%/").first.inner_text() if page.locator("text=/\\d+(\\.\\d+)?%/").count() else ""
            record(
                "live_scoring_reset_scenario_score",
                reset_ok and scenario_ok and scored,
                reset_ok=reset_ok,
                scenario_ok=scenario_ok,
                scored=scored,
                sample_score=score_text,
            )
        except Exception as exc:
            record("live_scoring_reset_scenario_score", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 11. batch scoring upload -> results -> download
        try:
            batch_csv = tmp / "controls_batch_baf.csv"
            with batch_csv.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow([
                    "income", "customer_age", "credit_risk_score", "velocity_6h", "month",
                    "name_email_similarity", "prev_address_months_count", "current_address_months_count",
                    "days_since_request", "intended_balcon_amount", "payment_type", "zip_count_4w",
                    "velocity_24h", "velocity_4w", "employment_status", "housing_status", "source",
                    "device_os",
                ])
                writer.writerow([0.2, 54, 185, 4120.5, 7, 0.12, 2, 6, 0.05, 42.5, "AB", 8, 5900.2, 4800.0, "CA", "BA", "INTERNET", "linux"])
                writer.writerow([0.7, 31, 640, 120.0, 8, 0.45, 5, 12, 0.31, 15.0, "AA", 2, 250.5, 400.0, "CA", "BB", "INTERNET", "windows"])
                writer.writerow([0.1, 26, 120, 9800.0, 8, 0.08, 1, 3, 0.01, 90.0, "AB", 12, 15000.0, 22000.0, "CA", "BA", "INTERNET", "linux"])
            goto(page, "/batch-scoring")
            settle(page, extra_ms=700)
            page.locator("input[type='file']").set_input_files(str(batch_csv))
            page.wait_for_timeout(800)
            run_btn = page.get_by_role("button", name="Run Batch Scoring")
            run_btn.click()
            try:
                page.get_by_text("Rows scored", exact=False).wait_for(timeout=60000)
            except Exception:
                pass
            settle(page, extra_ms=600, timeout_ms=30000)
            rows_scored_visible = page.get_by_text("Rows scored", exact=False).count() > 0
            error_visible = page.locator("text=/Failed|error|unavailable/i").count() > 0 and not rows_scored_visible
            download_btn = page.get_by_role("button", name="Download Scored CSV")
            download_name = ""
            if download_btn.count() and rows_scored_visible:
                with page.expect_download(timeout=10000) as dl:
                    download_btn.click()
                download_name = dl.value.suggested_filename
            results_text = page.get_by_text("Rows scored", exact=False).first.inner_text() if rows_scored_visible else (page.locator("body").inner_text()[-300:])
            page.screenshot(path=str(SHOTS / "batch-scoring-results.png"), full_page=True)
            record(
                "batch_scoring_upload_results_download",
                rows_scored_visible and bool(download_name),
                rows_scored_visible=rows_scored_visible,
                download_name=download_name,
                error_visible=error_visible,
                results_text=results_text[:160],
            )
        except Exception as exc:
            record("batch_scoring_upload_results_download", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 12. data import CSV -> pipeline results
        try:
            ts = int(time.time())
            import_csv = tmp / "controls_ingest.csv"
            with import_csv.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(["transaction_id", "sender_account_id", "receiver_account_id", "amount", "currency", "timestamp"])
                writer.writerow([f"UI_CTRL_{ts}_1", "ACC_CTRL_UI_1", "ACC_CTRL_UI_2", "1250.50", "USD", "2026-12-18T10:15:00Z"])
                writer.writerow([f"UI_CTRL_{ts}_2", "ACC_CTRL_UI_2", "ACC_CTRL_UI_3", "420.00", "EUR", "2026-12-18T10:16:00Z"])
            goto(page, "/data-import")
            settle(page, extra_ms=700)
            page.locator("input[type='file']").set_input_files(str(import_csv))
            run_btn = page.get_by_role("button", name="Run AEGIS Detection Pipeline")
            try:
                page.wait_for_function(
                    "() => { const b=[...document.querySelectorAll('button')].find(x=>x.textContent.includes('Run AEGIS Detection Pipeline')); return !!b && !b.disabled; }",
                    timeout=20000,
                )
            except Exception:
                pass
            page.wait_for_timeout(500)
            page.screenshot(path=str(SHOTS / "data-import-validated.png"), full_page=True)
            run_btn.click()
            try:
                page.get_by_text("Pipeline Result Summary", exact=False).wait_for(timeout=180000)
            except Exception:
                pass
            settle(page, extra_ms=600, timeout_ms=30000)
            summary_visible = page.get_by_text("Pipeline Result Summary", exact=False).count() > 0
            body_text = page.inner_text("main") if page.locator("main").count() else page.inner_text("body")
            success_text = "Successfully processed" in body_text or "Pipeline Result Summary" in body_text
            failed = page.locator("text=/Ingestion failed|failed to|error while/i").count() > 0 and not summary_visible
            page.screenshot(path=str(SHOTS / "data-import-results.png"), full_page=True)
            record(
                "data_import_upload_pipeline_results",
                summary_visible and success_text and not failed,
                summary_visible=summary_visible,
                success_text=success_text,
                error_text=body_text[:200] if not summary_visible else "",
            )
        except Exception as exc:
            record("data_import_upload_pipeline_results", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 13. audit filters / re-verify / export / dialogs
        try:
            goto(page, "/audit")
            settle(page, extra_ms=700)
            try:
                page.wait_for_selector("tbody tr", timeout=12000)
            except Exception:
                pass

            def data_rows() -> list[str]:
                return page.evaluate(
                    "() => [...document.querySelectorAll('tbody tr')].filter(r => !r.querySelector('td[colspan]')).map(r => r.innerText)"
                )

            initial = data_rows()
            rows_initial = len(initial)
            search = page.get_by_label("Search audit events")
            search.fill("AUTH_LOGIN")
            page.wait_for_timeout(500)
            auth_rows = data_rows()
            actions_ok = len(auth_rows) > 0 and all("AUTH_LOGIN" in t for t in auth_rows[:10]) and len(auth_rows) <= rows_initial
            outcome_select = page.get_by_label("Filter by outcome")
            outcome_select.select_option("FAILED")
            page.wait_for_timeout(500)
            failed_rows = data_rows()
            filter_empty_ok = len(failed_rows) == 0 and page.get_by_text("No recorded audit events match", exact=False).count() > 0
            page.screenshot(path=str(SHOTS / "audit-filter-empty.png"))
            # Reset filters from the empty state action.
            page.get_by_role("button", name="Reset filters").click()
            page.wait_for_timeout(600)
            rows_restored = len(data_rows())
            outcome_select.select_option("SUCCESS")
            page.wait_for_timeout(500)
            success_rows = data_rows()
            success_ok = len(success_rows) > 0 and all("SUCCESS" in t for t in success_rows[:10])
            outcome_select.select_option("ALL")
            page.wait_for_timeout(400)
            # Re-verify chain
            page.get_by_role("button", name="Re-verify chain").click()
            page.wait_for_timeout(1800)
            verify_ok = page.get_by_text("VERIFIED", exact=False).count() > 0
            # Seal checkpoint dialog opens and cancels
            page.get_by_role("button", name="Seal checkpoint").click()
            seal_dialog = page.get_by_role("dialog")
            seal_dialog.wait_for(timeout=5000)
            seal_dialog_open = seal_dialog.count() > 0
            page.screenshot(path=str(SHOTS / "audit-seal-dialog.png"))
            seal_dialog.get_by_role("button", name="Cancel").click()
            page.wait_for_timeout(600)
            seal_closed = page.get_by_role("dialog").count() == 0
            # Export manifest download
            with page.expect_download(timeout=15000) as dl:
                page.get_by_role("button", name="Export manifest").click()
            export_name = dl.value.suggested_filename
            # Row dialog
            page.locator("tbody tr").first.click(position={"x": 300, "y": 20})
            try:
                page.get_by_text("Audit event details", exact=False).first.wait_for(timeout=5000)
            except Exception:
                pass
            detail_ok = page.get_by_text("Audit event details", exact=False).count() > 0
            if page.get_by_role("dialog").count():
                page.get_by_role("button", name="Close dialog").first.click()
            record(
                "audit_filters_verify_export_dialogs",
                rows_initial > 0 and actions_ok and filter_empty_ok and rows_restored == rows_initial and success_ok
                and verify_ok and seal_dialog_open and seal_closed
                and "aegis-audit-manifest" in export_name and detail_ok,
                rows_initial=rows_initial,
                auth_rows=len(auth_rows),
                failed_rows=len(failed_rows),
                filter_empty_ok=filter_empty_ok,
                rows_restored=rows_restored,
                success_rows=len(success_rows),
                success_ok=success_ok,
                verify_ok=verify_ok,
                seal_dialog_open=seal_dialog_open,
                seal_closed=seal_closed,
                export_name=export_name,
                detail_ok=detail_ok,
            )
        except Exception as exc:
            record("audit_filters_verify_export_dialogs", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 14. models / health / dashboard refresh
        try:
            goto(page, "/models")
            settle(page, extra_ms=900, timeout_ms=12000)
            cards_before = page.locator("h3").count()
            details_count = page.locator("summary").count()
            if details_count:
                page.locator("summary").first.click()
                page.wait_for_timeout(400)
            details_open = page.locator("details[open]").count() > 0
            page.get_by_role("button", name="Refresh").click()
            page.wait_for_timeout(1200)
            settle(page, extra_ms=500, timeout_ms=12000)
            cards_after = page.locator("h3").count()
            page.screenshot(path=str(SHOTS / "models-refreshed.png"), full_page=True)
            models_ok = cards_before > 0 and cards_after >= cards_before and details_open

            goto(page, "/health")
            settle(page, extra_ms=700, timeout_ms=12000)
            pipeline_ok = page.get_by_text("Pipeline services", exact=False).count() > 0
            page.get_by_role("button", name="Re-check").click()
            page.wait_for_timeout(1800)
            pipeline_after = page.get_by_text("Pipeline services", exact=False).count() > 0
            health_ok = pipeline_ok and pipeline_after

            goto(page, "/dashboard")
            settle(page, extra_ms=700, timeout_ms=12000)
            page.get_by_role("button", name="Refresh").click()
            page.wait_for_timeout(1500)
            settle(page, extra_ms=500, timeout_ms=12000)
            dash_ok = page.locator(".recharts-surface").count() >= 2 and page.get_by_text("Security & Fraud Overview").count() > 0
            record("models_health_dashboard_refresh", models_ok and health_ok and dash_ok, models_ok=models_ok, health_ok=health_ok, dash_ok=dash_ok, cards_before=cards_before, cards_after=cards_after)
        except Exception as exc:
            record("models_health_dashboard_refresh", False, error=str(exc)[:300])

        # ------------------------------------------------------------------ 15. profile menu sign out
        try:
            page.get_by_role("button", name="Open profile menu").click()
            page.get_by_role("menuitem", name="Sign out").click()
            page.wait_for_url("**/login", timeout=15000)
            page.wait_for_load_state("networkidle", timeout=15000)
            logged_out = "/login" in page.url
            login(page)
            record("profile_menu_sign_out", logged_out and "/dashboard" in page.url, logged_out=logged_out, re_login_url=page.url)
        except Exception as exc:
            record("profile_menu_sign_out", False, error=str(exc)[:300])

        browser.close()

    passed_count = sum(1 for v in results.values() if v.get("passed"))
    failed = [k for k, v in results.items() if not v.get("passed")]
    unexpected_console = [e for e in console_errors if not ("/login" in e and "401" in e)]
    report = {
        "generated_at": started.isoformat(),
        "base_url": BASE,
        "backend": "http://127.0.0.1:8000",
        "checks_total": len(results),
        "checks_passed": passed_count,
        "checks_failed": failed,
        "page_errors": page_errors,
        "console_errors": console_errors,
        "console_errors_expected": [e for e in console_errors if e not in unexpected_console],
        "console_errors_unexpected": unexpected_console,
        "checks": results,
        "status": "PASS" if (passed_count == len(results) and not page_errors and not unexpected_console) else "FAIL",
        "duration_seconds": round((datetime.now(timezone.utc) - started).total_seconds(), 2),
    }
    (OUT / "controls-verification.json").write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": report["status"],
        "checks_total": report["checks_total"],
        "checks_passed": report["checks_passed"],
        "checks_failed": failed,
        "page_errors": page_errors[:5],
        "console_errors": console_errors[:5],
        "duration_seconds": report["duration_seconds"],
    }, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
