"""B3: synthetic fallbacks must be explicit and exports must be blocked in demo mode."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB_SRC = ROOT / "apps" / "web" / "src"


def read(relative: str) -> str:
    return (WEB_SRC / relative).read_text(encoding="utf-8")


def test_mock_responses_require_demo_mode():
    api = read("lib/api.ts")
    assert "NEXT_PUBLIC_DEMO_MODE" in api
    assert "export function isDemoMode()" in api
    assert "if (DEMO_MODE && isNetworkError)" in api
    assert "Seamlessly serving simulated" not in api


def test_pages_do_not_silently_fall_back_to_mock_data():
    offenders = []
    for path in WEB_SRC.rglob("*.tsx"):
        text = path.read_text(encoding="utf-8")
        if "Using offline simulated" in text:
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, "Silent mock fallback remains in: " + ", ".join(offenders)


def test_demo_banner_is_mounted():
    assert (WEB_SRC / "components" / "layout" / "ApiModeBanner.tsx").exists()
    layout = read("app/(dashboard)/layout.tsx")
    assert "ApiModeBanner" in layout
    assert "<ApiModeBanner />" in layout


def test_dossier_exports_are_blocked_in_demo_mode():
    cases = read("app/(dashboard)/cases/page.tsx")
    assert "function blockDemoExport()" in cases
    for function_name in (
        "downloadMuleReportText",
        "downloadMuleReportJson",
        "downloadMuleReportCsv",
        "downloadMuleReportHtml",
        "downloadMuleReportMarkdown",
        "printReportPdf",
    ):
        marker = f"function {function_name}() {{\n    if (blockDemoExport()"
        assert marker in cases, f"{function_name} is not guarded"
    assert "disabled={demo}" in cases
