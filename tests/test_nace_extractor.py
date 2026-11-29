from types import SimpleNamespace

import pytest

import sothema_quality as quality
from utils import nace_extractor
from utils.nace_extractor import NaceProfileExtractor, profile_from_result, text_from_parse_result

CV_TEXT = """Salma Bennani
Responsable Assurance Qualité
salma.bennani@example.com | +212 600 000 001 | Casablanca
FORMATION
Doctorat en pharmacie — Université Mohammed V
Master qualité — ENCG Settat"""

EXTRACT_RESULT = {
    "result_type": "extract",
    "data": {
        "name": "Salma Bennani", "email": "salma.bennani@example.com", "location": "Casablanca",
        "headline": "Responsable Assurance Qualité", "phone": None,
        "education": ["Doctorat en pharmacie — Université Mohammed V", "Master qualité — ENCG Settat"],
        "nationality": "Marocaine",
    },
    "fields": [
        {"path": "/name", "value": "Salma Bennani", "status": "found",
         "citations": [{"location": {"kind": "page_region", "page": 1, "polygons": []}, "source_text": "Salma Bennani"}]},
        {"path": "/email", "status": "found", "citations": [{"source_text": "salma.bennani@example.com"}]},
        {"path": "/location", "status": "found", "citations": [{"source_text": "+212 600 000 001 | Casablanca"}]},
        {"path": "/headline", "status": "found", "citations": [{"source_text": "Responsable Assurance Qualité"}]},
        {"path": "/phone", "status": "not_found", "citations": []},
        {"path": "/education/1", "status": "found", "citations": [{"source_text": "Master qualité — ENCG Settat"}]},
        {"path": "/education/0", "status": "found",
         "citations": [{"source_text": "Doctorat en pharmacie — Université Mohammed V"}]},
    ],
    "units": 1, "warnings": [],
}


def test_profile_from_result_maps_citations_to_source_quotes():
    profile = profile_from_result(EXTRACT_RESULT)
    assert "nationality" not in profile
    assert profile["source_quotes"]["name"] == "Salma Bennani"
    assert profile["source_quotes"]["education"] == ["Doctorat en pharmacie — Université Mohammed V",
                                                     "Master qualité — ENCG Settat"]
    assert "phone" not in profile["source_quotes"]


def test_text_from_parse_result_reads_nace_document_renderings():
    assert text_from_parse_result({"document": {"markdown": "# JOHN DOE\nGraphic Designer"}}) == (
        "# JOHN DOE\nGraphic Designer")
    assert text_from_parse_result({"document": {"blocks": [
        {"type": "heading", "content": "JOHN DOE"},
        {"type": "paragraph", "text": "Graphic Designer"},
    ]}}) == "JOHN DOE\nGraphic Designer"


def test_list_field_cited_as_a_whole_keeps_every_citation():
    profile = profile_from_result({"data": {"languages": ["Français", "Anglais"]},
                                   "fields": [{"path": "/languages", "status": "found",
                                               "citations": [{"source_text": "Français"}, {"source_text": "Anglais"}]}]})
    assert profile["source_quotes"]["languages"] == ["Français", "Anglais"]


def test_nace_values_still_go_through_source_verification():
    profile = profile_from_result(EXTRACT_RESULT)
    profile["headline"] = "Directrice générale"  # not in the CV: must be dropped
    verified = quality.normalize_ai_profile(profile, CV_TEXT)
    assert verified["name"] == "Salma Bennani"
    assert verified["email"] == "salma.bennani@example.com"
    assert "headline" not in verified
    assert "nationality" not in verified
    assert verified["needs_human_review"] is True


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, extract_responses):
        self.calls = []
        self.extract_responses = list(extract_responses)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/upload-grants"):
            return FakeResponse(200, {"workspace_id": "ws1", "upload_url": "https://up.example/files", "token": "tok"})
        if url == "https://up.example/files":
            return FakeResponse(200, {"job_id": "u1", "status": "succeeded", "result": {"file": {"file_id": "f1"}}})
        return self.extract_responses.pop(0)

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return FakeResponse(200, {"job_id": "x1", "status": "succeeded", "result": EXTRACT_RESULT})

    def delete(self, url, **kwargs):
        self.calls.append(("DELETE", url, kwargs))
        return FakeResponse(200, {"status": "deleted"})


