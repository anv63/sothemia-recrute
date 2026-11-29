"""SothemIA design system for Streamlit (Figma handoff, November 2026).

The navy top bar is Streamlit's own top navigation restyled with CSS; everything else is
native widgets plus small escaped HTML fragments. Every value inserted into HTML goes
through esc().
"""
import base64
import html
import re
from functools import lru_cache
from pathlib import Path

import streamlit as st

ASSETS = Path(__file__).resolve().parent / "assets" / "brand"

REVIEW_TONES = {"a_examiner": "neutral", "en_revue": "neutral", "retenu": "sky", "en_attente": "neutral",
                "archive": "neutral"}

AUDIT_LABELS = {
    "candidate_ingested": "Dossier importé",
    "ingestion_failed": "Import refusé",
    "duplicate_rejected": "Doublon refusé",
    "import_rejected": "Import rejeté par RH",
    "review_status_changed": "Statut RH modifié",
    "analysis_validated": "Analyse validée",
    "analysis_rerun": "Analyse recalculée",
    "profile_reextracted": "Profil réextrait avec l'IA",
    "notes_saved": "Notes RH enregistrées",
    "ai_analysis_saved": "Analyse IA enregistrée",
    "candidate_deleted": "Dossier supprimé",
    "original_downloaded": "CV original téléchargé",
    "export_csv": "Export CSV",
    "export_excel": "Export Excel",
    "audit_exported": "Journal exporté",
    "backup_downloaded": "Sauvegarde téléchargée",
    "login": "Connexion",
    "logout": "Déconnexion",
    "login_failed": "Échec de connexion",
    "login_locked": "Connexion bloquée",
    "session_expired": "Session expirée",
    "admin_created": "Compte créé",
    "admin_deleted": "Compte supprimé",
    "admin_role_changed": "Rôle modifié",
    "password_changed": "Mot de passe modifié",
    "photos_extracted": "Photos extraites des CV",
    "interview_recorded": "Entretien enregistré",
    "interview_deleted": "Entretien supprimé",
    "interview_exported": "Rapport d'entretien téléchargé",
}

# Lucide icons (24px grid, stroke 1.5) used inside HTML fragments.
_ICON_PATHS = {
    "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    "file": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
            '<path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    "file-up": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
               '<path d="M12 12v6"/><path d="m15 15-3-3-3 3"/>',
    "database": '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
    "sparkles": '<path d="M9.94 14.06 8 20l-1.94-5.94L0 12l6.06-1.94L8 4l1.94 6.06L16 12Z" transform="translate(3 0) scale(.85)"/>'
                '<path d="M20 3v4"/><path d="M22 5h-4"/>',
    "user-check": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="m16 11 2 2 4-4"/>',
    "user": '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    "users": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/>'
             '<path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    "bot": '<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/>'
           '<path d="M15 13v2"/><path d="M9 13v2"/>',
    "shield": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 '
              '6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    "lock": '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    "quote": '<path d="M16 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2a1 1 0 0 0 1 1 '
             '6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z"/><path d="M5 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 '
             '1 1 0 0 0-1 1v2a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z"/>',
    "map-pin": '<path d="M20 10c0 4.99-5.54 10.19-7.4 11.8a1 1 0 0 1-1.2 0C9.54 20.19 4 14.99 4 10a8 8 0 0 1 16 0"/>'
               '<circle cx="12" cy="10" r="3"/>',
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/>'
             '<path d="M12 17h.01"/>',
    "trash": '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
    "log-in": '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><polyline points="10 17 15 12 10 7"/><line x1="15" x2="3" y1="12" y2="12"/>',
    "refresh": '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>'
               '<path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
    "grid": '<rect width="7" height="7" x="3" y="3" rx="1"/><rect width="7" height="7" x="14" y="3" rx="1"/>'
            '<rect width="7" height="7" x="14" y="14" rx="1"/><rect width="7" height="7" x="3" y="14" rx="1"/>',
    "clipboard": '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>'
                 '<path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>',
}


def _svg_img(svg, width, height, cls=""):
    # st.html sanitises inline <svg>, so vector glyphs are embedded as data-URI images.
    uri = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    return f'<img class="{cls}" src="{uri}" width="{width}" height="{height}" alt="" aria-hidden="true">'


@lru_cache(maxsize=None)
def icon(name, size=16, cls="", color="#586A80"):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">{_ICON_PATHS[name]}</svg>')
    return _svg_img(svg, size, size, f"so-ico {cls}".strip())


@lru_cache(maxsize=None)
def brand_uri(name):
    data = (ASSETS / f"{name}.svg").read_bytes()
    return "data:image/svg+xml;base64," + base64.b64encode(data).decode()


def brand_img(name, size=16, tile=False):
    img = f'<img src="{brand_uri(name)}" width="{size}" height="{size}" alt="" aria-hidden="true">'
    if not tile:
        return img
    return f'<span class="so-tile" style="width:{size + 4}px;height:{size + 4}px">{img}</span>'


def esc(value):
    return html.escape(str(value if value is not None else ""))


def ref(candidate_id):
    try:
        return f"SOT-{int(candidate_id):04d}"
    except (TypeError, ValueError):
        return "SOT-—"


def initials(name, fallback="?"):
    parts = [p for p in str(name or "").replace(".", " ").replace("_", " ").replace("-", " ").split() if p[:1].isalpha()]
    return ("".join(p[0] for p in parts[:2]).upper()) or fallback


def avatar(text, size="md"):
    return f'<span class="so-avatar {size}">{esc(text)}</span>'


def candidate_avatar(row, size="md"):
    """Candidate portrait extracted from the CV, or the initials when the CV has none."""
    photo = row.get("photo") or ""
    if isinstance(photo, str) and re.fullmatch(r"data:image/jpeg;base64,[A-Za-z0-9+/=]{100,200000}", photo):
        return f'<img class="so-photo {size}" src="{photo}" alt="Photo du CV">'
    return avatar(initials(row.get("name"), "?"), size)


