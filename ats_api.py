"""Small local API sharing the Streamlit ATS extraction and SQLite store."""
from __future__ import annotations

import hmac
import json
import logging
import os
from pathlib import Path

from flask import Flask, jsonify, request

from ats_store import DuplicateCandidateError, backend_name, get_candidate, init_ats_db, list_candidates, save_ai_result, save_candidate
from utils import document_extractor
from utils.resume_analyzer import ResumeAnalyzer
from utils.ai_resume_analyzer import AIResumeAnalyzer
import sothema_quality as quality

logger = logging.getLogger(__name__)
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 11 * 1024 * 1024
analyzer = ResumeAnalyzer()
ai_analyzer = AIResumeAnalyzer()
init_ats_db()
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_AI_RESULT_BYTES = 64 * 1024
AI_PROVIDERS = {"local", "openai", "anthropic", "google", "groq"}
SUPPORTED_IMAGE_EXTENSIONS = set(getattr(document_extractor, "SUPPORTED_IMAGE_FORMATS", {}))
SUPPORTED_UPLOAD_EXTENSIONS = {".pdf", ".docx", *(f".{extension}" for extension in SUPPORTED_IMAGE_EXTENSIONS)}


@app.before_request
def require_api_token():
    configured_token = os.environ.get("SOTHEMA_INGEST_API_TOKEN", "")
    if not configured_token:
        return jsonify({"error": "API authentication is not configured"}), 503
    # Render health checks cannot attach custom Authorization headers. Keep this
    # endpoint available for process monitoring; all data and upload routes stay
    # protected by the bearer token below.
    if request.path == "/api/health":
        return None
    authorization = request.headers.get("Authorization", "")
    scheme, _, supplied_token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not supplied_token or not hmac.compare_digest(
        supplied_token, configured_token
    ):
        return jsonify({"error": "Bearer token required"}), 401


def json_value(value, fallback=None):
    try:
        return json.loads(value) if value else (fallback if fallback is not None else {})
    except (TypeError, json.JSONDecodeError):
        return fallback if fallback is not None else {}


def candidate_json(row):
    local = json_value(row["local_analysis_json"])
    meta = local.get("sothema") or {}
    name = row["full_name"] or row["source_filename"] or "Nom non détecté"
    parts = name.split(maxsplit=1)
    extraction = meta.get("extraction") or {}
    return {
        "id": str(row["id"]), "firstName": parts[0], "lastName": parts[1] if len(parts) > 1 else "",
        "email": row["email"] or "", "phone": row["phone"] or "", "summary": row["summary"] or "",
        "cvText": row["raw_text"] or "", "score": row["score"] if row["score"] is not None else local.get("ats_score"),
        "skills": meta.get("skills", local.get("skills", [])) or [],
        "processing": row["processing"] or "ready", "review": row["review"] or "a_examiner",
        "createdAt": row["created_at"], "updatedAt": row["updated_at"],
        "file": {"name": row["source_filename"], "type": row["file_type"],
                 "sizeKb": round((row["file_size"] or 0) / 1024), "hash": row["fingerprint"],
                 "pages": extraction.get("page_count", 1), "stored": True},
        "confidence": row["confidence"] if row["confidence"] is not None else meta.get("confidence"),
        "fieldConfidence": meta.get("field_confidence", {}),
        "readabilityConfidence": meta.get("readability_confidence"),
        "semanticConfidence": meta.get("semantic_confidence"),
        "confidenceReasons": meta.get("confidence_reasons", []),
        "extraction": extraction,
        "city": "", "targetRole": row["target_role"] or "", "department": "",
        "experienceYears": None, "languages": [], "education": [], "experience": [],
        "certifications": [], "mobility": "", "notes": row["notes"] or "",
    }


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "service": "sothema-ats", "storage": backend_name(),
                    "capabilities": document_extractor.runtime_capabilities()})


@app.get("/api/candidates")
def candidates():
    rows = list_candidates(request.args.get("q", ""))
    return jsonify({"candidates": [candidate_json(r) for r in rows], "count": len(rows)})


@app.get("/api/candidates/<int:cid>")
def candidate(cid):
    row = get_candidate(cid)
    if not row:
        return jsonify({"error": "Candidate not found"}), 404
    return jsonify(candidate_json(row))


