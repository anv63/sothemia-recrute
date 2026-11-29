"""SothemIA chat page: conversation history, streamed answers and result cards.

The language model only ever sees pseudonymous tool output ("candidat #12"). Names, CV
quotes and scores in the result cards are read locally from the ATS store at render time.
"""
import re
import time
from datetime import datetime, timedelta

import streamlit as st

import ats_store as store
import sothema_quality as quality
import sothema_views as views
from sothema_ui import avatar, brand_img, candidate_avatar, esc, icon, initials, label, level, meter, ref, review_tag
from utils.hr_agent import SothemaHRAgent

AVATAR = "assets/brand/sothemia-logo.svg"
PILLS = [
    ("Synthèse du vivier", ":material/stacks:",
     "Fais un état des lieux du vivier : nombre de dossiers, statuts RH, métiers représentés et couverture des compétences."),
    ("Électromécanique", ":material/build:",
     "Recherche les candidats qualifiés en électromécanique ou maintenance industrielle et présente leurs points forts."),
    ("Ingénieurs Agronomes", ":material/eco:",
     "Quels ingénieurs agronomes avons-nous dans la CVthèque ? Présente leurs profils et les points à vérifier."),
    ("Guide d'entretien", ":material/menu_book:",
     "Recherche un profil de responsable ressources humaines et prépare un guide d'entretien avec des questions "
     "comportementales STAR."),
]
THINKING = "Recherche dans la CVthèque…"
# Dictation language: "Auto" lets Whisper detect French or English per recording.
LANGUAGES = {"Auto": None, "FR": "fr", "EN": "en"}


def _blank():
    return {"id": None, "title": "Nouvelle discussion", "messages": [], "pending": False}


def _chat():
    if "chat" not in st.session_state:
        st.session_state.chat = _blank()
    return st.session_state.chat


def _title_from(prompt):
    text = re.sub(r"\s+", " ", prompt).strip().rstrip(".?!")
    return text if len(text) <= 44 else text[:42].rstrip() + "…"


def _send(prompt, title=None, voice=False):
    chat = _chat()
    cite = st.session_state.pop("chat_cite", None)
    if cite:
        prompt = f"(À propos du candidat #{cite[0]}) {prompt}"
    if not chat["messages"]:
        chat["title"] = title or _title_from(prompt)
    message = {"role": "user", "content": prompt}
    if voice:
        message["voice"] = True
    chat["messages"].append(message)
    chat["pending"] = True


def _new_chat():
    st.session_state.chat = _blank()
    st.session_state.pop("chat_cite", None)


def _open_chat(conversation_id):
    stored = store.get_conversation(conversation_id, views.actor())
    if stored:
        st.session_state.chat = {"id": stored["id"], "title": stored["title"], "messages": stored["messages"] or [],
                                 "pending": False}


def _delete_chat(conversation_id):
    store.delete_conversation(conversation_id, views.actor())
    if _chat().get("id") == conversation_id:
        _new_chat()


def _regenerate():
    chat = _chat()
    if chat["messages"] and chat["messages"][-1]["role"] == "assistant":
        chat["messages"].pop()
        chat["pending"] = True


def _feedback(index, key):
    chat = _chat()
    chat["messages"][index]["feedback"] = st.session_state.get(key)
    _save(chat)


def _save(chat):
    try:
        chat["id"] = store.save_conversation(views.actor(), chat["title"], chat["messages"], chat.get("id"))
    except Exception as exc:  # history is a convenience; never lose the answer because of it
        print(f"[SothemIA] conversation not saved: {type(exc).__name__}")


# --------------------------------------------------------------------------- page

