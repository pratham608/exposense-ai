"""Lead capture (Phase 5).

No Streamlit code lives here, so everything can be tested on its own.

How a submission is handled
---------------------------
1. The scanned token is looked up (publish_service.resolve_token). That
   gives the business, the form and the FROZEN snapshot of the form the
   customer was shown.
2. The form must be live (QR not outdated, form not archived).
3. Every answer is validated against the snapshot (required fields, valid
   options, phone/email format, numbers, dates).
4. Accidental duplicates are blocked in two ways:
     a) submission_token: a random value created when the form is drawn.
        Sending the same token twice (double click) never creates a 2nd lead.
     b) soft check: same form version + same phone + same email within
        config.DUPLICATE_WINDOW_MINUTES (e.g. the customer refreshed the page).
5. The lead and its custom answers are saved in ONE transaction.

The business_id is NEVER taken from the customer's browser. It always comes
from the database, through the token, so a customer cannot send a lead to a
different business.
"""
import math
import re
import sqlite3
from datetime import date, datetime, timedelta

import config
from database.connection import get_db
from services import publish_service as ps
from utils.rate_limit import RateLimiter
from utils.security import is_valid_email, normalize_email, normalize_phone

_SUBMISSION_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{16,64}$")
_CHOICE_SINGLE = ("dropdown", "radio")

# Allowed values (the same lists are enforced by CHECK rules in the database)
LEAD_STATUSES = ["New", "Contacted", "Follow-up", "Converted", "Lost"]
FOLLOW_UP_STATUSES = ["Pending", "Done", "Not Needed"]
CATEGORIES = ["Hot", "Warm", "Cold"]
NOT_SCORED = "Not scored"          # filter value for leads without AI results

# Stored timestamps are UTC; this SQL turns them into local time (IST).
_LOCAL_TS = (f"datetime(l.created_at, "
             f"'{int(config.TIMEZONE_OFFSET_MINUTES):+d} minutes')")

# Sorting: only these columns are allowed (never trust a column name from the
# browser, that would be an SQL-injection hole).
SORT_COLUMNS = {
    "Date Added": "l.created_at",
    "Customer Name": "lower(l.customer_name)",
    "Intent": "lower(l.selected_intent)",
    "Lead Score": "i.lead_score",
    "Conversion Probability": "i.conversion_probability",
    "Status": "l.status",
    "Follow-up Status": "l.follow_up_status",
}

# Newest AI result of each lead (Phase 7 adds rows to lead_ai_insights)
_LATEST_INSIGHT_JOIN = ("LEFT JOIN lead_ai_insights i ON i.id = "
                        "(SELECT MAX(id) FROM lead_ai_insights WHERE lead_id = l.id)")


# Phase 10: limit submissions per form (spam / WhatsApp flooding protection)
_submit_limiter = RateLimiter(config.PUBLIC_SUBMIT_LIMIT,
                              config.PUBLIC_SUBMIT_WINDOW_SECONDS)


class LeadError(Exception):
    """Raised with a user-friendly message (invalid link, closed form...)."""


class LeadValidationError(LeadError):
    """The customer's answers have problems. `.errors` lists all of them."""

    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__(" ".join(self.errors))


def _auto_analyze(business_id, lead_id, db_path=None):
    """Score a lead with the AI (Phase 7). Never raises: a problem in the AI
    part must not stop a customer's submission or the owner's update."""
    if not config.AUTO_ANALYZE_LEADS:
        return
    try:
        from services import ai_service      # imported here to avoid a circular import
        ai_service.analyze_lead(business_id, lead_id, db_path=db_path)
    except Exception as err:
        print(f"[ai] analysis skipped for lead {lead_id}: {err!r}")


def _auto_notify(business_id, lead_id, db_path=None):
    """WhatsApp notification for the business owner (Phase 9). Never raises."""
    if not config.NOTIFY_NEW_LEADS:
        return
    try:
        from services import notification_service   # imported here: avoids circular import
        notification_service.notify_new_lead(business_id, lead_id, db_path=db_path)
    except Exception as err:
        print(f"[notify] skipped for lead {lead_id}: {err!r}")


