"""
AEGIS-DocIntel — Product Hunt MCP Launch Orchestrator
====================================================
Implements all 10 MCP launch execution workstreams (PH-MCP-01 through PH-MCP-10)
and validates all 12 Product Hunt Launch Acceptance Criteria (PH-AC-01 through PH-AC-12)
using the official Product Hunt MCP server schemas.

Workstreams:
- PH-MCP-01: Account and launch readiness (get_my_account, get_launch_context, list_my_launches)
- PH-MCP-02: Product listing creation (start_launch)
- PH-MCP-03: Listing content & HTML maker comment (update_launch)
- PH-MCP-04: Media and launch assets — PNG only (prepare_launch_asset, update_launch)
- PH-MCP-05: Makers and launch metadata (get_launch_context, update_launch)
- PH-MCP-06: Draft validation and scheduling (get_launch, pre-launch report)
- PH-MCP-07: Publication with 2-step confirmation (submit_launch)
- PH-MCP-08: Launch-day monitoring (get_launch, get_product_profile, get_product_leaderboard)
- PH-MCP-09: Community feedback triage (list_comments, categorization)
- PH-MCP-10: Post-launch analytics & performance report
"""

from __future__ import annotations

import base64
import html as html_lib
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MCP_SCHEMAS_DIR = Path(r"C:\Users\ASUS\.gemini\antigravity\mcp\producthunt")
LAUNCH_DIR = REPO_ROOT / "launch" / "product-hunt"
LISTING_DIR = LAUNCH_DIR / "listing"
DIST_ASSETS_DIR = LAUNCH_DIR / "distribution_assets"
AUDIT_MCP_DIR = REPO_ROOT / "audit" / "product-hunt" / "mcp"

MCP_ENDPOINT = "https://mcp.producthunt.com/mcp"
MAX_INLINE_IMAGE_BYTES = 3 * 1024 * 1024  # Product Hunt MCP inline base64 cap (3 MB decoded)
SUPPORTED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

PRODUCT_URL = "https://github.com/SahilKhutey/AEGIS-DocIntel"
# Full repository uses dual licensing (aegis-docprep: Apache-2.0; full platform: Evaluation & Research License).
# Per launch/KNOWN_LIMITATIONS.md, do not mark the full platform repository as purely permissive open-source.
PRODUCT_OPEN_SOURCE = False
PRODUCT_PRICING_TYPE = "free"


def _extract_blockquote(md_path: Path, fallback: str) -> str:
    """Return the first bold/plain markdown blockquote line from a listing spec file."""
    if not md_path.exists():
        return fallback
    for raw in md_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("> "):
            cleaned = line[2:].strip()
            if cleaned.startswith("**") and cleaned.endswith("**"):
                cleaned = cleaned[2:-2].strip()
            if cleaned.startswith("`") and cleaned.endswith("`"):
                cleaned = cleaned[1:-1].strip()
            return cleaned
    return fallback


def _extract_chosen_name(md_path: Path, fallback: str = "AEGIS-DocIntel") -> str:
    if not md_path.exists():
        return fallback
    text = md_path.read_text(encoding="utf-8")
    m = re.search(r"\*\*Chosen Name:\*\*\s*`([^`]+)`", text)
    return m.group(1).strip() if m else fallback


def _extract_maker_comment_lines(md_path: Path) -> List[str]:
    """Load canonical maker comment text from MAKER_COMMENT.md without markdown artifacts."""
    if not md_path.exists():
        return []
    text = md_path.read_text(encoding="utf-8")
    marker = "### Approved First Maker Comment Copy"
    body = text.split(marker, 1)[1] if marker in text else text
    lines: List[str] = []
    for raw in body.splitlines():
        stripped = raw.strip()
        if not stripped or stripped == "---":
            continue
        if stripped.startswith("### "):
            lines.append(f"**{stripped[4:].strip()}**")
        elif stripped.startswith("- "):
            lines.append(f"• {stripped[2:].strip()}")
        elif re.match(r"^\d+\.\s+", stripped):
            lines.append(f"• {re.sub(r'^\d+\.\s+', '', stripped)}")
        else:
            lines.append(stripped)
    return lines


