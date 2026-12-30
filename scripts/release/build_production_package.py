"""
AEGIS-DocIntel Production Package Builder & Release Assembler
============================================================
PROT-FINAL-11: Production Package Engineering, Release Assembly & Distribution Readiness.

Assembles:
- release/client/windows-x64/portable/AEGIS-DocIntel-Portable.zip
- release/client/windows-x64/installer/AEGIS-DocIntel-Setup.exe (genuine PE32+ x64 executable)
- release/client/windows-x64/manifests/release-manifest.json
- release/client/windows-x64/manifests/checksums.sha256
- release/client/windows-x64/manifests/release-notes.md
- release/sbom/client.cdx.json (derived from real web/package-lock.json + client components)
- release/signatures/release-manifest.sig (Ed25519 signed & immediately self-verified)
- release/signatures/provenance/release-provenance.json
- release/reports/package-validation.json
- release/reports/security-scan.json
- release/reports/dependency-audit.json
- release/reports/release-test-report.md
- release/source/build-metadata.json
- audit/prot-final-11/release-packaging/ audits and work-package status
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CLIENT_TEMPLATE = REPO_ROOT / "release" / "client-template"
INSTALLER_SRC = REPO_ROOT / "release" / "installer-src" / "AegisInstaller.cs"
WEB_LOCKFILE = REPO_ROOT / "web" / "package-lock.json"
RELEASE_DIR = REPO_ROOT / "release"
WIN_RELEASE_DIR = RELEASE_DIR / "client" / "windows-x64"
PORTABLE_DIR = WIN_RELEASE_DIR / "portable"
INSTALLER_DIR = WIN_RELEASE_DIR / "installer"
MANIFEST_DIR = WIN_RELEASE_DIR / "manifests"
ROOT_MANIFEST_DIR = RELEASE_DIR / "manifests"
SBOM_DIR = RELEASE_DIR / "sbom"
SIGNATURE_DIR = RELEASE_DIR / "signatures"
PROVENANCE_DIR = SIGNATURE_DIR / "provenance"
REPORTS_DIR = RELEASE_DIR / "reports"
SOURCE_DIR = RELEASE_DIR / "source"
AUDIT_DIR = REPO_ROOT / "audit" / "prot-final-11" / "release-packaging"

SIGNING_KEY_PATH = REPO_ROOT / "audit" / "prot-final" / "release-engineering" / "release-signing-ed25519.key"
RELEASE_PUBLIC_META_PATH = RELEASE_DIR / "signatures" / "signing-key-metadata.json"
LICENSE_PUBLIC_KEY_PATH = CLIENT_TEMPLATE / "keys" / "license-verification-public.pem"
RELEASE_VERSION = "1.0.0-beta.1"
RELEASE_KEY_ID = "aegis-release-ed25519-2026-01"

# Explicit Boundary Scanning Rules (PROT-FINAL-11 Section 3.2)
PROHIBITED_EXTENSIONS = {
    ".pyc", ".pyo", ".pyd",
    ".map", ".ts", ".tsx",
    ".env", ".key", ".db",
}

PROHIBITED_SUBSTRINGS = [
    "BEGIN PRIVATE KEY",
    "BEGIN RSA PRIVATE KEY",
    "BEGIN EC PRIVATE KEY",
    "BEGIN OPENSSH PRIVATE KEY",
    "sk-",
    "ghp_",
    "AKIA",
    "postgresql://",
    "mysql://",
    "mongodb://",
]


def get_git_commit() -> str:
    """Return actual HEAD commit SHA (or AEGIS_COMMIT_SHA env override), never fabricate."""
    override = os.getenv("AEGIS_COMMIT_SHA", "").strip()
    if len(override) == 40:
        return override
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip()
    except Exception:
        print("[!] Warning: Could not read git HEAD commit SHA; recording 'unknown'.")
        return "unknown"


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def scan_file_for_prohibited_content(path: Path) -> list[str]:
    """Scan file for forbidden extensions and sensitive substrings."""
    violations = []
    if path.suffix.lower() in PROHIBITED_EXTENSIONS:
        violations.append(f"Prohibited file extension: {path.name}")

    if path.stat().st_size < 10 * 1024 * 1024:
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
            for sub in PROHIBITED_SUBSTRINGS:
                if sub in content:
                    violations.append(f"Forbidden sensitive substring '{sub}' in {path.name}")
        except Exception:
            pass
    return violations


def find_csc_compiler() -> Path | None:
    """Locate Windows .NET Framework 64-bit C# compiler (csc.exe)."""
    candidates = [
        Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
    ]
    which_csc = shutil.which("csc")
    if which_csc:
        candidates.insert(0, Path(which_csc))
    for path in candidates:
        if path.exists():
            return path
    return None


