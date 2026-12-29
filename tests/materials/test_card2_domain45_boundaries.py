"""Card 2 Domains 4 and 5 offline boundary tests: executive-pine page-fit, 4-theme XSS escaping, fallback-send interview, cleanup protection, regenerate_greeting, debrief extraction, and closed/paused offer interview records."""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.collection.manual_ingest import ingest_manual_job
from backend.collection.schemas import ManualJobIngestRequest
from backend.db import connect, transaction
from backend.local_security import ApiProblem, problem_response
from backend.materials.contract import ResumeChoice
from backend.materials.generator import FixtureMaterialAdapter, MaterialInvocation
from backend.materials.interview import prepare_interview, resume_options
from backend.materials.interview_records import (
    create_interview_record,
    delete_interview_record,
    extract_exposed_gaps,
    list_interview_records,
    update_interview_record,
)
from backend.materials.page_fit import run_page_fit
from backend.materials.presentation import render_master_preview_html
from backend.materials.renderer import ResumeRenderer
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.routes import router as materials_router
from backend.materials.service import MaterialService
from backend.materials.themes import RESUME_THEMES
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import (
    CandidateFacts,
    NamedFact,
    ParentSelection,
    ProjectFact,
    ResumeSelection,
    SourceRef,
    TextFact,
    WorkFact,
    canonical_json,
)
from backend.reviews.input_builder import sha256_text
from backend.sending.repository import ALLOWED_IMAGE_FALLBACK_CODES, SendRepository
from tests.materials.test_interview import _resume
from tests.materials.test_material_retention import _publish
from tests.support.material_fixtures import stage5_database
from tests.support.review_fixtures import facts as base_facts, preferences

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "templates"


def _real_renderer(materials_root: Path) -> ResumeRenderer:
    return ResumeRenderer(
        materials_root=materials_root,
        template_path=ROOT / "templates/resume_v1.html",
        browser=ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
        pdfinfo=ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdfinfo.exe",
        pdftoppm=ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftoppm.exe",
        regular_font=ROOT / "work/environment/fonts/NotoSansCJKsc-Regular.otf",
        bold_font=ROOT / "work/environment/fonts/NotoSansCJKsc-Bold.otf",
    )