# ---------------- validation of single answers ----------------
def _collapse(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _answer_to_text(field, value, errors):
    """Check one answer and return it as clean text ('' = left empty)."""
    label, ftype, options = field["label"], field["type"], field["options"]

    if ftype == "short_text":
        text = _collapse(str(value or ""))
        if len(text) > config.MAX_SHORT_TEXT_LENGTH:
            errors.append(f"'{label}' is too long "
                          f"(maximum {config.MAX_SHORT_TEXT_LENGTH} characters).")
        return text

    if ftype == "long_text":
        text = str(value or "").strip()
        if len(text) > config.MAX_LONG_TEXT_LENGTH:
            errors.append(f"'{label}' is too long "
                          f"(maximum {config.MAX_LONG_TEXT_LENGTH} characters).")
        return text

    if ftype in _CHOICE_SINGLE:
        text = str(value or "").strip()
        if text and text not in options:
            errors.append(f"Please choose a valid option for '{label}'.")
            return ""
        return text

    if ftype == "checkbox":
        chosen = value if isinstance(value, (list, tuple, set)) else []
        if any(item not in options for item in chosen):
            errors.append(f"Please choose valid options for '{label}'.")
            return ""
        # keep the order in which the owner arranged the options
        return ", ".join(opt for opt in options if opt in chosen)

    if ftype == "number":
        if value is None or str(value).strip() == "":
            return ""
        try:
            number = float(value)
        except (TypeError, ValueError):
            errors.append(f"'{label}' must be a number.")
            return ""
        if not math.isfinite(number) or abs(number) > 1e15:
            errors.append(f"'{label}' is not a valid number.")
            return ""
        return str(int(number)) if number.is_integer() else repr(number)

    if ftype == "date":
        if value is None or str(value).strip() == "":
            return ""
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        try:
            return date.fromisoformat(str(value).strip()).isoformat()
        except ValueError:
            errors.append(f"'{label}' must be a valid date.")
            return ""

    errors.append(f"'{label}' has an unsupported field type.")
    return ""


def validate_submission(snapshot, answers):
    """Validate answers against a form snapshot.

    answers: {field label: value}  (labels are unique inside a form)
    Returns {"name", "phone", "email", "intent", "responses": [(label, text)]}
    or raises LeadValidationError listing EVERY problem at once.
    """
    errors = []
    system = {}          # name / phone / email / intent text
    responses = []       # custom fields (everything that is not a system field)

    for field in snapshot["fields"]:
        label = field["label"]
        key = field["key"]
        text = _answer_to_text(field, answers.get(label), errors)

        must_have = field["required"] or key in ("name", "phone", "email")
        if not text and must_have:
            errors.append(f"'{label}' is required.")
            continue
        if not text:
            continue                       # optional and left empty

        if key == "name":
            if len(text) < 2 or len(text) > 100:
                errors.append("Name must be between 2 and 100 characters.")
                continue
        elif key == "phone":
            try:
                text = normalize_phone(text)
            except ValueError as err:
                errors.append(str(err))
                continue
        elif key == "email":
            text = normalize_email(text)
            if not is_valid_email(text):
                errors.append("Please enter a valid email address.")
                continue

        if key in ("name", "phone", "email", "intent"):
            system[key] = text
        else:
            responses.append((label, text))

    for key in ("name", "phone", "email"):
        if key not in system and not errors:
            # The form itself is broken (should be impossible for published forms)
            errors.append("This form is missing a required field. "
                          "Please contact the business.")
            break

    if errors:
        raise LeadValidationError(errors)

    return {"name": system["name"], "phone": system["phone"],
            "email": system["email"], "intent": system.get("intent"),
            "responses": responses}


# ---------------- saving ----------------
def _clean_submission_token(token):
    """Only accept a well-formed random token; anything else is ignored."""
    return token if token and _SUBMISSION_TOKEN_RE.match(token) else None


def _find_duplicate(conn, version_id, clean, submission_token):
    """Return the id of an earlier identical lead, or None."""
    if submission_token:
        row = conn.execute(
            "SELECT id, form_version_id FROM leads WHERE submission_token = ?",
            (submission_token,)).fetchone()
        if row is not None:
            if row["form_version_id"] != version_id:
                # A token must never be reused on another form
                raise LeadError("This submission could not be accepted.")
            return row["id"]

    row = conn.execute(
        "SELECT id FROM leads WHERE form_version_id = ? AND phone = ? "
        "AND lower(email) = ? AND created_at >= datetime('now', ?) "
        "ORDER BY id DESC LIMIT 1",
        (version_id, clean["phone"], clean["email"],
         f"-{int(config.DUPLICATE_WINDOW_MINUTES)} minutes")).fetchone()
    return row["id"] if row else None


def submit_lead(token, answers, submission_token=None, db_path=None):
    """Save a customer's submission as a new lead.

    token             the public token from the QR code URL
    answers           {field label: value}
    submission_token  random value made when the form was drawn (blocks
                      double submits)

    Returns {"lead_id", "duplicate", "customer_name", "business_name"}.
    duplicate=True means nothing new was saved: the earlier lead was kept.
    """
    info = ps.resolve_token(token, db_path=db_path)
    if info is None:
        raise LeadError("This enquiry link is not valid.")
    if not info["is_live"]:
        raise LeadError("This enquiry form is no longer accepting responses. "
                        "Please ask the business for their latest QR code.")

    if not _submit_limiter.allow(token):
        raise LeadError("Too many submissions are arriving for this form right now. "
                        "Please try again in a few minutes.")

    submission_token = _clean_submission_token(submission_token)
    clean = validate_submission(info["snapshot"], answers or {})

    def result(lead_id, duplicate):
        return {"lead_id": lead_id, "duplicate": duplicate,
                "customer_name": clean["name"],
                "business_name": info["business_name"]}

    try:
        with get_db(db_path) as conn:        # one transaction: all or nothing
            existing = _find_duplicate(conn, info["version_id"], clean,
                                       submission_token)
            if existing is not None:
                return result(existing, True)

            cur = conn.execute(
                "INSERT INTO leads (business_id, form_id, form_version_id, "
                "customer_name, phone, email, selected_intent, source, "
                "submission_token) VALUES (?, ?, ?, ?, ?, ?, ?, 'QR Code', ?)",
                (info["business_id"], info["form_id"], info["version_id"],
                 clean["name"], clean["phone"], clean["email"],
                 clean["intent"], submission_token))
            lead_id = cur.lastrowid
            for label, answer in clean["responses"]:
                conn.execute(
                    "INSERT INTO lead_responses (lead_id, field_label, answer) "
                    "VALUES (?, ?, ?)", (lead_id, label, answer))
    except sqlite3.IntegrityError:
        # Two identical requests arrived at the same moment: keep the first.
        with get_db(db_path) as conn:
            existing = _find_duplicate(conn, info["version_id"], clean,
                                       submission_token)
        if existing is None:
            raise
        return result(existing, True)

    # Only NEW leads reach this point (duplicates returned above), so a customer
    # who double-clicks never causes a second notification.
    _auto_analyze(info["business_id"], lead_id, db_path)
    _auto_notify(info["business_id"], lead_id, db_path)
    return result(lead_id, False)


# ---------------- reading (always filtered by business_id) ----------------
def count_leads(business_id, db_path=None):
    with get_db(db_path) as conn:
        return conn.execute("SELECT COUNT(*) FROM leads WHERE business_id = ?",
                            (business_id,)).fetchone()[0]


def list_recent_leads(business_id, limit=10, db_path=None):
    """Newest leads of ONE business (the full dashboard comes in Phase 6)."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT l.id, l.customer_name, l.phone, l.email, l.selected_intent, "
            "l.status, l.follow_up_status, l.created_at, f.title AS form_title "
            "FROM leads l JOIN forms f ON f.id = l.form_id "
            "WHERE l.business_id = ? ORDER BY l.created_at DESC, l.id DESC LIMIT ?",
            (business_id, int(limit))).fetchall()
    return [dict(r) for r in rows]


def get_lead(business_id, lead_id, db_path=None):
    """One lead with its custom answers and newest AI result. Raises LeadError
    if it is not this business's lead (one business can never open another's)."""
    with get_db(db_path) as conn:
        lead = conn.execute(
            f"SELECT l.*, {_LOCAL_TS} AS created_local, "
            "f.title AS form_title, v.version_number "
            "FROM leads l JOIN forms f ON f.id = l.form_id "
            "JOIN form_versions v ON v.id = l.form_version_id "
            "WHERE l.id = ? AND l.business_id = ?",
            (lead_id, business_id)).fetchone()
        if lead is None:
            raise LeadError("Lead not found.")
        answers = conn.execute(
            "SELECT field_label, answer FROM lead_responses "
            "WHERE lead_id = ? ORDER BY id", (lead_id,)).fetchall()
        insight = conn.execute(
            "SELECT * FROM lead_ai_insights WHERE lead_id = ? "
            "ORDER BY id DESC LIMIT 1", (lead_id,)).fetchone()
    data = dict(lead)
    data["responses"] = [(a["field_label"], a["answer"]) for a in answers]
    data["insight"] = dict(insight) if insight else None
    return data


def to_local_str(utc_text):
    """'2026-11-20 10:00:00' (UTC) -> same format in local time (IST)."""
    moment = datetime.strptime(utc_text, "%Y-%m-%d %H:%M:%S")
    return (moment + timedelta(minutes=config.TIMEZONE_OFFSET_MINUTES)
            ).strftime("%Y-%m-%d %H:%M:%S")


# =====================================================================
# Phase 6: dashboard queries
# =====================================================================
def _like_escape(text):
    """Make % and _ typed by the user match literally in a LIKE search."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _check_values(values, allowed, what):
    for value in values or []:
        if value not in allowed:
            raise LeadError(f"Invalid {what}: {value}")


