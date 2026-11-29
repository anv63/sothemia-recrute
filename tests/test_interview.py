import io
import json
import wave
from types import SimpleNamespace

import pytest

from utils import interview as iv

SEGMENTS = [
    {"start": 0.0, "end": 4.0, "text": "Bonjour, pouvez-vous présenter votre parcours ?"},
    {"start": 4.0, "end": 12.0, "text": "J'ai piloté la conformité BPF du site pendant six ans."},
    {"start": 12.0, "end": 16.0, "text": "J'ai aussi encadré une équipe de huit personnes."},
    {"start": 16.0, "end": 19.0, "text": "Combien d'audits par an ?"},
    {"start": 19.0, "end": 25.0, "text": "Environ trente audits fournisseurs par an."},
]
CV = "Responsable Assurance Qualité. Pilotage de la conformité BPF du site. Encadrement d'une équipe de 8 personnes."


def _wav(seconds, rate=16000):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(b"\x00\x00" * rate * seconds)
    return buffer.getvalue()


def test_split_wav_into_chunks_with_offsets():
    chunks = iv.split_wav(_wav(25), chunk_seconds=10)
    assert [offset for offset, _ in chunks] == [0.0, 10.0, 20.0]
    assert iv.wav_duration(chunks[-1][1]) == pytest.approx(5.0)
    assert iv.wav_duration(_wav(25)) == pytest.approx(25.0)


def test_streamed_wav_with_unknown_length_is_split():
    # Tools that stream WAV write 0xFFFFFFFF as the frame count; chunks must still get valid headers.
    data = bytearray(_wav(25))
    data[4:8] = b"\xff\xff\xff\xff"
    data[40:44] = b"\xff\xff\xff\xff"
    chunks = iv.split_wav(bytes(data), chunk_seconds=10)
    assert len(chunks) == 3 and iv.wav_duration(chunks[0][1]) == pytest.approx(10.0)


def test_transcribe_offsets_segments_per_chunk(monkeypatch):
    monkeypatch.setattr(iv, "CHUNK_SECONDS", 10)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(language="french", text="x",
                               segments=[SimpleNamespace(start=1.0, end=3.0, text=f" partie {len(calls)} ")])

    agent = SimpleNamespace(stt_model="whisper-large-v3-turbo",
                            client=SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create))))
    result = iv.transcribe(agent, _wav(25), "entretien.wav", language="fr")
    assert [s["start"] for s in result["segments"]] == [1.0, 11.0, 21.0]
    assert result["segments"][1]["text"] == "partie 2"
    assert result["duration"] == pytest.approx(25.0)
    assert all(c["response_format"] == "verbose_json" and c["language"] == "fr" for c in calls)


def test_transcription_errors_are_short(monkeypatch):
    def create(**_kwargs):
        error = RuntimeError("account 105548")
        error.status_code = 413
        raise error

    agent = SimpleNamespace(stt_model="m", client=SimpleNamespace(audio=SimpleNamespace(
        transcriptions=SimpleNamespace(create=create))))
    with pytest.raises(iv.InterviewError, match=r"\(413\)") as caught:
        iv.transcribe(agent, _wav(2), "e.wav")
    assert "105548" not in str(caught.value)


def test_non_wav_without_ffmpeg_is_sent_directly_when_small(monkeypatch):
    monkeypatch.setattr(iv.shutil, "which", lambda _name: None)
    chunks, duration = iv.prepare_chunks(b"ID3 mp3 data", "interview.mp3")
    assert chunks == [(0.0, b"ID3 mp3 data", "interview.mp3")] and duration is None
    monkeypatch.setattr(iv, "DIRECT_UPLOAD_LIMIT", 4)
    with pytest.raises(iv.InterviewError, match="ffmpeg"):
        iv.prepare_chunks(b"ID3 mp3 data", "interview.mp3")


def test_compact_segments_respects_limit():
    many = [{"start": float(i), "end": float(i + 1), "text": f"s{i}"} for i in range(10)]
    compact = iv.compact_segments(many, limit=3)
    assert len(compact) <= 3 and compact[0]["start"] == 0.0 and compact[-1]["end"] == 10.0
    assert " ".join(s["text"] for s in compact) == " ".join(s["text"] for s in many)


RAW_REPORT = {
    "speakers": ["R", "C", "C", "R", "C"],
    "summary": "Le candidat présente six ans de pilotage BPF et l'encadrement d'une équipe.",
    "themes": [
        {"title": "Conformité BPF", "points": ["Six ans de pilotage BPF"], "quote": "piloté la conformité BPF du site"},
        {"title": "Inventé", "points": ["Point"], "quote": "une phrase jamais prononcée"},
        {"title": "Vie privée", "points": ["Il est marié avec deux enfants"]},
    ],
    "cv_check": [
        {"claim": "Pilotage BPF", "status": "confirme", "quote": "piloté la conformité BPF",
         "cv_quote": "Pilotage de la conformité BPF du site"},
        {"claim": "Trente audits par an", "status": "nouveau", "quote": "trente audits fournisseurs", "cv_quote": ""},
        {"claim": "Statut inconnu", "status": "excellent"},
    ],
    "to_verify": ["Nombre exact d'audits", "Âge du candidat : 45 ans"],
    "feedback": {"strengths": ["Exemples concrets"], "to_explore": ["Gestion des écarts"],
                 "communication": "Réponses structurées et précises."},
}