# ---------------------------------------------------------------------------
# 15. page_fit.py executive-pine (1.08 scale) auto-tighten preserves theme_id & passes interview.py visibility
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_page_fit_executive_pine_auto_tightens_preserves_theme_and_passes_interview_visibility(
    tmp_path: Path,
) -> None:
    path, jobs = stage5_database(tmp_path, 1)
    src = SourceRef(kind="manual", locator="card2-exec-pine")

    # Build a rich single-page-target profile that overflows 1 page under executive-pine (1.08x) at default 12.6px/1.50/15mm
    work_items = [
        TextFact(
            id=f"w-item-{i}",
            text=f"负责核心交易与数据服务架构演进第{i}项，完成高可用治理、索引优化、自动化回归体系落地与性能压测基线沉淀。",
            source=src,
        )
        for i in range(1, 13)
    ]
    proj_items = [
        TextFact(
            id=f"p-item-{i}",
            text=f"主导离线简历与工作台渲染引擎模块第{i}期迭代，实现页面自适应排布、确定性校验与零外部依赖交付验收。",
            source=src,
        )
        for i in range(1, 11)
    ]
    skill_items = [
        TextFact(id=f"s-item-{i}", text=f"精通 Python / FastAPI / SQLite / Vue3 工程化开发与系统性能调优模块 {i}", source=src)
        for i in range(1, 6)
    ]
    rich_facts = CandidateFacts(
        basic_info=[
            NamedFact(id="b-name", label="姓名", text="虚构高管主题候选人", source=src),
            NamedFact(id="b-phone", label="手机", text="138-0000-0001", source=src),
        ],
        summary=[TextFact(id="sum-1", text="拥有多年全栈后端与本地自动化工作台架构实践经验，注重数据一致性与工程可维护性。", source=src)],
        skills=skill_items,
        work_experiences=[
            WorkFact(
                id="work-rich",
                company="虚构松影科技有限公司",
                position="高级后端架构师",
                time="2022-2026",
                source=src,
                content=work_items,
            )
        ],
        projects=[
            ProjectFact(
                id="proj-rich",
                name="虚构离线工作台引擎",
                role="技术负责人",
                time="2024-2026",
                source=src,
                content=proj_items,
            )
        ],
        education=[TextFact(id="edu-1", text="虚构理工大学 软件工程 本科 2018-2022", source=src)],
        certificates=[TextFact(id="cert-1", text="虚构高级软件工程师证书", source=src)],
    )
    selection = ResumeSelection(
        target_pages="1",
        fixed_skill_ids=["s-item-1", "s-item-2"],
        candidate_skill_ids=["s-item-3", "s-item-4", "s-item-5"],
        work_experiences=[
            ParentSelection(
                id="work-rich",
                fixed=True,
                fixed_content_ids=["w-item-1", "w-item-2", "w-item-3"],
                candidate_content_ids=[f"w-item-{i}" for i in range(4, 13)],
            )
        ],
        projects=[
            ParentSelection(
                id="proj-rich",
                fixed=True,
                fixed_content_ids=["p-item-1", "p-item-2"],
                candidate_content_ids=[f"p-item-{i}" for i in range(3, 11)],
            )
        ],
        project_display_count=1,
        project_item_display_count=10,
        skill_display_count=5,
        work_item_display_count=12,
        display_counts_confirmed=True,
    )
    profiles = ProfileRepository(path)
    cur_fact_id = MaterialRepository(path).latest_profile_version_ids()[0]
    profiles.publish_fact(rich_facts, selection, {"kind": "manual"}, cur_fact_id)

    repo = MaterialRepository(path)
    base_layout = {
        "font_size_px": 13.0,
        "line_height": 1.52,
        "page_margin_mm": 15,
        "theme_id": "executive-pine",
    }
    req = repo.create_request(jobs[0], None, "", layout=base_layout)
    with transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (req["id"],))
    frozen = repo.validate_frozen(req)

    choice = ResumeChoice(
        project_ids=["proj-rich"],
        project_content_ids={"proj-rich": [f"p-item-{i}" for i in range(1, 11)]},
        skill_ids=[f"s-item-{i}" for i in range(1, 6)],
        work_content_ids={"work-rich": [f"w-item-{i}" for i in range(1, 13)]},
    )
    content = {
        "basic_info": [item.model_dump(mode="json") for item in rich_facts.basic_info],
        "summary": [item.model_dump(mode="json") for item in rich_facts.summary],
        "skills": [item.model_dump(mode="json") for item in rich_facts.skills],
        "work_experiences": [item.model_dump(mode="json") for item in rich_facts.work_experiences],
        "projects": [item.model_dump(mode="json") for item in rich_facts.projects],
        "education": [item.model_dump(mode="json") for item in rich_facts.education],
        "certificates": [item.model_dump(mode="json") for item in rich_facts.certificates],
    }

    renderer = _real_renderer(path.parent.parent / "materials")
    version_id = f"r_pine_{uuid.uuid4().hex[:8]}"
    final_vid, final_content, artifact = run_page_fit(
        renderer,
        req["id"],
        version_id,
        content,
        choice,
        frozen,
        base_layout,
    )

    page_fit = artifact["page_fit"]
    assert page_fit["auto_tightened"] is True
    assert page_fit["actual_pages"] == 1
    assert page_fit["applied_layout"]["theme_id"] == "executive-pine"

    repo.publish_resume(req["id"], final_content, artifact, None, version_id=final_vid)
    repo.publish_greeting(req["id"], final_vid, "虚构招呼语", [], "ready", "manual", None)
    repo.finish(req["id"], 0)

    # Must pass interview.py strict template-hash & HTML visibility verification cleanly
    prepared = prepare_interview(path, TEMPLATES, jobs[0], final_vid, "simulation", "standard", 30)
    assert "虚构高管主题候选人" in prepared["interview_text"]
    assert "虚构离线工作台引擎" in prepared["interview_text"]


