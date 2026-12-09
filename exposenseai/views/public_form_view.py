"""Public customer enquiry form (Phase 5). No login needed.

Opened when a customer scans a QR code:  http://<server>/?form=<token>

Safety notes
------------
* The page is built from the FROZEN snapshot of the published version, so
  customers see exactly what the owner published.
* The business is found from the token in the database. Nothing about the
  business comes from the browser.
* Customers only ever see the business name and the form. Never any id,
  other lead, or dashboard data. Unexpected errors show a generic message.
"""
import secrets

import streamlit as st

import config
from services import lead_service as ls
from services import publish_service as ps
from views.form_renderer import render_form_fields


def _problem_page(message):
    st.title(config.APP_NAME)
    st.error(message)


def render(token):
    """Draw the public form for `token` (the value of ?form=...)."""
    info = ps.resolve_token(token)

    # Keep the form in a centred column so it also looks good on a phone.
    _, centre, _ = st.columns([1, 3, 1])
    with centre:
        if info is None:
            _problem_page("This enquiry link is not valid. Please scan the QR "
                          "code again or ask the business for a new one.")
            return
        if not info["is_live"]:
            st.caption(info["business_name"])
            _problem_page("This enquiry form is no longer accepting responses. "
                          "The QR code may be outdated. Please ask the business "
                          "for their latest QR code.")
            return

        snapshot = info["snapshot"]
        form = ps.snapshot_to_form(snapshot)
        st.caption(info["business_name"])
        st.title(snapshot["title"])
        if snapshot["description"]:
            st.write(snapshot["description"])

        # --- confirmation screen after a successful submit ---
        done_key = f"pub_done_{token}"
        nonce_key = f"pub_nonce_{token}"
        st.session_state.setdefault(nonce_key, 0)
        done = st.session_state.get(done_key)
        if done:
            first_name = done["customer_name"].split()[0]
            if done["duplicate"]:
                st.info(f"Thank you, {first_name}. We had already received your "
                        f"enquiry a moment ago, so we did not save it twice.")
            else:
                st.success(f"✅ Thank you, {first_name}! Your enquiry has been "
                           f"sent to {done['business_name']}. They will contact "
                           f"you soon.")
            if st.button("Submit another response"):
                st.session_state[nonce_key] += 1     # new widgets = empty form
                del st.session_state[done_key]
                st.rerun()
            return

        # --- the form itself ---
        nonce = st.session_state[nonce_key]
        prefix = f"pub_{token}_{nonce}"
        # One random id per drawn form: sending it twice never creates 2 leads.
        sub_key = f"pub_subtoken_{token}_{nonce}"
        st.session_state.setdefault(sub_key, secrets.token_urlsafe(16))

        st.caption("Fields marked * are required.")
        with st.form(f"form_{prefix}"):
            values = render_form_fields(form, key_prefix=prefix)
            submitted = st.form_submit_button("Submit")

        if submitted:
            answers = {f["label"]: values.get(f["id"]) for f in form["fields"]}
            try:
                result = ls.submit_lead(token, answers,
                                        submission_token=st.session_state[sub_key])
            except ls.LeadValidationError as err:
                for problem in err.errors:
                    st.error(problem)
            except ls.LeadError as err:
                st.error(str(err))
            except Exception as err:        # never show technical details
                print(f"[public form] unexpected error: {err!r}")
                st.error("Sorry, something went wrong. Please try again.")
            else:
                st.session_state[done_key] = result
                st.rerun()