def render_assistant_page(app):
    chat = _chat()
    incoming = st.session_state.pop("_so_new_chat_prompt", None)
    if incoming:
        _new_chat()
        _send(incoming)
        chat = _chat()

    _history_sidebar(chat)
    _header(chat)

    agent = SothemaHRAgent()
    if not chat["messages"]:
        _welcome(app, agent)
        return

    rows = {r["id"]: r for r in views.fetch_candidates()}
    with st.container(key="chat-col"):
        last_assistant = max((i for i, m in enumerate(chat["messages"]) if m["role"] == "assistant"), default=-1)
        for index, message in enumerate(chat["messages"]):
            if message["role"] == "user":
                with st.chat_message("user"):
                    st.markdown(views.md(message["content"]))
                    if message.get("voice"):
                        st.caption(":material/mic: Dicté · transcription automatique")
            else:
                with st.chat_message("assistant", avatar=AVATAR):
                    st.markdown(message["content"])
                    for n, card in enumerate(message.get("cards") or []):
                        _card(card, rows, f"{index}-{n}")
                    _actions(chat, index, message, last=index == last_assistant and not chat["pending"])
        if chat["pending"]:
            _answer(app, agent, chat, rows)
    _composer(app, inline=False)


def _history_sidebar(chat):
    with st.sidebar:
        st.button("Nouvelle discussion", icon=":material/edit_square:", key="hist-new", width="stretch", on_click=_new_chat)
        query = st.text_input("Rechercher une discussion", key="hist-q", label_visibility="collapsed",
                              placeholder="Rechercher une discussion", icon=":material/search:")
        try:
            conversations = store.list_conversations(views.actor(), limit=60)
        except Exception:
            conversations = []
            st.caption("Historique indisponible.")
        if query:
            needle = query.casefold()
            conversations = [c for c in conversations if needle in (c["title"] or "").casefold()]
        today = datetime.now().date()
        groups = {"Aujourd'hui": [], "7 derniers jours": [], "Plus ancien": []}
        for conv in conversations:
            when = views.to_local(conv.get("updated_at"))
            if when and when.date() == today:
                groups["Aujourd'hui"].append(conv)
            elif when and today - when.date() <= timedelta(days=7):
                groups["7 derniers jours"].append(conv)
            else:
                groups["Plus ancien"].append(conv)
        for group, items in groups.items():
            if not items:
                continue
            st.html(f'<div class="so-hist-group">{esc(group)}</div>')
            for conv in items:
                with st.container(key=f"hist-item-{conv['id']}"):
                    if conv["id"] == chat.get("id"):
                        st.html('<span class="so-hist-on"></span>')
                    st.button(conv["title"] or "Discussion", icon=":material/chat_bubble:", type="tertiary",
                              key=f"hist-open-{conv['id']}", on_click=_open_chat, args=(conv["id"],))
                    st.button(":material/delete:", type="tertiary", key=f"hist-del-{conv['id']}", help="Supprimer",
                              on_click=_delete_chat, args=(conv["id"],))
        if not conversations and not query:
            st.caption("Vos discussions apparaîtront ici.")


def _header(chat):
    with st.container(horizontal=True, vertical_alignment="center", key="chat-head"):
        st.html(f'<span class="so-chat-title">{esc(chat["title"])}</span>')
        st.space("stretch")
        if SothemaHRAgent().is_configured:
            st.segmented_control("Langue de la dictée", list(LANGUAGES), key="chat-lang", default="Auto",
                                 label_visibility="collapsed", help="Langue de la dictée vocale : détection "
                                 "automatique, français ou anglais.")
        cite = st.session_state.get("chat_cite")
        if cite:
            st.button(f"Dossier cité : {cite[1]}", icon=":material/close:", type="tertiary", key="chat-cite-clear",
                      on_click=lambda: st.session_state.pop("chat_cite", None))
        with st.popover("Citer un dossier", icon=":material/alternate_email:"):
            needle = st.text_input("Rechercher un dossier", key="cite-q", placeholder="Nom ou référence",
                                   label_visibility="collapsed")
            rows = views.fetch_candidates()
            if needle:
                folded = needle.casefold()
                rows = [r for r in rows if folded in (r["name"] or "").casefold() or folded in ref(r["id"]).casefold()]
            for r in rows[:10]:
                if st.button(f"{r['name'] or 'Nom non détecté'} · {ref(r['id'])}", key=f"cite-{r['id']}",
                             type="tertiary", width="stretch"):
                    st.session_state["chat_cite"] = (r["id"], r["name"] or ref(r["id"]))
                    st.rerun()
            if not rows:
                st.caption("Aucun dossier.")
        if chat["messages"]:
            st.button("Réinitialiser la discussion", icon=":material/refresh:", type="tertiary", key="chat-reset",
                      on_click=_new_chat)


