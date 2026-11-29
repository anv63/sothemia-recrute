"""SothemIA pages (Streamlit), rebuilt from the November 2026 Figma handoff.

Every candidate shown here is read back from the configured ATS store; nothing is
fabricated on the client. Scores come from the local ResumeAnalyzer and stay advisory.
"""
import io
import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

import ats_store as store
import sothema_quality as quality
from config.database import (
    MIGRATION_004_MESSAGE, ROLES, add_admin, admin_count, admin_role, create_first_admin, delete_admin, list_admins,
    log_admin_action, roles_available, set_admin_role, update_admin_password, verify_admin,
)
from sothema_ui import (
    AUDIT_LABELS, avatar, brand_img, candidate_avatar, card_head, confidence_badge, empty_state, esc, field_dot, human_size, icon,
    initials, label, level, meter, page_header, ref, review_badge, review_tag, score_badge, sparkline, tag,
)
from utils import document_extractor, photo_extractor

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
SESSION_IDLE_MINUTES = 72 * 60
SESSION_IDLE_HOURS = SESSION_IDLE_MINUTES // 60
SUPPORTED_IMAGE_EXTENSIONS = set(getattr(document_extractor, "SUPPORTED_IMAGE_FORMATS", {}))
SUPPORTED_UPLOAD_EXTENSIONS = ["pdf", "docx", *SUPPORTED_IMAGE_EXTENSIONS]
LOCAL_TZ = datetime.now().astimezone().tzinfo
SECTION_WEIGHTS = [
    ("contact", "Coordonnées", 10), ("summary", "Résumé professionnel", 10),
    ("skills", "Compétences requises", 30), ("experience", "Expérience", 20),
    ("education", "Formation", 10), ("format", "Mise en forme", 20),
]
SOURCES = ["Candidature spontanée", "Cooptation", "Annonce Sothema", "Rekrute", "LinkedIn", "Salon / école", "Autre"]
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]<>#|$~:])")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Supabase's default HTTP timeout is long enough to make a completed model
# response look like a permanently running extraction.  Keep these checks
# bounded locally instead of changing the shared client options (which are
# also used by the rest of the application).
_DUPLICATE_CHECK_TIMEOUT_SECONDS = 15.0
_EVENT_LOG_TIMEOUT_SECONDS = 5.0
_AI_PROFILE_TIMEOUT_SECONDS = 60.0
_IMPORT_JOBS = {}
_IMPORT_JOBS_LOCK = threading.Lock()


def _run_with_timeout(function, *args, timeout=_DUPLICATE_CHECK_TIMEOUT_SECONDS, on_wait=None, **kwargs):
    """Run one storage operation without allowing the UI thread to hang.

    The worker is deliberately a daemon: an HTTP request that ignores its
    timeout may finish later, but it cannot keep Streamlit's import step alive.
    Exceptions raised by the operation are re-raised on the caller thread.
    """
    result = []
    failure = []

    def invoke():
        try:
            result.append(function(*args, **kwargs))
        except Exception as exc:  # storage clients expose several exception types
            failure.append(exc)

    worker = threading.Thread(target=invoke, name="sothema-time-limited-operation", daemon=True)
    worker.start()
    # Poll in short intervals so a long model request can report progress in
    # the Streamlit status card.  The callback always runs on the UI thread;
    # callback failures must never turn a completed operation into an import
    # error.
    limit = max(0.0, float(timeout))
    started = time.monotonic()
    last_report = -1
    while worker.is_alive():
        elapsed = time.monotonic() - started
        remaining = max(0.0, limit - elapsed)
        worker.join(min(0.25, remaining) if remaining else 0)
        if not worker.is_alive():
            break
        if on_wait:
            elapsed_seconds = int(elapsed)
            if elapsed_seconds != last_report:
                last_report = elapsed_seconds
                try:
                    on_wait(elapsed, remaining)
                except Exception:
                    pass
        if elapsed >= limit:
            break
    if worker.is_alive():
        raise TimeoutError(f"Storage operation exceeded {timeout:g}s")
    if failure:
        raise failure[0]
    return result[0] if result else None


_HUMAN_SECTORS = {
    "qualite": "Qualité / assurance qualité",
    "production": "Production / opérations",
    "laboratoire": "Laboratoire / R&D",
    "reglementaire": "Affaires réglementaires",
    "supply": "Supply chain / achats",
    "commercial": "Commercial / vente",
    "marketing": "Marketing / communication",
    "finance": "Finance / comptabilité",
    "rh": "Ressources humaines",
    "it": "Informatique / data",
    "juridique": "Juridique",
    "sante": "Santé / médical",
    "ingenierie": "Ingénierie / BTP",
    "enseignement": "Enseignement / formation",
    "design": "Design / arts / médias",
    "restauration": "Hôtellerie / restauration",
    "transport": "Transport / aviation / auto",
    "agriculture": "Agriculture / agroalimentaire",
    "consulting": "Conseil / stratégie",
    "bpo": "Relation client / BPO",
}
_HUMAN_SECTOR_TERMS = {
    "qualite": ("qualité", "quality", "assurance qualité", "quality assurance", "gmp", "capa", "qms"),
    "production": ("production", "manufacturing", "opérations", "operations", "process engineer"),
    "laboratoire": ("laboratoire", "laboratory", " r&d", "recherche et développement", "chercheur", "chimie", "biochimie"),
    "reglementaire": ("réglementaire", "reglementaire", "regulatory", "compliance", "pharmacovigilance"),
    "supply": ("supply chain", "logistique", "logistics", "procurement", "achats", "stock", "approvisionnement"),
    "commercial": ("commercial", "sales", "vente", "business development", "account manager"),
    "marketing": ("marketing", "communication", "brand", "digital marketing", "public relations"),
    "finance": ("finance", "financier", "comptabilité", "comptabilite", "accounting", "accountant", "banking", "banque", "bancaire", "audit"),
    "rh": ("ressources humaines", "ressource humaine", "human resources", "recrutement", "talent", "hr", "rh"),
    "it": ("informatique", "software", "développeur", "developer", "data", "it ", "python", "sql", "cyber", "information technology"),
    "juridique": ("juridique", "legal", "lawyer", "avocat", "advocate", "contract", "droit"),
    "sante": ("santé", "sante", "healthcare", "médical", "medical", "infirmier", "nurse", "physician", "doctor"),
    "ingenierie": ("ingénierie", "ingenierie", "ingénieur", "electromécanique", "électromécanique", "maintenance industrielle", "engineering", "construction", "civil engineer", "mechanical", "btp"),
    "enseignement": ("enseignement", "teacher", "professeur", "education", "formation", "school", "faculty"),
    "design": ("design", "designer", "graphisme", "graphic", "arts", "creative", "apparel", "digital media", "media"),
    "restauration": ("restauration", "chef", "culinary", "cuisine", "restaurant", "hospitality"),
    "transport": ("transport", "aviation", "aéronautique", "aeronautique", "automobile", "pilot", "automotive"),
    "agriculture": ("agriculture", "agronomie", "agronome", "agricole", "agri", "farming", "crop"),
    "consulting": ("consultant", "consulting", "conseil", "strategy", "stratégie"),
    "bpo": ("bpo", "call center", "customer support", "service client", "téléconseiller"),
}
_HUMAN_FUNCTION_TERMS = {
    "Assurance qualité": ("responsable qualité", "quality assurance", "assurance qualité", "quality manager", "qa manager", "qa engineer", "qa specialist", "qa officer"),
    "Production": ("responsable production", "production manager", "production supervisor", "production engineer", "chef de production", "opérateur de production"),
    "Affaires réglementaires": ("affaires réglementaires", "regulatory affairs", "regulatory specialist", "regulatory manager", "pharmacovigilance"),
    "Laboratoire / R&D": ("technicien de laboratoire", "laboratory technician", "lab technician", "chercheur", "researcher", "r&d scientist", "laboratory analyst"),
    "Supply chain / logistique": ("supply chain manager", "logistics manager", "responsable logistique", "approvisionneur", "acheteur", "procurement specialist"),
    "Commercial / vente": ("commercial", "sales representative", "sales manager", "account manager", "business developer", "business development"),
    "Marketing / communication": ("marketing manager", "responsable marketing", "marketing specialist", "communication manager", "brand manager", "public relations"),
    "Finance / comptabilité": ("comptable", "accountant", "financial analyst", "finance manager", "auditeur", "auditor", "contrôleur de gestion", "banker"),
    "Ressources humaines": ("responsable rh", "hr manager", "human resources", "recruteur", "recruiter", "talent acquisition"),
    "Informatique / data": ("software engineer", "développeur", "developer", "data analyst", "data scientist", "system administrator", "it manager"),
    "Ingénierie / BTP": ("ingénieur", "engineer", "conducteur de travaux", "construction manager", "architect"),
    "Santé / médical": ("praticien", "médecin", "infirmier", "nurse", "soignant", "pharmacist"),
    "Enseignement": ("enseignant", "professeur", "teacher", "formateur", "instructor"),
    "Design / création": ("designer", "directeur artistique", "graphic designer", "illustrateur"),
    "Restauration": ("chef cuisinier", "chef", "cuisinier", "cook", "restaurateur"),
    "Juridique": ("avocat", "juriste", "legal counsel", "advocate"),
}
_EXPERIENCE_LEVELS = {
    "Débutant / junior": ("junior", "débutant", "debutant", "entry level", "intern", "stagiaire", "stage", "0-2 ans"),
    "Intermédiaire": ("mid-level", "intermediate", "confirmé", "confirme", "3-5 ans"),
    "Senior / expert": ("senior", "expert", "lead", "principal", "manager", "director", "responsable", "6+ ans"),
}
_EXPERIENCE_ORDER = {"Senior / expert": 0, "Intermédiaire": 1, "Débutant / junior": 2, "À vérifier": 3}
_EXPERIENCE_SHORT = {"Senior / expert": "Senior", "Intermédiaire": "Confirmé", "Débutant / junior": "Junior",
                     "À vérifier": "—"}
_EDUCATION_LEVELS = {
    "Bac / formation professionnelle": ("bac", "baccalauréat", "baccalaureat", "technicien", "formation professionnelle", "vocational"),
    "Bac+2 / technicien supérieur": ("bac+2", "bts", "dut", "deug", "associate", "technicien supérieur", "technicien superieur"),
    "Licence / bachelor": ("licence", "bachelor", "b.sc", "bsc", "b.a", "bac+3"),
    "Master / ingénieur": ("master", "mba", "m.sc", "msc", "ingénieur", "ingenieur", "engineering", "bac+5"),
    "Doctorat": ("doctorat", "doctorate", "phd", "ph.d", "thèse", "these"),
}


def _fold_text(value):
    return quality._fold(str(value or ""))


def _first_matching_label(text, mapping, labels=None):
    folded = _fold_text(text)
    for key, terms in mapping.items():
        if any(_fold_text(term) in folded for term in terms):
            return (labels or {}).get(key, key)
    return "À vérifier"


def _profile_facets(analysis, raw_text="", target_role=""):
    """Return conservative recruiter facets; unknown values stay explicitly reviewable."""
    meta = quality_meta(analysis, raw_text)
    education = " ".join(str(value) for value in (analysis.get("education") or []))
    experience = " ".join(str(value) for value in (analysis.get("experience") or []))
    skills = " ".join(str(value) for value in (meta.get("skills") or analysis.get("skills") or []))
    corpus = " ".join((target_role, raw_text, education, experience, skills))
    sector = _first_matching_label(corpus, _HUMAN_SECTOR_TERMS, _HUMAN_SECTORS)
    level_label = _first_matching_label(corpus, _EXPERIENCE_LEVELS)
    education_level = _first_matching_label(education or corpus, _EDUCATION_LEVELS)
    diploma = next((entry.strip() for entry in (analysis.get("education") or []) if str(entry).strip()), "À vérifier")
    function_text = " ".join((target_role, experience, raw_text, skills))
    function = _first_matching_label(function_text, _HUMAN_FUNCTION_TERMS)
    return {"sector": sector, "function": function, "experience_level": level_label,
            "education_level": education_level, "diploma": diploma[:120]}


# --------------------------------------------------------------------------- session helpers

def actor():
    return st.session_state.get("current_admin_email") or ""


@st.cache_data(ttl=300, show_spinner=False)
def roles_ready():
    """Whether the account-roles schema exists (cached: one probe per five minutes)."""
    try:
        return roles_available()
    except Exception:
        return True


def current_role():
    return st.session_state.get("current_role") or "recruteur"


def is_manager():
    """Administrators manage accounts, bulk exports, purges and deletions."""
    return current_role() == "admin"


def goto(name, **query):
    """Switch to a page; the registry lives in session state (built by app.main)."""
    st.switch_page(st.session_state["_so_pages"][name], query_params={k: str(v) for k, v in query.items()} or None)


def request_goto(name, **query):
    """Defer navigation from widget callbacks, where switch_page is not allowed."""
    st.session_state["_so_goto"] = (name, query)


def consume_goto():
    pending = st.session_state.pop("_so_goto", None)
    if pending:
        goto(pending[0], **pending[1])


def ask_sothemia(prompt, *, defer=False):
    """Open a new SothemIA conversation with `prompt` from any page."""
    st.session_state["_so_new_chat_prompt"] = prompt
    (request_goto if defer else goto)("assistant")