def tag(text, tone="neutral"):
    return f'<span class="so-tag {tone}">{esc(text)}</span>'


def review_tag(review, labels):
    return tag(labels.get(review, review or "—"), REVIEW_TONES.get(review, "neutral"))


def label(text, cls=""):
    return f'<span class="so-label {cls}">{esc(text)}</span>'


def meter(value, segments=10):
    value = max(0, min(100, int(value or 0)))
    on = round(value / 100 * segments)
    cells = "".join(f'<i class="{"on" if i < on else ""}"></i>' for i in range(segments))
    return f'<span class="so-meter" role="img" aria-label="{value} sur 100">{cells}</span>'


def level(n):
    if not n:
        return '<span class="so-level-none" aria-label="Non repéré">—</span>'
    cells = "".join(f'<i class="{"on" if i <= n else ""}"></i>' for i in (1, 2, 3))
    return f'<span class="so-level" role="img" aria-label="Niveau {n} sur 3">{cells}</span>'


def sparkline(values, width=84, height=28):
    values = list(values) or [0]
    if len(values) == 1:
        values = values * 2
    top, bottom = max(values), min(values)
    span = (top - bottom) or 1
    step = width / (len(values) - 1)
    points = [(round(i * step, 1), round(height - 3 - (v - bottom) / span * (height - 6), 1)) for i, v in enumerate(values)]
    path = " ".join(f"{x},{y}" for x, y in points)
    lx, ly = points[-1]
    return _svg_img(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
                    f'<polyline points="{path}" fill="none" stroke="#0284C7" stroke-width="1.5" stroke-linejoin="round"/>'
                    f'<circle cx="{lx}" cy="{ly}" r="2.4" fill="#0284C7"/></svg>', width, height, "so-spark")


def card_head(title, aside=""):
    return f'<div class="so-card-head">{label(title)}<span class="so-card-aside">{aside}</span></div>'


def page_header(title, subtitle=None, eyebrow=None, crumbs=None):
    parts = ['<div class="so-header">']
    if eyebrow or crumbs:
        parts.append(label(eyebrow or " › ".join(crumbs), "so-eyebrow"))
    parts.append(f'<h1 class="so-title">{esc(title)}</h1>')
    if subtitle:
        parts.append(f'<div class="so-subtitle">{esc(subtitle)}</div>')
    parts.append("</div>")
    st.html("".join(parts))


def empty_state(icon_name, title, body=""):
    glyph = icon(icon_name, 20) if icon_name in _ICON_PATHS else icon("file", 20)
    st.html(f'<div class="so-empty"><div class="so-empty-ico">{glyph}</div><h3>{esc(title)}</h3>'
            f'{f"<p>{esc(body)}</p>" if body else ""}</div>')


def human_size(n):
    n = n or 0
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} Mo"
    return f"{max(1, round(n / 1024))} Ko" if n else "0 Ko"


def score_badge(score):
    if score is None:
        return ":gray-badge[Score —]"
    return f":blue-badge[Score {int(score)}/100]"


def confidence_badge(confidence):
    if confidence is None:
        return ":gray-badge[Confiance —]"
    if confidence >= 0.6:
        return f":gray-badge[Confiance d'extraction {round(confidence * 100)} %]"
    return f":red-badge[Extraction à vérifier · {round(confidence * 100)} %]"


def review_badge(review, labels):
    return f":{'blue' if review == 'retenu' else 'gray'}-badge[{labels.get(review, review or '—')}]"


def field_dot(value):
    color = "#0284C7" if value >= 0.8 else "#8A97A9" if value >= 0.6 else "#DC2626" if value > 0 else "#D4DBE5"
    text = "Non détecté" if value == 0 else f"Confiance d'extraction {round(value * 100)} %"
    return f'<span class="so-fdot" style="background:{color}" title="{esc(text)}"></span>'


def _nav_icon_rules():
    # Nav order is fixed in app.main: dashboard, SothemIA, CVthèque, import, settings.
    names = ["nav-dashboard", "sothemia-logo", "nav-cvtheque", "nav-import", "nav-settings"]
    return "\n".join(
        f'[data-testid="stTopNav"] .rc-overflow-item:nth-child({i}) a::before {{ background-image: url("{brand_uri(n)}"); }}'
        for i, n in enumerate(names, start=1)
    )


def inject_css():
    st.html("<style>" + _CSS.replace("/*NAV_ICONS*/", _nav_icon_rules())
            .replace("APP_LOGO_URI", brand_uri("app-logo")) + "</style>")


