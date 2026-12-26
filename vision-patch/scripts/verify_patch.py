#!/usr/bin/env python3
"""Verify KCPS Bilingual Vision Patch integrity and repository privacy hygiene.

Uses Python standard library only (json, hashlib, pathlib, re, sys).
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Sensitive files that must never exist inside the repository
FORBIDDEN_FILENAMES = {
    "config.json",
    "cache.json",
    "default.json",
    "gameconstants.sqlite3",
}

FORBIDDEN_FILENAME_PATTERNS = [
    re.compile(r".*_state\.json$", re.IGNORECASE),
    re.compile(r"^backup_pre_.*", re.IGNORECASE),
    re.compile(r".*\.sqlite3?$", re.IGNORECASE),
]

# Privacy & local-path patterns (constructed without embedding personal literals)
PRIVACY_CONTENT_PATTERNS = [
    ("Windows user profile path", re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+", re.IGNORECASE)),
    ("Non-ASCII local drive path", re.compile(r"[A-Za-z]:[\\/]+[^\x00-\x7f]")),
    ("GitHub personal access token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("Inline DMM/API auth token", re.compile(r"""(?:api_token|dmm_token)\s*[:=]\s*["']?[A-Fa-f0-9]{16,}["']?""", re.IGNORECASE)),
]

