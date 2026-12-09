"""Login / Register screen (shown when nobody is logged in)."""
import streamlit as st

import config
from services import auth_service
from services.auth_service import AuthError
from utils import session


def render():
    st.title(f"📊 {config.APP_NAME}")
    st.caption("AI-Powered Lead Management & Customer Intelligence System")

    tab_login, tab_register = st.tabs(["🔑 Login", "📝 Register"])

    # ---------------- Login ----------------
    with tab_login:
        with st.form("login_form"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Login", type="primary")
        if submitted:
            try:
                info = auth_service.login(email, password)
            except AuthError as err:
                st.error(str(err))
            else:
                session.login_user(info)
                st.rerun()

    # ---------------- Register ----------------
    with tab_register:
        st.write("Create a business account. Each business gets its own private dashboard.")
        with st.form("register_form"):
            business_name = st.text_input("Business name")
            category = st.selectbox("Business category", config.BUSINESS_CATEGORIES)
            email = st.text_input("Email (used to log in)")
            whatsapp = st.text_input(
                "WhatsApp number (optional)",
                placeholder="+919876543210",
                help="Include the country code. New-lead alerts will be sent here.",
            )
            password = st.text_input(
                "Password", type="password",
                help="At least 8 characters, with a letter and a number.",
            )
            confirm = st.text_input("Confirm password", type="password")
            submitted = st.form_submit_button("Create account", type="primary")

        if submitted:
            if password != confirm:
                st.error("Passwords do not match.")
            else:
                try:
                    info = auth_service.register_business_owner(
                        email, password, business_name, category, whatsapp
                    )
                except AuthError as err:
                    st.error(str(err))
                else:
                    session.login_user(info)  # log in straight after sign-up
                    st.rerun()
