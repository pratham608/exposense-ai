"""Business logic for the dynamic form builder (Phase 3).

No Streamlit code lives here, so everything can be tested on its own.

Data isolation: EVERY function receives business_id and only touches rows
that belong to that business (see the _owned_* helpers). A business owner
can therefore never read or change another business's forms.

How editing works:
  * `forms`, `form_fields`, `field_options` hold the editable WORKING COPY
    (the draft). Every change bumps forms.updated_at.
  * In Phase 4, publishing will freeze this working copy into form_versions.
"""
import re

import config
from database.connection import get_db


class FormError(Exception):
    """Raised with a user-friendly message when something is not allowed."""


# ---------------- constants ----------------
# database value -> label shown to the business owner
FIELD_TYPES = {
    "short_text": "Short text",
    "long_text": "Long text",
    "dropdown": "Dropdown",
    "radio": "Radio buttons",
    "checkbox": "Checkboxes",
    "number": "Number",
    "date": "Date",
}
CHOICE_TYPES = ("dropdown", "radio", "checkbox")   # these fields have options
INTENT_TYPES = ("dropdown", "radio")               # intent = pick exactly one

# Name, phone and email exist on every form and are always required
MANDATORY_FIELDS = [
    ("name", "Customer Name"),
    ("phone", "Phone Number"),
    ("email", "Email Address"),
]
MANDATORY_KEYS = tuple(key for key, _ in MANDATORY_FIELDS)
DEFAULT_INTENT_LABEL = "What are you looking for?"


# ---------------- small helpers ----------------
def _clean(text, what, min_len=1, max_len=100):
    """Trim, collapse repeated spaces and check the length."""
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if not min_len <= len(cleaned) <= max_len:
        raise FormError(f"{what} must be between {min_len} and {max_len} characters.")
    return cleaned


def _clean_options(options):
    """Clean a list of option labels: drop blanks, reject duplicates."""
    result, seen = [], set()
    for raw in options or []:
        label = re.sub(r"\s+", " ", raw or "").strip()
        if not label:
            continue
        if len(label) > 100:
            raise FormError("An option can be at most 100 characters long.")
        if label.casefold() in seen:
            raise FormError(f"Duplicate option: '{label}'.")
        seen.add(label.casefold())
        result.append(label)
    if len(result) > config.MAX_OPTIONS_PER_FIELD:
        raise FormError(f"A field can have at most {config.MAX_OPTIONS_PER_FIELD} options.")
    return result


def _touch(conn, form_id):
    """Remember that the form was edited (Phase 4 uses this to spot unpublished changes)."""
    conn.execute("UPDATE forms SET updated_at = datetime('now') WHERE id = ?", (form_id,))


def _owned_form(conn, business_id, form_id):
    row = conn.execute(
        "SELECT * FROM forms WHERE id = ? AND business_id = ?", (form_id, business_id)
    ).fetchone()
    if row is None:
        raise FormError("Form not found.")
    return row


def _owned_field(conn, business_id, field_id):
    row = conn.execute(
        "SELECT f.* FROM form_fields f JOIN forms fo ON fo.id = f.form_id "
        "WHERE f.id = ? AND fo.business_id = ?", (field_id, business_id)
    ).fetchone()
    if row is None:
        raise FormError("Field not found.")
    return row


def _owned_option(conn, business_id, option_id):
    row = conn.execute(
        "SELECT o.*, f.form_id AS form_id FROM field_options o "
        "JOIN form_fields f ON f.id = o.field_id "
        "JOIN forms fo ON fo.id = f.form_id "
        "WHERE o.id = ? AND fo.business_id = ?", (option_id, business_id)
    ).fetchone()
    if row is None:
        raise FormError("Option not found.")
    return row


def _label_taken(conn, form_id, label, exclude_field_id=None):
    """Field labels must be unique inside a form (answers are stored by label)."""
    rows = conn.execute(
        "SELECT id, label FROM form_fields WHERE form_id = ?", (form_id,)
    ).fetchall()
    return any(r["label"].casefold() == label.casefold()
               and r["id"] != exclude_field_id for r in rows)


