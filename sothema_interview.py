"""Interview page: record (with consent), transcribe, attribute speakers and produce an HR report."""
from datetime import datetime

import streamlit as st

import ats_store as store
import sothema_views as views
from sothema_ui import card_head, esc, label, ref, tag
from utils import ats_tools, interview as iv
from utils.hr_agent import SothemaHRAgent

LANGUAGES = {"Auto": None, "FR": "fr", "EN": "en"}
STATUS_TONE = {"confirme": "sky", "nouveau": "neutral", "contradiction": "warn"}
MAX_AUDIO_MB = 200


def _interviews(row):
    return list(reversed(views.parse_json(row["local_analysis_json"]).get("interviews") or []))


def render_interview_page(app):
    raw_id = st.query_params.get("id", "")
    row = store.get_candidate(int(raw_id)) if raw_id.isdigit() else None
    if not row:
        views.page_header("Entretien", crumbs=["CVthèque", "Entretien"])
        views.empty_state("user", "Choisissez un candidat",
                          "Ouvrez une fiche dans la CVthèque puis cliquez sur « Entretien ».")
        if st.button("Aller à la CVthèque", key="iv_to_cv"):
            views.goto("cvtheque")
        return
    cid = row["id"]
    candidate = next((r for r in views.fetch_candidates() if r["id"] == cid), None) or \
        {"id": cid, "name": row["full_name"], "photo": "", "target_role": row["target_role"] or ""}
    name = candidate.get("name") or "Nom non détecté"
    role = views.role_line(candidate) if "sector" in candidate else candidate["target_role"]

    actions = views.header_with_actions(f"Entretien · {name}", f"{ref(cid)} · {role}", crumbs=["CVthèque", ref(cid)])
    with actions:
        if st.button("Préparer un guide", icon=":material/menu_book:", key="iv_guide"):
            views.ask_sothemia(f"Prépare un guide d'entretien structuré pour le candidat #{cid} ({role}), avec "
                               "séquences, signaux attendus et questions numérotées.")
        if st.button("Retour à la fiche", icon=":material/arrow_back:", key="iv_back"):
            views.goto("cvtheque", id=cid)

    agent = SothemaHRAgent()
    interviews = _interviews(row)
    left, right = st.columns([7, 5], gap="medium")
    with left:
        _recorder(agent, row, candidate, role)
    with right:
        _history(interviews)
    selected = st.session_state.get(f"iv_selected_{cid}") or (interviews[0]["id"] if interviews else None)
    current = next((i for i in interviews if i["id"] == selected), None)
    if current:
        _report(cid, name, current)


# --------------------------------------------------------------------------- recording

def _recorder(agent, row, candidate, role):
    cid = row["id"]
    with st.container(border=True, key="card-iv-record"):
        st.html(card_head("Enregistrer l'entretien",
                          f'<span class="so-mono">{len(_interviews(row))} enregistré(s)</span>'))
        if not agent.is_configured:
            st.warning("L'analyse d'entretien utilise Groq (transcription Whisper et rapport) : définissez "
                       "GROQ_API_KEY sur le serveur.", icon=":material/key:")
        consent = st.checkbox("Le candidat a été informé de l'enregistrement et de son analyse par IA, et l'a accepté.",
                              key=f"iv_consent_{cid}")
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption("Langue de l'entretien")
            st.segmented_control("Langue", list(LANGUAGES), key=f"iv_lang_{cid}", default="Auto",
                                 label_visibility="collapsed")
        disabled = not (consent and agent.is_configured)
        record_tab, file_tab = st.tabs(["Enregistrer ici", "Importer un fichier audio"])
        with record_tab:
            recorded = st.audio_input("Cliquez sur le micro pour démarrer, puis sur stop à la fin de l'entretien",
                                      key=f"iv_audio_{cid}", disabled=disabled)
        with file_tab:
            uploaded = st.file_uploader("Enregistrement (téléphone, dictaphone, visio)", type=iv.AUDIO_TYPES,
                                        key=f"iv_file_{cid}", disabled=disabled, max_upload_size=MAX_AUDIO_MB)
        audio = uploaded or recorded
        st.caption("L'audio est transcrit puis supprimé : seuls la transcription et le rapport sont conservés. "
                   "Le rapport est une aide à la relecture, jamais une décision.")
        if st.button("Analyser l'entretien", icon=":material/auto_awesome:", type="primary", key=f"iv_run_{cid}",
                      disabled=disabled or audio is None, width="stretch"):
            _analyse(agent, row, role, audio, LANGUAGES.get(st.session_state.get(f"iv_lang_{cid}")))


def _analyse(agent, row, role, audio, language):
    cid = row["id"]
    with st.status("Analyse de l'entretien…", expanded=True) as status:
        try:
            transcript = iv.transcribe(agent, audio.getvalue(), audio.name or "entretien.wav", language,
                                       progress=status.write)
            status.write("Identification des intervenants et rédaction du rapport…")
            cv = ats_tools.get_candidate_cv_text(cid, max_chars=6000) or {}
            report = iv.generate_report(agent, transcript["segments"], cv.get("text", ""), role)
        except iv.InterviewError as exc:
            status.update(label=str(exc), state="error")
            return
        interview_id = store.add_interview(cid, {"duration": transcript["duration"], "language": transcript["language"],
                                                 "report": report}, views.actor())
        status.update(label="Rapport prêt", state="complete", expanded=False)
    st.session_state[f"iv_selected_{cid}"] = interview_id
    views._fetch.clear()
    st.rerun()


