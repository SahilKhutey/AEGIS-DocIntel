# AEGIS-DocIntel Release Verification Report

**Release Version:** 1.0.0-beta.1  
**Platform:** Windows x64  
**Installer Format:** `pe32plus-self-extracting`  
**Commit SHA:** `d0fc3fe0ee928faa61c8af1aae0d0f087de60c39`  
**Build ID:** `build-windows-x64-20261230031307-172408d5`  
**Build Date:** 2026-12-30T03:13:07.230809+00:00  
**Frontend Bundled:** `False`  

## Artifact Verification Summary
- **Windows Setup Installer:** `AEGIS-DocIntel-Setup.exe` (66,048 bytes, SHA-256: `d80169419b9a8837fed3758be112e13d627818874dcac95eabd8c708456331b3`)
- **Portable Zip Archive:** `AEGIS-DocIntel-Portable.zip` (34,244 bytes, SHA-256: `f83eb3ec7b87b5dfed00d3d75d72110d70c57bdeb9b5a193361fc8467bc43438`)
- **Release Manifest:** `release-manifest.json` (SHA-256: `756fcae9156a3264b70df0266b253bdbdc0eb88fdcdae6f1c9a79ba36d869b47`)
- **CycloneDX SBOM:** `release/sbom/client.cdx.json` (562 components from `web/package-lock.json`)
- **Cryptographic Signature:** Ed25519 signature under key `aegis-release-ed25519-2026-01` (`verified_with_public_key=True`).
- **Zero-Leak Boundary Audit:** 32 files (72,079 bytes) scanned with 0 violations.