def _insert_field(conn, form_id, label, field_type, is_required, system_key, options):
    """Insert one field (+ its options) at the end of the form. Returns field id."""
    count = conn.execute(
        "SELECT COUNT(*) FROM form_fields WHERE form_id = ?", (form_id,)
    ).fetchone()[0]
    if count >= config.MAX_FIELDS_PER_FORM:
        raise FormError(f"A form can have at most {config.MAX_FIELDS_PER_FORM} fields.")
    if _label_taken(conn, form_id, label):
        raise FormError(f"Another field already uses the label '{label}'.")

    next_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM form_fields WHERE form_id = ?",
        (form_id,),
    ).fetchone()[0]
    cur = conn.execute(
        "INSERT INTO form_fields (form_id, label, field_type, is_required, "
        "system_key, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
        (form_id, label, field_type, 1 if is_required else 0, system_key, next_order),
    )
    field_id = cur.lastrowid
    for position, option_label in enumerate(options):
        conn.execute(
            "INSERT INTO field_options (field_id, option_label, sort_order) "
            "VALUES (?, ?, ?)", (field_id, option_label, position),
        )
    return field_id


def _resequence(conn, table, parent_col, parent_id):
    """Renumber sort_order as 0, 1, 2... keeping the current order (closes gaps)."""
    ids = [r["id"] for r in conn.execute(
        f"SELECT id FROM {table} WHERE {parent_col} = ? ORDER BY sort_order, id",
        (parent_id,))]
    for position, row_id in enumerate(ids):
        conn.execute(f"UPDATE {table} SET sort_order = ? WHERE id = ?", (position, row_id))


def _move(conn, table, parent_col, parent_id, item_id, direction):
    """Swap an item with its neighbour and rewrite sort_order as 0, 1, 2..."""
    if direction not in ("up", "down"):
        raise FormError("Invalid direction.")
    ids = [r["id"] for r in conn.execute(
        f"SELECT id FROM {table} WHERE {parent_col} = ? ORDER BY sort_order, id",
        (parent_id,))]
    i = ids.index(item_id)
    j = i - 1 if direction == "up" else i + 1
    if 0 <= j < len(ids):                     # already at the edge -> do nothing
        ids[i], ids[j] = ids[j], ids[i]
    for position, row_id in enumerate(ids):
        conn.execute(f"UPDATE {table} SET sort_order = ? WHERE id = ?", (position, row_id))


def suggested_intent_options(category):
    """Starting intent options for a business category (editable afterwards)."""
    return list(config.INTENT_SUGGESTIONS.get(category, []))


# ---------------- forms ----------------
def create_form(business_id, title, description="", prefill_intent=True,
                intent_options=None, db_path=None):
    """Create a draft form with the 3 mandatory fields (+ optional Intent field)."""
    title = _clean(title, "Form title", 2, 100)
    description = (description or "").strip()[:500]

    with get_db(db_path) as conn:
        biz = conn.execute(
            "SELECT category FROM businesses WHERE id = ?", (business_id,)
        ).fetchone()
        if biz is None:
            raise FormError("Business not found.")

        cur = conn.execute(
            "INSERT INTO forms (business_id, title, description) VALUES (?, ?, ?)",
            (business_id, title, description),
        )
        form_id = cur.lastrowid

        for key, label in MANDATORY_FIELDS:
            _insert_field(conn, form_id, label, "short_text", True, key, [])

        if prefill_intent:
            options = _clean_options(
                intent_options if intent_options is not None
                else suggested_intent_options(biz["category"])
            )
            _insert_field(conn, form_id, DEFAULT_INTENT_LABEL, "dropdown",
                          False, "intent", options)
    return form_id


def list_forms(business_id, db_path=None):
    """All forms of one business, newest edit first."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT f.id, f.title, f.description, f.status, f.created_at, "
            "f.updated_at, "
            "(SELECT COUNT(*) FROM form_fields ff WHERE ff.form_id = f.id) AS field_count "
            "FROM forms f WHERE f.business_id = ? "
            "ORDER BY f.updated_at DESC, f.id DESC", (business_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_form(business_id, form_id, db_path=None):
    """Return a form with its fields (in order) and each field's options."""
    with get_db(db_path) as conn:
        form = dict(_owned_form(conn, business_id, form_id))
        fields = [dict(r) for r in conn.execute(
            "SELECT * FROM form_fields WHERE form_id = ? ORDER BY sort_order, id",
            (form_id,))]
        options = conn.execute(
            "SELECT o.* FROM field_options o JOIN form_fields f ON f.id = o.field_id "
            "WHERE f.form_id = ? ORDER BY o.sort_order, o.id", (form_id,)).fetchall()

    by_field = {}
    for opt in options:
        by_field.setdefault(opt["field_id"], []).append(dict(opt))
    for field in fields:
        field["is_required"] = bool(field["is_required"])
        field["options"] = by_field.get(field["id"], [])
    form["fields"] = fields
    return form


