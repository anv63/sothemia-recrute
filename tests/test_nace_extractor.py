from types import SimpleNamespace

import pytest

import sothema_quality as quality
from utils import nace_extractor
from utils.nace_extractor import NaceProfileExtractor, profile_from_markdown, profile_from_result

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


def _verified(markdown, profile):
    proposed = {**profile, "source_quotes": {key: value for key, value in profile.items()}}
    return quality.normalize_ai_profile(proposed, markdown, name_source_text=markdown)


def test_parse_markdown_maps_profile_fields_conservatively():
    markdown = """# Salma Bennani

Responsable Assurance Qualité
salma.bennani@example.com | +212 600 000 001 | Casablanca

## Formation
Doctorat en pharmacie — Université Mohammed V
Master qualité — ENCG Settat

## Expérience professionnelle
Responsable qualité — Laboratoires Atlas — 2022–2025

## Langues
Français
Anglais
"""
    profile = profile_from_markdown(markdown)
    assert profile["name"] == "Salma Bennani"
    assert profile["email"] == "salma.bennani@example.com"
    assert profile["education"] == ["Doctorat en pharmacie — Université Mohammed V", "Master qualité — ENCG Settat"]
    assert profile["languages"] == ["Français", "Anglais"]
    verified = _verified(markdown, profile)
    assert verified["name"] == "Salma Bennani"
    assert verified["email"] == "salma.bennani@example.com"
    assert verified["needs_human_review"] is True


def test_markdown_label_fields_and_unverifiable_values_are_not_trusted():
    markdown = """Nom : Salma Bennani
E-mail : salma.bennani@example.com
Téléphone : +212 600 000 001
Ville : Casablanca
Titre professionnel : Responsable Assurance Qualité
## Formation
Master qualité — ENCG Settat
"""
    profile = profile_from_markdown(markdown)
    assert profile["name"] == "Salma Bennani"
    assert profile["location"] == "Casablanca"
    verified = _verified(markdown, profile)
    assert verified["location"] == "Casablanca"
    profile["source_quotes"] = {key: value for key, value in profile.items()}
    profile["source_quotes"]["location"] = "Paris"
    verified = quality.normalize_ai_profile(profile, markdown.replace("Casablanca", "Rabat"))
    assert "location" not in verified


def test_profile_from_result_maps_legacy_citations():
    profile = profile_from_result(EXTRACT_RESULT)
    assert "nationality" not in profile
    assert profile["source_quotes"]["name"] == "Salma Bennani"
    assert profile["source_quotes"]["education"] == ["Doctorat en pharmacie — Université Mohammed V",
                                                     "Master qualité — ENCG Settat"]
    assert "phone" not in profile["source_quotes"]


def test_list_field_cited_as_a_whole_keeps_every_citation():
    profile = profile_from_result({"data": {"languages": ["Français", "Anglais"]},
                                   "fields": [{"path": "/languages", "status": "found",
                                               "citations": [{"source_text": "Français"}, {"source_text": "Anglais"}]}]})
    assert profile["source_quotes"]["languages"] == ["Français", "Anglais"]


def test_profile_proposals_still_require_local_source_verification():
    profile = profile_from_result(EXTRACT_RESULT)
    profile["headline"] = "Directrice générale"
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
    def __init__(self, parse_responses, poll_responses=None):
        self.calls = []
        self.parse_responses = list(parse_responses)
        self.poll_responses = list(poll_responses or [])

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/upload-grants"):
            return FakeResponse(201, {"workspace_id": "ws1", "upload_url": "https://up.example/files", "token": "tok"})
        if url == "https://up.example/files":
            return FakeResponse(200, {"job_id": "u1", "status": "succeeded", "result": {"file": {"file_id": "f1"}}})
        return self.parse_responses.pop(0)

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if not self.poll_responses:
            raise AssertionError("Unexpected job poll")
        return self.poll_responses.pop(0)

    def delete(self, url, **kwargs):
        self.calls.append(("DELETE", url, kwargs))
        return FakeResponse(200, {"status": "deleted"})


def test_parse_uploads_cv_calls_documented_parse_endpoint_and_deletes_file():
    markdown = "# Salma Bennani\n\nResponsable Assurance Qualité\n" + CV_TEXT
    parse_result = {"result_type": "parse", "document": {"markdown": markdown}}
    session = FakeSession([FakeResponse(200, parse_result)])
    result = NaceProfileExtractor(api_key="k", base_url="https://nace.test", session=session).extract_profile(
        "CV Salma.pdf", b"%PDF-1.4 synthetic")
    assert result["provider"] == "Nace"
    assert result["profile"]["name"] == "Salma Bennani"
    parse_call = next(call for call in session.calls if call[1].endswith("/v1/documents/parse"))
    assert parse_call[2]["params"] == {"wait_seconds": 60}
    assert parse_call[2]["json"] == {
        "source": {"type": "workspace_file", "workspace_id": "ws1", "file_id": "f1"},
        "output": {"formats": ["markdown"]},
    }
    assert parse_call[2]["headers"]["Authorization"] == "Bearer k"
    assert session.calls[-1][0] == "DELETE"
    assert session.calls[-1][1].endswith("/workspaces/ws1/files/f1")


def test_parse_polls_running_job(monkeypatch):
    monkeypatch.setattr(nace_extractor.time, "sleep", lambda _seconds: None)
    parse_result = {"result_type": "parse", "document": {"markdown": "# Salma Bennani\n\nsalma.bennani@example.com"}}
    session = FakeSession([FakeResponse(202, {"job_id": "x1", "status": "running"})],
                          [FakeResponse(200, {"status": "succeeded", "result": parse_result})])
    result = NaceProfileExtractor(api_key="k", base_url="https://nace.test", session=session).extract_profile(
        "cv.pdf", b"%PDF synthetic")
    assert result["profile"]["email"] == "salma.bennani@example.com"
    assert any(call[0] == "GET" and call[1].endswith("/v1/documents/jobs/x1") for call in session.calls)


def test_parse_errors_are_reported_and_file_is_deleted():
    session = FakeSession([FakeResponse(402, {"error": {"code": "insufficient_credits", "message": "secret detail"}})])
    result = NaceProfileExtractor(api_key="k", base_url="https://nace.test", session=session).extract_profile(
        "cv.pdf", b"%PDF synthetic")
    assert "insufficient_credits" in result["error"]
    assert "secret detail" not in result["error"]
    assert session.calls[-1][0] == "DELETE"


def test_parse_rejects_empty_markdown_and_deletes_file():
    session = FakeSession([FakeResponse(200, {"result_type": "parse", "document": {"markdown": "  "}})])
    result = NaceProfileExtractor(api_key="k", base_url="https://nace.test", session=session).extract_profile(
        "cv.pdf", b"%PDF synthetic")
    assert "sans renvoyer de texte Markdown" in result["error"]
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
    analyzer.nace = SimpleNamespace(is_configured=True, extract_profile=lambda *_args: {"error": "down"})
    monkeypatch.setattr(analyzer, "extract_candidate_profile", lambda text, header_context="": {"profile": {"name": "X"}},
                        raising=False)
    assert analyzer.profile_extraction_provider == "Nace"
    assert analyzer.extract_profile_from_document("cv.pdf", b"x", "text") == {"profile": {"name": "X"}}
    analyzer.nace = SimpleNamespace(is_configured=True, extract_profile=lambda *_args: {"profile": {"name": "N"}})
    assert analyzer.extract_profile_from_document("cv.pdf", b"x", "text") == {"profile": {"name": "N"}}
