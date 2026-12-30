"""
AEGIS-DocIntel — Product Hunt Visual Asset Renderer & Packager
==============================================================
Renders all vector SVGs (Logo, Gallery Slides, Social Cards, Architecture Banner)
into pixel-perfect, high-DPI PNGs matching official Product Hunt specifications.

Uses headless Chromium (Google Chrome or Microsoft Edge) so SVG linear gradients,
feDropShadow filters, rounded clipping, and modern system typography render
faithfully — avoiding PyMuPDF's dropped-gradient / missing-filter defects.

Outputs to:
- launch/product-hunt/distribution_assets/
- launch/product-hunt/distribution_assets/AEGIS-DocIntel-ProductHunt-Assets.zip
- launch/product-hunt/distribution_assets/INDEX.md
- Optional conversation artifact mirror directory (via AEGIS_ASSET_ARTIFACT_DIR env var)
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ASSETS_DIR = REPO_ROOT / "launch" / "product-hunt" / "assets"
DIST_DIR = REPO_ROOT / "launch" / "product-hunt" / "distribution_assets"

DEFAULT_ARTIFACT_DIR = os.getenv("AEGIS_ASSET_ARTIFACT_DIR")


@dataclass
class RenderTask:
    src_rel_path: str
    out_filename: str
    viewport_width: int
    viewport_height: int
    scale_factor: int
    transparent_bg: bool
    category: str
    description: str

    @property
    def target_width(self) -> int:
        return self.viewport_width * self.scale_factor

    @property
    def target_height(self) -> int:
        return self.viewport_height * self.scale_factor


TASKS: List[RenderTask] = [
    # 1. Product Logos & Icons (Product Hunt Thumbnail — exact 1:1)
    RenderTask(
        "logo/logo-512x512.svg",
        "logo-512x512.png",
        512,
        512,
        1,
        True,
        "Logo / Thumbnail",
        "Primary 512x512 square thumbnail icon for Product Hunt listing header.",
    ),
    RenderTask(
        "logo/logo-512x512.svg",
        "logo-1024x1024-retina.png",
        512,
        512,
        2,
        True,
        "Logo / Thumbnail (2x)",
        "High-density 1024x1024 retina icon for marketing and high-res displays.",
    ),
    RenderTask(
        "logo/logo.svg",
        "logo-icon-256x256.png",
        256,
        256,
        1,
        True,
        "Logo Icon",
        "Compact 256x256 square brand mark icon.",
    ),
    # 2. Product Gallery Slides (Product Hunt Media Gallery: exact 1270x760 px)
    RenderTask(
        "gallery/gallery-01-hero.svg",
        "gallery-01-hero.png",
        1270,
        760,
        1,
        False,
        "Gallery Slide 1",
        "Hero Slide: Core value proposition, layout-aware parsing, knapsack optimizer.",
    ),
    RenderTask(
        "gallery/gallery-02-workflow.svg",
        "gallery-02-workflow.png",
        1270,
        760,
        1,
        False,
        "Gallery Slide 2",
        "Workflow: 4-stage document intelligence pipeline (Spatial Ingest -> Structured Output).",
    ),
    RenderTask(
        "gallery/gallery-03-retrieval.svg",
        "gallery-03-retrieval.png",
        1270,
        760,
        1,
        False,
        "Gallery Slide 3",
        "Citations: Verifiable coordinate bounding boxes and grounding metadata ledger.",
    ),
    RenderTask(
        "gallery/gallery-04-structured-output.svg",
        "gallery-04-structured-output.png",
        1270,
        760,
        1,
        False,
        "Gallery Slide 4",
        "Structured Output: Schema validation and cross-document diff matrix.",
    ),
    RenderTask(
        "gallery/gallery-05-trust-security.svg",
        "gallery-05-trust-security.png",
        1270,
        760,
        1,
        False,
        "Gallery Slide 5",
        "Trust & Security: Two-tier boundary, Ed25519 licensing, cascading erasure.",
    ),
    # 3. Retina 2x Gallery Slides (exact 2540x1520 px)
    RenderTask(
        "gallery/gallery-01-hero.svg",
        "gallery-01-hero-2x.png",
        1270,
        760,
        2,
        False,
        "Gallery Slide 1 (2x)",
        "Ultra-crisp 2x retina version of Slide 1.",
    ),
    RenderTask(
        "gallery/gallery-04-structured-output.svg",
        "gallery-04-structured-output-2x.png",
        1270,
        760,
        2,
        False,
        "Gallery Slide 4 (2x)",
        "Ultra-crisp 2x retina version of Slide 4.",
    ),
    # 4. Social & Banner Graphics (exact SVG natural aspect ratios — zero stretching)
    RenderTask(
        "social/og-image-1200x630.svg",
        "og-image-1200x630.png",
        1200,
        630,
        1,
        False,
        "Social Card (OG)",
        "OpenGraph card (1200x630) for LinkedIn and social link previews.",
    ),
    RenderTask(
        "social/twitter-card-1200x630.svg",
        "twitter-card-1200x630.png",
        1200,
        630,
        1,
        False,
        "Social Card (Twitter/X)",
        "Twitter/X summary card (1200x630).",
    ),
    RenderTask(
        "graphics/website-launch-banner.svg",
        "website-launch-banner.png",
        1200,
        400,
        1,
        False,
        "Marketing Banner",
        "Website evaluation beta banner (natural 1200x400 ratio).",
    ),
    RenderTask(
        "graphics/architecture-workflow.svg",
        "architecture-workflow.png",
        1270,
        760,
        1,
        False,
        "Architecture",
        "System architecture and isolated client/gateway topology (natural 1270x760 ratio).",
    ),
]


def find_chromium_binary() -> Optional[str]:
    """Locate Google Chrome or Microsoft Edge for headless SVG rendering."""
    candidates = [
        shutil.which("google-chrome"),
        shutil.which("chrome"),
        shutil.which("chromium"),
        shutil.which("msedge"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def render_svg_via_chromium(
    browser_exe: str,
    src_svg: Path,
    out_png: Path,
    viewport_w: int,
    viewport_h: int,
    scale_factor: int,
    transparent_bg: bool,
    tmp_dir: Path,
) -> int:
    """Render an SVG file via headless Chromium with full gradient/filter support."""
    svg_content = src_svg.read_text(encoding="utf-8")
    bg_css = "transparent" if transparent_bg else "#0b0f19"
    html = (
        "<!DOCTYPE html>\n"
        "<html><head><meta charset='utf-8'><style>"
        f"html, body {{ margin: 0; padding: 0; width: {viewport_w}px; height: {viewport_h}px; "
        f"overflow: hidden; background: {bg_css}; }}"
        f"svg {{ display: block; width: {viewport_w}px; height: {viewport_h}px; }}"
        "</style></head><body>"
        f"{svg_content}"
        "</body></html>"
    )
    html_file = tmp_dir / f"{out_png.stem}.html"
    html_file.write_text(html, encoding="utf-8")

    # Headless Chromium outputs exact viewport size when given --window-size=W,H.
    # For safety against window chrome padding on older builds, verify image dimensions
    # and re-crop only if strictly larger (never distort/stretch).
    cmd = [
        browser_exe,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-sync",
        "--mute-audio",
        "--hide-scrollbars",
        f"--user-data-dir={tmp_dir / 'chrome-profile'}",
        f"--force-device-scale-factor={scale_factor}",
        f"--window-size={viewport_w},{viewport_h}",
        f"--screenshot={out_png}",
    ]
    if transparent_bg:
        cmd.append("--default-background-color=00000000")
    cmd.append(html_file.as_uri())

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not out_png.exists():
        raise RuntimeError(
            f"Headless render failed for {src_svg.name} (rc={proc.returncode}): {proc.stderr.strip()}"
        )

    expected_w = viewport_w * scale_factor
    expected_h = viewport_h * scale_factor
    with Image.open(out_png) as img:
        w, h = img.size
        if (w, h) != (expected_w, expected_h):
            if w >= expected_w and h >= expected_h:
                cropped = img.crop((0, 0, expected_w, expected_h))
                cropped.save(out_png, format="PNG", optimize=True)
            else:
                raise RuntimeError(
                    f"Rendered size {w}x{h} smaller than expected {expected_w}x{expected_h} for {out_png.name}"
                )

    return out_png.stat().st_size


def compute_sha256(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    print("[*] Starting AEGIS-DocIntel Product Hunt Asset Generator...")
    browser_exe = find_chromium_binary()
    if not browser_exe:
        print("[!] Error: No Chromium browser (Chrome/Edge) found for faithful SVG rendering.", file=sys.stderr)
        return 1
    print(f"[*] Using Chromium renderer: {browser_exe}")

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    artifact_dir = Path(DEFAULT_ARTIFACT_DIR) if DEFAULT_ARTIFACT_DIR else None
    if artifact_dir:
        artifact_dir.mkdir(parents=True, exist_ok=True)

    rendered_assets = []
    with tempfile.TemporaryDirectory(prefix="aegis_asset_render_") as tmp:
        tmp_dir = Path(tmp)
        for task in TASKS:
            src = ASSETS_DIR / task.src_rel_path
            if not src.exists():
                print(f"  [!] Missing source SVG: {src}", file=sys.stderr)
                return 1

            out_dist = DIST_DIR / task.out_filename
            bytes_size = render_svg_via_chromium(
                browser_exe=browser_exe,
                src_svg=src,
                out_png=out_dist,
                viewport_w=task.viewport_width,
                viewport_h=task.viewport_height,
                scale_factor=task.scale_factor,
                transparent_bg=task.transparent_bg,
                tmp_dir=tmp_dir,
            )

            with Image.open(out_dist) as img:
                actual_w, actual_h = img.size

            if artifact_dir:
                shutil.copy2(out_dist, artifact_dir / task.out_filename)

            sha = compute_sha256(out_dist)
            rendered_assets.append({
                "task": task,
                "filename": task.out_filename,
                "width": actual_w,
                "height": actual_h,
                "size": bytes_size,
                "sha256": sha,
                "dist_path": out_dist,
            })
            print(f"  [+] Rendered {task.out_filename} ({actual_w}x{actual_h}) -> {bytes_size:,} bytes (sha256:{sha[:12]}...)")

    # Package all rendered PNGs into a zip bundle
    zip_path = DIST_DIR / "AEGIS-DocIntel-ProductHunt-Assets.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in rendered_assets:
            zf.write(item["dist_path"], arcname=item["filename"])
    zip_sha = compute_sha256(zip_path)
    if artifact_dir:
        shutil.copy2(zip_path, artifact_dir / zip_path.name)
    print(f"[+] Packaged {len(rendered_assets)} assets into {zip_path.name} ({zip_path.stat().st_size:,} bytes)")

    # Generate Markdown Catalog with verified full SHA-256 digests
    catalog_path = DIST_DIR / "INDEX.md"
    lines = [
        "# AEGIS-DocIntel — Product Hunt Verified Asset Catalog",
        "",
        "High-resolution PNG images rendered via headless Chromium with full SVG gradient,",
        "filter, and typography fidelity. Every asset preserves its exact natural aspect ratio",
        "and satisfies Product Hunt upload constraints (<10 MB).",
        "",
        f"**Download Complete ZIP:** [`{zip_path.name}`]({zip_path.as_uri()}) "
        f"({zip_path.stat().st_size:,} bytes · SHA-256: `{zip_sha}`)",
        "",
        "---",
        "",
        "## Asset Inventory & Direct Upload Links",
        "",
        "| Asset Name | Category | Resolution | File Size | SHA-256 | Direct File Link |",
        "| :--- | :--- | :---: | :---: | :--- | :--- |",
    ]

    for item in rendered_assets:
        t = item["task"]
        name = item["filename"]
        res = f"{item['width']}x{item['height']}"
        sz = f"{item['size']:,} B"
        link = f"[{name}]({item['dist_path'].as_uri()})"
        lines.append(f"| **{name}** | {t.category} | `{res}` | {sz} | `{item['sha256']}` | {link} |")

    lines.extend([
        "",
        "---",
        "",
        "## Product Hunt Form Field Guide",
        "",
        "### 1. Product Thumbnail / Logo",
        f"- **Upload File:** [`logo-512x512.png`]({(DIST_DIR / 'logo-512x512.png').as_uri()})",
        "- **Format:** 512x512 px PNG with transparent corners and rounded shield icon.",
        "",
        "### 2. Product Gallery (Minimum 3, Recommended 5)",
        f"1. **Slide 1 (Hero):** [`gallery-01-hero.png`]({(DIST_DIR / 'gallery-01-hero.png').as_uri()})",
        f"2. **Slide 2 (Workflow):** [`gallery-02-workflow.png`]({(DIST_DIR / 'gallery-02-workflow.png').as_uri()})",
        f"3. **Slide 3 (Citations & Bounding Boxes):** [`gallery-03-retrieval.png`]({(DIST_DIR / 'gallery-03-retrieval.png').as_uri()})",
        f"4. **Slide 4 (Structured Output & Diff):** [`gallery-04-structured-output.png`]({(DIST_DIR / 'gallery-04-structured-output.png').as_uri()})",
        f"5. **Slide 5 (Trust & Security):** [`gallery-05-trust-security.png`]({(DIST_DIR / 'gallery-05-trust-security.png').as_uri()})",
        "",
        "### 3. Social Media & Website Graphics",
        f"- **OpenGraph Card:** [`og-image-1200x630.png`]({(DIST_DIR / 'og-image-1200x630.png').as_uri()}) (`1200x630`)",
        f"- **Twitter/X Card:** [`twitter-card-1200x630.png`]({(DIST_DIR / 'twitter-card-1200x630.png').as_uri()}) (`1200x630`)",
        f"- **Evaluation Banner:** [`website-launch-banner.png`]({(DIST_DIR / 'website-launch-banner.png').as_uri()}) (`1200x400`)",
        f"- **Architecture Diagram:** [`architecture-workflow.png`]({(DIST_DIR / 'architecture-workflow.png').as_uri()}) (`1270x760`)",
        "",
    ])

    catalog_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[+] Catalog written to {catalog_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