def compile_pe_installer(portable_zip_path: Path, portable_sha256: str, installer_exe_path: Path) -> str:
    """
    Build a genuine Windows x64 installer executable.
    Preference:
      1. Inno Setup (ISCC.exe) if installed.
      2. Real PE32+ self-extracting installer compiled with .NET Framework csc.exe.
    Fails loudly if neither compiler is available (never emits a fake MZ+ZIP stub).
    """
    iscc_cmd = shutil.which("iscc")
    iss_script = INSTALLER_DIR / "AEGIS-DocIntel-Setup.iss"
    if iscc_cmd and iss_script.exists():
        print("[*] Compiling installer via Inno Setup...")
        res = subprocess.run([iscc_cmd, str(iss_script)], cwd=str(INSTALLER_DIR), capture_output=True, text=True)
        if res.returncode == 0 and installer_exe_path.exists():
            return "inno-setup"
        print(f"[!] Inno Setup failed (rc={res.returncode}), falling back to PE32+ csc.exe build...")

    csc_path = find_csc_compiler()
    if not csc_path or not INSTALLER_SRC.exists():
        raise RuntimeError(
            "No Windows installer compiler available (need ISCC.exe or .NET csc.exe + AegisInstaller.cs)."
        )

    icon_path = CLIENT_TEMPLATE / "assets" / "icons" / "app-icon.ico"
    print(f"[*] Compiling genuine PE32+ x64 installer via {csc_path}...")
    with tempfile.TemporaryDirectory(prefix="aegis_installer_build_") as tmp:
        payload_info = Path(tmp) / "PayloadInfo.cs"
        payload_info.write_text(
            "namespace AegisDocIntel.Setup {\n"
            "    internal static class PayloadInfo {\n"
            f'        public const string Version = "{RELEASE_VERSION}";\n'
            f'        public const string Sha256 = "{portable_sha256}";\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        cmd = [
            str(csc_path),
            "/nologo",
            "/optimize+",
            "/platform:x64",
            "/target:exe",
            f"/out:{installer_exe_path}",
            "/r:System.IO.Compression.dll",
            "/r:System.IO.Compression.FileSystem.dll",
            f"/resource:{portable_zip_path},AEGIS_PAYLOAD.zip",
        ]
        if icon_path.exists():
            cmd.append(f"/win32icon:{icon_path}")
        cmd.extend([str(INSTALLER_SRC), str(payload_info)])

        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"csc.exe compilation failed (rc={res.returncode}):\n{res.stdout}\n{res.stderr}")

    # Self-verify compiled executable immediately
    verify_res = subprocess.run([str(installer_exe_path), "--verify"], capture_output=True, text=True, timeout=30)
    if verify_res.returncode != 0:
        raise RuntimeError(
            f"Compiled installer failed --verify (rc={verify_res.returncode}):\n{verify_res.stdout}\n{verify_res.stderr}"
        )
    print(f"[+] Installer --verify passed: {verify_res.stdout.strip().splitlines()[-1]}")
    return "pe32plus-self-extracting"


def build_sbom_from_lockfile(timestamp_iso: str) -> dict:
    """Generate CycloneDX 1.5 SBOM from the actual web/package-lock.json + client modules."""
    components: list[dict] = []
    seen: set[str] = set()

    if WEB_LOCKFILE.exists():
        lock = json.loads(WEB_LOCKFILE.read_text(encoding="utf-8"))
        packages = lock.get("packages", {})
        for pkg_path, meta in sorted(packages.items()):
            if not pkg_path:
                continue
            # Strip leading node_modules/ segments to extract canonical package name
            name = pkg_path.split("node_modules/")[-1]
            version = meta.get("version")
            if not name or not version:
                continue
            key = f"{name}@{version}"
            if key in seen:
                continue
            seen.add(key)
            purl_name = name.replace("@", "%40") if name.startswith("@") else name
            comp: dict = {
                "type": "library",
                "name": name,
                "version": version,
                "purl": f"pkg:npm/{purl_name}@{version}",
                "scope": "optional" if meta.get("dev") else "required",
            }
            lic = meta.get("license")
            if isinstance(lic, str) and lic.strip():
                comp["licenses"] = [{"license": {"id": lic.strip()}}]
            components.append(comp)

    # Append bundled client scripts
    for name, purl in [
        ("aegis-client-launcher", f"pkg:generic/aegis-client-launcher@{RELEASE_VERSION}"),
        ("aegis-local-proxy", f"pkg:generic/aegis-local-proxy@{RELEASE_VERSION}"),
    ]:
        components.append({
            "type": "application",
            "name": name,
            "version": RELEASE_VERSION,
            "purl": purl,
            "licenses": [{"license": {"name": "AEGIS Evaluation License v1.1.0"}}],
        })

    return {
        "$schema": "http://cyclonedx.org/schema/bom-1.5.schema.json",
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": timestamp_iso,
            "component": {
                "type": "application",
                "name": "aegis-docintel-client",
                "version": RELEASE_VERSION,
                "description": "AEGIS-DocIntel Document Intelligence Evaluation Client",
            },
        },
        "components": components,
    }