def test_report_is_validated_against_transcript_and_cv():
    report = iv.normalize_report(RAW_REPORT, SEGMENTS, CV)
    assert report["speakers_inferred"] is True
    assert [t["speaker"] for t in report["turns"]] == ["R", "C", "R", "C"]
    assert report["turns"][1]["text"].startswith("J'ai piloté") and "huit personnes" in report["turns"][1]["text"]
    themes = {t["title"]: t for t in report["themes"]}
    assert themes["Conformité BPF"]["quote"] == "piloté la conformité BPF du site"
    assert themes["Inventé"]["quote"] == ""          # not said in the interview
    assert "Vie privée" not in themes                 # protected attribute dropped
    assert [c["status"] for c in report["cv_check"]] == ["confirme", "nouveau"]
    assert report["cv_check"][0]["cv_quote"] == "Pilotage de la conformité BPF du site"
    assert report["to_verify"] == ["Nombre exact d'audits"]
    assert report["feedback"]["communication"] == "Réponses structurées et précises."


@pytest.mark.parametrize("text", ["Âge du candidat : 45 ans", "Elle est mariée", "Il a 3 enfants", "Évoque sa grossesse",
                                  "Problèmes de santé mentionnés", "De religion musulmane", "Née en 1980"])
def test_protected_prose_is_dropped(text):
    assert not iv._safe(text)


@pytest.mark.parametrize("text", ["Six ans d'expérience en assurance qualité", "Secteur de la santé et pharmacie",
                                  "Encadrement d'une équipe de 8 personnes", "Réponses claires et structurées"])
def test_professional_prose_is_kept(text):
    assert iv._safe(text)


def test_wrong_speaker_count_falls_back_to_unlabelled_turns():
    report = iv.normalize_report(dict(RAW_REPORT, speakers=["R", "C"]), SEGMENTS, CV)
    assert report["speakers_inferred"] is False
    assert len(report["turns"]) == 1 and report["turns"][0]["speaker"] == "?"


def test_generate_report_asks_for_json_and_reports_errors():
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(RAW_REPORT)))])

    agent = SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    report = iv.generate_report(agent, SEGMENTS, CV, "Responsable qualité")
    assert report["summary"].startswith("Le candidat")
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert "exactement 5 valeurs" in calls[0]["messages"][1]["content"]
    assert "[1] 00:04 J'ai piloté" in calls[0]["messages"][1]["content"]

    bad = SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **_k: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="pas du json"))])))))
    with pytest.raises(iv.InterviewError, match="illisible"):
        iv.generate_report(bad, SEGMENTS)


def test_markdown_export_contains_report_sections():
    report = iv.normalize_report(RAW_REPORT, SEGMENTS, CV)
    text = iv.report_markdown({"report": report, "duration": 25, "actor": "rh@sothema.ma", "created_label": "29/11/2026"},
                              "Salma Bennani", "SOT-0001")
    for part in ("# Rapport d'entretien — Salma Bennani (SOT-0001)", "## Synthèse", "## Confronté au CV",
                 "**Confirmé par le CV** — Pilotage BPF", "## Retour", "**Candidat** (00:04)"):
        assert part in text


def test_interviews_are_stored_with_the_candidate(tmp_path, monkeypatch):
    import ats_store
    monkeypatch.delenv("SOTHEMA_SUPABASE_URL", raising=False)
    monkeypatch.delenv("SOTHEMA_SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setattr(ats_store, "DB_PATH", tmp_path / "t.db")
    ats_store.init_ats_db()
    cid = ats_store.save_candidate("cv.pdf", b"%PDF-1", "Jane", {"name": "Jane"}, full_name="Jane", score=40, confidence=0.9)
    first = ats_store.add_interview(cid, {"duration": 25, "report": {"summary": "a"}}, "rh@x.ma")
    second = ats_store.add_interview(cid, {"duration": 30, "report": {"summary": "b"}}, "rh@x.ma")
    stored = json.loads(ats_store.get_candidate(cid)["local_analysis_json"])["interviews"]
    assert [i["id"] for i in stored] == [first, second] and stored[0]["actor"] == "rh@x.ma"
    assert ats_store.delete_interview(cid, first, "rh@x.ma") is True
    assert ats_store.delete_interview(cid, first, "rh@x.ma") is False
    actions = [e["action"] for e in ats_store.list_audit(candidate_id=cid)]
    assert actions.count("interview_recorded") == 2 and "interview_deleted" in actions
    assert ats_store.add_interview(999, {"report": {}}) is None
