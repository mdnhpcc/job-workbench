from __future__ import annotations

import base64
import binascii
import io
import hashlib
import multiprocessing
import re
import subprocess
import time
import uuid
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from xml.etree import ElementTree
from xml.parsers import expat
from pydantic import ValidationError

from backend.profiles.schemas import CandidateFacts, NamedFact, ProjectFact, SourceRef, TextFact, WorkFact


MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_DOCX_UNCOMPRESSED = 64 * 1024 * 1024
PARSE_TIMEOUT_SECONDS = 30
_DOCX_XML_FORBIDDEN_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)", re.I)
_OOXML_HYPERLINK_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
_SAFE_EXTERNAL_HYPERLINK_PREFIXES = ("http://", "https://", "mailto:")


class ImportFailure(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _document_worker(sender, suffix: str, content: bytes) -> None:
    try:
        if suffix == ".md":
            result = ImportManager._parse_md(content)
        elif suffix == ".docx":
            result = ImportManager._parse_docx(content)
        elif suffix == ".pdf":
            result = ImportManager._parse_pdf_with_pdfminer(content)
        else:
            raise ImportFailure("IMPORT_UNSUPPORTED")
        sender.send(("ok", result))
    except ImportFailure as exc:
        sender.send(("error", exc.code))
    except Exception:
        sender.send(("error", "IMPORT_PARSE_FAILED"))
    finally:
        sender.close()


def parse_document_with_timeout(
    suffix: str,
    content: bytes,
    *,
    timeout_seconds: float = PARSE_TIMEOUT_SECONDS,
    worker=_document_worker,
) -> tuple[str, list[str]]:
    """Parse MD/DOCX in a disposable process that can be terminated at the deadline."""

    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=worker, args=(sender, suffix, content), name="job-workbench-import-parser")
    process.start()
    sender.close()
    message = None
    try:
        if receiver.poll(timeout_seconds):
            try:
                message = receiver.recv()
            except EOFError as exc:
                raise ImportFailure("IMPORT_PARSE_FAILED") from exc
        else:
            process.terminate()
            process.join(2)
            if process.is_alive():
                process.kill()
                process.join(2)
            raise ImportFailure("IMPORT_PARSE_FAILED")
    finally:
        receiver.close()
        if process.is_alive():
            process.terminate()
        process.join(2)
        if process.is_alive():
            process.kill()
            process.join(2)
    if not message or message[0] != "ok":
        raise ImportFailure(message[1] if message and len(message) > 1 else "IMPORT_PARSE_FAILED")
    return message[1]


@dataclass
class ImportIntent:
    token: str
    filename: str
    size: int
    created: float


