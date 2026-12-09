"""Database schema for ExpoSenseAI.

Data isolation rule: every business-owned table can be traced to a
business_id, and every query in later phases must filter by it.
"""
from pathlib import Path

from config import DB_PATH
from database.connection import get_db

EXPECTED_TABLES = [
    "users", "businesses", "forms", "form_fields", "field_options",
    "form_versions", "qr_codes", "leads", "lead_responses",
    "lead_notes", "lead_ai_insights", "notification_logs",
]

SCHEMA_SQL = """
-- 1. Login accounts -------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,              -- never store plain passwords
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 2. Business profile (one per user) --------------------------------
CREATE TABLE IF NOT EXISTS businesses (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL UNIQUE,
    business_name TEXT NOT NULL,
    category      TEXT NOT NULL,              -- Jewellery, Clothing, Real Estate...
    whatsapp_number TEXT,                     -- where notifications are sent
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- 3. Editable forms (draft or published) ----------------------------
CREATE TABLE IF NOT EXISTS forms (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    title       TEXT NOT NULL,
    description TEXT,
    status      TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'published', 'archived')),
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (business_id) REFERENCES businesses(id) ON DELETE CASCADE
);

-- 4. Fields inside a form -------------------------------------------
CREATE TABLE IF NOT EXISTS form_fields (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    form_id     INTEGER NOT NULL,
    label       TEXT NOT NULL,
    field_type  TEXT NOT NULL
                CHECK (field_type IN ('short_text', 'long_text', 'dropdown',
                                      'radio', 'checkbox', 'number', 'date')),
    is_required INTEGER NOT NULL DEFAULT 0,   -- 1 = required
    system_key  TEXT                          -- 'name','phone','email','intent'
                CHECK (system_key IN ('name', 'phone', 'email', 'intent')
                       OR system_key IS NULL),
    sort_order  INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (form_id) REFERENCES forms(id) ON DELETE CASCADE
);

-- 5. Options for dropdown/radio/checkbox/intent (NOT hardcoded) ------
CREATE TABLE IF NOT EXISTS field_options (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    field_id     INTEGER NOT NULL,
    option_label TEXT NOT NULL,
    sort_order   INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (field_id) REFERENCES form_fields(id) ON DELETE CASCADE
);

-- 6. Frozen snapshot created on every publish -------------------------
CREATE TABLE IF NOT EXISTS form_versions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    form_id        INTEGER NOT NULL,
    version_number INTEGER NOT NULL,
    schema_json    TEXT NOT NULL,             -- the form structure at publish time
    public_token   TEXT NOT NULL UNIQUE,      -- appears in the QR URL
    is_active      INTEGER NOT NULL DEFAULT 1,
    published_at   TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (form_id, version_number),
    FOREIGN KEY (form_id) REFERENCES forms(id) ON DELETE CASCADE
);

-- 7. QR code for each version -----------------------------------------
CREATE TABLE IF NOT EXISTS qr_codes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    form_version_id INTEGER NOT NULL UNIQUE,
    qr_url          TEXT NOT NULL,
    image_path      TEXT NOT NULL,
    is_active       INTEGER NOT NULL DEFAULT 1,   -- 0 = outdated
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (form_version_id) REFERENCES form_versions(id) ON DELETE CASCADE
);

-- 8. Leads (customer submissions) -------------------------------------
CREATE TABLE IF NOT EXISTS leads (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id      INTEGER NOT NULL,        -- denormalised for fast isolation
    form_id          INTEGER NOT NULL,
    form_version_id  INTEGER NOT NULL,
    customer_name    TEXT NOT NULL,
    phone            TEXT NOT NULL,
    email            TEXT NOT NULL,
    selected_intent  TEXT,                    -- what the customer chose
    status           TEXT NOT NULL DEFAULT 'New'
                     CHECK (status IN ('New', 'Contacted', 'Follow-up',
                                       'Converted', 'Lost')),
    follow_up_status TEXT NOT NULL DEFAULT 'Pending'
                     CHECK (follow_up_status IN ('Pending', 'Done', 'Not Needed')),
    follow_up_date   TEXT,
    source           TEXT NOT NULL DEFAULT 'QR Code',
    submission_token TEXT UNIQUE,             -- blocks accidental double submits
    created_at       TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (business_id)     REFERENCES businesses(id)   ON DELETE CASCADE,
    FOREIGN KEY (form_id)         REFERENCES forms(id)        ON DELETE CASCADE,
    FOREIGN KEY (form_version_id) REFERENCES form_versions(id)
);

-- 9. Answers to custom fields -------------------------------------------
CREATE TABLE IF NOT EXISTS lead_responses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id     INTEGER NOT NULL,
    field_label TEXT NOT NULL,                -- label saved as text so old
    answer      TEXT,                         -- leads survive form edits
    FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE CASCADE
);

-- 10. Internal notes by the business owner --------------------------------
CREATE TABLE IF NOT EXISTS lead_notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id    INTEGER NOT NULL,
    note_text  TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE CASCADE
);

-- 11. AI results for each lead ----------------------------------------------
CREATE TABLE IF NOT EXISTS lead_ai_insights (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id                INTEGER NOT NULL,
    lead_score             REAL,              -- 0-100
    lead_category          TEXT CHECK (lead_category IN ('Hot', 'Warm', 'Cold')),
    conversion_probability REAL,              -- 0-1, ESTIMATE from demo model
    inferred_intent        TEXT,              -- from NLP on notes
    next_best_action       TEXT,
    action_reason          TEXT,
    model_version          TEXT,
    is_demo_model          INTEGER NOT NULL DEFAULT 1,
    created_at             TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE CASCADE
);

-- 12. Notification log (honest about mock vs real) ----------------------------
CREATE TABLE IF NOT EXISTS notification_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    lead_id     INTEGER,
    channel     TEXT NOT NULL DEFAULT 'whatsapp',
    mode        TEXT NOT NULL CHECK (mode IN ('mock', 'real')),
    status      TEXT NOT NULL,                -- e.g. 'simulated', 'sent', 'failed'
    message     TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (business_id) REFERENCES businesses(id) ON DELETE CASCADE,
    FOREIGN KEY (lead_id)     REFERENCES leads(id)      ON DELETE SET NULL
);

-- Indexes: make the dashboard queries fast later --------------------------------
CREATE INDEX IF NOT EXISTS idx_forms_business     ON forms(business_id);
CREATE INDEX IF NOT EXISTS idx_fields_form        ON form_fields(form_id);
CREATE INDEX IF NOT EXISTS idx_options_field      ON field_options(field_id);
CREATE INDEX IF NOT EXISTS idx_leads_business     ON leads(business_id);
CREATE INDEX IF NOT EXISTS idx_leads_created      ON leads(created_at);
CREATE INDEX IF NOT EXISTS idx_responses_lead     ON lead_responses(lead_id);
CREATE INDEX IF NOT EXISTS idx_insights_lead      ON lead_ai_insights(lead_id);
CREATE INDEX IF NOT EXISTS idx_notifications_biz  ON notification_logs(business_id);
"""


def init_db(db_path=None):
    """Create the database file and all tables (safe to run many times)."""
    target = Path(db_path or DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    with get_db(target) as conn:
        conn.executescript(SCHEMA_SQL)


def list_tables(db_path=None):
    """Return the names of all tables in the database."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    return [r["name"] for r in rows]
