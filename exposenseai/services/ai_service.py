"""AI lead intelligence (Phase 7): scoring, classification, NLP, conversion.

For one lead this service
  1. collects its data (form answers, owner notes, status, age),
  2. turns it into the 8 features of ml/features.py,
  3. computes the lead score (0-100) and Hot / Warm / Cold category,
  4. runs the NLP steps on the text (purchase intent, inferred intent),
  5. estimates the conversion probability with the machine-learning model,
  6. suggests the next best action with a reason (Phase 8, ml/recommender.py),
  7. saves the result as a new row in lead_ai_insights.

All results come from the real lead data. When there is nothing to analyse
(for example no notes) a neutral value is used and the screen says so;
nothing is invented. Every query is filtered by business_id.
"""
import json
from datetime import datetime, timedelta, timezone

import config
from database.connection import get_db
from ml import features as feat
from ml import model as ml_model
from ml import nlp
from ml import recommender
from services.lead_service import LeadError

SYSTEM_KEYS = ("name", "phone", "email", "intent")
_CLOSED_OR_CONTACTED = ("Contacted", "Follow-up", "Converted")


def get_models():
    """Load (or train on first use) the demo models."""
    return ml_model.get_models()


# ---------------------------------------------------------------- collecting data
def _load_context(conn, business_id, lead_id):
    lead = conn.execute(
        "SELECT l.*, v.schema_json FROM leads l "
        "JOIN form_versions v ON v.id = l.form_version_id "
        "WHERE l.id = ? AND l.business_id = ?", (lead_id, business_id)).fetchone()
    if lead is None:
        raise LeadError("Lead not found.")
    answers = conn.execute("SELECT field_label, answer FROM lead_responses "
                           "WHERE lead_id = ?", (lead_id,)).fetchall()
    notes = conn.execute("SELECT note_text FROM lead_notes WHERE lead_id = ? "
                         "ORDER BY id", (lead_id,)).fetchall()
    return {"lead": dict(lead), "snapshot": json.loads(lead["schema_json"]),
            "answers": {a["field_label"]: a["answer"] for a in answers},
            "notes": [n["note_text"] for n in notes]}


def _compute(ctx, now=None):
    """Features + score + NLP results for one lead. Returns a dict (no saving)."""
    now = now or datetime.now(timezone.utc)
    lead, snapshot, answers = ctx["lead"], ctx["snapshot"], ctx["answers"]
    models = get_models()

    custom = [f for f in snapshot["fields"] if f["key"] not in SYSTEM_KEYS]
    answered = [f for f in custom if answers.get(f["label"])]
    intent_field = next((f for f in snapshot["fields"] if f["key"] == "intent"), None)
    options = intent_field["options"] if intent_field else []

    # Text to analyse: the owner's notes + what the customer wrote in long-text fields
    customer_text = [answers[f["label"]] for f in answered if f["type"] == "long_text"]
    text = " . ".join(ctx["notes"] + customer_text)
    nlp_score = nlp.purchase_intent_score(models["text"], text)

    created = datetime.strptime(lead["created_at"], "%Y-%m-%d %H:%M:%S").replace(
        tzinfo=timezone.utc)
    features = {
        "completeness": (len(answered) / len(custom)) if custom else 0.5,
        "intent_selected": 1 if lead["selected_intent"] else 0,
        "has_budget": 1 if any(f["type"] == "number" for f in answered) else 0,
        "has_date": 1 if any(f["type"] == "date" for f in answered) else 0,
        "note_count": len(ctx["notes"]),
        "nlp_intent": nlp_score if nlp_score is not None else feat.NEUTRAL_NLP,
        "days_since_added": max((now - created).total_seconds() / 86400, 0.0),
        "contacted": 1 if lead["status"] in _CLOSED_OR_CONTACTED else 0,
    }
    inferred, evidence, source = nlp.infer_intent(text, options)
    score = feat.lead_score(features)
    category = feat.categorize(score)
    probability = ml_model.predict_conversion(features)
    interests = nlp.find_product_interests(text)

    # Phase 8: next best action. "today" is the owner's LOCAL date, because the
    # follow-up date was picked by the owner in local time.
    today = (now + timedelta(minutes=config.TIMEZONE_OFFSET_MINUTES)).date()
    action, reason = recommender.recommend(
        status=lead["status"], category=category, score=score,
        probability=probability, features=features,
        has_text=nlp_score is not None, product_interests=interests,
        follow_up_status=lead["follow_up_status"],
        follow_up_date=lead["follow_up_date"], today=today)

    return {
        "features": features, "has_text": nlp_score is not None,
        "components": feat.score_components(features),
        "lead_score": score, "lead_category": category,
        "conversion_probability": probability,
        "inferred_intent": inferred, "intent_evidence": evidence,
        "intent_source": source,
        "product_interests": interests,
        "next_best_action": action, "action_reason": reason,
        "model_version": models["meta"]["model_version"],
    }


