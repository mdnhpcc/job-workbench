from __future__ import annotations

from pathlib import Path
import hashlib
import json
import re
import uuid

import pytest

from backend.db import transaction
from backend.materials.interview import prepare_interview, resume_options
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.renderer import build_resume_markup
from backend.preparation.service import PreparationService
from backend.profiles.schemas import CandidateFacts, canonical_json, payload_hash
from backend.reviews.input_builder import sha256_text
from tests.support.material_fixtures import stage5_database


TEMPLATES = Path(__file__).resolve().parents[2] / "templates"


def _resume(path: Path, job_id: int, label: str):
    repo = MaterialRepository(path)
    request = repo.create_request(job_id, None, "")
    content = {"basic_info": [{"id": "basic-v1", "label": "姓名", "text": label}],
               "skills": [{"id": "skill-v1", "text": f"{label} 实践"}],
               "work_experiences": [], "projects": [], "education": [], "certificates": []}
    with transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (request["id"],))
    resume_id = "r" + uuid.uuid4().hex[:8]
    html_path = path.parent.parent / "materials" / request["id"] / resume_id / "resume.html"
    html_path.parent.mkdir(parents=True)
    html = f"<html><head><title>隐藏标题</title><style>.x{{display:none}}</style></head><body><header>姓名 {label}</header><section><h2>专业技能</h2><li>{label} 实践</li></section></body></html>"
    data = html.encode("utf-8")
    html_path.write_bytes(data)
    artifact = {"html": {"path": str(html_path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}}
    resume = repo.publish_resume(request["id"], content, artifact, None, version_id=resume_id)
    repo.publish_greeting(request["id"], resume["id"], "虚构招呼语", [], "ready", "manual", None)
    repo.finish(request["id"], 0)
    return request, resume


def _replace_html(path: Path, resume_id: str, html: str) -> None:
    data = html.encode("utf-8")
    with transaction(path) as cx:
        row = cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (resume_id,)).fetchone()
        artifact = json.loads(row[0])
        Path(artifact["html"]["path"]).write_bytes(data)
        artifact["html"].update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        raw = canonical_json(artifact)
        cx.execute("UPDATE resume_versions SET artifact_json=?,artifact_sha256=? WHERE id=?", (raw, sha256_text(raw), resume_id))


def _send(path: Path, job_id: int, resume_id: str, *, images: bool):
    snapshot = {"job_id": job_id, "resume_version_id": resume_id, "send_images": images,
                "pages": [{"sha256": "a" * 64}] if images else []}
    raw = canonical_json(snapshot)
    with transaction(path) as cx:
        greeting_id = cx.execute("SELECT id FROM greeting_versions WHERE resume_version_id=?", (resume_id,)).fetchone()[0]
        cx.execute("""INSERT INTO send_tasks(id,batch_id,job_id,resume_version_id,greeting_version_id,snapshot_json,snapshot_sha256,status,approved_at,updated_at)
            VALUES(?,?,?,?,?,?,?,'sent','fixture','fixture')""",
            ("send-" + resume_id, "batch-" + resume_id, job_id, resume_id, greeting_id, raw, sha256_text(raw)))
        cx.execute("INSERT INTO send_steps(task_id,ordinal,kind,content_sha256,status) VALUES(?,1,?,?, 'success')",
                   ("send-" + resume_id, "image" if images else "text", "a" * 64))
        if images:
            cx.execute("INSERT INTO send_steps(task_id,ordinal,kind,content_sha256,status) VALUES(?,2,'text',?,'success')",
                       ("send-" + resume_id, "b" * 64))


