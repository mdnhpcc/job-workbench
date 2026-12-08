from __future__ import annotations

import json
import pytest

from backend.db import connect,transaction
from backend.materials.repository import MaterialIntegrityError
from backend.reviews.contract import validate_review_response
from backend.reviews.input_builder import sha256_text
from backend.reviews.repository import ReviewRepository
from backend.materials.service import MaterialService
from tests.support.review_fixtures import valid_response
from tests.support.material_fixtures import frozen_request,stage5_database


def test_frozen_versions_and_hash_do_not_follow_current_profile(tmp_path):
    path,repo,request=frozen_request(tmp_path);before=json.dumps(request["frozen_input"],ensure_ascii=False,sort_keys=True)
    with transaction(path) as cx:cx.execute("UPDATE candidate_fact_versions SET payload_sha256=? WHERE id=?",('f'*64,request["fact_version_id"]))
    loaded=repo.request(request["id"]);assert json.dumps(loaded["frozen_input"],ensure_ascii=False,sort_keys=True)==before


def test_job_drift_rejected_before_adapter(tmp_path):
    path,repo,request=frozen_request(tmp_path)
    with transaction(path) as cx:cx.execute("UPDATE jobs SET current_detail_version_id=NULL WHERE id=?",(request["job_id"],))
    with pytest.raises(MaterialIntegrityError,match="JOB_INPUT_DRIFT"):repo.validate_frozen(repo.request(request["id"]))


def test_review_reference_and_frozen_policy_provenance(tmp_path):
    path,jobs=stage5_database(tmp_path,2)
    from backend.materials.repository import MaterialRepository
    materials=MaterialRepository(path)
    with pytest.raises(MaterialIntegrityError,match="REVIEW_REFERENCE_INVALID"):materials.create_request(jobs[0],99999,"")
    reviews=ReviewRepository(path);batch=reviews.create_batch(mode="fake",job_ids=[jobs[0]],quantity=None,search="")
    item_id=reviews.claim_batch(batch["id"])[0];item=reviews.claim_item(item_id)
    with pytest.raises(MaterialIntegrityError,match="REVIEW_REFERENCE_INVALID"):materials.create_request(jobs[0],item_id,"")
    source=reviews.validate_frozen_input(item);output=valid_response(source)
    result=validate_review_response(output,source)
    assert result.valid and result.normalized is not None
    reviews.complete_success(item_id,result.normalized,invocation_count=1,correction_count=0,output_sha256=sha256_text(output))
    with pytest.raises(MaterialIntegrityError,match="REVIEW_REFERENCE_INVALID"):materials.create_request(jobs[1],item_id,"")
    request=materials.create_request(jobs[0],item_id,"")
    materials.validate_frozen(request)
    with transaction(path) as cx:cx.execute("UPDATE review_items SET output_sha256=? WHERE id=?",("f"*64,item_id))
    with pytest.raises(MaterialIntegrityError,match="REVIEW_REFERENCE_DRIFT"):materials.validate_frozen(materials.request(request["id"]))


def test_frozen_profile_body_and_detail_tamper_rejected(tmp_path):
    path,repo,request=frozen_request(tmp_path)
    with transaction(path) as cx:cx.execute("UPDATE candidate_fact_versions SET payload_json=json_set(payload_json,'$.skills[0].text','伪造技能') WHERE id=?",(request["fact_version_id"],))
    with pytest.raises(MaterialIntegrityError,match="FROZEN_PAYLOAD_DRIFT"):repo.validate_frozen(repo.request(request["id"]))


def test_version_json_hashes_and_preview_frozen_input(tmp_path):
    path,repo,request=frozen_request(tmp_path);repo.claim_next()
    resume=repo.publish_resume(request["id"],{"basic_info":[]},{"pages":[]},None)
    greeting=repo.publish_greeting(request["id"],resume["id"],"虚构文本",["skill-v1"],"ready","fake",None)
    with transaction(path) as cx:cx.execute("UPDATE resume_versions SET content_json=? WHERE id=?",('{"forged":true}',resume["id"]))
    with pytest.raises(MaterialIntegrityError,match="RESUME_VERSION_HASH_DRIFT"):repo.request(request["id"])
    with transaction(path) as cx:
        cx.execute("UPDATE resume_versions SET content_json=? WHERE id=?",('{"basic_info":[]}',resume["id"]))
        cx.execute("UPDATE greeting_versions SET text=? WHERE id=?",("伪造",greeting["id"]))
    with pytest.raises(MaterialIntegrityError,match="GREETING_VERSION_HASH_DRIFT"):repo.request(request["id"])
    with transaction(path) as cx:
        cx.execute("UPDATE greeting_versions SET text=? WHERE id=?",(greeting["text"],greeting["id"]))
        cx.execute("UPDATE candidate_fact_versions SET payload_sha256=? WHERE id=?",("f"*64,request["fact_version_id"]))
    with pytest.raises(MaterialIntegrityError,match="FROZEN_HASH_DRIFT"):repo.validate_frozen(repo.request(request["id"]))
