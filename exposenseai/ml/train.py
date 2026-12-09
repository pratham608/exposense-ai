"""Train the demo models:   python -m ml.train"""
import json

from ml.model import train_models

if __name__ == "__main__":
    meta = train_models()
    print("Models trained and saved.")
    print(json.dumps({k: meta[k] for k in (
        "model_version", "algorithm", "cv_roc_auc", "test_metrics",
        "base_conversion_rate", "text_model_metrics")}, indent=2))