_CSS = r"""
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap');
:root {
  --navy:#0F294A; --navy-soft:#1D3C63; --sky:#0284C7; --sky-soft:#EAF5FC; --crimson:#DC2626;
  --canvas:#F7F9FB; --surface:#F1F4F8; --line:#E3E8EF; --line-strong:#D4DBE5; --muted:#586A80; --faint:#8A97A9;
  --mono:'IBM Plex Mono', ui-monospace, monospace; --sans:'Plus Jakarta Sans', ui-sans-serif, system-ui, sans-serif;
  --pop:0 12px 32px -16px rgba(15,41,74,.35);
}
html, body, [data-testid="stApp"] { font-family: var(--sans); }
[data-testid="stAppViewContainer"] { background: var(--canvas); min-width: 1024px; }
.block-container, [data-testid="stMainBlockContainer"] { max-width: 1440px; padding: 76px 40px 48px; }
[data-testid="stMarkdownContainer"] strong { color: var(--navy); font-weight: 600; }
::selection { background: #CFE8F7; }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation: none !important; transition: none !important; } }
@keyframes so-rise { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }
@keyframes so-shimmer { from { background-position: 100% 0; } to { background-position: -100% 0; } }
@keyframes so-spin { to { transform: rotate(360deg); } }

/* ---------------------------------------------------------------- top bar */
header[data-testid="stHeader"] { background: var(--navy); height: 48px; min-height: 48px; border: 0; z-index: 999990; }
header[data-testid="stHeader"]::before {
  content: ""; position: absolute; left: 16px; top: 10px; width: 28px; height: 28px; border-radius: 7px;
  background: #fff url("APP_LOGO_URI") center / 22px 22px no-repeat; z-index: 2;
}
header[data-testid="stHeader"]::after {
  content: "SothemIA"; position: absolute; left: 54px; top: 0; height: 48px; display: flex; align-items: center;
  color: #fff; font: 600 15px/1 var(--sans); letter-spacing: -.02em; pointer-events: none;
}
[data-testid="stToolbar"] { height: 48px; padding-left: 300px; background: transparent; }
[data-testid="stToolbar"]::before {
  content: "SOTHEMA · RH"; position: absolute; left: 150px; top: 0; height: 48px; display: flex; align-items: center;
  padding-left: 14px; border-left: 1px solid rgba(255,255,255,.15); margin-top: 0;
  font: 500 10.5px/16px var(--mono); letter-spacing: .08em; color: rgba(255,255,255,.5);
  clip-path: inset(16px 0 16px 0 round 0); clip-path: none;
}
@media (max-width: 1279px) { [data-testid="stToolbar"]::before { display: none; } [data-testid="stToolbar"] { padding-left: 150px; } }
[data-testid="stToolbarActions"], [data-testid="stAppDeployButton"], [data-testid="stMainMenu"],
[data-testid="stStatusWidget"], [data-testid="stDecoration"] { display: none !important; }
[data-testid="stTopNav"] { height: 48px; flex-wrap: nowrap; flex: 0 1 auto !important; justify-content: flex-start !important; }
[data-testid="stTopNav"] .rc-overflow-item { flex: none !important; }
[data-testid="stTopNavLink"] {
  height: 48px; padding: 0 12px; border-radius: 0; background: transparent !important; position: relative;
  display: flex; align-items: center; gap: 8px; color: rgba(255,255,255,.55);
}
[data-testid="stTopNavLink"] p { color: rgba(255,255,255,.55); font: 500 13px var(--sans); white-space: nowrap; }
[data-testid="stTopNavLink"]:hover p, [data-testid="stTopNavLink"][aria-current="page"] p { color: #fff; }
[data-testid="stTopNavLink"] > span:has([data-testid="stIconMaterial"]) { display: none; }
[data-testid="stTopNavLink"] > span { display: flex; align-items: center; height: 48px; flex: none; width: auto; max-width: none; }
[data-testid="stTopNavLink"] > span[label] { min-width: 0 !important; width: auto !important; flex-direction: row; }
[data-testid="stTopNavLink"] > span[label]::before, [data-testid="stTopNavLink"] > span[label]::after { display: none !important; }
[data-testid="stTopNavLink"] [data-testid="stMarkdownContainer"] { display: flex; align-items: center; width: auto; }
[data-testid="stTopNavLink"] p { margin: 0; line-height: 1; }
/* the navy bar always spans the full width, even when the chat history sidebar is open */
header[data-testid="stHeader"] { left: 0 !important; right: 0 !important; width: 100% !important; position: fixed; }
[data-testid="stSidebar"] { top: 48px !important; height: calc(100vh - 48px) !important; }
[data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"] { top: 56px !important; }
[data-testid="stTopNavLink"]::before {
  content: ""; width: 20px; height: 20px; flex: none; border-radius: 5px; background: #fff center / 16px 16px no-repeat;
  opacity: .8;
}
[data-testid="stTopNavLink"][aria-current="page"]::before, [data-testid="stTopNavLink"]:hover::before { opacity: 1; }
[data-testid="stTopNavLink"][aria-current="page"]::after {
  content: ""; position: absolute; left: 12px; right: 12px; bottom: 0; height: 2px; background: var(--sky);
}
/*NAV_ICONS*/

/* top-right cluster: global search, help and account menu */
.st-key-so-topbar {
  position: fixed; top: 0; right: 12px; height: 48px; z-index: 999991; width: clamp(280px, calc(100vw - 1090px), 520px);
  display: flex; flex-direction: row; align-items: center; justify-content: flex-end; gap: 6px; flex-wrap: nowrap;
}
.st-key-so-topbar > div { width: auto !important; }
.st-key-so-topsearch { flex: 1 1 auto; max-width: 420px; min-width: 200px; }
.st-key-so-topsearch [data-testid="stTextInputRootElement"] {
  height: 32px; border-radius: 6px; border: 1px solid rgba(255,255,255,.12) !important; background: rgba(255,255,255,.07);
}
.st-key-so-topsearch [data-testid="stTextInputRootElement"]:focus-within { background: #fff; border-color: #fff !important; }
.st-key-so-topsearch input { color: #fff; font-size: 13px; padding-left: 4px; padding-right: 56px; text-overflow: ellipsis; }
.st-key-so-topsearch input::placeholder { color: rgba(255,255,255,.45); }
.st-key-so-topsearch [data-testid="stTextInputRootElement"]:focus-within input { color: var(--navy); }
.st-key-so-topsearch [data-testid="stTextInputRootElement"]:focus-within input::placeholder { color: var(--faint); }
.st-key-so-topsearch [data-testid="stTextInputRootElement"] [data-testid="stIconMaterial"] { color: rgba(255,255,255,.6); }
.st-key-so-topsearch [data-testid="InputInstructions"] { display: none; }
.st-key-so-topsearch::after {
  content: "Ctrl K"; position: absolute; right: 8px; top: 50%; transform: translateY(-50%); pointer-events: none;
  font: 500 10px var(--mono); color: rgba(255,255,255,.55); border: 1px solid rgba(255,255,255,.2); border-radius: 4px;
  padding: 1px 5px;
}
.st-key-so-topsearch:focus-within::after { display: none; }
@media (max-width: 1279px) { .st-key-so-topsearch::after { display: none; } }
.st-key-so-help button, .st-key-so-account button {
  background: transparent !important; border: 0 !important; color: rgba(255,255,255,.7) !important; min-height: 32px;
  height: 32px; padding: 0 6px; box-shadow: none !important;
}
.st-key-so-help button:hover, .st-key-so-account button:hover { background: rgba(255,255,255,.1) !important; color: #fff !important; }
.st-key-so-account button p { font: 600 10.5px var(--sans); color: #fff; background: rgba(255,255,255,.15); border-radius: 999px;
  width: 24px; height: 24px; display: grid; place-items: center; }
[data-testid="stPopoverBody"] { border: 1px solid var(--line); border-radius: 8px; box-shadow: var(--pop); animation: so-rise 240ms cubic-bezier(.2,.7,.2,1) both; }
.so-menu-id { display: flex; gap: 12px; align-items: center; padding-bottom: 10px; border-bottom: 1px solid var(--line); }
.so-menu-id b { display: block; font-size: 12.5px; font-weight: 600; color: var(--navy); word-break: break-all; }
.so-menu-id span.r { font-size: 11.5px; color: var(--muted); }

/* ---------------------------------------------------------------- primitives */
.so-ico { flex: none; vertical-align: -3px; }
.so-tile { display: inline-grid; place-items: center; background: #fff; border-radius: 5px; flex: none; }
.so-label { font: 500 10.5px/1.4 var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--faint); }
.so-mono { font-family: var(--mono); font-size: 11px; color: var(--faint); }
.tnum, .so-tnum { font-variant-numeric: tabular-nums; }
.so-tag { display: inline-flex; align-items: center; height: 20px; padding: 0 6px; border-radius: 4px; border: 1px solid var(--line);
  background: var(--surface); color: var(--muted); font: 500 11px var(--sans); white-space: nowrap; }
.so-tag.sky { background: var(--sky-soft); color: var(--sky); border-color: #CFE7F6; }
.so-tag.navy { background: var(--navy); color: #fff; border-color: var(--navy); }
.so-tag.warn { background: #FDECEC; color: #B42318; border-color: #F7CFCF; }

/* interview report */
.st-key-card-iv-history button { justify-content: flex-start; }
.st-key-card-iv-history button p { font-size: 13px; color: var(--navy); }
.so-iv-summary { font-size: 14.5px; line-height: 1.7; color: var(--navy); margin: 4px 0 8px; }
.so-iv-theme { margin: 12px 0 16px; }
.so-iv-theme b { font-size: 13.5px; color: var(--navy); }
.so-iv-theme ul, .so-iv-list { margin: 6px 0 0; padding-left: 18px; }
.so-iv-theme li, .so-iv-list li { font-size: 13px; color: var(--muted); line-height: 1.6; }
.so-iv-theme blockquote { margin: 8px 0 0; border-left: 2px solid #BFDDF0; padding: 2px 0 2px 12px; font-size: 13px;
  color: var(--navy); font-style: italic; }
.so-iv-check { padding: 10px 0; border-bottom: 1px solid var(--line); }
.so-iv-check p { margin: 6px 0 0; font-size: 13px; color: var(--navy); line-height: 1.5; }
.so-iv-check .cv { display: block; margin-top: 4px; font-size: 12px; color: var(--faint); }
.so-iv-none { color: var(--faint); font-size: 13px; }
.so-turn { padding: 8px 12px; margin: 6px 0; border-radius: 10px; background: #fff; border: 1px solid var(--line); max-width: 86%; }
.so-turn.c { background: var(--sky-soft); border-color: #CFE7F6; margin-left: auto; }
.so-turn .who { font: 500 10.5px var(--mono); letter-spacing: .06em; text-transform: uppercase; color: var(--faint); }
.so-turn p { margin: 4px 0 0; font-size: 13.5px; line-height: 1.6; color: var(--navy); }
.so-avatar { display: inline-grid; place-items: center; flex: none; border-radius: 6px; border: 1px solid var(--line);
  background: var(--surface); color: var(--navy); font-weight: 600; letter-spacing: -.01em; }
.so-avatar.sm { width: 28px; height: 28px; font-size: 11px; }
.so-avatar.md { width: 40px; height: 40px; font-size: 12px; }
.so-avatar.lg { width: 52px; height: 52px; font-size: 15px; border-radius: 8px; }
.so-photo { flex: none; object-fit: cover; border-radius: 6px; border: 1px solid var(--line); background: var(--surface); }
.so-photo.sm { width: 36px; height: 45px; }
.so-photo.md { width: 40px; height: 50px; }
.so-photo.lg { width: 64px; height: 80px; border-radius: 8px; }
.so-meter { display: inline-flex; gap: 3px; vertical-align: middle; }
.so-meter i { width: 5px; height: 12px; border-radius: 1px; background: var(--surface); }
.so-meter i.on { background: var(--sky); }
.so-level { display: inline-flex; gap: 3px; vertical-align: middle; }
.so-level i { width: 10px; height: 10px; border-radius: 2px; border: 1px solid var(--line); background: #fff; }
.so-level i.on { background: var(--navy); border-color: var(--navy); }
.so-level-none { color: var(--line-strong); }
.so-fdot { display: inline-block; width: 6px; height: 6px; border-radius: 999px; margin-right: 6px; vertical-align: middle; }

.so-header { margin: 0 0 4px; }
.so-eyebrow { display: block; margin-bottom: 8px; }
.so-title { font: 600 26px/1.2 var(--sans); letter-spacing: -.03em; color: var(--navy); margin: 0; padding: 0; }
.so-subtitle { margin-top: 6px; font-size: 13px; color: var(--muted); }
h1, h2, h3 { font-family: var(--sans); color: var(--navy); letter-spacing: -.02em; }
[data-testid="stCaptionContainer"] { color: var(--muted); }

/* cards: containers whose key starts with "card" */
[class*="st-key-card"] { background: #fff; border: 1px solid var(--line) !important; border-radius: 8px; }
[class*="st-key-card"][class*="flush"] { padding: 0 !important; gap: 0; overflow: hidden; }
.so-card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; height: 44px;
  padding: 0 20px; border-bottom: 1px solid var(--line); }
.so-card-aside { font-size: 12.5px; color: var(--muted); }
[class*="st-key-card"] .so-card-head { margin: -1rem -1rem 4px; }
[class*="st-key-card"][class*="flush"] .so-card-head { margin: 0; }
[class*="st-key-card"] .stElementContainer:has(.so-card-head) { width: 100% !important; }
[class*="st-key-card"] h3 { font-size: 15px; font-weight: 600; margin: 0; padding: 0; }

/* clickable cards: an invisible full-size button stacked over the container */
[class*="st-key-click-"] { position: relative; transition: background-color .12s, border-color .12s; }
[class*="st-key-click-"] > .stElementContainer:has(.stButton) { position: absolute !important; inset: 0; z-index: 3; margin: 0; width: 100% !important; }
[class*="st-key-click-"] > .stElementContainer:has(.stButton) .stButton,
[class*="st-key-click-"] > .stElementContainer:has(.stButton) button { width: 100%; height: 100%; opacity: 0; cursor: pointer; }

/* buttons */
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-secondary"], [data-testid="stBaseButton-tertiary"],
[data-testid="stBaseButton-primaryFormSubmit"], [data-testid="stBaseButton-secondaryFormSubmit"] {
  min-height: 32px; border-radius: 6px; padding: 0 12px; font-weight: 600; font-size: 12.5px;
}
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] { background: var(--navy); border-color: var(--navy); }
[data-testid="stBaseButton-primary"]:hover, [data-testid="stBaseButton-primaryFormSubmit"]:hover { background: var(--navy-soft); border-color: var(--navy-soft); }
[data-testid="stBaseButton-secondary"], [data-testid="stBaseButton-secondaryFormSubmit"] { background: #fff; border-color: var(--line); color: var(--navy); }
[data-testid="stBaseButton-secondary"]:hover { border-color: var(--line-strong); color: var(--navy); background: #fff; }
[data-testid="stBaseButton-tertiary"] { color: var(--muted); }
[data-testid="stBaseButton-tertiary"]:hover { color: var(--navy); }
[data-testid="stButton"] p, [data-testid="stDownloadButton"] p, [data-testid="stFormSubmitButton"] p { font-size: 12.5px; font-weight: 600; }
[data-testid="stDownloadButton"] button { min-height: 32px; border-radius: 6px; font-weight: 600; }

/* inputs */
[data-testid="stTextInputRootElement"], [data-baseweb="select"] > div, [data-testid="stTextArea"] textarea {
  border-radius: 6px; border-color: var(--line-strong);
}
[data-testid="stWidgetLabel"] p { font-size: 12.5px; color: var(--muted); font-weight: 500; }
[data-testid="stSegmentedControl"] [data-testid="stBaseButton-segmented_control"],
[data-testid="stSegmentedControl"] [data-testid="stBaseButton-segmented_controlActive"] { min-height: 28px; font-size: 12px; }

/* ---------------------------------------------------------------- data tables (HTML) */
.so-thead, .so-tr { display: grid; align-items: center; gap: 12px; padding: 0 20px; }
.so-thead { height: 40px; border-bottom: 1px solid var(--line); background: #fff; }
.so-thead span { font: 500 10.5px var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--faint); }
.so-tr { min-height: 64px; border-bottom: 1px solid var(--line); font-size: 13px; color: var(--muted); background: #fff;
  border-left: 2px solid transparent; }
.so-tr .who { display: flex; gap: 12px; align-items: center; min-width: 0; }
.so-tr .who > div b { display: block; color: var(--navy); font-weight: 600; font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.so-tr .who > div > span { display: block; font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.so-tr .who > div { min-width: 0; }
.so-tr .r { text-align: right; }
.so-tr .date b { display: block; color: var(--navy); font-weight: 500; font-size: 13px; }
.so-tr.sel { background: var(--sky-soft); border-left-color: var(--sky); }
[class*="st-key-click-row"]:hover .so-tr:not(.sel) { background: var(--canvas); }
[class*="st-key-card"] [class*="st-key-click-row"] { gap: 0; }
.so-tfoot { padding: 12px 20px; font-size: 12.5px; color: var(--faint); }

/* ---------------------------------------------------------------- dashboard */
.so-kpis { display: grid; grid-template-columns: repeat(4, 1fr); background: #fff; border: 1px solid var(--line); border-radius: 8px; }
.so-kpi { padding: 18px 20px; border-left: 1px solid var(--line); display: flex; flex-direction: column; gap: 6px; }
.so-kpi:first-child { border-left: 0; }
.so-kpi .t { font-size: 13px; color: var(--muted); }
.so-kpi .row { display: flex; align-items: flex-end; justify-content: space-between; gap: 12px; }
.so-kpi .v { font: 600 28px/1.1 var(--sans); letter-spacing: -.03em; color: var(--navy); font-variant-numeric: tabular-nums; }
.so-kpi .d { font-size: 12.5px; color: var(--faint); margin-top: 4px; }
.so-pipe-col .h { display: flex; justify-content: space-between; align-items: baseline; font-size: 13px; color: var(--navy); }
.so-pipe-col .h b { font-variant-numeric: tabular-nums; font-weight: 600; }
.so-pipe-col .bar { height: 6px; border-radius: 2px; margin: 10px 0 12px; background: var(--surface); }
.so-pipe-col .bar.on { background: var(--navy); }
.so-pipe-col .bar.sky { background: var(--sky); }
.so-mini { background: #fff; border: 1px solid var(--line); border-radius: 6px; padding: 10px 12px; }
.so-mini .top { display: flex; justify-content: space-between; align-items: center; }
.so-mini b { display: block; margin-top: 8px; font-size: 12.5px; font-weight: 600; color: var(--navy); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.so-mini span.f { display: block; font-size: 11.5px; color: var(--faint); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
[class*="st-key-click-mini"]:hover .so-mini { border-color: var(--line-strong); }
.so-pipe-empty { border: 1px dashed var(--line-strong); border-radius: 6px; min-height: 92px; display: grid; place-items: center;
  font-size: 12px; color: var(--faint); background: var(--canvas); }
[class*="st-key-pipe-lane"] { border: 1px dashed var(--line-strong); border-radius: 6px; padding: 6px; background: var(--canvas); gap: 6px; min-height: 104px; }
.so-pipe-foot { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; border-top: 1px solid var(--line); padding-top: 16px; margin-top: 8px; }
.so-pipe-foot .t { font-size: 12.5px; color: var(--muted); }
.so-pipe-foot .v { font-size: 15px; font-weight: 600; color: var(--navy); margin-top: 4px; font-variant-numeric: tabular-nums; }
.so-act { display: grid; grid-template-columns: 32px 1fr auto; gap: 12px; padding: 10px 0; align-items: start; }
.so-act .i { width: 32px; height: 32px; border-radius: 6px; border: 1px solid var(--line); display: grid; place-items: center; color: var(--muted); }
.so-act b { display: block; font-size: 13px; font-weight: 500; color: var(--navy); }
.so-act span.s { display: block; font-size: 12px; color: var(--faint); margin-top: 2px; }
.so-act .when { font: 400 10.5px/1.4 var(--mono); color: var(--faint); text-align: right; white-space: pre-line; }
.so-cov { display: grid; grid-template-columns: 1fr 112px 64px; align-items: center; gap: 12px; padding: 7px 0; font-size: 13px; color: var(--muted); }
.so-cov .segs { display: flex; gap: 4px; }
.so-cov .segs i { flex: 1; height: 5px; border-radius: 3px; background: var(--surface); }
.so-cov .segs i.on { background: var(--navy); }
.so-cov .lv { text-align: right; color: var(--navy); }
.so-cov .lv.off { color: var(--faint); }

/* ---------------------------------------------------------------- CVthèque panel */
.st-key-so-panel { background: #fff; border-left: 1px solid var(--line); margin: -76px -40px -48px 0; padding: 64px 20px 32px;
  min-height: 100vh; gap: 0; }
.so-pn-ref { display: flex; justify-content: space-between; align-items: center; height: 44px; margin: 0 -20px; padding: 0 20px; border-bottom: 1px solid var(--line); }
.so-pn-id { display: flex; gap: 14px; align-items: flex-start; padding: 20px 0; }
.so-pn-id h2 { font-size: 18px; font-weight: 600; margin: 0; padding: 0; letter-spacing: -.02em; }
.so-pn-id .role { font-size: 13px; color: var(--muted); margin: 2px 0 8px; }
.so-pn-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 16px; padding-bottom: 20px; border-bottom: 1px solid var(--line); margin: 0 -20px; padding-left: 20px; padding-right: 20px; }
.so-pn-grid div b { display: block; font-size: 13px; font-weight: 500; color: var(--navy); margin-top: 3px; word-break: break-word; }
.so-pn-sec { padding: 20px 0; border-bottom: 1px solid var(--line); margin: 0 -20px; padding-left: 20px; padding-right: 20px; }
.so-pn-sec .row { display: flex; justify-content: space-between; align-items: center; font-size: 13px; color: var(--navy); padding: 5px 0; }
.so-pn-sec .row.off { color: var(--faint); }
.so-quote { border-left: 2px solid #BFDDF0; padding: 2px 0 2px 14px; margin: 12px 0; }
.so-quote b { display: block; font-size: 12.5px; font-weight: 600; color: var(--navy); }
.so-quote p { display: flex; gap: 6px; font-size: 12.5px; color: var(--muted); margin: 4px 0 0; line-height: 1.55; }
.so-quote p .so-ico { color: var(--faint); margin-top: 2px; }

/* ---------------------------------------------------------------- import */
.st-key-card-drop { border: 1px dashed var(--line-strong) !important; text-align: center; }
.so-drop-ico { width: 56px; height: 56px; border-radius: 12px; border: 1px solid var(--line); background: #fff; display: grid; place-items: center; margin: 24px auto 16px; }
.so-drop h3 { font-size: 17px !important; font-weight: 600; margin: 0; padding: 0; }
.so-drop p { font-size: 13px; color: var(--muted); margin: 6px 0 0; }
.st-key-card-drop [data-testid="stFileUploaderDropzone"] { border: 0; background: transparent; justify-content: center; padding: 8px 0 24px; }
.st-key-card-drop [data-testid="stFileUploaderDropzoneInstructions"] { display: none; }
.st-key-card-drop [data-testid="stFileUploaderDropzone"] button { background: var(--navy); color: #fff; border-color: var(--navy); }
.st-key-card-drop [data-testid="stFileUploaderDropzone"]:hover button { background: var(--navy-soft); }
.st-key-card-drop:has([data-testid="stFileUploaderDropzone"]:hover) { border-color: var(--sky) !important; background: var(--sky-soft); }
.so-q { display: grid; grid-template-columns: 40px 1fr; gap: 16px; align-items: center; }
.so-q .fi { width: 40px; height: 40px; border-radius: 6px; border: 1px solid var(--line); display: grid; place-items: center; color: var(--muted); }
.so-q .nm { font-size: 14px; font-weight: 600; color: var(--navy); }
.so-q .nm small { font: 400 10.5px var(--mono); color: var(--faint); margin-left: 6px; }
.so-steps { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin-top: 8px; max-width: 500px; }
.so-steps div i { display: block; height: 3px; border-radius: 2px; background: var(--surface); }
.so-steps div.on i { background: var(--sky); }
.so-steps div span { display: block; font-size: 11.5px; color: var(--muted); margin-top: 6px; }
.so-q .msg { font-size: 12px; color: var(--muted); margin-top: 6px; }
.so-q .msg.bad { color: var(--crimson); }
.so-setrow { display: flex; justify-content: space-between; gap: 16px; align-items: center; }
.so-setrow > div > b { display: block; font-size: 13.5px; font-weight: 600; color: var(--navy); }
.so-setrow > div > span { display: block; font-size: 12.5px; color: var(--muted); margin-top: 2px; }
.so-lock { display: inline-flex; gap: 6px; align-items: center; font: 500 11px var(--sans); color: var(--muted); white-space: nowrap; flex: none; }
.st-key-card-import-settings hr { margin: 6px 0; }
.st-key-card-drop [data-testid="stFileUploaderDropzone"] button { font-size: 0; }
.st-key-card-drop [data-testid="stFileUploaderDropzone"] button * { display: none; }
.st-key-card-drop [data-testid="stFileUploaderDropzone"] button::after { content: "Parcourir les fichiers"; font: 600 12.5px var(--sans); }

/* ---------------------------------------------------------------- settings */
[class*="st-key-click-set-"] { border-radius: 8px; border: 1px solid transparent; padding: 10px 12px; }
[class*="st-key-click-set-"]:hover { background: rgba(255,255,255,.6); }
[class*="st-key-click-set-"].so-active, .st-key-so-setnav-active { background: #fff; border-color: var(--line); }
.so-setnav { display: grid; grid-template-columns: 20px 1fr; gap: 12px; align-items: start; }
.so-setnav .so-ico { color: var(--muted); margin-top: 2px; }
.so-setnav b { display: block; font-size: 14px; font-weight: 500; color: var(--navy); }
.so-setnav span { display: block; font-size: 12.5px; color: var(--faint); margin-top: 1px; }
.so-setnav.on .so-ico { color: var(--sky); }
.so-sec-title { display: flex; gap: 10px; align-items: center; font-size: 18px; font-weight: 600; color: var(--navy); letter-spacing: -.02em; }

/* ---------------------------------------------------------------- empty / login */
.so-empty { display: flex; flex-direction: column; align-items: center; text-align: center; padding: 36px 24px 8px; }
.so-empty-ico { width: 44px; height: 44px; border-radius: 999px; display: grid; place-items: center; background: var(--surface); color: var(--muted); margin-bottom: 12px; }
.so-empty h3 { font-size: 15px; font-weight: 600; color: var(--navy); margin: 0; padding: 0; }
.so-empty p { margin: 4px 0 0; max-width: 28rem; font-size: 13px; line-height: 1.55; color: var(--muted); }
.so-login-brand { text-align: center; margin: 4px 0 18px; }
.so-login-brand .so-title { font-size: 22px; margin-top: 12px; }
.so-kv { display: grid; grid-template-columns: 130px minmax(0, 1fr); gap: 6px 12px; font-size: 13px; }
.so-kv dt { color: var(--muted); }
.so-kv dd { margin: 0; color: var(--navy); word-break: break-word; }
.so-kv .missing { color: var(--faint); font-style: italic; }

/* ---------------------------------------------------------------- chat */
[data-testid="stSidebar"] { background: rgba(241,244,248,.7); border-right: 1px solid var(--line); min-width: 264px !important; max-width: 264px !important; }
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] { height: auto; min-height: 36px; padding: 8px 12px 0; }
[data-testid="stSidebarUserContent"] { padding: 4px 12px 24px; }
.st-key-hist-new button { background: #fff; border: 1px solid var(--line); border-radius: 12px; min-height: 42px; justify-content: flex-start; padding: 0 14px; }
.st-key-hist-new button p { font-size: 14px; font-weight: 600; color: var(--navy); white-space: nowrap; }
.st-key-hist-new button > div { justify-content: flex-start; }
.st-key-hist-q [data-testid="stTextInputRootElement"] { background: transparent; border-color: transparent !important; }
.so-hist-group { font-size: 12px; color: var(--faint); margin: 14px 2px 2px; }
[class*="st-key-hist-item-"] { position: relative; border-radius: 8px; border: 1px solid transparent; }
[class*="st-key-hist-item-"] button[kind="tertiary"] { width: 100%; justify-content: flex-start; padding: 8px 12px; min-height: 36px; }
[class*="st-key-hist-item-"] button[kind="tertiary"] p { font-size: 13.5px; font-weight: 500; color: var(--navy); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
[class*="st-key-hist-item-"].so-on, [class*="st-key-hist-item-"]:has(.so-hist-on) { background: #fff; border-color: var(--line); }
[class*="st-key-hist-del-"] { position: absolute !important; right: 4px; top: 4px; width: auto !important; opacity: 0; transition: opacity .12s; z-index: 4; }
[class*="st-key-hist-item-"]:hover [class*="st-key-hist-del-"] { opacity: 1; }
[class*="st-key-hist-del-"] button { min-height: 28px; height: 28px; padding: 0 6px; }
.st-key-chat-head { border-bottom: 0; }
.so-chat-title { font-size: 15px; font-weight: 600; color: var(--navy); }
.so-welcome { text-align: center; margin: 14vh auto 24px; }
.so-welcome .tile { width: 56px; height: 56px; border-radius: 18px; background: #fff; border: 1px solid var(--line);
  display: grid; place-items: center; margin: 0 auto 22px; box-shadow: 0 6px 18px -12px rgba(15,41,74,.35); }
.so-welcome h1 { font: 600 30px/1.2 var(--sans); letter-spacing: -.035em; color: var(--navy); margin: 0; padding: 0; }
.st-key-chat-col { max-width: 760px; margin: 0 auto; width: 100%; }
[data-testid="stChatInput"] { border-radius: 24px !important; border: 1px solid var(--line-strong) !important; background: #fff !important;
  box-shadow: 0 10px 30px -18px rgba(15,41,74,.35); }
[data-testid="stChatInput"] textarea { font-size: 15px; }
[data-testid="stBottom"] > div { background: linear-gradient(to top, #fff 70%, rgba(255,255,255,0)); }
[data-testid="stBottomBlockContainer"] { max-width: 760px; padding-bottom: 20px; }
.st-key-chat-pills [data-testid="stButton"] button { border-radius: 999px; border: 1px solid var(--line); background: #fff; min-height: 36px; padding: 0 14px; }
.st-key-chat-pills [data-testid="stButton"] button p { font-weight: 500; font-size: 13.5px; color: var(--muted); }
.st-key-chat-pills [data-testid="stButton"] button:hover p { color: var(--navy); }
[data-testid="stChatMessage"] { background: transparent; padding: 6px 0; gap: 14px; animation: so-rise 240ms cubic-bezier(.2,.7,.2,1) both; }
[data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] p, [data-testid="stChatMessage"] li { font-size: 15px; line-height: 1.7; color: var(--navy); }
[data-testid="stChatMessage"] button [data-testid="stMarkdownContainer"] p { font-size: 12.5px; line-height: 1.4; color: inherit; }
[data-testid="stChatMessage"] [class*="st-key-followups"] button [data-testid="stMarkdownContainer"] p { font-size: 13px; color: var(--muted); }
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) { flex-direction: row-reverse; }
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) [data-testid="stChatMessageAvatarUser"] { display: none; }
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) [data-testid="stChatMessageContent"] {
  flex: 0 1 auto; max-width: 78%; background: var(--surface); border-radius: 20px 20px 6px 20px; padding: 8px 18px; margin-left: auto;
}
[data-testid="stChatMessageAvatarCustom"] img, [data-testid="stChatMessage"] img[alt="assistant avatar"] { border-radius: 999px; }
[data-testid="stChatMessageAvatarCustom"] { width: 32px; height: 32px; border-radius: 999px; background: #fff; border: 1px solid var(--line); padding: 4px; }
.so-thinking { display: flex; align-items: center; gap: 14px; }
.so-thinking .ring { width: 32px; height: 32px; border-radius: 999px; position: relative; display: grid; place-items: center; background: #fff; border: 1px solid var(--line); }
.so-thinking .ring::after { content: ""; position: absolute; inset: -3px; border-radius: 999px; border: 2px solid transparent; border-top-color: var(--sky); animation: so-spin 1s linear infinite; }
.so-thinking .txt { font-size: 15px; background: linear-gradient(90deg,#8A97A9 0%,#8A97A9 35%,#0F294A 50%,#8A97A9 65%,#8A97A9 100%);
  background-size: 200% 100%; -webkit-background-clip: text; background-clip: text; color: transparent; animation: so-shimmer 1.8s linear infinite; }
[class*="st-key-msg-actions-"] { gap: 2px; opacity: 0; transition: opacity .12s; }
[data-testid="stChatMessage"]:hover [class*="st-key-msg-actions-"], .st-key-msg-actions-last { opacity: 1; }
[class*="st-key-msg-actions-"] button { min-height: 28px; height: 28px; padding: 0 6px; color: var(--faint); }
[class*="st-key-followups"] button { border-radius: 999px; border: 1px solid var(--line); background: #fff; min-height: 32px; }
[class*="st-key-followups"] button p { font-weight: 500; color: var(--muted); font-size: 13px; }

/* chat result cards */
.so-art { border: 1px solid var(--line); border-radius: 16px; background: #fff; overflow: hidden; margin: 6px 0 4px; }
.so-art-head { display: flex; gap: 12px; align-items: center; padding: 14px 18px; border-bottom: 1px solid var(--line); }
.so-art-head .ti { width: 32px; height: 32px; border-radius: 8px; background: var(--sky-soft); color: var(--sky); display: grid; place-items: center; }
.so-art-head b { display: block; font-size: 14px; font-weight: 600; color: var(--navy); }
.so-art-head span { display: block; font-size: 12.5px; color: var(--faint); }
.so-art-body { padding: 18px 22px; }
.so-dos { display: grid; grid-template-columns: 52px 1fr auto; gap: 16px; align-items: start; padding-bottom: 18px; }
.so-dos h4 { display: flex; gap: 10px; align-items: center; font-size: 17px; font-weight: 600; margin: 0; padding: 0; color: var(--navy); }
.so-dos .role { font-size: 13.5px; color: var(--muted); margin: 4px 0 8px; }
.so-dos .fit { text-align: right; }
.so-dos .fit .n { font-size: 20px; font-weight: 600; color: var(--navy); font-variant-numeric: tabular-nums; margin-left: 8px; }
.so-dos .fit small { font-size: 12px; color: var(--faint); }
.so-crit { display: grid; grid-template-columns: 1fr 240px; gap: 24px; }
.so-crit .c { display: grid; grid-template-columns: 150px 1fr; gap: 12px; margin-top: 14px; }
.so-crit .c b { font-size: 13.5px; font-weight: 600; color: var(--navy); }
.so-crit .c p { display: flex; gap: 6px; margin: 0; border-left: 2px solid #BFDDF0; padding-left: 14px; font-size: 13.5px; color: var(--muted); line-height: 1.6; }
.so-verify { border: 1px dashed var(--line-strong); border-radius: 8px; padding: 14px 16px; align-self: start; }
.so-verify ul { margin: 10px 0 0; padding-left: 16px; }
.so-verify li { font-size: 13px !important; color: var(--muted) !important; line-height: 1.6 !important; }
.so-mx { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.so-mx th { font: 500 10px var(--mono); letter-spacing: .06em; text-transform: uppercase; color: var(--faint); text-align: center; padding: 8px 6px; border-bottom: 1px solid var(--line); }
.so-mx th:first-child, .so-mx td:first-child { text-align: left; }
.so-mx td { padding: 10px 6px; border-bottom: 1px solid var(--line); text-align: center; color: var(--navy); }
.so-mx tr.cov td { font-size: 12px; color: var(--muted); }
.so-mx-kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 16px; }
.so-mx-kpis div { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; }
.so-mx-kpis b { display: block; font-size: 20px; font-weight: 600; color: var(--navy); font-variant-numeric: tabular-nums; }
.so-mx-kpis span { font-size: 12px; color: var(--muted); }
.so-attn { margin: 14px 0 0; padding-left: 18px; }
.so-attn li { font-size: 13px !important; color: var(--muted) !important; line-height: 1.6 !important; }
"""
