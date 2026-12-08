"""TEST ONLY: real offline renderer and normal material/interview service flow."""
import base64
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import time

from PIL import Image
import pytest

pytestmark = pytest.mark.slow

from backend.db import connect, transaction
from backend.materials.materializer import content_choice
from backend.materials.renderer import ResumeRenderer
from backend.materials.repository import MaterialIntegrityError, MaterialRepository
from backend.materials.service import MaterialService
from backend.preparation.service import PreparationService
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, ResumeSelection, canonical_json, payload_hash
from backend.reviews.input_builder import sha256_text
from tests.support.material_fixtures import stage5_database
from tests.materials.test_interview import _replace_html


ROOT = Path(__file__).resolve().parents[2]


def _wait(repository, request_id):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        row = repository.request(request_id)
        if row["status"] not in {"pending", "running"}:
            assert row["status"] == "completed", (row["status"], row["error_code"])
            return row
        time.sleep(.05)
    raise AssertionError("TEST ONLY offline renderer did not finish")


def _jd(path, job_id, marker):
    card = {"title": "TEST ONLY 虚构岗位", "city": "深圳", "salary": "面议", "experience": "不限", "education": "不限", "company": "虚构测试公司", "employment_type": "full_time"}
    raw = (marker + "，保留未确认分类的接口开发、测试与数据一致性正文。\n") * 8
    payload, source, metadata, metadata_hash = PreparationService._build(raw, card)
    with transaction(path) as cx:
        detail = cx.execute("INSERT INTO job_detail_versions(job_id,source_sha256,source_summary_json,qualified_text,acquired_at,created_at) VALUES(?,?,?,?, 'fixture','fixture')", (job_id, source, metadata, raw)).lastrowid
        prep = PreparationService._preparation_id(cx, detail_id=detail, source_hash=source, metadata_hash=metadata_hash, payload_json=payload)
        cx.execute("UPDATE jobs SET current_detail_version_id=?,current_preparation_id=? WHERE id=?", (detail, prep, job_id))
    return prep


@pytest.fixture(scope="module")
def rendered_case(tmp_path_factory):
    root = tmp_path_factory.mktemp("visual-master-interview")
    path, jobs = stage5_database(root, 1)
    profiles = ProfileRepository(path)
    current = profiles.current_fact()
    facts = deepcopy(current["payload"])
    facts["basic_info"][0].update(label="姓名", text="TEST ONLY 虚构甲")
    facts["projects"][0]["content"][0]["text"] = "TEST ONLY 项目第一正文，独立开发接口并验证结果。"
    facts["projects"][0]["content"].append({"id": "body-two", "text": "TEST ONLY 项目第二正文，复核事务与错误处理。", "source": {"kind": "manual", "locator": "TEST ONLY"}})
    facts["skills"].append({"id": "unselected", "text": "TEST ONLY 未选入简历的完整事实", "source": {"kind": "manual", "locator": "TEST ONLY"}})
    buf = io.BytesIO()
    Image.new("RGB", (24, 32), (230, 230, 230)).save(buf, format="PNG")
    png = buf.getvalue()
    facts["photo"] = {"media_type": "image/png", "data_base64": base64.b64encode(png).decode(), "width": 24, "height": 32, "sha256": hashlib.sha256(png).hexdigest()}
    text = facts["projects"][0]["content"][0]["text"]
    facts["presentation"] = {"project-item-v1": {"text_sha256": sha256_text(text), "runs": [{"start": 0, "end": len(text), "font": "MicrosoftYaHei-Bold", "color": "#1f4e79"}]}}
    selected = deepcopy(profiles.current_selection()["payload"])
    selected["projects"][0]["candidate_content_ids"] = ["body-two"]
    selected["project_item_display_count"] = 2
    selected["candidate_skill_ids"] = ["unselected"]
    profiles.publish_fact(CandidateFacts.model_validate(facts), ResumeSelection.model_validate(selected), {"kind": "manual"}, current["id"])
    historical_prep = _jd(path, jobs[0], "TEST ONLY 历史中性岗位正文")
    renderer = ResumeRenderer(materials_root=root / "materials", template_path=ROOT / "templates/resume_v1.html",
        browser=ROOT / "work/environment/browsers/chromium-1243/chrome-win64/chrome.exe",
        pdfinfo=ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdfinfo.exe",
        pdftoppm=ROOT / "work/environment/poppler/poppler-26.09.0/Library/bin/pdftoppm.exe",
        regular_font=ROOT / "work/environment/fonts/NotoSansCJKsc-Regular.otf", bold_font=ROOT / "work/environment/fonts/NotoSansCJKsc-Bold.otf")
    repository = MaterialRepository(path)
    service = MaterialService(repository, renderer)
    try:
        created = service.enqueue(jobs[0], None, "")
        first = _wait(repository, created["id"])["resume_versions"][-1]
        order = content_choice(first["content"]).model_dump()
        order["project_content_ids"]["project-v1"].reverse()
        reordered = service.source_order(first["id"], first["id"], order)
        second = _wait(repository, reordered["id"])["resume_versions"][-1]
        reflowed = service.reflow(second["id"], second["id"], {"font_size_px": 15.0, "line_height": 1.65, "page_margin_mm": 22})
        final_request = _wait(repository, reflowed["id"])
        resume = final_request["resume_versions"][-1]
    finally:
        service.shutdown()
    assert [item["id"] for item in resume["content"]["projects"][0]["content"]] == ["body-two", "project-item-v1"]
    renderer.verify_artifact(resume["artifact"], final_request["id"], resume["id"])
    # Interview must use the selected resume's historical JD, while only the
    # debrief sees the latest complete saved facts.
    _jd(path, jobs[0], "TEST ONLY 最新岗位不属于此简历")
    latest = profiles.current_fact()
    latest_facts = deepcopy(latest["payload"])
    latest_facts["summary"] = [{"id": "latest-only", "text": "TEST ONLY 最新事实仅复盘可见", "source": {"kind": "manual", "locator": "TEST ONLY"}}]
    profiles.publish_fact(CandidateFacts.model_validate(latest_facts), ResumeSelection.model_validate(selected), {"kind": "manual"}, latest["id"])
    return path, jobs[0], service, resume, historical_prep