# ---------------------------------------------------------------------------
# 16. presentation.py 4-theme XSS / style / url() escaping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("theme_id", tuple(RESUME_THEMES.keys()))
def test_presentation_all_four_themes_escape_script_style_and_url_injection(theme_id: str) -> None:
    payload_xss = '<script>alert("xss")</script>'
    payload_style = '" style="display:none;background:url(javascript:alert(1))'
    payload_attr = '" onmouseover="alert(2)'

    malicious_facts = {
        "basic_info": [
            {"id": "bi-name", "label": "姓名", "text": f"候选人{payload_xss}", "source": {"kind": "manual"}},
            {"id": "bi-extra", "label": f"标签{payload_attr}", "text": f"值{payload_style}", "show_in_header": True, "source": {"kind": "manual"}},
        ],
        "summary": [{"id": "sum-1", "text": f"简介 {payload_xss} {payload_style}", "source": {"kind": "manual"}}],
        "skills": [{"id": "sk-1", "text": f"技能 {payload_xss} url(https://evil.test/x.png)", "source": {"kind": "manual"}}],
        "work_experiences": [
            {
                "id": "w-1",
                "company": f"公司{payload_xss}",
                "position": f"岗位{payload_attr}",
                "time": f"2025{payload_style}",
                "content": [{"id": "wc-1", "text": f"内容 {payload_xss} {payload_style}", "source": {"kind": "manual"}}],
            }
        ],
        "projects": [
            {
                "id": "p-1",
                "name": f"项目{payload_xss}",
                "role": f"角色{payload_attr}",
                "time": "2026",
                "tech_stack": f"技术栈：{payload_xss} {payload_style}",
                "content": [{"id": "pc-1", "text": f"成果 {payload_xss}", "source": {"kind": "manual"}}],
            }
        ],
        "education": [{"id": "edu-1", "text": f"大学 {payload_xss}", "source": {"kind": "manual"}}],
        "certificates": [{"id": "cert-1", "text": f"证书 {payload_style}", "source": {"kind": "manual"}}],
    }

    rendered = render_master_preview_html(malicious_facts, theme_id=theme_id)
    assert "<script>" not in rendered.lower()
    assert 'onmouseover="alert' not in rendered.lower()
    assert 'style="display:none;background:url(javascript:' not in rendered.lower()
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in rendered
    assert "&quot; style=&quot;display:none;background:url(javascript:alert(1))" in rendered


# ---------------------------------------------------------------------------
# 17. interview.py image-to-text fallback send allowed vs disallowed 409
# ---------------------------------------------------------------------------


def _insert_send_task_with_steps(
    path: Path,
    job_id: int,
    resume_id: str,
    *,
    image_steps: list[tuple[str, str]],
    text_status: str = "success",
    task_suffix: str = "",
) -> None:
    pages = [{"sha256": f"{idx:064x}"} for idx in range(1, len(image_steps) + 1)]
    snapshot = {
        "job_id": job_id,
        "resume_version_id": resume_id,
        "send_images": True,
        "pages": pages,
    }
    raw = canonical_json(snapshot)
    tid = f"send-{resume_id}{task_suffix}"
    with transaction(path) as cx:
        greeting_id = cx.execute(
            "SELECT id FROM greeting_versions WHERE resume_version_id=?",
            (resume_id,),
        ).fetchone()[0]
        cx.execute(
            """INSERT INTO send_tasks(
                id,batch_id,job_id,resume_version_id,greeting_version_id,
                snapshot_json,snapshot_sha256,status,approved_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,'sent','fixture','fixture')""",
            (tid, f"batch-{tid}", job_id, resume_id, greeting_id, raw, sha256_text(raw)),
        )
        for ordinal, ((status, error_code), page) in enumerate(zip(image_steps, pages), start=1):
            cx.execute(
                "INSERT INTO send_steps(task_id,ordinal,kind,content_sha256,status,error_code) "
                "VALUES(?,?,'image',?,?,?)",
                (tid, ordinal, page["sha256"], status, error_code),
            )
        cx.execute(
            "INSERT INTO send_steps(task_id,ordinal,kind,content_sha256,status,error_code) "
            "VALUES(?,?,'text',?,?,'')",
            (tid, len(image_steps) + 1, "b" * 64, text_status),
        )


