"""Form Builder page.

Two screens:
  * list   - your forms + create a new one
  * editor - fields, options, preview and publish checklist for one form

Most edits save automatically (press Enter after typing). Because widget
callbacks cannot draw messages themselves, they leave a "flash" note in
session_state, which _show_flash() displays at the top of the next run.
"""
import streamlit as st

from services import form_service as fs
from services import publish_service as ps
from services.form_service import FormError
from utils import session
from views.form_renderer import render_form_fields
from views.qr_view import render_qr_block

_EDIT_KEY = "builder_form_id"          # which form is open in the editor
_CONFIRM_KEY = "confirm_delete_form"   # which form is waiting for delete confirmation
TYPE_BY_LABEL = {label: key for key, label in fs.FIELD_TYPES.items()}


# ---------------------------------------------------------------- helpers
def _bid():
    """Business id of the logged-in owner (every service call needs it)."""
    return session.current_user()["business_id"]


def _flash(message, kind="error"):
    st.session_state["flash"] = (kind, message)


def _show_flash():
    note = st.session_state.pop("flash", None)
    if note:
        kind, message = note
        (st.error if kind == "error" else st.success)(message)


def _safe(action, *args, **kwargs):
    """Run a service call; turn FormError into a flash message. True = success."""
    try:
        action(*args, **kwargs)
        return True
    except FormError as err:
        _flash(str(err))
        return False


def _init(key, value):
    """Give a widget its starting value (only the first time)."""
    if key not in st.session_state:
        st.session_state[key] = value


# ---------------------------------------------------------------- callbacks
def _cb_open(form_id):
    st.session_state[_EDIT_KEY] = form_id


def _cb_close():
    st.session_state.pop(_EDIT_KEY, None)


def _cb_ask_delete(form_id):
    st.session_state[_CONFIRM_KEY] = form_id


def _cb_cancel_delete():
    st.session_state.pop(_CONFIRM_KEY, None)


def _cb_delete_form(form_id):
    if _safe(fs.delete_form, _bid(), form_id):
        _flash("Form deleted.", "success")
    st.session_state.pop(_CONFIRM_KEY, None)


def _cb_rename_field(field_id, key, old):
    if not _safe(fs.update_field, _bid(), field_id, label=st.session_state[key]):
        st.session_state[key] = old          # put the old text back


def _cb_field_type(field_id, key, old_label):
    new_type = TYPE_BY_LABEL[st.session_state[key]]
    if not _safe(fs.update_field, _bid(), field_id, field_type=new_type):
        st.session_state[key] = old_label


def _cb_required(field_id, key, old):
    if not _safe(fs.update_field, _bid(), field_id, is_required=st.session_state[key]):
        st.session_state[key] = old


def _cb_move_field(field_id, direction):
    _safe(fs.move_field, _bid(), field_id, direction)


def _cb_delete_field(field_id):
    if _safe(fs.delete_field, _bid(), field_id):
        _flash("Field removed.", "success")


def _cb_rename_option(option_id, key, old):
    if not _safe(fs.update_option, _bid(), option_id, st.session_state[key]):
        st.session_state[key] = old


def _cb_move_option(option_id, direction):
    _safe(fs.move_option, _bid(), option_id, direction)


def _cb_delete_option(option_id):
    _safe(fs.delete_option, _bid(), option_id)


def _cb_add_option(field_id, key):
    text = st.session_state[key]
    if text.strip() and _safe(fs.add_option, _bid(), field_id, text):
        st.session_state[key] = ""           # clear the box for the next option


def _cb_publish(form_id, ack_key):
    try:
        result = ps.publish_form(_bid(), form_id)
    except FormError as err:
        _flash(str(err))
    except Exception as err:               # e.g. the QR image could not be written
        _flash(f"Could not publish: {err}")
    else:
        _flash(f"Published! Version {result['version_number']} is live with a new QR code.",
               "success")
    st.session_state[ack_key] = False


def _cb_archive(form_id):
    if _safe(ps.archive_form, _bid(), form_id):
        _flash("Form archived. Its QR code no longer accepts enquiries.", "success")


