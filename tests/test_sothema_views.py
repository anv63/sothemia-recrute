import streamlit as st
import time

from sothema_quality import domain_evidence, domain_levels
from sothema_views import _matches, _profile_facets, _run_with_timeout, csv_bytes, export_frame, password_problem, valid_email


def test_storage_operation_timeout_returns_without_waiting_for_hung_request():
    def hung_request():
        time.sleep(0.5)

    started = time.monotonic()
    try:
        _run_with_timeout(hung_request, timeout=0.02)
    except TimeoutError:
        pass
    else:
        raise AssertionError("hung storage operation unexpectedly completed")
    assert time.monotonic() - started < 0.2


def test_profile_facets_classify_human_fields():
    facets = _profile_facets(
        {
            "education": ["Master en chimie"],
            "experience": ["Quality Assurance Manager — GMP, CAPA, 8 ans"],
            "skills": ["GMP", "CAPA"],
        },
        target_role="Quality Assurance Manager",
    )
    assert facets["sector"] == "Qualité / assurance qualité"
    assert facets["function"] == "Assurance qualité"
    assert facets["experience_level"] == "Senior / expert"
    assert facets["education_level"] == "Master / ingénieur"
    assert facets["diploma"] == "Master en chimie"


def test_profile_facets_keep_unknown_values_reviewable():
    facets = _profile_facets({"education": [], "experience": [], "skills": []}, "Married woman")
    assert facets == {
        "sector": "À vérifier",
        "function": "À vérifier",
        "experience_level": "À vérifier",
        "education_level": "À vérifier",
        "diploma": "À vérifier",
    }


def test_matches_human_filters_and_not_protected_attributes(monkeypatch):
    row = {
        "review": "a_examiner", "sector": "Qualité / assurance qualité", "function": "Assurance qualité",
        "experience_level": "Senior / expert", "education_level": "Master / ingénieur", "diploma": "Master en chimie",
        "reviewed_by": "", "skills": ["GMP"], "low_conf": False, "score": 90,
    }
    defaults = {
        "cv_review": [], "cv_sector": ["Qualité / assurance qualité"], "cv_function": "Assurance qualité",
        "cv_experience": "Senior / expert", "cv_education": "Master / ingénieur", "cv_diploma": "Master en chimie",
        "cv_conf": "Toutes", "cv_valid": "Toutes", "cv_skill": "Toutes", "cv_min_score": 0,
    }
    for key, value in defaults.items():
        monkeypatch.setitem(st.session_state, key, value)
    assert _matches(row)
    monkeypatch.setitem(st.session_state, "cv_q", "femme marocaine")
    assert _profile_facets({"education": [], "experience": [], "skills": []}, "femme marocaine")["sector"] == "À vérifier"


def _row(**overrides):
    row = {"id": 7, "name": "=HYPERLINK(\"http://evil\")", "email": "a@b.ma", "phone": "+212 600", "file": "@cv.pdf",
           "score": 70, "confidence": 0.9, "sector": "Qualité", "function": "-cmd", "experience_level": "Senior / expert",
           "education_level": "Master / ingénieur", "diploma": "Master", "source": "Cooptation", "review": "a_examiner",
           "reviewed_by": "", "target_role": "", "skills": ["GMP"], "created_at": "2026-11-28T10:00:00+00:00"}
    row.update(overrides)
    return row


def test_exports_neutralise_spreadsheet_formulas():
    frame = export_frame([_row()])
    assert frame.loc[0, "Nom"].startswith("'=")
    assert frame.loc[0, "Fichier"] == "'@cv.pdf"
    assert frame.loc[0, "Fonction"] == "'-cmd"
    # Phone numbers starting with "+" are neutralised too; the visible value is unchanged after the quote.
    assert frame.loc[0, "Téléphone"] == "'+212 600"
    assert b"'=HYPERLINK" in csv_bytes(frame)


def test_password_policy_and_email_validation():
    assert password_problem("short", "short")
    assert password_problem("alllowercase123", "alllowercase123")
    assert password_problem("GoodPassword123", "Different123A")
    assert password_problem("GoodPassword123", "GoodPassword123") is None
    assert valid_email("rh@sothema.ma") and not valid_email("rh@sothema")


def test_domain_levels_count_distinct_terms_from_cv_text():
    levels = domain_levels("Plan de maintenance préventive, GMAO, dépannage électromécanique. Automates Siemens S7-1500.")
    assert levels["Maintenance"] == 3
    assert levels["Automatismes"] >= 2
    assert levels["Matières végétales"] == 0
    evidence = domain_evidence("Coordination d'un réseau de producteurs de plantes médicinales.\nAutre ligne")
    assert evidence and evidence[0][0] in ("Matières végétales", "Encadrement")