def test_historical_resume_jd_latest_facts_and_read_only(tmp_path):
    path, jobs = stage5_database(tmp_path, 2)
    historical, old = _resume(path, jobs[0], "历史简历")
    _send(path, jobs[0], old["id"], images=True)
    _, new = _resume(path, jobs[0], "最新简历")
    latest_facts = CandidateFacts.model_validate({"skills": [{"id": "fact-new", "text": "本次保存的新事实 {{DURATION}}", "source": {"kind": "manual", "locator": "fixture"}}]})
    with transaction(path) as cx:
        cx.execute("INSERT INTO candidate_fact_versions(id,schema_version,payload_json,payload_sha256,source_json,created_at) VALUES(?,1,?,?,?,'fixture')",
                   ("facts-new", canonical_json(latest_facts), payload_hash(latest_facts), "{}"))
        card = {"title": "新版专有岗位", "city": "广州", "salary": "20-30K", "experience": "不限", "education": "本科", "company": "虚构新版公司", "employment_type": "full_time"}
        raw_jd = "职位描述\n新版专有岗位\n城市：广州\n薪资：20-30K\n岗位职责\n1. 负责新版专有服务。\n岗位要求\n1. 熟悉新版专有技术。\n福利待遇\n双休。\n公司：虚构新版公司"
        payload, source_hash, metadata, metadata_hash = PreparationService._build(raw_jd, card)
        detail_id = cx.execute("INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at) VALUES(?,?,?,?, 'fixture','fixture')", (jobs[0], source_hash, metadata, raw_jd)).lastrowid
        prep_id = PreparationService._preparation_id(cx, detail_id=detail_id, source_hash=source_hash, metadata_hash=metadata_hash, payload_json=payload)
        cx.execute("UPDATE jobs SET current_detail_version_id=?,current_preparation_id=? WHERE id=?", (detail_id, prep_id, jobs[0]))
    before = path.read_bytes()
    options = resume_options(path, jobs[0])
    assert options["preferred_resume_version_id"] == old["id"]
    assert options["resumes"][1]["send_note"] == "已附带简历页图发送"
    assert options["resumes"][0]["resume_version_id"] == new["id"]
    result = prepare_interview(path, TEMPLATES, jobs[0], old["id"], "simulation", "intensive", 30)
    assert result["fact_version_id"] == "facts-new"
    assert result["resume_version_id"] == old["id"]
    assert result["shared_jd_preparation_id"] == historical["preparation_id"]
    assert result["has_image_send_record"] is True
    assert result["send_note"] == "已附带简历页图发送"
    assert "历史简历" in result["interview_text"] and "最新简历" not in result["interview_text"]
    assert "新版专有岗位" not in result["interview_text"]
    assert "本次保存的新事实" not in result["interview_text"]
    assert "本次保存的新事实 {{DURATION}}" in result["debrief_text"]
    assert "隐藏标题" not in result["interview_text"]
    assert "本次保存的新事实" not in result["interview_text"]
    assert "30 分钟" in result["interview_text"]
    assert path.read_bytes() == before
    with pytest.raises(MaterialIntegrityError, match="RESUME_JOB_OR_STATUS_INVALID"):
        prepare_interview(path, TEMPLATES, jobs[1], old["id"], "simulation", "intensive", 30)


def test_text_only_send_is_not_resume_evidence_and_settings_fail_closed(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    _, old = _resume(path, jobs[0], "仅文字")
    _send(path, jobs[0], old["id"], images=False)
    options = resume_options(path, jobs[0])
    assert options["resumes"][0]["send_note"] == "未记录简历发送"
    result = prepare_interview(path, TEMPLATES, jobs[0], old["id"], "training", "standard", 15)
    assert "训练面试" in result["interview_text"] and "标准追问" in result["interview_text"]
    assert "15 分钟" in result["interview_text"]
    with pytest.raises(MaterialIntegrityError, match="INTERVIEW_SETTINGS_INVALID"):
        prepare_interview(path, TEMPLATES, jobs[0], old["id"], "simulation", "intensive", 20)
    with transaction(path) as cx:
        cx.execute("UPDATE resume_versions SET content_json='{}' WHERE id=?", (old["id"],))
    with pytest.raises(MaterialIntegrityError, match="RESUME_VERSION_HASH_DRIFT"):
        prepare_interview(path, TEMPLATES, jobs[0], old["id"], "simulation", "intensive", 30)


def test_html_is_authoritative_and_hidden_content_is_excluded(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "结构化字段")
    _replace_html(path, resume["id"], "<html><head><title>隐藏标题</title></head><body><p>实际 HTML 可见内容 {{MODE}}</p><p hidden>隐藏属性</p><p style='display:none'>隐藏样式</p><script>隐藏脚本</script><p aria-hidden='true'>隐藏辅助内容</p></body></html>")
    result = prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)
    assert "实际 HTML 可见内容 {{MODE}}" in result["interview_text"]
    assert "结构化字段" not in result["interview_text"]
    assert all(item not in result["interview_text"] for item in ("隐藏标题", "隐藏属性", "隐藏样式", "隐藏脚本", "隐藏辅助内容"))