def _build_where(business_id, search, categories, intents, statuses,
                 follow_ups, date_from, date_to):
    """Build the WHERE part of the lead list. Returns (sql, params)."""
    _check_values(categories, CATEGORIES + [NOT_SCORED], "category")
    _check_values(statuses, LEAD_STATUSES, "status")
    _check_values(follow_ups, FOLLOW_UP_STATUSES, "follow-up status")

    where = ["l.business_id = ?"]            # isolation: ALWAYS present
    params = [business_id]

    search = _collapse(search)
    if search:
        like = f"%{_like_escape(search)}%"
        columns = ["l.customer_name", "l.phone", "l.email", "l.selected_intent"]
        clauses = [f"{c} LIKE ? ESCAPE '\\'" for c in columns]
        params += [like] * len(columns)
        digits = re.sub(r"[\s\-().]", "", search)       # '98765 43210' -> digits
        if digits and digits != search:
            clauses.append("l.phone LIKE ? ESCAPE '\\'")
            params.append(f"%{_like_escape(digits)}%")
        where.append("(" + " OR ".join(clauses) + ")")

    if categories:
        real = [c for c in categories if c != NOT_SCORED]
        parts = []
        if real:
            parts.append(f"i.lead_category IN ({','.join('?' * len(real))})")
            params += real
        if NOT_SCORED in categories:
            parts.append("i.lead_category IS NULL")
        where.append("(" + " OR ".join(parts) + ")")
    if intents:
        where.append(f"l.selected_intent IN ({','.join('?' * len(intents))})")
        params += list(intents)
    if statuses:
        where.append(f"l.status IN ({','.join('?' * len(statuses))})")
        params += list(statuses)
    if follow_ups:
        where.append(f"l.follow_up_status IN ({','.join('?' * len(follow_ups))})")
        params += list(follow_ups)
    if date_from:
        where.append(f"date({_LOCAL_TS}) >= ?")
        params.append(date_from.isoformat())
    if date_to:
        where.append(f"date({_LOCAL_TS}) <= ?")
        params.append(date_to.isoformat())
    return " AND ".join(where), params


