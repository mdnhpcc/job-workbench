"""TEST ONLY: synthetic saved facts, real v2 material and read-only interview flow."""
import base64
from copy import deepcopy
import hashlib
import io
import json
import random

from PIL import Image
import pytest
from pydantic import ValidationError

from backend.db import connect, transaction
from backend.materials.interview import format_facts_markdown
from backend.materials.repository import MaterialIntegrityError
from backend.profiles.repository import ProfileRepository
from backend.profiles.schemas import CandidateFacts, ResumeSelection, canonical_json, payload_hash
from tests.materials.test_visual_master_interview import rendered_case


def _publish(path, photo):
    profiles = ProfileRepository(path)
    current = profiles.current_fact()
    facts = deepcopy(current["payload"])
    facts["skills"].append({"id": "base64-text", "text": "VEVTVCBPTkxZ", "source": {"kind": "manual", "locator": "VEVTVCBPTkxZ"}})
    facts.pop("photo", None)
    if photo != "absent":
        facts["photo"] = photo
    profiles.publish_fact(CandidateFacts.model_validate(facts), ResumeSelection.model_validate(profiles.current_selection()["payload"]), {"kind": "manual"}, current["id"])
    return profiles.current_fact()


def _facts_section(result):
    text = result["debrief_text"]
    marker = "## 3. 候选人真实事实库（结构化摘要）\n"
    return text.split(marker, 1)[1]


def test_large_photo_is_removed_only_from_debrief_after_full_validation(rendered_case):
    path, job, service, resume, _ = rendered_case
    buf = io.BytesIO()
    Image.frombytes("RGB", (768, 512), random.Random(20261030).randbytes(768 * 512 * 3)).save(buf, format="PNG")
    png = buf.getvalue()
    photo = {"media_type": "image/png", "width": 768, "height": 512, "sha256": hashlib.sha256(png).hexdigest(), "data_base64": base64.b64encode(png).decode()}
    assert len(photo["data_base64"]) > 1_000_000
    saved = _publish(path, photo)
    before = path.read_bytes()
    result = service.prepare_interview(job, resume["id"], "simulation", "standard", 30)
    section = _facts_section(result)
    assert section.strip() == format_facts_markdown(saved["payload"]).strip()
    assert "### 专业技能" in section
    assert "data_base64" not in result["debrief_text"] and photo["data_base64"] not in result["debrief_text"]
    assert '"photo"' not in result["debrief_text"]
    assert result["fact_version_id"] == saved["id"]
    assert "VEVTVCBPTkxZ" in result["debrief_text"]
    assert ProfileRepository(path).current_fact() == saved
    with connect(path) as cx:
        row = cx.execute("SELECT payload_json,payload_sha256 FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
        assert payload_hash(json.loads(row["payload_json"])) == row["payload_sha256"]
        assert json.loads(row["payload_json"])["photo"] == photo
    assert path.read_bytes() == before


@pytest.mark.parametrize("photo", [None, "absent"])
def test_optional_photo_does_not_change_normalized_facts_or_interview(rendered_case, photo):
    path, job, service, resume, _ = rendered_case
    # Each publication uses a fresh synthetic text ID.
    profiles = ProfileRepository(path)
    latest = profiles.current_fact()
    facts = deepcopy(latest["payload"])
    facts["skills"] = [item for item in facts["skills"] if item["id"] != "base64-text"]
    profiles.publish_fact(CandidateFacts.model_validate(facts), ResumeSelection.model_validate(profiles.current_selection()["payload"]), {"kind": "manual"}, latest["id"])
    saved = _publish(path, photo)
    before = path.read_bytes()
    first = service.prepare_interview(job, resume["id"], "simulation", "standard", 30)
    assert _facts_section(first).strip() == format_facts_markdown(saved["payload"]).strip()
    assert "photo" not in _facts_section(first)
    assert path.read_bytes() == before


@pytest.mark.parametrize("tamper", ["hash", "schema"])
def test_facts_tampering_still_fails_before_projection(rendered_case, tamper):
    path, job, service, resume, _ = rendered_case
    with connect(path) as cx:
        row = dict(cx.execute("SELECT * FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone())
    altered = json.loads(row["payload_json"])
    if tamper == "hash":
        altered["skills"][0]["text"] += " TEST ONLY tampered"
    else:
        altered["photo"] = {"media_type": "image/png", "data_base64": "invalid", "width": 1, "height": 1, "sha256": "0" * 64}
    try:
        with transaction(path) as cx:
            cx.execute("UPDATE candidate_fact_versions SET payload_json=? WHERE id=?", (canonical_json(altered), row["id"]))
        with pytest.raises(MaterialIntegrityError if tamper == "hash" else ValidationError, match="INTERVIEW_FACTS_DRIFT" if tamper == "hash" else "PHOTO"):
            service.prepare_interview(job, resume["id"], "simulation", "standard", 30)
    finally:
        with transaction(path) as cx:
            cx.execute("UPDATE candidate_fact_versions SET payload_json=? WHERE id=?", (row["payload_json"], row["id"]))


@pytest.mark.parametrize("tamper,code", [("hash", "MATERIAL_INPUT_HASH_DRIFT"), ("version", "MATERIAL_INPUT_VERSION_DRIFT")])
def test_frozen_material_integrity_is_still_checked(rendered_case, tamper, code):
    path, job, service, resume, _ = rendered_case
    with connect(path) as cx:
        row = dict(cx.execute("SELECT frozen_input_json,frozen_input_sha256 FROM material_requests WHERE id=?", (resume["request_id"],)).fetchone())
    value = json.loads(row["frozen_input_json"])
    value["versions"]["fact_version_id"] = "TEST ONLY wrong version"
    raw = canonical_json(value)
    try:
        with transaction(path) as cx:
            cx.execute("UPDATE material_requests SET frozen_input_json=?,frozen_input_sha256=? WHERE id=?", (raw, payload_hash(value) if tamper == "version" else row["frozen_input_sha256"], resume["request_id"]))
        with pytest.raises(MaterialIntegrityError, match=code):
            service.prepare_interview(job, resume["id"], "simulation", "standard", 30)
    finally:
        with transaction(path) as cx:
            cx.execute("UPDATE material_requests SET frozen_input_json=?,frozen_input_sha256=? WHERE id=?", (row["frozen_input_json"], row["frozen_input_sha256"], resume["request_id"]))
