"""Publishing, form versions and QR codes (Phase 4).

How it works
------------
* The builder edits a WORKING COPY of the form (forms / form_fields / ...).
* Publishing FREEZES that copy into `form_versions.schema_json` and creates
  a new random public token + QR code for it.
* The public customer form (Phase 5) is built from the frozen snapshot, so
  editing the draft never changes what customers see until you republish.
* Republishing makes a NEW version + NEW QR code and marks the older
  version/QR as outdated (is_active = 0). Old leads keep pointing at the
  exact version they were submitted on.

The QR code only contains a random token. The token is looked up in the
database (resolve_token) to find the right business and form, so a QR
code can never point to someone else's form.
"""
import json
import re
import secrets
from pathlib import Path

import config
from database.connection import get_db
from services import form_service as fs
from services.form_service import CHOICE_TYPES, FormError
from utils.qr_utils import make_qr_png


class PublishError(FormError):
    """Raised with a user-friendly message when publishing is not possible."""


# ---------------- snapshot ----------------
def build_snapshot(form):
    """Reduce a form (dict from get_form) to the content customers will see."""
    return {
        "title": form["title"],
        "description": form["description"] or "",
        "fields": [
            {
                "label": f["label"],
                "type": f["field_type"],
                "required": bool(f["is_required"]),
                "key": f["system_key"],
                "options": ([o["option_label"] for o in f["options"]]
                            if f["field_type"] in CHOICE_TYPES else []),
            }
            for f in form["fields"]
        ],
    }


def snapshot_to_form(snapshot):
    """Turn a stored snapshot back into the dict shape the form renderer expects."""
    fields = []
    for i, f in enumerate(snapshot["fields"], start=1):
        fields.append({
            "id": i,
            "label": f["label"],
            "field_type": f["type"],
            "is_required": f["required"],
            "system_key": f["key"],
            "options": [{"id": j, "option_label": label}
                        for j, label in enumerate(f["options"], start=1)],
        })
    return {"title": snapshot["title"], "description": snapshot["description"],
            "fields": fields}


# ---------------- helpers ----------------
def _new_token(conn):
    """A random, unguessable, URL-safe token that is not used yet."""
    while True:
        token = secrets.token_urlsafe(8)
        if not conn.execute("SELECT 1 FROM form_versions WHERE public_token = ?",
                            (token,)).fetchone():
            return token


def _qr_path(filename, qr_dir=None):
    return Path(qr_dir or config.QR_DIR) / filename


def _active_version(conn, form_id):
    return conn.execute(
        "SELECT * FROM form_versions WHERE form_id = ? AND is_active = 1", (form_id,)
    ).fetchone()


# ---------------- publish ----------------
def publish_form(business_id, form_id, base_url=None, qr_dir=None, db_path=None):
    """Publish the current draft as a new version with its own QR code."""
    form = fs.get_form(business_id, form_id, db_path=db_path)   # also checks ownership
    problems = fs.validate_for_publish(form)["errors"]
    if problems:
        raise PublishError("Fix these first: " + " ".join(problems))

    snapshot = build_snapshot(form)
    base = (base_url or config.APP_BASE_URL).rstrip("/")
    created_file = None
    try:
        with get_db(db_path) as conn:      # one transaction: all or nothing
            active = _active_version(conn, form_id)
            if active and json.loads(active["schema_json"]) == snapshot:
                active_url = conn.execute(
                    "SELECT qr_url FROM qr_codes WHERE form_version_id = ?",
                    (active["id"],)).fetchone()["qr_url"]
                # Same content AND same web address -> nothing to do.
                # (A changed APP_BASE_URL is a valid reason to republish.)
                if active_url.startswith(f"{base}/?form="):
                    raise PublishError(
                        "Nothing has changed since the last published version, so "
                        "there is nothing new to publish. Your current QR code is "
                        "still valid.")

            version_number = conn.execute(
                "SELECT COALESCE(MAX(version_number), 0) + 1 FROM form_versions "
                "WHERE form_id = ?", (form_id,)).fetchone()[0]
            token = _new_token(conn)

            # old version + old QR become outdated
            conn.execute(
                "UPDATE qr_codes SET is_active = 0 WHERE form_version_id IN "
                "(SELECT id FROM form_versions WHERE form_id = ?)", (form_id,))
            conn.execute("UPDATE form_versions SET is_active = 0 WHERE form_id = ?",
                         (form_id,))

            cur = conn.execute(
                "INSERT INTO form_versions (form_id, version_number, schema_json, "
                "public_token, is_active) VALUES (?, ?, ?, ?, 1)",
                (form_id, version_number,
                 json.dumps(snapshot, ensure_ascii=False, sort_keys=True), token))
            version_id = cur.lastrowid

            url = f"{base}/?form={token}"
            filename = f"form{form_id}_v{version_number}_{token}.png"
            conn.execute(
                "INSERT INTO qr_codes (form_version_id, qr_url, image_path, is_active) "
                "VALUES (?, ?, ?, 1)", (version_id, url, filename))
            conn.execute("UPDATE forms SET status = 'published' WHERE id = ?", (form_id,))

            # Create the PNG last. If this fails, the database change is rolled back.
            created_file = _qr_path(filename, qr_dir)
            make_qr_png(url, created_file)
    except Exception:
        if created_file is not None and created_file.exists():
            created_file.unlink()          # do not leave an orphan image behind
        raise

    return {"version_id": version_id, "version_number": version_number,
            "token": token, "qr_url": url, "image_filename": filename}


