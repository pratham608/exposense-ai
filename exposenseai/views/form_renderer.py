"""Draws a form's fields as Streamlit widgets.

Used by the Preview tab now, and reused by the public customer form in
Phase 5, so owners see exactly what customers will see.
"""
import streamlit as st

from services.form_service import CHOICE_TYPES


def render_form_fields(form, key_prefix, disabled=False):
    """Draw every field of `form` (the dict from form_service.get_form).

    Returns {field_id: value}. Empty inputs come back as None / "" / [].
    """
    values = {}
    for field in form["fields"]:
        label = field["label"] + (" *" if field["is_required"] else "")
        key = f"{key_prefix}_{field['id']}"
        ftype = field["field_type"]
        options = [o["option_label"] for o in field["options"]]

        if ftype in CHOICE_TYPES and not options:
            st.markdown(label)
            st.caption("⚠️ No options added yet.")
            values[field["id"]] = [] if ftype == "checkbox" else None
            continue

        if ftype == "short_text":
            value = st.text_input(label, key=key, disabled=disabled)
        elif ftype == "long_text":
            value = st.text_area(label, key=key, disabled=disabled)
        elif ftype == "dropdown":
            value = st.selectbox(label, options, index=None,
                                 placeholder="Select an option",
                                 key=key, disabled=disabled)
        elif ftype == "radio":
            value = st.radio(label, options, index=None, key=key, disabled=disabled)
        elif ftype == "checkbox":
            st.markdown(label)
            value = [opt for i, opt in enumerate(options)
                     if st.checkbox(opt, key=f"{key}_{i}", disabled=disabled)]
        elif ftype == "number":
            value = st.number_input(label, value=None, key=key, disabled=disabled)
        elif ftype == "date":
            value = st.date_input(label, value=None, key=key, disabled=disabled)
        else:
            value = None
        values[field["id"]] = value
    return values
