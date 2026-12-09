"""AI Model Info page (Phase 7): shows how the demo models were made."""
import pandas as pd
import streamlit as st

import config
from ml import model as ml_model
from ml import recommender
from ml.features import FEATURE_LABELS, score_components


def render():
    st.title("🤖 AI Model Info")
    st.warning("The AI models in this app are DEMO models trained on synthetic "
               "(generated) data. They show how lead scoring works, but their "
               "probabilities are not real-world sales predictions.")

    try:
        meta = ml_model.get_models()["meta"]
    except Exception as err:
        print(f"[ai] could not load models: {err!r}")
        st.error("The AI models could not be loaded. Try 'Retrain' below.")
        meta = None

    if meta:
        st.subheader("Conversion model")
        c1, c2, c3 = st.columns(3)
        c1.metric("Algorithm", meta["algorithm"])
        c2.metric("Test ROC-AUC", meta["test_metrics"]["roc_auc"])
        c3.metric("Test accuracy", meta["test_metrics"]["accuracy"])
        st.caption(f"Version `{meta['model_version']}` · trained {meta['trained_at']} · "
                   f"{meta['n_samples']} synthetic leads · seed {meta['seed']} · "
                   f"base conversion rate in the synthetic data: "
                   f"{meta['base_conversion_rate'] * 100:.0f}%")
        st.write("**Algorithm comparison (5-fold cross-validated ROC-AUC):**")
        st.dataframe(pd.DataFrame(
            [{"Algorithm": k, "CV ROC-AUC": v} for k, v in meta["cv_roc_auc"].items()]),
            hide_index=True)
        st.write("**Which features matter most (permutation importance on the test set):**")
        st.bar_chart(pd.Series(meta["feature_importance"]).sort_values())

        st.subheader("Text (NLP) model")
        st.write(f"TF-IDF + Logistic Regression, accuracy "
                 f"**{meta['text_model_metrics']['accuracy']}** on held-out synthetic notes. "
                 f"{meta['text_model_metrics']['note']}")

        st.subheader("How the data and labels are generated")
        st.write(meta["data_description"])
        st.caption("Full details: docs/AI_MODEL_DOCUMENTATION.md and the "
                   "docstring of ml/synthetic_data.py.")

    st.subheader("Lead score formula (transparent, 0-100)")
    example = {"completeness": 1, "intent_selected": 1, "has_budget": 1, "has_date": 1,
               "note_count": 3, "nlp_intent": 1, "days_since_added": 0, "contacted": 0}
    st.dataframe(pd.DataFrame(
        [{"Factor": label, "Maximum points": maximum}
         for label, _, maximum in score_components(example)]), hide_index=True)
    st.write(f"Hot: score >= {config.HOT_THRESHOLD} · Warm: >= {config.WARM_THRESHOLD} "
             f"· Cold: below {config.WARM_THRESHOLD}")

    st.subheader("Next best action rules (Phase 8)")
    st.write("The next best action is **rule-based and transparent**, not a "
             "trained model: no real record of which action worked exists yet, "
             "so a model would only learn invented rules. The first matching "
             "rule wins, in this order:")
    st.dataframe(pd.DataFrame(
        [{"Priority": n, "When": when, "Recommended action": action}
         for n, when, action in recommender.RULE_DESCRIPTIONS]), hide_index=True)
    st.caption(f"Thresholds (config.py): little information = under "
               f"{config.NBA_LOW_COMPLETENESS * 100:.0f}% of extra fields answered · "
               f"strong text intent >= {config.NBA_STRONG_INTENT * 100:.0f}% · "
               f"hesitant < {config.NBA_WEAK_INTENT * 100:.0f}% · "
               f"stale after {config.NBA_STALE_DAYS} days.")

    st.subheader("Retrain")
    st.caption("Creates new synthetic data and trains both models again (takes a few "
               "seconds). Existing lead scores change only after you click "
               "'Re-analyse all leads' on the Leads Dashboard.")
    if st.button("Retrain demo models"):
        with st.spinner("Training..."):
            try:
                ml_model.train_models()
            except Exception as err:
                print(f"[ai] training failed: {err!r}")
                st.error("Training failed. See the terminal for details.")
            else:
                st.rerun()
