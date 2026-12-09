"""Features and the transparent lead-score formula (Phase 7).

Every lead is turned into the same 8 numbers (the "features"). They only use
information that exists for ANY business, whatever its custom form looks like.

The 0-100 lead score is a plain weighted sum (explainable, no black box).
The conversion PROBABILITY comes from a separate machine-learning model
(ml/model.py).
"""
import config

FEATURE_NAMES = [
    "completeness",      # share of the form's extra fields the customer filled (0-1)
    "intent_selected",   # 1 if the customer chose an intent option
    "has_budget",        # 1 if a number field (e.g. budget) was answered
    "has_date",          # 1 if a date field (e.g. visit date) was answered
    "note_count",        # number of internal notes the owner wrote
    "nlp_intent",        # purchase-intent score from the notes (0-1, 0.5 = no text)
    "days_since_added",  # age of the lead in days
    "contacted",         # 1 if status is Contacted / Follow-up / Converted
]

NEUTRAL_NLP = 0.5        # used when there is no text to analyse (never invented)

# Human-friendly names for the screens
FEATURE_LABELS = {
    "completeness": "Form completeness",
    "intent_selected": "Customer selected an intent",
    "has_budget": "Numeric detail (e.g. budget) given",
    "has_date": "Preferred date given",
    "note_count": "Number of notes",
    "nlp_intent": "Purchase intent in text (NLP)",
    "days_since_added": "Days since the lead was added",
    "contacted": "Lead already contacted",
}

FRESH_DAYS = 14          # a lead loses its "freshness" points over 14 days


def score_components(f):
    """Return [(label, points earned, maximum points)]. They add up to 0-100."""
    return [
        ("Customer selected an intent", 15 * f["intent_selected"], 15),
        ("Form completeness", 20 * f["completeness"], 20),
        ("Budget / numeric detail given", 15 * f["has_budget"], 15),
        ("Preferred date given", 10 * f["has_date"], 10),
        ("Purchase intent in text (NLP)", 25 * f["nlp_intent"], 25),
        ("Owner engagement (notes written)", 5 * min(f["note_count"], 3) / 3, 5),
        ("Freshness of the lead",
         10 * max(0.0, 1 - f["days_since_added"] / FRESH_DAYS), 10),
    ]


def lead_score(f):
    """Lead priority score between 0 and 100."""
    total = sum(points for _, points, _ in score_components(f))
    return round(min(max(total, 0.0), 100.0), 1)


def categorize(score):
    """Hot / Warm / Cold from the score (thresholds are in config.py)."""
    if score >= config.HOT_THRESHOLD:
        return "Hot"
    if score >= config.WARM_THRESHOLD:
        return "Warm"
    return "Cold"