def _welcome(app, agent):
    hello = "Bonsoir" if datetime.now().hour >= 18 else "Bonjour"
    with st.container(key="chat-col"):
        st.html(f'<div class="so-welcome"><div class="tile">{brand_img("sothemia-logo", 34)}</div>'
                f'<h1>{hello}, que puis-je faire pour vous ?</h1></div>')
        if not agent.is_configured:
            st.info("SothemIA n'est pas configuré sur ce serveur : un administrateur doit définir GROQ_API_KEY.",
                    icon=":material/key:")
        _composer(app, inline=True)
        with st.container(horizontal=True, horizontal_alignment="center", key="chat-pills"):
            for title, glyph, prompt in PILLS:
                st.button(title, icon=glyph, key=f"pill-{title}", on_click=_send, args=(prompt, title))


def _composer(app, inline):
    agent = SothemaHRAgent()
    value = st.chat_input("Demandez à SothemIA… ou dictez en français ou en anglais", accept_file="multiple",
                          key="chat-input", file_type=views.SUPPORTED_UPLOAD_EXTENSIONS,
                          accept_audio=agent.is_configured, audio_sample_rate=16000, max_upload_size=25)
    if not value:
        return
    text = (value.text or "").strip()
    audio = getattr(value, "audio", None)
    if audio is not None:
        with st.spinner("Transcription de la dictée…"):
            spoken = agent.transcribe(audio.getvalue(), audio.name or "dictee.wav",
                                      language=LANGUAGES.get(st.session_state.get("chat-lang")))
        if spoken.get("text"):
            text = f"{text}\n\n{spoken['text']}".strip() if text else spoken["text"]
        else:
            st.toast(spoken.get("error", "Transcription impossible."), icon=":material/mic_off:")
    imported = []
    for uploaded in value.files or []:
        with st.spinner(f"Import de {uploaded.name}…"):
            item = views.ingest_file(app, uploaded.name, uploaded.getvalue(), None, "", lambda *_: None,
                                     source="Joint dans SothemIA")
        if item["outcome"] in ("saved", "duplicate"):
            imported.append(item["candidate_id"])
        else:
            st.toast(f"{uploaded.name} : {item.get('message', 'import impossible')}", icon=":material/error:")
    if imported:
        refs = ", ".join(f"#{cid}" for cid in imported)
        text = (text + "\n\n" if text else "Présente le profil du ") + f"candidat {refs} (CV joint)."
    if text:
        _send(text, voice=bool(audio is not None and text))
        st.rerun()


def _answer(app, agent, chat, rows):
    with st.chat_message("assistant", avatar=AVATAR):
        placeholder = st.empty()
        placeholder.html(f'<div class="so-thinking"><span class="txt">{esc(THINKING)}</span></div>')
        llm_messages = [{"role": m["role"], "content": m["content"]} for m in chat["messages"]]
        reply, tools = agent.run_conversation(llm_messages)
        placeholder.empty()
        st.write_stream(_chunks(reply))
    cards, followups = _cards_for(tools, rows)
    chat["messages"].append({"role": "assistant", "content": reply, "cards": cards, "followups": followups,
                             "tools": [{"tool": t["tool"], "arguments": t.get("arguments", {})} for t in tools]})
    chat["pending"] = False
    _save(chat)
    st.rerun()


def _chunks(text):
    for word in re.split(r"(\s+)", text or ""):
        yield word
        if word.strip():
            time.sleep(0.012)


# --------------------------------------------------------------------------- cards