class ImportManager:
    def __init__(self, imports_root: Path, pdftotext_path: Path, model_adapter=None, *, observability=None):
        self.imports_root = imports_root
        self.pdftotext_path = pdftotext_path
        self._intents: dict[str, ImportIntent] = {}
        self._previews: dict[str, tuple[float, dict]] = {}
        self._pdf_styles: dict[str, list] = {}
        self._lock = Lock()
        self.model_adapter = model_adapter
        self.observability = observability

    def create_intent(self, filename: str, size: int) -> dict[str, str | int]:
        suffix = Path(filename).suffix.lower()
        if suffix not in {".md", ".docx", ".pdf"}:
            raise ImportFailure("IMPORT_UNSUPPORTED")
        if size < 1 or size > MAX_FILE_BYTES:
            raise ImportFailure("CAPACITY_EXCEEDED")
        token = uuid.uuid4().hex
        with self._lock:
            self._intents[token] = ImportIntent(token, Path(filename).name, size, time.monotonic())
        return {"intent_token": token, "filename": Path(filename).name, "size": size}

    def create_preview(self, token: str, filename: str, encoded: str, flow: str = "general") -> dict:
        with self._lock:
            intent = self._intents.pop(token, None)
        if intent is None or time.monotonic() - intent.created > 300:
            raise ImportFailure("IMPORT_CONFIRMATION_REQUIRED")
        if intent.filename != Path(filename).name:
            raise ImportFailure("IMPORT_CONFIRMATION_REQUIRED")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ImportFailure("IMPORT_PARSE_FAILED") from exc
        if len(content) != intent.size or len(content) > MAX_FILE_BYTES:
            raise ImportFailure("CAPACITY_EXCEEDED")
        self.imports_root.mkdir(parents=True, exist_ok=True)
        suffix = Path(intent.filename).suffix.lower()
        server_path = self.imports_root / f"{uuid.uuid4().hex}{suffix}"
        server_path.write_bytes(content)
        if suffix in {".md", ".docx"}:
            text, locators = parse_document_with_timeout(suffix, content)
            source_kind = suffix[1:]
        else:
            text, locators = self._parse_pdf(server_path)
            source_kind = "pdf"
        if flow == "model":
            facts = CandidateFacts()
            unclassified = []
        else:
            try:
                facts, unclassified = parse_structured_text(text, source_kind, locators)
            except ValidationError as exc:
                raise ImportFailure("CAPACITY_EXCEEDED") from exc
        preview_id = f"preview_{uuid.uuid4().hex}"
        local_styles = None
        if suffix == ".pdf":
            from backend.materials.presentation import pdf_style_source, bind_pdf_styles
            try:
                local_styles = pdf_style_source(server_path)
            except Exception as exc:
                raise ImportFailure("IMPORT_PARSE_FAILED") from exc
            facts = CandidateFacts.model_validate({**facts.model_dump(mode="json"),
                "presentation": bind_pdf_styles(facts.model_dump(mode="json"), local_styles)})
        result = {
            "preview_id": preview_id,
            "filename": intent.filename,
            "facts": facts.model_dump(mode="json"),
            "unclassified": unclassified,
            "warnings": (["存在未可靠归类文字，请在保存前明确处理。"] if unclassified else []),
            "raw_text": text,
            "source": {"kind": source_kind, "filename": intent.filename,
                       "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)},
        }
        if flow == "model":
            result["classification"] = "awaiting-model-consent"
        with self._lock:
            self._previews[preview_id] = (time.monotonic(), result)
            if local_styles is not None:
                self._pdf_styles[preview_id] = local_styles
        return result

    def classify_preview(self, preview_id: str, consent: bool) -> dict:
        from backend.profiles.model_import import classify
        if not consent or not self.has_preview(preview_id):
            raise ValueError("IMPORT_MODEL_CONSENT_REQUIRED")
        with self._lock:
            preview = self._previews[preview_id][1]
            if preview.get("classification") != "awaiting-model-consent":
                raise ValueError("IMPORT_MODEL_ALREADY_ATTEMPTED")
            # Consume before invocation, including unknown/timeout outcomes. No automatic replay.
            preview["classification"] = "model-attempted"
        result = classify(preview, self.model_adapter, observability=self.observability)
        if result.get("classification") == "model-direct-v2":
            from backend.materials.presentation import bind_pdf_styles
            local_styles = self._pdf_styles.get(preview_id)
            if local_styles is not None:
                result["facts"] = {**result["facts"], "presentation": bind_pdf_styles(result["facts"], local_styles)}
                if not result["facts"]["presentation"]:
                    result["facts"].pop("presentation")
        with self._lock:
            self._previews[preview_id] = (time.monotonic(), result)
        return result

    def reviewed_preview(self, preview_id: str, handled_sources: list[str], payload: CandidateFacts | None = None, resolutions: list[dict] | None = None, review_confirmed: bool = False) -> dict:
        if not self.has_preview(preview_id):
            raise ValueError("unknown preview")
        with self._lock:
            preview = self._previews[preview_id][1]
            classification = preview.get("classification")
            if classification is not None:
                if classification != "model-direct-v2":
                    raise ValueError("IMPORT_MODEL_CLASSIFICATION_REQUIRED")
                if review_confirmed is not True:
                    raise ValueError("IMPORT_REVIEW_CONFIRMATION_REQUIRED")
                if payload is None:
                    raise ValueError("IMPORT_REVIEW_PAYLOAD_REQUIRED")
                # The edited master is the authority after explicit human review.
                # Preserve file provenance for surviving IDs, and mark additions
                # as manual; user editing never invents character-level evidence.
                def entries(value):
                    for section in ("basic_info", "summary", "education", "certificates", "skills"):
                        yield from value.get(section, [])
                    for section in ("projects", "work_experiences"):
                        for parent in value.get(section, []):
                            yield parent
                            yield from parent.get("content", [])
                            yield from parent.get("groups", [])
                origins = {item["id"]: item["source"] for item in entries(preview["facts"])}
                for item in [*payload.basic_info, *payload.summary, *payload.education, *payload.certificates, *payload.skills,
                             *payload.projects, *payload.work_experiences,
                             *(child for parent in [*payload.projects, *payload.work_experiences] for child in [*parent.content, *parent.groups])]:
                    item.source = SourceRef.model_validate(origins.get(item.id, {"kind": "manual", "locator": "manual-editor"}))
                return {**{key: preview[key] for key in ("filename", "source", "raw_text", "model_response", "classification") if key in preview},
                        "review_confirmed": True, "pending_content_reviewed": preview["unclassified"]}
            expected = {item["source"] for item in preview["unclassified"]}
            resolutions = resolutions or []
            if {item["source"] for item in resolutions} != expected or len(resolutions) != len(expected):
                raise ValueError("IMPORT_UNCLASSIFIED_NOT_REVIEWED")
            if payload is None:
                raise ValueError("IMPORT_REVIEW_PAYLOAD_REQUIRED")
            indexed = {}
            for section in ("basic_info", "summary", "education", "certificates", "skills"):
                indexed.update({item.id: item.model_dump(mode="json") for item in getattr(payload, section)})
            for section in ("projects", "work_experiences"):
                for parent in getattr(payload, section):
                    indexed.update({item.id: item.model_dump(mode="json") for item in parent.content})
            originals = {item["source"]: item for item in preview["unclassified"]}
            original_ids = set()
            for section in ("basic_info", "summary", "education", "certificates", "skills"):
                original_ids.update(item["id"] for item in preview["facts"].get(section, []))
            for section in ("projects", "work_experiences"):
                for parent in preview["facts"].get(section, []):
                    original_ids.add(parent["id"])
                    original_ids.update(item["id"] for item in parent["content"])
                    original_ids.update(item["id"] for item in parent.get("groups", []))
            used = set()
            for resolution in resolutions:
                if resolution.get("action") == "exclude":
                    if not isinstance(resolution.get("reason"), str) or not resolution["reason"].strip():
                        raise ValueError("IMPORT_EXCLUSION_REASON_REQUIRED")
                elif resolution.get("action") == "mapped":
                    identifier = resolution.get("target_id")
                    target = indexed.get(identifier)
                    original = originals[resolution["source"]]
                    if target is None or identifier in used or identifier in original_ids or target["text"] != original["text"] or f'{target["source"]["kind"]}:{target["source"]["locator"]}' != original["source"]:
                        raise ValueError("IMPORT_RESOLUTION_TARGET_INVALID")
                    used.add(identifier)
                else:
                    raise ValueError("IMPORT_RESOLUTION_INVALID")
            if preview.get("classification") in {"awaiting-model-consent", "model-attempted"}:
                raise ValueError("IMPORT_MODEL_CLASSIFICATION_REQUIRED")
            # Bidirectional inventory: original fields and children survive;
            # the only additions are distinct, source-verified resolutions.
            # Parent headers/groups stay exact while their child lists may
            # receive a reviewed occurrence in an existing permitted group.
            value = payload.model_dump(mode="json")
            additions = set()
            def verify_items(original_items, current_items, *, allow_additions=True):
                identifiers = {item["id"] for item in original_items}
                if [item for item in current_items if item["id"] in identifiers] != original_items:
                    raise ValueError("IMPORT_MAPPED_SOURCE_CHANGED")
                for item in current_items:
                    if item["id"] not in identifiers:
                        if not allow_additions or item["id"] not in used:
                            raise ValueError("IMPORT_UNREFERENCED_ADDITION")
                        additions.add(item["id"])
            for section in ("basic_info", "summary", "education", "certificates", "skills"):
                verify_items(preview["facts"].get(section, []), value.get(section, []), allow_additions=section != "basic_info")
            for section in ("projects", "work_experiences"):
                original_parents = preview["facts"].get(section, [])
                current_parents = value.get(section, [])
                if [item["id"] for item in current_parents] != [item["id"] for item in original_parents]:
                    raise ValueError("IMPORT_MAPPED_SOURCE_CHANGED")
                for original, current in zip(original_parents, current_parents):
                    if {key: item for key, item in current.items() if key != "content"} != {key: item for key, item in original.items() if key != "content"}:
                        raise ValueError("IMPORT_MAPPED_SOURCE_CHANGED")
                    verify_items(original["content"], current["content"])
            if additions != used:
                raise ValueError("IMPORT_RESOLUTION_TARGET_INVALID")
            return {**{key: preview[key] for key in ("filename", "source", "raw_text", "audit", "classification") if key in preview}, "unclassified_resolutions": resolutions}

    def has_preview(self, preview_id: str) -> bool:
        with self._lock:
            stored = self._previews.get(preview_id)
            if stored is None:
                return False
            if time.monotonic() - stored[0] > 1800:
                self._previews.pop(preview_id, None)
                self._pdf_styles.pop(preview_id, None)
                return False
            return True

    @staticmethod
    def _parse_md(content: bytes) -> tuple[str, list[str]]:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ImportFailure("IMPORT_PARSE_FAILED") from exc
        return text, [f"line:{index}" for index, _ in enumerate(text.splitlines(), 1)]

    @staticmethod
    def _parse_safe_xml(raw: bytes) -> ElementTree.Element:
        if _DOCX_XML_FORBIDDEN_RE.search(raw):
            raise ImportFailure("IMPORT_PARSE_FAILED")
        forbidden = False

        def _reject_dtd(*_args, **_kwargs) -> None:
            nonlocal forbidden
            forbidden = True
            raise ImportFailure("IMPORT_PARSE_FAILED")

        validator = expat.ParserCreate()
        validator.StartDoctypeDeclHandler = _reject_dtd
        validator.EntityDeclHandler = _reject_dtd
        validator.UnparsedEntityDeclHandler = _reject_dtd
        validator.ExternalEntityRefHandler = _reject_dtd
        try:
            validator.Parse(raw, True)
            if forbidden:
                raise ImportFailure("IMPORT_PARSE_FAILED")
            return ElementTree.fromstring(raw)
        except ImportFailure:
            raise
        except (ElementTree.ParseError, expat.ExpatError, ValueError) as exc:
            raise ImportFailure("IMPORT_PARSE_FAILED") from exc

    @staticmethod
    def _validate_docx_relationships(rels: bytes) -> None:
        root = ImportManager._parse_safe_xml(rels)
        for elem in root.iter():
            local = elem.tag.rsplit("}", 1)[-1] if "}" in elem.tag else elem.tag
            if local.lower() != "relationship":
                continue
            attrs: dict[str, str] = {}
            for k, v in elem.attrib.items():
                key_lower = (k.rsplit("}", 1)[-1] if "}" in k else k).lower()
                if key_lower in attrs:
                    raise ImportFailure("IMPORT_PARSE_FAILED")
                attrs[key_lower] = v
            target_mode = (attrs.get("targetmode") or "").strip().lower()
            if not target_mode or target_mode == "internal":
                continue
            if target_mode != "external":
                raise ImportFailure("IMPORT_PARSE_FAILED")
            rel_type = (attrs.get("type") or "").strip()
            target = (attrs.get("target") or "").strip()
            target_lower = target.lower()
            if rel_type != _OOXML_HYPERLINK_REL_TYPE:
                raise ImportFailure("IMPORT_PARSE_FAILED")
            if not any(
                target_lower.startswith(prefix) and len(target) > len(prefix)
                for prefix in _SAFE_EXTERNAL_HYPERLINK_PREFIXES
            ):
                raise ImportFailure("IMPORT_PARSE_FAILED")

    @staticmethod
    def _parse_docx(content: bytes) -> tuple[str, list[str]]:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                infos = archive.infolist()
                total = sum(item.file_size for item in infos)
                if total > MAX_DOCX_UNCOMPRESSED:
                    raise ImportFailure("CAPACITY_EXCEEDED")
                doc_infos = [info for info in infos if info.filename.lower() == "word/document.xml"]
                if len(doc_infos) != 1 or doc_infos[0].filename != "word/document.xml":
                    raise ImportFailure("IMPORT_PARSE_FAILED")
                for info in infos:
                    if info.filename.lower().endswith(".rels"):
                        ImportManager._validate_docx_relationships(archive.read(info))
                xml = archive.read(doc_infos[0])
        except (zipfile.BadZipFile, KeyError) as exc:
            raise ImportFailure("IMPORT_PARSE_FAILED") from exc
        root = ImportManager._parse_safe_xml(xml)
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paragraphs: list[str] = []
        for paragraph in root.iter(f"{ns}p"):
            line = "".join((node.text or "") for node in paragraph.iter(f"{ns}t"))
            if line.strip():
                paragraphs.append(line)
        # Retain explicit Word heading semantics without modifying extracted text.
        locators: list[str] = []
        for paragraph in root.iter(f"{ns}p"):
            line = "".join((node.text or "") for node in paragraph.iter(f"{ns}t"))
            if not line.strip():
                continue
            style = paragraph.find(f"{ns}pPr/{ns}pStyle")
            value = style.get(f"{ns}val", "") if style is not None else ""
            heading = bool(re.fullmatch(r"(?:Heading[1-9]|Title|标题[1-9])", value, re.I)) or paragraph.find(f"{ns}pPr/{ns}outlineLvl") is not None
            locators.append(f"paragraph:{len(locators) + 1}" + (":heading" if heading else ""))
        return "\n".join(paragraphs), locators

    @staticmethod
    def _build_pdf_locators(text: str) -> list[str]:
        lines = text.splitlines(keepends=True)
        page, locators = 1, []
        for index, line in enumerate(lines, 1):
            locators.append(f"page:{page}:line:{index}")
            page += line.count("\f")
        return locators

    @staticmethod
    def _parse_pdf_with_pdfminer(content: bytes) -> tuple[str, list[str]]:
        from pdfminer.high_level import extract_text
        from pdfminer.pdfdocument import (
            PDFEncryptionError,
            PDFPasswordIncorrect,
            PDFTextExtractionNotAllowed,
        )
        from pdfminer.pdfparser import PDFSyntaxError
        from pdfminer.psparser import PSEOF, PSSyntaxError

        try:
            text = extract_text(io.BytesIO(content))
        except (PDFPasswordIncorrect, PDFEncryptionError, PDFTextExtractionNotAllowed) as exc:
            raise ImportFailure("IMPORT_PDF_ENCRYPTED") from exc
        except (PDFSyntaxError, PSEOF, PSSyntaxError, TypeError, ValueError, KeyError, IndexError) as exc:
            raise ImportFailure("IMPORT_PDF_DAMAGED") from exc
        except Exception as exc:
            raise ImportFailure("IMPORT_PDF_DAMAGED") from exc
        if not text.strip():
            raise ImportFailure("IMPORT_PDF_NO_TEXT")
        return text, ImportManager._build_pdf_locators(text)

    def _parse_pdf(self, path: Path) -> tuple[str, list[str]]:
        if not self.pdftotext_path.is_file():
            return parse_document_with_timeout(".pdf", path.read_bytes())
        try:
            result = subprocess.run(
                [str(self.pdftotext_path), "-enc", "UTF-8", "-layout", str(path), "-"],
                capture_output=True,
                timeout=PARSE_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ImportFailure("IMPORT_PARSE_FAILED") from exc
        if result.returncode != 0:
            error = result.stderr.decode("utf-8", errors="replace").lower()
            raise ImportFailure("IMPORT_PDF_ENCRYPTED" if "password" in error or "encrypted" in error else "IMPORT_PDF_DAMAGED")
        try:
            text = result.stdout.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError as exc:
            raise ImportFailure("IMPORT_PARSE_FAILED") from exc
        if not text.strip():
            raise ImportFailure("IMPORT_PDF_NO_TEXT")
        return text, self._build_pdf_locators(text)


HEADINGS = {
    "基本信息": "basic_info", "个人信息": "basic_info", "联系方式": "basic_info",
    "个人总结": "summary", "个人简介": "summary", "自我评价": "summary", "个人优势": "summary", "专业总结": "summary",
    "教育经历": "education", "教育背景": "education", "教育": "education",
    "证书": "certificates", "资格证书": "certificates", "荣誉证书": "certificates", "证书荣誉": "certificates",
    "技能": "skills", "专业技能": "skills", "技能清单": "skills", "技术能力": "skills", "技术技能": "skills",
    "项目经历": "projects", "项目经验": "projects", "项目实践": "projects",
    "工作经历": "work_experiences", "工作经验": "work_experiences", "实习经历": "work_experiences",
}


def heading_comparison(raw: str) -> str:
    """Normalize glyphs for heading recognition only; never persist this value."""
    return unicodedata.normalize("NFKC", raw).translate(str.maketrans(
        "個資訊總結優勢專業學歷經證書榮譽技術項實踐職習聯繫絡驗獎與貢責績獻內崗點",
        "个资讯总结优势专业学历经证书荣誉技术项实践职习联系络验奖与贡责绩献内岗点"))


def source_heading(raw: str, locator: str = "") -> tuple[str | None, bool]:
    """Return a known section or an uncertain boundary; never rewrite source text.

    Formatting and common Chinese glyph variants are lookup-only. An unknown
    document heading or conservative section label is pending, never a free
    heading merely because a model declared it (or because its line is short).
    """
    value = heading_comparison(raw).strip()
    explicit = locator.endswith(":heading") or bool(re.match(r"^#{1,6}\s+\S", value))
    value = re.sub(r"^[#*+\-\s]+", "", value).strip()
    value = re.sub(r"^(?:[（(]?[一二三四五六七八九十\d]+[)）.、])\s*", "", value)
    value = value.strip().strip("*_").strip().rstrip(":").strip()
    if len(value) >= 2 and (value[0], value[-1]) in {("【", "】"), ("[", "]")}:
        value = value[1:-1]
    value = value.strip().rstrip(":").strip()
    key = re.sub(r"\s+", "", value)
    if key in HEADINGS:
        return HEADINGS[key], True
    # Families of standalone section labels, not substring matches in prose.
    families = (
        (r"(?:职业|专业|技能|技术|资格|资质|荣誉|相关|个人)?证书(?:[与及、/]荣誉)?|证书[与及、/]?资质", "certificates"),
        (r"(?:个人|基本)(?:资料|资讯)|联络方式", "basic_info"),
        (r"(?:学历|学习)(?:经历|背景)", "education"),
        (r"(?:职业|任职|实习)(?:经历|经验)", "work_experiences"),
    )
    for pattern, section in families:
        if re.fullmatch(pattern, key):
            return section, True
    if key.casefold() in {"简历", "个人简历", "resume"}:
        return "resume_title", True
    uncertain = bool(re.fullmatch(
        r"(?:求职意向|职业目标|兴趣爱好|个人作品|作品展示|补充说明|附录|其他|"
        r"[\u4e00-\u9fff]{0,8}(?:经历|背景|情况|信息|意向|爱好|活动|评价|总结|优势|能力|奖励|荣誉|证书|技能))", key))
    if re.match(r"^(?:负责|完成|熟悉|具备|参与|使用|擅长|掌握|提升|实现|设计|开发|支持|优化|维护)", key):
        uncertain = False
    return None, explicit or uncertain


def _clean_line(line: str) -> str:
    return re.sub(r"^[#*+\-\s]+", "", line).strip()


def parse_structured_text(text: str, kind: str, locators: list[str]) -> tuple[CandidateFacts, list[dict[str, str]]]:
    sections: dict[str, list[tuple[str, str]]] = {value: [] for value in HEADINGS.values()}
    unclassified: list[dict[str, str]] = []
    current: str | None = None
    for index, raw in enumerate(text.splitlines()):
        line = _clean_line(raw)
        if not line:
            continue
        heading = re.sub(r"\s+", "", line.rstrip(":："))
        if heading in HEADINGS:
            current = HEADINGS[heading]
            continue
        locator = locators[index] if index < len(locators) else f"entry:{index + 1}"
        # A short standalone Chinese title is ambiguous, never evidence that it
        # belongs to the preceding known section. Require manual classification.
        if raw.lstrip().startswith("#") or locator.endswith(":heading") or re.fullmatch(r"[\u4e00-\u9fff]{2,12}[:：]?", line):
            current = None
            unclassified.append({"text": line, "source": f"{kind}:{locator}"})
            continue
        if current is None:
            unclassified.append({"text": line, "source": f"{kind}:{locator}"})
        else:
            sections[current].append((line, locator))

    def source(locator: str) -> SourceRef:
        return SourceRef(kind=kind, locator=locator)  # type: ignore[arg-type]

    def texts(name: str) -> list[TextFact]:
        return [TextFact(id=f"{name}_{uuid.uuid4().hex}", text=line, source=source(locator)) for line, locator in sections[name]]

    basic: list[NamedFact] = []
    for line, locator in sections["basic_info"]:
        parts = re.split(r"[:：]", line, maxsplit=1)
        if len(parts) == 2 and all(part.strip() for part in parts):
            basic.append(NamedFact(id=f"basic_{uuid.uuid4().hex}", label=parts[0].strip(), text=parts[1].strip(), source=source(locator)))
        else:
            unclassified.append({"text": line, "source": f"{kind}:{locator}"})

    def parents(name: str, work: bool) -> list[ProjectFact] | list[WorkFact]:
        result: list = []
        current_parent: dict | None = None
        for line, locator in sections[name]:
            parts = re.split(r"[:：]", line, maxsplit=1)
            label, value = (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else ("内容", line)
            first_labels = {"公司", "公司名称", "企业名称"} if work else {"名称", "项目", "项目名称"}
            if label in first_labels:
                if current_parent:
                    result.append(current_parent)
                current_parent = {"name": value, "locator": locator, "role": "", "time": "", "content": [], "seen": set()}
            elif current_parent is None:
                unclassified.append({"text": line, "source": f"{kind}:{locator}"})
            elif label in {"职位", "角色", "担任职位", "项目角色"}:
                if "role" in current_parent["seen"]:
                    unclassified.append({"text": line, "source": f"{kind}:{locator}"})
                else:
                    current_parent["role"] = value
                    current_parent["seen"].add("role")
            elif label in {"时间", "起止时间", "工作时间", "项目时间"}:
                if "time" in current_parent["seen"]:
                    unclassified.append({"text": line, "source": f"{kind}:{locator}"})
                else:
                    current_parent["time"] = value
                    current_parent["seen"].add("time")
            elif label == "内容":
                current_parent["content"].append((value, locator))
            elif not work and label in {"技术栈", "技术环境"}:
                current_parent["content"].append((line, locator))
            else:
                unclassified.append({"text": line, "source": f"{kind}:{locator}"})
        if current_parent:
            result.append(current_parent)
        built: list = []
        for parent in result:
            item_id = ("work_" if work else "project_") + uuid.uuid4().hex
            content = [TextFact(id=f"{item_id}_item_{uuid.uuid4().hex}", text=value, source=source(locator)) for value, locator in parent["content"]]
            if work:
                built.append(WorkFact(id=item_id, company=parent["name"], position=parent["role"], time=parent["time"], source=source(parent["locator"]), content=content))
            else:
                built.append(ProjectFact(id=item_id, name=parent["name"], role=parent["role"], time=parent["time"], source=source(parent["locator"]), content=content))
        return built

    facts = CandidateFacts(
        basic_info=basic,
        summary=texts("summary"),
        education=texts("education"),
        certificates=texts("certificates"),
        projects=parents("projects", False),
        work_experiences=parents("work_experiences", True),
        skills=texts("skills"),
    )
    return facts, unclassified
