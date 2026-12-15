"""Stage 5C-1 compliance, license, PyMuPDF removal, and privacy leak regression tests."""
from __future__ import annotations

import importlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess

import pytest
from pypdf import PdfWriter

from backend.materials.presentation import _pdf_color_hex, pdf_style_source
from backend.materials.renderer import _last_page_fill_ratio

ROOT = Path(__file__).resolve().parents[2]

DELETED_LEGACY_OUTPUTS = (
    "outputs/job-workbench-stage1-execution-card.md",
    "outputs/job-workbench-stage2-execution-card.md",
    "outputs/job-workbench-stage3-execution-card.md",
    "outputs/job-workbench-stage4-execution-card.md",
    "outputs/job-workbench-stage5-execution-card.md",
    "outputs/project-development-issues.md",
)

DELETED_OBSOLETE_DEV_FILES = (
    "docs/progress.md",
    "docs/stage7b-boss-blank-navigation-trace.md",
    "docs/stage7b-boss-cdn-validation.md",
    "docs/stage7b-boss-context-read-retry.md",
    "docs/stage7b-boss-controlled-repro.md",
    "docs/stage7b-boss-diagnosis.md",
    "docs/stage7b-boss-dom-list-validation.md",
    "docs/stage7b-boss-existing-page-diagnosis.md",
    "docs/stage7b-boss-field-extraction.md",
    "docs/stage7b-boss-job-type-filter.md",
    "docs/stage7b-boss-job-type-live-matrix.md",
    "docs/stage7b-boss-list-observation.md",
    "docs/stage7b-boss-manual-page-read.md",
    "docs/stage7b-boss-manual-page-reread.md",
    "docs/stage7b-boss-native-cdp-baseline-retry.md",
    "docs/stage7b-boss-native-cdp-baseline.md",
    "docs/stage7b-boss-native-real-validation.md",
    "docs/stage7b-boss-no-route-control.md",
    "docs/stage7b-boss-page-structure.md",
    "docs/stage7b-boss-playwright-cause.md",
    "docs/stage7b-boss-public-script-audit.md",
    "docs/stage7b-boss-real-adapter-repair.md",
    "docs/stage7b-boss-recovery-repair.md",
    "docs/stage7b-boss-recovery-retest.md",
    "docs/stage7b-boss-target-readiness.md",
    "docs/stage7b-boss-upstream-search-check.md",
    "docs/stage7b-final-acceptance.md",
    "docs/stage7b-native-cdp-collection.md",
    "docs/stage7b-real-validation.md",
    "docs/stage7b-search-detail-validation.md",
    "scripts/verify_stage1.ps1",
    "scripts/verify_stage2.ps1",
    "scripts/verify_stage3.ps1",
    "scripts/verify_stage4.ps1",
    "scripts/verify_stage5.ps1",
    "scripts/verify_stage7a.ps1",
)

GENERIC_PRIVACY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("windows_user_path", re.compile(r"[A-Za-z]:[/\\]Users[/\\][^/\\<>\"'\s]+")),
    ("macos_user_path", re.compile(r"(?<![A-Za-z0-9_])/Users/[A-Za-z0-9._-]+/")),
    ("personal_qq_email", re.compile(r"\b\d{7,12}@qq\.com\b", re.IGNORECASE)),
)

PLACEHOLDER_TOKENS = (
    "<user>",
    "<username>",
    "example",
    "your-name",
    "your_name",
    "placeholder",
    "public",
    "default",
    "runneradmin",
)


def test_root_license_is_polyform_noncommercial_1_0_0() -> None:
    license_path = ROOT / "LICENSE"
    assert license_path.is_file()
    text = license_path.read_text(encoding="utf-8")
    assert "PolyForm Noncommercial License 1.0.0" in text
    assert "https://polyformproject.org/licenses/noncommercial/1.0.0" in text
    assert "## Noncommercial Purposes" in text
    assert "## No Liability" in text