def enforce_session():
    """Sign out after SESSION_IDLE_MINUTES without interaction."""
    now = datetime.now()
    last = st.session_state.get("so_last_seen")
    if last and now - last > timedelta(minutes=SESSION_IDLE_MINUTES):
        email = actor()
        try:
            store.log_event("session_expired", actor=email)
        except Exception:
            pass
        for key in list(st.session_state.keys()):
            del st.session_state[key]
        st.session_state["so_flash_login"] = f"Session expirée après {SESSION_IDLE_HOURS} heures d'inactivité. Reconnectez-vous."
        st.rerun()
    st.session_state["so_last_seen"] = now
    # Revoked or demoted accounts lose their rights on the next interaction, not at session expiry.
    try:
        role = admin_role(actor())
    except Exception:
        return
    if role is None:
        for key in list(st.session_state.keys()):
            del st.session_state[key]
        st.session_state["so_flash_login"] = "Votre accès a été retiré. Contactez un administrateur RH."
        st.rerun()
    st.session_state["current_role"] = role


def md(text):
    """Escape CV-derived text before it goes through Markdown."""
    return _MD_SPECIAL.sub(r"\\\1", str(text or ""))


def to_local(iso):
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).replace(tzinfo=None)
    except ValueError:
        return None


def fmt_dt(iso):
    value = to_local(iso)
    return value.strftime("%d/%m/%Y %H:%M") if value else "—"


def fmt_short(iso, with_time=False):
    value = to_local(iso)
    if not value:
        return "—"
    day = "Aujourd'hui" if value.date() == datetime.now().date() else value.strftime("%d.%m")
    return f"{day} · {value:%H:%M}" if with_time else value.strftime("%d.%m")