# ---------------------------------------------------------------- list screen
def _render_list():
    user = session.current_user()
    st.title("📝 Form Builder")
    st.caption("Create enquiry forms for your customers. Mandatory fields: "
               "name, phone and email. Add your own fields and intent options.")
    _show_flash()

    forms = fs.list_forms(_bid())

    with st.expander("➕ Create a new form", expanded=not forms):
        with st.form("create_form_form", clear_on_submit=True):
            title = st.text_input("Form title", placeholder="e.g. Diwali Collection Enquiry")
            description = st.text_area("Short description (optional)")
            prefill = st.checkbox(
                f"Start with suggested Intent options for {user['category']}",
                value=True,
                help="They are only a starting point: you can edit, delete and "
                     "reorder every option afterwards.")
            go = st.form_submit_button("Create form", type="primary")
        if go:
            try:
                form_id = fs.create_form(_bid(), title, description, prefill_intent=prefill)
            except FormError as err:
                st.error(str(err))
            else:
                st.session_state[_EDIT_KEY] = form_id
                st.rerun()

    if not forms:
        st.info("You have no forms yet. Create your first one above.")
        return

    st.subheader("Your forms")
    for form in forms:
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([4, 1.5, 1, 1])
            c1.markdown(f"**{form['title']}**")
            c1.caption(f"{form['field_count']} fields · last edited {form['updated_at']} (UTC)")
            pub = ps.get_publish_status(_bid(), form["id"])
            if pub["published"]:
                label = f"Published v{pub['active_version']}"
                label += " ⚠️ changes" if pub["has_changes"] else ""
            else:
                label = form["status"].title()
            c2.write(label)
            if st.session_state.get(_CONFIRM_KEY) == form["id"]:
                c1.warning("Delete this form permanently?")
                c3.button("Yes, delete", key=f"yes_{form['id']}",
                          on_click=_cb_delete_form, args=(form["id"],))
                c4.button("Cancel", key=f"no_{form['id']}", on_click=_cb_cancel_delete)
            else:
                c3.button("Edit", key=f"edit_{form['id']}",
                          on_click=_cb_open, args=(form["id"],))
                c4.button("Delete", key=f"del_{form['id']}",
                          on_click=_cb_ask_delete, args=(form["id"],))


# ---------------------------------------------------------------- editor screen
def _render_options(field, is_intent):
    """Options list of a Dropdown / Radio / Checkbox field."""
    st.markdown("**Intent options** (customer picks their purpose)" if is_intent
                else "**Options**")
    options = field["options"]
    if not options:
        st.caption("No options yet. Add at least 2 (1 for checkboxes).")

    for i, opt in enumerate(options):
        c_text, c_up, c_down, c_del = st.columns([6, 0.7, 0.7, 0.7])
        key = f"op_{opt['id']}"
        _init(key, opt["option_label"])
        c_text.text_input("Option", key=key, label_visibility="collapsed",
                          on_change=_cb_rename_option,
                          args=(opt["id"], key, opt["option_label"]))
        c_up.button("⬆️", key=f"opu_{opt['id']}", disabled=(i == 0),
                    on_click=_cb_move_option, args=(opt["id"], "up"))
        c_down.button("⬇️", key=f"opd_{opt['id']}", disabled=(i == len(options) - 1),
                      on_click=_cb_move_option, args=(opt["id"], "down"))
        c_del.button("🗑️", key=f"opx_{opt['id']}",
                     on_click=_cb_delete_option, args=(opt["id"],))

    new_key = f"newop_{field['id']}"
    _init(new_key, "")
    st.text_input("Add an option", key=new_key,
                  placeholder="Type a new option and press Enter",
                  on_change=_cb_add_option, args=(field["id"], new_key))


