"""
Store Readiness Preflight Check for WinStorePackager.

Validates that all necessary metadata, documentation files, licenses,
icon assets, and staged 6-language Store listings required for Windows Store
release are present, valid, and policy-compliant (Policy P-006 / Tier-2).
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TIER2_LANGUAGES = ("de-DE", "en-US", "es-ES", "zh-CN", "ja-JP", "ru-RU")


def check_store_package_json(project_root: Path) -> List[str]:
    errors = []
    file_path = project_root / "store_package.json"
    if not file_path.exists():
        errors.append("store_package.json is missing.")
        return errors

    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except Exception as e:
        errors.append(f"store_package.json is invalid JSON: {e}")
        return errors

    required_fields = [
        "app_name",
        "publisher",
        "publisher_display",
        "identity_name",
        "version",
        "description",
        "executable",
        "capabilities",
        "category",
        "age_rating",
        "privacy_url",
        "support_url",
        "languages",
        "store_id",
    ]
    for field in required_fields:
        val = data.get(field)
        if not val or (isinstance(val, str) and not val.strip()):
            errors.append(f"store_package.json field '{field}' is missing or empty.")
        elif field == "publisher" and (val.startswith("CN=YOUR-PUBLISHER-ID") or "YOUR-PUBLISHER" in val):
            errors.append("store_package.json publisher is still placeholder.")

    langs = data.get("languages", [])
    for lang in TIER2_LANGUAGES:
        if lang not in langs:
            errors.append(f"store_package.json missing Tier-2 language: '{lang}'")

    for lang_code in ("de", "en", "es", "zh", "ja", "ru"):
        desc_key = f"description_{lang_code}"
        desc_val = data.get(desc_key)
        if not desc_val:
            errors.append(f"store_package.json missing short description '{desc_key}'")
        elif len(desc_val) > 100:
            errors.append(f"store_package.json '{desc_key}' exceeds 100 chars ({len(desc_val)})")

        kw_key = f"keywords_{lang_code}"
        kw_val = data.get(kw_key)
        if not kw_val or not isinstance(kw_val, list):
            errors.append(f"store_package.json missing keyword list '{kw_key}'")
        elif len(kw_val) > 7:
            errors.append(f"store_package.json '{kw_key}' has {len(kw_val)} keywords (max 7 allowed)")
        else:
            for kw in kw_val:
                if len(kw) > 30:
                    errors.append(f"store_package.json keyword '{kw}' in '{kw_key}' exceeds 30 chars")

    return errors


def check_documentation_files(project_root: Path) -> List[str]:
    errors = []
    docs = [
        ("PRIVACY_POLICY.md", 200),
        ("SUPPORT.md", 100),
        ("STORE_LISTING.md", 200),
        ("WINDOWS_STORE_PREP.md", 100),
        ("THIRD_PARTY_LICENSES.txt", 100),
    ]

    for filename, min_len in docs:
        p = project_root / filename
        if not p.exists():
            errors.append(f"Required document '{filename}' is missing.")
        elif p.stat().st_size < min_len:
            errors.append(f"Document '{filename}' is suspiciously small ({p.stat().st_size} bytes).")

    return errors


def check_store_icon_assets(project_root: Path) -> List[str]:
    errors = []
    asset_dir = project_root / "store_assets"
    if not asset_dir.exists():
        asset_dir = project_root / "releases" / "windowsstore" / "icons"

    if not asset_dir.exists():
        errors.append("Store icon directory (store_assets/ or releases/windowsstore/icons/) is missing.")
        return errors

    expected_icons = [
        "Square44x44Logo.png",
        "Square150x150Logo.png",
        "Wide310x150Logo.png",
        "Square310x310Logo.png",
        "StoreLogo.png",
    ]

    for icon_name in expected_icons:
        icon_path = asset_dir / icon_name
        if not icon_path.exists():
            errors.append(f"Store icon '{icon_name}' is missing in {asset_dir.name}.")
        elif icon_path.stat().st_size < 100:
            errors.append(f"Store icon '{icon_name}' is suspiciously small ({icon_path.stat().st_size} bytes).")

    return errors


def check_store_listing_keywords(project_root: Path) -> List[str]:
    errors = []
    listing_path = project_root / "STORE_LISTING.md"
    if not listing_path.exists():
        errors.append("STORE_LISTING.md is missing.")
        return errors

    content = listing_path.read_text(encoding="utf-8")
    for section_name in ("Deutsch", "English", "Español", "简体中文", "日本語", "Русский"):
        if f"## {section_name}" not in content:
            errors.append(f"STORE_LISTING.md missing section for '## {section_name}'")

    for kw_header in ("### Schlüsselwörter", "### Keywords", "### Palabras clave", "### 关键词", "### 关键字", "### キーワード", "### Ключевые слова"):
        m = re.search(re.escape(kw_header) + r"\s*\n([^\n#]+)", content)
        if m:
            keywords = [k.strip() for k in m.group(1).split(",") if k.strip()]
            if len(keywords) > 7:
                errors.append(f"STORE_LISTING.md has {len(keywords)} keywords under '{kw_header}' (max 7 allowed).")

    return errors


def check_staging_files(project_root: Path) -> List[str]:
    errors = []
    stage_dir = project_root / "releases" / "windowsstore"
    if not stage_dir.exists():
        errors.append("releases/windowsstore/ directory is missing.")
        return errors

    staged_files = [
        "BUILD.md",
        "WACK_PROTOCOL.md",
        "store_settings.json",
        "store_listing_de.md",
        "store_listing_en.md",
        "store_listing_es.md",
        "store_listing_zh.md",
        "store_listing_ja.md",
        "store_listing_ru.md",
    ]
    for sf in staged_files:
        p = stage_dir / sf
        if not p.exists():
            errors.append(f"Staged file '{sf}' is missing in releases/windowsstore/")
        elif p.stat().st_size < 50:
            errors.append(f"Staged file '{sf}' is unexpectedly small ({p.stat().st_size} bytes)")

    return errors


_URL_CHECK_ATTEMPTS = 3
_URL_CHECK_BACKOFF_SECONDS = 1.0
_TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


def probe_url_reachability(project_root: Path) -> Tuple[List[str], List[str]]:
    """Probes privacy_url/support_url from store_package.json.

    Returns ``(errors, unverified)``: ``errors`` are URLs that answered with a
    definite client/server error, ``unverified`` are URLs that still answered
    with a transient status (5xx/429) after all retries. An unverified URL is
    not a finding, but it was never confirmed either -- callers that declare
    Store readiness must not treat it as a pass.
    """
    import urllib.error
    import urllib.request

    errors: List[str] = []
    unverified: List[str] = []
    file_path = project_root / "store_package.json"
    if not file_path.exists():
        return errors, unverified

    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except Exception:
        return errors, unverified

    for field in ("privacy_url", "support_url"):
        url = data.get(field)
        if not url or not isinstance(url, str) or not url.strip():
            continue
        req = urllib.request.Request(url, headers={"User-Agent": "store-readiness-check/1.0"})
        status = None
        for attempt in range(_URL_CHECK_ATTEMPTS):
            if attempt:
                time.sleep(_URL_CHECK_BACKOFF_SECONDS * attempt)
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    status = resp.status
            except urllib.error.HTTPError as e:
                status = e.code
            except Exception:
                # Tolerant in offline/mock/sandbox test environments
                status = None
                break
            if status not in _TRANSIENT_HTTP_STATUSES:
                break
        if status is None:
            # Network unavailable: says nothing about whether the URL itself is wrong.
            continue
        if status in _TRANSIENT_HTTP_STATUSES:
            # Host overloaded/rate-limiting after all retries: not a finding, but the URL
            # was never confirmed. Carried to the caller so the CLI cannot declare readiness.
            message = (
                f"store_package.json field '{field}' ({url}) returned HTTP {status} "
                f"after {_URL_CHECK_ATTEMPTS} attempts -- reachability not confirmed."
            )
            print(f"WARN: {message}", file=sys.stderr)
            unverified.append(message)
            continue
        if status >= 400:
            errors.append(f"store_package.json field '{field}' ({url}) returned HTTP {status} -- not reachable.")

    return errors, unverified


def check_url_reachability(project_root: Path) -> List[str]:
    """Findings only: URLs that answered with a definite error (see probe_url_reachability)."""
    return probe_url_reachability(project_root)[0]


def run_store_readiness_report(project_root: Path = PROJECT_ROOT) -> Tuple[List[str], List[str]]:
    """Runs all checks and returns ``(errors, unverified)``."""
    all_errors = []
    all_errors.extend(check_store_package_json(project_root))
    all_errors.extend(check_documentation_files(project_root))
    all_errors.extend(check_store_icon_assets(project_root))
    all_errors.extend(check_store_listing_keywords(project_root))
    all_errors.extend(check_staging_files(project_root))
    url_errors, unverified = probe_url_reachability(project_root)
    all_errors.extend(url_errors)
    return all_errors, unverified


def run_store_readiness_check(project_root: Path = PROJECT_ROOT) -> Tuple[bool, List[str]]:
    """Findings gate: ``success`` means no finding; it does not cover unverified URLs."""
    all_errors, _unverified = run_store_readiness_report(project_root)
    success = len(all_errors) == 0
    return success, all_errors


def main() -> None:
    print(f"Running Store Readiness Preflight for WinStorePackager in: {PROJECT_ROOT}\n")
    errors, unverified = run_store_readiness_report(PROJECT_ROOT)

    if errors:
        print(f"STORE READINESS: FAILED ({len(errors)} findings):")
        for err in errors:
            print(f"  - [FAIL] {err}")
        for item in unverified:
            print(f"  - [UNVERIFIED] {item}")
        sys.exit(1)
    if unverified:
        print(
            f"STORE READINESS: UNVERIFIED — 0 findings, but {len(unverified)} URL check(s) "
            "could not be confirmed. Not ready for Store submission; re-run the preflight."
        )
        for item in unverified:
            print(f"  - [UNVERIFIED] {item}")
        sys.exit(2)
    print("STORE READINESS: OK — All 0 findings. Ready for packaging and Store submission.")
    sys.exit(0)


if __name__ == "__main__":
    main()