def _history(interviews):
    with st.container(border=True, key="card-iv-history"):
        st.html(card_head("Entretiens précédents"))
        if not interviews:
            st.caption("Aucun entretien enregistré pour ce candidat.")
            return
        for item in interviews:
            when = views.fmt_dt(item.get("created_at"))
            text = f"{when} · {iv.clock(item.get('duration') or 0)} · {(item.get('actor') or '').split('@')[0]}"
            cid_key = st.query_params.get("id", "")
            if st.button(text, icon=":material/description:", type="tertiary", key=f"iv_pick_{item['id']}",
                         width="stretch"):
                st.session_state[f"iv_selected_{cid_key}"] = item["id"]
                st.rerun()


# --------------------------------------------------------------------------- report

def _report(cid, name, item):
    report = item.get("report") or {}
    feedback = report.get("feedback") or {}
    with st.container(border=True, key="card-iv-report"):
        aside = (f'<span class="so-mono">{esc(views.fmt_dt(item.get("created_at")))} · '
                 f'{esc(iv.clock(item.get("duration") or 0))}</span>')
        st.html(card_head("Rapport d'entretien", aside))
        st.html(f'<p class="so-iv-summary">{esc(report.get("summary") or "Aucune synthèse.")}</p>')
        left, right = st.columns([7, 5], gap="large")
        with left:
            blocks = []
            for theme in report.get("themes") or []:
                points = "".join(f"<li>{esc(p)}</li>" for p in theme["points"])
                quote = f'<blockquote>« {esc(theme["quote"])} »</blockquote>' if theme.get("quote") else ""
                blocks.append(f'<div class="so-iv-theme"><b>{esc(theme["title"])}</b><ul>{points}</ul>{quote}</div>')
            st.html(label("Ce que le candidat a dit") + ("".join(blocks) or "<p>—</p>"))
        with right:
            checks = []
            for check in report.get("cv_check") or []:
                cv_quote = f'<span class="cv">CV : « {esc(check["cv_quote"])} »</span>' if check.get("cv_quote") else ""
                checks.append(f'<div class="so-iv-check">{tag(iv.CV_STATUSES[check["status"]], STATUS_TONE[check["status"]])}'
                              f'<p>{esc(check["claim"])}</p>{cv_quote}</div>')
            verify = "".join(f"<li>{esc(p)}</li>" for p in report.get("to_verify") or [])
            st.html(label("Confronté au CV") + ("".join(checks) or "<p>—</p>")
                    + (f'<div class="so-verify" style="margin-top:16px">{label("À vérifier")}<ul>{verify}</ul></div>'
                       if verify else ""))

    with st.container(border=True, key="card-iv-feedback"):
        st.html(card_head("Retour"))
        columns = st.columns(3, gap="medium")
        for column, (title, values) in zip(columns, (("Points forts", feedback.get("strengths") or []),
                                                     ("À approfondir", feedback.get("to_explore") or []),
                                                     ("Communication", [feedback.get("communication")] if feedback.get("communication") else []))):
            column.html(label(title) + ("<ul class='so-iv-list'>" + "".join(f"<li>{esc(v)}</li>" for v in values)
                                        + "</ul>" if values else "<p class='so-iv-none'>—</p>"))

    turns = report.get("turns") or []
    with st.expander(f"Transcription · {len(turns)} prises de parole"
                     + ("" if report.get("speakers_inferred") else " (intervenants non identifiés)")):
        st.html("".join(
            f'<div class="so-turn {"c" if t["speaker"] == "C" else ""}"><span class="who">'
            f'{esc(iv.SPEAKERS.get(t["speaker"], "Intervenant"))} · {esc(iv.clock(t["start"]))}</span>'
            f'<p>{esc(t["text"])}</p></div>' for t in turns))
        st.caption("Les intervenants sont déduits du contenu par l'IA : vérifiez les passages importants.")

    with st.container(horizontal=True, key="iv-actions"):
        exported = dict(item, created_label=views.fmt_dt(item.get("created_at")))
        st.download_button("Télécharger le rapport", iv.report_markdown(exported, name, ref(cid)).encode("utf-8"),
                           f"entretien_{ref(cid)}_{datetime.now():%Y%m%d}.md", "text/markdown",
                           icon=":material/download:", key=f"iv_dl_{item['id']}",
                           on_click=lambda: store.log_event("interview_exported", cid, {"interview": item["id"]},
                                                            views.actor()))
        if views.is_manager() and st.button("Supprimer cet entretien", icon=":material/delete:", type="tertiary",
                                            key=f"iv_del_{item['id']}"):
            store.delete_interview(cid, item["id"], views.actor())
            st.session_state.pop(f"iv_selected_{cid}", None)
            views._fetch.clear()
            st.rerun()
    st.caption("Rapport généré par IA à partir de l'enregistrement : à relire. Il ne constitue ni une évaluation ni "
               "une décision.")