def _render_field_card(field, index, total):
    key_sys = field["system_key"]
    is_mandatory = key_sys in fs.MANDATORY_KEYS
    is_intent = key_sys == "intent"
    badge = "🔒 Mandatory" if is_mandatory else ("🎯 Intent" if is_intent else "Custom field")

    with st.container(border=True):
        st.markdown(f"**{index + 1}. {badge}**")
        c_label, c_type, c_req = st.columns([4, 2, 1.2])

        label_key = f"fl_{field['id']}"
        _init(label_key, field["label"])
        c_label.text_input("Field label", key=label_key,
                           on_change=_cb_rename_field,
                           args=(field["id"], label_key, field["label"]))

        if is_mandatory:
            type_options = [fs.FIELD_TYPES[field["field_type"]]]
        elif is_intent:
            type_options = [fs.FIELD_TYPES[t] for t in fs.INTENT_TYPES]
        else:
            type_options = list(fs.FIELD_TYPES.values())
        type_key = f"ft_{field['id']}"
        current_type_label = fs.FIELD_TYPES[field["field_type"]]
        _init(type_key, current_type_label)
        c_type.selectbox("Type", type_options, key=type_key, disabled=is_mandatory,
                         on_change=_cb_field_type,
                         args=(field["id"], type_key, current_type_label))

        req_key = f"rq_{field['id']}"
        _init(req_key, field["is_required"])
        c_req.write("")   # small spacer so the checkbox lines up with the inputs
        c_req.checkbox("Required", key=req_key, disabled=is_mandatory,
                       on_change=_cb_required,
                       args=(field["id"], req_key, field["is_required"]))

        if field["field_type"] in fs.CHOICE_TYPES:
            _render_options(field, is_intent)

        b_up, b_down, b_del, _ = st.columns([1, 1, 1, 6])
        b_up.button("⬆️ Up", key=f"fu_{field['id']}", disabled=(index == 0),
                    on_click=_cb_move_field, args=(field["id"], "up"))
        b_down.button("⬇️ Down", key=f"fd_{field['id']}", disabled=(index == total - 1),
                      on_click=_cb_move_field, args=(field["id"], "down"))
        b_del.button("🗑️ Delete", key=f"fx_{field['id']}", disabled=is_mandatory,
                     on_click=_cb_delete_field, args=(field["id"],))


def _render_edit_tab(form):
    user = session.current_user()

    # ---- title and description
    with st.form(f"details_{form['id']}"):
        title = st.text_input("Form title", value=form["title"])
        description = st.text_area("Description (shown to customers)",
                                   value=form["description"] or "")
        saved = st.form_submit_button("Save details")
    if saved:
        try:
            fs.update_form_details(_bid(), form["id"], title, description)
        except FormError as err:
            st.error(str(err))
        else:
            _flash("Details saved.", "success")
            st.rerun()

    # ---- fields
    st.subheader("Form fields")
    st.caption("Changes save automatically: press Enter after typing, or just click "
               "outside the box. Everything stays a draft until you publish it.")
    fields = form["fields"]
    for index, field in enumerate(fields):
        _render_field_card(field, index, len(fields))

    # ---- add custom field
    with st.expander("➕ Add a custom field"):
        with st.form(f"add_field_{form['id']}", clear_on_submit=True):
            label = st.text_input("Field label", placeholder="e.g. Budget, Preferred metal")
            type_label = st.selectbox("Field type", list(fs.FIELD_TYPES.values()))
            required = st.checkbox("Required")
            options_text = st.text_area(
                "Options (only for Dropdown / Radio buttons / Checkboxes)",
                placeholder="One option per line")
            add = st.form_submit_button("Add field")
        if add:
            try:
                fs.add_field(_bid(), form["id"], label, TYPE_BY_LABEL[type_label],
                             required, options_text.splitlines())
            except FormError as err:
                st.error(str(err))
            else:
                _flash("Field added.", "success")
                st.rerun()

    # ---- add intent field (only if the form has none)
    if not any(f["system_key"] == "intent" for f in fields):
        with st.expander("🎯 Add an Intent field"):
            st.caption("The Intent field asks customers WHY they are enquiring. "
                       "You decide the options; the suggestions below are only a start.")
            with st.form(f"add_intent_{form['id']}"):
                label = st.text_input("Question", value=fs.DEFAULT_INTENT_LABEL)
                type_label = st.selectbox(
                    "Show as", [fs.FIELD_TYPES[t] for t in fs.INTENT_TYPES])
                options_text = st.text_area(
                    "Intent options (one per line)",
                    value="\n".join(fs.suggested_intent_options(user["category"])))
                add_intent = st.form_submit_button("Add Intent field")
            if add_intent:
                try:
                    fs.add_intent_field(_bid(), form["id"], label,
                                        TYPE_BY_LABEL[type_label],
                                        options_text.splitlines())
                except FormError as err:
                    st.error(str(err))
                else:
                    _flash("Intent field added.", "success")
                    st.rerun()