def test_actual_template_keeps_adjacent_basic_fields_separate(tmp_path):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "结构化字段")
    content = {"basic_info": [{"id": "name", "label": "姓名", "text": "虚构甲"},
                              {"id": "phone", "label": "电话", "text": "虚构号码123"}],
               "skills": [], "work_experiences": [], "projects": [], "education": [], "certificates": []}
    template = (TEMPLATES / "resume_v1.html").read_text(encoding="utf-8")
    html = template.replace("{{LAYOUT_CSS}}", ":root{--body-size:12px;--body-leading:1.3;--page-margin:12mm}").replace("{{RESUME_BODY}}", build_resume_markup(content))
    _replace_html(path, resume["id"], html)
    text = prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)["interview_text"]
    assert re.search(r"虚构甲\s+电话：虚构号码123", text)
    assert "虚构甲电话" not in text


@pytest.mark.parametrize("rule", ["display: none", "visibility: hidden"])
def test_stylesheet_hidden_class_excludes_node_and_descendants(tmp_path, rule):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "结构化字段")
    html = ("<html><head><style>.masked { " + rule + "; }</style></head><body>"
            "<p>可见首段</p><section class='masked'><p>隐藏父节点</p><span>隐藏子节点</span></section>"
            "<p>可见末段</p></body></html>")
    _replace_html(path, resume["id"], html)
    text = prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)["interview_text"]
    assert "可见首段\n可见末段" in text
    assert "隐藏父节点" not in text and "隐藏子节点" not in text


@pytest.mark.parametrize("style,markup", [
    (":root{--hide:none}.masked{display:var(--hide)}", "<p class='masked'>隐藏事实</p>"),
    (":root{--hide:hidden}.masked{visibility:var(--hide)}", "<p class='masked'>隐藏事实</p>"),
    (".masked{display:inherit}", "<p class='masked'>待判事实</p>"),
    ("@media print{.masked{display:none}}", "<p class='masked'>打印隐藏事实</p>"),
    ("", "<p style='display:var(--hide)'>隐藏事实</p>"),
    ("", "<p style='content-visibility:hidden'>隐藏事实</p>"),
])
def test_unresolved_visibility_fails_closed(tmp_path, style, markup):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "结构化字段")
    html = f"<html><head><style>{style}</style></head><body><p>可见首段</p>{markup}</body></html>"
    _replace_html(path, resume["id"], html)
    with pytest.raises(MaterialIntegrityError, match="RESUME_HTML_VISIBILITY_UNSUPPORTED"):
        prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)


@pytest.mark.parametrize("style,markup", [
    (".masked{clip-path:inset(100%)}", "<p class='masked'>隐藏事实</p>"),
    ("", "<p style='clip-path:inset(100%)'>隐藏事实</p>"),
    (".masked{filter:opacity(0)}", "<p class='masked'>隐藏事实</p>"),
    ("", "<p style='color:transparent'>隐藏事实</p>"),
    ("", "<p style='font-size:0'>隐藏事实</p>"),
])
def test_unknown_or_unsafe_css_fails_closed(tmp_path, style, markup):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "结构化字段")
    html = f"<html><head><style>{style}</style></head><body><p>可见首段</p>{markup}</body></html>"
    _replace_html(path, resume["id"], html)
    with pytest.raises(MaterialIntegrityError, match="RESUME_HTML_VISIBILITY_UNSUPPORTED"):
        prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)


@pytest.mark.parametrize("failure", ["missing", "tampered", "empty", "outside"])
def test_html_integrity_and_visible_body_fail_closed(tmp_path, failure):
    path, jobs = stage5_database(tmp_path, 1)
    _, resume = _resume(path, jobs[0], "原始简历")
    with transaction(path) as cx:
        row = cx.execute("SELECT artifact_json FROM resume_versions WHERE id=?", (resume["id"],)).fetchone()
        artifact = json.loads(row[0])
    html_path = Path(artifact["html"]["path"])
    if failure == "missing":
        html_path.unlink()
    elif failure == "tampered":
        html_path.write_text("<body>篡改内容</body>", encoding="utf-8")
    elif failure == "empty":
        _replace_html(path, resume["id"], "<html><head>标题</head><body><p hidden>不可见</p></body></html>")
    else:
        artifact["html"]["path"] = str(tmp_path / "outside.html")
        raw = canonical_json(artifact)
        with transaction(path) as cx:
            cx.execute("UPDATE resume_versions SET artifact_json=?,artifact_sha256=? WHERE id=?", (raw, sha256_text(raw), resume["id"]))
    with pytest.raises(MaterialIntegrityError, match="RESUME_BODY_EMPTY" if failure == "empty" else "RESUME_HTML_INTEGRITY_FAILED"):
        prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)