# ---------------------------------------------------------------- public functions
def analyze_lead(business_id, lead_id, now=None, db_path=None):
    """Analyse one lead and save the result. Returns the result dict.

    A new row is saved only if something changed (so history stays clean);
    result["saved"] tells which happened. The dashboard always shows the
    newest row.
    """
    with get_db(db_path) as conn:
        ctx = _load_context(conn, business_id, lead_id)
    result = _compute(ctx, now)

    with get_db(db_path) as conn:
        latest = conn.execute(
            "SELECT lead_score, lead_category, conversion_probability, "
            "inferred_intent, next_best_action, action_reason, model_version "
            "FROM lead_ai_insights "
            "WHERE lead_id = ? ORDER BY id DESC LIMIT 1", (lead_id,)).fetchone()
        same = (latest is not None
                and latest["lead_score"] == result["lead_score"]
                and latest["lead_category"] == result["lead_category"]
                and abs(latest["conversion_probability"]
                        - result["conversion_probability"]) < 0.001
                and latest["inferred_intent"] == result["inferred_intent"]
                and latest["next_best_action"] == result["next_best_action"]
                and latest["action_reason"] == result["action_reason"]
                and latest["model_version"] == result["model_version"])
        if not same:
            conn.execute(
                "INSERT INTO lead_ai_insights (lead_id, lead_score, lead_category, "
                "conversion_probability, inferred_intent, next_best_action, "
                "action_reason, model_version, is_demo_model) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
                (lead_id, result["lead_score"], result["lead_category"],
                 result["conversion_probability"], result["inferred_intent"],
                 result["next_best_action"], result["action_reason"],
                 result["model_version"]))
    result["saved"] = not same
    return result


def explain_lead(business_id, lead_id, now=None, db_path=None):
    """The score breakdown and NLP evidence, calculated now (nothing is saved)."""
    with get_db(db_path) as conn:
        ctx = _load_context(conn, business_id, lead_id)
    return _compute(ctx, now)


def analyze_leads(business_id, only_unscored=True, db_path=None):
    """Analyse many leads of one business. Returns {'analyzed': n, 'failed': m}."""
    sql = "SELECT l.id FROM leads l WHERE l.business_id = ?"
    if only_unscored:
        # no AI result yet, OR the newest result was saved before Phase 8 and has
        # no next best action
        sql += (" AND COALESCE((SELECT i.next_best_action FROM lead_ai_insights i "
                "WHERE i.lead_id = l.id ORDER BY i.id DESC LIMIT 1), '') = ''")
    with get_db(db_path) as conn:
        ids = [r[0] for r in conn.execute(sql + " ORDER BY l.id", (business_id,))]
    done = failed = 0
    for lead_id in ids:
        try:
            analyze_lead(business_id, lead_id, db_path=db_path)
            done += 1
        except Exception as err:            # one bad lead must not stop the rest
            print(f"[ai] lead {lead_id} failed: {err!r}")
            failed += 1
    return {"analyzed": done, "failed": failed}