@pytest.mark.parametrize("fallback_code", sorted(ALLOWED_IMAGE_FALLBACK_CODES))
def test_interview_fallback_text_send_does_not_raise_409_while_disallowed_error_raises_409(
    tmp_path: Path, fallback_code: str
) -> None:
    path, jobs = stage5_database(tmp_path, 2)
    _, resume_ok = _resume(path, jobs[0], "降级纯文字简历")
    _insert_send_task_with_steps(
        path,
        jobs[0],
        resume_ok["id"],
        image_steps=[("failed", fallback_code), ("failed", fallback_code)],
        text_status="success",
    )

    opts = resume_options(path, jobs[0])
    assert opts["resumes"][0]["has_image_send_record"] is False
    assert opts["resumes"][0]["send_note"] == "未记录简历发送"

    prepared = prepare_interview(path, TEMPLATES, jobs[0], resume_ok["id"], "simulation", "standard", 30)
    assert prepared["has_image_send_record"] is False
    assert "降级纯文字简历" in prepared["interview_text"]

    # Disallowed error_code on failed image step MUST still raise SEND_IMAGE_EVIDENCE_DRIFT
    _, resume_bad = _resume(path, jobs[1], "异常失败简历")
    _insert_send_task_with_steps(
        path,
        jobs[1],
        resume_bad["id"],
        image_steps=[("failed", "UNKNOWN_UPLOAD_CRASH")],
        text_status="success",
    )
    with pytest.raises(MaterialIntegrityError, match="SEND_IMAGE_EVIDENCE_DRIFT"):
        resume_options(path, jobs[1])


def test_interview_fallback_missing_text_success_still_raises_409(tmp_path: Path) -> None:
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "缺文字成功步简历")
    _insert_send_task_with_steps(
        path,
        jobs[0],
        resume["id"],
        image_steps=[("failed", "IMAGE_INPUT_MISSING")],
        text_status="failed",
    )
    with pytest.raises(MaterialIntegrityError, match="SEND_IMAGE_EVIDENCE_DRIFT"):
        prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "standard", 30)


# ---------------------------------------------------------------------------
# 18. materials/service.py cleanup_job protects paused send task & interview record resume
# ---------------------------------------------------------------------------