def archive_form(business_id, form_id, db_path=None):
    """Stop accepting enquiries: the QR code is switched off, leads are kept."""
    with get_db(db_path) as conn:
        form = fs._owned_form(conn, business_id, form_id)
        if form["status"] != "published":
            raise PublishError("Only a published form can be archived.")
        conn.execute(
            "UPDATE qr_codes SET is_active = 0 WHERE form_version_id IN "
            "(SELECT id FROM form_versions WHERE form_id = ?)", (form_id,))
        conn.execute("UPDATE form_versions SET is_active = 0 WHERE form_id = ?", (form_id,))
        conn.execute("UPDATE forms SET status = 'archived' WHERE id = ?", (form_id,))


# ---------------- reading ----------------
def get_publish_status(business_id, form_id, base_url=None, db_path=None):
    """Is the form live? Does the draft differ from the live version?

    url_outdated is True when the live QR code points to a different web
    address than the current APP_BASE_URL (for example you moved from
    localhost to a real domain), so a fresh QR code is needed.
    """
    form = fs.get_form(business_id, form_id, db_path=db_path)
    base = (base_url or config.APP_BASE_URL).rstrip("/")
    with get_db(db_path) as conn:
        active = _active_version(conn, form_id)
        count = conn.execute("SELECT COUNT(*) FROM form_versions WHERE form_id = ?",
                             (form_id,)).fetchone()[0]
        active_url = None
        if active is not None:
            active_url = conn.execute(
                "SELECT qr_url FROM qr_codes WHERE form_version_id = ?",
                (active["id"],)).fetchone()["qr_url"]
    live = active is not None
    changed = (not live) or json.loads(active["schema_json"]) != build_snapshot(form)
    return {
        "url_outdated": live and not active_url.startswith(f"{base}/?form="),
        "status": form["status"],
        "published": live,
        "active_version": active["version_number"] if live else None,
        "active_version_id": active["id"] if live else None,
        "has_changes": changed,
        "version_count": count,
    }


def get_versions(business_id, form_id, db_path=None):
    """Version history of a form, newest first (active = the current QR)."""
    with get_db(db_path) as conn:
        fs._owned_form(conn, business_id, form_id)
        rows = conn.execute(
            "SELECT v.id AS version_id, v.version_number, v.public_token, "
            "v.published_at, (v.is_active AND q.is_active) AS is_active, "
            "q.qr_url, q.image_path "
            "FROM form_versions v JOIN qr_codes q ON q.form_version_id = v.id "
            "WHERE v.form_id = ? ORDER BY v.version_number DESC", (form_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def list_published(business_id, db_path=None):
    """Every live form of a business with its current QR code."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT f.id AS form_id, f.title, v.id AS version_id, v.version_number, "
            "v.public_token, v.published_at, q.qr_url "
            "FROM forms f "
            "JOIN form_versions v ON v.form_id = f.id AND v.is_active = 1 "
            "JOIN qr_codes q ON q.form_version_id = v.id AND q.is_active = 1 "
            "WHERE f.business_id = ? AND f.status = 'published' "
            "ORDER BY f.title", (business_id,)).fetchall()
    return [dict(r) for r in rows]


def get_qr_image(business_id, version_id, qr_dir=None, db_path=None):
    """PNG bytes of a version's QR code (re-created from the saved URL if the file is missing)."""
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT q.qr_url, q.image_path FROM qr_codes q "
            "JOIN form_versions v ON v.id = q.form_version_id "
            "JOIN forms f ON f.id = v.form_id "
            "WHERE v.id = ? AND f.business_id = ?", (version_id, business_id)
        ).fetchone()
    if row is None:
        raise PublishError("QR code not found.")
    path = _qr_path(row["image_path"], qr_dir)
    if not path.exists():
        make_qr_png(row["qr_url"], path)
    return path.read_bytes()


def resolve_token(token, db_path=None):
    """Find which business/form a scanned token belongs to (used by the public form).

    Returns None for an unknown token. `is_live` is False when the QR is
    outdated (form was republished) or the form was archived.
    """
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT v.id AS version_id, v.version_number, v.schema_json, "
            "v.is_active AS version_active, q.is_active AS qr_active, "
            "f.id AS form_id, f.status AS form_status, "
            "b.id AS business_id, b.business_name "
            "FROM form_versions v "
            "JOIN qr_codes q ON q.form_version_id = v.id "
            "JOIN forms f ON f.id = v.form_id "
            "JOIN businesses b ON b.id = f.business_id "
            "WHERE v.public_token = ?", (token or "",)).fetchone()
    if row is None:
        return None
    return {
        "version_id": row["version_id"],
        "version_number": row["version_number"],
        "form_id": row["form_id"],
        "business_id": row["business_id"],
        "business_name": row["business_name"],
        "snapshot": json.loads(row["schema_json"]),
        "is_live": bool(row["version_active"] and row["qr_active"]
                        and row["form_status"] == "published"),
    }


def download_name(title, version_number):
    """A safe file name such as 'diwali-enquiry_v2_qr.png'."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "form"
    return f"{slug}_v{version_number}_qr.png"
