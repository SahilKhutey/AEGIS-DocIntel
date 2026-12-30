"""
AEGIS-DocIntel — Test Suite for Product Hunt MCP Launch Orchestrator
===================================================================
Validates the 10 workstreams (PH-MCP-01 through PH-MCP-10), honest dry-run
gating, PNG asset staging, canonical listing copy loading, and Product Hunt
MCP JSON schema compatibility.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from scripts.launch.mcp_product_hunt_orchestrator import (
    AUDIT_MCP_DIR,
    DIST_ASSETS_DIR,
    MAX_INLINE_IMAGE_BYTES,
    MCP_SCHEMAS_DIR,
    PRODUCT_DESCRIPTION,
    PRODUCT_NAME,
    PRODUCT_OPEN_SOURCE,
    PRODUCT_TAGLINE,
    PRODUCT_URL,
    RAW_MAKER_COMMENT_PARAGRAPHS,
    LaunchAcceptanceReport,
    LaunchOrchestrator,
    format_maker_comment_html,
)


def test_html_maker_comment_formatting():
    """Verify HTML comment escapes raw HTML, converts **bold**, and stays under 20k chars."""
    sample = [
        "Hey <script>alert(1)</script>!",
        "• **Spatial DAG:** Reconstructs reading order.",
        "• **Knapsack:** Optimizes tokens.",
        "Thanks!",
    ]
    html = format_maker_comment_html(sample)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<ul><li><strong>Spatial DAG:</strong> Reconstructs reading order.</li>" in html
    assert "<li><strong>Knapsack:</strong> Optimizes tokens.</li></ul>" in html
    assert html.endswith("<p>Thanks!</p>")

    real_html = format_maker_comment_html(RAW_MAKER_COMMENT_PARAGRAPHS)
    assert 100 < len(real_html) <= 20000
    assert "**" not in real_html, "Unconverted markdown bold markers must not leak to HTML"


def test_canonical_listing_fields_and_limits():
    """Verify listing copy is loaded from canonical files and respects Product Hunt limits."""
    assert PRODUCT_NAME == "AEGIS-DocIntel"
    assert len(PRODUCT_NAME) <= 40
    assert len(PRODUCT_TAGLINE) <= 60, f"Tagline exceeds 60 chars: {len(PRODUCT_TAGLINE)}"
    assert len(PRODUCT_DESCRIPTION) <= 500, f"Description exceeds 500 chars: {len(PRODUCT_DESCRIPTION)}"
    assert PRODUCT_URL.startswith("https://")
    # Dual-licensed repo must not falsely advertise full platform as purely open-source
    assert PRODUCT_OPEN_SOURCE is False


def test_start_launch_payload_omits_ph_mcp_url(monkeypatch):
    """Verify start_launch payload never mistakenly inserts Product Hunt's own MCP server URL."""
    monkeypatch.delenv("AEGIS_MCP_SERVER_URL", raising=False)
    orch = LaunchOrchestrator(dry_run=True)
    values = orch._build_initial_values()
    assert "mcpServerUrls" not in values
    assert values["openSource"] is False


def test_acceptance_criteria_model():
    """Verify LaunchAcceptanceReport gates prelaunch properly."""
    report = LaunchAcceptanceReport()
    assert report.all_prelaunch_passed() is False

    report.account_verified = True
    report.draft_created = True
    report.description_verified = True
    report.logo_gallery_uploaded = True
    report.makers_associated = True
    report.links_verified = True
    report.pricing_verified = True
    report.core_workflow_verified = True
    report.security_privacy_verified = True
    report.beta_validation_completed = True
    report.final_listing_approved = True

    assert report.all_prelaunch_passed() is True
    assert report.publication_confirmed is False