def test_cleanup_job_protects_paused_send_task_and_interview_record_bound_resume(tmp_path: Path) -> None:
    path, jobs = stage5_database(tmp_path, 1)
    root = tmp_path / "materials"
    root.mkdir()
    repo = MaterialRepository(path)

    # Publish v0 (unprotected) and v1, approve v1 as latest send_task and mark it paused BEFORE publishing v2/v3
    _, v0_res, _, v0_dir = _publish(repo, root, jobs[0])
    _, v1_res, v1_greet, v1_dir = _publish(repo, root, jobs[0])

    send = SendRepository(path)
    snaps = send.prepare(
        [{"job_id": jobs[0], "resume_version_id": v1_res["id"], "greeting_version_id": v1_greet["id"], "send_images": True}],
        SimpleNamespace(verify_artifact=lambda *_: None),
    )
    paused_task = send.approve("batch-paused-protect", snaps)[0]
    with transaction(path) as cx:
        cx.execute("UPDATE send_tasks SET status='paused' WHERE id=?", (paused_task["id"],))

    # Publish v2 (bound to job_interview_records) and v3 (latest)
    _, v2_res, _, v2_dir = _publish(repo, root, jobs[0])
    _, v3_res, _, v3_dir = _publish(repo, root, jobs[0])

    create_interview_record(
        path,
        jobs[0],
        round_name="技术一面",
        resume_version_id=v2_res["id"],
    )

    svc = MaterialService(repo, SimpleNamespace(root=root), execution_lock=threading.Lock())  # type: ignore[arg-type]
    svc.cleanup_job(jobs[0])

    # v0 was cleaned; v1 (paused send), v2 (interview record), and v3 (latest) are ALL protected!
    assert not any(p.is_file() for p in v0_dir.iterdir())
    assert all(p.exists() for p in (v1_dir / "resume.html", v1_dir / "resume.pdf", v1_dir / "page-1.png"))
    assert all(p.exists() for p in (v2_dir / "resume.html", v2_dir / "resume.pdf", v2_dir / "page-1.png"))
    assert all(p.exists() for p in (v3_dir / "resume.html", v3_dir / "resume.pdf", v3_dir / "page-1.png"))

    with connect(path) as cx:
        a0 = json.loads(cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (v0_res["id"],)).fetchone()[0])
        a1 = json.loads(cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (v1_res["id"],)).fetchone()[0])
        a2 = json.loads(cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (v2_res["id"],)).fetchone()[0])
    assert a0["cleanup"]["status"] == "cleaned"
    assert "cleanup" not in a1
    assert "cleanup" not in a2


# ---------------------------------------------------------------------------
# 19. regenerate_greeting passes ingest_mode on both branches & maps unexpected exception to 409
# ---------------------------------------------------------------------------


def test_regenerate_greeting_passes_ingest_mode_both_branches_and_maps_unexpected_error_to_409(
    tmp_path: Path,
) -> None:
    path, _ = stage5_database(tmp_path, 0)
    manual = ingest_manual_job(
        path,
        ManualJobIngestRequest(
            jd_text="岗位职责：负责 Python 后端服务与 SQLite 数据层开发，编写离线单元测试并验收。",
            title="Python 后端工程师",
            company="虚构手录科技",
        ),
    )
    job_id = manual["job"]["job_id"]
    repo = MaterialRepository(path)
    req = repo.create_request(job_id, None, "", request_kind="greeting")
    with transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (req["id"],))
    g1 = repo.publish_greeting(req["id"], None, "虚构初版招呼语", ["skill-v1"], "ready", "fake", None)
    repo.finish(req["id"], 0)

    seen_ingest_modes: list[str] = []
    should_crash = {"flag": False}

    class _SpyAdapter:
        def generate(self, invocation: MaterialInvocation) -> str:
            seen_ingest_modes.append(invocation.ingest_mode)
            if should_crash["flag"]:
                raise RuntimeError("UNEXPECTED_NETWORK_DECODE_BUG")
            return FixtureMaterialAdapter().generate(invocation)

    svc = MaterialService(repo, SimpleNamespace(template=TEMPLATES / "resume_v1.html", root=None), _SpyAdapter())  # type: ignore[arg-type]

    # Branch 1 (original request, profile unchanged): passes ingest_mode="manual"
    g2 = svc.regenerate_greeting(req["id"], None, g1["id"])
    assert g2["id"] != g1["id"]
    assert seen_ingest_modes == ["manual"]

    # Branch 1 unexpected exception -> MaterialIntegrityError -> HTTP 409 (never HTTP 500)
    should_crash["flag"] = True
    api = FastAPI()
    api.add_exception_handler(ApiProblem, lambda _, exc: problem_response(exc.code, exc.message, exc.status))
    api.include_router(materials_router)
    api.state.material_service = svc
    api.state.adapter_mode = "fixture"
    with TestClient(api) as client:
        resp = client.post(
            "/api/materials/greetings/regenerate",
            json={
                "request_id": req["id"],
                "resume_version_id": None,
                "expected_current_greeting_id": g2["id"],
            },
        )
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "UNEXPECTED_NETWORK_DECODE_BUG"

    # Branch 2 (profile updated -> fresh greeting request): also passes ingest_mode="manual"
    should_crash["flag"] = False
    seen_ingest_modes.clear()
    profiles = ProfileRepository(path)
    cur_fact_id = repo.latest_profile_version_ids()[0]
    updated_facts = base_facts("v2")
    profiles.publish_fact(
        updated_facts,
        ResumeSelection(
            projects=[ParentSelection(id="project-v2", fixed=True, fixed_content_ids=["project-item-v2"])],
            fixed_skill_ids=["skill-v2"],
            work_experiences=[ParentSelection(id="work-v2", fixed_content_ids=["work-item-v2"])],
            project_display_count=1,
            project_item_display_count=1,
            skill_display_count=1,
            work_item_display_count=1,
            display_counts_confirmed=True,
        ),
        {"kind": "manual"},
        cur_fact_id,
    )
    g3 = svc.regenerate_greeting(req["id"], None, g2["id"])
    assert g3["request_id"] != req["id"]
    assert seen_ingest_modes == ["manual"]


