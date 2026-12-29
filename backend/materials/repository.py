from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.collection.repository import now_text
from backend.db import connect, transaction
from backend.materials.input_builder import build_material_input, material_preferences
from backend.materials.prompts import (
    CONTRACT_VERSION,
    INPUT_SCHEMA_VERSION,
    OUTPUT_SCHEMA_VERSION,
    SYSTEM_PROMPT_SHA256,
    TEMPLATE_VERSION,
    VALIDATION_VERSION,
)
from backend.materials.themes import DEFAULT_RESUME_THEME_ID, resolve_theme_id
from backend.preparation.repository import load_valid_preparation
from backend.profiles.schemas import (
    CandidateFacts,
    DEFAULT_SECTION_ORDER,
    JobPreferences,
    ResumeSelection,
    canonical_json,
    payload_hash,
    validate_selection_references,
)
from backend.reviews.input_builder import sha256_text


class MaterialConflict(RuntimeError):
    pass


class MaterialIntegrityError(RuntimeError):
    pass


ELIGIBLE_CLOSED_FOLLOWUP_STATUSES = frozenset({"communicating", "interviewable", "offer"})


def job_material_eligible(cx: sqlite3.Connection, job: sqlite3.Row | None) -> bool:
    """Allow active jobs, or paused/closed jobs whose latest followup status is communicating/interviewable/offer."""
    if job is None:
        return False
    if str(job["availability"]) == "active":
        return True
    row = cx.execute(
        "SELECT status FROM job_followup_status_versions WHERE job_id=? ORDER BY seq DESC LIMIT 1",
        (job["id"],),
    ).fetchone()
    return row is not None and str(row["status"]) in ELIGIBLE_CLOSED_FOLLOWUP_STATUSES


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class MaterialRepository:
    def __init__(
        self,
        path: Path,
        *,
        default_layout_provider: Callable[[], dict[str, Any]] | None = None,
    ):
        self.path = path
        self._default_layout_provider = default_layout_provider

    def _default_layout(self) -> dict[str, Any]:
        fallback: dict[str, Any] = {
            "font_size_px": 12.0,
            "line_height": 1.42,
            "page_margin_mm": 11,
        }
        if self._default_layout_provider is None:
            return dict(fallback)
        try:
            raw = self._default_layout_provider()
        except Exception:
            return dict(fallback)
        if not isinstance(raw, dict):
            return dict(fallback)
        try:
            font = raw.get("font_size_px")
            leading = raw.get("line_height")
            margin = raw.get("page_margin_mm")
            if isinstance(font, bool) or isinstance(leading, bool) or isinstance(margin, bool):
                return dict(fallback)
            font_val = round(float(font), 1)
            leading_val = round(float(leading), 2)
            if isinstance(margin, float):
                if not math.isfinite(margin) or not margin.is_integer():
                    return dict(fallback)
                margin_val = int(margin)
            elif isinstance(margin, int):
                margin_val = margin
            else:
                return dict(fallback)
            if (
                not math.isfinite(font_val)
                or not math.isfinite(leading_val)
                or not (11.0 <= font_val <= 15.0)
                or not (1.22 <= leading_val <= 1.65)
                or not (8 <= margin_val <= 22)
            ):
                return dict(fallback)
            cleaned: dict[str, Any] = {
                "font_size_px": font_val,
                "line_height": leading_val,
                "page_margin_mm": margin_val,
            }
            theme_id = resolve_theme_id(raw.get("theme_id"))
            if theme_id != DEFAULT_RESUME_THEME_ID:
                cleaned["theme_id"] = theme_id
            return cleaned
        except (TypeError, ValueError):
            return dict(fallback)

    def interrupt_orphaned(self) -> int:
        with transaction(self.path) as cx:
            return cx.execute(
                "UPDATE material_requests SET status='interrupted',error_code='PROCESS_RESTARTED',"
                "finished_at=? WHERE status IN ('pending','running')",
                (now_text(),),
            ).rowcount

    def _snapshot(
        self,
        job_id: int,
        review_item_id: int | None,
        greeting_preference: str,
        *,
        request_kind: str = "both",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        with connect(self.path) as cx:
            raw_job = cx.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            job = raw_job if job_material_eligible(cx, raw_job) else None
            fact = cx.execute("SELECT * FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
            pref = cx.execute("SELECT * FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
            selection = (
                cx.execute(
                    "SELECT * FROM resume_selection_versions WHERE fact_version_id=? ORDER BY seq DESC LIMIT 1",
                    (fact["id"],),
                ).fetchone()
                if fact
                else None
            )
            detail = (
                cx.execute("SELECT * FROM job_detail_versions WHERE id=?", (job["current_detail_version_id"],)).fetchone()
                if job and job["current_detail_version_id"]
                else None
            )
            prep = (
                cx.execute("SELECT * FROM shared_jd_preparations WHERE id=?", (job["current_preparation_id"],)).fetchone()
                if job and job["current_preparation_id"]
                else None
            )
            if review_item_id is not None:
                review = cx.execute("SELECT * FROM review_items WHERE id=?", (review_item_id,)).fetchone()
            else:
                review = cx.execute(
                    "SELECT * FROM review_items WHERE job_id=? AND status='success' ORDER BY finished_at DESC, id DESC LIMIT 1",
                    (job_id,),
                ).fetchone()
        if not all((job, fact, pref, selection, detail, prep)):
            raise MaterialIntegrityError("MATERIAL_INPUT_INCOMPLETE")
        if int(detail["job_id"]) != job_id or int(prep["detail_version_id"]) != int(detail["id"]):
            raise MaterialIntegrityError("MATERIAL_INPUT_VERSION_DRIFT")
        if sha256_text(str(detail["qualified_text"])) != detail["source_sha256"]:
            raise MaterialIntegrityError("DETAIL_SOURCE_DRIFT")
        facts = CandidateFacts.model_validate_json(fact["payload_json"])
        preferences = JobPreferences.model_validate_json(pref["payload_json"])
        selected = ResumeSelection.model_validate_json(selection["payload_json"])
        if request_kind != "greeting" and not selected.display_counts_confirmed:
            raise MaterialIntegrityError("DISPLAY_COUNTS_NOT_CONFIRMED")
        if (
            payload_hash(facts) != fact["payload_sha256"]
            or payload_hash(preferences) != pref["payload_sha256"]
            or payload_hash(selected) != selection["payload_sha256"]
        ):
            raise MaterialIntegrityError("PROFILE_HASH_DRIFT")
        validate_selection_references(facts, selected)
        prep_payload = load_valid_preparation(
            self.path,
            int(prep["id"]),
            expected_source_sha256=str(detail["source_sha256"]),
            expected_metadata_sha256=sha256_text(canonical_json(json.loads(detail["source_summary_json"]))),
        )
        if review_item_id is not None:
            if review is None or str(review["status"]) != "success" or int(review["job_id"]) != job_id:
                raise MaterialIntegrityError("REVIEW_REFERENCE_INVALID")
            review_input_raw = str(review["input_payload_json"])
            if sha256_text(review_input_raw) != review["input_sha256"] or not review["output_sha256"] or len(str(review["output_sha256"])) != 64:
                raise MaterialIntegrityError("REVIEW_HASH_INVALID")
            with connect(self.path) as check:
                policies = [
                    check.execute(
                        "SELECT payload_json,payload_sha256 FROM scoring_policy_versions WHERE id=?",
                        (review[key],),
                    ).fetchone()
                    for key in ("starting_policy_id", "completion_policy_id")
                ]
            if any(
                policy is None or sha256_text(str(policy["payload_json"])) != policy["payload_sha256"]
                for policy in policies
            ):
                raise MaterialIntegrityError("REVIEW_POLICY_INVALID")
        elif review is not None:
            review_input_raw = str(review["input_payload_json"])
            if sha256_text(review_input_raw) != review["input_sha256"] or not review["output_sha256"] or len(str(review["output_sha256"])) != 64:
                review = None
                policies = []
            else:
                with connect(self.path) as check:
                    policies = [
                        check.execute(
                            "SELECT payload_json,payload_sha256 FROM scoring_policy_versions WHERE id=?",
                            (review[key],),
                        ).fetchone()
                        for key in ("starting_policy_id", "completion_policy_id")
                    ]
                if any(
                    policy is None or sha256_text(str(policy["payload_json"])) != policy["payload_sha256"]
                    for policy in policies
                ):
                    review = None
                    policies = []
        ids = {
            "fact_version_id": fact["id"],
            "preference_version_id": pref["id"],
            "selection_version_id": selection["id"],
            "detail_version_id": int(detail["id"]),
            "preparation_id": int(prep["id"]),
            "review_item_id": int(review["id"]) if review else None,
        }
        review_value = (
            {
                "id": int(review["id"]),
                "detail_version_id": int(review["detail_version_id"]),
                "preparation_id": int(review["preparation_id"]),
                "fact_version_id": review["fact_version_id"],
                "preference_version_id": review["preference_version_id"],
                "starting_policy_id": review["starting_policy_id"],
                "completion_policy_id": review["completion_policy_id"],
                "starting_policy_sha256": policies[0]["payload_sha256"],
                "completion_policy_sha256": policies[1]["payload_sha256"],
                "input_sha256": review["input_sha256"],
                "output_sha256": review["output_sha256"],
                "conclusion": {
                    "role_summary": review["role_summary"] or "",
                    "scores": {
                        "core_responsibility_match": review["core_responsibility_match"],
                        "transferable_capability": review["transferable_capability"],
                        "hard_requirements_match": review["hard_requirements_match"],
                        "tools_industry_match": review["tools_industry_match"],
                    },
                    "base_score": review["base_score"],
                    "primary_reason": review["primary_reason"] or "",
                },
            }
            if review
            else None
        )
        frozen = build_material_input(
            job=dict(job),
            preparation=prep_payload,
            facts=facts.model_dump(mode="json"),
            preferences=preferences.model_dump(mode="json"),
            selection=selected.model_dump(mode="json"),
            ids=ids,
            review=review_value,
            greeting_preference=greeting_preference,
        )
        if request_kind != "greeting":
            frozen["resume_flow"] = "general-v1"
            frozen["template_project_tech_stack_ids"] = {
                project.id: (
                    []
                    if project.tech_stack
                    else [
                        item.id
                        for item in project.content
                        if re.match(r"^\s*(?:[-*+]\s*)?(?:技术栈|技术环境)\s*[:：]", item.text)
                    ]
                )
                for project in facts.projects
            }
            for parent in selected.projects:
                if not parent.enabled or not parent.fixed:
                    continue  # Disabled or candidate-only constraints do not apply at snapshot time.
                stack = frozen["template_project_tech_stack_ids"].get(parent.id, [])
                p_limit = parent.item_display_count if parent.item_display_count is not None else frozen["limits"]["project_items"]
                if (
                    not set(stack) <= set(parent.fixed_content_ids + parent.candidate_content_ids)
                    or len(set(stack + parent.fixed_content_ids)) > p_limit
                ):
                    raise MaterialIntegrityError("TECH_STACK_SELECTION_REQUIRED")
        frozen["hashes"] = {
            "fact": fact["payload_sha256"],
            "preference": pref["payload_sha256"],
            "selection": selection["payload_sha256"],
            "detail_source": detail["source_sha256"],
            "preparation": prep["payload_sha256"],
        }
        return frozen, {"job": dict(job), **ids}

    def _prepared(
        self,
        job_id: int,
        review_item_id: int | None,
        greeting_preference: str,
        *,
        mode: str = "fake",
        request_kind: str = "both",
        parent_request_id: str | None = None,
        parent_resume_version_id: str | None = None,
        layout: dict | None = None,
        frozen_override: dict | None = None,
        initial_status: str = "pending",
    ) -> dict[str, Any]:
        if frozen_override is None:
            frozen, meta = self._snapshot(
                job_id,
                review_item_id,
                greeting_preference,
                request_kind=request_kind,
            )
        else:
            frozen, meta = frozen_override, {"job": {"id": job_id}, **frozen_override["versions"]}
        raw = canonical_json(frozen)
        request_id = _id("material")
        created = now_text()
        effective_layout = (
            layout
            if layout is not None
            else (
                {"font_size_px": 12.0, "line_height": 1.42, "page_margin_mm": 11}
                if request_kind == "greeting"
                else self._default_layout()
            )
        )
        layout_raw = canonical_json(effective_layout)
        resume_status = "skipped" if request_kind == "greeting" else "pending"
        greeting_status = "skipped" if request_kind == "resume" else "pending"
        return {
            "id": request_id,
            "job_id": job_id,
            "meta": meta,
            "parent_request_id": parent_request_id,
            "parent_resume_version_id": parent_resume_version_id,
            "mode": mode,
            "request_kind": request_kind,
            "status": initial_status,
            "resume_status": resume_status,
            "greeting_status": greeting_status,
            "raw": raw,
            "layout_raw": layout_raw,
            "created": created,
        }

    @staticmethod
    def _insert_prepared(cx: sqlite3.Connection, item: dict[str, Any]) -> None:
        meta = item["meta"]
        started_at = item["created"] if item["status"] == "running" else None
        cx.execute(
            """INSERT INTO material_requests(
                id,job_id,detail_version_id,preparation_id,fact_version_id,preference_version_id,
                selection_version_id,review_item_id,parent_request_id,parent_resume_version_id,mode,
                request_kind,status,resume_status,greeting_status,frozen_input_json,frozen_input_sha256,
                layout_json,created_at,started_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                item["id"],
                item["job_id"],
                meta["detail_version_id"],
                meta["preparation_id"],
                meta["fact_version_id"],
                meta["preference_version_id"],
                meta["selection_version_id"],
                meta["review_item_id"],
                item["parent_request_id"],
                item["parent_resume_version_id"],
                item["mode"],
                item["request_kind"],
                item["status"],
                item["resume_status"],
                item["greeting_status"],
                item["raw"],
                sha256_text(item["raw"]),
                item["layout_raw"],
                item["created"],
                started_at,
            ),
        )

    def create_request(
        self,
        job_id: int,
        review_item_id: int | None,
        greeting_preference: str,
        *,
        mode: str = "fake",
        request_kind: str = "both",
        parent_request_id: str | None = None,
        parent_resume_version_id: str | None = None,
        layout: dict | None = None,
        frozen_override: dict | None = None,
        initial_status: str = "pending",
    ) -> dict[str, Any]:
        item = self._prepared(
            job_id,
            review_item_id,
            greeting_preference,
            mode=mode,
            request_kind=request_kind,
            parent_request_id=parent_request_id,
            parent_resume_version_id=parent_resume_version_id,
            layout=layout,
            frozen_override=frozen_override,
            initial_status=initial_status,
        )
        try:
            with transaction(self.path) as cx:
                self._insert_prepared(cx, item)
        except sqlite3.IntegrityError as exc:
            raise MaterialConflict("JOB_MATERIAL_REQUEST_ACTIVE") from exc
        return self.request(item["id"])

    def create_requests_atomic(
        self,
        job_ids: list[int],
        greeting_preference: str,
        *,
        mode: str = "fake",
        request_kind: str = "both",
        claim_for_worker: bool = False,
    ) -> list[dict[str, Any]]:
        initial_status = "running" if claim_for_worker else "pending"
        prepared = [
            self._prepared(
                job_id,
                None,
                greeting_preference,
                mode=mode,
                request_kind=request_kind,
                initial_status=initial_status,
            )
            for job_id in job_ids
        ]
        try:
            with transaction(self.path) as cx:
                for item in prepared:
                    self._insert_prepared(cx, item)
        except sqlite3.IntegrityError as exc:
            raise MaterialConflict("BATCH_PREFLIGHT_FAILED") from exc
        return [self.request(item["id"]) for item in prepared]

    @staticmethod
    def _lineage_restore_orders(
        cx: sqlite3.Connection,
        latest_resume: dict[str, Any],
        *,
        job_id: int,
        frozen_sha256: str,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Walk parent_version_id within the same job & frozen snapshot to return (previous_order, origin_order) even after artifact cleanup."""
        parent_id = latest_resume.get("parent_version_id")
        if not parent_id:
            return None, None
        from backend.materials.materializer import content_choice

        visited = {str(latest_resume.get("id") or "")}
        previous_order: dict[str, Any] | None = None
        origin_order: dict[str, Any] | None = None
        while parent_id:
            pid = str(parent_id)
            if pid in visited:
                break
            visited.add(pid)
            row = cx.execute(
                "SELECT r.id, r.parent_version_id, r.content_json, r.content_sha256, "
                "m.job_id, m.frozen_input_sha256 "
                "FROM resume_versions r JOIN material_requests m ON m.id=r.request_id "
                "WHERE r.id=?",
                (pid,),
            ).fetchone()
            if row is None:
                break
            if int(row["job_id"]) != int(job_id) or str(row["frozen_input_sha256"]) != str(frozen_sha256):
                break
            content_raw = str(row["content_json"])
            if sha256_text(content_raw) != str(row["content_sha256"]):
                break
            parsed = json.loads(content_raw)
            if parsed.get("template_flow") != "general-v1":
                break
            order = content_choice(parsed).model_dump()
            order["section_order"] = (
                list(parsed["section_order"])
                if isinstance(parsed.get("section_order"), list)
                else list(DEFAULT_SECTION_ORDER)
            )
            if previous_order is None:
                previous_order = order
            origin_order = order
            parent_id = row["parent_version_id"]
        return previous_order, origin_order

    def request(self, request_id: str) -> dict[str, Any]:
        with connect(self.path) as cx:
            row = cx.execute(
                "SELECT m.*,j.stable_job_id,j.title,j.company,j.ingest_mode "
                "FROM material_requests m JOIN jobs j ON j.id=m.job_id WHERE m.id=?",
                (request_id,),
            ).fetchone()
            if row is None:
                raise KeyError("MATERIAL_REQUEST_NOT_FOUND")
            resumes = cx.execute("SELECT * FROM resume_versions WHERE request_id=? ORDER BY seq", (request_id,)).fetchall()
            greetings = cx.execute("SELECT * FROM greeting_versions WHERE request_id=? ORDER BY seq", (request_id,)).fetchall()
            out = dict(row)
            frozen_raw = out.pop("frozen_input_json")
            if sha256_text(frozen_raw) != out["frozen_input_sha256"]:
                raise MaterialIntegrityError("MATERIAL_INPUT_HASH_DRIFT")
            out["frozen_input"] = json.loads(frozen_raw)
            out["layout"] = json.loads(out.pop("layout_json"))
            if out["frozen_input"].get("resume_flow") == "general-v1":
                out["source_fixed_project_content_ids"] = out["frozen_input"].get("template_project_tech_stack_ids", {})
            for version in resumes:
                self._available(version)
            out["artifact_cleanup"] = [
                {"resume_version_id": x["id"], **json.loads(x["artifact_json"])["cleanup"]}
                for x in resumes
                if "cleanup" in json.loads(x["artifact_json"])
            ]
            out["resume_versions"] = [self._resume(x) for x in resumes if self._available(x)]
            available = {value["id"] for value in out["resume_versions"]}
            out["greeting_versions"] = [
                self._greeting(x)
                for x in greetings
                if x["resume_version_id"] is None or x["resume_version_id"] in available
            ]
            if out["resume_versions"] and out["frozen_input"].get("resume_flow") == "general-v1":
                previous_order, origin_order = self._lineage_restore_orders(
                    cx,
                    out["resume_versions"][-1],
                    job_id=int(out["job_id"]),
                    frozen_sha256=str(out["frozen_input_sha256"]),
                )
                if previous_order is not None:
                    out["previous_resume_order"] = previous_order
                if origin_order is not None:
                    out["origin_resume_order"] = origin_order
        return out

    @staticmethod
    def _available(row: sqlite3.Row) -> bool:
        if sha256_text(row["artifact_json"]) != row["artifact_sha256"]:
            raise MaterialIntegrityError("RESUME_VERSION_HASH_DRIFT")
        return json.loads(row["artifact_json"]).get("cleanup", {}).get("status") not in {
            "cleaning",
            "cleanup_failed",
            "cleaned",
        }

    def _resume(self, row) -> dict[str, Any]:
        out = dict(row)
        content_raw = out.pop("content_json")
        artifact_raw = out.pop("artifact_json")
        if sha256_text(content_raw) != out["content_sha256"] or sha256_text(artifact_raw) != out["artifact_sha256"]:
            raise MaterialIntegrityError("RESUME_VERSION_HASH_DRIFT")
        out["content"] = json.loads(content_raw)
        out["artifact"] = json.loads(artifact_raw)
        return out

    def _greeting(self, row) -> dict[str, Any]:
        out = dict(row)
        evidence = json.loads(out.pop("evidence_ids_json"))
        expected = sha256_text(
            canonical_json({"text": out["text"], "evidence_ids": evidence, "review_status": out["review_status"]})
        )
        if expected != out["payload_sha256"]:
            raise MaterialIntegrityError("GREETING_VERSION_HASH_DRIFT")
        out["evidence_ids"] = evidence
        return out

    def history(self, job_id: int) -> list[dict[str, Any]]:
        with connect(self.path) as cx:
            ids = [
                str(x[0])
                for x in cx.execute(
                    "SELECT id FROM material_requests WHERE job_id=? ORDER BY seq DESC",
                    (job_id,),
                ).fetchall()
            ]
            job = cx.execute(
                "SELECT current_detail_version_id,current_preparation_id FROM jobs WHERE id=?",
                (job_id,),
            ).fetchone()
            fact = cx.execute("SELECT id FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
            pref = cx.execute("SELECT id,payload_json FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
            selection = (
                cx.execute(
                    "SELECT id FROM resume_selection_versions WHERE fact_version_id=? ORDER BY seq DESC LIMIT 1",
                    (fact[0],),
                ).fetchone()
                if fact
                else None
            )
        current = {
            "fact_version_id": fact[0] if fact else None,
            "preference_version_id": pref[0] if pref else None,
            "detail_version_id": job[0] if job else None,
            "preparation_id": job[1] if job else None,
            "selection_version_id": selection[0] if selection else None,
        }
        latest_pref = json.loads(pref["payload_json"]) if pref else None
        result = []
        for item in ids:
            row = self.request(item)
            changes = []
            for key, value in current.items():
                if str(row[key]) != str(value):
                    if key == "preference_version_id" and latest_pref is not None:
                        frozen_pref = row["frozen_input"].get("preferences", {})
                        if material_preferences(frozen_pref) == material_preferences(latest_pref):
                            continue
                    changes.append(key)
            row["version_changes"] = changes
            row["material_update_available"] = bool(changes)
            result.append(row)
        return result

    def claim_next(self) -> dict[str, Any] | None:
        with transaction(self.path) as cx:
            row = cx.execute("SELECT id FROM material_requests WHERE status='pending' ORDER BY seq LIMIT 1").fetchone()
            if row is None:
                return None
            changed = cx.execute(
                "UPDATE material_requests SET status='running',started_at=COALESCE(started_at,?),error_code='' "
                "WHERE id=? AND status='pending'",
                (now_text(), row["id"]),
            ).rowcount
            if changed != 1:
                return None
        return self.request(str(row["id"]))

    def validate_frozen(self, row: dict[str, Any], *, require_current_job: bool = True) -> dict[str, Any]:
        raw = canonical_json(row["frozen_input"])
        if sha256_text(raw) != row["frozen_input_sha256"]:
            raise MaterialIntegrityError("MATERIAL_INPUT_HASH_DRIFT")
        versions = row["frozen_input"]["versions"]
        expected_contract = {
            "schema_version": INPUT_SCHEMA_VERSION,
            "contract_version": CONTRACT_VERSION,
            "output_schema_version": OUTPUT_SCHEMA_VERSION,
            "validation_version": VALIDATION_VERSION,
            "template_version": TEMPLATE_VERSION,
            "system_prompt_sha256": SYSTEM_PROMPT_SHA256,
        }
        # Viewing history validates the stored snapshot and source hashes below.
        # Generating still requires every current contract gate, including the prompt.
        if not require_current_job:
            expected_contract.pop("system_prompt_sha256")
        if any(row["frozen_input"].get(key) != value for key, value in expected_contract.items()):
            raise MaterialIntegrityError("MATERIAL_CONTRACT_VERSION_DRIFT")
        for key in ("fact_version_id", "preference_version_id", "selection_version_id", "detail_version_id", "preparation_id"):
            if str(versions[key]) != str(row[key]):
                raise MaterialIntegrityError("MATERIAL_INPUT_VERSION_DRIFT")
        with connect(self.path) as cx:
            fact = cx.execute(
                "SELECT payload_json,payload_sha256 FROM candidate_fact_versions WHERE id=?",
                (row["fact_version_id"],),
            ).fetchone()
            pref = cx.execute(
                "SELECT payload_json,payload_sha256 FROM job_preference_versions WHERE id=?",
                (row["preference_version_id"],),
            ).fetchone()
            selection = cx.execute(
                "SELECT payload_json,payload_sha256 FROM resume_selection_versions WHERE id=?",
                (row["selection_version_id"],),
            ).fetchone()
            detail = cx.execute(
                "SELECT job_id,source_sha256,source_summary_json,qualified_text FROM job_detail_versions WHERE id=?",
                (row["detail_version_id"],),
            ).fetchone()
            prep = cx.execute(
                "SELECT detail_version_id,metadata_sha256,payload_json,payload_sha256 FROM shared_jd_preparations WHERE id=?",
                (row["preparation_id"],),
            ).fetchone()
            current = cx.execute(
                "SELECT current_detail_version_id,current_preparation_id FROM jobs WHERE id=?",
                (row["job_id"],),
            ).fetchone()
            review = (
                cx.execute("SELECT * FROM review_items WHERE id=?", (row["review_item_id"],)).fetchone()
                if row["review_item_id"] is not None
                else None
            )
            policies = (
                [
                    cx.execute(
                        "SELECT payload_json,payload_sha256 FROM scoring_policy_versions WHERE id=?",
                        (review[key],),
                    ).fetchone()
                    for key in ("starting_policy_id", "completion_policy_id")
                ]
                if review
                else []
            )
        if not all((fact, pref, selection, detail, prep, current)):
            raise MaterialIntegrityError("FROZEN_VERSION_MISSING")
        if int(detail["job_id"]) != int(row["job_id"]) or int(prep["detail_version_id"]) != int(row["detail_version_id"]):
            raise MaterialIntegrityError("FROZEN_VERSION_MISMATCH")
        if (
            sha256_text(str(detail["qualified_text"])) != detail["source_sha256"]
            or sha256_text(canonical_json(json.loads(detail["source_summary_json"]))) != prep["metadata_sha256"]
        ):
            raise MaterialIntegrityError("FROZEN_DETAIL_DRIFT")
        hashes = row["frozen_input"].get("hashes", {})
        stored_hashes = [
            str(fact["payload_sha256"]),
            str(pref["payload_sha256"]),
            str(selection["payload_sha256"]),
            str(detail["source_sha256"]),
            str(prep["payload_sha256"]),
        ]
        frozen_hashes = [str(hashes.get(key, "")) for key in ("fact", "preference", "selection", "detail_source", "preparation")]
        if stored_hashes != frozen_hashes:
            raise MaterialIntegrityError("FROZEN_HASH_DRIFT")
        for stored, key in ((fact, "candidate_facts"), (pref, "preferences"), (selection, "resume_selection")):
            value = json.loads(stored["payload_json"])
            if payload_hash(value) != stored["payload_sha256"] or canonical_json(value) != canonical_json(row["frozen_input"][key]):
                raise MaterialIntegrityError("FROZEN_PAYLOAD_DRIFT")
        if row["frozen_input"].get("resume_flow") == "general-v1":
            facts = CandidateFacts.model_validate(row["frozen_input"]["candidate_facts"])
            selected = ResumeSelection.model_validate(row["frozen_input"]["resume_selection"])
            if not selected.display_counts_confirmed:
                raise MaterialIntegrityError("DISPLAY_COUNTS_NOT_CONFIRMED")
            validate_selection_references(facts, selected)
            expected = {
                p.id: (
                    []
                    if p.tech_stack
                    else [
                        item.id
                        for item in p.content
                        if re.match(r"^\s*(?:[-*+]\s*)?(?:技术栈|技术环境)\s*[:：]", item.text)
                    ]
                )
                for p in facts.projects
            }
            if expected != row["frozen_input"].get("template_project_tech_stack_ids"):
                raise MaterialIntegrityError("TECH_STACK_SOURCE_DRIFT")
        if sha256_text(canonical_json(json.loads(prep["payload_json"]))) != prep["payload_sha256"] or canonical_json(
            json.loads(prep["payload_json"])
        ) != canonical_json(row["frozen_input"]["jd"]):
            raise MaterialIntegrityError("FROZEN_PREPARATION_DRIFT")
        if require_current_job and (
            current[0] is None
            or current[1] is None
            or int(current[0]) != int(row["detail_version_id"])
            or int(current[1]) != int(row["preparation_id"])
        ):
            raise MaterialIntegrityError("JOB_INPUT_DRIFT")
        frozen_review = row["frozen_input"].get("review_context")
        if row["review_item_id"] is not None:
            if (
                review is None
                or frozen_review is None
                or str(review["status"]) != "success"
                or int(review["job_id"]) != int(row["job_id"])
            ):
                raise MaterialIntegrityError("REVIEW_REFERENCE_DRIFT")
            keys = (
                "detail_version_id",
                "preparation_id",
                "fact_version_id",
                "preference_version_id",
                "starting_policy_id",
                "completion_policy_id",
                "input_sha256",
                "output_sha256",
            )
            if (
                any(str(review[key]) != str(frozen_review.get(key)) for key in keys)
                or sha256_text(str(review["input_payload_json"])) != review["input_sha256"]
            ):
                raise MaterialIntegrityError("REVIEW_REFERENCE_DRIFT")
            if any(
                policy is None
                or sha256_text(str(policy["payload_json"])) != policy["payload_sha256"]
                or str(policy["payload_sha256"]) != str(frozen_review.get(name))
                for policy, name in zip(policies, ("starting_policy_sha256", "completion_policy_sha256"))
            ):
                raise MaterialIntegrityError("REVIEW_POLICY_DRIFT")
        elif frozen_review is not None:
            raise MaterialIntegrityError("REVIEW_REFERENCE_DRIFT")
        return row["frozen_input"]

    def publish_resume(
        self,
        request_id: str,
        content: dict[str, Any],
        artifact: dict[str, Any],
        parent_id: str | None,
        *,
        version_id: str | None = None,
    ) -> dict[str, Any]:
        version_id = version_id or _id("resume")
        content_raw = canonical_json(content)
        artifact_raw = canonical_json(artifact)
        with transaction(self.path) as cx:
            cx.execute(
                "INSERT INTO resume_versions(id,request_id,parent_version_id,content_json,content_sha256,"
                "artifact_json,artifact_sha256,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    version_id,
                    request_id,
                    parent_id,
                    content_raw,
                    sha256_text(content_raw),
                    artifact_raw,
                    sha256_text(artifact_raw),
                    now_text(),
                ),
            )
            cx.execute("UPDATE material_requests SET resume_status='success' WHERE id=? AND status='running'", (request_id,))
            row = cx.execute("SELECT * FROM resume_versions WHERE id=?", (version_id,)).fetchone()
        return self._resume(row)

    def publish_greeting(
        self,
        request_id: str,
        resume_id: str | None,
        text: str,
        evidence: list[str],
        review_status: str,
        source: str,
        parent_id: str | None,
    ) -> dict[str, Any]:
        version_id = _id("greeting")
        digest = sha256_text(
            canonical_json({"text": text, "evidence_ids": evidence, "review_status": review_status})
        )
        with transaction(self.path) as cx:
            cx.execute(
                "INSERT INTO greeting_versions(id,request_id,resume_version_id,parent_version_id,source,text,"
                "evidence_ids_json,review_status,payload_sha256,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    version_id,
                    request_id,
                    resume_id,
                    parent_id,
                    source,
                    text,
                    canonical_json(evidence),
                    review_status,
                    digest,
                    now_text(),
                ),
            )
            cx.execute("UPDATE material_requests SET greeting_status='success' WHERE id=? AND status='running'", (request_id,))
            row = cx.execute("SELECT * FROM greeting_versions WHERE id=?", (version_id,)).fetchone()
        return self._greeting(row)

    def mark_part_failure(self, request_id: str, part: str, code: str) -> None:
        column = "resume_status" if part == "resume" else "greeting_status"
        with transaction(self.path) as cx:
            cx.execute(
                f"UPDATE material_requests SET {column}='failed',"
                "error_code=CASE WHEN error_code='' THEN ? ELSE error_code||','||? END WHERE id=?",
                (code, code, request_id),
            )

    def finish(self, request_id: str, correction_count: int) -> None:
        with transaction(self.path) as cx:
            row = cx.execute("SELECT resume_status,greeting_status FROM material_requests WHERE id=?", (request_id,)).fetchone()
            active = [str(row[0]), str(row[1])]
            non_skipped = [value for value in active if value != "skipped"]
            if non_skipped and all(value == "success" for value in non_skipped):
                status = "completed"
            elif non_skipped and all(value == "failed" for value in non_skipped):
                status = "failed"
            else:
                status = "partial"
            cx.execute(
                "UPDATE material_requests SET status=?,correction_count=?,finished_at=? WHERE id=? AND status='running'",
                (status, correction_count, now_text(), request_id),
            )

    def has_fresh_ready_greeting(self, job_id: int) -> bool:
        with connect(self.path) as cx:
            raw_job = cx.execute(
                "SELECT id,availability,current_detail_version_id,current_preparation_id FROM jobs WHERE id=?",
                (job_id,),
            ).fetchone()
            job = raw_job if job_material_eligible(cx, raw_job) else None
            fact = cx.execute("SELECT id FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
            pref = cx.execute("SELECT id FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
            row = cx.execute(
                """SELECT g.review_status,m.fact_version_id,m.preference_version_id,m.detail_version_id,m.preparation_id
                FROM greeting_versions g JOIN material_requests m ON m.id=g.request_id
                WHERE m.job_id=? ORDER BY g.seq DESC LIMIT 1""",
                (job_id,),
            ).fetchone()
        if not (job and fact and pref and row):
            return False
        return (
            row["review_status"] == "ready"
            and str(row["fact_version_id"]) == str(fact["id"])
            and str(row["preference_version_id"]) == str(pref["id"])
            and int(row["detail_version_id"]) == int(job["current_detail_version_id"] or 0)
            and int(row["preparation_id"]) == int(job["current_preparation_id"] or 0)
        )

    def latest_profile_version_ids(self) -> tuple[str | None, str | None]:
        with connect(self.path) as cx:
            fact = cx.execute("SELECT id FROM candidate_fact_versions ORDER BY seq DESC LIMIT 1").fetchone()
            pref = cx.execute("SELECT id FROM job_preference_versions ORDER BY seq DESC LIMIT 1").fetchone()
        return (str(fact["id"]) if fact else None, str(pref["id"]) if pref else None)

    def latest_greeting_for_job(self, job_id: int) -> dict[str, Any] | None:
        with connect(self.path) as cx:
            row = cx.execute(
                """SELECT g.* FROM greeting_versions g JOIN material_requests m ON m.id=g.request_id
                WHERE m.job_id=? ORDER BY g.seq DESC LIMIT 1""",
                (job_id,),
            ).fetchone()
        return self._greeting(row) if row else None

    def resume(self, resume_id: str) -> dict[str, Any]:
        with connect(self.path) as cx:
            row = cx.execute("SELECT * FROM resume_versions WHERE id=?", (resume_id,)).fetchone()
        if row is None:
            raise KeyError("RESUME_VERSION_NOT_FOUND")
        if not self._available(row):
            raise MaterialIntegrityError("RESUME_ARTIFACT_CLEANED")
        return self._resume(row)

    def latest_resume_for_job(self, job_id: int) -> dict[str, Any] | None:
        with connect(self.path) as cx:
            rows = cx.execute(
                "SELECT r.* FROM resume_versions r JOIN material_requests m ON m.id=r.request_id "
                "WHERE m.job_id=? AND m.resume_status='success' ORDER BY r.seq DESC",
                (job_id,),
            ).fetchall()
        return next((self._resume(row) for row in rows if self._available(row)), None)

    def latest_greeting(self, resume_id: str) -> dict[str, Any] | None:
        with connect(self.path) as cx:
            row = cx.execute(
                "SELECT * FROM greeting_versions WHERE resume_version_id=? ORDER BY seq DESC LIMIT 1",
                (resume_id,),
            ).fetchone()
        return self._greeting(row) if row else None

    def latest_greeting_for_request(self, request_id: str) -> dict[str, Any] | None:
        with connect(self.path) as cx:
            row = cx.execute(
                "SELECT * FROM greeting_versions WHERE request_id=? ORDER BY seq DESC LIMIT 1",
                (request_id,),
            ).fetchone()
        return self._greeting(row) if row else None

    def assert_expected_greeting(self, resume_id: str, expected: str | None) -> None:
        current = self.latest_greeting(resume_id)
        current_id = current["id"] if current else None
        if current_id != expected:
            raise MaterialConflict("GREETING_VERSION_CONFLICT")

    def artifact_page(self, resume_id: str, page: int) -> tuple[Path, str]:
        resume = self.resume(resume_id)
        pages = resume["artifact"].get("pages", [])
        if page < 1 or page > len(pages):
            raise KeyError("ARTIFACT_PAGE_NOT_FOUND")
        return Path(pages[page - 1]["path"]), str(pages[page - 1]["sha256"])