def test_extract_uploads_file_requests_citations_and_deletes_it(monkeypatch):
    session = FakeSession([FakeResponse(200, {"job_id": "x1", "status": "succeeded", "result": EXTRACT_RESULT})])
    result = NaceProfileExtractor(api_key="k", base_url="https://nace.test", session=session).extract_profile(
        "CV Salma.pdf", b"%PDF-1.4 ...")
    assert result["provider"] == "Nace"
    assert result["profile"]["name"] == "Salma Bennani"
    extract_call = next(c for c in session.calls if c[1].endswith("/v1/documents/extract"))
    body = extract_call[2]["json"]
    assert body["source"] == {"type": "workspace_file", "workspace_id": "ws1", "file_id": "f1"}
    assert body["citations"] == {"enabled": True, "include_source_text": True}
    assert extract_call[2]["params"] == {"wait_seconds": 90}
    assert extract_call[2]["headers"]["Authorization"] == "Bearer k"
    assert session.calls[-1][0] == "DELETE" and session.calls[-1][1].endswith("/workspaces/ws1/files/f1")


def test_extract_polls_running_job(monkeypatch):
    monkeypatch.setattr(nace_extractor.time, "sleep", lambda _s: None)
    session = FakeSession([FakeResponse(202, {"job_id": "x1", "status": "running"})])
    result = NaceProfileExtractor(api_key="k", base_url="https://nace.test", session=session).extract_profile(
        "cv.pdf", b"%PDF")
    assert result["profile"]["email"] == "salma.bennani@example.com"
    assert any(c[0] == "GET" and c[1].endswith("/v1/documents/jobs/x1") for c in session.calls)


def test_extract_errors_are_reported_and_file_still_deleted():
    session = FakeSession([FakeResponse(402, {"error": {"code": "insufficient_credits", "message": "secret detail"}})])
    result = NaceProfileExtractor(api_key="k", base_url="https://nace.test", session=session).extract_profile(
        "cv.pdf", b"%PDF")
    assert "insufficient_credits" in result["error"]
    assert "secret detail" not in result["error"]
    assert session.calls[-1][0] == "DELETE"


def test_unconfigured_extractor_does_not_call_the_network():
    session = FakeSession([])
    result = NaceProfileExtractor(api_key="", base_url="https://nace.test", session=session).extract_profile(
        "cv.pdf", b"%PDF")
    assert "NACE_API_KEY" in result["error"] and session.calls == []


def test_analyzer_prefers_nace_and_falls_back_to_openai(monkeypatch):
    from utils.ai_resume_analyzer import AIResumeAnalyzer
    analyzer = AIResumeAnalyzer.__new__(AIResumeAnalyzer)
    analyzer.openai_client = object()
    analyzer.openai_model = "m"
    analyzer.nace = SimpleNamespace(is_configured=True, extract_profile=lambda *_a: {"error": "down"})
    monkeypatch.setattr(analyzer, "extract_candidate_profile", lambda text, header_context="": {"profile": {"name": "X"}},
                        raising=False)
    assert analyzer.profile_extraction_provider == "Nace"
    assert analyzer.extract_profile_from_document("cv.pdf", b"x", "text") == {"profile": {"name": "X"}}
    analyzer.nace = SimpleNamespace(is_configured=True, extract_profile=lambda *_a: {"profile": {"name": "N"}})
    assert analyzer.extract_profile_from_document("cv.pdf", b"x", "text") == {"profile": {"name": "N"}}


def test_nace_configuration_enables_profile_extraction():
    from utils.ai_resume_analyzer import AIResumeAnalyzer
    analyzer = AIResumeAnalyzer.__new__(AIResumeAnalyzer)
    analyzer.nace = SimpleNamespace(is_configured=True)
    analyzer.openai_client = analyzer.anthropic_client = None
    analyzer.google_api_key = ""
    assert analyzer.profile_extraction_available