def search_leads(business_id, search="", categories=None, intents=None,
                 statuses=None, follow_ups=None, date_from=None, date_to=None,
                 sort_by="Date Added", descending=True, page=1, page_size=None,
                 db_path=None):
    """Search / filter / sort the leads of ONE business.

    page_size=None returns every matching row (used for the CSV export).
    Returns {"rows": [dict, ...], "total": number of matching leads}.
    """
    if sort_by not in SORT_COLUMNS:
        raise LeadError(f"Cannot sort by: {sort_by}")
    where, params = _build_where(business_id, search, categories, intents,
                                 statuses, follow_ups, date_from, date_to)
    column = SORT_COLUMNS[sort_by]
    direction = "DESC" if descending else "ASC"
    # empty scores always go last; ties are broken by newest lead first
    order = f"({column} IS NULL), {column} {direction}, l.id DESC"

    base = ("FROM leads l JOIN forms f ON f.id = l.form_id "
            f"{_LATEST_INSIGHT_JOIN} WHERE {where}")
    sql = (f"SELECT l.id, l.customer_name, l.phone, l.email, l.selected_intent, "
           f"l.status, l.follow_up_status, l.follow_up_date, l.source, "
           f"f.title AS form_title, {_LOCAL_TS} AS created_local, "
           f"i.lead_score, i.lead_category, i.conversion_probability, "
           f"i.next_best_action {base} "
           f"ORDER BY {order}")
    query_params = list(params)
    if page_size:
        sql += " LIMIT ? OFFSET ?"
        query_params += [int(page_size), (max(int(page), 1) - 1) * int(page_size)]

    with get_db(db_path) as conn:
        total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
        rows = conn.execute(sql, query_params).fetchall()
    return {"rows": [dict(r) for r in rows], "total": total}