TEXT_EXTENSIONS = {
    ".md",
    ".json",
    ".ps1",
    ".py",
    ".txt",
    ".yml",
    ".yaml",
    ".gitignore",
    "",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def parse_kcps_patterns_json(path: Path) -> tuple[list[dict], bool]:
    """Parse patterns.json supporting both strict JSON and KCPS native unquoted-key JSON."""
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    try:
        data = json.loads(text)
        return data, True
    except json.JSONDecodeError:
        fixed = re.sub(
            r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:",
            r'\1"\2":',
            text,
            flags=re.MULTILINE,
        )
        data = json.loads(fixed)
        return data, False


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    patch_dir = repo_root / "patch"
    manifest_path = patch_dir / "manifest.json"
    patterns_path = patch_dir / "data" / "patterns.json"
    simple_pages_path = patch_dir / "data" / "SimplePages.json"
    images_dir = patch_dir / "data" / "images"

    errors: list[str] = []

    # 1. Validate manifest.json
    if not manifest_path.is_file():
        print(f"[FAIL] Missing manifest: {manifest_path}")
        return 1

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[FAIL] Invalid JSON in patch/manifest.json: {exc}")
        return 1

    print(f"[INFO] Verifying {manifest.get('patch_name')} {manifest.get('version')}")

    # 2. Validate patch/data/patterns.json
    if not patterns_path.is_file():
        errors.append("Missing patch/data/patterns.json")
    else:
        pat_meta = manifest.get("patterns", {})
        actual_pat_bytes = patterns_path.stat().st_size
        actual_pat_sha = sha256_file(patterns_path)

        if actual_pat_bytes != pat_meta.get("bytes"):
            errors.append(
                f"patterns.json byte size mismatch: expected {pat_meta.get('bytes')}, got {actual_pat_bytes}"
            )
        if actual_pat_sha != str(pat_meta.get("sha256", "")).lower():
            errors.append(
                f"patterns.json SHA-256 mismatch: expected {pat_meta.get('sha256')}, got {actual_pat_sha}"
            )

        try:
            rules, is_strict = parse_kcps_patterns_json(patterns_path)
            if not isinstance(rules, list):
                errors.append("patterns.json root must be a JSON array")
            else:
                if len(rules) != pat_meta.get("total_rules"):
                    errors.append(
                        f"patterns.json rule count mismatch: expected {pat_meta.get('total_rules')}, got {len(rules)}"
                    )
                seen_names: set[str] = set()
                for idx, item in enumerate(rules):
                    if not isinstance(item, dict):
                        errors.append(f"patterns.json entry #{idx} is not an object")
                        continue
                    name = item.get("Name")
                    img_path = item.get("Path")
                    thresh = item.get("DifferenceThreshold")
                    if not isinstance(name, str) or not name.strip():
                        errors.append(f"patterns.json entry #{idx} missing valid Name")
                    elif name in seen_names:
                        errors.append(f"patterns.json duplicate rule Name: {name}")
                    else:
                        seen_names.add(name)
                    if not isinstance(img_path, str) or not img_path.lower().endswith(".png"):
                        errors.append(f"patterns.json entry {name!r} has invalid Path: {img_path!r}")
                    if not isinstance(thresh, (int, float)):
                        errors.append(
                            f"patterns.json entry {name!r} has invalid DifferenceThreshold: {thresh!r}"
                        )
                fmt_note = "strict JSON" if is_strict else "KCPS native unquoted-key JSON"
                print(f"[PASS] patterns.json valid ({len(rules)} rules, {fmt_note}, SHA-256 verified)")
        except Exception as exc:
            errors.append(f"Failed to parse patch/data/patterns.json: {exc}")

    # 2b. Validate patch/data/SimplePages.json (if declared in manifest)
    sp_meta = manifest.get("simple_pages")
    if sp_meta:
        if not simple_pages_path.is_file():
            errors.append("Missing patch/data/SimplePages.json")
        else:
            actual_sp_bytes = simple_pages_path.stat().st_size
            actual_sp_sha = sha256_file(simple_pages_path)
            if actual_sp_bytes != sp_meta.get("bytes"):
                errors.append(
                    f"SimplePages.json byte size mismatch: expected {sp_meta.get('bytes')}, got {actual_sp_bytes}"
                )
            if actual_sp_sha != str(sp_meta.get("sha256", "")).lower():
                errors.append(
                    f"SimplePages.json SHA-256 mismatch: expected {sp_meta.get('sha256')}, got {actual_sp_sha}"
                )
            try:
                pages, sp_strict = parse_kcps_patterns_json(simple_pages_path)
                if not isinstance(pages, list):
                    errors.append("SimplePages.json root must be a JSON array")
                elif len(pages) != sp_meta.get("total_pages"):
                    errors.append(
                        f"SimplePages.json page count mismatch: expected {sp_meta.get('total_pages')}, got {len(pages)}"
                    )
                else:
                    fmt_note = "strict JSON" if sp_strict else "KCPS native unquoted-key JSON"
                    print(f"[PASS] SimplePages.json valid ({len(pages)} pages, {fmt_note}, SHA-256 verified)")
            except Exception as exc:
                errors.append(f"Failed to parse patch/data/SimplePages.json: {exc}")

    # 3. Validate patch/data/images/* against manifest.json
    if not images_dir.is_dir():
        errors.append("Missing patch/data/images directory")
    else:
        img_meta = manifest.get("images", {})
        manifest_files = img_meta.get("files", [])
        expected_names: set[str] = set()
        total_bytes = 0

        for entry in manifest_files:
            fname = entry.get("file")
            if not isinstance(fname, str) or not fname.lower().endswith(".png"):
                errors.append(f"Invalid filename in manifest: {fname!r}")
                continue
            expected_names.add(fname)
            fpath = images_dir / fname
            if not fpath.is_file():
                errors.append(f"Missing image listed in manifest: {fname}")
                continue

            header = fpath.read_bytes()[:8]
            if header != PNG_SIGNATURE:
                errors.append(f"Invalid PNG signature: {fname}")

            fsize = fpath.stat().st_size
            total_bytes += fsize
            if fsize != entry.get("bytes"):
                errors.append(f"Byte size mismatch for {fname}: expected {entry.get('bytes')}, got {fsize}")

            fsha = sha256_file(fpath)
            if fsha != str(entry.get("sha256", "")).lower():
                errors.append(f"SHA-256 mismatch for {fname}: expected {entry.get('sha256')}, got {fsha}")

        actual_files = {p.name for p in images_dir.iterdir() if p.is_file()}
        actual_dirs = [p.name for p in images_dir.iterdir() if p.is_dir()]
        if actual_dirs:
            errors.append(f"Unexpected subdirectories in patch/data/images: {actual_dirs}")

        extra_files = sorted(actual_files - expected_names)
        if extra_files:
            errors.append(f"Unlisted extra files in patch/data/images: {extra_files}")

        if len(manifest_files) != img_meta.get("total_count"):
            errors.append(
                f"Manifest images.total_count mismatch: header={img_meta.get('total_count')}, len={len(manifest_files)}"
            )
        if total_bytes != img_meta.get("total_bytes"):
            errors.append(
                f"Manifest images.total_bytes mismatch: header={img_meta.get('total_bytes')}, actual={total_bytes}"
            )

        if not extra_files and len(actual_files) == len(expected_names):
            print(
                f"[PASS] images verified ({len(expected_names)} PNGs, {total_bytes} bytes, all SHA-256 & PNG headers valid)"
            )

    # 4. Full-repository privacy & local absolute path scan
    privacy_hits: list[str] = []
    scanned_text_files = 0
    for path in sorted(repo_root.rglob("*")):
        rel_parts = path.relative_to(repo_root).parts
        if ".git" in rel_parts or "__pycache__" in rel_parts:
            continue

        lower_name = path.name.lower()
        if lower_name in FORBIDDEN_FILENAMES:
            privacy_hits.append(f"Forbidden file present: {path.relative_to(repo_root)}")
        for pat in FORBIDDEN_FILENAME_PATTERNS:
            if pat.match(path.name):
                privacy_hits.append(f"Forbidden file/dir pattern: {path.relative_to(repo_root)}")

        if not path.is_file():
            continue
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            continue

        scanned_text_files += 1
        try:
            content = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            continue

        rel_str = path.relative_to(repo_root).as_posix()
        for lineno, line in enumerate(content.splitlines(), 1):
            for label, regex in PRIVACY_CONTENT_PATTERNS:
                if regex.search(line):
                    privacy_hits.append(f"{rel_str}:{lineno} matched [{label}]")

    if privacy_hits:
        for hit in privacy_hits:
            errors.append(f"Privacy/path check failed: {hit}")
    else:
        print(f"[PASS] Privacy & local-path scan clean ({scanned_text_files} text files scanned, 0 hits)")

    if errors:
        print(f"\n[FAIL] Verification failed with {len(errors)} error(s):")
        for err in errors:
            print(f"  - {err}")
        return 1

    print("\n[OK] All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
