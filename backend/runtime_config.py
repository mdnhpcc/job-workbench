from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from backend.runtime_paths import UnsafeRuntimePath, guarded_project_path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class RuntimeConfig:
    project_root: Path
    task_root: Path
    runtime_root: Path
    database_path: Path
    migration_backup_path: Path
    schema2_migration_backup_path: Path
    schema3_migration_backup_path: Path
    schema4_migration_backup_path: Path
    schema5_migration_backup_path: Path
    schema6_migration_backup_path: Path
    secrets_root: Path
    imports_root: Path
    pdftotext_path: Path
    chromium_path: Path
    collection_fixture_root: Path
    sending_fixture_path: Path
    materials_root: Path
    pdfinfo_path: Path
    pdftoppm_path: Path
    regular_font_path: Path
    bold_font_path: Path
    adapter_mode: str
    boss_cdp_url: str


def load_runtime_config() -> RuntimeConfig:
    task_value = os.environ.get("JOB_WORKBENCH_TASK_ROOT", "").strip()
    runtime_value = os.environ.get("JOB_WORKBENCH_RUNTIME_ROOT", "").strip()
    if not task_value or not runtime_value:
        raise UnsafeRuntimePath("RUNTIME_ROOT_REQUIRED")
    task_root = guarded_project_path(PROJECT_ROOT, task_value)
    runtime_root = guarded_project_path(PROJECT_ROOT, runtime_value)
    work_root = (PROJECT_ROOT / "work").resolve(strict=True)
    if not task_root.is_relative_to(work_root) or not runtime_root.is_relative_to(task_root):
        raise UnsafeRuntimePath("RUNTIME_ROOT_NOT_IN_TASK")
    database_path = runtime_root / "db" / "job-workbench.sqlite3"
    migration_backup_path = runtime_root / "db" / "job-workbench-schema1-backup.sqlite3"
    schema2_migration_backup_path = runtime_root / "db" / "job-workbench-schema2-backup.sqlite3"
    schema3_migration_backup_path = runtime_root / "db" / "job-workbench-schema3-backup.sqlite3"
    schema4_migration_backup_path = runtime_root / "db" / "job-workbench-schema4-backup.sqlite3"
    schema5_migration_backup_path = runtime_root / "db" / "job-workbench-schema5-backup.sqlite3"
    schema6_migration_backup_path = runtime_root / "db" / "job-workbench-schema6-backup.sqlite3"
    adapter_mode = os.environ.get("JOB_WORKBENCH_ADAPTER_MODE", "disabled").strip().lower()
    if adapter_mode not in {"disabled", "fixture", "production"}:
        raise ValueError("ADAPTER_MODE_INVALID")
    boss_cdp_url = os.environ.get("JOB_WORKBENCH_BOSS_CDP_URL", "").strip()
    secrets_root = runtime_root / "secrets"
    imports_root = runtime_root / "imports"
    pdftotext = PROJECT_ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftotext.exe"
    chromium = PROJECT_ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe"
    collection_fixtures = PROJECT_ROOT / "tests/fixtures/stage3"
    sending_fixture_path = PROJECT_ROOT / "tests/fixtures/stage6a/chat.html"
    materials_root = runtime_root / "materials"
    pdfinfo = PROJECT_ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdfinfo.exe"
    pdftoppm = PROJECT_ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftoppm.exe"
    regular_font = PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Regular.otf"
    bold_font = PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Bold.otf"
    for path in (database_path, migration_backup_path, schema2_migration_backup_path, schema3_migration_backup_path, schema4_migration_backup_path, schema5_migration_backup_path, schema6_migration_backup_path, secrets_root, imports_root, pdftotext, chromium, collection_fixtures, sending_fixture_path, materials_root, pdfinfo, pdftoppm, regular_font, bold_font):
        guarded_project_path(PROJECT_ROOT, path)
    return RuntimeConfig(PROJECT_ROOT, task_root, runtime_root, database_path, migration_backup_path, schema2_migration_backup_path, schema3_migration_backup_path, schema4_migration_backup_path, schema5_migration_backup_path, schema6_migration_backup_path, secrets_root, imports_root, pdftotext, chromium, collection_fixtures, sending_fixture_path, materials_root, pdfinfo, pdftoppm, regular_font, bold_font, adapter_mode, boss_cdp_url)