def update_form_details(business_id, form_id, title, description="", db_path=None):
    title = _clean(title, "Form title", 2, 100)
    with get_db(db_path) as conn:
        _owned_form(conn, business_id, form_id)
        conn.execute("UPDATE forms SET title = ?, description = ? WHERE id = ?",
                     (title, (description or "").strip()[:500], form_id))
        _touch(conn, form_id)


def delete_form(business_id, form_id, db_path=None):
    """Delete a draft that was never published (published forms keep their leads)."""
    with get_db(db_path) as conn:
        form = _owned_form(conn, business_id, form_id)
        published_before = conn.execute(
            "SELECT COUNT(*) FROM form_versions WHERE form_id = ?", (form_id,)
        ).fetchone()[0]
        if form["status"] != "draft" or published_before:
            raise FormError("A form that has been published cannot be deleted, "
                            "because its leads depend on it.")
        conn.execute("DELETE FROM forms WHERE id = ?", (form_id,))


# ---------------- fields ----------------
def add_field(business_id, form_id, label, field_type, is_required=False,
              options=None, db_path=None):
    """Add a custom field to the end of the form."""
    if field_type not in FIELD_TYPES:
        raise FormError("Unknown field type.")
    label = _clean(label, "Field label")
    options = _clean_options(options) if field_type in CHOICE_TYPES else []
    with get_db(db_path) as conn:
        _owned_form(conn, business_id, form_id)
        field_id = _insert_field(conn, form_id, label, field_type,
                                 is_required, None, options)
        _touch(conn, form_id)
    return field_id


def add_intent_field(business_id, form_id, label=DEFAULT_INTENT_LABEL,
                     field_type="dropdown", options=None, is_required=False,
                     db_path=None):
    """Add the (single) Intent field with the owner's own options."""
    if field_type not in INTENT_TYPES:
        raise FormError("Intent must be a Dropdown or Radio buttons field.")
    label = _clean(label, "Field label")
    options = _clean_options(options)
    with get_db(db_path) as conn:
        _owned_form(conn, business_id, form_id)
        exists = conn.execute(
            "SELECT 1 FROM form_fields WHERE form_id = ? AND system_key = 'intent'",
            (form_id,)).fetchone()
        if exists:
            raise FormError("This form already has an Intent field.")
        field_id = _insert_field(conn, form_id, label, field_type,
                                 is_required, "intent", options)
        _touch(conn, form_id)
    return field_id


def update_field(business_id, field_id, label=None, field_type=None,
                 is_required=None, db_path=None):
    """Change a field. Arguments left as None stay unchanged."""
    with get_db(db_path) as conn:
        field = _owned_field(conn, business_id, field_id)
        key = field["system_key"]
        updates = {}

        if label is not None:
            new_label = _clean(label, "Field label")
            if _label_taken(conn, field["form_id"], new_label, field["id"]):
                raise FormError(f"Another field already uses the label '{new_label}'.")
            updates["label"] = new_label

        if field_type is not None and field_type != field["field_type"]:
            if field_type not in FIELD_TYPES:
                raise FormError("Unknown field type.")
            if key in MANDATORY_KEYS:
                raise FormError("The type of a mandatory field cannot be changed.")
            if key == "intent" and field_type not in INTENT_TYPES:
                raise FormError("Intent must be a Dropdown or Radio buttons field.")
            updates["field_type"] = field_type

        if is_required is not None and bool(is_required) != bool(field["is_required"]):
            if key in MANDATORY_KEYS:
                raise FormError("Name, phone and email are always required.")
            updates["is_required"] = 1 if is_required else 0

        if updates:
            # column names come from the fixed dict above, never from user input
            set_sql = ", ".join(f"{col} = ?" for col in updates)
            conn.execute(f"UPDATE form_fields SET {set_sql} WHERE id = ?",
                         (*updates.values(), field_id))
            _touch(conn, field["form_id"])


