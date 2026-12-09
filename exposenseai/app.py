"""ExpoSenseAI main entry point.

Routing rules:
  1. URL has ?form=<token>  -> public customer form (Phase 5, no login)
  2. Nobody logged in       -> login / register screen
  3. Logged in              -> business dashboard with a sidebar menu
"""
import streamlit as st

import config
from database.schema import init_db
from utils import session
from views import (ai_info_view, analytics_view, auth_view, forms_view, home_view,
                   leads_view, notifications_view, profile_view, public_form_view,
                   qr_view, system_view)

st.set_page_config(page_title=config.APP_NAME, page_icon="📊", layout="wide")

# Create the database and tables if they don't exist yet
init_db()
session.init_session()

@st.cache_resource(show_spinner="Preparing the AI models (first start only)...")
def _warm_up_models():
    """Load (or train once) the demo AI models, so the first customer who scans
    a QR code does not have to wait for training. Runs once per server start."""
    try:
        from services import ai_service
        ai_service.get_models()
        return True
    except Exception as err:               # the app must still work without AI
        print(f"[ai] warm-up failed: {err!r}")
        return False


_warm_up_models()

# ---- 1. Public customer form (no login needed) ----
if "form" in st.query_params:
    public_form_view.render(st.query_params["form"])
    st.stop()

# ---- 2. Not logged in ----
if not session.is_logged_in():
    auth_view.render()
    st.stop()

# ---- 3. Logged in: sidebar menu ----
user = session.current_user()

# Menu name -> function that draws that page. Later phases add more here.
PAGES = {
    "🏠 Home": home_view.render,
    "📊 Leads Dashboard": leads_view.render,
    "📈 Analytics": analytics_view.render,
    "🤖 AI Model Info": ai_info_view.render,
    "🔔 Notifications": notifications_view.render,
    "📝 Form Builder": forms_view.render,
    "📱 QR Codes": qr_view.render,
    "🏢 Business Profile": profile_view.render,
}
if config.DEBUG_MODE:
    PAGES["🛠️ System Status"] = system_view.render

with st.sidebar:
    st.header(config.APP_NAME)
    st.write(f"**{user['business_name']}**")
    st.caption(user["email"])
    choice = st.radio("Menu", list(PAGES.keys()), label_visibility="collapsed")
    st.divider()
    if st.button("Logout"):
        session.logout_user()
        st.rerun()

PAGES[choice]()