@pytest.mark.parametrize("field", ["parser_version", "cleaning_version", "redaction_version", "schema_version"])
@pytest.mark.parametrize("invalid_version", ["legacy-v0", "unknown-v9"])
def test_historical_preparation_contract_version_drift_fails_closed(tmp_path, field, invalid_version):
    path, jobs = stage5_database(tmp_path, 1)
    request, resume = _resume(path, jobs[0], "历史简历")
    valid = prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)
    assert valid["shared_jd_preparation_id"] == request["preparation_id"]
    assert valid["interview_text"] and valid["debrief_text"]
    with transaction(path) as cx:
        cx.execute(f"UPDATE shared_jd_preparations SET {field}=? WHERE id=?", (invalid_version, request["preparation_id"]))
    before = path.read_bytes()
    with pytest.raises(MaterialIntegrityError, match="INTERVIEW_PREPARATION_VERSION_DRIFT"):
        prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)
    assert path.read_bytes() == before


def test_manual_followup_bound_resume_is_recognized_in_interview_options_and_prepare(tmp_path):
    from backend.sending.repository import SendRepository

    path, jobs = stage5_database(tmp_path, 1)
    _, submitted = _resume(path, jobs[0], "手动投递简历")
    SendRepository(path).followup(jobs[0], "awaiting_reply", 0, resume_version_id=submitted["id"])
    # Create a newer unsubmitted draft after the manually submitted resume
    _, newer_draft = _resume(path, jobs[0], "较新未投草稿")

    options = resume_options(path, jobs[0])
    assert options["preferred_resume_version_id"] == submitted["id"]
    by_id = {item["resume_version_id"]: item for item in options["resumes"]}
    assert by_id[submitted["id"]]["has_image_send_record"] is False
    assert by_id[submitted["id"]]["has_manual_apply_record"] is True
    assert by_id[submitted["id"]]["is_submitted"] is True
    assert by_id[submitted["id"]]["send_note"] == "已记录手动投递使用"
    assert by_id[newer_draft["id"]]["has_manual_apply_record"] is False
    assert by_id[newer_draft["id"]]["is_submitted"] is False
    assert by_id[newer_draft["id"]]["send_note"] == "未记录简历发送"

    prepared = prepare_interview(path, TEMPLATES, jobs[0], submitted["id"], "simulation", "standard", 30)
    assert prepared["has_image_send_record"] is False
    assert prepared["has_manual_apply_record"] is True
    assert prepared["is_submitted"] is True
    assert prepared["send_note"] == "已记录手动投递使用"
    assert "手动投递简历" in prepared["interview_text"]