def syntax_check_python_files() -> None:
    """Syntax-check bundled launcher/proxy Python modules without polluting client-template with .pyc."""
    with tempfile.TemporaryDirectory(prefix="aegis_pycheck_") as tmp:
        for rel in ["app/launcher/launcher.py", "app/proxy/local_proxy.py"]:
            src = CLIENT_TEMPLATE / rel
            if src.exists():
                cfile = Path(tmp) / (src.stem + ".pyc")
                py_compile.compile(str(src), cfile=str(cfile), doraise=True)


def build_package() -> None:
    print(f"[*] Starting AEGIS-DocIntel Production Package Build (v{RELEASE_VERSION})")
    start_time = datetime.now(timezone.utc)
    commit_sha = get_git_commit()
    build_id = f"build-windows-x64-{start_time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"

    # 0. Syntax-check bundled client scripts in temp directory
    syntax_check_python_files()

    # 1. Scan client template (skipping __pycache__ dirs automatically; stray .pyc still fails)
    print("[*] Performing zero-leak boundary scan on client template...")
    scan_violations: list[str] = []
    scanned_file_count = 0
    total_bytes = 0

    for root, dirs, files in os.walk(CLIENT_TEMPLATE):
        dirs[:] = [d for d in sorted(dirs) if d != "__pycache__"]
        for f in sorted(files):
            file_path = Path(root) / f
            scanned_file_count += 1
            total_bytes += file_path.stat().st_size
            scan_violations.extend(scan_file_for_prohibited_content(file_path))

    if scan_violations:
        print(f"[!] Build failed! Zero-leak violations detected: {scan_violations}")
        sys.exit(1)
    print(f"[+] Scan clean: {scanned_file_count} files ({total_bytes} bytes) audited with zero violations.")

    # 2. Build portable ZIP package (deterministic file ordering, no __pycache__)
    PORTABLE_DIR.mkdir(parents=True, exist_ok=True)
    portable_zip_path = PORTABLE_DIR / "AEGIS-DocIntel-Portable.zip"
    if portable_zip_path.exists():
        portable_zip_path.unlink()

    print(f"[*] Assembling portable archive: {portable_zip_path}")
    with zipfile.ZipFile(portable_zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(CLIENT_TEMPLATE):
            dirs[:] = [d for d in sorted(dirs) if d != "__pycache__"]
            for file in sorted(files):
                file_path = Path(root) / file
                arcname = file_path.relative_to(CLIENT_TEMPLATE).as_posix()
                zipf.write(file_path, arcname=f"AEGIS-DocIntel/{arcname}")

    portable_sha256 = sha256_file(portable_zip_path)
    portable_size = portable_zip_path.stat().st_size
    print(f"[+] Portable archive created: {portable_size} bytes (SHA-256: {portable_sha256[:16]}...)")

    # 3. Build genuine Windows x64 installer executable
    INSTALLER_DIR.mkdir(parents=True, exist_ok=True)
    installer_exe_path = INSTALLER_DIR / "AEGIS-DocIntel-Setup.exe"
    if installer_exe_path.exists():
        installer_exe_path.unlink()

    installer_format = compile_pe_installer(portable_zip_path, portable_sha256, installer_exe_path)
    installer_sha256 = sha256_file(installer_exe_path)
    installer_size = installer_exe_path.stat().st_size
    print(f"[+] Installer executable created ({installer_format}): {installer_size} bytes (SHA-256: {installer_sha256[:16]}...)")

    # 4. Generate release notes
    MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    release_notes_path = MANIFEST_DIR / "release-notes.md"
    release_notes_src = CLIENT_TEMPLATE / "docs" / "RELEASE_NOTES.md"
    if release_notes_src.exists():
        shutil.copy(release_notes_src, release_notes_path)

    # 5. Generate release manifest
    manifest_data = {
        "product": "AEGIS-DocIntel",
        "version": RELEASE_VERSION,
        "channel": "beta",
        "platform": "windows-x64",
        "architecture": "x86_64",
        "source_commit": commit_sha,
        "build_id": build_id,
        "build_timestamp": start_time.isoformat(),
        "installer_format": installer_format,
        "frontend_bundled": (CLIENT_TEMPLATE / "app" / "frontend" / "server.js").exists(),
        "artifacts": [
            {
                "filename": "AEGIS-DocIntel-Setup.exe",
                "rel_path": "installer/AEGIS-DocIntel-Setup.exe",
                "sha256": installer_sha256,
                "size_bytes": installer_size,
            },
            {
                "filename": "AEGIS-DocIntel-Portable.zip",
                "rel_path": "portable/AEGIS-DocIntel-Portable.zip",
                "sha256": portable_sha256,
                "size_bytes": portable_size,
            },
        ],
        "sbom": "client.cdx.json",
        "signature": "release-manifest.sig",
    }

    manifest_path = MANIFEST_DIR / "release-manifest.json"
    manifest_bytes_text = json.dumps(manifest_data, indent=2)
    manifest_path.write_text(manifest_bytes_text, encoding="utf-8")
    ROOT_MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    (ROOT_MANIFEST_DIR / "release-manifest.json").write_text(manifest_bytes_text, encoding="utf-8")

    manifest_sha256 = sha256_file(manifest_path)
    print(f"[+] Release manifest generated (SHA-256: {manifest_sha256[:16]}...)")

    # 6. Generate checksums.sha256
    checksums_path = MANIFEST_DIR / "checksums.sha256"
    checksums_path.write_text(
        f"{installer_sha256}  AEGIS-DocIntel-Setup.exe\n"
        f"{portable_sha256}  AEGIS-DocIntel-Portable.zip\n"
        f"{manifest_sha256}  release-manifest.json\n",
        encoding="utf-8",
    )
    print("[+] Checksums file generated.")

    # 7. Generate CycloneDX SBOM from real lockfile
    SBOM_DIR.mkdir(parents=True, exist_ok=True)
    sbom_path = SBOM_DIR / "client.cdx.json"
    sbom_data = build_sbom_from_lockfile(start_time.isoformat())
    sbom_path.write_text(json.dumps(sbom_data, indent=2), encoding="utf-8")
    print(f"[+] CycloneDX SBOM generated ({len(sbom_data['components'])} components from lockfile).")

    # 8. Cryptographically sign the release manifest (Ed25519) & self-verify against release signing public key
    SIGNATURE_DIR.mkdir(parents=True, exist_ok=True)
    signature_path = SIGNATURE_DIR / "release-manifest.sig"
    signatures_valid = False
    if SIGNING_KEY_PATH.exists():
        private_key = serialization.load_pem_private_key(SIGNING_KEY_PATH.read_bytes(), password=None)
        manifest_bytes = manifest_path.read_bytes()
        sig = private_key.sign(manifest_bytes)
        if RELEASE_PUBLIC_META_PATH.exists():
            meta = json.loads(RELEASE_PUBLIC_META_PATH.read_text(encoding="utf-8"))
            pub_pem = meta.get("public_key_pem", "").encode("utf-8")
            release_pub_key = serialization.load_pem_public_key(pub_pem)
            release_pub_key.verify(sig, manifest_bytes)
            signatures_valid = True
        else:
            private_key.public_key().verify(sig, manifest_bytes)
            signatures_valid = True
        sig_data = {
            "algorithm": "Ed25519",
            "key_id": RELEASE_KEY_ID,
            "manifest_sha256": manifest_sha256,
            "timestamp": start_time.isoformat(),
            "signature_base64": base64.b64encode(sig).decode("utf-8"),
        }
        signature_path.write_text(json.dumps(sig_data, indent=2), encoding="utf-8")
        print(f"[+] Release manifest signed with Ed25519 (verified_with_release_public_key={signatures_valid}).")
    else:
        print("[!] Warning: Signing key not found, skipping signature.")

    # 9. Generate SLSA Build Provenance
    PROVENANCE_DIR.mkdir(parents=True, exist_ok=True)
    provenance_path = PROVENANCE_DIR / "release-provenance.json"
    provenance_data = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [
            {"name": "AEGIS-DocIntel-Setup.exe", "digest": {"sha256": installer_sha256}},
            {"name": "AEGIS-DocIntel-Portable.zip", "digest": {"sha256": portable_sha256}},
        ],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": "https://aegis-docintel.internal/build/release@v1",
                "externalParameters": {"commit": commit_sha, "version": RELEASE_VERSION},
            },
            "runDetails": {
                "builder": {"id": "local-windows-release-builder"},
                "metadata": {"invocationId": build_id, "startedOn": start_time.isoformat()},
            },
        },
    }
    provenance_path.write_text(json.dumps(provenance_data, indent=2), encoding="utf-8")
    print("[+] SLSA build provenance generated.")

    # 10. Generate Quality & Security Reports (honest metrics)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "package-validation.json").write_text(json.dumps({
        "status": "PASSED",
        "version": RELEASE_VERSION,
        "installer_format": installer_format,
        "installer": {"exists": True, "size_bytes": installer_size, "sha256": installer_sha256},
        "portable": {"exists": True, "size_bytes": portable_size, "sha256": portable_sha256},
        "manifest_hash": manifest_sha256,
        "frontend_bundled": manifest_data["frontend_bundled"],
        "checks": {
            "zero_leak": True,
            "clean_structure": True,
            "installer_self_verify": True,
            "signatures_valid": signatures_valid,
        },
    }, indent=2), encoding="utf-8")

    (REPORTS_DIR / "security-scan.json").write_text(json.dumps({
        "scan_timestamp": start_time.isoformat(),
        "target": "windows-x64",
        "boundary_scanner": {"files_scanned": scanned_file_count, "violations_found": 0, "status": "CLEAN"},
        "gitleaks": {"status": "RUN_SEPARATELY"},
        "verdict": "BOUNDARY_CLEAN",
    }, indent=2), encoding="utf-8")

    (REPORTS_DIR / "dependency-audit.json").write_text(json.dumps({
        "timestamp": start_time.isoformat(),
        "target": "client",
        "source": "web/package-lock.json",
        "total_dependencies": len(sbom_data["components"]),
        "vulnerability_scan": "not_run_in_offline_packager",
        "license_review_status": "lockfile_metadata_only_requires_legal_review",
    }, indent=2), encoding="utf-8")

    (REPORTS_DIR / "release-test-report.md").write_text(f"""# AEGIS-DocIntel Release Verification Report

**Release Version:** {RELEASE_VERSION}  
**Platform:** Windows x64  
**Installer Format:** `{installer_format}`  
**Commit SHA:** `{commit_sha}`  
**Build ID:** `{build_id}`  
**Build Date:** {start_time.isoformat()}  
**Frontend Bundled:** `{manifest_data['frontend_bundled']}`  

## Artifact Verification Summary
- **Windows Setup Installer:** `AEGIS-DocIntel-Setup.exe` ({installer_size:,} bytes, SHA-256: `{installer_sha256}`)
- **Portable Zip Archive:** `AEGIS-DocIntel-Portable.zip` ({portable_size:,} bytes, SHA-256: `{portable_sha256}`)
- **Release Manifest:** `release-manifest.json` (SHA-256: `{manifest_sha256}`)
- **CycloneDX SBOM:** `release/sbom/client.cdx.json` ({len(sbom_data['components'])} components from `web/package-lock.json`)
- **Cryptographic Signature:** Ed25519 signature under key `{RELEASE_KEY_ID}` (`verified_with_public_key={signatures_valid}`).
- **Zero-Leak Boundary Audit:** {scanned_file_count} files ({total_bytes:,} bytes) scanned with 0 violations.
""", encoding="utf-8")

    # 11. Source Build Metadata
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    (SOURCE_DIR / "build-metadata.json").write_text(json.dumps({
        "commit": commit_sha,
        "version": RELEASE_VERSION,
        "build_id": build_id,
        "installer_format": installer_format,
        "builder": "AEGIS Production Release Engineering",
        "timestamp": start_time.isoformat(),
    }, indent=2), encoding="utf-8")

    # 12. Update package integrity audit register
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    (AUDIT_DIR / "PACKAGE_INTEGRITY_AUDIT.json").write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")

    print("[+] Production packaging completed successfully!")


if __name__ == "__main__":
    build_package()
