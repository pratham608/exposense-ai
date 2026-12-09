"""Analytics (Phase 10): every number is calculated from real database records.

Nothing here is invented or hard-coded. Every query is filtered by business_id,
so a business only ever sees its own analytics. Timestamps are stored in UTC and
converted to the local time zone (config.TIMEZONE_OFFSET_MINUTES) for the
daily trend and for "overdue" follow-ups.

Conversion numbers come in two clearly different kinds:
  * ACTUAL   leads the owner marked 'Converted' (a real record).
  * ESTIMATE the demo model's probabilities (trained on synthetic data).
             They are estimates for ranking leads, not sales forecasts.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone

import config
from database.connection import get_db
from ml import nlp
from services.lead_service import _LATEST_INSIGHT_JOIN

CATEGORY_ORDER = ["Hot", "Warm", "Cold", "Not scored"]
STATUS_ORDER = ["New", "Contacted", "Follow-up", "Converted", "Lost"]
_LOCAL_OFFSET = f"'{int(config.TIMEZONE_OFFSET_MINUTES):+d} minutes'"


def _local_today(now=None):
    now = now or datetime.now(timezone.utc)
    return (now + timedelta(minutes=config.TIMEZONE_OFFSET_MINUTES)).date()


def _counts(conn, sql, params):
    return [(r[0], r[1]) for r in conn.execute(sql, params).fetchall()]


def _product_counts(conn, business_id):
    """Product words found in the owner's notes and the customer's answers.

    Each product is counted once per lead. Uses the same keyword NLP as the
    lead analysis (ml/nlp.find_product_interests).
    """
    texts = {}
    for lead_id, text in conn.execute(
            "SELECT r.lead_id, r.answer FROM lead_responses r "
            "JOIN leads l ON l.id = r.lead_id WHERE l.business_id = ?", (business_id,)):
        texts.setdefault(lead_id, []).append(text or "")
    for lead_id, text in conn.execute(
            "SELECT n.lead_id, n.note_text FROM lead_notes n "
            "JOIN leads l ON l.id = n.lead_id WHERE l.business_id = ?", (business_id,)):
        texts.setdefault(lead_id, []).append(text or "")

    counter = Counter()
    for parts in texts.values():
        counter.update(set(nlp.find_product_interests(" . ".join(parts))))
    return sorted(counter.items(), key=lambda item: (-item[1], item[0]))


def get_analytics(business_id, days=30, now=None, db_path=None):
    """All analytics of ONE business as plain Python data.

    days  length of the lead-generation trend (the other numbers cover all leads)
    """
    days = max(1, min(int(days), 365))
    today = _local_today(now)
    start = today - timedelta(days=days - 1)

    with get_db(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM leads WHERE business_id = ?",
                             (business_id,)).fetchone()[0]

        # --- Hot / Warm / Cold (newest AI result of each lead) ---
        raw = dict(_counts(
            conn,
            f"SELECT COALESCE(i.lead_category, 'Not scored'), COUNT(*) "
            f"FROM leads l {_LATEST_INSIGHT_JOIN} WHERE l.business_id = ? "
            f"GROUP BY 1", (business_id,)))
        categories = {name: raw.get(name, 0) for name in CATEGORY_ORDER}

        statuses_raw = dict(_counts(
            conn, "SELECT status, COUNT(*) FROM leads WHERE business_id = ? "
                  "GROUP BY status", (business_id,)))
        statuses = {name: statuses_raw.get(name, 0) for name in STATUS_ORDER}

        # --- intents the customers selected ---
        intents = _counts(
            conn,
            "SELECT COALESCE(NULLIF(TRIM(selected_intent), ''), 'Not selected') AS intent, "
            "COUNT(*) AS n FROM leads WHERE business_id = ? "
            "GROUP BY intent ORDER BY n DESC, intent", (business_id,))

        # --- lead generation trend: one row per local day, empty days = 0 ---
        per_day = dict(_counts(
            conn,
            f"SELECT date(created_at, {_LOCAL_OFFSET}) AS d, COUNT(*) FROM leads "
            f"WHERE business_id = ? AND date(created_at, {_LOCAL_OFFSET}) >= ? "
            f"GROUP BY d", (business_id, start.isoformat())))
        trend = []
        for offset in range(days):
            day = (start + timedelta(days=offset)).isoformat()
            trend.append((day, per_day.get(day, 0)))

        # --- sources and forms ---
        sources = _counts(
            conn, "SELECT source, COUNT(*) AS n FROM leads WHERE business_id = ? "
                  "GROUP BY source ORDER BY n DESC, source", (business_id,))
        forms = _counts(
            conn, "SELECT f.title, COUNT(*) AS n FROM leads l "
                  "JOIN forms f ON f.id = l.form_id WHERE l.business_id = ? "
                  "GROUP BY f.id ORDER BY n DESC, f.title", (business_id,))

        # --- follow-ups ---
        open_pending = ("l.business_id = ? AND l.follow_up_status = 'Pending' "
                        "AND l.status NOT IN ('Converted', 'Lost')")
        pending = conn.execute(f"SELECT COUNT(*) FROM leads l WHERE {open_pending}",
                               (business_id,)).fetchone()[0]
        overdue = conn.execute(
            f"SELECT COUNT(*) FROM leads l WHERE {open_pending} "
            f"AND l.follow_up_date IS NOT NULL AND l.follow_up_date <= ?",
            (business_id, today.isoformat())).fetchone()[0]

        # --- conversion: actual records vs. model estimates ---
        est = conn.execute(
            f"SELECT COUNT(i.id), AVG(i.conversion_probability), "
            f"SUM(CASE WHEN l.status NOT IN ('Converted', 'Lost') "
            f"THEN i.conversion_probability ELSE 0 END), "
            f"SUM(CASE WHEN l.status NOT IN ('Converted', 'Lost') "
            f"AND i.id IS NOT NULL THEN 1 ELSE 0 END) "
            f"FROM leads l {_LATEST_INSIGHT_JOIN} WHERE l.business_id = ?",
            (business_id,)).fetchone()
        scored, avg_probability, expected_open, open_scored = est

        products = _product_counts(conn, business_id)

    converted = statuses["Converted"]
    return {
        "total_enquiries": total,
        "period_days": days,
        "period_enquiries": sum(n for _, n in trend),
        "categories": categories,
        "statuses": statuses,
        "intents": intents,
        "products": products,
        "trend": trend,
        "sources": sources,
        "forms": forms,
        "pending_follow_ups": pending,
        "overdue_follow_ups": overdue,
        "conversion": {
            "converted": converted,
            "actual_rate": (converted / total) if total else None,      # real records
            "scored_leads": scored or 0,
            "avg_estimated_probability": avg_probability,               # demo model
            "expected_conversions_open": expected_open or 0.0,          # demo model
            "open_scored_leads": open_scored or 0,
        },
    }


def report_rows(data):
    """Flat (section, item, value) rows for the downloadable CSV report."""
    rows = [("Summary", "Total enquiries", data["total_enquiries"]),
            (f"Summary", f"Enquiries in the last {data['period_days']} days",
             data["period_enquiries"]),
            ("Summary", "Pending follow-ups", data["pending_follow_ups"]),
            ("Summary", "Overdue follow-ups", data["overdue_follow_ups"])]
    for name, count in data["categories"].items():
        rows.append(("Lead category", name, count))
    for name, count in data["statuses"].items():
        rows.append(("Lead status", name, count))
    rows += [("Selected intent", name, n) for name, n in data["intents"]]
    rows += [("Product interest (NLP)", name, n) for name, n in data["products"]]
    rows += [("Lead source", name, n) for name, n in data["sources"]]
    rows += [("Form", name, n) for name, n in data["forms"]]
    rows += [("Leads per day", day, n) for day, n in data["trend"]]
    conv = data["conversion"]
    rows.append(("Conversion (actual)", "Marked Converted", conv["converted"]))
    if conv["actual_rate"] is not None:
        rows.append(("Conversion (actual)", "Converted share of all leads",
                     f"{conv['actual_rate'] * 100:.1f}%"))
    if conv["avg_estimated_probability"] is not None:
        rows.append(("Conversion (demo-model estimate)", "Average probability",
                     f"{conv['avg_estimated_probability'] * 100:.1f}%"))
        rows.append(("Conversion (demo-model estimate)", "Expected conversions, open leads",
                     round(conv["expected_conversions_open"], 1)))
    return rows