def _insert_review_item(
    path: Path,
    job_id: int,
    *,
    batch_id: str,
    status: str = "success",
    jd_hard_gaps_json: str | None = None,
    finished_at: str = "2026-12-25T10:00:00+08:00",
) -> None:
    zero_sha = "0" * 64
    with transaction(path) as cx:
        job = cx.execute("SELECT current_detail_version_id, current_preparation_id FROM jobs WHERE id=?", (job_id,)).fetchone()
        fact_id = cx.execute("SELECT id FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()[0]
        pref_id = cx.execute("SELECT id FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()[0]
        policy = cx.execute("SELECT id FROM scoring_policy_versions LIMIT 1").fetchone()
        if policy is None:
            cx.execute(
                "INSERT INTO scoring_policy_versions(id,payload_json,payload_sha256,created_at) VALUES(?,?,?,?)",
                ("pol-1", "{}", sha256_text("{}"), finished_at),
            )
            policy_id = "pol-1"
        else:
            policy_id = str(policy[0])
        cx.execute(
            "INSERT INTO review_batches(id,mode,selection_snapshot_json,selection_snapshot_sha256,concurrency_limit,status,created_at,finished_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (batch_id, "fake", "[]", sha256_text("[]"), 1, "completed", finished_at, finished_at),
        )
        cx.execute(
            "INSERT INTO review_items("
            "batch_id,job_id,preparation_id,detail_version_id,fact_version_id,preference_version_id,"
            "starting_policy_id,completion_policy_id,reviewer_contract_version,input_schema_version,"
            "output_schema_version,prompt_sha256,validation_version,input_payload_json,input_sha256,"
            "status,output_sha256,jd_hard_gaps_json,created_at,finished_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                batch_id,
                job_id,
                job[1],
                job[0],
                fact_id,
                pref_id,
                policy_id,
                policy_id,
                "v1",
                "v1",
                "v1",
                zero_sha,
                "v1",
                "{}",
                sha256_text("{}"),
                status,
                zero_sha if status == "success" else None,
                jd_hard_gaps_json,
                finished_at,
                finished_at,
            ),
        )


def test_jd_hard_gaps_options_and_opt_in_injection(tmp_path: Path):
    path, jobs = stage5_database(tmp_path, 2)
    _, resume = _resume(path, jobs[0], "缺口测试简历")

    # Job without review_items returns empty safely
    opts_none = resume_options(path, jobs[0])
    assert opts_none["jd_hard_gaps"] == []
    assert opts_none["has_jd_hard_gaps"] is False

    # Older success review with one gap, newer failed review (ignored), newest success with duplicates & blanks
    _insert_review_item(
        path,
        jobs[0],
        batch_id="batch-old",
        status="success",
        jd_hard_gaps_json=json.dumps(["旧缺口"], ensure_ascii=False),
        finished_at="2026-12-25T09:00:00+08:00",
    )
    _insert_review_item(
        path,
        jobs[0],
        batch_id="batch-new",
        status="success",
        jd_hard_gaps_json=json.dumps(["  缺乏 Kubernetes 生产经验  ", "", "缺乏高并发分库分表", "缺乏 Kubernetes 生产经验"], ensure_ascii=False),
        finished_at="2026-12-25T10:00:00+08:00",
    )
    _insert_review_item(
        path,
        jobs[0],
        batch_id="batch-failed",
        status="failed",
        jd_hard_gaps_json=json.dumps(["失败批次不应出现"], ensure_ascii=False),
        finished_at="2026-12-25T11:00:00+08:00",
    )

    opts = resume_options(path, jobs[0])
    assert opts["has_jd_hard_gaps"] is True
    assert opts["jd_hard_gaps"] == ["缺乏 Kubernetes 生产经验", "缺乏高并发分库分表"]

    # Default (include_jd_hard_gaps=False) must NOT inject gaps
    res_default = prepare_interview(path, TEMPLATES, jobs[0], resume["id"], "simulation", "intensive", 30)
    assert "JD 硬缺口" not in res_default["interview_text"]
    assert "缺乏 Kubernetes 生产经验" not in res_default["interview_text"]

    # Opt-in injects into ## 7. 本轮补充背景 and prefixes extra_context cleanly
    res_opt_in = prepare_interview(
        path,
        TEMPLATES,
        jobs[0],
        resume["id"],
        "simulation",
        "intensive",
        30,
        extra_context="深挖 SQLite 事务边界",
        include_jd_hard_gaps=True,
    )
    assert "## 7. 本轮补充背景" in res_opt_in["interview_text"]
    assert "- 补充关注重点：深挖 SQLite 事务边界" in res_opt_in["interview_text"]
    assert "- 精筛识别的 JD 硬缺口（供重点考察应对与补救思路）：缺乏 Kubernetes 生产经验；缺乏高并发分库分表" in res_opt_in["interview_text"]
    assert "失败批次不应出现" not in res_opt_in["interview_text"]
    assert "旧缺口" not in res_opt_in["interview_text"]

    # Empty list returns has_jd_hard_gaps False
    _, resume_empty = _resume(path, jobs[1], "空缺口简历")
    _insert_review_item(
        path,
        jobs[1],
        batch_id="batch-empty",
        status="success",
        jd_hard_gaps_json="[]",
        finished_at="2026-12-25T10:00:00+08:00",
    )
    opts_empty = resume_options(path, jobs[1])
    assert opts_empty["jd_hard_gaps"] == []
    assert opts_empty["has_jd_hard_gaps"] is False
    res_empty = prepare_interview(
        path, TEMPLATES, jobs[1], resume_empty["id"], "simulation", "standard", 15, include_jd_hard_gaps=True,
    )
    assert "JD 硬缺口" not in res_empty["interview_text"]


@pytest.mark.slow
@pytest.mark.parametrize("theme_id", ("ink-compact", "modern-slate", "executive-pine"))
@pytest.mark.parametrize("visual_v2", (True, False))
def test_new_themes_real_chromium_render_prepare_interview_and_reject_tampering(tmp_path: Path, theme_id: str, visual_v2: bool):
    from backend.materials.renderer import ResumeRenderer

    root = Path(__file__).resolve().parents[2]
    renderer = ResumeRenderer(
        materials_root=tmp_path / "materials",
        template_path=root / "templates/resume_v1.html",
        browser=root / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
        pdfinfo=root / "work/environment/poppler/poppler-26.09.0/Library/bin/pdfinfo.exe",
        pdftoppm=root / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftoppm.exe",
        regular_font=root / "work/environment/fonts/NotoSansCJKsc-Regular.otf",
        bold_font=root / "work/environment/fonts/NotoSansCJKsc-Bold.otf",
    )
    path, jobs = stage5_database(tmp_path, 1)
    repo = MaterialRepository(path)
    layout = {"font_size_px": 12.2, "line_height": 1.44, "page_margin_mm": 12, "theme_id": theme_id}
    request = repo.create_request(jobs[0], None, "", layout=layout)
    with transaction(path) as cx:
        cx.execute("UPDATE material_requests SET status='running' WHERE id=?", (request["id"],))
    resume_id = f"rt_{theme_id}_{'v2' if visual_v2 else 'gen'}"
    bullet_text = "主导核心网关重构，P99 延迟下降 40%"
    content: dict[str, object] = {
        "basic_info": [
            {"id": "bi_name", "label": "姓名", "text": "虚构主题候选人"},
            {"id": "bi_phone", "label": "手机", "text": "138-0000-0000"},
        ],
        "skills": [{"id": "sk_1", "text": "Python / FastAPI / SQLite"}],
        "work_experiences": [],
        "projects": [
            {
                "id": "p_1",
                "name": "主题面试验证项目",
                "role": "负责人",
                "time": "2025",
                "content": [{"id": "pc_1", "text": bullet_text}],
            }
        ],
        "education": [],
        "certificates": [],
        "presentation": {
            "pc_1": {
                "text_sha256": hashlib.sha256(bullet_text.encode()).hexdigest(),
                "runs": [
                    {"start": 0, "end": 6, "font": "MicrosoftYaHei-Bold", "color": "#1f4e79"},
                    {"start": 6, "end": len(bullet_text), "font": "MicrosoftYaHei", "color": "#222222"},
                ],
            }
        },
    }
    if visual_v2:
        content["visual_template"] = "visual-master-v2"
    artifact = renderer.render(request["id"], resume_id, content, layout)
    artifact["page_fit"] = {
        "status": "ok",
        "target_pages": "auto",
        "actual_pages": artifact["pdf"]["page_count"],
        "last_page_fill_ratio": 0.5,
        "auto_tightened": False,
        "applied_layout": dict(layout),
        "message": "ok",
    }
    repo.publish_resume(request["id"], content, artifact, None, version_id=resume_id)
    repo.publish_greeting(request["id"], resume_id, "虚构招呼语", [], "ready", "manual", None)
    repo.finish(request["id"], 0)

    result = prepare_interview(path, TEMPLATES, jobs[0], resume_id, "simulation", "intensive", 30)
    assert "虚构主题候选人" in result["interview_text"]
    assert "主题面试验证项目" in result["interview_text"]
    assert "主导核心网关重构，P99 延迟下降 40%" in result["interview_text"]

    # Tampering must still fail closed with RESUME_HTML_VISIBILITY_UNSUPPORTED
    original_html = Path(artifact["html"]["path"]).read_text(encoding="utf-8")
    tampered = original_html.replace("</body>", '<span style="display:none">偷藏</span></body>')
    _replace_html(path, resume_id, tampered)
    with pytest.raises(MaterialIntegrityError, match="RESUME_HTML_VISIBILITY_UNSUPPORTED"):
        prepare_interview(path, TEMPLATES, jobs[0], resume_id, "simulation", "intensive", 30)