def test_actual_v2_renderer_reflow_order_photo_emphasis_and_interview_double_text(rendered_case):
    from backend.materials.renderer import layout_css_vars

    path, job, service, resume, historical_prep = rendered_case
    html = Path(resume["artifact"]["html"]["path"]).read_text(encoding="utf-8")
    assert "@font-face" in html and 'src="data:image/png;base64,' in html
    assert layout_css_vars({"font_size_px": 15.0, "line_height": 1.65, "page_margin_mm": 22}) in html
    assert "font-family:vm-yahei-bold;font-weight:700;font-style:normal;color:#1f4e79" in html
    before = path.read_bytes()
    result = service.prepare_interview(job, resume["id"], "simulation", "intensive", 30)
    assert result["shared_jd_preparation_id"] == historical_prep
    assert "TEST ONLY 历史中性岗位正文" in result["interview_text"]
    assert "岗位正文（未确认分类）" in result["interview_text"]
    assert "TEST ONLY 最新岗位不属于此简历" not in result["interview_text"]
    assert result["interview_text"].index("项目第二正文") < result["interview_text"].index("项目第一正文")
    for text in ("TEST ONLY 未选入简历的完整事实", "TEST ONLY 最新事实仅复盘可见"):
        assert text not in result["interview_text"] and text in result["debrief_text"]
    assert "base64" not in result["interview_text"] and "@font-face" not in result["interview_text"]
    assert "data_base64" not in result["debrief_text"]
    assert ProfileRepository(path).current_fact()["payload"]["photo"]["data_base64"] not in result["debrief_text"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("injection", [
    "<style>.masked{display:none}</style>",
    "<style>@font-face{font-family:unknown;src:local(Unknown)}</style>",
    "<style>@media print{body{display:none}}</style>",
    "<style>:root{--hide:none}.masked{display:var(--hide)}</style>",
    '<p style="color:transparent">TEST ONLY hidden</p>',
    '<p style="display:inherit">TEST ONLY unknown</p>',
    '<p hidden class="masked">TEST ONLY hidden attribute</p>',
    '<script>TEST ONLY script</script>',
    '<p style="font-family:vm-arial;font-weight:400;font-style:normal;color:transparent">TEST ONLY hidden</p>',
])
def test_unknown_or_hidden_v2_additions_fail_even_with_self_consistent_artifact_hash(rendered_case, injection):
    path, job, service, resume, _ = rendered_case
    original = Path(resume["artifact"]["html"]["path"]).read_text(encoding="utf-8")
    try:
        _replace_html(path, resume["id"], original.replace("</body>", injection + "</body>"))
        with pytest.raises(MaterialIntegrityError, match="RESUME_HTML_VISIBILITY_UNSUPPORTED"):
            service.prepare_interview(job, resume["id"], "simulation", "intensive", 30)
    finally:
        _replace_html(path, resume["id"], original)


@pytest.mark.parametrize("which", ["content", "frozen"])
def test_meta_and_class_names_do_not_grant_v2_trust(rendered_case, which):
    path, job, service, resume, _ = rendered_case
    table, key, hash_key, identifier = (("resume_versions", "content_json", "content_sha256", resume["id"]) if which == "content"
        else ("material_requests", "frozen_input_json", "frozen_input_sha256", resume["request_id"]))
    with connect(path) as cx:
        original = cx.execute(f"SELECT {key} FROM {table} WHERE id=?", (identifier,)).fetchone()[0]
    value = json.loads(original); value.pop("visual_template")
    raw = canonical_json(value)
    try:
        with transaction(path) as cx:
            cx.execute(f"UPDATE {table} SET {key}=?,{hash_key}=? WHERE id=?", (raw, sha256_text(raw), identifier))
        with pytest.raises(MaterialIntegrityError, match="RESUME_HTML_VISIBILITY_UNSUPPORTED"):
            service.prepare_interview(job, resume["id"], "simulation", "intensive", 30)
    finally:
        with transaction(path) as cx:
            cx.execute(f"UPDATE {table} SET {key}=?,{hash_key}=? WHERE id=?", (original, sha256_text(original), identifier))


def test_unreviewed_template_fingerprint_fails_closed(rendered_case, monkeypatch):
    import backend.materials.interview as interview
    _, job, service, resume, _ = rendered_case
    monkeypatch.setattr(interview, "_VISUAL_MASTER_TEMPLATE_SHA256", "0" * 64)
    with pytest.raises(MaterialIntegrityError, match="RESUME_HTML_VISIBILITY_UNSUPPORTED"):
        service.prepare_interview(job, resume["id"], "simulation", "intensive", 30)
