"""Parse candidate CVs with Nace Document AI and propose source-grounded fields.

Nace returns Markdown rather than structured profile citations. This module maps the
Markdown conservatively; ``sothema_quality.normalize_ai_profile`` remains the final
verifier against the application's independent local CV extraction before persistence.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
import unicodedata
from pathlib import Path
from typing import Any, Dict, Optional

import requests

DEFAULT_BASE_URL = "https://console.nace.ai"
CLIENT_HEADER = "sothemia/1"
_WAIT_SECONDS = 60  # Nace caps parse wait_seconds at 60.
_POLL_DEADLINE_SECONDS = 150
_PARSE_TEXT_LIMIT = 120_000

# Labels for headings/explicit label-value lines commonly used in French and English CVs.
_FIELD_LABELS = {
    "name": ("nom", "name", "full name", "candidate"),
    "email": ("e-mail", "email", "courriel"),
    "phone": ("téléphone", "telephone", "phone", "mobile", "cellulaire"),
    "location": ("localisation", "location", "ville", "city", "adresse", "address"),
    "headline": ("titre professionnel", "headline", "poste actuel", "job title", "fonction", "profession"),
    "linkedin": ("linkedin",),
    "github": ("github",),
    "portfolio": ("portfolio", "site web", "website", "personal website"),
    "languages": ("langues", "languages", "language"),
    "education": ("formation", "éducation", "education", "academic background"),
    "experience": ("expérience professionnelle", "experience professionnelle", "work experience",
                   "professional experience", "experience"),
    "profile_summary": ("résumé professionnel", "resume professionnel", "professional summary",
                        "profile summary", "profil", "about", "objective", "objectif"),
}
_LIST_FIELDS = {"languages", "education", "experience"}
_SUPPORTED_FIELDS = set(_FIELD_LABELS)
_EMAIL_RE = re.compile(r"(?i)\b[\w.+%'-]+@[\w.-]+\.[a-z]{2,}\b")
_URL_RE = re.compile(r"(?i)\b(?:https?://)?(?:www\.)?(?:linkedin\.com/in|github\.com/)[^\s|,;]+")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d ()./-]{6,}\d)(?!\w)")


def _setting(name: str, default: str = "") -> str:
    """Read NACE_* environment variables first, then the [nace] Streamlit section."""
    value = os.getenv(f"NACE_{name.upper()}", "").strip()
    if value:
        return value
    try:
        import streamlit as st
        section = st.secrets.get("nace", {})
        return str(section.get(name, default) or default).strip()
    except Exception:
        return default


class NaceError(RuntimeError):
    """Safe-to-display Nace request failure."""


class NaceProfileExtractor:
    provider = "Nace"

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None,
                 session: Optional[requests.Session] = None):
        self.api_key = (api_key if api_key is not None else _setting("api_key")).strip()
        self.base_url = (base_url or _setting("base_url", DEFAULT_BASE_URL)).rstrip("/")
        self.session = session or requests.Session()

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _headers(self, json_body: bool = True) -> Dict[str, str]:
        headers = {"Authorization": f"Bearer {self.api_key}", "X-Nace-Client": CLIENT_HEADER}
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _check(self, response) -> Dict[str, Any]:
        try:
            body = response.json()
        except (ValueError, AttributeError):
            body = {}
        if response.status_code >= 400:
            error = body.get("error") if isinstance(body.get("error"), dict) else body
            code = (error or {}).get("code") or response.status_code
            raise NaceError(f"Nace a refusé la requête ({code}).")
        return body

    def _wait(self, job: Dict[str, Any]) -> Dict[str, Any]:
        deadline = time.monotonic() + _POLL_DEADLINE_SECONDS
        while job.get("status") in ("queued", "running"):
            job_id = job.get("job_id") or job.get("id")
            if time.monotonic() > deadline or not job_id:
                raise NaceError("Nace n'a pas terminé l'analyse à temps.")
            time.sleep(2)
            job = self._check(self.session.get(f"{self.base_url}/v1/documents/jobs/{job_id}",
                                               headers=self._headers(False), timeout=30))
        if job.get("status") != "succeeded":
            error = job.get("error") or {}
            raise NaceError(f"Analyse Nace en échec ({error.get('code') or job.get('status')}).")
        return job if job.get("result_type") == "parse" else job.get("result") or {}

    def _upload(self, filename: str, content: bytes):
        path = f"sothemia/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"
        grant = self._check(self.session.post(
            f"{self.base_url}/v1/documents/upload-grants", headers=self._headers(),
            json={"path": path, "ttl_seconds": 600, "max_bytes": len(content)}, timeout=30))
        uploaded = self._check(self.session.post(
            grant["upload_url"], headers={"X-Upload-Token": grant["token"]},
            files={"file": (Path(path).name, content)}, data={"metadata": json.dumps({"path": path})}, timeout=120))
        result = uploaded.get("result") if uploaded.get("status") == "succeeded" else self._wait(uploaded)
        file_id = ((result or {}).get("file") or {}).get("file_id")
        if not file_id:
            raise NaceError("Nace n'a pas renvoyé d'identifiant de fichier.")
        return grant["workspace_id"], file_id

    def _delete(self, workspace_id: str, file_id: str) -> None:
        """Best-effort cleanup; Nace deletion removes the uploaded file and derived parse data."""
        try:
            response = self.session.delete(
                f"{self.base_url}/v1/documents/workspaces/{workspace_id}/files/{file_id}",
                headers=self._headers(False), timeout=30)
            if response.status_code >= 400:
                print(f"[Nace] file cleanup failed: HTTP {response.status_code}")
        except requests.RequestException as exc:
            print(f"[Nace] file cleanup failed: {type(exc).__name__}")

    def _parse_workspace_file(self, workspace_id: str, file_id: str) -> str:
        job = self._check(self.session.post(
            f"{self.base_url}/v1/documents/parse", params={"wait_seconds": _WAIT_SECONDS},
            headers=self._headers(), timeout=_WAIT_SECONDS + 30,
            json={"source": {"type": "workspace_file", "workspace_id": workspace_id, "file_id": file_id},
                  "output": {"formats": ["markdown"]}}))
        if job.get("result_type") == "parse":
            result = job
        elif job.get("status") == "succeeded":
            result = job.get("result") or {}
        elif job.get("status") in ("queued", "running"):
            result = self._wait(job)
        else:
            raise NaceError(f"Réponse de parsing Nace inattendue ({job.get('status', 'inconnue')}).")
        document = (result or {}).get("document") or {}
        markdown = document.get("markdown")
        if not isinstance(markdown, str) or not markdown.strip():
            raise NaceError("Nace a terminé le parsing sans renvoyer de texte Markdown.")
        return markdown[:_PARSE_TEXT_LIMIT]

    def extract_profile(self, filename: str, content: bytes) -> Dict[str, Any]:
        """Parse a CV to Markdown and propose profile fields with exact source excerpts."""
        if not self.is_configured:
            return {"error": "Nace n'est pas configuré (NACE_API_KEY)."}
        if not content:
            return {"error": "Le fichier du CV est vide."}
        workspace_id = file_id = None
        try:
            workspace_id, file_id = self._upload(filename, content)
            markdown = self._parse_workspace_file(workspace_id, file_id)
            profile = profile_from_markdown(markdown)
            if not profile:
                return {"error": "Nace a parsé le CV, mais aucun champ de profil vérifiable n'a été détecté."}
            # Markdown contains the text used for all proposals; field-level exact quotes
            # keep normalize_ai_profile's existing source verification in force.
            profile["source_quotes"] = {
                key: list(value) if isinstance(value, list) else value for key, value in profile.items()
            }
            return {"profile": profile, "provider": self.provider}
        except NaceError as exc:
            return {"error": str(exc)}
        except (requests.RequestException, KeyError, TypeError, ValueError) as exc:
            print(f"[Nace] parsing failed: {type(exc).__name__}: {exc}")
            return {"error": "Le service Nace est momentanément indisponible."}
        finally:
            if workspace_id and file_id:
                self._delete(workspace_id, file_id)


def _fold_label(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def _clean_markdown_line(value: str) -> str:
    value = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+|>\s*)", "", value)
    value = re.sub(r"^#{1,6}\s+", "", value)
    value = re.sub(r"[`*_~]+", "", value)
    return re.sub(r"\s+", " ", value).strip(" |\t")


def _section_for_heading(heading: str) -> Optional[str]:
    folded = _fold_label(heading)
    matches = [(len(_fold_label(label)), field) for field, labels in _FIELD_LABELS.items()
               for label in labels if _fold_label(label) and _fold_label(label) == folded]
    return max(matches)[1] if matches else None


def _explicit_label_field(label: str) -> Optional[str]:
    folded = _fold_label(label)
    matches = [(len(_fold_label(alias)), field) for field, labels in _FIELD_LABELS.items()
               for alias in labels if _fold_label(alias) == folded]
    return max(matches)[1] if matches else None


def _plausible_name(value: str) -> bool:
    words = re.findall(r"[A-Za-zÀ-ÿ'’\-]+", value)
    rejected = {"curriculum", "vitae", "resume", "résumé", "cv", "profile", "profil", "contact"}
    return (2 <= len(words) <= 5 and len(words) == len(value.split()) and len(value) <= 60
            and not any(char.isdigit() for char in value)
            and not ({word.casefold() for word in words} & rejected))


def profile_from_markdown(markdown: str) -> Dict[str, Any]:
    """Map Nace Markdown labels, sections, and contact patterns to exact text proposals."""
    if not isinstance(markdown, str) or not markdown.strip():
        return {}
    lines = markdown.splitlines()
    profile: Dict[str, Any] = {}
    sections: Dict[str, list[str]] = {}
    current_section: Optional[str] = None
    content_lines: list[str] = []

    for raw in lines:
        stripped = raw.strip()
        heading_match = re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", stripped)
        if heading_match:
            heading_text = _clean_markdown_line(heading_match.group(1))
            current_section = _section_for_heading(heading_text)
            if current_section:
                sections.setdefault(current_section, [])
            elif _plausible_name(heading_text):
                content_lines.append(heading_text)
            continue
        line = _clean_markdown_line(raw)
        if not line or re.fullmatch(r"[-|: ]+", line):
            continue
        content_lines.append(line)
        if current_section:
            # Don't absorb another explicit field label as section body.
            label_match = re.match(r"^([^:：|]{2,45})\s*[:：|]\s*(.+)$", line)
            if label_match and _explicit_label_field(label_match.group(1)):
                current_section = None
            else:
                sections[current_section].append(line)

    # Explicit key-value fields. These are copied, not interpreted or rewritten.
    for line in content_lines:
        match = re.match(r"^([^:：|]{2,45})\s*[:：|]\s*(.+)$", line)
        if not match:
            continue
        field = _explicit_label_field(match.group(1))
        if field and field not in _LIST_FIELDS:
            profile.setdefault(field, match.group(2).strip())

    # Contact details are reliable pattern matches; they're still checked against the
    # application's independent local extraction before being stored.
    email = _EMAIL_RE.search(markdown)
    if email:
        profile.setdefault("email", email.group(0).rstrip(".,;"))
    phone = _PHONE_RE.search(markdown)
    if phone:
        candidate = phone.group(0).strip()
        digits = re.sub(r"\D", "", candidate)
        contact_line = next((line for line in content_lines if candidate in line), "")
        labelled_phone = re.search(r"(?i)\b(?:t[eé]l[eé]phone|telephone|phone|mobile|cellulaire|tel)\b", contact_line)
        if 9 <= len(digits) <= 15 and (candidate.startswith("+") or labelled_phone):
            profile.setdefault("phone", candidate)
    for match in _URL_RE.finditer(markdown):
        value = match.group(0).rstrip(".,;:)")
        field = "linkedin" if "linkedin.com/" in value.casefold() else "github"
        profile.setdefault(field, value)

    for field, items in sections.items():
        values = []
        for item in items:
            if item not in values:
                values.append(item)
        if values:
            profile.setdefault(field, values[:12] if field in _LIST_FIELDS else values[0])

    # CVs commonly place the name as the first plain line rather than under a label.
    for line in content_lines[:12]:
        candidate = line.strip(" |·")
        if _plausible_name(candidate) and not _EMAIL_RE.search(candidate) and not _PHONE_RE.search(candidate):
            profile.setdefault("name", candidate)
            break

    return {key: value for key, value in profile.items() if key in _SUPPORTED_FIELDS and value}


def profile_from_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """Compatibility helper mapping legacy Nace extract responses and citations."""
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    profile: Dict[str, Any] = {key: value for key, value in data.items() if key in _SUPPORTED_FIELDS}
    quotes: Dict[str, Any] = {}
    for field in result.get("fields") or []:
        if not isinstance(field, dict) or field.get("status") == "not_found":
            continue
        parts = [part for part in str(field.get("path") or "").split("/") if part]
        if not parts or parts[0] not in _SUPPORTED_FIELDS:
            continue
        citations = [re.sub(r"\s+", " ", item["source_text"]).strip()
                     for item in field.get("citations") or []
                     if isinstance(item, dict) and item.get("source_text")]
        if not citations:
            continue
        key = parts[0]
        if len(parts) > 1 and parts[1].isdigit():
            slot = quotes.setdefault(key, [])
            index = int(parts[1])
            slot.extend([""] * (index + 1 - len(slot)))
            slot[index] = citations[0]
        elif len(parts) == 1:
            quotes[key] = citations if isinstance(profile.get(key), list) else citations[0]
    profile["source_quotes"] = quotes
    return profile