def get_overview(business_id, db_path=None):
    """Numbers for the dashboard cards, all counted from real database rows.

    Hot/Warm/Cold come from the AI results (Phase 7). Until a lead has been
    scored it counts as 'unscored', it is never guessed.
    pending_follow_ups = follow-up status 'Pending' on leads that are not yet
    Converted or Lost.
    """
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total, "
            "SUM(i.lead_category = 'Hot') AS hot, "
            "SUM(i.lead_category = 'Warm') AS warm, "
            "SUM(i.lead_category = 'Cold') AS cold, "
            "SUM(i.lead_category IS NULL) AS unscored, "
            "SUM(l.status = 'New') AS new, "
            "SUM(l.follow_up_status = 'Pending' "
            "    AND l.status NOT IN ('Converted', 'Lost')) AS pending "
            f"FROM leads l {_LATEST_INSIGHT_JOIN} WHERE l.business_id = ?",
            (business_id,)).fetchone()
    return {"total": row["total"] or 0, "hot": row["hot"] or 0,
            "warm": row["warm"] or 0, "cold": row["cold"] or 0,
            "unscored": row["unscored"] or 0, "new": row["new"] or 0,
            "pending_follow_ups": row["pending"] or 0}


def count_needs_analysis(business_id, db_path=None):
    """Leads with no AI result yet, or whose newest result has no next best
    action (analysed before Phase 8). Used to enable the 'Analyse' button."""
    with get_db(db_path) as conn:
        return conn.execute(
            f"SELECT COUNT(*) FROM leads l {_LATEST_INSIGHT_JOIN} "
            "WHERE l.business_id = ? AND COALESCE(i.next_best_action, '') = ''",
            (business_id,)).fetchone()[0]