PRODUCT_NAME = _extract_chosen_name(LISTING_DIR / "PRODUCT_NAME.md", "AEGIS-DocIntel")
PRODUCT_TAGLINE = _extract_blockquote(
    LISTING_DIR / "TAGLINE.md",
    "AI-powered intelligence for complex documents",
)
PRODUCT_DESCRIPTION = _extract_blockquote(
    LISTING_DIR / "DESCRIPTION.md",
    (
        "AEGIS-DocIntel helps researchers and technical teams turn complex documents "
        "into structured, searchable intelligence. Bring document processing, intelligent "
        "retrieval, context optimization and AI-assisted analysis into one workflow. Explore "
        "a new approach to understanding information across documents."
    ),
)
RAW_MAKER_COMMENT_PARAGRAPHS = _extract_maker_comment_lines(LISTING_DIR / "MAKER_COMMENT.md") or [
    "Hey Product Hunt! 👋",
    "I'm Sahil, creator of AEGIS-DocIntel.",
]


def _inline_markdown_to_html(text: str) -> str:
    """Escape HTML safely and convert **bold** spans to <strong>."""
    escaped = html_lib.escape(text, quote=False)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)


def format_maker_comment_html(paragraphs: List[str]) -> str:
    """Format maker comment into Product Hunt compliant HTML (<p>, <ul>, <li>, <strong>)."""
    html_parts: List[str] = []
    in_list = False

    for p in paragraphs:
        text = p.strip()
        if not text:
            continue
        if text.startswith("• "):
            if not in_list:
                html_parts.append("<ul>")
                in_list = True
            item_text = _inline_markdown_to_html(text[2:].strip())
            html_parts.append(f"<li>{item_text}</li>")
        else:
            if in_list:
                html_parts.append("</ul>")
                in_list = False
            html_parts.append(f"<p>{_inline_markdown_to_html(text)}</p>")

    if in_list:
        html_parts.append("</ul>")

    return "".join(html_parts)


@dataclass
class LaunchAcceptanceReport:
    account_verified: bool = False
    draft_created: bool = False
    description_verified: bool = False
    logo_gallery_uploaded: bool = False
    makers_associated: bool = False
    links_verified: bool = False
    pricing_verified: bool = False
    core_workflow_verified: bool = False
    security_privacy_verified: bool = False
    beta_validation_completed: bool = False
    final_listing_approved: bool = False
    publication_confirmed: bool = False  # Two-step confirmation gate

    def all_prelaunch_passed(self) -> bool:
        return (
            self.account_verified
            and self.draft_created
            and self.description_verified
            and self.logo_gallery_uploaded
            and self.makers_associated
            and self.links_verified
            and self.pricing_verified
            and self.core_workflow_verified
            and self.security_privacy_verified
            and self.beta_validation_completed
            and self.final_listing_approved
        )


def _check_local_evidence() -> Dict[str, bool]:
    """Derive local acceptance flags from real repo evidence files (never hardcode True)."""
    phase_a = REPO_ROOT / "audit" / "product-development" / "phase-a" / "PHASE_A_PRODUCT_READINESS_SIGNOFF.md"
    phase_b = REPO_ROOT / "audit" / "product-development" / "phase-b" / "PHASE_B_SECURITY_PRIVACY_BETA_SIGNOFF.md"
    phase_c = REPO_ROOT / "audit" / "product-development" / "phase-c" / "PHASE_C_POSITIONING_MARKET_VALIDATION_SIGNOFF.md"
    phase_d = REPO_ROOT / "audit" / "product-development" / "phase-d" / "PHASE_D_WEBSITE_LAUNCH_ASSETS_SIGNOFF.md"
    known_lim = REPO_ROOT / "launch" / "KNOWN_LIMITATIONS.md"

    # Respect KNOWN_LIMITATIONS.md honesty: zero concluded external enterprise pilot trials
    has_external_pilots = True
    if known_lim.exists():
        kl_text = known_lim.read_text(encoding="utf-8")
        if "Zero Completed External Pilots" in kl_text:
            has_external_pilots = False

    return {
        "core_workflow_verified": phase_a.exists(),
        "security_privacy_verified": phase_b.exists(),
        "beta_validation_completed": has_external_pilots,
        "final_listing_approved": phase_c.exists() and phase_d.exists(),
    }


