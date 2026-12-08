"""Step 3 acceptance tests: keyword bolding, 3K-50K salary filter, material decoupling, and screening UX fixes."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pdfminer.high_level import extract_pages
from pdfminer.layout import LTAnno, LTChar, LTTextLine
import pytest

from backend.collection.filters import parse_salary, prefilter, salary_matches_range
from backend.collection.repository import CollectionRepository
from backend.collection.routes import router as collection_router
from backend.collection.schemas import Card, CreateTaskRequest, Detail, SearchSnapshot
from backend.collection.service import CollectionService, current_salary_filter
from backend.db import connect, initialize_database
from backend.local_security import ApiProblem, problem_response
from backend.materials.input_builder import material_preferences, model_visible_input
from backend.materials.presentation import render_master_preview_html
from backend.materials.renderer import ResumeRenderer
from backend.materials.repository import MaterialRepository
from backend.materials.service import MaterialService
from backend.preparation.service import PreparationService
from backend.profiles.imports import ImportManager
from backend.profiles.repository import ProfileRepository
from backend.profiles.routes import router as profiles_router
from backend.profiles.schemas import (
    CandidateFacts,
    JobPreferences,
    ResumeSelection,
    canonical_json,
    payload_hash,
)
from backend.profiles.service import ProfileService
from backend.reviews.input_builder import build_review_input
from backend.reviews.repository import ReviewRepository
from backend.reviews.reviewer import FixtureReviewer
from backend.reviews.routes import router as reviews_router
from backend.reviews.service import ReviewService
from tests.support.review_fixtures import add_job


PROJECT_ROOT = Path(__file__).resolve().parents[2]
POPPLER = PROJECT_ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _runs_for(text: str, *keywords: str) -> dict:
    bounds = sorted((text.index(kw), text.index(kw) + len(kw)) for kw in keywords)
    runs = []
    pos = 0
    for start, end in bounds:
        if pos < start:
            runs.append({"start": pos, "end": start, "font": "MicrosoftYaHei", "color": "#222222"})
        runs.append({"start": start, "end": end, "font": "MicrosoftYaHei-Bold", "color": "#222222"})
        pos = end
    if pos < len(text):
        runs.append({"start": pos, "end": len(text), "font": "MicrosoftYaHei", "color": "#222222"})
    return {"text_sha256": _sha256(text), "runs": runs}


def _renderer(root: Path) -> ResumeRenderer:
    return ResumeRenderer(
        materials_root=root / "materials",
        template_path=PROJECT_ROOT / "templates/resume_v1.html",
        browser=PROJECT_ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
        pdfinfo=POPPLER / "pdfinfo.exe",
        pdftoppm=POPPLER / "pdftoppm.exe",
        regular_font=PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Regular.otf",
        bold_font=PROJECT_ROOT / "work/environment/fonts/NotoSansCJKsc-Bold.otf",
    )


def _src():
    return {"kind": "manual", "locator": "manual-editor"}


def _isolated_app(tmp_path: Path) -> tuple[Path, TestClient]:
    db_path = tmp_path / "db" / "step3.sqlite3"
    initialize_database(
        db_path,
        tmp_path / "b1.sqlite3",
        tmp_path / "b2.sqlite3",
        schema3_backup_path=tmp_path / "b3.sqlite3",
        schema4_backup_path=tmp_path / "b4.sqlite3",
        schema5_backup_path=tmp_path / "b5.sqlite3",
        schema6_backup_path=tmp_path / "b6.sqlite3",
    )
    app = FastAPI()

    @app.exception_handler(ApiProblem)
    async def api_problem_handler(_, exc: ApiProblem):
        return problem_response(exc.code, exc.message, exc.status)

    profile_repo = ProfileRepository(db_path)
    app.state.profile_service = ProfileService(
        profile_repo,
        ImportManager(tmp_path / "imports", POPPLER / "pdftotext.exe"),
    )
    app.state.collection_service = CollectionService(
        CollectionRepository(db_path),
        PreparationService(db_path),
    )
    app.state.review_service = ReviewService(ReviewRepository(db_path), FixtureReviewer())
    app.state.adapter_mode = "fixture"
    app.include_router(profiles_router)
    app.include_router(collection_router)
    app.include_router(reviews_router)
    return db_path, TestClient(app)


@pytest.mark.slow
def test_keyword_bolding_persistence_pdf_render_and_pure_model_input(tmp_path: Path):
    db_path, client = _isolated_app(tmp_path)
    skill_text = "掌握 Python、FastAPI 与 SQLite 事务设计"
    work_text = "主导 AI 工作流编排系统重构与稳定性验收"
    proj_text = "实现 Playwright 自动化导出及 0 Token 本地分页"

    facts_payload = {
        "basic_info": [
            {"id": "b_name", "label": "姓名", "text": "TEST ONLY 虚构林工", "source": _src()},
            {"id": "b_phone", "label": "手机", "text": "13800001111", "source": _src()},
            {"id": "b_email", "label": "邮箱", "text": "lin@test.local", "source": _src()},
        ],
        "education": [{"id": "edu_1", "text": "TEST ONLY 虚构大学 | 软件工程 | 2016 - 2020", "source": _src()}],
        "certificates": [],
        "skills": [{"id": "sk_1", "text": skill_text, "source": _src()}],
        "work_experiences": [
            {
                "id": "w_1",
                "company": "TEST ONLY 虚构星辰公司",
                "position": "后端工程师",
                "time": "2024.01 - 2026.06",
                "source": _src(),
                "content": [{"id": "wi_1", "text": work_text, "group_id": "wg_1", "source": _src()}],
                "groups": [{"id": "wg_1", "title": "工作流平台一期", "title_kind": "content", "time": "2025.01 - 2026.06", "source": _src()}],
            }
        ],
        "projects": [
            {
                "id": "p_1",
                "name": "TEST ONLY 求职工作台",
                "role": "核心开发",
                "time": "2025.08 - 2026.06",
                "source": _src(),
                "content": [{"id": "pi_1", "text": proj_text, "source": _src()}],
            }
        ],
        "presentation": {
            "sk_1": _runs_for(skill_text, "Python", "FastAPI"),
            "wi_1": _runs_for(work_text, "AI 工作流", "稳定性验收"),
            "pi_1": _runs_for(proj_text, "Playwright", "本地分页"),
        },
    }

    facts = CandidateFacts.model_validate(facts_payload)
    profile_repo = ProfileRepository(db_path)
    sel = ResumeSelection.model_validate({
        "projects": [{"id": "p_1", "fixed": True, "candidate_content_ids": [], "fixed_content_ids": ["pi_1"]}],
        "fixed_skill_ids": ["sk_1"],
        "candidate_skill_ids": [],
        "work_experiences": [{"id": "w_1", "fixed": True, "candidate_content_ids": [], "fixed_content_ids": ["wi_1"]}],
        "project_display_count": 1,
        "project_item_display_count": 1,
        "skill_display_count": 1,
        "work_item_display_count": 1,
        "display_counts_confirmed": True,
        "target_pages": "2",
        "work_subproject_order_mode": "chronological",
    })
    saved_fact, _ = profile_repo.publish_fact(facts, sel, {"kind": "manual"}, None)
    profile_repo.save_preference(JobPreferences(salary_min_k=8, salary_max_k=12), None)

    reloaded = profile_repo.current_fact()
    assert reloaded is not None and reloaded["payload"]["presentation"] == saved_fact["payload"]["presentation"]

    master_html = render_master_preview_html(reloaded["payload"])
    assert "font-weight:700" in master_html
    assert "Python" in master_html and "AI 工作流" in master_html and "Playwright" in master_html

    # Text edit drop guard: changing text without updating bound hash safely drops stale presentation.
    edited = CandidateFacts.model_validate({
        **reloaded["payload"],
        "skills": [{"id": "sk_1", "text": "掌握 Go 与 SQLite", "source": _src()}],
    })
    assert "sk_1" not in edited.presentation
    assert "wi_1" in edited.presentation

    # Full material pipeline + PDF span bolding check + pure model_visible_input check.
    job_id = add_job(db_path, 0)
    mat_repo = MaterialRepository(db_path)
    req = mat_repo.create_request(job_id, None, "")
    visible = model_visible_input(req["frozen_input"])
    assert "presentation" not in visible
    assert "presentation" not in visible["candidate_facts"]
    assert "salary_min_k" not in visible["preferences"]
    assert "salary_max_k" not in visible["preferences"]
    assert "salary_range" not in visible["preferences"]

    review_input = build_review_input(
        job={"stable_job_id": "fixture-review-000", "title": "Python", "company": "虚构"},
        preparation={"duties": [], "requirements": [], "benefits": [], "unclassified": []},
        fact_version_id=saved_fact["id"],
        facts=reloaded["payload"],
        preference_version_id="pref_1",
        preferences={},
    )
    assert "presentation" not in canonical_json(review_input)

    service = MaterialService(mat_repo, _renderer(tmp_path), mode="fixture")
    service.start()
    try:
        deadline = time.time() + 45
        while time.time() < deadline:
            cur = mat_repo.request(req["id"])
            if cur["status"] in {"completed", "partial", "failed"}:
                break
            time.sleep(0.2)
    finally:
        service.shutdown()

    cur = mat_repo.request(req["id"])
    assert cur["status"] == "completed"
    resume = cur["resume_versions"][0]
    pdf_path = Path(resume["artifact"]["pdf"]["path"])
    assert pdf_path.is_file()

    bold_parts: list[str] = []

    def _collect_lines(element, out: list) -> None:
        if isinstance(element, LTTextLine):
            out.append(element)
            return
        if hasattr(element, "__iter__"):
            for child in element:
                _collect_lines(child, out)

    for page in extract_pages(pdf_path):
        lines: list = []
        _collect_lines(page, lines)
        lines.sort(key=lambda line: (-round(float(line.y1), 1), float(line.x0)))
        for line in lines:
            items = list(line)
            for idx, item in enumerate(items):
                if isinstance(item, LTChar):
                    font = item.fontname or ""
                    if "Bold" in font or "Black" in font:
                        bold_parts.append(item.get_text())
                elif isinstance(item, LTAnno) and item.get_text() == " ":
                    prev_bold = idx > 0 and isinstance(items[idx - 1], LTChar) and (
                        "Bold" in (items[idx - 1].fontname or "") or "Black" in (items[idx - 1].fontname or "")
                    )
                    next_bold = idx + 1 < len(items) and isinstance(items[idx + 1], LTChar) and (
                        "Bold" in (items[idx + 1].fontname or "") or "Black" in (items[idx + 1].fontname or "")
                    )
                    if prev_bold and next_bold:
                        bold_parts.append(" ")
    bold_joined = "".join(bold_parts)
    for kw in ("Python", "FastAPI", "AI 工作流", "稳定性验收", "Playwright", "本地分页"):
        assert kw in bold_joined


def test_salary_preference_dropdown_validation_legacy_compat_and_material_decoupling(tmp_path: Path):
    db_path, client = _isolated_app(tmp_path)

    # 1. Invalid bounds rejected with clear Chinese message
    bad_order = client.post(
        "/api/candidate/preferences",
        json={"expected_current_preference_version_id": None, "payload": {"salary_min_k": 15, "salary_max_k": 10}},
    )
    assert bad_order.status_code == 422
    assert "最低月薪不能高于最高月薪" in bad_order.json()["error"]["message"]

    out_of_range = client.post(
        "/api/candidate/preferences",
        json={"expected_current_preference_version_id": None, "payload": {"salary_min_k": 2, "salary_max_k": 51}},
    )
    assert out_of_range.status_code == 422

    # 2. Equal, single-sided, and both-unbounded all allowed
    res1 = client.post(
        "/api/candidate/preferences",
        json={"expected_current_preference_version_id": None, "payload": {"salary_min_k": 10, "salary_max_k": 10, "priorities": ["双休优先"]}},
    )
    assert res1.status_code == 200
    v1 = res1.json()["id"]
    assert res1.json()["payload"]["salary_min_k"] == 10 and res1.json()["payload"]["salary_max_k"] == 10

    res2 = client.post(
        "/api/candidate/preferences",
        json={"expected_current_preference_version_id": v1, "payload": {"salary_min_k": 8, "salary_max_k": None, "priorities": ["双休优先"]}},
    )
    assert res2.status_code == 200
    v2 = res2.json()["id"]

    res3 = client.post(
        "/api/candidate/preferences",
        json={"expected_current_preference_version_id": v2, "payload": {"salary_min_k": None, "salary_max_k": 12, "priorities": ["双休优先"]}},
    )
    assert res3.status_code == 200

    # 3. Stored preference row without salary_min_k/salary_max_k decodes cleanly without hash drift
    legacy_payload = {
        "target_directions": ["Agent"],
        "target_core_work": "",
        "excluded_work": "",
        "acceptable_adjacent_directions": "",
        "cities": ["广州"],
        "salary_range": "8k到12k",
        "hard_limits": ["不接受单休"],
        "priorities": ["双休优先"],
        "greeting_preference": "",
        "ai_assist_enabled": True,
    }
    legacy_json = canonical_json(legacy_payload)
    migrated_legacy = JobPreferences.model_validate(legacy_payload)
    assert migrated_legacy.target_directions == ["Agent"]
    with connect(db_path) as cx:
        cx.execute(
            "INSERT INTO job_preference_versions(id,schema_version,payload_json,payload_sha256,created_at) VALUES('pref_legacy',1,?,?,?)",
            (legacy_json, payload_hash(legacy_payload), "2026-11-26T00:00:00Z"),
        )
        cx.commit()
    profile_repo = ProfileRepository(db_path)
    loaded_legacy = profile_repo.history("preferences", "pref_legacy")
    assert loaded_legacy is not None and loaded_legacy["payload"]["salary_range"] == "8k到12k"

    # 4. Material history does NOT mark update available when ONLY salary changes; real priority change DOES mark it
    facts = CandidateFacts.model_validate({"skills": [{"id": "s1", "text": "Python", "source": _src()}]})
    sel = ResumeSelection.model_validate({
        "fixed_skill_ids": ["s1"], "skill_display_count": 1, "display_counts_confirmed": True,
    })
    profile_repo.publish_fact(facts, sel, {"kind": "manual"}, None)
    current_pref = profile_repo.current_preference()
    pref_a = profile_repo.save_preference(
        JobPreferences(priorities=["双休优先"], salary_min_k=8, salary_max_k=12),
        current_pref["id"] if current_pref else None,
    )
    job_id = add_job(db_path, 1)
    mat_repo = MaterialRepository(db_path)
    mat_req = mat_repo.create_request(job_id, None, "")
    assert "salary_min_k" not in model_visible_input(mat_req["frozen_input"])["preferences"]

    # Change ONLY salary -> material_update_available remains False
    pref_b = profile_repo.save_preference(
        JobPreferences(priorities=["双休优先"], salary_min_k=10, salary_max_k=18),
        pref_a["id"],
    )
    hist_after_salary = mat_repo.history(job_id)
    assert hist_after_salary[0]["material_update_available"] is False
    assert hist_after_salary[0]["version_changes"] == []

    # Change priorities -> material_update_available becomes True
    profile_repo.save_preference(
        JobPreferences(priorities=["双休优先", "通勤便利优先"], salary_min_k=10, salary_max_k=18),
        pref_b["id"],
    )
    hist_after_priority = mat_repo.history(job_id)
    assert hist_after_priority[0]["material_update_available"] is True
    assert "preference_version_id" in hist_after_priority[0]["version_changes"]


def test_collection_card_salary_filter_special_retention_single_sided_and_freeze(tmp_path: Path):
    # Direct rule unit checks (8K-12K + single-sided + unbounded + special salaries)
    for ok_salary in ("8-12K", "9-14K", "10-15K", "12-18K", "10-15K·14薪"):
        assert salary_matches_range(ok_salary, min_k=8, max_k=12) is True
    for bad_salary in ("5-7K", "5-9K", "7-11K", "13-20K", "18-25K"):
        assert salary_matches_range(bad_salary, min_k=8, max_k=12) is False
    for special in ("面议", "25-35万年薪", "300元/天", "日薪300", "80元/小时", "时薪80", "", "薪资保密"):
        assert salary_matches_range(special, min_k=8, max_k=12) is True

    # Single-sided & unbounded
    assert salary_matches_range("18-25K", min_k=8, max_k=None) is True
    assert salary_matches_range("7-11K", min_k=8, max_k=None) is False
    assert salary_matches_range("7-11K", min_k=None, max_k=12) is True
    assert salary_matches_range("13-20K", min_k=None, max_k=12) is False
    assert salary_matches_range("5-7K", min_k=None, max_k=None) is True

    # End-to-end CollectionService run verifying skipped cards do NOT open details or promote to formal jobs
    db_path, client = _isolated_app(tmp_path)
    profile_repo = ProfileRepository(db_path)
    p1 = profile_repo.save_preference(JobPreferences(salary_min_k=8, salary_max_k=12), None)
    assert current_salary_filter(db_path) == {"min_k": 8, "max_k": 12}

    detail_fetches: list[str] = []

    class CustomSalaryConnector:
        def __init__(self, fixture_id: str):
            self.actions: list[str] = []
            self.requests: list[str] = []
            self.blocked_requests: list[str] = []
            self.list_state = "not_started"

        def __enter__(self): return self
        def __exit__(self, *_): return None

        def list_batch(self, batch_number: int, _search: dict) -> list[Card]:
            if batch_number > 1:
                self.list_state = "confirmed_end"
                return []
            self.list_state = "advanced"
            return [
                Card(stable_job_id="fixture-s-low", url="https://fixture.invalid/low", title="Python低薪", company="虚构公司1", city="广州", salary="7-11K", employment_type="full_time"),
                Card(stable_job_id="fixture-s-high", url="https://fixture.invalid/high", title="Python高薪", company="虚构公司2", city="广州", salary="15-25K", employment_type="full_time"),
                Card(stable_job_id="fixture-s-ok", url="https://fixture.invalid/ok", title="Python匹配", company="虚构公司3", city="广州", salary="9-14K·14薪", employment_type="full_time"),
                Card(stable_job_id="fixture-s-open", url="https://fixture.invalid/open", title="Python面议", company="虚构公司4", city="广州", salary="面议", employment_type="full_time"),
                Card(stable_job_id="fixture-s-day", url="https://fixture.invalid/day", title="Python日薪", company="虚构公司5", city="广州", salary="300元/天", employment_type="full_time"),
            ]

        def detail(self, stable_job_id: str) -> Detail:
            detail_fetches.append(stable_job_id)
            return Detail(
                raw_text="职位描述\nPython 后端工程师\n城市：广州\n薪资：10-15K\n岗位职责\n负责后端接口研发与自动化测试。\n岗位要求\n熟悉 Python 与 SQLite。",
                acquired_at=datetime.now(timezone.utc).isoformat(),
            )

        def wait(self, _seconds: float, stopped) -> bool:
            return stopped()

    cfg = client.get("/api/collection/config").json()
    assert cfg["local_salary_filter"] == {"min_k": 8, "max_k": 12}

    collection_service = CollectionService(CollectionRepository(db_path), PreparationService(db_path), connector_factory=CustomSalaryConnector)
    task = collection_service.create(CreateTaskRequest(search=SearchSnapshot()))
    assert task["local_salary_filter"] == {"min_k": 8, "max_k": 12}

    # Changing preference after task creation does NOT unfreeze the task's local_salary_filter.
    profile_repo.save_preference(JobPreferences(salary_min_k=20, salary_max_k=30), p1["id"])
    assert collection_service.repository.task(task["id"])["local_salary_filter"] == {"min_k": 8, "max_k": 12}

    finished = collection_service.run(task["id"])
    assert finished["counts"]["scanned"] == 5
    assert finished["counts"]["salary_filtered"] == 2
    assert finished["counts"]["filtered"] == 2
    assert "fixture-s-low" not in detail_fetches and "fixture-s-high" not in detail_fetches
    assert set(detail_fetches) == {"fixture-s-ok", "fixture-s-open", "fixture-s-day"}

    with connect(db_path) as cx:
        promoted_ids = {r[0] for r in cx.execute("SELECT stable_job_id FROM jobs").fetchall()}
        skipped_reasons = {
            r[0]: r[1]
            for r in cx.execute(
                "SELECT s.stable_job_id, e.prefilter_reason FROM collection_batch_encounters e JOIN staged_jobs s ON s.id=e.staged_job_id WHERE e.queue_status='skipped'"
            ).fetchall()
        }
    assert promoted_ids == {"fixture-s-ok", "fixture-s-open", "fixture-s-day"}
    assert skipped_reasons == {"fixture-s-low": "salary_rejected", "fixture-s-high": "salary_rejected"}


def test_screening_salary_column_hide_switch_quantity_consistency_and_error_fix(tmp_path: Path):
    db_path, client = _isolated_app(tmp_path)

    # 1. Missing facts and preferences gives clear prompt instead of "虚构岗位" error
    missing_err = client.post("/api/reviews/batches", json={"mode": "fake", "quantity": 2, "search": ""})
    assert missing_err.status_code == 409
    assert missing_err.json()["error"]["code"] == "PROFILE_AND_PREFERENCES_REQUIRED"
    assert "当前选择没有可执行的虚构岗位" not in missing_err.json()["error"]["message"]
    assert "事实资料" in missing_err.json()["error"]["message"] and "求职偏好" in missing_err.json()["error"]["message"]

    # Seed facts (no preferences yet) -> still PROFILE_AND_PREFERENCES_REQUIRED
    profile_repo = ProfileRepository(db_path)
    facts = CandidateFacts.model_validate({"skills": [{"id": "s1", "text": "Python", "source": _src()}]})
    sel = ResumeSelection.model_validate({"fixed_skill_ids": ["s1"], "skill_display_count": 1, "display_counts_confirmed": True})
    profile_repo.publish_fact(facts, sel, {"kind": "manual"}, None)

    missing_pref = client.post("/api/reviews/batches", json={"mode": "fake", "quantity": 2, "search": ""})
    assert missing_pref.status_code == 409
    assert missing_pref.json()["error"]["code"] == "PROFILE_AND_PREFERENCES_REQUIRED"

    # Seed historical jobs with mixed salaries (newest are out-of-range, older are in-range + special)
    def insert_salary_job(idx: int, salary_text: str) -> int:
        stable_id = f"fixture-hist-{idx:03d}"
        company = f"虚构历史公司{idx:03d}"
        card = {"stable_job_id": stable_id, "url": f"https://fixture.invalid/{stable_id}", "title": f"岗位{idx}", "company": company, "city": "广州", "salary": salary_text, "experience": "1-3年", "education": "本科", "employment_type": "full_time"}
        raw = f"职位描述\n岗位{idx}\n城市：广州\n薪资：{salary_text}\n岗位职责\nPython API 开发\n岗位要求\n熟悉 Python\n公司：{company}"
        payload_json, source_hash, metadata_json, metadata_hash = PreparationService._build(raw, card)
        with connect(db_path) as cx:
            job_id = int(cx.execute("INSERT INTO jobs(platform,stable_job_id,normalized_url,title,company,availability,created_at,updated_at) VALUES('boss',?,?,?,?,'active',?,?)", (stable_id, card["url"], card["title"], company, f"2026-11-26T10:{idx:02d}:00+08:00", f"2026-11-26T10:{idx:02d}:00+08:00")).lastrowid)
            detail_id = int(cx.execute("INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at) VALUES(?,?,?,?,?,?)", (job_id, source_hash, metadata_json, raw, "2026-11-26T10:00:00Z", "2026-11-26T10:00:00Z")).lastrowid)
            prep_id = PreparationService._preparation_id(cx, detail_id=detail_id, source_hash=source_hash, metadata_hash=metadata_hash, payload_json=payload_json)
            cx.execute("UPDATE jobs SET current_detail_version_id=?,current_preparation_id=? WHERE id=?", (detail_id, prep_id, job_id))
            cx.commit()
        return job_id

    insert_salary_job(1, "9-14K")       # older in-range
    insert_salary_job(2, "面议")         # special retained
    insert_salary_job(3, "5-9K")        # newer below 8K
    insert_salary_job(4, "18-25K")      # newest above 12K

    # Save unbounded preference first -> filter_by_salary=true must NOT hide anything
    pref_open = profile_repo.save_preference(JobPreferences(salary_min_k=None, salary_max_k=None), None)
    all_open = client.get("/api/reviews/candidates?filter_by_salary=true").json()
    assert len(all_open) == 4
    assert {row["salary"] for row in all_open} == {"9-14K", "面议", "5-9K", "18-25K"}

    # Now set 8K-12K
    profile_repo.save_preference(JobPreferences(salary_min_k=8, salary_max_k=12), pref_open["id"])
    unfiltered = client.get("/api/reviews/candidates?filter_by_salary=false").json()
    assert len(unfiltered) == 4

    filtered = client.get("/api/reviews/candidates?filter_by_salary=true&limit=2").json()
    assert len(filtered) == 2  # Limit applied AFTER filtering so older in-range + 面议 are returned
    assert [row["salary"] for row in filtered] == ["面议", "9-14K"]

    # Quantity batch creation with filter_by_salary=true freezes ONLY matching jobs
    batch_res = client.post("/api/reviews/batches", json={"mode": "fake", "quantity": 2, "search": "", "filter_by_salary": True})
    assert batch_res.status_code == 200
    selected_refs = {item["job_ref"] for item in batch_res.json()["selection"]}
    assert selected_refs == {"fixture-hist-001", "fixture-hist-002"}