def delete_field(business_id, field_id, db_path=None):
    with get_db(db_path) as conn:
        field = _owned_field(conn, business_id, field_id)
        if field["system_key"] in MANDATORY_KEYS:
            raise FormError("Name, phone and email are mandatory and cannot be removed.")
        conn.execute("DELETE FROM form_fields WHERE id = ?", (field_id,))
        _resequence(conn, "form_fields", "form_id", field["form_id"])
        _touch(conn, field["form_id"])


def move_field(business_id, field_id, direction, db_path=None):
    """direction is 'up' or 'down'."""
    with get_db(db_path) as conn:
        field = _owned_field(conn, business_id, field_id)
        _move(conn, "form_fields", "form_id", field["form_id"], field_id, direction)
        _touch(conn, field["form_id"])


# ---------------- options ----------------
def add_option(business_id, field_id, label, db_path=None):
    label = _clean(label, "Option")
    with get_db(db_path) as conn:
        field = _owned_field(conn, business_id, field_id)
        if field["field_type"] not in CHOICE_TYPES:
            raise FormError("Only Dropdown, Radio and Checkbox fields have options.")
        existing = [r["option_label"] for r in conn.execute(
            "SELECT option_label FROM field_options WHERE field_id = ?", (field_id,))]
        if label.casefold() in (e.casefold() for e in existing):
            raise FormError(f"The option '{label}' already exists.")
        if len(existing) >= config.MAX_OPTIONS_PER_FIELD:
            raise FormError(f"A field can have at most {config.MAX_OPTIONS_PER_FIELD} options.")
        next_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM field_options WHERE field_id = ?",
            (field_id,)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO field_options (field_id, option_label, sort_order) VALUES (?, ?, ?)",
            (field_id, label, next_order))
        _touch(conn, field["form_id"])
    return cur.lastrowid


def update_option(business_id, option_id, label, db_path=None):
    label = _clean(label, "Option")
    with get_db(db_path) as conn:
        option = _owned_option(conn, business_id, option_id)
        others = [r["option_label"] for r in conn.execute(
            "SELECT option_label FROM field_options WHERE field_id = ? AND id != ?",
            (option["field_id"], option_id))]
        if label.casefold() in (o.casefold() for o in others):
            raise FormError(f"The option '{label}' already exists.")
        conn.execute("UPDATE field_options SET option_label = ? WHERE id = ?",
                     (label, option_id))
        _touch(conn, option["form_id"])


def delete_option(business_id, option_id, db_path=None):
    with get_db(db_path) as conn:
        option = _owned_option(conn, business_id, option_id)
        conn.execute("DELETE FROM field_options WHERE id = ?", (option_id,))
        _resequence(conn, "field_options", "field_id", option["field_id"])
        _touch(conn, option["form_id"])


def move_option(business_id, option_id, direction, db_path=None):
    with get_db(db_path) as conn:
        option = _owned_option(conn, business_id, option_id)
        _move(conn, "field_options", "field_id", option["field_id"], option_id, direction)
        _touch(conn, option["form_id"])


# ---------------- publish check (used by Phase 4) ----------------
def validate_for_publish(form):
    """Check a form (the dict from get_form). Returns {'errors': [...], 'warnings': [...]}.

    errors   -> must be fixed before publishing
    warnings -> allowed, but the owner should know
    """
    errors, warnings = [], []
    if len(form["title"].strip()) < 2:
        errors.append("The form needs a title.")

    for field in form["fields"]:
        if field["field_type"] in CHOICE_TYPES:
            minimum = 1 if field["field_type"] == "checkbox" else 2
            count = len(field["options"])
            if count < minimum:
                errors.append(
                    f"'{field['label']}' needs at least {minimum} option(s) "
                    f"(it has {count}).")

    if not any(f["system_key"] == "intent" for f in form["fields"]):
        warnings.append(
            "This form has no Intent field. AI lead insights work best when "
            "customers choose their purpose.")
    return {"errors": errors, "warnings": warnings}
