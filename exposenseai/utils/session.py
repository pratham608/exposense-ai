"""Login state stored in Streamlit's session_state.

session_state belongs to ONE browser tab, so two business owners using the
app at the same time never see each other's login.
"""
import streamlit as st

_KEY = "auth"


def init_session():
    st.session_state.setdefault(_KEY, None)


def login_user(info: dict):
    """Remember who is logged in (user_id, business_id, names...)."""
    st.session_state[_KEY] = dict(info)


def update_user(**changes):
    """Update a few fields of the logged-in info (e.g. new business name)."""
    if st.session_state.get(_KEY):
        st.session_state[_KEY].update(changes)


def logout_user():
    """Forget the login and clear everything else stored for this tab."""
    for key in list(st.session_state.keys()):
        del st.session_state[key]


def current_user():
    """Return the logged-in info dict, or None."""
    return st.session_state.get(_KEY)


def is_logged_in() -> bool:
    return current_user() is not None
