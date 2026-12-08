"""Synthetic photo and presentation boundaries; no user image fixture."""
from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import io
import json
import struct

from PIL import Image
import pytest
from pydantic import ValidationError

from backend.materials.input_builder import build_resume_model_payload, build_resume_user_message, model_visible_input
from backend.materials.materializer import materialize_resume, assert_verbatim
from backend.materials.renderer import build_resume_markup
from backend.materials.service import MaterialService
from backend.profiles.schemas import CandidateFacts, ResumePhoto, ResumeSelection, payload_hash
from backend.reviews.input_builder import candidate_fact_entries
from tests.materials.test_resume_template_general import imported, model_response
from backend.materials.contract import validate_resume_only


def photo(kind="png", orientation=1, width=40, height=60):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (160, 160, 160)).save(buf, format="PNG" if kind == "png" else "JPEG")
    data = buf.getvalue()
    if kind=="jpeg" and orientation!=1:
        tiff=b"II"+struct.pack("<HIH",42,8,1)+struct.pack("<HHIHHI",0x112,3,1,orientation,0,0)
        exif=b"Exif\x00\x00"+tiff
        data=data[:2]+b"\xff\xe1"+struct.pack(">H",len(exif)+2)+exif+data[2:]
    shown=(height,width) if orientation in (5,6,7,8) else (width,height)
    return {"media_type":"image/png" if kind=="png" else "image/jpeg","data_base64":base64.b64encode(data).decode(),"width":shown[0],"height":shown[1],"sha256":hashlib.sha256(data).hexdigest()}


@pytest.mark.parametrize("kind,orientation",[("png",1),("jpeg",1),("jpeg",6),("jpeg",8)])
def test_photo_actual_decoding_orientation_and_exact_roundtrip(kind,orientation):
    value=photo(kind,orientation)
    assert ResumePhoto.model_validate(value).model_dump()==value
    assert CandidateFacts(photo=value).model_dump()["photo"]==value


@pytest.mark.parametrize("field,value",[("width",41),("media_type","image/jpeg"),("sha256","a"*64),("data_base64","not base64!")])
def test_photo_rejects_false_metadata_and_bad_payload(field,value):
    payload=photo();payload[field]=value
    with pytest.raises(ValidationError):ResumePhoto.model_validate(payload)


def test_photo_rejects_renamed_svg_truncated_png_and_pixel_bomb():
    for data in (b'<svg xmlns="http://www.w3.org/2000/svg"/>',b"\x89PNG\r\n\x1a\n", b"\x89PNG\r\n\x1a\n"+struct.pack(">I",13)+b"IHDR"+struct.pack(">II",10000,10000)):
        value=photo();value.update(data_base64=base64.b64encode(data).decode(),sha256=hashlib.sha256(data).hexdigest())
        with pytest.raises(ValidationError):ResumePhoto.model_validate(value)


def test_no_photo_old_hash_and_review_projection_stay_identical():
    old=CandidateFacts().model_dump()
    assert "photo" not in old
    assert payload_hash(old)==payload_hash(CandidateFacts.model_validate(old))
    assert candidate_fact_entries(old)==candidate_fact_entries({**old,"photo":photo()})