def test_dry_run_is_honest_and_does_not_fake_live_verification():
    """Dry-run must not falsely mark OAuth, draft creation, uploads, or pilots as passed."""
    orchestrator = LaunchOrchestrator(dry_run=True)
    results = orchestrator.run_full_preparation_pipeline()

    assert results["all_prelaunch_passed"] is False
    assert results["PH-MCP-01"]["status"] == "SIMULATED_PENDING_OAUTH"
    assert results["PH-MCP-02"]["status"] == "SIMULATED_PAYLOAD_VALID"
    assert results["PH-MCP-03"]["status"] == "CONTENT_VALID"
    assert results["PH-MCP-04"]["status"] == "SIMULATED_ASSETS_VALID"
    assert results["PH-MCP-05"]["status"] == "SIMULATED_PENDING_OAUTH"
    assert results["PH-MCP-06"]["status"] == "SIMULATED_WITH_BLOCKERS"
    assert results["PH-MCP-07-PREVIEW"]["status"] == "SIMULATED_NEEDS_OAUTH_AND_CONFIRMATION"

    # PH-MCP-08..10 helpers exist and stay honest in dry-run
    assert orchestrator.ph_mcp_08_launch_day_monitoring()["status"] == "PREPARED"
    assert orchestrator.ph_mcp_09_community_feedback()["status"] == "PREPARED_MANUAL_REPLY_ONLY"
    assert orchestrator.ph_mcp_10_post_launch_analytics()["status"] == "PREPARED"

    acct_report = AUDIT_MCP_DIR / "account-readiness-report.md"
    assert acct_report.exists()
    assert "DRY_RUN" in acct_report.read_text(encoding="utf-8")

    prelaunch_report = AUDIT_MCP_DIR / "pre-launch-validation-report.md"
    assert prelaunch_report.exists()
    content = prelaunch_report.read_text(encoding="utf-8")
    assert "BLOCKED" in content
    assert "- [ ] **PH-AC-01**" in content
    assert "- [ ] **PH-AC-12**" in content


def test_publication_requires_nonempty_confirmation_token():
    """PH-MCP-07 step 2 must reject empty confirmation tokens."""
    orchestrator = LaunchOrchestrator(dry_run=True)
    with pytest.raises(ValueError, match="confirmation_token"):
        orchestrator.ph_mcp_07_publication_execute("")


def test_raster_png_assets_ready_for_mcp_staging():
    """Verify prepare_launch_asset uses PNGs (not SVGs) and stays under 3 MB decoded."""
    logo_path = DIST_ASSETS_DIR / "logo-512x512.png"
    assert logo_path.exists()
    assert logo_path.stat().st_size <= MAX_INLINE_IMAGE_BYTES
    assert logo_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    for name in [
        "gallery-01-hero.png",
        "gallery-02-workflow.png",
        "gallery-03-retrieval.png",
        "gallery-04-structured-output.png",
        "gallery-05-trust-security.png",
    ]:
        gp = DIST_ASSETS_DIR / name
        assert gp.exists(), f"Missing rendered PNG: {gp}"
        assert gp.stat().st_size <= MAX_INLINE_IMAGE_BYTES
        raw = gp.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(base64.b64encode(raw)) < 4066686


def test_product_hunt_schema_field_compatibility():
    """Verify orchestrator values map directly to start_launch and update_launch schemas."""
    if not MCP_SCHEMAS_DIR.exists():
        pytest.skip(f"MCP schemas dir {MCP_SCHEMAS_DIR} not found")

    start_schema = json.loads((MCP_SCHEMAS_DIR / "start_launch.json").read_text(encoding="utf-8"))
    values_props = start_schema["parameters"]["properties"]["values"]["properties"]
    for field_name in ["name", "tagline", "description", "pricingType", "openSource", "commentBody"]:
        assert field_name in values_props

    update_schema = json.loads((MCP_SCHEMAS_DIR / "update_launch.json").read_text(encoding="utf-8"))
    changes_props = update_schema["parameters"]["properties"]["changes"]["properties"]
    assert "thumbnailAssetId" in changes_props
    assert "galleryAssetIds" in changes_props
    assert "makerIds" in changes_props