def test_zero_pymupdf_in_locks_manifest_venv_and_code() -> None:
    for rel in ("pyproject.toml", "uv.lock", "config/environment-manifest.json"):
        raw = (ROOT / rel).read_text(encoding="utf-8")
        assert "pymupdf" not in raw.lower(), f"pymupdf reference remains in {rel}"

    manifest = json.loads((ROOT / "config/environment-manifest.json").read_text(encoding="utf-8"))
    assert manifest["pdf_parser"]["name"] == "pdfminer.six"
    assert manifest["pdf_parser"]["license"] == "MIT"
    assert manifest["pdf_rasterizer"]["name"] == "pypdfium2"
    assert "Apache-2.0" in manifest["pdf_rasterizer"]["license"]
    assert manifest["image_decoder"]["name"] == "Pillow"
    assert manifest["image_decoder"]["license"] == "MIT-CMU"
    assert manifest["pdf_test_writer"]["name"] == "pypdf"
    assert manifest["pdf_test_writer"]["license"] == "BSD-3-Clause"

    assert importlib.util.find_spec("pymupdf") is None
    for module_name in ("PIL", "pdfminer", "pypdf", "pypdfium2"):
        assert importlib.import_module(module_name) is not None

    import_pattern = re.compile(r"^\s*(?:import\s+pymupdf\b|from\s+pymupdf\b)", re.M)
    for folder in ("backend", "tests"):
        for py_file in (ROOT / folder).rglob("*.py"):
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            assert not import_pattern.search(content), f"pymupdf import found in {py_file.relative_to(ROOT)}"


def test_third_party_notices_updated_and_legacy_outputs_removed() -> None:
    notices = (ROOT / "docs/third-party-notices.md").read_text(encoding="utf-8")
    assert "PolyForm Noncommercial License 1.0.0" in notices
    for component in ("Pillow", "pdfminer.six", "pypdfium2", "pypdf"):
        assert component in notices
    assert "pymupdf" not in notices.lower()

    for rel in DELETED_LEGACY_OUTPUTS:
        assert not (ROOT / rel).exists(), f"Legacy output still exists: {rel}"

    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for rel in DELETED_LEGACY_OUTPUTS:
        assert f"!{rel}" not in gitignore
    assert "!outputs/.gitkeep" in gitignore
    assert "!outputs/reports/" in gitignore
    assert "!outputs/resumes/" in gitignore


def test_obsolete_dev_files_removed() -> None:
    remaining = [rel for rel in DELETED_OBSOLETE_DEV_FILES if (ROOT / rel).exists()]
    assert remaining == [], f"Obsolete dev files still exist: {remaining}"


def test_zero_personal_path_leaks_in_tracked_repo_files() -> None:
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    tracked = [entry for entry in proc.stdout.decode("utf-8", errors="ignore").split("\x00") if entry]
    leaks: list[str] = []
    for rel in tracked:
        norm = rel.replace("\\", "/")
        if norm.startswith(("docs/archive/", "work/")):
            continue
        path = ROOT / rel
        if not path.is_file():
            # Deleted in working tree (pending git commit)
            continue
        data = path.read_bytes()
        if b"\x00" in data[:4096]:
            continue
        text = data.decode("utf-8", errors="ignore")
        for label, pattern in GENERIC_PRIVACY_PATTERNS:
            for match in pattern.finditer(text):
                matched_lower = match.group(0).lower()
                if any(placeholder in matched_lower for placeholder in PLACEHOLDER_TOKENS):
                    continue
                leaks.append(f"{rel} ({label})")
                break
    assert leaks == [], f"Personal path/ID leak detected in tracked files: {leaks}"


def test_pdfminer_color_helper_encrypted_rejection_and_fill_ratio(tmp_path: Path) -> None:
    assert _pdf_color_hex(None) == "#000000"
    assert _pdf_color_hex(0.0) == "#000000"
    assert _pdf_color_hex(1.0) == "#ffffff"
    assert _pdf_color_hex((0.5,)) == "#808080"
    assert _pdf_color_hex((31 / 255, 78 / 255, 121 / 255)) == "#1f4e79"
    assert _pdf_color_hex((0.0, 0.0, 0.0, 1.0)) == "#000000"

    blank_pdf = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=595.28, height=841.89)
    with blank_pdf.open("wb") as stream:
        writer.write(stream)
    assert _last_page_fill_ratio(blank_pdf) == 0.0
    assert pdf_style_source(blank_pdf) == []

    encrypted_pdf = tmp_path / "encrypted.pdf"
    enc_writer = PdfWriter()
    enc_writer.add_blank_page(width=595.28, height=841.89)
    enc_writer.encrypt(user_password="user", owner_password="owner", algorithm="AES-256")
    with encrypted_pdf.open("wb") as stream:
        enc_writer.write(stream)
    with pytest.raises(Exception):
        pdf_style_source(encrypted_pdf)

    invalid_pdf = tmp_path / "invalid.pdf"
    invalid_pdf.write_bytes(b"not a valid pdf")
    assert _last_page_fill_ratio(invalid_pdf) is None
    with pytest.raises(Exception):
        pdf_style_source(invalid_pdf)