def test_photo_follows_versions_freezing_materialization_and_model_projection(tmp_path):
    profile,repo,row=imported(tmp_path)
    original=profile.repository.current_fact();selected=profile.repository.current_selection()
    value=deepcopy(original["payload"]);value["photo"]=photo()
    new,_=profile.repository.publish_fact(CandidateFacts.model_validate(value),ResumeSelection.model_validate(selected["payload"]),{},original["id"])
    frozen=repo._snapshot(row["job_id"],None,"")[0]
    assert frozen["candidate_facts"]["photo"]==value["photo"]
    visible=model_visible_input(frozen)
    assert "photo" not in visible["candidate_facts"] and "photo" in frozen["candidate_facts"]
    payload, id_maps = build_resume_model_payload(frozen)
    assert value["photo"]["data_base64"] not in build_resume_user_message(payload)
    choice, _ = validate_resume_only(json.dumps(model_response(frozen), ensure_ascii=False), frozen, id_maps)
    content=materialize_resume(frozen,choice);assert_verbatim(content,frozen)
    assert content["photo"]==value["photo"]
    markup=build_resume_markup(content)
    assert 'class="portrait"' in markup and 'data:image/png;base64,' in markup
    old=profile.repository.history("facts",original["id"])
    assert old["payload"]==original["payload"] and old["payload_sha256"]==original["payload_sha256"]
    replacement=deepcopy(value);replacement["photo"]=photo(width=50)
    profile.repository.publish_fact(CandidateFacts.model_validate(replacement),ResumeSelection.model_validate(selected["payload"]),{},new["id"])
    assert profile.repository.history("facts",new["id"])["payload"]["photo"]==value["photo"]
    assert frozen["candidate_facts"]["photo"]==value["photo"]


def test_all_initial_correction_and_regeneration_invocations_are_photo_free(tmp_path,monkeypatch):
    _,repo,row=imported(tmp_path)
    frozen=deepcopy(row["frozen_input"]);frozen["candidate_facts"]["photo"]=photo()
    response=json.dumps(model_response(frozen),ensure_ascii=False)
    class Adapter:
        def __init__(self):self.calls=[];self.invalid=True
        def generate(self,invocation):
            self.calls.append(invocation)
            assert "photo" not in invocation.material_input["candidate_facts"]
            assert frozen["candidate_facts"]["photo"]["data_base64"] not in invocation.user_prompt
            assert frozen["candidate_facts"]["photo"]["sha256"] not in invocation.user_prompt
            if self.invalid:self.invalid=False;return '{}'
            if invocation.stage == "greeting":
                return json.dumps({"schema_version": "job-greeting-v2", "text": "您好，我有Python实战经验，希望交流岗位职责。", "evidence_ids": ["S1"]}, ensure_ascii=False)
            return response
    adapter=Adapter();service=MaterialService(repo,object(),adapter)
    service._invoke(frozen)
    assert len(adapter.calls)==2 and adapter.calls[1].correction_prompt
    adapter.invalid=True
    monkeypatch.setattr(service,"_greeting_context",lambda *_:({"frozen_input":frozen,"mode":"production"},None))
    monkeypatch.setattr(repo,"publish_greeting",lambda *args: {"ok":True})
    assert service.regenerate_greeting("test",None,None)=={"ok":True}
    assert len(adapter.calls)==4 and adapter.calls[-1].correction_prompt


def test_display_only_cjk_continuations_paragraphs_and_header_safety():
    content={"basic_info":[{"id":"name","label":"信息","text":"TEST ONLY 测试姓名"},{"id":"other","label":"自定义字段","text":"保留未知事实"}],"summary":[{"id":"s","text":"提高开\n 发效率\n\n保留第二段。\n第三段。"}],"skills":[{"id":"k","text":"Spring Boot\nJava API"}],"projects":[{"id":"p","name":"TEST ONLY 项目","role":"","time":"","content":[]}],"work_experiences":[],"education":[{"id":"e","text":"TEST ONLY 学校     2020-2024\n专业 本科"}],"certificates":[],"display_soft_wrap_ids":["s","k"]}
    before=deepcopy(content);markup=build_resume_markup(content)
    assert content==before
    assert '<h1 ' in markup and '<b>信息</b>' not in markup
    assert '自定义字段：保留未知事实' in markup and ' · ' not in markup
    assert '>提高开发效率\n\n保留第二段。\n第三段。<' in markup
    assert '>Spring Boot\nJava API<' in markup
    assert 'class="education-head"' in markup and '>专业 本科<' in markup
    assert 'class="portrait"' not in markup