class ProductHuntMCPClient:
    """Direct HTTP/JSON-RPC client for Product Hunt MCP Server."""

    def __init__(self, endpoint: str = MCP_ENDPOINT, token: Optional[str] = None):
        self.endpoint = endpoint
        self.token = token or os.getenv("PRODUCTHUNT_TOKEN") or os.getenv("PRODUCT_HUNT_API_KEY")
        self._request_counter = 0

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Invoke an MCP tool via Streamable HTTP POST."""
        self._request_counter += 1
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        payload = {
            "jsonrpc": "2.0",
            "id": self._request_counter,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }

        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp_data = resp.read().decode("utf-8")
                if resp_data.startswith("event:") or "data:" in resp_data:
                    for line in resp_data.splitlines():
                        if line.startswith("data:"):
                            return json.loads(line[5:].strip())
                return json.loads(resp_data)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            return {
                "jsonrpc": "2.0",
                "id": self._request_counter,
                "error": {
                    "code": e.code,
                    "message": f"HTTP {e.code}: {e.reason}",
                    "body": body,
                },
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": self._request_counter,
                "error": {
                    "code": -32603,
                    "message": str(e),
                },
            }


def _extract_mcp_error(resp: Dict[str, Any]) -> Optional[str]:
    """Return error message from either JSON-RPC error or MCP isError result."""
    if "error" in resp:
        return resp["error"].get("message", "Unknown JSON-RPC error")
    result = resp.get("result")
    if isinstance(result, dict) and result.get("isError"):
        content = result.get("content", [])
        if content and isinstance(content, list):
            return content[0].get("text", "MCP tool returned isError=true")
        return "MCP tool returned isError=true"
    return None


class LaunchOrchestrator:
    """Orchestrates all 10 MCP workstreams for AEGIS-DocIntel."""

    def __init__(self, client: Optional[ProductHuntMCPClient] = None, dry_run: bool = False):
        self.client = client or ProductHuntMCPClient()
        self.dry_run = dry_run
        evidence = _check_local_evidence()
        self.report = LaunchAcceptanceReport(**evidence)
        self.draft_id: Optional[str] = None
        self.draft_revision: Optional[str] = None
        self.account_id: Optional[str] = None
        self.maker_username: str = "SahilKhutey"
        self.topic_ids: List[str] = []
        self.category_ids: List[str] = []
        AUDIT_MCP_DIR.mkdir(parents=True, exist_ok=True)

    def _build_initial_values(self) -> Dict[str, Any]:
        """Construct Product Hunt start_launch values strictly matching schema."""
        values: Dict[str, Any] = {
            "name": PRODUCT_NAME,
            "tagline": PRODUCT_TAGLINE,
            "description": PRODUCT_DESCRIPTION,
            "pricingType": PRODUCT_PRICING_TYPE,
            "openSource": PRODUCT_OPEN_SOURCE,
            "commentBody": format_maker_comment_html(RAW_MAKER_COMMENT_PARAGRAPHS),
        }
        # Only attach AEGIS's own MCP server URL when explicitly configured via env var
        aegis_mcp_url = os.getenv("AEGIS_MCP_SERVER_URL", "").strip()
        if aegis_mcp_url:
            values["mcpServerUrls"] = [aegis_mcp_url]
        return values

    def ph_mcp_01_account_and_launch_readiness(self) -> Dict[str, Any]:
        """PH-MCP-01: Account and Launch Readiness inspection."""
        print("[*] Executing PH-MCP-01: Account and launch readiness...")
        result: Dict[str, Any] = {
            "workstream": "PH-MCP-01",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "account": None,
            "context": None,
            "existing_launches": [],
            "status": "PENDING",
        }

        if self.dry_run:
            print("  [DRY-RUN] Skipping live OAuth call; account verification remains pending.")
            self.account_id = None
            self.report.account_verified = False
            result["status"] = "SIMULATED_PENDING_OAUTH"
            self._write_account_readiness_report(result)
            return result

        acct_resp = self.client.call_tool("get_my_account", {})
        err = _extract_mcp_error(acct_resp)
        if err:
            result["error"] = err
            result["status"] = "UNAUTHORIZED_OR_ERROR"
            print(f"  [!] get_my_account failed: {err}")
            self._write_account_readiness_report(result)
            return result

        acct_data = acct_resp.get("result", {})
        result["account"] = acct_data
        self.account_id = str(acct_data.get("id") or acct_data.get("user", {}).get("id") or "")
        self.report.account_verified = bool(self.account_id)

        # Updated get_launch_context contract: send url, name, description together
        ctx_resp = self.client.call_tool(
            "get_launch_context",
            {
                "url": PRODUCT_URL,
                "name": PRODUCT_NAME,
                "description": PRODUCT_DESCRIPTION,
            },
        )
        result["context"] = ctx_resp.get("result")

        launches_resp = self.client.call_tool("list_my_launches", {})
        result["existing_launches"] = launches_resp.get("result", {}).get("launches", [])

        result["status"] = "VERIFIED_READY"
        self._write_account_readiness_report(result)
        return result

    def ph_mcp_02_product_listing_creation(self) -> Dict[str, Any]:
        """PH-MCP-02: Create or resume product draft."""
        print("[*] Executing PH-MCP-02: Product listing creation...")
        result: Dict[str, Any] = {
            "workstream": "PH-MCP-02",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "draft_id": None,
            "status": "PENDING",
        }

        idempotency_key = f"aegis-launch-{uuid.uuid5(uuid.NAMESPACE_URL, PRODUCT_URL)}"
        initial_values = self._build_initial_values()

        if self.dry_run:
            print("  [DRY-RUN] Validated start_launch payload locally (no draft created remotely).")
            result["payload_preview"] = {
                "url": PRODUCT_URL,
                "idempotency_key": idempotency_key,
                "values": initial_values,
            }
            result["status"] = "SIMULATED_PAYLOAD_VALID"
            return result

        if not self.report.account_verified:
            result["status"] = "BLOCKED_UNAUTHORIZED"
            return result

        start_resp = self.client.call_tool(
            "start_launch",
            {
                "url": PRODUCT_URL,
                "idempotency_key": idempotency_key,
                "product_choice": "new",
                "values": initial_values,
            },
        )
        err = _extract_mcp_error(start_resp)
        if err:
            result["error"] = err
            result["status"] = "FAILED"
            return result

        launch_data = start_resp.get("result", {}).get("launch", {})
        self.draft_id = launch_data.get("id")
        self.draft_revision = launch_data.get("revision")
        self.report.draft_created = bool(self.draft_id)
        self.report.description_verified = bool(launch_data.get("description"))
        self.report.links_verified = bool(launch_data.get("url"))
        self.report.pricing_verified = bool(launch_data.get("pricingType"))
        result["draft_id"] = self.draft_id
        result["status"] = "DRAFT_ACTIVE"
        return result

    def ph_mcp_03_listing_content(self) -> Dict[str, Any]:
        """PH-MCP-03: Validate listing text bounds and HTML maker comment."""
        print("[*] Executing PH-MCP-03: Validating listing content and maker comment...")
        comment_html = format_maker_comment_html(RAW_MAKER_COMMENT_PARAGRAPHS)
        issues: List[str] = []
        if len(PRODUCT_NAME) > 40:
            issues.append(f"Name exceeds 40 chars ({len(PRODUCT_NAME)})")
        if len(PRODUCT_TAGLINE) > 60:
            issues.append(f"Tagline exceeds 60 chars ({len(PRODUCT_TAGLINE)})")
        if len(PRODUCT_DESCRIPTION) > 500:
            issues.append(f"Description exceeds 500 chars ({len(PRODUCT_DESCRIPTION)})")
        if len(comment_html) > 20000:
            issues.append(f"Maker comment HTML exceeds 20,000 chars ({len(comment_html)})")

        valid = len(issues) == 0
        if valid:
            self.report.description_verified = True
            self.report.links_verified = PRODUCT_URL.startswith("https://")
            self.report.pricing_verified = PRODUCT_PRICING_TYPE in {"free", "free_options", "payment_required"}

        return {
            "workstream": "PH-MCP-03",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "name_length": len(PRODUCT_NAME),
            "tagline_length": len(PRODUCT_TAGLINE),
            "description_length": len(PRODUCT_DESCRIPTION),
            "comment_html_length": len(comment_html),
            "issues": issues,
            "status": "CONTENT_VALID" if valid else "CONTENT_INVALID",
        }

    def _validate_raster_asset(self, path: Path) -> Optional[str]:
        """Ensure asset exists, is PNG/JPEG/WebP/GIF (not SVG), and fits 3 MB inline limit."""
        if not path.exists():
            return f"Missing image asset: {path}"
        if path.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
            return f"Unsupported format for prepare_launch_asset ({path.suffix}): {path.name}; use PNG/JPEG/WebP/GIF"
        size = path.stat().st_size
        if size == 0:
            return f"Empty image asset: {path.name}"
        if size > MAX_INLINE_IMAGE_BYTES:
            return f"Image exceeds 3 MB inline limit ({size} bytes): {path.name}"
        return None

    def ph_mcp_04_media_and_launch_assets(self) -> Dict[str, Any]:
        """PH-MCP-04: Stage raster PNG thumbnail and gallery assets via prepare_launch_asset."""
        print("[*] Executing PH-MCP-04: Staging raster PNG media and gallery assets...")
        result: Dict[str, Any] = {
            "workstream": "PH-MCP-04",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "thumbnail_file": None,
            "gallery_files": [],
            "thumbnail_asset_id": None,
            "gallery_asset_ids": [],
            "status": "PENDING",
        }

        logo_path = DIST_ASSETS_DIR / "logo-512x512.png"
        gallery_files = [
            DIST_ASSETS_DIR / "gallery-01-hero.png",
            DIST_ASSETS_DIR / "gallery-02-workflow.png",
            DIST_ASSETS_DIR / "gallery-03-retrieval.png",
            DIST_ASSETS_DIR / "gallery-04-structured-output.png",
            DIST_ASSETS_DIR / "gallery-05-trust-security.png",
        ]

        asset_errors = []
        logo_err = self._validate_raster_asset(logo_path)
        if logo_err:
            asset_errors.append(logo_err)
        for gf in gallery_files:
            gf_err = self._validate_raster_asset(gf)
            if gf_err:
                asset_errors.append(gf_err)

        if asset_errors:
            result["errors"] = asset_errors
            result["status"] = "ASSETS_INVALID"
            return result

        result["thumbnail_file"] = str(logo_path)
        result["gallery_files"] = [str(p) for p in gallery_files]

        if self.dry_run:
            print(f"  [DRY-RUN] Verified raster PNG thumbnail ({logo_path.name}) and {len(gallery_files)} gallery PNGs.")
            result["status"] = "SIMULATED_ASSETS_VALID"
            return result

        if not self.draft_id:
            result["status"] = "BLOCKED_NO_DRAFT"
            return result

        thumb_b64 = base64.b64encode(logo_path.read_bytes()).decode("ascii")
        thumb_resp = self.client.call_tool(
            "prepare_launch_asset",
            {
                "launch_id": self.draft_id,
                "kind": "thumbnail",
                "idempotency_key": f"thumb-{self.draft_id}",
                "content": thumb_b64,
            },
        )
        thumb_asset_id = thumb_resp.get("result", {}).get("asset_id")
        result["thumbnail_asset_id"] = thumb_asset_id

        gallery_ids: List[str] = []
        for g_file in gallery_files:
            g_b64 = base64.b64encode(g_file.read_bytes()).decode("ascii")
            g_resp = self.client.call_tool(
                "prepare_launch_asset",
                {
                    "launch_id": self.draft_id,
                    "kind": "gallery",
                    "idempotency_key": f"gal-{g_file.stem}-{self.draft_id}",
                    "content": g_b64,
                },
            )
            g_id = g_resp.get("result", {}).get("asset_id")
            if g_id:
                gallery_ids.append(g_id)
        result["gallery_asset_ids"] = gallery_ids

        if thumb_asset_id and len(gallery_ids) == len(gallery_files):
            up_resp = self.client.call_tool(
                "update_launch",
                {
                    "launch_id": self.draft_id,
                    "expected_revision": self.draft_revision,
                    "idempotency_key": f"attach-assets-{self.draft_id}",
                    "changes": {
                        "thumbnailAssetId": thumb_asset_id,
                        "galleryAssetIds": gallery_ids,
                    },
                },
            )
            err = _extract_mcp_error(up_resp)
            if not err:
                self.draft_revision = up_resp.get("result", {}).get("launch", {}).get("revision", self.draft_revision)
                self.report.logo_gallery_uploaded = True
                result["status"] = "ASSETS_ATTACHED"
            else:
                result["error"] = err
                result["status"] = "ATTACH_FAILED"
        else:
            result["status"] = "STAGING_INCOMPLETE"
        return result

    def ph_mcp_05_makers_and_launch_metadata(self) -> Dict[str, Any]:
        """PH-MCP-05: Associate makers and category/topic IDs via get_launch_context + update_launch."""
        print("[*] Executing PH-MCP-05: Configuring makers and topics...")
        result: Dict[str, Any] = {
            "workstream": "PH-MCP-05",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "maker_username": self.maker_username,
            "status": "PENDING",
        }

        if self.dry_run:
            print("  [DRY-RUN] Maker/topic ID resolution requires live OAuth session.")
            result["status"] = "SIMULATED_PENDING_OAUTH"
            return result

        if not self.draft_id or not self.account_id:
            result["status"] = "BLOCKED_NO_DRAFT_OR_ACCOUNT"
            return result

        changes: Dict[str, Any] = {"makerIds": [self.account_id]}
        if self.category_ids:
            changes["categories"] = self.category_ids[:3]
        if self.topic_ids:
            changes["topics"] = self.topic_ids[:3]

        up_resp = self.client.call_tool(
            "update_launch",
            {
                "launch_id": self.draft_id,
                "expected_revision": self.draft_revision,
                "idempotency_key": f"meta-{self.draft_id}",
                "changes": changes,
            },
        )
        err = _extract_mcp_error(up_resp)
        if err:
            result["error"] = err
            result["status"] = "FAILED"
            return result

        self.draft_revision = up_resp.get("result", {}).get("launch", {}).get("revision", self.draft_revision)
        self.report.makers_associated = True
        result["status"] = "METADATA_CONFIGURED"
        return result

    def ph_mcp_06_draft_validation_and_scheduling(self) -> Dict[str, Any]:
        """PH-MCP-06: Draft validation and pre-launch report generation."""
        print("[*] Executing PH-MCP-06: Draft validation and scheduling check...")
        if not self.dry_run and self.draft_id:
            read_resp = self.client.call_tool("get_launch", {"launch_id": self.draft_id})
            launch_err = _extract_mcp_error(read_resp)
        else:
            launch_err = None

        ready = self.report.all_prelaunch_passed() and launch_err is None
        status = "READY" if ready else ("SIMULATED_WITH_BLOCKERS" if self.dry_run else "BLOCKED")
        result = {
            "workstream": "PH-MCP-06",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "acceptance_criteria": asdict(self.report),
            "launch_ready": ready,
            "status": status,
        }
        if launch_err:
            result["error"] = launch_err

        self._write_pre_launch_validation_report(result)
        return result

    def ph_mcp_07_publication_preview(self) -> Dict[str, Any]:
        """PH-MCP-07 (Step 1): Generate submission preview and confirmation token."""
        print("[*] Executing PH-MCP-07 (Step 1): Generating submission preview...")
        result: Dict[str, Any] = {
            "workstream": "PH-MCP-07-PREVIEW",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "confirmation_token": None,
            "preview": None,
            "status": "PENDING",
        }

        if self.dry_run:
            result["preview"] = {
                "name": PRODUCT_NAME,
                "tagline": PRODUCT_TAGLINE,
                "url": PRODUCT_URL,
                "pricingType": PRODUCT_PRICING_TYPE,
                "openSource": PRODUCT_OPEN_SOURCE,
            }
            result["status"] = "SIMULATED_NEEDS_OAUTH_AND_CONFIRMATION"
            return result

        if not self.draft_id:
            result["status"] = "BLOCKED_NO_DRAFT"
            return result

        sub_resp = self.client.call_tool(
            "submit_launch",
            {
                "launch_id": self.draft_id,
                "idempotency_key": f"submit-preview-{self.draft_id}",
                "preview": True,
            },
        )
        err = _extract_mcp_error(sub_resp)
        if err:
            result["error"] = err
            result["status"] = "PREVIEW_FAILED"
            return result

        data = sub_resp.get("result", {})
        result["confirmation_token"] = data.get("confirmation_token")
        result["preview"] = data.get("preview")
        result["status"] = "NEEDS_USER_CONFIRMATION"
        return result

    def ph_mcp_07_publication_execute(self, confirmation_token: str) -> Dict[str, Any]:
        """PH-MCP-07 (Step 2): Execute publication ONLY after explicit user confirmation."""
        if not confirmation_token or not confirmation_token.strip():
            raise ValueError("Explicit confirmation_token from preview is required to publish.")
        result: Dict[str, Any] = {
            "workstream": "PH-MCP-07-EXECUTE",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "status": "PENDING",
        }

        if self.dry_run:
            result["status"] = "SIMULATED_NOT_PUBLISHED"
            return result

        final_resp = self.client.call_tool(
            "submit_launch",
            {
                "launch_id": self.draft_id,
                "idempotency_key": f"submit-final-{self.draft_id}",
                "confirmation_token": confirmation_token,
            },
        )
        err = _extract_mcp_error(final_resp)
        if err:
            result["error"] = err
            result["status"] = "SUBMISSION_FAILED"
            return result

        self.report.publication_confirmed = True
        result["status"] = "PUBLISHED"
        result["launch"] = final_resp.get("result", {}).get("launch")
        return result

    def ph_mcp_08_launch_day_monitoring(self, launch_date: Optional[str] = None) -> Dict[str, Any]:
        """PH-MCP-08: Poll daily leaderboard and product profile snapshot."""
        if self.dry_run:
            return {"workstream": "PH-MCP-08", "mode": "DRY_RUN", "status": "PREPARED"}
        lb_args: Dict[str, Any] = {"limit": 10}
        if launch_date:
            lb_args["date"] = launch_date
        lb = self.client.call_tool("get_product_leaderboard", lb_args)
        profile = self.client.call_tool("get_product_profile", {"product_name": PRODUCT_NAME})
        return {
            "workstream": "PH-MCP-08",
            "mode": "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "leaderboard_ok": _extract_mcp_error(lb) is None,
            "profile_ok": _extract_mcp_error(profile) is None,
            "status": "MONITORED",
        }

    def ph_mcp_09_community_feedback(self, target_id: Optional[str] = None) -> Dict[str, Any]:
        """PH-MCP-09: Retrieve comments for manual human review and triage (never auto-reply)."""
        if self.dry_run:
            return {"workstream": "PH-MCP-09", "mode": "DRY_RUN", "status": "PREPARED_MANUAL_REPLY_ONLY"}
        comments = self.client.call_tool("list_comments", {"launch_id": target_id or self.draft_id})
        err = _extract_mcp_error(comments)
        return {
            "workstream": "PH-MCP-09",
            "mode": "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "comments_count": len(comments.get("result", {}).get("comments", [])) if not err else 0,
            "error": err,
            "status": "COLLECTED" if not err else "ERROR",
        }

    def ph_mcp_10_post_launch_analytics(self) -> Dict[str, Any]:
        """PH-MCP-10: Assemble post-launch metrics summary template."""
        return {
            "workstream": "PH-MCP-10",
            "mode": "DRY_RUN" if self.dry_run else "LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "acceptance_summary": asdict(self.report),
            "status": "PREPARED",
        }

    def run_full_preparation_pipeline(self) -> Dict[str, Any]:
        """Execute workstreams PH-MCP-01 through PH-MCP-07 preview sequentially."""
        res_01 = self.ph_mcp_01_account_and_launch_readiness()
        res_02 = self.ph_mcp_02_product_listing_creation()
        res_03 = self.ph_mcp_03_listing_content()
        res_04 = self.ph_mcp_04_media_and_launch_assets()
        res_05 = self.ph_mcp_05_makers_and_launch_metadata()
        res_06 = self.ph_mcp_06_draft_validation_and_scheduling()
        res_07_preview = self.ph_mcp_07_publication_preview()

        return {
            "PH-MCP-01": res_01,
            "PH-MCP-02": res_02,
            "PH-MCP-03": res_03,
            "PH-MCP-04": res_04,
            "PH-MCP-05": res_05,
            "PH-MCP-06": res_06,
            "PH-MCP-07-PREVIEW": res_07_preview,
            "all_prelaunch_passed": self.report.all_prelaunch_passed(),
        }

    def _write_account_readiness_report(self, data: Dict[str, Any]) -> None:
        report_path = AUDIT_MCP_DIR / "account-readiness-report.md"
        mode_banner = (
            "> **Note:** Generated in `DRY_RUN` simulation mode. No live OAuth call succeeded."
            if data.get("mode") == "DRY_RUN"
            else "> Live Product Hunt MCP account inspection output."
        )
        content = [
            "# AEGIS-DocIntel — Product Hunt MCP Account Readiness Report",
            f"**Execution Date:** {data['timestamp']}  ",
            f"**Mode:** `{data.get('mode', 'UNKNOWN')}`  ",
            f"**Status:** `{data['status']}`  ",
            "",
            mode_banner,
            "",
            "## 1. Account Identity & Permissions",
            f"- **Target Maker Username:** `{self.maker_username}`",
            f"- **Account Verified (Live OAuth):** `{self.report.account_verified}`",
            f"- **Product URL:** `{PRODUCT_URL}`",
            f"- **Dual-License Disclosure (`openSource` flag):** `{PRODUCT_OPEN_SOURCE}` (`aegis-docprep` is Apache-2.0; full platform is Evaluation & Research License)",
            "",
            "## 2. MCP Tool Connectivity",
            f"- Server: `{MCP_ENDPOINT}`",
            "- Transport: Streamable HTTP",
            "- Authenticated endpoints (`get_my_account`, `start_launch`, `prepare_launch_asset`, `submit_launch`): Require OAuth 2.0 Bearer token",
        ]
        if data.get("error"):
            content.append(f"- Last error: `{data['error']}`")
        report_path.write_text("\n".join(content) + "\n", encoding="utf-8")

    def _write_pre_launch_validation_report(self, data: Dict[str, Any]) -> None:
        report_path = AUDIT_MCP_DIR / "pre-launch-validation-report.md"
        c = self.report
        verdict = (
            "READY FOR MAKER SUBMISSION PREVIEW"
            if data["launch_ready"]
            else f"BLOCKED ({data['status']})"
        )
        content = [
            "# AEGIS-DocIntel — Product Hunt Pre-Launch Validation Report",
            f"**Evaluation Date:** {data['timestamp']}  ",
            f"**Mode:** `{data.get('mode', 'UNKNOWN')}`  ",
            f"**Overall Verdict:** **{verdict}**  ",
            "",
            "## 12 Acceptance Criteria (PH-AC-01 through PH-AC-12)",
            "",
            f"- [{'x' if c.account_verified else ' '}] **PH-AC-01**: Account access verified (live OAuth required)",
            f"- [{'x' if c.draft_created else ' '}] **PH-AC-02**: Product listing draft created remotely",
            f"- [{'x' if c.description_verified else ' '}] **PH-AC-03**: Product description verified ({len(PRODUCT_DESCRIPTION)} chars <= 500 limit)",
            f"- [{'x' if c.logo_gallery_uploaded else ' '}] **PH-AC-04**: Logo (512x512 PNG) and gallery (5 PNG slides, 1270x760) uploaded to Product Hunt CDN",
            f"- [{'x' if c.makers_associated else ' '}] **PH-AC-05**: Makers associated on remote draft",
            f"- [{'x' if c.links_verified else ' '}] **PH-AC-06**: Website and product links validated (`{PRODUCT_URL}`)",
            f"- [{'x' if c.pricing_verified else ' '}] **PH-AC-07**: Pricing (`{PRODUCT_PRICING_TYPE}`) & license (`openSource={PRODUCT_OPEN_SOURCE}`) validated",
            f"- [{'x' if c.core_workflow_verified else ' '}] **PH-AC-08**: Core document workflow signoff present (Phase A)",
            f"- [{'x' if c.security_privacy_verified else ' '}] **PH-AC-09**: Security and privacy signoff present (Phase B)",
            f"- [{'x' if c.beta_validation_completed else ' '}] **PH-AC-10**: External beta pilot concluded (see `launch/KNOWN_LIMITATIONS.md`)",
            f"- [{'x' if c.final_listing_approved else ' '}] **PH-AC-11**: Listing copy & visual assets signoffs present (Phase C & D)",
            f"- [{'x' if c.publication_confirmed else ' '}] **PH-AC-12**: Publication confirmed (Two-step Maker approval gate)",
        ]
        report_path.write_text("\n".join(content) + "\n", encoding="utf-8")


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv or "--simulate" in sys.argv
    print(f"[*] Starting AEGIS-DocIntel Product Hunt MCP Launch Orchestrator (Dry-Run: {dry})...")
    orchestrator = LaunchOrchestrator(dry_run=dry)
    results = orchestrator.run_full_preparation_pipeline()
    print("\n[+] Preparation Pipeline Run Complete:")
    print(json.dumps({k: v.get("status") for k, v in results.items() if isinstance(v, dict)}, indent=2))
    print(f"[+] All Prelaunch Criteria Passed: {results['all_prelaunch_passed']}")