# ---------------------------------------------------------------------------
# 20. interview_records.py filters intro sentences & bold disclaimer tail notes
# ---------------------------------------------------------------------------


def test_interview_records_extract_filters_colon_intro_explanatory_text_and_bold_tail_notes() -> None:
    debrief = """
### 暴露短板清单（便于回填档案）
以下是本轮面试中暴露出的核心薄弱点，建议下一轮重点强化：
- 缺少 Kubernetes 生产排障案例
- SQLite WAL 锁竞争机制表述不够准确
以上两点属于高频深挖方向，建议结合真实项目复盘准备量化数据。

**注**：以上评估仅基于本轮模拟问答，严禁虚构经历。
- 尾注下的无关建议条目不应被提取

**正向信号**：
- 整体逻辑清晰
"""
    assert extract_exposed_gaps(debrief) == [
        "缺少 Kubernetes 生产排障案例",
        "SQLite WAL 锁竞争机制表述不够准确",
    ]

    for label in ("**注意**：", "**说明**：", "**提示**：", "**免责声明**：", "> **注**："):
        sample = f"""
### 短板清单
本轮需补齐如下:
1. 缺少高并发缓存穿透治理案例
{label}本复盘仅供参考，请勿照搬。
- 尾注后列表项应被忽略
"""
        assert extract_exposed_gaps(sample) == ["缺少高并发缓存穿透治理案例"]


# ---------------------------------------------------------------------------
# 21. closed / paused offer jobs still allow interview records CRUD
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("availability", ["closed", "paused"])
def test_closed_and_paused_offer_jobs_still_allow_interview_records_crud(
    tmp_path: Path, availability: str
) -> None:
    path, jobs = stage5_database(tmp_path, 1)
    job_id = jobs[0]
    with transaction(path) as cx:
        cx.execute(
            """INSERT INTO job_followup_status_versions(job_id,status,previous_status,source,note,created_at)
            VALUES(?, 'offer', 'interviewable', 'manual', '已发 Offer', '2026-12-26T12:00:00+08:00')""",
            (job_id,),
        )
        cx.execute("UPDATE jobs SET availability=? WHERE id=?", (availability, job_id))

    created = create_interview_record(
        path,
        job_id,
        round_name="终面复盘",
        notes_text="谈薪与入职时间确认",
        exposed_gaps=["系统容量预估不够细"],
    )
    assert created["job_id"] == job_id
    assert len(list_interview_records(path, job_id)) == 1

    updated = update_interview_record(
        path,
        job_id,
        created["id"],
        round_name="终面复盘（已定级）",
        notes_text="补充团队架构说明",
        exposed_gaps=["容量预估细化"],
    )
    assert updated["round_name"] == "终面复盘（已定级）"
    assert updated["exposed_gaps"] == ["容量预估细化"]

    deleted = delete_interview_record(path, job_id, created["id"])
    assert deleted == {"deleted": True, "id": created["id"], "job_id": job_id}
    assert list_interview_records(path, job_id) == []
