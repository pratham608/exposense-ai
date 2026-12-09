"""Business profile page: edit business details and change password."""
import streamlit as st

import config
from services import auth_service
from services.auth_service import AuthError
from utils import session


def render():
    user = session.current_user()
    st.title("🏢 Business Profile")

    profile = auth_service.get_business_profile(user["user_id"])

    # ---------------- Business details ----------------
    st.subheader("Business details")
    with st.form("profile_form"):
        name = st.text_input("Business name", value=profile["business_name"])
        category = st.selectbox(
            "Business category",
            config.BUSINESS_CATEGORIES,
            index=config.BUSINESS_CATEGORIES.index(profile["category"]),
        )
        whatsapp = st.text_input(
            "WhatsApp number",
            value=profile["whatsapp_number"] or "",
            placeholder="+919876543210",
        )
        saved = st.form_submit_button("Save changes", type="primary")

    if saved:
        try:
            result = auth_service.update_business_profile(
                user["user_id"], name, category, whatsapp
            )
        except AuthError as err:
            st.error(str(err))
        else:
            session.update_user(
                business_name=result["business_name"], category=result["category"]
            )
            st.success("Profile updated.")
            st.rerun()

    st.caption(f"Account created: {profile['created_at']} (UTC)")

    # ---------------- Change password ----------------
    st.subheader("Change password")
    with st.form("password_form", clear_on_submit=True):
        old = st.text_input("Current password", type="password")
        new = st.text_input("New password", type="password")
        confirm = st.text_input("Confirm new password", type="password")
        changed = st.form_submit_button("Change password")

    if changed:
        if new != confirm:
            st.error("New passwords do not match.")
        else:
            try:
                auth_service.change_password(user["user_id"], old, new)
            except AuthError as err:
                st.error(str(err))
            else:
                st.success("Password changed.")