def fmt_relative(iso):
    value = to_local(iso)
    if not value:
        return "—"
    seconds = (datetime.now() - value).total_seconds()
    if seconds < 60:
        return "à l'instant"
    if seconds < 3600:
        return f"il y a {int(seconds // 60)} min"
    if seconds < 86400:
        return f"il y a {int(seconds // 3600)} h"
    if seconds < 86400 * 30:
        days = int(seconds // 86400)
        return f"il y a {days} jour{'s' if days > 1 else ''}"
    return value.strftime("%d/%m/%Y")


def fr_number(value, digits=1):
    return f"{value:.{digits}f}".replace(".", ",")


def plural(n, one, many=None):
    return f"{n} {one if n <= 1 else (many or one + 's')}"


def parse_json(value):
    if isinstance(value, dict):
        return value
    try:
        return json.loads(value) if value else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def quality_meta(analysis, raw_text="", full_name=""):
    """Sothema metadata for an analysis; rebuilt for records ingested before it existed."""
    meta = analysis.get("sothema")
    if meta:
        return meta
    skills = quality.clean_skills(analysis.get("skills"))
    name_conf = 0.85 if quality.plausible_name(full_name) else 0.0
    fields = quality.field_confidence(raw_text, name_conf, analysis, skills)
    return {"name": full_name if name_conf else "", "skills": skills, "field_confidence": fields,
            "confidence": round(sum(fields.values()) / len(fields), 2), "protected_redactions": {},
            "criteria": {"label": "", "required_skills": []}, "engine": "ResumeAnalyzer (local)"}


def details_text(details):
    data = parse_json(details) if details and str(details).strip().startswith("{") else None
    if not isinstance(data, dict):
        return details or ""
    labels = {"filename": "fichier", "sha256": "empreinte", "score": "score", "confidence": "confiance",
              "reason": "motif", "from": "de", "to": "vers", "length": "longueur", "criteria": "critères",
              "previous_score": "score précédent", "existing_id": "dossier existant", "count": "lignes",
              "email": "e-mail", "first_run": "initialisation", "role": "rôle", "source": "source"}
    parts = []
    for key, value in data.items():
        if key == "sha256" and value:
            value = str(value)[:12] + "…"
        if key in ("from", "to"):
            value = store.REVIEW_LABELS.get(value, value)
        if key == "confidence" and isinstance(value, (int, float)):
            value = f"{round(value * 100)} %"
        parts.append(f"{labels.get(key, key)} : {value}")
    return " · ".join(parts)


@st.cache_data(ttl=60, max_entries=64, show_spinner=False)
def _fetch(terms, version):
    """Candidate rows as plain dicts; `version` (audit size) invalidates after any mutation."""
    rows = store.search_candidates(list(terms))
    emails = {}
    out = []
    for row in rows:
        analysis = parse_json(row["local_analysis_json"])
        profile = analysis.get("ai_profile") or {}
        raw_text = row["raw_text"] or ""
        canonical_name = profile.get("name") or row["full_name"] or analysis.get("name") or ""
        canonical_email = row["email"] or profile.get("email") or analysis.get("email") or ""
        canonical_phone = row["phone"] or profile.get("phone") or analysis.get("phone") or ""
        meta = quality_meta(analysis, "", canonical_name)
        confidence = row["confidence"] if row["confidence"] is not None else meta.get("confidence")
        email = canonical_email.lower()
        if email:
            emails[email] = emails.get(email, 0) + 1
        facets = _profile_facets(analysis, raw_text, row["target_role"] or "")
        out.append({
            "id": row["id"], "name": canonical_name, "email": canonical_email,
            "phone": canonical_phone, "file": row["source_filename"] or "", "file_type": row["file_type"] or "",
            "size": row["file_size"] or 0, "score": row["score"] if row["score"] is not None else analysis.get("ats_score"),
            "confidence": confidence, "review": row["review"] or "a_examiner",
            "reviewed_by": row["reviewed_by"] or "", "reviewed_at": row["reviewed_at"] or "",
            "target_role": row["target_role"] or "", "created_at": row["created_at"] or "",
            "skills": meta.get("skills") or [],
            "ai_profile": profile,
            "headline": profile.get("headline") or "",
            "location": profile.get("location", ""),
            "source": analysis.get("source") or "",
            "domains": quality.domain_levels(raw_text),
            "evidence": quality.domain_evidence(raw_text),
            "photo": analysis.get("photo") or "",
            "interviews": len(analysis.get("interviews") or []),
            "confidence_reasons": meta.get("confidence_reasons") or [],
            **facets,
        })
    for item in out:
        item["low_conf"] = item["confidence"] is not None and item["confidence"] < quality.LOW_CONFIDENCE
        item["probable_dup"] = bool(item["email"]) and emails.get(item["email"].lower(), 0) > 1
    return out


def fetch_candidates(terms=()):
    return _fetch(tuple(terms), store.audit_count())


def role_line(r):
    """Best short job title for a candidate row."""
    if r.get("headline"):
        return r["headline"]
    if r.get("function") and r["function"] != "À vérifier":
        return r["function"]
    return r.get("target_role") or (r["sector"] if r.get("sector") != "À vérifier" else "Poste à préciser")


def _safe_cell(value):
    """Neutralise spreadsheet formulas coming from CV text (CSV/Excel injection)."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def export_frame(rows):
    frame = pd.DataFrame([{
        "Référence": ref(r["id"]), "Nom": r["name"], "E-mail": r["email"], "Téléphone": r["phone"], "Fichier": r["file"],
        "Score indicatif": r["score"],
        "Confiance extraction (%)": round(r["confidence"] * 100) if r["confidence"] is not None else None,
        "Secteur": r["sector"], "Fonction": r["function"], "Expérience": r["experience_level"],
        "Niveau d'études": r["education_level"], "Diplôme / formation": r["diploma"], "Source": r.get("source", ""),
        "Statut RH": store.REVIEW_LABELS.get(r["review"], r["review"]),
        "Analyse validée par": r["reviewed_by"], "Critères": r["target_role"],
        "Compétences": ", ".join(r["skills"]), "Reçu le": fmt_dt(r["created_at"]),
    } for r in rows])
    return safe_frame(frame)


def safe_frame(frame):
    return frame.map(_safe_cell) if not frame.empty else frame


def csv_bytes(frame):
    return safe_frame(frame).to_csv(index=False, sep=";").encode("utf-8-sig")


def _excel_bytes(rows):
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        export_frame(rows).to_excel(writer, index=False, sheet_name="CVthèque")
    return buffer.getvalue()


def _log_export(action, count):
    store.log_event(action, details={"count": count}, actor=actor())


def header_with_actions(title, subtitle=None, crumbs=None, eyebrow=None):
    left, right = st.columns([3, 2], vertical_alignment="bottom")
    with left:
        page_header(title, subtitle, eyebrow=eyebrow, crumbs=crumbs)
    return right.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center")


def role_options(job_roles, auto_label="Aucun — analyse générale"):
    options = [auto_label]
    for category, roles in job_roles.items():
        options += [f"{category} › {role}" for role in roles]
    return options


def role_from_option(job_roles, option):
    if not option or " › " not in option:
        return None, ""
    category, role = option.split(" › ", 1)
    return job_roles[category][role], option


def ai_providers(app):
    ai = app.ai_analyzer
    return [
        ("OpenAI", bool(getattr(ai, "openai_client", None)), getattr(ai, "openai_model", "")),
        ("Anthropic Claude", bool(getattr(ai, "anthropic_client", None)), getattr(ai, "anthropic_model", "")),
        ("Google Gemini", bool(getattr(ai, "google_api_key", None)), getattr(ai, "google_model", "")),
    ]


def flash():
    message = st.session_state.pop("so_flash", None)
    if message:
        st.toast(message, icon=":material/check:")


# --------------------------------------------------------------------------- login

def page_login(app):
    st.html("<style>header[data-testid='stHeader'] [data-testid='stTopNav']{display:none}"
            ".block-container{max-width:440px !important;padding-top:14vh !important}</style>")
    with st.container(border=True, key="card-login"):
        st.html(f'<div class="so-login-brand"><span class="so-tile" style="width:56px;height:56px;border-radius:14px;'
                f'border:1px solid #E3E8EF">{brand_img("app-logo", 36)}</span>'
                f'<div class="so-title">SothemIA</div>'
                f'<div class="so-subtitle">Espace recrutement Sothema · accès réservé aux équipes RH autorisées</div></div>')
        notice = st.session_state.pop("so_flash_login", None)
        if notice:
            st.info(notice, icon=":material/schedule:")
        try:
            count = admin_count()
        except Exception:
            st.error("Le stockage des comptes est injoignable. Réessayez dans un instant ou contactez "
                     "l'administrateur de l'application.", title="Service indisponible")
            return
        if count == 0:
            _first_run_setup()
        else:
            _login_form()


def _first_run_setup():
    st.info("Aucun compte n'existe encore. Créez le premier compte administrateur RH pour initialiser l'espace.",
            title="Initialisation", icon=":material/admin_panel_settings:")
    with st.form("so_setup_form", border=False):
        email = st.text_input("E-mail professionnel", key="so_setup_email")
        password = st.text_input("Mot de passe (12 caractères minimum)", type="password", key="so_setup_pw")
        confirm = st.text_input("Confirmer le mot de passe", type="password", key="so_setup_pw2")
        submitted = st.form_submit_button("Créer le compte et se connecter", type="primary", width="stretch")
    if submitted:
        email = email.strip().lower()
        problem = password_problem(password, confirm)
        if not valid_email(email):
            st.error("Adresse e-mail invalide.")
        elif problem:
            st.error(problem)
        elif create_first_admin(email, password):
            _sign_in(email)
        else:
            st.error("Création du compte impossible.")


def valid_email(email):
    return bool(re.fullmatch(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", email or ""))


def password_problem(password, confirm):
    if len(password) < 12:
        return "Le mot de passe doit contenir au moins 12 caractères."
    if password.lower() == password or not re.search(r"\d", password):
        return "Utilisez au moins une majuscule et un chiffre."
    if password != confirm:
        return "Les deux mots de passe ne correspondent pas."
    return None


def _login_form():
    with st.form("so_login_form", border=False):
        email = st.text_input("E-mail professionnel", key="so_login_email")
        password = st.text_input("Mot de passe", type="password", key="so_login_password")
        submitted = st.form_submit_button("Se connecter", type="primary", width="stretch")
    if not submitted:
        return
    email = email.strip().lower()
    # Throttling is counted from the audit log, so opening a new browser session does not reset it.
    locked = store.login_lock_seconds(email) if email else 0
    if locked:
        store.log_event("login_locked", details={"email": email}, actor=email)
        st.error(f"Trop de tentatives pour ce compte. Réessayez dans {max(1, locked // 60)} min.")
        return
    if email and password and verify_admin(email, password):
        _sign_in(email)
    else:
        store.log_event("login_failed", details={"email": email}, actor=email)
        st.error("Identifiants invalides.")


def _sign_in(email):
    st.session_state.is_admin = True
    st.session_state.current_admin_email = email
    st.session_state.current_role = admin_role(email) or "recruteur"
    st.session_state.so_last_seen = datetime.now()
    log_admin_action(email, "login")
    store.log_event("login", actor=email)
    st.rerun()


def sign_out():
    email = actor()
    if email:
        log_admin_action(email, "logout")
        store.log_event("logout", actor=email)
    for key in list(st.session_state.keys()):
        del st.session_state[key]
    st.rerun()


# --------------------------------------------------------------------------- top bar

def _top_search():
    query = (st.session_state.get("so-topsearch") or "").strip()
    st.session_state["so-topsearch"] = ""
    if query:
        ask_sothemia(f"Recherche des profils : {query}", defer=True)


def topbar():
    email = actor()
    with st.container(key="so-topbar"):
        st.text_input("Rechercher un profil", key="so-topsearch", label_visibility="collapsed",
                      placeholder="Rechercher un profil... ex. assurance qualité BPF Casablanca",
                      icon=":material/search:", on_change=_top_search)
        with st.container(key="so-help"):
            with st.popover(":material/help:", help="Aide"):
                st.markdown("**Aide SothemIA**")
                st.caption("Ctrl/Cmd + K : rechercher un profil depuis n'importe quelle page. La recherche est confiée "
                           "à SothemIA, qui interroge la CVthèque.")
                st.caption("Les scores sont indicatifs : chaque analyse est relue et validée par une personne RH.")
        with st.container(key="so-account"):
            with st.popover(initials(email.split("@")[0], "RH")):
                st.html(f'<div class="so-menu-id">{avatar(initials(email.split("@")[0], "RH"))}<div>'
                        f'<b>{esc(email)}</b><span class="r">{esc(ROLES.get(current_role(), current_role()))}</span></div></div>')
                if st.button("Paramètres du compte", type="tertiary", key="so-menu-settings", width="stretch"):
                    st.session_state["settings_section"] = "profil"
                    goto("settings")
                if st.button("Déconnexion", icon=":material/logout:", type="tertiary", key="so-menu-logout", width="stretch"):
                    sign_out()
        st.iframe(
            """<script>
            const d = window.parent.document;
            if (!d.__soShortcut) {
              d.__soShortcut = true;
              d.addEventListener('keydown', (e) => {
                if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
                  const input = d.querySelector('.st-key-so-topsearch input');
                  if (input) { e.preventDefault(); input.focus(); }
                }
              });
            }
            </script>""", height=1, width=1)


# --------------------------------------------------------------------------- dashboard

def _weekly(events, weeks=6, cumulative=False, base=0):
    """Counts per week (oldest first) for a list of datetimes."""
    now = datetime.now()
    buckets = [0] * weeks
    for moment in events:
        if not moment:
            continue
        age = (now - moment).days // 7
        if 0 <= age < weeks:
            buckets[weeks - 1 - age] += 1
    if cumulative:
        running, out = base, []
        for count in buckets:
            running += count
            out.append(running)
        return out
    return buckets


def _qualification_delays(audit):
    """Days between import and first RH status change, per candidate (from the audit log)."""
    ingested, first_change = {}, {}
    for entry in audit:
        cid, when = entry["candidate_id"], to_local(entry["created_at"])
        if not cid or not when:
            continue
        if entry["action"] == "candidate_ingested":
            ingested[cid] = when
        elif entry["action"] == "review_status_changed":
            if cid not in first_change or when < first_change[cid]:
                first_change[cid] = when
    return {cid: ((first_change[cid] - ingested[cid]).total_seconds() / 86400, first_change[cid])
            for cid in first_change if cid in ingested and first_change[cid] >= ingested[cid]}


def page_dashboard(app):
    actions = header_with_actions("Tableau de bord")
    with actions:
        if st.button("Importer des CV", icon=":material/upload_file:", key="dash_import"):
            goto("import")
        if st.button("Demander à SothemIA", icon=":material/auto_awesome:", type="primary", key="dash_ask"):
            goto("assistant")
    if is_manager() and not roles_ready():
        st.warning(MIGRATION_004_MESSAGE + " L'historique de SothemIA n'est pas enregistré.", icon=":material/database:")

    rows = fetch_candidates()
    audit = store.list_audit(limit=3000)
    if not rows:
        with st.container(border=True, key="card-dash-empty"):
            empty_state("users", "La CVthèque est vide",
                        "Importez des CV au format PDF, Word ou image : ils sont extraits, analysés puis validés par "
                        "vous avant d'être indexés. Aucun dossier de démonstration n'est créé.")
            with st.container(horizontal_alignment="center"):
                if st.button("Importer les premiers CV", icon=":material/upload_file:", type="primary", key="dash_first"):
                    goto("import")
            st.space("small")
        _activity_card(audit, limit=6)
        return

    now = datetime.now()
    created = [to_local(r["created_at"]) for r in rows]
    week = sum(1 for c in created if c and now - c < timedelta(days=7))
    to_review = [r for r in rows if r["review"] == "a_examiner"]
    low = [r for r in rows if r["low_conf"]]
    validated = [r for r in rows if r["reviewed_by"]]
    delays = _qualification_delays(audit)
    avg_delay = sum(d for d, _ in delays.values()) / len(delays) if delays else None
    base = len(rows) - sum(_weekly(created))
    validations = [to_local(e["created_at"]) for e in audit if e["action"] == "analysis_validated"]
    kpis = [
        ("Dossiers indexés", str(len(rows)), f"+{week} cette semaine", _weekly(created, cumulative=True, base=base)),
        ("À qualifier", str(len(to_review)), f"{plural(len(low), 'extraction')} à vérifier",
         _weekly([to_local(r["created_at"]) for r in to_review])),
        ("Délai moyen de qualification", f"{fr_number(avg_delay)} j" if avg_delay is not None else "—",
         f"{plural(len(delays), 'dossier qualifié', 'dossiers qualifiés')}", _weekly([when for _, when in delays.values()])),
        ("Analyses validées", str(len(validated)),
         f"{round(len(validated) / len(rows) * 100)} % des dossiers", _weekly(validations)),
    ]
    st.html('<div class="so-kpis">' + "".join(
        f'<div class="so-kpi"><span class="t">{esc(t)}</span><div class="row"><div><div class="v">{esc(v)}</div>'
        f'<div class="d">{esc(d)}</div></div>{sparkline(s)}</div></div>' for t, v, d, s in kpis) + "</div>")

    left, right = st.columns([7, 5], gap="medium")
    with left:
        _pipeline_card(rows, delays, avg_delay)
    with right:
        _activity_card(audit, limit=5, rows=rows)

    left, right = st.columns([8, 4], gap="medium")
    with left:
        _recent_table(rows)
    with right:
        _coverage_card(rows)


def _pipeline_card(rows, delays, avg_delay):
    with st.container(border=True, key="card-pipe"):
        st.html(card_head("Pipeline de recrutement"))
        columns = st.columns(len(store.REVIEW_LABELS), gap="small")
        for col, (key, title) in zip(columns, store.REVIEW_LABELS.items()):
            members = [r for r in rows if r["review"] == key]
            bar = "sky" if key == "retenu" and members else "on" if members else ""
            with col:
                st.html(f'<div class="so-pipe-col"><div class="h"><span>{esc(title)}</span><b>{len(members)}</b></div>'
                        f'<div class="bar {bar}"></div></div>')
                with st.container(key=f"pipe-lane-{key}"):
                    if not members:
                        st.html('<div class="so-pipe-empty">Aucun dossier</div>')
                    for r in members[:2]:
                        with st.container(key=f"click-mini-{r['id']}"):
                            st.html(f'<div class="so-mini"><div class="top">{candidate_avatar(r, "sm")}'
                                    f'<span class="so-mono">{esc(r["score"] if r["score"] is not None else "—")}</span></div>'
                                    f'<b>{esc(r["name"] or "Nom non détecté")}</b>'
                                    f'<span class="f">{esc(r["sector"] if r["sector"] != "À vérifier" else role_line(r))}</span></div>')
                            if st.button("Ouvrir", key=f"mini-open-{r['id']}"):
                                goto("cvtheque", id=r["id"])
                    if len(members) > 2:
                        st.caption(f"+ {len(members) - 2} autre(s)")
        shortlisted = sum(1 for r in rows if r["review"] == "retenu")
        validated = sum(1 for r in rows if r["reviewed_by"])
        st.html('<div class="so-pipe-foot">'
                f'<div><div class="t">Conversion vers présélection</div><div class="v">{round(shortlisted / len(rows) * 100)} %</div></div>'
                f'<div><div class="t">Délai moyen de qualification</div><div class="v">'
                f'{esc(fr_number(avg_delay) + " j" if avg_delay is not None else "—")}</div></div>'
                f'<div><div class="t">Analyses validées par RH</div><div class="v">{validated}/{len(rows)}</div></div></div>')


_ACTIVITY_ICONS = {
    "candidate_ingested": "file-up", "review_status_changed": "user-check", "analysis_validated": "check",
    "ai_analysis_saved": "sparkles", "profile_reextracted": "sparkles", "login": "log-in", "logout": "log-in",
    "ingestion_failed": "alert", "duplicate_rejected": "alert", "import_rejected": "x", "login_failed": "alert",
    "candidate_deleted": "trash", "export_csv": "database", "export_excel": "database", "notes_saved": "file",
}


def _activity_card(audit, limit=5, rows=None):
    names = {r["id"]: r["name"] for r in (rows or [])}
    with st.container(border=True, key="card-activity"):
        st.html(card_head("Activité récente"))
        meaningful = [e for e in audit if e["action"] not in ("login", "logout", "login_failed", "login_locked")][:limit]
        if not meaningful:
            st.caption("Aucune activité enregistrée.")
            return
        items = []
        for entry in meaningful:
            title = AUDIT_LABELS.get(entry["action"], entry["action"])
            cid = entry["candidate_id"]
            if cid and names.get(cid):
                title += f" : {names[cid]}"
            sub = " · ".join(filter(None, [f"par {(entry['actor'] or 'système').split('@')[0]}", ref(cid) if cid else ""]))
            when = to_local(entry["created_at"])
            stamp = ("Aujourd'hui" if when and when.date() == datetime.now().date() else
                     when.strftime("%d.%m") if when else "—") + ("\n" + when.strftime("%H:%M") if when else "")
            items.append(f'<div class="so-act"><span class="i">{icon(_ACTIVITY_ICONS.get(entry["action"], "file"))}</span>'
                         f'<div><b>{esc(title)}</b><span class="s">{esc(sub)}</span></div>'
                         f'<span class="when">{esc(stamp)}</span></div>')
        st.html("".join(items))


def _recent_table(rows):
    with st.container(border=True, key="card-recent-flush"):
        st.html(card_head("Derniers dossiers"))
        grid = "grid-template-columns: minmax(180px,2.2fr) 1.4fr .8fr 1.2fr 1fr"
        st.html(f'<div class="so-thead" style="{grid}"><span>Candidat</span><span>Famille</span><span>Reçu le</span>'
                f'<span>Score</span><span class="r" style="text-align:right">Statut</span></div>')
        for r in rows[:5]:
            with st.container(key=f"click-row-dash-{r['id']}"):
                st.html(f'<div class="so-tr" style="{grid}"><div class="who"><div><b>{esc(r["name"] or "Nom non détecté")}</b>'
                        f'<span class="so-mono">{ref(r["id"])} · {esc(role_line(r))}</span></div></div>'
                        f'<span>{esc(r["sector"])}</span><span class="so-tnum">{esc(fmt_short(r["created_at"]))}</span>'
                        f'<span>{meter(r["score"] or 0)} <span class="so-tnum" style="color:#0F294A;margin-left:6px">'
                        f'{esc(r["score"] if r["score"] is not None else "—")}</span></span>'
                        f'<span class="r">{review_tag(r["review"], store.REVIEW_LABELS)}</span></div>')
                if st.button("Ouvrir", key=f"dash-row-{r['id']}"):
                    goto("cvtheque", id=r["id"])
        with st.container(horizontal=True, horizontal_alignment="right", key="dash-all-row"):
            if st.button("Tous les dossiers", icon=":material/arrow_forward:", type="tertiary", key="dash_all"):
                goto("cvtheque")


def _coverage_card(rows):
    with st.container(border=True, key="card-coverage"):
        st.html(card_head("Couverture des compétences"))
        lines = []
        for domain in quality.SKILL_DOMAINS:
            strong = sum(1 for r in rows if r["domains"].get(domain, 0) >= 2)
            segs = min(3, strong)
            word = "Forte" if strong >= 3 else "Partielle" if strong else "Absente"
            cells = "".join(f'<i class="{"on" if i < segs else ""}"></i>' for i in range(3))
            lines.append(f'<div class="so-cov"><span>{esc(domain)}</span><span class="segs">{cells}</span>'
                         f'<span class="lv {"off" if not strong else ""}">{word}</span></div>')
        st.html("".join(lines))
        st.caption("Profils dont le CV mentionne plusieurs éléments du domaine.")
        if st.button("Obtenir la synthèse détaillée", icon=":material/auto_awesome:", key="dash_cov_ask", width="stretch"):
            ask_sothemia("Fais une synthèse détaillée de la couverture des compétences du vivier : domaines forts, "
                         "domaines faibles et profils à examiner en priorité.")


# --------------------------------------------------------------------------- CVthèque

_FILTER_DEFAULTS = {
    "cv_q": "", "cv_status": "Tous", "cv_family": "Toutes les familles", "cv_sort": "Plus récents",
    "cv_function": "Toutes", "cv_experience": "Tous", "cv_education": "Tous", "cv_diploma": "Tous",
    "cv_conf": "Toutes", "cv_valid": "Toutes", "cv_min_score": 0, "cv_skill": "Toutes", "cv_page": 1,
}
_SORTS = ["Plus récents", "Expérience", "Score"]


def _reset_filters():
    for key, value in _FILTER_DEFAULTS.items():
        st.session_state[key] = value


def _close_panel():
    st.query_params.pop("id", None)


def _select(cid):
    st.query_params["id"] = str(cid)


def page_cvtheque(app):
    for key, value in _FILTER_DEFAULTS.items():
        st.session_state.setdefault(key, value)
    everything = fetch_candidates()
    raw_id = st.query_params.get("id", "")
    selected = next((r for r in everything if str(r["id"]) == raw_id), None)

    if selected:
        main, panel = st.columns([2.9, 1], gap="small")
    else:
        main, panel = st.container(), None

    with main:
        actions = header_with_actions("CVthèque")
        with actions:
            if is_manager():
                st.download_button("Exporter", csv_bytes(export_frame(everything)), "cvtheque_sothema.csv", "text/csv",
                                   icon=":material/download:", disabled=not everything, key="cv_export_all",
                                   on_click=_log_export, args=("export_csv", len(everything)))
            if st.button("Importer des CV", icon=":material/upload_file:", type="primary", key="cv_import"):
                goto("import")
        if not everything:
            with st.container(border=True, key="card-cv-empty"):
                empty_state("users", "Aucun CV dans la CVthèque",
                            "Les CV apparaissent ici après extraction, analyse et validation RH dans l'import.")
                with st.container(horizontal_alignment="center"):
                    if st.button("Importer des CV", icon=":material/upload_file:", type="primary", key="cv_empty_import"):
                        goto("import")
                st.space("small")
            return
        rows = _cv_toolbar(everything)
        _cv_table(rows, selected, compact=bool(selected))
    if selected and panel is not None:
        with panel:
            _cv_panel(app, selected)


def _cv_toolbar(everything):
    with st.container(horizontal=True, vertical_alignment="center", key="cv-toolbar"):
        st.text_input("Rechercher", key="cv_q", placeholder="Nom, compétence, ville…", icon=":material/search:",
                      label_visibility="collapsed", width=280)
        st.segmented_control("Statut", ["Tous", *store.REVIEW_LABELS], key="cv_status", required=True,
                             format_func=lambda k: "Tous" if k == "Tous" else store.REVIEW_LABELS[k],
                             label_visibility="collapsed")
        families = ["Toutes les familles"] + sorted({r["sector"] for r in everything if r["sector"] != "À vérifier"},
                                                    key=str.lower)
        if st.session_state.cv_family not in families:
            st.session_state.cv_family = "Toutes les familles"
        st.selectbox("Famille de métier", families, key="cv_family", label_visibility="collapsed", width=210)
        st.selectbox("Trier", _SORTS, key="cv_sort", label_visibility="collapsed", width=150)
        with st.popover("Filtres", icon=":material/tune:"):
            functions = sorted({r["function"] for r in everything if r["function"] != "À vérifier"}, key=str.lower)
            diplomas = sorted({r["diploma"] for r in everything if r["diploma"] != "À vérifier"}, key=str.lower)
            skills = sorted({s for r in everything for s in r["skills"]}, key=str.lower)
            st.selectbox("Fonction", ["Toutes"] + functions, key="cv_function")
            st.selectbox("Expérience", ["Tous", *_EXPERIENCE_ORDER], key="cv_experience")
            st.selectbox("Niveau d'études", ["Tous", *_EDUCATION_LEVELS, "À vérifier"], key="cv_education")
            st.selectbox("Diplôme / formation", ["Tous"] + diplomas, key="cv_diploma")
            st.selectbox("Compétence précise", ["Toutes"] + skills, key="cv_skill")
            st.selectbox("Qualité d'extraction", ["Toutes", "À vérifier (< 60 %)", "Lisible (≥ 60 %)"], key="cv_conf")
            st.selectbox("Validation de l'analyse", ["Toutes", "À valider", "Validées"], key="cv_valid")
            st.slider("Score indicatif minimum", 0, 100, step=5, key="cv_min_score")
            st.button("Réinitialiser les filtres", on_click=_reset_filters, key="cv_reset_pop", type="tertiary")

    terms, ignored = quality.sanitize_query(st.session_state.cv_q)
    if ignored:
        st.warning(f"Termes ignorés : {', '.join(md(t) for t in ignored)}. L'âge, le genre, la nationalité, la situation "
                   "familiale et la photo ne sont jamais utilisés pour rechercher ou classer.",
                   icon=":material/shield:")
    rows = fetch_candidates(terms) if terms else everything
    rows = [r for r in rows if _matches(r)]
    sort = st.session_state.cv_sort
    if sort == "Expérience":
        rows.sort(key=lambda r: (_EXPERIENCE_ORDER.get(r["experience_level"], 9), -(r["id"] or 0)))
    elif sort == "Score":
        rows.sort(key=lambda r: (-(r["score"] or 0), -(r["id"] or 0)))
    return rows


def _matches(r):
    s = st.session_state
    status = s.get("cv_status", "Tous")
    if status != "Tous" and r["review"] != status:
        return False
    if s.get("cv_review") and r["review"] not in s.cv_review:
        return False
    family = s.get("cv_family", "Toutes les familles")
    if family != "Toutes les familles" and r["sector"] != family:
        return False
    if s.get("cv_sector") and r["sector"] not in s.cv_sector:
        return False
    if s.get("cv_function", "Toutes") != "Toutes" and r["function"] != s.cv_function:
        return False
    if s.get("cv_experience", "Tous") != "Tous" and r["experience_level"] != s.cv_experience:
        return False
    if s.get("cv_education", "Tous") != "Tous" and r["education_level"] != s.cv_education:
        return False
    if s.get("cv_diploma", "Tous") != "Tous" and r["diploma"] != s.cv_diploma:
        return False
    conf = s.get("cv_conf", "Toutes")
    if conf == "À vérifier (< 60 %)" and not r["low_conf"]:
        return False
    if conf.startswith("Lisible") and r["low_conf"]:
        return False
    if s.get("cv_valid") == "À valider" and r["reviewed_by"]:
        return False
    if s.get("cv_valid") == "Validées" and not r["reviewed_by"]:
        return False
    if s.get("cv_skill", "Toutes") != "Toutes" and s.cv_skill not in r["skills"]:
        return False
    if s.get("cv_min_score") and (r["score"] or 0) < s.cv_min_score:
        return False
    return True


def _cv_table(rows, selected, compact=False):
    total = len(rows)
    page_size = 20
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(max(1, st.session_state.get("cv_page", 1)), pages)
    st.session_state.cv_page = page
    items = rows[(page - 1) * page_size: page * page_size]
    if compact:
        grid = "grid-template-columns: minmax(170px,2.3fr) 1fr .6fr 1.5fr 1.2fr .8fr"
        heads = ["Candidat", "Ville", "Exp.", "Score", "Statut", "Ajouté"]
    else:
        grid = "grid-template-columns: minmax(200px,2.4fr) 1.5fr 1fr .6fr 1.4fr 1.2fr .8fr"
        heads = ["Candidat", "Famille", "Ville", "Exp.", "Score", "Statut", "Ajouté"]

    with st.container(border=True, key="card-cvtable-flush"):
        st.html(f'<div class="so-thead" style="{grid}">' + "".join(
            f'<span{" style=\"text-align:right\"" if h == "Ajouté" else ""}>{h}</span>' for h in heads) + "</div>")
        if not items:
            empty_state("search", "Aucun résultat", "Aucun dossier ne correspond à la recherche ou aux filtres actifs.")
            with st.container(horizontal_alignment="center"):
                st.button("Réinitialiser les filtres", on_click=_reset_filters, key="cv_clear")
            st.space("small")
        for r in items:
            cells = [
                f'<div class="who">{candidate_avatar(r, "md")}<div><b>{esc(r["name"] or "Nom non détecté")}</b>'
                f'<span>{esc(role_line(r))}</span></div></div>',
            ]
            if not compact:
                cells.append(f'<span>{esc(r["sector"])}</span>')
            cells += [
                f'<span>{esc(r["location"] or "—")}</span>',
                f'<span>{esc(_EXPERIENCE_SHORT.get(r["experience_level"], "—"))}</span>',
                f'<span>{meter(r["score"] or 0)}<span class="so-tnum" style="color:#0F294A;margin-left:8px">'
                f'{esc(r["score"] if r["score"] is not None else "—")}</span></span>',
                f'<span>{review_tag(r["review"], store.REVIEW_LABELS)}</span>',
                f'<span class="r date"><b class="so-tnum">{esc(fmt_short(r["created_at"]))}</b>'
                f'<span class="so-mono">{ref(r["id"])}</span></span>',
            ]
            sel = " sel" if selected and selected["id"] == r["id"] else ""
            with st.container(key=f"click-row-cv-{r['id']}"):
                st.html(f'<div class="so-tr{sel}" style="{grid}">' + "".join(cells) + "</div>")
                st.button("Sélectionner", key=f"cv-row-{r['id']}", on_click=_select, args=(r["id"],))
        with st.container(horizontal=True, vertical_alignment="center", key="cv-foot"):
            st.html(f'<div class="so-tfoot">{len(items) + (page - 1) * page_size if items else 0} sur '
                    f'{plural(total, "dossier")}</div>')
            if pages > 1:
                if st.button("Précédent", icon=":material/chevron_left:", type="tertiary", disabled=page <= 1, key="cv_prev"):
                    st.session_state.cv_page = page - 1
                    st.rerun()
                st.caption(f"Page {page} / {pages}")
                if st.button("Suivant", icon=":material/chevron_right:", type="tertiary", disabled=page >= pages, key="cv_next"):
                    st.session_state.cv_page = page + 1
                    st.rerun()


def _cv_panel(app, r):
    with st.container(key="so-panel"):
        head_l, head_r = st.columns([4, 1], vertical_alignment="center")
        head_l.html(f'<span class="so-mono">{ref(r["id"])}</span>')
        head_r.button(":material/close:", key="panel_close", type="tertiary", on_click=_close_panel, help="Fermer la fiche")
        st.html(f'<div class="so-pn-id">{candidate_avatar(r, "lg")}<div><h2>{esc(r["name"] or "Nom non détecté")}</h2>'
                f'<div class="role">{esc(role_line(r))}</div>{review_tag(r["review"], store.REVIEW_LABELS)}</div></div>'
                f'<div class="so-pn-grid">'
                f'<div>{label("Ville")}<b>{icon("map-pin", 13) + " " if r["location"] else ""}{esc(r["location"] or "Non précisée")}</b></div>'
                f'<div>{label("Expérience")}<b>{esc(r["experience_level"])}</b></div>'
                f'<div>{label("Formation")}<b>{esc(r["diploma"])}</b></div>'
                f'<div>{label("Source")}<b>{esc(r["source"] or "Non renseignée")}</b></div></div>')
        score = r["score"] or 0
        domains = "".join(
            f'<div class="row {"off" if not n else ""}"><span>{esc(d)}</span>{level(n)}</div>' for d, n in r["domains"].items())
        st.html(f'<div class="so-pn-sec"><div class="row" style="padding:0 0 10px">{label("Score indicatif")}'
                f'<span><b class="so-tnum">{esc(r["score"] if r["score"] is not None else "—")}</b>'
                f'<span class="so-mono">/100</span></span></div>{meter(score, 25)}'
                f'<div style="margin-top:20px">{label("Compétences repérées")}</div>{domains}</div>')
        quotes = r["evidence"] or [(s, "") for s in r["skills"][:3]]
        if quotes:
            quote_icon = icon("quote", 13)
            blocks = []
            for domain, quote in quotes:
                body = f"<p>{quote_icon}<span>{esc(quote)}</span></p>" if quote else ""
                blocks.append(f'<div class="so-quote"><b>{esc(domain)}</b>{body}</div>')
            st.html('<div class="so-pn-sec">' + label("Extraits du CV") + "".join(blocks) + "</div>")
        if r["low_conf"] or r["probable_dup"]:
            notes = []
            if r["low_conf"]:
                notes.append(f"Extraction à vérifier ({round((r['confidence'] or 0) * 100)} %).")
            if r["probable_dup"]:
                notes.append("Même e-mail qu'un autre dossier : doublon probable.")
            st.warning(" ".join(notes), icon=":material/warning:")
        st.html(f'<div style="margin-top:16px">{label("Document source")}</div>')
        row = store.get_candidate(r["id"])
        original = store.get_original_file(dict(row)) if row else None
        mime = document_extractor.FILE_MIME_TYPES.get(r["file_type"], "application/octet-stream")
        st.download_button(f"{r['file']} · {human_size(r['size'])}", original or b"", r["file"] or "cv", mime,
                           icon=":material/description:", key=f"panel_dl_{r['id']}", disabled=not original,
                           width="stretch", on_click=lambda: store.log_event("original_downloaded", r["id"], None, actor()))
        keys = list(store.REVIEW_LABELS)
        with st.container(horizontal=True, vertical_alignment="bottom"):
            status = st.selectbox("Statut RH", keys, index=keys.index(r["review"]) if r["review"] in keys else 0,
                                  format_func=store.REVIEW_LABELS.get, key=f"panel_status_{r['id']}")
            if st.button("Appliquer", key=f"panel_status_go_{r['id']}", disabled=status == r["review"]):
                store.set_review([r["id"]], status, actor())
                st.toast(f"Statut → « {store.REVIEW_LABELS[status]} »", icon=":material/check:")
                st.rerun()
        st.space("small")
        with st.container(horizontal=True):
            if st.button("Analyser avec SothemIA", icon=":material/auto_awesome:", type="primary", key="panel_ask"):
                ask_sothemia(f"Présente le profil du candidat #{r['id']} : points forts étayés par le CV et points à "
                             "vérifier en entretien.")
            interview_label = f"Entretien ({r['interviews']})" if r.get("interviews") else "Entretien"
            if st.button(interview_label, icon=":material/mic:", key="panel_guide",
                         help="Enregistrer un entretien et obtenir le rapport"):
                goto("interview", id=r["id"])
        if st.button("Ouvrir le dossier complet", icon=":material/open_in_new:", type="tertiary", key="panel_full"):
            goto("dossier", id=r["id"])


@st.dialog("Supprimer des dossiers")
def confirm_delete(ids):
    if not is_manager():
        st.error("Seul un administrateur RH peut supprimer des dossiers.")
        return
    data_location = "Supabase Postgres et son Storage privé" if store.backend_name() == "supabase" else "base locale"
    st.write(f"{plural(len(ids), 'dossier')} ({', '.join(ref(i) for i in ids)}) : fiche, CV original et analyses "
             f"seront supprimés de {data_location}. L'opération est tracée dans le journal d'audit et ne peut pas "
             "être annulée.")
    typed = st.text_input("Tapez SUPPRIMER pour confirmer", key="so_delete_confirm") if len(ids) > 1 else "SUPPRIMER"
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Annuler", key="so_delete_cancel"):
            st.rerun()
        if st.button("Supprimer définitivement", type="primary", disabled=typed != "SUPPRIMER", key="so_delete_go"):
            try:
                store.delete_candidates(ids, actor())
            except Exception as exc:
                message = "Suppression effectuée, mais le nettoyage du stockage a échoué."
                if "records were deleted" in str(exc):
                    message += " Réessayez le nettoyage des CV orphelins dans Supabase Storage."
                st.error(message)
                return
            st.session_state["so_flash"] = f"{plural(len(ids), 'dossier')} supprimé(s)."
            st.query_params.pop("id", None)
            goto("cvtheque")


@st.dialog("Purger toute la CVthèque")
def confirm_purge_all():
    if not is_manager():
        st.error("Seul un administrateur RH peut purger la CVthèque.")
        return
    st.warning("Cette action supprime définitivement tous les candidats, analyses et CV stockés. Les comptes RH sont "
               "conservés.", icon=":material/warning:")
    typed = st.text_input("Tapez PURGER pour confirmer", key="so_purge_all_confirm")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Annuler", key="so_purge_cancel"):
            st.rerun()
        if st.button("Confirmer la purge", type="primary", disabled=typed != "PURGER", key="so_purge_go"):
            store.purge_all_candidates(actor=actor())
            st.session_state["so_flash"] = "La CVthèque a été vidée."
            st.rerun()


# --------------------------------------------------------------------------- import

_STEPS = ["Réception", "Extraction du texte", "Structuration", "Contrôle doublons"]


def _start_import_job(app, filename, data, role_info, criteria, use_ai, source, audit_actor):
    """Run one CV import outside Streamlit's request thread.

    A provider that never closes its socket must not prevent the browser from
    rendering other imports or accepting a new upload.
    """
    job_id = uuid.uuid4().hex
    state = {"filename": filename, "source": source, "messages": [], "item": None, "done": False}
    with _IMPORT_JOBS_LOCK:
        _IMPORT_JOBS[job_id] = state

    def report(message):
        with _IMPORT_JOBS_LOCK:
            state["messages"].append(str(message))
            state["messages"] = state["messages"][-30:]

    def run():
        try:
            item = prepare_file(app, filename, data, role_info, criteria, use_ai, report, audit_actor=audit_actor)
        except Exception:
            item = {"filename": Path(filename).name, "size": len(data or b""),
                    "outcome": "error", "steps": 0,
                    "message": "Import interrompu : le service n'a pas terminé."}
        with _IMPORT_JOBS_LOCK:
            state["item"] = item
            state["done"] = True

    threading.Thread(target=run, name=f"sothema-import-{job_id[:8]}", daemon=True).start()
    return job_id


def _import_jobs_view():
    """Display and collect background imports; called from a 1-second fragment."""
    jobs = []
    with _IMPORT_JOBS_LOCK:
        jobs = list(_IMPORT_JOBS.items())
    for job_id, state in jobs:
        with _IMPORT_JOBS_LOCK:
            messages = list(state.get("messages") or [])
            done = state.get("done")
            item = state.get("item")
        latest = messages[-1] if messages else "Import en cours…"
        if done and item:
            item["source"] = state.get("source") or ""
            st.session_state.import_queue.insert(0, item)
            with _IMPORT_JOBS_LOCK:
                _IMPORT_JOBS.pop(job_id, None)
            continue
        with st.container(border=True, key=f"import-job-{job_id}"):
            st.write(f"{state['filename']} — {latest}")


def _render_import_jobs_and_queue():
    _import_jobs_view()
    _import_queue()


if hasattr(st, "fragment"):
    @st.fragment(run_every=1)
    def _live_import_jobs():
        _render_import_jobs_and_queue()
else:
    def _live_import_jobs():
        _render_import_jobs_and_queue()


def page_import(app):
    st.session_state.setdefault("import_queue", [])
    st.session_state.setdefault("uploader_round", 0)
    actions = header_with_actions("Importer des CV")
    with actions:
        if st.button("Voir la CVthèque", key="import_to_cv"):
            goto("cvtheque")

    main, side = st.columns([8, 4], gap="medium")
    with side:
        source, option, use_ai = _import_settings(app)
    with main:
        with st.container(border=True, key="card-drop"):
            st.html(f'<div class="so-drop"><div class="so-drop-ico">{brand_img("nav-import", 28)}</div>'
                    f'<h3>Déposez vos CV ici</h3><p>PDF, Word ou image, jusqu\'à 10 Mo par fichier · import multiple accepté</p></div>')
            files = st.file_uploader("Déposer des CV", type=SUPPORTED_UPLOAD_EXTENSIONS, accept_multiple_files=True,
                                     max_upload_size=MAX_UPLOAD_BYTES // (1024 * 1024),
                                     key=f"so_uploader_{st.session_state.uploader_round}", label_visibility="collapsed")
        if files:
            role_info, criteria = role_from_option(app.job_roles, option)
            for uploaded in files:
                _start_import_job(app, uploaded.name, uploaded.getvalue(), role_info, criteria, use_ai, source, actor())
            st.session_state.uploader_round += 1
            st.rerun()
        # Streamlit reruns this fragment every second while a provider is
        # working, so a finished job appears without requiring another upload.
        _live_import_jobs()
    _import_history()


def _import_settings(app):
    with st.container(border=True, key="card-import-settings"):
        st.html(card_head("Paramètres d'import"))
        source = st.selectbox("Source des candidatures", SOURCES, key="import_source")
        option = st.selectbox("Famille de métier", role_options(app.job_roles, "Détection automatique"), key="import_role",
                              help="Choisir un poste ajoute ses compétences requises au score indicatif.")
        for title, body in (("Anonymiser avant analyse", "Âge, genre, nationalité, situation familiale et photo exclus."),
                            ("Détecter les doublons", "Empreinte du fichier et e-mail comparés aux dossiers existants.")):
            st.divider()
            st.html(f'<div class="so-setrow"><div><b>{esc(title)}</b><span>{esc(body)}</span></div>'
                    f'<span class="so-lock">{icon("lock", 13)} Imposé</span></div>')
        st.divider()
        ai = app.ai_analyzer
        ai_ready = ai.profile_extraction_available
        use_ai = st.toggle("Extraire le profil avec l'IA", value=ai_ready, disabled=not ai_ready, key="import_ai",
                           help=(f"{ai.profile_extraction_provider} lit le CV ; seuls les champs retrouvés mot pour mot "
                                 "dans le texte source sont conservés." if ai_ready
                                 else "Aucun service d'extraction (OpenAI, Anthropic ou Google) n'est configuré sur ce serveur."))
    return source, option, use_ai


_QUEUE_LABEL = {"pending": "à valider", "saved": "indexé", "duplicate": "doublon exact", "rejected": "refusé",
                "error": "erreur", "discarded": "rejeté"}


def prepare_file(app, filename, data, role_info, criteria_label, use_ai, say, audit_actor=None):
    """Validate → extract → analyse → duplicate check. Nothing is stored until RH validates."""
    name = Path(filename).name
    suffix = Path(name).suffix.lower().lstrip(".")
    sha = store.fingerprint(data) if data else ""
    base = {"filename": name, "size": len(data or b""), "sha": sha}

    def stop(kind, reason, steps):
        try:
            _run_with_timeout(
                store.log_event, "ingestion_failed",
                details={"filename": name, "sha256": sha, "reason": reason},
                actor=audit_actor if audit_actor is not None else actor(), timeout=_EVENT_LOG_TIMEOUT_SECONDS,
            )
        except Exception:
            pass
        say(f":red[{md(reason)}]")
        return {**base, "outcome": kind, "message": reason, "steps": steps}

    say("Réception — contrôle du format, de la taille et de l'empreinte")
    if suffix not in SUPPORTED_UPLOAD_EXTENSIONS:
        return stop("rejected", "Format non pris en charge : PDF, DOCX, PNG, JPG/JPEG, TIFF, BMP, GIF ou WebP.", 0)
    if not data:
        return stop("rejected", "Le fichier est vide.", 0)
    if len(data) > MAX_UPLOAD_BYTES:
        return stop("rejected", "Le fichier dépasse la limite de 10 Mo.", 0)
    if (suffix == "pdf" and not data.startswith(b"%PDF")) or (suffix == "docx" and not data.startswith(b"PK")):
        return stop("rejected", f"Le contenu ne correspond pas à un fichier {suffix.upper()}.", 0)
    if suffix in SUPPORTED_IMAGE_EXTENSIONS:
        try:
            document_extractor.validate_image(name, data)
        except ValueError as exc:
            return stop("rejected", str(exc), 0)

    say("Extraction du texte (colonnes, tableaux, en-têtes, OCR si nécessaire)…")
    try:
        remote_parser = getattr(app.ai_analyzer, "nace", None)
        parsed = None
        if remote_parser is not None and getattr(remote_parser, "is_configured", False):
            say("Lecture du PDF par Nace Parse (OCR et mise en page)…")
            try:
                parsed = _run_with_timeout(remote_parser.parse_document, name, data,
                                           timeout=_AI_PROFILE_TIMEOUT_SECONDS)
            except TimeoutError:
                say(":orange[Nace Parse n'a pas répondu après 60 secondes ; OCR local utilisé.]")
        remote_text = (parsed or {}).get("text") if isinstance(parsed, dict) else None
        if remote_text:
            extraction = document_extractor.ExtractionResult(name, suffix or "pdf", page_count=1)
            extraction.display_text = remote_text
            extraction.normalized_text = remote_text
            extraction.methods = ["nace_parse"]
            extraction.readability_confidence = 0.9
            raw = remote_text
            say(":green[Nace Parse a terminé la lecture du document.]")
        else:
            if parsed and isinstance(parsed, dict) and parsed.get("error"):
                say(f":orange[Nace Parse indisponible : {parsed['error']} ; OCR local utilisé.]")
            extraction = document_extractor.extract_document(name, data, progress=say)
            raw = extraction.display_text or extraction.normalized_text or ""
    except Exception:  # extraction libraries raise many different types
        return stop("error", "Extraction impossible : le document est illisible ou protégé.", 1)
    if not raw.strip():
        reason = "Aucun texte exploitable (PDF scanné, image ou document protégé)."
        if not document_extractor.runtime_capabilities().get("tesseract"):
            reason += " Le moteur OCR n'est pas installé sur ce serveur."
        return stop("error", reason, 1)

    say("Structuration par le moteur local (attributs protégés exclus du texte évalué)…")
    analysis = quality.prepare_analysis(raw, app.analyzer, role_info, criteria_label, extraction=extraction)
    if analysis.get("error"):
        return stop("error", analysis["error"], 2)
    if analysis.get("document_type") != "resume":
        return stop("rejected", f"Le document ne ressemble pas à un CV (type détecté : {analysis.get('document_type')}).", 2)
    profile_warning = None
    photo = photo_extractor.extract_portrait(name, data)
    if photo:
        analysis["photo"] = photo
    if use_ai:
        if not app.ai_analyzer.profile_extraction_available:
            profile_warning = "Vérification IA indisponible : validez ou rejetez manuellement le résultat OCR."
        else:
            ai_provider = app.ai_analyzer.profile_extraction_provider
            ai_timeout = _AI_PROFILE_TIMEOUT_SECONDS
            say(f"Extraction du profil par {ai_provider}, vérifiée contre le texte source…")
            say(f":gray[Le service IA répond — délai maximal {ai_timeout:g} secondes.]")
            def ai_wait(elapsed, remaining):
                # Keep the status card alive and make the bounded wait obvious
                # instead of showing a spinner with no explanation.
                if int(elapsed) and int(elapsed) % 10 == 0:
                    say(f":gray[{ai_provider} répond toujours — {max(0, int(remaining))} s restantes.]")
            try:
                result = _run_with_timeout(
                    app.ai_analyzer.extract_profile_from_document,
                    name, data, raw, header_context=quality.profile_header_context(extraction),
                    timeout=ai_timeout, on_wait=ai_wait,
                )
            except TimeoutError:
                result = {"error": f"Le profil IA n'a pas répondu après {ai_timeout:g} secondes."}
                say(f":orange[Pas de réponse IA après {ai_timeout:g} secondes ; poursuite avec l'OCR et validation manuelle.]")
            except Exception:
                result = {"error": "L'extraction IA a échoué."}
                say(":orange[L'extraction IA a échoué ; poursuite avec l'OCR et validation manuelle.]")
            if not isinstance(result, dict):
                result = {"error": "Réponse IA invalide."}
            if result.get("profile"):
                try:
                    analysis = quality.apply_ai_profile(analysis, result["profile"], raw,
                                                        name_source_text=quality.profile_header_context(extraction))
                    say(f":green[Réponse {ai_provider} reçue et vérifiée.]")
                except ValueError as exc:
                    profile_warning = f"Vérification IA partielle : {exc} · validez ou rejetez manuellement."
                    say(":orange[Réponse IA reçue, mais certains champs ne sont pas vérifiables ; poursuite avec l'OCR.]")
                except Exception:
                    profile_warning = "Vérification IA impossible : validez ou rejetez manuellement le résultat OCR."
                    say(":orange[Réponse IA reçue, mais sa vérification a échoué ; poursuite avec l'OCR.]")
            else:
                profile_warning = (result.get("error", "Extraction IA du profil indisponible.") +
                                   " · validez ou rejetez manuellement le résultat OCR.")
                say(":orange[Réponse IA terminée ; poursuite avec l'OCR et la validation manuelle.]")

    say("Contrôle des doublons — empreinte du fichier…")
    try:
        existing = _run_with_timeout(store.find_by_fingerprint, sha)
    except TimeoutError:
        return stop("error", "Contrôle des doublons indisponible : le stockage ne répond pas dans le délai prévu. Réessayez.", 3)
    except Exception:
        return stop("error", "Contrôle des doublons impossible : vérifiez la connexion au stockage puis réessayez.", 3)
    if existing:
        try:
            _run_with_timeout(store.log_event, "duplicate_rejected", existing,
                              {"filename": name, "existing_id": existing},
                              audit_actor if audit_actor is not None else actor(),
                              timeout=_EVENT_LOG_TIMEOUT_SECONDS)
        except Exception:
            pass
        return {**base, "outcome": "duplicate", "candidate_id": existing, "steps": 4,
                "message": f"Fichier identique au dossier {ref(existing)}."}
    say("Contrôle des doublons — e-mail…")
    try:
        probable = _run_with_timeout(store.find_by_email, analysis.get("email"))
    except TimeoutError:
        return stop("error", "Contrôle des doublons indisponible : le stockage ne répond pas dans le délai prévu. Réessayez.", 3)
    except Exception:
        return stop("error", "Contrôle des doublons impossible : vérifiez la connexion au stockage puis réessayez.", 3)
    meta = analysis["sothema"]
    return {**base, "outcome": "pending", "steps": 4, "data": data, "raw": raw, "analysis": analysis,
            "criteria": criteria_label, "probable": probable, "profile_warning": profile_warning,
            "name": meta.get("name") or "", "confidence": meta.get("confidence")}


def commit_file(item, source=""):
    """Persist a prepared file after RH validation; returns the updated queue item."""
    analysis = dict(item["analysis"])
    if source or item.get("source"):
        analysis["source"] = source or item.get("source")
    meta = analysis["sothema"]
    try:
        cid = store.save_candidate(item["filename"], item["data"], item["raw"], analysis, full_name=meta["name"],
                                   score=int(analysis.get("ats_score") or 0), confidence=meta["confidence"],
                                   target_role=item.get("criteria") or "", actor=actor())
    except store.DuplicateCandidateError as duplicate:
        return {**_strip_payload(item), "outcome": "duplicate", "candidate_id": duplicate.candidate_id,
                "message": f"Fichier identique au dossier {ref(duplicate.candidate_id)}."}
    except Exception:
        return {**_strip_payload(item), "outcome": "error", "steps": 4,
                "message": "Écriture impossible : vérifiez la connexion au stockage puis réessayez l'import."}
    return {**_strip_payload(item), "outcome": "saved", "candidate_id": cid}


def ingest_file(app, filename, data, role_info, criteria_label, say, source=""):
    """Prepare and store in one step (explicit HR action, e.g. a CV attached in SothemIA)."""
    item = prepare_file(app, filename, data, role_info, criteria_label,
                        app.ai_analyzer.profile_extraction_available, say)
    return commit_file(item, source) if item["outcome"] == "pending" else item


def _strip_payload(item):
    return {k: v for k, v in item.items() if k not in ("data", "raw", "analysis")}


def _queue_action(index, accept):
    queue = st.session_state.import_queue
    item = queue[index]
    if accept:
        queue[index] = commit_file(item)
    else:
        store.log_event("import_rejected", details={"filename": item["filename"], "sha256": item["sha"]}, actor=actor())
        queue[index] = {**_strip_payload(item), "outcome": "discarded"}


def _import_queue():
    queue = st.session_state.import_queue
    pending = sum(1 for q in queue if q["outcome"] == "pending")
    with st.container(border=True, key="card-queue-flush"):
        st.html(card_head("File de traitement", f'<span class="so-mono">{plural(len(queue), "fichier")} · {pending} à valider</span>'))
        if not queue:
            empty_state("file", "Aucun fichier en cours",
                        "Chaque CV passe par réception, extraction, structuration et contrôle des doublons, puis attend "
                        "votre validation avant d'être indexé.")
            st.space("small")
            return
        for index, item in enumerate(queue):
            with st.container(horizontal=True, vertical_alignment="center", key=f"queue-{index}"):
                steps = "".join(f'<div class="{"on" if i < item.get("steps", 0) else ""}"><i></i><span>{s}</span></div>'
                                for i, s in enumerate(_STEPS))
                msg, bad = _queue_message(item)
                msg_html = f'<div class="msg{" bad" if bad else ""}">{esc(msg)}</div>' if msg else ""
                st.html(f'<div class="so-q" style="padding:14px 20px"><span class="fi">{icon("file", 18)}</span><div>'
                        f'<div class="nm">{esc(item["filename"])}<small>{esc(human_size(item.get("size")))}</small></div>'
                        f'<div class="so-steps">{steps}</div>{msg_html}</div></div>')
                if item["outcome"] == "pending":
                    st.button("Rejeter", icon=":material/close:", type="tertiary", key=f"q-rej-{index}",
                              on_click=_queue_action, args=(index, False))
                    st.button("Valider", icon=":material/check:", type="primary", key=f"q-ok-{index}",
                              on_click=_queue_action, args=(index, True))
                elif item["outcome"] in ("saved", "duplicate"):
                    if st.button("Ouvrir", icon=":material/open_in_new:", key=f"q-open-{index}"):
                        goto("cvtheque", id=item["candidate_id"])
        if not pending:
            with st.container(horizontal=True, horizontal_alignment="right", key="queue-clear-row"):
                if st.button("Vider la file", type="tertiary", key="import_clear"):
                    st.session_state.import_queue = []
                    st.rerun()


def _queue_message(item):
    outcome = item["outcome"]
    if outcome == "pending":
        parts = [f"{item['name'] or 'Nom non détecté'} · prêt à valider"]
        if item.get("confidence") is not None and item["confidence"] < quality.LOW_CONFIDENCE:
            parts.append(f"extraction à vérifier ({round(item['confidence'] * 100)} %)")
        if item.get("probable"):
            parts.append("même e-mail que " + ", ".join(ref(p) for p in item["probable"]))
        if item.get("profile_warning"):
            parts.append(item["profile_warning"])
        return " · ".join(parts), False
    if outcome == "saved":
        return f"Validé · indexé sous {ref(item['candidate_id'])}", False
    if outcome == "discarded":
        return "Rejeté · aucun dossier créé", False
    return f"{item.get('message', '')} · aucun dossier créé", outcome != "duplicate"


def _import_history():
    audit = store.list_audit(limit=400)
    events = [e for e in audit if e["action"] in ("candidate_ingested", "ingestion_failed", "import_rejected")][:12]
    rows = {r["id"]: r for r in fetch_candidates()}
    with st.container(border=True, key="card-history-flush"):
        st.html(card_head("Historique des imports"))
        if not events:
            st.html('<div class="so-tfoot">Aucun import enregistré.</div>')
            return
        grid = "grid-template-columns: minmax(200px,2.4fr) 1.4fr 1.1fr 1fr .9fr .8fr"
        lines = [f'<div class="so-thead" style="{grid}"><span>Fichier</span><span>Source</span><span>Importé le</span>'
                 f'<span>Par</span><span>Dossier</span><span style="text-align:right">Statut</span></div>']
        for e in events:
            details = parse_json(e["details"])
            cid = e["candidate_id"]
            row = rows.get(cid)
            if e["action"] == "candidate_ingested":
                status = tag("Indexé", "sky") if row else tag("Supprimé")
            else:
                status = tag("Rejeté" if e["action"] == "import_rejected" else "Refusé")
            lines.append(
                f'<div class="so-tr" style="{grid};min-height:48px"><div class="who">{icon("file", 15)}'
                f'<b style="font-weight:500">{esc(details.get("filename") or (row or {}).get("file") or "—")}</b></div>'
                f'<span>{esc((row or {}).get("source") or "—")}</span>'
                f'<span class="so-tnum">{esc(fmt_short(e["created_at"], True))}</span>'
                f'<span class="so-mono">{esc((e["actor"] or "système").split("@")[0])}</span>'
                f'<span class="so-mono" style="color:#0284C7">{ref(cid) if cid else "—"}</span>'
                f'<span class="r">{status}</span></div>')
        st.html("".join(lines))


# --------------------------------------------------------------------------- dossier (full review page)

def page_dossier(app):
    raw_id = st.query_params.get("id", "")
    row = store.get_candidate(int(raw_id)) if raw_id.isdigit() else None
    if not row:
        page_header("Dossier introuvable", crumbs=["CVthèque", "Dossier"])
        with st.container(border=True, key="card-dossier-missing"):
            empty_state("user", "Ce dossier n'existe pas ou a été supprimé")
            with st.container(horizontal_alignment="center"):
                if st.button("Retour à la CVthèque", key="dossier_back_missing"):
                    goto("cvtheque")
            st.space("small")
        return

    cid = row["id"]
    analysis = parse_json(row["local_analysis_json"])
    raw_text = row["raw_text"] or ""
    profile = analysis.get("ai_profile") or {}
    canonical_name = profile.get("name") or row["full_name"] or analysis.get("name") or ""
    meta = quality_meta(analysis, raw_text, canonical_name)
    confidence = row["confidence"] if row["confidence"] is not None else meta.get("confidence")
    score = row["score"] if row["score"] is not None else analysis.get("ats_score")
    title = canonical_name or "Nom non détecté"

    actions = header_with_actions(title, f"{row['source_filename']} · {human_size(row['file_size'])} · "
                                  f"importé le {fmt_dt(row['created_at'])}", crumbs=["CVthèque", ref(cid)])
    with actions:
        mime = document_extractor.FILE_MIME_TYPES.get(row["file_type"], "application/octet-stream")
        original = store.get_original_file(dict(row))
        st.download_button("CV original", original or b"", row["source_filename"], mime,
                           icon=":material/download:", key="dossier_download", disabled=not original,
                           on_click=lambda: store.log_event("original_downloaded", cid, None, actor()))
        if st.button("Entretien", icon=":material/mic:", key=f"prep_interview_{cid}"):
            goto("interview", id=cid)
        if st.button("Retour", icon=":material/arrow_back:", key="dossier_back"):
            goto("cvtheque", id=cid)

    st.markdown(" ".join([
        score_badge(score), confidence_badge(confidence), review_badge(row["review"], store.REVIEW_LABELS),
        f":blue-badge[:material/verified: Analyse validée par {md(row['reviewed_by'])}]" if row["reviewed_by"]
        else ":gray-badge[:material/pending: Analyse à valider]",
    ]))
    redactions = meta.get("protected_redactions") or {}
    if redactions:
        cats = ", ".join(quality.PROTECTED_LABELS.get(k, k) for k in redactions)
        st.caption(f"{plural(sum(redactions.values()), 'mention')} ({cats}) exclue(s) du texte évalué.")
    extraction = meta.get("extraction") or {}
    if extraction:
        methods = ", ".join(extraction.get("methods") or []) or "standard"
        st.caption(f"Extraction : {extraction.get('page_count', 1)} page(s) · {md(methods)}"
                   + (f" · avertissements : {md(', '.join(extraction.get('warnings') or []))}" if extraction.get("warnings") else ""))
    if confidence is not None and confidence < quality.LOW_CONFIDENCE:
        reasons = " · ".join(meta.get("confidence_reasons") or [])
        st.error("Vérifiez les champs et le texte source avant d'utiliser ce profil."
                 + (f" Causes : {md(reasons)}" if reasons else ""),
                 title=f"Extraction à faible confiance ({round(confidence * 100)} %)", icon=":material/report:")
    probable = store.find_by_email(row["email"], exclude_id=cid)
    if probable:
        st.warning(f"Même adresse e-mail que {', '.join(ref(p) for p in probable)}. Vérifiez s'il s'agit de la même "
                   "personne avant toute décision.", title="Doublon probable", icon=":material/content_copy:")

    left, right = st.columns([5, 7], gap="medium")
    with left:
        _dossier_identity(row, analysis, meta)
        _dossier_sections(analysis, meta)
        with st.container(border=True, key="card-dossier-source"):
            st.html(card_head("Texte source"))
            st.code(raw_text or "Aucun texte.", language=None, line_numbers=True, wrap_lines=True, height=420)
    with right:
        _dossier_score(analysis, score, meta)
        _dossier_review(row)
        _dossier_evidence(raw_text, analysis)
        _dossier_criteria(app, row, raw_text, meta)
        _dossier_ai(app, row, raw_text, analysis)
        _dossier_audit(cid)
        if is_manager():
            with st.container(border=True, key="card-dossier-danger"):
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.caption("Supprime la fiche, le CV original et les analyses (tracé dans l'audit).")
                    if st.button("Supprimer le dossier", icon=":material/delete:", key="dossier_delete"):
                        confirm_delete([cid])


def _dossier_identity(row, analysis, meta):
    fields = meta.get("field_confidence") or {}
    profile = analysis.get("ai_profile") or {}
    canonical_name = profile.get("name") or row["full_name"] or analysis.get("name") or ""
    with st.container(border=True, key="card-dossier-identity"):
        st.html(card_head("Informations extraites"))

        def item(name, value, conf_key=None):
            dot = field_dot(fields.get(conf_key, 1.0 if value else 0.0)) if conf_key else ""
            shown = esc(value) if value else '<span class="missing">Non détecté</span>'
            return f"<dt>{dot}{esc(name)}</dt><dd>{shown}</dd>"

        st.html('<dl class="so-kv">' + "".join([
            item("Nom", canonical_name, "name"),
            item("E-mail", row["email"] or profile.get("email") or analysis.get("email"), "email"),
            item("Téléphone", row["phone"] or profile.get("phone") or analysis.get("phone"), "phone"),
            item("Localisation", profile.get("location")),
            item("Fonction / titre", profile.get("headline") or row["target_role"]),
            item("Source", analysis.get("source")),
            item("LinkedIn", analysis.get("linkedin") or profile.get("linkedin")),
            item("Critères de poste", row["target_role"] or "Analyse générale"),
        ]) + "</dl>")
        st.caption("Confiance par champ : " + " · ".join(
            f"{quality.FIELD_LABELS[k]} {round(v * 100)} %" for k, v in fields.items()))


def _dossier_sections(analysis, meta):
    with st.container(border=True, key="card-dossier-skills"):
        st.html(card_head("Compétences repérées"))
        skills = meta.get("skills") or []
        st.markdown(" ".join(f":gray-badge[{md(s)}]" for s in skills) if skills else "_Aucune compétence détectée._")
    for key, name in (("experience", "Expérience"), ("education", "Formation"), ("projects", "Projets")):
        entries = analysis.get(key) or []
        if key == "projects" and not entries:
            continue
        with st.container(border=True, key=f"card-dossier-{key}"):
            st.html(card_head(name))
            if not entries:
                st.caption("Aucune section détectée.")
            for entry in entries[:6]:
                text = re.sub(r"\s+", " ", str(entry)).strip()
                st.markdown("- " + md(text[:400] + ("…" if len(text) > 400 else "")))


def _dossier_score(analysis, score, meta):
    with st.container(border=True, key="card-dossier-score"):
        st.html(card_head("Score indicatif", f'<b class="so-tnum" style="color:#0F294A">{esc(score if score is not None else "—")}</b>/100'))
        criteria = (meta.get("criteria") or {}).get("label")
        st.caption(f"Moteur : {meta.get('engine', 'ResumeAnalyzer (local)')} · critères : "
                   f"{md(criteria) if criteria else 'aucun (analyse générale)'}")
        sections = analysis.get("section_scores") or {}
        for key, name, weight in SECTION_WEIGHTS:
            value = max(0, min(100, int(sections.get(key) or 0)))
            st.progress(value / 100, text=f"{name} · {value}/100 · poids {weight} %")


def _dossier_review(row):
    cid = row["id"]
    with st.container(border=True, key="card-dossier-review"):
        st.html(card_head("Revue RH"))
        with st.container(horizontal=True, vertical_alignment="bottom"):
            keys = list(store.REVIEW_LABELS)
            status = st.selectbox("Statut RH", keys, index=keys.index(row["review"]) if row["review"] in keys else 0,
                                  format_func=store.REVIEW_LABELS.get, key=f"dossier_status_{cid}", width=240)
            if st.button("Enregistrer le statut", key="dossier_status_save", disabled=status == row["review"]):
                store.set_review([cid], status, actor())
                st.toast(f"Statut → « {store.REVIEW_LABELS[status]} »", icon=":material/check:")
                st.rerun()
            if row["reviewed_by"]:
                st.caption(f"Analyse validée par {md(row['reviewed_by'])} le {fmt_dt(row['reviewed_at'])}")
            elif st.button("Valider l'analyse", icon=":material/verified:", type="primary", key="dossier_validate",
                           help="Confirme que vous avez relu le score, les éléments probants et le texte source."):
                store.validate_analysis(cid, actor())
                st.toast("Analyse marquée comme validée", icon=":material/verified:")
                st.rerun()
        with st.form(f"dossier_notes_{cid}", border=False):
            notes = st.text_area("Notes RH", value=row["notes"] or "", max_chars=4000, height=110,
                                 placeholder="Observations factuelles liées au poste…")
            if st.form_submit_button("Enregistrer la note"):
                store.save_notes(cid, notes, actor())
                st.toast("Note enregistrée", icon=":material/check:")
                st.rerun()
        suggestions = [s for s in parse_json(row["local_analysis_json"]).get("suggestions") or [] if s]
        if suggestions:
            st.markdown("**Points à examiner (moteur local)**")
            st.markdown("\n".join(f"- {md(s)}" for s in suggestions[:12]))


def _dossier_evidence(raw_text, analysis):
    with st.container(border=True, key="card-dossier-evidence"):
        st.html(card_head("Éléments probants"))
        rows = quality.build_evidence(raw_text, analysis)
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, height=min(420, 38 + 35 * len(rows)))
        else:
            st.caption("Aucun élément extrait à citer.")


def _dossier_criteria(app, row, raw_text, meta):
    cid = row["id"]
    with st.container(border=True, key="card-dossier-criteria"):
        st.html(card_head("Comparer à des critères de poste"))
        option = st.selectbox("Critères", role_options(app.job_roles)[1:], key=f"dossier_role_{cid}", index=None,
                              placeholder="Choisir un poste de référence…")
        if not option:
            return
        role_info, criteria = role_from_option(app.job_roles, option)
        scoring_text, _ = quality.redact_protected(raw_text)
        match = app.analyzer.calculate_keyword_match(scoring_text, role_info.get("required_skills") or [])
        st.markdown(f"**{round(match['score'])} %** des compétences requises retrouvées dans le CV")
        st.dataframe(pd.DataFrame(quality.keyword_evidence(raw_text, match, parse_json(row["local_analysis_json"]))),
                     hide_index=True)
        if st.button("Recalculer le score avec ces critères", key="dossier_rerun",
                     help="Relance le moteur local avec ces compétences requises ; la validation RH est réinitialisée."):
            analysis = quality.prepare_analysis(raw_text, app.analyzer, role_info, criteria)
            if analysis.get("error") or "sothema" not in analysis:
                st.error(analysis.get("error") or "Analyse impossible.")
            else:
                previous = parse_json(row["local_analysis_json"])
                for keep in ("source", "ai_profile", "photo", "interviews"):
                    if previous.get(keep):
                        analysis[keep] = previous[keep]
                store.update_local_analysis(cid, analysis, score=int(analysis.get("ats_score") or 0),
                                            confidence=analysis["sothema"]["confidence"], target_role=criteria,
                                            actor=actor())
                st.toast("Score recalculé avec les critères du poste", icon=":material/refresh:")
                st.rerun()


def _dossier_ai(app, row, raw_text, analysis):
    cid = row["id"]
    stored = parse_json(row["ai_analysis_json"])
    configured = bool(getattr(app.ai_analyzer, "openai_client", None))
    extractor_ready = app.ai_analyzer.profile_extraction_available
    with st.container(border=True, key="card-dossier-ai"):
        st.html(card_head("Profil IA et analyse facultative"))
        if not configured and not extractor_ready:
            st.caption("Aucun service d'IA n'est configuré sur ce serveur : l'analyse locale reste la référence.")
        else:
            if extractor_ready and st.button(
                    "Réextraire le profil avec l'IA", icon=":material/person_search:", type="primary",
                    key="dossier_profile_reextract",
                    help=f"{app.ai_analyzer.profile_extraction_provider} relit le CV original ; le score n'est pas modifié."):
                original = store.get_original_file(dict(row))
                if not original:
                    st.error("Le CV original est indisponible : le profil n'a pas été modifié.")
                else:
                    with st.spinner("Lecture du CV et extraction du profil…"):
                        try:
                            extraction = document_extractor.extract_document(row["source_filename"], original)
                            profile_text = extraction.display_text or extraction.normalized_text or raw_text
                            result = _run_with_timeout(
                                app.ai_analyzer.extract_profile_from_document,
                                row["source_filename"], original, profile_text,
                                header_context=quality.profile_header_context(extraction),
                                timeout=_AI_PROFILE_TIMEOUT_SECONDS,
                            )
                            if result.get("profile"):
                                updated = quality.apply_ai_profile(analysis, result["profile"], profile_text,
                                                                   name_source_text=quality.profile_header_context(extraction))
                                verified = updated.get("ai_profile") or {}
                                store.update_profile(
                                    cid, updated, full_name=verified.get("name") or row["full_name"] or updated.get("name") or "",
                                    email=verified.get("email") or row["email"] or updated.get("email") or "",
                                    phone=verified.get("phone") or row["phone"] or updated.get("phone") or "",
                                    summary=updated.get("summary", ""), actor=actor())
                                st.toast("Profil réextrait et enregistré — score inchangé", icon=":material/check:")
                                st.rerun()
                            else:
                                st.error(result.get("error", "Aucun profil vérifiable n'a été retourné."))
                        except TimeoutError:
                            st.error(f"Le profil IA n'a pas répondu après {_AI_PROFILE_TIMEOUT_SECONDS:g} secondes ; aucun champ n'a été modifié.")
                        except (ValueError, OSError, RuntimeError):
                            st.error("Profil IA non enregistré : la réextraction a échoué.")
            if configured and st.button("Lancer l'analyse IA", icon=":material/auto_awesome:", key="dossier_ai_run"):
                with st.spinner("Analyse IA en cours…"):
                    result = app.ai_analyzer.analyze_resume_with_openai(quality.pseudonymize(raw_text, analysis),
                                                                        job_role=row["target_role"] or None)
                if result.get("error"):
                    st.error(result["error"], title="Analyse IA impossible")
                else:
                    store.save_ai_result(cid, f"OpenAI · {app.ai_analyzer.openai_model}", result, actor())
                    st.rerun()
        if stored.get("analysis"):
            st.markdown(f":blue-badge[:material/auto_awesome: {md(stored.get('provider', 'IA'))} · à valider par RH] "
                        f"{score_badge(stored.get('resume_score'))}")
            with st.expander("Rapport IA", expanded=False):
                st.markdown(stored["analysis"])


def _dossier_audit(cid):
    with st.container(border=True, key="card-dossier-audit"):
        st.html(card_head("Historique du dossier"))
        entries = store.list_audit(limit=50, candidate_id=cid)
        if not entries:
            st.caption("Aucun événement.")
            return
        st.dataframe(pd.DataFrame([{
            "Date": to_local(e["created_at"]), "Utilisateur": e["actor"] or "système",
            "Action": AUDIT_LABELS.get(e["action"], e["action"]), "Détails": details_text(e["details"]),
        } for e in entries]), hide_index=True,
            column_config={"Date": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm")})


# --------------------------------------------------------------------------- settings

_SETTINGS = [
    ("profil", "Profil", "Compte et préférences", "user", False),
    ("assistant", "Assistant SothemIA", "Comportement des analyses", "bot", False),
    ("donnees", "Base de données", "Stockage et exports", "database", True),
    ("utilisateurs", "Utilisateurs et rôles", "Accès à l'espace RH", "users", False),
    ("confidentialite", "Confidentialité", "Données, conformité et audit", "shield", False),
]


def _set_section(key):
    st.session_state["settings_section"] = key


def page_settings(app):
    st.html('<div class="so-header" style="margin-bottom:20px"><h1 class="so-title">Paramètres</h1></div>')
    sections = [s for s in _SETTINGS if not s[4] or is_manager()]
    keys = [s[0] for s in sections]
    if st.session_state.get("settings_section") not in keys:
        st.session_state["settings_section"] = "profil"
    current = st.session_state["settings_section"]
    nav, body = st.columns([1, 3.4], gap="large")
    with nav:
        for key, title, sub, ico, _ in sections:
            on = key == current
            with st.container(key=f"click-set-{key}"):
                st.html(f'<div class="so-setnav{" on" if on else ""}">{icon(ico, 18)}<div><b>{esc(title)}</b>'
                        f'<span>{esc(sub)}</span></div></div>')
                st.button(title, key=f"set-btn-{key}", on_click=_set_section, args=(key,))
        st.html(f"<style>.st-key-click-set-{current}{{background:#fff;border-color:#E3E8EF !important}}</style>")
    with body:
        title, ico = next((s[1], s[3]) for s in sections if s[0] == current)
        st.html(f'<div class="so-sec-title">{icon(ico, 18)} {esc(title)}</div>')
        {"profil": _settings_profile, "assistant": lambda: _settings_assistant(app), "donnees": _settings_data,
         "utilisateurs": _settings_accounts, "confidentialite": lambda: _settings_privacy(app)}[current]()


def _setting_row(title, body, locked=False):
    lock = f'<span class="so-lock">{icon("lock", 13)} Imposé</span>' if locked else ""
    return f'<div class="so-setrow" style="padding:14px 0;border-bottom:1px solid #E3E8EF"><div><b>{esc(title)}</b>' \
           f'<span>{esc(body)}</span></div>{lock}</div>'


def _settings_profile():
    email = actor()
    with st.container(border=True, key="card-set-profile"):
        st.html(f'<div class="so-menu-id" style="border:0">{avatar(initials(email.split("@")[0], "RH"), "lg")}<div>'
                f'<b style="font-size:15px">{esc(email)}</b><span class="r">{esc(ROLES.get(current_role(), current_role()))}</span></div></div>'
                + _setting_row("Déconnexion automatique", f"Après {SESSION_IDLE_HOURS} heures d'inactivité.", True)
                + _setting_row("Langue de l'interface", "Français.", True))
    with st.container(border=True, key="card-set-password"):
        st.html(card_head("Changer mon mot de passe"))
        with st.form("so_change_pw", border=False, clear_on_submit=True):
            current = st.text_input("Mot de passe actuel", type="password")
            new = st.text_input("Nouveau mot de passe (12 caractères, une majuscule, un chiffre)", type="password")
            confirm = st.text_input("Confirmer le nouveau mot de passe", type="password")
            submitted = st.form_submit_button("Mettre à jour", type="primary")
        if submitted:
            problem = password_problem(new, confirm)
            if problem:
                st.error(problem)
            elif update_admin_password(email, current, new):
                store.log_event("password_changed", actor=email)
                st.success("Mot de passe mis à jour.")
            else:
                st.error("Mot de passe actuel incorrect.")


def _settings_assistant(app):
    from utils.hr_agent import SothemaHRAgent
    agent = SothemaHRAgent()
    with st.container(border=True, key="card-set-assistant"):
        state = f"Groq · {agent.model}" if agent.is_configured else "Non configuré : définissez GROQ_API_KEY côté serveur."
        st.html(_setting_row("Modèle de SothemIA", state)
                + _setting_row("Validation humaine obligatoire", "Aucune décision automatique : chaque analyse est relue par RH.", True)
                + _setting_row("Données transmises au modèle", "Identifiants, coordonnées et notes RH ne sont jamais envoyés.", True)
                + _setting_row("Exclusion des critères protégés", "Âge, genre, nationalité, situation familiale et photo ignorés.", True))
    with st.container(border=True, key="card-set-providers"):
        st.html(card_head("Fournisseurs IA facultatifs"))
        st.dataframe(pd.DataFrame([{"Fournisseur": name, "Statut": "Clé configurée" if ok else "Clé manquante",
                                    "Modèle": model or "—"} for name, ok, model in ai_providers(app)]), hide_index=True)
        st.caption("Les clés sont lues depuis l'environnement du serveur ou les secrets Streamlit ; elles ne sont jamais "
                   "affichées ni stockées en base.")


def _settings_data():
    if not is_manager():
        st.info("Réservé aux administrateurs RH.")
        return
    stats = store.storage_stats()
    health = store.backend_health()
    rows = fetch_candidates()
    st.html('<div class="so-kpis">' + "".join(
        f'<div class="so-kpi"><span class="t">{esc(t)}</span><div class="v">{esc(v)}</div></div>' for t, v in (
            ("Dossiers", len(rows)), ("Entrées d'audit", store.audit_count()),
            ("Base de données", "Supabase" if stats.get("backend") == "supabase" else human_size(stats["db_bytes"])),
            ("CV originaux", human_size(stats["original_bytes"])))) + "</div>")
    with st.container(border=True, key="card-set-data"):
        if not health.get("ok"):
            st.error("Le stockage est inaccessible. Vérifiez la configuration du serveur.", title="État du stockage")
        else:
            backend = health.get("backend", "SQLite local")
            st.html(_setting_row("Stockage", f"{backend} · opérationnel")
                    + _setting_row("CV originaux", "Bucket privé Supabase Storage" if stats.get("backend") == "supabase"
                                   else "Conservés dans la base locale"))
        with st.container(horizontal=True):
            st.download_button("Exporter les dossiers (CSV)", csv_bytes(export_frame(rows)), "cvtheque_sothema.csv",
                               "text/csv", icon=":material/download:", disabled=not rows, key="data_csv",
                               on_click=_log_export, args=("export_csv", len(rows)))
            st.download_button("Exporter les dossiers (Excel)", _excel_bytes(rows) if rows else b"", "cvtheque_sothema.xlsx",
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               icon=":material/table_view:", disabled=not rows, key="data_xlsx",
                               on_click=_log_export, args=("export_excel", len(rows)))
            if stats.get("backend") != "supabase" and st.button("Préparer une sauvegarde", icon=":material/backup:",
                                                                key="data_backup_prepare"):
                st.session_state["so_backup"] = store.backup_bytes()
        if stats.get("backend") != "supabase" and st.session_state.get("so_backup"):
            st.download_button("Télécharger la sauvegarde", st.session_state["so_backup"],
                               f"sothema_backup_{datetime.now():%Y%m%d_%H%M}.db", "application/octet-stream",
                               icon=":material/download:", type="primary", key="data_backup_dl", on_click=_backup_downloaded)
        st.caption("Les exports contiennent des données personnelles : stockez-les sur un emplacement sécurisé.")
    with st.container(border=True, key="card-set-engines"):
        st.html(card_head("Moteurs d'extraction"))
        capabilities = document_extractor.runtime_capabilities()
        st.html("".join(_setting_row(name, "Disponible" if capabilities[key] else "Non installé : revue manuelle")
                        for key, name in (("pdftotext", "Texte PDF"), ("poppler", "Rendu des pages (Poppler)"),
                                          ("tesseract", "OCR (Tesseract)"))))
    with st.container(border=True, key="card-set-photos"):
        st.html(card_head("Photos des candidats"))
        st.caption("Les nouveaux CV PDF et Word sont analysés à l'import. Ce traitement recherche la photo dans les "
                   "dossiers importés avant cette fonction. La photo sert uniquement à l'affichage : elle n'entre ni "
                   "dans le score, ni dans la recherche, ni dans les analyses IA.")
        if st.button("Extraire les photos des dossiers existants", icon=":material/photo_camera:", key="photos_backfill"):
            _backfill_photos()
    with st.container(border=True, key="card-set-purge"):
        st.html(card_head("Purge de la CVthèque"))
        st.caption("Supprime tous les dossiers et CV ; les comptes RH sont conservés.")
        if st.button("Purger tous les dossiers", icon=":material/delete_forever:", key="purge_cvtheque_btn"):
            confirm_purge_all()


def _backfill_photos():
    """Look for a portrait in every dossier never checked before (photo key absent)."""
    pending = []
    for row in store.list_candidates(""):
        if "photo" not in parse_json(row["local_analysis_json"]) and (row["file_type"] or "") in ("pdf", "docx"):
            pending.append(row["id"])
    if not pending:
        st.success("Tous les dossiers ont déjà été analysés.", icon=":material/check:")
        return
    found = 0
    progress = st.progress(0.0, text=f"0 / {len(pending)} dossiers")
    for index, cid in enumerate(pending, start=1):
        row = store.get_candidate(cid)
        try:
            original = store.get_original_file(dict(row)) if row else None
        except Exception:
            original = None
        if original:
            photo = photo_extractor.extract_portrait(row["source_filename"] or f"cv.{row['file_type']}", original)
            store.set_photo(cid, photo)
            found += bool(photo)
        progress.progress(index / len(pending), text=f"{index} / {len(pending)} dossiers")
    store.log_event("photos_extracted", details={"count": len(pending), "found": found}, actor=actor())
    _fetch.clear()
    st.success(f"{plural(found, 'photo trouvée', 'photos trouvées')} sur {plural(len(pending), 'dossier')}.",
               icon=":material/photo_camera:")


def _backup_downloaded():
    st.session_state.pop("so_backup", None)
    store.log_event("backup_downloaded", actor=actor())


@st.dialog("Inviter un utilisateur")
def _invite_dialog():
    with st.form("so_invite", border=False):
        email = st.text_input("E-mail professionnel")
        role = st.selectbox("Rôle", list(ROLES), format_func=ROLES.get, index=list(ROLES).index("recruteur"))
        password = st.text_input("Mot de passe provisoire (12 caractères, une majuscule, un chiffre)", type="password")
        confirm = st.text_input("Confirmer", type="password")
        submitted = st.form_submit_button("Créer l'accès", type="primary")
    if submitted:
        email = email.strip().lower()
        problem = password_problem(password, confirm)
        if not valid_email(email):
            st.error("Adresse e-mail invalide.")
        elif problem:
            st.error(problem)
        elif add_admin(email, password, role=role):
            store.log_event("admin_created", details={"email": email, "role": role}, actor=actor())
            st.session_state["so_flash"] = f"Accès créé pour {email}. Transmettez le mot de passe provisoire par un canal sûr."
            st.rerun()
        else:
            st.error("Ce compte existe déjà.")


def _settings_accounts():
    accounts = [a if isinstance(a, dict) else {"email": a[0], "created_at": a[1], "role": "admin"} for a in list_admins()]
    if not roles_ready():
        st.warning(MIGRATION_004_MESSAGE, icon=":material/database:")
        with st.container(border=True, key="card-accounts-flush"):
            st.html("".join(f'<div class="so-tr" style="grid-template-columns:1fr auto"><div class="who">'
                            f'{avatar(initials(a["email"].split("@")[0]), "sm")}<div><b>{esc(a["email"])}</b></div></div>'
                            f'<span class="r">{tag("Actif", "sky")}</span></div>' for a in accounts))
        return
    head, invite = st.columns([4, 1], vertical_alignment="center")
    head.html(label(plural(len(accounts), "compte")))
    if is_manager() and invite.button("Inviter", icon=":material/person_add:", type="primary", key="acc_invite"):
        _invite_dialog()
    grid = "grid-template-columns: minmax(220px,2.2fr) 1.3fr 1.2fr .8fr"
    lines = [f'<div class="so-thead" style="{grid}"><span>Utilisateur</span><span>Rôle</span><span>Créé le</span>'
             f'<span style="text-align:right">Statut</span></div>']
    for a in accounts:
        lines.append(f'<div class="so-tr" style="{grid}"><div class="who">{avatar(initials(a["email"].split("@")[0]), "sm")}'
                     f'<div><b>{esc(a["email"].split("@")[0])}</b><span class="so-mono">{esc(a["email"])}</span></div></div>'
                     f'<span>{esc(ROLES.get(a.get("role"), a.get("role") or "—"))}</span>'
                     f'<span class="so-tnum">{esc(fmt_short(a.get("created_at")) if a.get("created_at") else "—")}</span>'
                     f'<span class="r">{tag("Actif", "sky")}{" " + tag("Vous") if a["email"] == actor() else ""}</span></div>')
    with st.container(border=True, key="card-accounts-flush"):
        st.html("".join(lines))
    if not is_manager():
        st.caption("Seul un administrateur RH peut inviter, modifier ou retirer des accès.")
        return
    others = [a["email"] for a in accounts if a["email"] != actor()]
    if not others:
        return
    with st.container(border=True, key="card-accounts-manage"):
        st.html(card_head("Gérer un accès"))
        with st.container(horizontal=True, vertical_alignment="bottom"):
            target = st.selectbox("Compte", others, key="acc_target", width=280)
            current = next((a.get("role") for a in accounts if a["email"] == target), "recruteur")
            role = st.selectbox("Rôle", list(ROLES), format_func=ROLES.get, key=f"acc_role_{target}",
                                index=list(ROLES).index(current) if current in ROLES else 1, width=200)
            if st.button("Appliquer", key="acc_apply", disabled=role == current):
                if set_admin_role(target, role, actor()):
                    st.session_state["so_flash"] = f"Rôle de {target} : {ROLES[role]}."
                    st.rerun()
                st.error("Modification refusée : il doit rester au moins un administrateur RH.")
            if st.button("Retirer l'accès", icon=":material/person_remove:", key="acc_delete"):
                if delete_admin(target, actor()):
                    st.session_state["so_flash"] = f"Accès retiré pour {target}."
                    st.rerun()
                st.error("Suppression refusée : il doit rester au moins un administrateur RH.")


def _settings_privacy(app):
    with st.container(border=True, key="card-set-privacy"):
        st.html(_setting_row("Validation humaine", "Aucun rejet ni aucune invitation automatique ; chaque analyse est validée par RH.", True)
                + _setting_row("Exclusion des critères protégés", "Âge, genre, nationalité, situation familiale et photo retirés du texte évalué et ignorés dans la recherche.", True)
                + _setting_row("Traçabilité", "Chaque élément extrait est relié à sa citation dans le CV ; chaque action est journalisée.", True)
                + _setting_row("Traitement des CV", "Extraction et score calculés sur le serveur de l'application ; l'IA externe ne reçoit qu'un texte pseudonymisé.", True))
    with st.container(border=True, key="card-set-weights"):
        st.html(card_head("Pondération du score indicatif"))
        st.dataframe(pd.DataFrame([{"Composante": name, "Poids": f"{weight} %"} for _, name, weight in SECTION_WEIGHTS]),
                     hide_index=True)
        st.caption("Le score mesure la structure et la complétude du CV, pas la valeur d'une personne.")
    _settings_audit()


def _settings_audit():
    entries = store.list_audit(limit=5000)
    with st.container(border=True, key="card-set-audit"):
        st.html(card_head("Journal d'audit"))
        with st.container(horizontal=True, vertical_alignment="bottom"):
            query = st.text_input("Filtrer", key="audit_q", placeholder="Utilisateur, fichier, détail…", width=300)
            kinds = st.multiselect("Actions", sorted({e["action"] for e in entries}), key="audit_kinds",
                                   format_func=lambda a: AUDIT_LABELS.get(a, a), placeholder="Toutes", width=320)
        frame = pd.DataFrame([{
            "Date": to_local(e["created_at"]), "Utilisateur": e["actor"] or "système",
            "Action": AUDIT_LABELS.get(e["action"], e["action"]),
            "Dossier": ref(e["candidate_id"]) if e["candidate_id"] else "—", "Détails": details_text(e["details"]),
            "_action": e["action"],
        } for e in entries])
        if not frame.empty:
            if kinds:
                frame = frame[frame["_action"].isin(kinds)]
            if query:
                blob = frame[["Utilisateur", "Action", "Dossier", "Détails"]].astype(str).agg(" ".join, axis=1)
                frame = frame[blob.str.contains(query, case=False, regex=False)]
        frame = frame.drop(columns=["_action"], errors="ignore")
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(f"{plural(len(frame), 'entrée')} · journal en ajout seul")
            if is_manager():
                st.download_button("Exporter", csv_bytes(frame), "journal_audit_sothema.csv", "text/csv",
                                   icon=":material/download:", disabled=frame.empty, key="audit_export",
                                   on_click=_log_export, args=("audit_exported", len(frame)))
        if frame.empty:
            empty_state("file", "Aucune entrée", "Les connexions, imports, revues et exports apparaissent ici.")
        else:
            st.dataframe(frame, hide_index=True, height=420,
                         column_config={"Date": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm:ss")})