def get_action_summary(business_id, db_path=None):
    """How many OPEN leads (not Converted / Lost) wait for each recommended action.

    Phase 8. Counted from the newest AI result of each lead. Returns a list of
    (action, count) with the largest group first.
    """
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT i.next_best_action AS action, COUNT(*) AS n "
            f"FROM leads l {_LATEST_INSIGHT_JOIN} "
            "WHERE l.business_id = ? AND l.status NOT IN ('Converted', 'Lost') "
            "AND COALESCE(i.next_best_action, '') != '' "
            "GROUP BY i.next_best_action ORDER BY n DESC, action",
            (business_id,)).fetchall()
    return [(r["action"], r["n"]) for r in rows]


def list_intents(business_id, db_path=None):
    """Distinct intents this business's customers selected (for the filter)."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT selected_intent FROM leads "
            "WHERE business_id = ? AND selected_intent IS NOT NULL "
            "ORDER BY lower(selected_intent)", (business_id,)).fetchall()
    return [r[0] for r in rows]


# =====================================================================
# Phase 6: updating a lead + internal notes
# =====================================================================
def update_lead(business_id, lead_id, status, follow_up_status,
                follow_up_date=None, db_path=None):
    """Change the status / follow-up of one of this business's leads."""
    if status not in LEAD_STATUSES:
        raise LeadError("Invalid lead status.")
    if follow_up_status not in FOLLOW_UP_STATUSES:
        raise LeadError("Invalid follow-up status.")
    if isinstance(follow_up_date, datetime):
        follow_up_date = follow_up_date.date()
    if isinstance(follow_up_date, date):
        follow_up_date = follow_up_date.isoformat()
    elif follow_up_date in (None, ""):
        follow_up_date = None
    else:
        try:
            follow_up_date = date.fromisoformat(str(follow_up_date)).isoformat()
        except ValueError:
            raise LeadError("Follow-up date is not a valid date.")

    with get_db(db_path) as conn:
        cur = conn.execute(
            "UPDATE leads SET status = ?, follow_up_status = ?, follow_up_date = ? "
            "WHERE id = ? AND business_id = ?",
            (status, follow_up_status, follow_up_date, lead_id, business_id))
        if cur.rowcount == 0:
            raise LeadError("Lead not found.")
    _auto_analyze(business_id, lead_id, db_path)     # status feeds the AI score


def add_note(business_id, lead_id, text, db_path=None):
    """Add an internal note (the customer never sees it)."""
    text = (text or "").strip()
    if not text:
        raise LeadError("Please write something in the note.")
    if len(text) > config.MAX_NOTE_LENGTH:
        raise LeadError(f"Note is too long (maximum {config.MAX_NOTE_LENGTH} characters).")
    with get_db(db_path) as conn:
        owned = conn.execute("SELECT 1 FROM leads WHERE id = ? AND business_id = ?",
                             (lead_id, business_id)).fetchone()
        if owned is None:
            raise LeadError("Lead not found.")
        cur = conn.execute("INSERT INTO lead_notes (lead_id, note_text) VALUES (?, ?)",
                           (lead_id, text))
        note_id = cur.lastrowid
    _auto_analyze(business_id, lead_id, db_path)     # notes feed the NLP analysis
    return note_id


def list_notes(business_id, lead_id, db_path=None):
    """Notes of one lead, newest first (empty list if it is not your lead)."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT n.id, n.note_text, "
            f"datetime(n.created_at, '{int(config.TIMEZONE_OFFSET_MINUTES):+d} minutes') "
            "AS created_local "
            "FROM lead_notes n JOIN leads l ON l.id = n.lead_id "
            "WHERE n.lead_id = ? AND l.business_id = ? "
            "ORDER BY n.id DESC", (lead_id, business_id)).fetchall()
    return [dict(r) for r in rows]


def delete_note(business_id, note_id, db_path=None):
    with get_db(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM lead_notes WHERE id = ? AND lead_id IN "
            "(SELECT id FROM leads WHERE business_id = ?)", (note_id, business_id))
        if cur.rowcount == 0:
            raise LeadError("Note not found.")
