"""Developer page: the Phase 1 system check (shown only if DEBUG_MODE=true)."""
import pandas as pd
import streamlit as st

import config
from database.connection import get_db
from database.schema import list_tables
from services import notification_service


def render():
    st.title("🛠️ System Status (developer)")
    st.caption("Row counts cover ALL businesses. Hide this page in production "
               "by setting DEBUG_MODE=false in your .env file.")

    rows = []
    with get_db() as conn:
        for table in list_tables():
            count = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
            rows.append({"Table": table, "Rows": count})
    st.dataframe(pd.DataFrame(rows), hide_index=True)

    st.write(f"**Database file:** `{config.DB_PATH}`")
    st.write(f"**Public URL for QR codes:** `{config.APP_BASE_URL}`")
    mode = ("Real API" if notification_service.get_mode() == "real"
            else "Mock (no credentials set)")
    st.write(f"**WhatsApp mode:** {mode}")