def _cards_for(tools, rows):
    ids = []
    for tool in tools:
        for cid in tool.get("candidate_ids") or []:
            if cid in rows and cid not in ids:
                ids.append(cid)
    names = {t["tool"] for t in tools}
    if "get_ats_overview" in names or len(ids) >= 3 or ("compare_candidates" in names and len(ids) >= 2):
        matrix_ids = ids[:8] or list(rows)[:8]
        if not matrix_ids:
            return [], []
        weakest = min(quality.SKILL_DOMAINS, key=lambda d: sum(rows[i]["domains"].get(d, 0) for i in matrix_ids))
        return [{"kind": "matrix", "ids": matrix_ids}], [
            f"Quels profils couvrent le domaine {weakest} ?",
            f"Prépare un guide d'entretien pour le candidat #{matrix_ids[0]}.",
        ]
    if ids:
        first = ids[0]
        return [{"kind": "dossier", "ids": ids[:2]}], [
            f"Génère un guide d'entretien pour le candidat #{first}.",
            f"Compare le candidat #{first} au reste du vivier.",
        ]
    return [], ["Fais une synthèse du vivier.", "Quels dossiers sont à examiner en priorité ?"]


def _card(card, rows, key):
    members = [rows[i] for i in card.get("ids", []) if i in rows]
    if not members:
        st.caption("Les dossiers cités ont été supprimés depuis.")
        return
    if card["kind"] == "matrix":
        _matrix_card(members)
    else:
        _dossier_card(members)
    with st.container(horizontal=True, key=f"art-actions-{key}"):
        if card["kind"] == "dossier":
            if st.button("Ouvrir dans la CVthèque", icon=":material/description:", type="primary", key=f"open-{key}"):
                views.goto("cvtheque", id=members[0]["id"])
            st.button("Comparer au vivier", icon=":material/arrow_forward:", key=f"cmp-{key}",
                      on_click=_send, args=(f"Compare le candidat #{members[0]['id']} au reste du vivier.",))
        st.download_button("Exporter", views.csv_bytes(views.export_frame(members)), "sothemia_export.csv", "text/csv",
                           icon=":material/download:", key=f"exp-{key}",
                           on_click=views._log_export, args=("export_csv", len(members)))


def _art_head(glyph, title, kind):
    return (f'<div class="so-art-head"><span class="ti">{icon(glyph)}</span><div><b>{esc(title)}</b>'
            f'<span>{esc(kind)}</span></div></div>')


def _dossier_card(members):
    blocks = []
    for r in members:
        bits = [ref(r["id"])]
        if r["location"]:
            bits.append(f'{icon("map-pin", 12)} {esc(r["location"])}')
        if r["experience_level"] != "À vérifier":
            bits.append(esc(r["experience_level"]))
        if r["diploma"] != "À vérifier":
            bits.append(esc(r["diploma"][:40]))
        quotes = r["evidence"] or [(s, "") for s in r["skills"][:3]]
        crit = "".join(
            f'<div class="c"><b>{esc(d)}</b><p>{icon("quote", 13) if q else ""}<span>{esc(q or "Mentionné dans le CV")}</span></p></div>'
            for d, q in quotes[:3]) or '<p style="color:#8A97A9">Aucun critère étayé repéré.</p>'
        verify = list(r["confidence_reasons"][:2])
        if r["probable_dup"]:
            verify.append("Même e-mail qu'un autre dossier : doublon probable.")
        if not r["reviewed_by"]:
            verify.append("Analyse du dossier pas encore validée par RH.")
        verify.append("Expériences et diplômes à confirmer en entretien.")
        blocks.append(
            f'<div class="so-dos">{candidate_avatar(r, "lg")}<div><h4>{esc(r["name"] or "Nom non détecté")} '
            f'{review_tag(r["review"], store.REVIEW_LABELS)}</h4><div class="role">{esc(views.role_line(r))}</div>'
            f'<div class="so-mono">{"&nbsp;&nbsp;".join(bits)}</div></div>'
            f'<div class="fit">{label("Score indicatif")}<div style="margin-top:6px">{meter(r["score"] or 0)}'
            f'<span class="n">{esc(r["score"] if r["score"] is not None else "—")}</span><small>/100</small></div></div></div>'
            f'<div class="so-crit"><div>{label("Critères étayés par le CV")}{crit}</div>'
            f'<div class="so-verify">{label("À vérifier en entretien")}<ul>'
            + "".join(f"<li>{esc(v)}</li>" for v in verify[:3]) + "</ul></div></div>")
    title = views.role_line(members[0]) if len(members) == 1 else "Dossiers candidats"
    st.html(f'<div class="so-art">{_art_head("file", title, "Dossiers candidats")}<div class="so-art-body">'
            + '<hr style="border:0;border-top:1px solid #E3E8EF;margin:18px 0">'.join(blocks) + "</div></div>")


