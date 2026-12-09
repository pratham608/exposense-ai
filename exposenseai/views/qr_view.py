"""QR Codes page + the QR block that is also shown inside the form editor."""
import streamlit as st

from services import publish_service as ps
from utils import session


def render_qr_block(title, version_id, version_number, qr_url, key):
    """Show one QR image with its link and a download button."""
    business_id = session.current_user()["business_id"]
    try:
        png = ps.get_qr_image(business_id, version_id)
    except Exception as err:          # missing file, library problem, ...
        st.error(f"Could not load the QR image: {err}")
        return

    col_img, col_info = st.columns([1, 2])
    col_img.image(png, width=220)
    col_info.markdown(f"**Version {version_number}**: scan to open the enquiry form")
    col_info.code(qr_url, language=None)
    col_info.download_button(
        "⬇️ Download QR (PNG)", data=png,
        file_name=ps.download_name(title, version_number),
        mime="image/png", key=f"dl_{key}")
    if "localhost" in qr_url or "127.0.0.1" in qr_url:
        col_info.warning(
            "This QR code points to **localhost**, so it only works on this "
            "computer. To test with a phone on the same WiFi, put the Network "
            "URL from your terminal into a `.env` file "
            "(`APP_BASE_URL=http://192.168.x.x:8501`), restart the app and "
            "publish again.")


def render():
    business_id = session.current_user()["business_id"]
    st.title("📱 My QR Codes")
    st.caption("Each published form has one active QR code. When you republish a "
               "form, a new QR code is created and the old one becomes outdated.")

    forms = ps.list_published(business_id)
    if not forms:
        st.info("No published forms yet. Open the Form Builder, finish a form and "
                "publish it to get its QR code.")
        return

    for form in forms:
        with st.container(border=True):
            st.subheader(form["title"])
            render_qr_block(form["title"], form["version_id"],
                            form["version_number"], form["qr_url"],
                            key=f"page_{form['form_id']}")
            history = ps.get_versions(business_id, form["form_id"])
            if len(history) > 1:
                with st.expander(f"Version history ({len(history)} versions)"):
                    for v in history:
                        state = "✅ Active" if v["is_active"] else "⚠️ Outdated"
                        st.write(f"Version {v['version_number']} · {state} · "
                                 f"published {v['published_at']} (UTC)")
