"""Next Best Action recommendation engine (Phase 8).

For one lead it suggests ONE action for the business owner, together with a
short explanation of WHY.

How it works (honest description)
---------------------------------
This is a transparent RULE-BASED engine, not a trained model. Real "which
action worked" outcomes do not exist yet, so a model for it would only learn
made-up rules. The rules below use the real data of the lead: its status,
Hot/Warm/Cold category, lead score, conversion probability, form
completeness, purchase intent found in the text (NLP), product interests,
age and follow-up date. The thresholds live in config.py.

The first rule that matches wins, so the order below is the priority order.
The explanation always quotes the real numbers of the lead. Nothing here is
a guarantee: it is a suggestion, the business owner decides.
"""
import config

# ---- the actions the engine can recommend ----
SHARE_INFO = "Share product information"
SEND_CATALOGUE = "Send a catalogue"
SCHEDULE_DEMO = "Schedule a product demonstration"
FOLLOW_UP = "Initiate follow-up"
REQUEST_INFO = "Request additional information"
NO_ACTION = "No action needed"          # lead already Converted / Lost

ACTIONS = [SHARE_INFO, SEND_CATALOGUE, SCHEDULE_DEMO, FOLLOW_UP,
           REQUEST_INFO, NO_ACTION]

# Shown on the AI Model Info page (kept here so the page and the code never
# disagree). Listed in priority order.
RULE_DESCRIPTIONS = [
    ("1", "Lead is Converted or Lost", NO_ACTION),
    ("2", "Follow-up date reached and follow-up still Pending", FOLLOW_UP),
    ("3", "Text shows weak purchase intent (hesitation, price worries)", SHARE_INFO),
    ("4", "Not contacted yet, Hot lead with strong signals "
          "(budget given or strong intent in text)", SCHEDULE_DEMO),
    ("5", "Not contacted yet, Hot lead without those signals", FOLLOW_UP),
    ("6", "Form is mostly empty and no budget given", REQUEST_INFO),
    ("7", "Warm lead that mentions specific products", SHARE_INFO),
    ("8", "Already contacted, Hot lead", SCHEDULE_DEMO),
    ("9", "Already contacted, lead is older than "
          f"{config.NBA_STALE_DAYS} days", FOLLOW_UP),
    ("10", "Warm / Cold lead with no specific product interest", SEND_CATALOGUE),
    ("11", "Anything else (e.g. contacted Cold lead, recently added)", SHARE_INFO),
]


def _pct(value):
    return f"{value * 100:.0f}%"


def recommend(*, status, category, score, probability, features, has_text,
              product_interests, follow_up_status=None, follow_up_date=None,
              today=None):
    """Return (action, reason) for one lead.

    features          the 8 numbers of ml/features.py
    has_text          True if notes / long answers existed for the NLP step
    product_interests list of product words found in the text
    follow_up_date    'YYYY-MM-DD' text or None;  today = a date object
    """
    completeness = features["completeness"]
    intent = features["nlp_intent"]
    days = features["days_since_added"]
    contacted = features["contacted"] == 1
    has_budget = features["has_budget"] == 1
    headline = f"Lead score {score:.0f} ({category}), estimated conversion {_pct(probability)}"

    # 1. Finished leads need nothing more
    if status in ("Converted", "Lost"):
        return NO_ACTION, (f"The lead is marked {status}, so no further sales action "
                           f"is suggested. Change the status if this is not correct.")

    # 2. A follow-up the owner planned is due
    if (follow_up_status == "Pending" and follow_up_date and today is not None
            and str(follow_up_date) <= today.isoformat()):
        return FOLLOW_UP, (f"The follow-up planned for {follow_up_date} is due and "
                           f"still marked Pending. {headline}.")

    # 3. Weak purchase intent in the text: do not push, inform
    if has_text and intent < config.NBA_WEAK_INTENT:
        return SHARE_INFO, (f"The notes/answers show hesitation (purchase intent in text "
                            f"{_pct(intent)}). Share clear product information that "
                            f"answers doubts instead of pushing for a demo. {headline}.")

    # Not contacted yet
    if not contacted and category == "Hot":
        strong_text = has_text and intent >= config.NBA_STRONG_INTENT
        if has_budget or strong_text:
            signals = []
            if has_budget:
                signals.append("the customer gave a budget / number")
            if strong_text:
                signals.append(f"the text shows strong purchase intent ({_pct(intent)})")
            return SCHEDULE_DEMO, (f"Hot lead not contacted yet; {' and '.join(signals)}. "
                                   f"Book a demonstration while interest is high. {headline}.")
        return FOLLOW_UP, (f"Hot lead that has not been contacted yet. Call or message "
                           f"the customer soon. {headline}.")

    # 6. Not enough information to act on
    if completeness < config.NBA_LOW_COMPLETENESS and not has_budget:
        return REQUEST_INFO, (f"Only {_pct(completeness)} of the extra form fields were "
                              f"answered and no budget is known. Ask for the missing "
                              f"details before investing more effort. {headline}.")

    # 7. Specific product interest
    if category == "Warm" and product_interests:
        return SHARE_INFO, (f"The customer mentions {', '.join(product_interests)}. Share "
                            f"details on exactly these products. {headline}.")

    # Already contacted
    if contacted and category == "Hot":
        return SCHEDULE_DEMO, (f"Hot lead that has already been contacted. The next step "
                               f"is a demonstration or visit. {headline}.")
    if contacted and days > config.NBA_STALE_DAYS:
        return FOLLOW_UP, (f"The lead was contacted but was added {days:.0f} days ago "
                           f"with no recorded close. Follow up before it goes cold. "
                           f"{headline}.")

    # 10. Browsing customers
    if not product_interests and category in ("Warm", "Cold"):
        return SEND_CATALOGUE, (f"No specific product interest is known yet. A catalogue "
                                f"lets the customer browse at their own pace. {headline}.")

    # 11. Default
    return SHARE_INFO, (f"Keep the customer warm with relevant product information. "
                        f"{headline}.")
