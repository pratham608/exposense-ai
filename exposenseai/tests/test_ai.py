"""Phase 7 tests: synthetic data, models, NLP, scoring and the AI service.

Run from the project root with:  python -m tests.test_ai
(The first run trains the demo models, which takes a few seconds.)
"""
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config
from database.connection import get_db
from database.schema import init_db
from ml import features as feat
from ml import model as ml_model
from ml import nlp
from ml.synthetic_data import generate_notes, generate_tabular
from ml.text_utils import preprocess
from services import ai_service
from services import auth_service as auth
from services import form_service as fs
from services import lead_service as ls
from services import publish_service as ps

BASE = "http://localhost:8501"


def expect_error(error_class, func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except error_class as err:
        return err
    raise AssertionError(f"{func.__name__} should have raised {error_class.__name__}")


def run():
    tmp = tempfile.mkdtemp()
    config.ML_ARTIFACT_DIR = Path(tmp) / "artifacts"     # keep your real models untouched
    config.AUTO_ANALYZE_LEADS = True
    db = os.path.join(tmp, "test.db")
    init_db(db)
    kw = dict(db_path=db)

    # 1. Text pre-processing keeps negations and handles Hinglish
    assert preprocess("Not interested, too expensive!") == ["not", "interest", "too", "expensive"]
    assert preprocess("Rings & Bookings") == ["ring", "book"]
    assert "nahi" in preprocess("abhi nahi chahiye") and preprocess("") == []
    print("PASS: text pre-processing")

    # 2. Synthetic data: reproducible, sensible ranges and base rate
    a1, a2 = generate_tabular(500, seed=1), generate_tabular(500, seed=1)
    assert a1.equals(a2) and not a1.equals(generate_tabular(500, seed=2))
    assert set(a1.converted.unique()) == {0, 1} and 0.15 < a1.converted.mean() < 0.55
    assert a1.completeness.between(0, 1).all() and a1.nlp_intent.between(0, 1).all()
    texts, labels = generate_notes(60, seed=1)
    assert len(texts) == 60 and set(labels) == {0, 1, 2}
    print("PASS: synthetic data is reproducible and realistic")

    # 3. Training, saving, loading, version check
    meta = ml_model.train_models(config.ML_ARTIFACT_DIR)
    assert meta["is_demo"] and meta["test_metrics"]["roc_auc"] > 0.65
    assert meta["text_model_metrics"]["accuracy"] > 0.8
    for name in ("conversion_model.joblib", "text_model.joblib", "model_meta.json"):
        assert (config.ML_ARTIFACT_DIR / name).exists()
    ml_model._CACHE.clear()
    assert ml_model.get_models()["meta"]["model_version"] == meta["model_version"]   # loaded, not retrained
    saved = json.loads((config.ML_ARTIFACT_DIR / "model_meta.json").read_text())
    saved["sklearn_version"] = "0.0.1"                                               # pretend it is old
    (config.ML_ARTIFACT_DIR / "model_meta.json").write_text(json.dumps(saved))
    ml_model._CACHE.clear()
    assert ml_model.get_models()["meta"]["sklearn_version"] != "0.0.1"               # auto-retrained
    print("PASS: models train, save, load and retrain when the version differs")

    # 4. NLP: purchase intent
    text_model = ml_model.get_models()["text"]
    hi = nlp.purchase_intent_score(text_model, "ready to buy, will visit the store tomorrow")
    lo = nlp.purchase_intent_score(text_model, "just browsing, not interested")
    lo2 = nlp.purchase_intent_score(text_model, "baad me dekhenge, mehnga hai")
    mid = nlp.purchase_intent_score(text_model, "asked for the catalogue, will discuss with family")
    assert hi > 0.8 and lo < 0.2 and lo2 < 0.3 and lo < mid < hi
    assert nlp.purchase_intent_score(text_model, "") is None
    print("PASS: purchase-intent scoring (English and Hinglish)")

    # 5. NLP: inferred intent uses the business's OWN options
    jewel = ["Wedding Purpose", "Engagement", "Anniversary", "Gifting", "Personal Use", "Festive Shopping"]
    assert nlp.infer_intent("looking for a bridal necklace for her shaadi", jewel)[0] == "Wedding Purpose"
    assert nlp.infer_intent("wants a ring to propose", jewel)[0] == "Engagement"
    assert nlp.infer_intent("birthday present for his wife", jewel)[0] == "Gifting"
    assert nlp.infer_intent("buying something for diwali", jewel)[0] == "Festive Shopping"
    estate = ["Investment", "Personal Use", "Rental Purpose"]
    assert nlp.infer_intent("wants to rent a flat monthly", estate)[0] == "Rental Purpose"
    assert nlp.infer_intent("good returns, wants to invest", estate)[0] == "Investment"
    label, _, source = nlp.infer_intent("looking for a gift", estate)     # not one of this business's options
    assert (label, source) == ("Gifting", "keyword theme")
    assert nlp.infer_intent("random words xyz", jewel) == (None, [], None)
    assert nlp.infer_intent("", jewel) == (None, [], None)
    assert nlp.find_product_interests("wants a gold ring and necklace") == ["gold", "ring", "necklace"]
    print("PASS: inferred intent (own options first, theme fallback, nothing when unclear)")

    # 6. Score formula and categories
    weak = dict(completeness=0, intent_selected=0, has_budget=0, has_date=0, note_count=0,
                nlp_intent=0.0, days_since_added=30, contacted=0)
    strong = dict(completeness=1, intent_selected=1, has_budget=1, has_date=1, note_count=3,
                  nlp_intent=1.0, days_since_added=0, contacted=1)
    assert feat.lead_score(weak) == 0 and feat.lead_score(strong) == 100
    assert abs(sum(p for _, p, _ in feat.score_components(strong)) - 100) < 1e-9
    assert [feat.categorize(x) for x in (100, 70, 69.9, 40, 39.9, 0)] == ["Hot", "Hot", "Warm", "Warm", "Cold", "Cold"]
    assert ml_model.predict_conversion(strong) > ml_model.predict_conversion(weak)
    assert 0 <= ml_model.predict_conversion(weak) <= ml_model.predict_conversion(strong) <= 1
    print("PASS: score formula, categories and probability ordering")

    # 7. End to end with real leads
    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels", "Jewellery", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty", "Real Estate", db_path=db)
    a, b = A["business_id"], B["business_id"]
    fid = fs.create_form(a, "Enquiry", **kw)
    fs.add_field(a, fid, "Budget", "number", **kw)
    fs.add_field(a, fid, "Visit Date", "date", **kw)
    fs.add_field(a, fid, "Message", "long_text", **kw)
    token = ps.publish_form(a, fid, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]
    fid_b = fs.create_form(b, "Property", **kw)
    token_b = ps.publish_form(b, fid_b, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]

    def submit(tok, n, **answers):
        base = {"Customer Name": f"Customer {n}", "Phone Number": f"90000000{n:02d}",
                "Email Address": f"c{n}@example.com"}
        return ls.submit_lead(tok, {**base, **answers}, submission_token=f"tok_{n:020d}", **kw)["lead_id"]

    rich = submit(token, 1, **{"What are you looking for?": "Engagement", "Budget": 200000.0,
                               "Visit Date": datetime.now().date(),
                               "Message": "I want to buy an engagement ring, ready to pay"})
    bare = submit(token, 2)
    other = submit(token_b, 3)

    def newest(lead_id):
        return ls.get_lead(a if lead_id != other else b, lead_id, **kw)["insight"]

    ins_rich, ins_bare = newest(rich), newest(bare)
    assert ins_rich and ins_bare, "new leads must be scored automatically"
    assert ins_rich["is_demo_model"] == 1 and ins_rich["lead_category"] in ("Hot", "Warm", "Cold")
    assert ins_rich["lead_score"] > ins_bare["lead_score"] and ins_rich["lead_category"] == "Hot"
    assert ins_rich["conversion_probability"] > ins_bare["conversion_probability"]
    assert ins_rich["inferred_intent"] == "Engagement" and ins_bare["inferred_intent"] is None
    assert ins_rich["model_version"].startswith("demo-")
    print("PASS: real leads are scored automatically; rich lead outranks bare lead")

    # 8. Notes change the analysis; the explanation is honest about missing text
    exp_before = ai_service.explain_lead(a, bare, **kw)
    assert exp_before["has_text"] is False and exp_before["features"]["nlp_intent"] == 0.5
    before = newest(bare)
    ls.add_note(a, bare, "Spoke on call, wants to buy a gold necklace for the wedding, ready to pay advance", **kw)
    after = newest(bare)
    assert after["lead_score"] > before["lead_score"] and after["inferred_intent"] == "Wedding Purpose"
    exp = ai_service.explain_lead(a, bare, **kw)
    assert exp["has_text"] and "necklace" in exp["product_interests"] and exp["intent_source"] == "form option"
    ls.add_note(a, bare, "later: not interested anymore, too expensive, just browsing", **kw)
    assert newest(bare)["lead_score"] < after["lead_score"]             # a negative tone lowers the score
    print("PASS: notes feed the NLP analysis and raise/lower the score")

    # 9. Identical re-analysis adds no duplicate row; staleness lowers freshness points
    r1 = ai_service.analyze_lead(a, rich, **kw)
    assert r1["saved"] is False
    with get_db(db) as conn:
        n_rows = conn.execute("SELECT COUNT(*) FROM lead_ai_insights WHERE lead_id = ?", (rich,)).fetchone()[0]
    assert n_rows == 1
    later = ai_service.analyze_lead(a, rich, now=datetime.now(timezone.utc) + timedelta(days=30), **kw)
    assert later["saved"] and later["lead_score"] < ins_rich["lead_score"]
    print("PASS: no duplicate rows; old leads lose freshness points")

    # 10. Dashboard numbers now come from real AI results
    ov = ls.get_overview(a, **kw)
    assert ov["hot"] + ov["warm"] + ov["cold"] == ov["total"] == 2 and ov["unscored"] == 0
    assert ls.search_leads(a, categories=[newest(rich)["lead_category"]], **kw)["total"] >= 1
    assert ls.search_leads(a, sort_by="Lead Score", **kw)["rows"][0]["id"] in (rich, bare)
    print("PASS: dashboard cards, filters and sorting use the AI results")

    # 11. Bulk analysis + isolation
    with get_db(db) as conn:
        conn.execute("DELETE FROM lead_ai_insights")
    assert ls.get_overview(a, **kw)["unscored"] == 2
    assert ai_service.analyze_leads(a, only_unscored=True, **kw) == {"analyzed": 2, "failed": 0}
    assert ls.get_overview(b, **kw)["unscored"] == 1                 # business B untouched
    assert ai_service.analyze_leads(a, only_unscored=True, **kw)["analyzed"] == 0
    assert ai_service.analyze_leads(a, only_unscored=False, **kw)["analyzed"] == 2
    expect_error(ls.LeadError, ai_service.analyze_lead, a, other, **kw)
    expect_error(ls.LeadError, ai_service.explain_lead, a, other, **kw)
    print("PASS: bulk analysis and business isolation")

    # 12. An AI failure never blocks a customer
    original = ai_service.analyze_lead
    ai_service.analyze_lead = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        saved_id = submit(token, 4)
    finally:
        ai_service.analyze_lead = original
    assert ls.get_lead(a, saved_id, **kw)["insight"] is None
    print("PASS: lead is saved even if the AI step crashes")

    print("\nAll Phase 7 tests passed.")


if __name__ == "__main__":
    run()
