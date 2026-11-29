"""SothemIA — Streamlit entry point for Sothema's HR applicant tracking workspace.

Pages live in sothema_views (dashboard, CVthèque, import, dossier, settings) and
sothema_assistant (SothemIA chat). ATS persistence uses SQLite locally or Supabase
when configured.
"""
import streamlit as st

import ats_store as store
import sothema_views as views
from ats_store import init_ats_db
from config.database import init_database
from config.job_roles import JOB_ROLES
from sothema_assistant import render_assistant_page
from sothema_interview import render_interview_page
from sothema_ui import inject_css
from utils.ai_resume_analyzer import AIResumeAnalyzer
from utils.resume_analyzer import ResumeAnalyzer

st.set_page_config(page_title="SothemIA · Sothema RH", page_icon="assets/brand/app-logo.svg", layout="wide")


@st.cache_resource
def _init_databases(db_path):
    """Create/migrate the local schema once per database file and server process."""
    init_database()
    init_ats_db()
    return db_path


class ResumeApp:
    def __init__(self):
        self.analyzer = ResumeAnalyzer()
        self.ai_analyzer = AIResumeAnalyzer()
        self.job_roles = JOB_ROLES
        _init_databases(str(store.DB_PATH))

    def main(self):
        """Login gate, then the top navigation and the selected page."""
        inject_css()
        if not st.session_state.get("is_admin", False):
            login = st.Page(lambda: views.page_login(self), title="Connexion", icon=":material/lock:", default=True)
            st.navigation([login], position="hidden").run()
            return
        views.enforce_session()

        page = lambda fn, title, icon, url, **kw: st.Page(lambda: fn(self), title=title, icon=icon, url_path=url, **kw)
        # Order matters: the CSS assigns the brand icons to the top-nav entries by position.
        pages = {
            "dashboard": page(views.page_dashboard, "Tableau de bord", ":material/dashboard:", "tableau-de-bord",
                              default=True),
            "assistant": page(render_assistant_page, "SothemIA", ":material/smart_toy:", "sothemia"),
            "cvtheque": page(views.page_cvtheque, "CVthèque", ":material/groups:", "cvtheque"),
            "import": page(views.page_import, "Importer des CV", ":material/upload_file:", "import"),
            "settings": page(views.page_settings, "Paramètres", ":material/settings:", "parametres"),
            "dossier": page(views.page_dossier, "Dossier candidat", ":material/person:", "dossier",
                            visibility="hidden"),
            "interview": page(render_interview_page, "Entretien", ":material/mic:", "entretien", visibility="hidden"),
        }
        st.session_state["_so_pages"] = pages
        current = st.navigation(list(pages.values()), position="top")
        views.consume_goto()
        try:
            count = store.candidate_count()
        except Exception:
            count = None
        if count is not None:
            st.html("<style>[data-testid='stTopNav'] .rc-overflow-item:nth-child(3) a p::after{"
                    f"content:'{int(count)}';margin-left:8px;padding:0 6px;border-radius:4px;background:rgba(255,255,255,.1);"
                    "font:500 10.5px/18px 'IBM Plex Mono',monospace;color:rgba(255,255,255,.7)}</style>")
        views.topbar()
        views.flash()
        current.run()


if __name__ == "__main__":
    ResumeApp().main()