def _render_preview_tab(form):
    st.caption("This is how customers will see your form. Nothing you type here is saved.")
    with st.container(border=True):
        st.subheader(form["title"])
        if form["description"]:
            st.write(form["description"])
        render_form_fields(form, key_prefix=f"pv_{form['id']}")
        st.button("Submit", disabled=True, key=f"pv_submit_{form['id']}")
    st.caption("* = required. The real Submit button works on the public form.")


def _render_publish_tab(form, pub):
    result = fs.validate_for_publish(form)
    for problem in result["errors"]:
        st.error(problem)
    for warning in result["warnings"]:
        st.warning(warning)

    # ---- what is live right now
    if pub["published"]:
        st.success(f"Live: version {pub['active_version']} is published.")
        versions = ps.get_versions(_bid(), form["id"])
        current = next(v for v in versions if v["is_active"])
        render_qr_block(form["title"], current["version_id"],
                        current["version_number"], current["qr_url"],
                        key=f"edit_{form['id']}")
        if pub["has_changes"]:
            st.warning("You have **unpublished changes**. Customers still see the "
                       "live version until you publish again.")
        elif pub["url_outdated"]:
            st.warning("Your QR code uses an old web address (APP_BASE_URL has "
                       "changed). Publish again to create a QR code for the new address.")
        else:
            st.info("The live form matches your draft.")
    else:
        st.info("Not published yet. Customers cannot see this form.")

    # ---- publish button
    needs_new = pub["has_changes"] or pub["url_outdated"]
    ack_key = f"ack_{form['id']}"
    _init(ack_key, False)
    replaces_qr = pub["published"] and needs_new
    if replaces_qr:
        st.checkbox("I understand the current QR code will stop working and I "
                    "must use the new one.", key=ack_key)

    label = "🚀 Publish form" if not pub["published"] else "🚀 Publish new version"
    can_publish = (not result["errors"]) and needs_new and (
        st.session_state[ack_key] or not replaces_qr)
    st.button(label, type="primary", disabled=not can_publish,
              key=f"pub_{form['id']}", on_click=_cb_publish, args=(form["id"], ack_key))
    if not result["errors"] and not needs_new and pub["published"]:
        st.caption("Nothing to publish: no changes since the live version.")

    # ---- archive
    if pub["published"]:
        with st.expander("Archive this form"):
            st.write("Archiving switches the QR code off. Leads you already "
                     "collected are kept. You can publish the form again later.")
            st.button("Archive form", key=f"arch_{form['id']}",
                      on_click=_cb_archive, args=(form["id"],))

    # ---- history
    history = ps.get_versions(_bid(), form["id"])
    if history:
        with st.expander(f"Version history ({len(history)})"):
            for v in history:
                state = "✅ Active" if v["is_active"] else "⚠️ Outdated"
                st.write(f"Version {v['version_number']} · {state} · "
                         f"published {v['published_at']} (UTC)")


def _render_editor(form_id):
    try:
        form = fs.get_form(_bid(), form_id)
    except FormError as err:
        st.error(str(err))
        st.session_state.pop(_EDIT_KEY, None)
        return

    pub = ps.get_publish_status(_bid(), form_id)
    status_text = (f"Published (v{pub['active_version']})" if pub["published"]
                   else form["status"].title())
    if pub["published"] and pub["has_changes"]:
        status_text += " · ⚠️ unpublished changes"

    st.button("← Back to my forms", on_click=_cb_close)
    st.title(f"📝 {form['title']}")
    st.caption(f"Status: {status_text} · last edited {form['updated_at']} (UTC)")
    _show_flash()

    tab_edit, tab_preview, tab_check = st.tabs(["✏️ Edit", "👁️ Preview", "🚀 Publish & QR"])
    with tab_edit:
        _render_edit_tab(form)
    with tab_preview:
        _render_preview_tab(form)
    with tab_check:
        _render_publish_tab(form, pub)


# ---------------------------------------------------------------- entry point
def render():
    form_id = st.session_state.get(_EDIT_KEY)
    if form_id:
        _render_editor(form_id)
    else:
        _render_list()