def _matrix_card(members):
    domains = list(quality.SKILL_DOMAINS)
    strong = {d: sum(1 for r in members if r["domains"].get(d, 0) >= 2) for d in domains}
    covered = sum(1 for d in domains if strong[d])
    scores = [r["score"] for r in members if isinstance(r["score"], (int, float))]
    kpis = [(len(members), "dossiers analysés"), (f"{covered}/{len(domains)}", "domaines couverts"),
            (round(sum(scores) / len(scores)) if scores else "—", "score indicatif moyen"),
            (sum(1 for r in members if r["review"] == "retenu"), "présélectionnés")]
    head = "".join(f"<th>{esc(d)}</th>" for d in domains)
    body = "".join(
        f'<tr><td><b>{esc(r["name"] or "Nom non détecté")}</b><br><span class="so-mono">{ref(r["id"])}</span></td>'
        + "".join(f"<td>{level(r['domains'].get(d, 0))}</td>" for d in domains) + "</tr>" for r in members)
    cover = "".join(f"<td>{'Forte' if strong[d] >= 3 else 'Partielle' if strong[d] else 'Absente'}</td>" for d in domains)
    attention = [f"Aucun profil solide en {d}." for d in domains if not strong[d]][:3]
    low = sum(1 for r in members if r["low_conf"])
    if low:
        attention.append(f"{low} dossier(s) avec une extraction à vérifier.")
    attention.append("Niveaux repérés dans le texte des CV : à confirmer en entretien.")
    st.html(f'<div class="so-art">{_art_head("grid", "Matrice de compétences", "Synthèse du vivier")}<div class="so-art-body">'
            f'<div class="so-mx-kpis">' + "".join(f"<div><b>{esc(v)}</b><span>{esc(t)}</span></div>" for v, t in kpis)
            + f'</div><table class="so-mx"><thead><tr><th>Candidat</th>{head}</tr></thead><tbody>{body}'
            f'<tr class="cov"><td>Couverture</td>{cover}</tr></tbody></table>'
            f'<div style="margin-top:16px">{label("Points d’attention")}</div><ol class="so-attn">'
            + "".join(f"<li>{esc(a)}</li>" for a in attention) + "</ol></div></div>")


# --------------------------------------------------------------------------- message actions

def _actions(chat, index, message, last):
    key = "msg-actions-last" if last else f"msg-actions-{index}"
    with st.container(horizontal=True, vertical_alignment="center", key=key):
        with st.popover(":material/content_copy:", help="Copier"):
            st.code(message["content"], language=None, wrap_lines=True)
        if last:
            st.button(":material/refresh:", type="tertiary", key=f"regen-{index}", help="Régénérer", on_click=_regenerate)
        fb_key = f"fb-{chat.get('id')}-{index}"
        if fb_key not in st.session_state and message.get("feedback") is not None:
            st.session_state[fb_key] = message["feedback"]
        st.feedback("thumbs", key=fb_key, on_change=_feedback, args=(index, fb_key))
    if last and message.get("followups"):
        with st.container(horizontal=True, key=f"followups-{index}"):
            for n, text in enumerate(message["followups"]):
                st.button(text, icon=":material/subdirectory_arrow_right:", key=f"fu-{index}-{n}",
                          on_click=_send, args=(text,))