@app.post("/api/candidates/upload")
def upload():
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        return jsonify({"error": "A PDF, DOCX or supported image file is required"}), 400
    filename = Path(uploaded.filename).name
    suffix = Path(filename).suffix.lower()
    content = uploaded.read()
    if suffix not in SUPPORTED_UPLOAD_EXTENSIONS:
        return jsonify({"error": "Only PDF, DOCX, PNG, JPG/JPEG, TIFF, BMP, GIF and WebP files are accepted"}), 400
    if len(content) > MAX_UPLOAD_BYTES:
        return jsonify({"error": "File exceeds the 10 MB limit"}), 413
    if suffix in {".pdf", ".docx"}:
        valid_signature = (suffix == ".pdf" and content.startswith(b"%PDF")) or (suffix == ".docx" and content.startswith(b"PK"))
        if not content or not valid_signature:
            return jsonify({"error": "File signature is invalid or the file is empty"}), 400
    else:
        try:
            document_extractor.validate_image(filename, content)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    try:
        # Keep the API upload path aligned with the website importer: use the
        # configured Nace parser first (when available), then local OCR/parser.
        parsed = None
        remote_parser = getattr(ai_analyzer, "nace", None)
        if remote_parser is not None and getattr(remote_parser, "is_configured", False):
            parsed = remote_parser.parse_document(filename, content)
        remote_text = (parsed or {}).get("text") if isinstance(parsed, dict) else None
        if remote_text:
            extraction = document_extractor.ExtractionResult(filename, suffix.lstrip("."), page_count=1)
            extraction.display_text = remote_text
            extraction.normalized_text = remote_text
            extraction.methods = ["nace_parse"]
            extraction.readability_confidence = 0.9
            raw = remote_text
        else:
            extraction = document_extractor.extract_document(filename, content)
            raw = extraction.display_text or extraction.normalized_text
        if not raw.strip():
            return jsonify({"error": "Could not extract readable text", "extraction": extraction.as_dict()}), 422
        analysis = quality.prepare_analysis(raw, analyzer, extraction=extraction)
        if analysis.get("error") or analysis.get("document_type") != "resume":
            return jsonify({"error": "Document does not appear to be a CV", "document_type": analysis.get("document_type"),
                            "extraction": extraction.as_dict()}), 422
        # Apply the same source-verified profile extraction used by direct web
        # uploads. If no provider is configured, local extraction remains the
        # fallback and the candidate can still be reviewed manually.
        if ai_analyzer.profile_extraction_available:
            profile_result = ai_analyzer.extract_profile_from_document(
                filename, content, raw,
                header_context=quality.profile_header_context(extraction),
            )
            if isinstance(profile_result, dict) and profile_result.get("profile"):
                try:
                    analysis = quality.apply_ai_profile(
                        analysis, profile_result["profile"], raw,
                        name_source_text=quality.profile_header_context(extraction),
                    )
                except Exception:
                    logger.exception("Profile extraction verification failed")
        meta = analysis["sothema"]
        cid = save_candidate(filename, content, raw, analysis, full_name=meta["name"],
                             score=int(analysis.get("ats_score") or 0), confidence=meta["confidence"])
    except DuplicateCandidateError as duplicate:
        return jsonify({"error": "Exact duplicate", "candidateId": duplicate.candidate_id}), 409
    except Exception:
        logger.exception("CV processing failed")
        return jsonify({"error": "Processing failed"}), 422
    row = get_candidate(cid)
    return jsonify(candidate_json(row)), 201


@app.post("/api/candidates/<int:cid>/ai-analysis")
def ai_analysis(cid):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "A JSON object body is required"}), 400
    provider = body.get("provider", "local")
    result = body.get("result", {})
    if not isinstance(provider, str) or provider not in AI_PROVIDERS:
        return jsonify({"error": "Unsupported provider"}), 400
    if not isinstance(result, dict):
        return jsonify({"error": "result must be a JSON object"}), 400
    if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > MAX_AI_RESULT_BYTES:
        return jsonify({"error": "result exceeds the 64 KB limit"}), 413
    if not get_candidate(cid):
        return jsonify({"error": "Candidate not found"}), 404
    save_ai_result(cid, provider, result)
    return jsonify({"ok": True, "provider": provider})


@app.errorhandler(413)
def payload_too_large(_error):
    return jsonify({"error": "Request exceeds the size limit"}), 413


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")), debug=False)
