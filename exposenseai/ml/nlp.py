"""NLP part of Phase 7: purchase intent from text and intent inference.

A) Purchase-intent score (TF-IDF + Logistic Regression)
   Text -> pre-processing -> TF-IDF (words and word pairs) -> classifier that
   says "high / medium / low intent". Score = P(high) + 0.5 * P(medium), 0..1.
   The classifier is trained on SYNTHETIC notes (see ml/synthetic_data.py).

B) Inferred intent (TF-IDF similarity)
   The customer's SELECTED intent comes from the form. The AI-INFERRED intent
   is found from the owner's notes (and the customer's long-text answers):
   each intent option of THIS business is described by its own words plus
   related keywords (a small lexicon); TF-IDF cosine similarity decides which
   option the text is closest to. If no option fits, a general theme is used.
   Nothing is inferred when there is no text.
"""
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline

from ml.synthetic_data import generate_notes
from ml.text_utils import preprocess

# ---------------------------------------------------------------- A) intent score
def train_text_model(n_samples=900, seed=42):
    """Train the text classifier. Returns (pipeline, metrics dict)."""
    texts, labels = generate_notes(n_samples, seed)
    x_train, x_test, y_train, y_test = train_test_split(
        texts, labels, test_size=0.2, stratify=labels, random_state=seed)
    pipeline = make_pipeline(
        TfidfVectorizer(tokenizer=preprocess, lowercase=False, token_pattern=None,
                        ngram_range=(1, 2), sublinear_tf=True),
        LogisticRegression(max_iter=1000, C=3.0))
    pipeline.fit(x_train, y_train)
    metrics = {"accuracy": round(float(accuracy_score(y_test, pipeline.predict(x_test))), 3),
               "n_train": len(x_train), "n_test": len(x_test),
               "note": "Measured on held-out SYNTHETIC notes. Real notes will be harder."}
    return pipeline, metrics


def purchase_intent_score(pipeline, text):
    """0..1 purchase-intent score, or None if the text has no usable words."""
    if not preprocess(text):
        return None
    proba = pipeline.predict_proba([text])[0]
    classes = list(pipeline.classes_)               # 0 low, 1 medium, 2 high
    p = dict(zip(classes, proba))
    return float(p.get(2, 0.0) + 0.5 * p.get(1, 0.0))


# ---------------------------------------------------------------- B) inferred intent
# theme -> related words. Business-specific options inherit these keywords when
# their label shares a word with the theme (e.g. "Wedding Purpose" <- wedding).
THEME_LEXICON = {
    "wedding": ["wedding", "marriage", "shaadi", "bride", "bridal", "groom",
                "reception", "sangeet", "mehendi", "vivah"],
    "engagement": ["engagement", "ring", "propose", "proposal", "sagai", "roka", "fiance"],
    "anniversary": ["anniversary", "years together", "silver jubilee"],
    "gifting": ["gift", "present", "surprise", "birthday", "shagun", "return gift"],
    "festive": ["festival", "festive", "diwali", "dhanteras", "eid", "navratri",
                "christmas", "holi", "puja", "karwa chauth"],
    "party": ["party", "cocktail", "club", "function", "celebration"],
    "office": ["office", "formal", "corporate", "meeting", "work"],
    "casual": ["casual", "daily", "everyday", "comfortable", "regular"],
    "investment": ["investment", "invest", "appreciation", "resale", "returns",
                   "roi", "asset", "capital"],
    "personal": ["personal", "myself", "own", "self", "residence", "family home", "live"],
    "rental": ["rent", "rental", "lease", "tenant", "monthly", "tenancy"],
    "corporate": ["corporate", "conference", "seminar", "company", "launch", "team"],
}
# Words in an option label that say nothing about the purpose
GENERIC_OPTION_WORDS = {"purpose", "use", "wear", "shopping", "buying", "option", "other"}

PRODUCT_WORDS = [
    "ring", "necklace", "bangle", "earring", "chain", "pendant", "bracelet",
    "mangalsutra", "diamond", "gold", "silver", "platinum",
    "lehenga", "saree", "kurta", "suit", "gown", "sherwani", "dress", "jacket",
    "flat", "apartment", "villa", "plot", "house", "office space", "shop",
    "venue", "catering", "decor", "photographer", "dj", "invitation", "package",
]


def _stems(words):
    out = set()
    for word in words:
        out.update(preprocess(word))
    return out


_THEME_STEMS = {theme: _stems(words) | _stems([theme]) for theme, words in THEME_LEXICON.items()}
_PRODUCT_STEMS = {}
for _word in PRODUCT_WORDS:
    for _stem_ in preprocess(_word):
        _PRODUCT_STEMS.setdefault(_stem_, _word)


def _own_words(option):
    """The meaningful words of an option label ('Wedding Purpose' -> {'wedd'})."""
    return set(preprocess(option)) - _stems(GENERIC_OPTION_WORDS)


def _option_document(option):
    """Words that describe one intent option (its own words + related keywords)."""
    own = _own_words(option)
    if not own:
        return set()
    doc = set(own)
    for stems in _THEME_STEMS.values():
        if own & stems:
            doc |= stems
    return doc


def infer_intent(text, options):
    """Find the intent the text is closest to.

    Returns (label, evidence words, source) or (None, [], None).
    source is 'form option' (one of this business's own options) or
    'keyword theme' (a general theme, used if no option matches).
    """
    tokens = preprocess(text)
    if not tokens:
        return None, [], None
    token_set = set(tokens)

    # 1) the business's own options, ranked by TF-IDF cosine similarity
    candidates = [(opt, _option_document(opt)) for opt in options or []]
    candidates = [(opt, doc) for opt, doc in candidates if doc]
    if candidates:
        vectorizer = TfidfVectorizer(analyzer=lambda words: words)
        matrix = vectorizer.fit_transform([sorted(doc) for _, doc in candidates])
        note_vector = vectorizer.transform([tokens])
        similarity = (matrix @ note_vector.T).toarray().ravel()
        # An option whose own label words appear in the text wins over one that
        # only shares a related keyword (so "wedding" prefers "Wedding Purpose"
        # over "Anniversary").
        bonus = [1.0 if _own_words(opt) & token_set else 0.0 for opt, _ in candidates]
        ranked = sorted(((sim + b, i) for i, (sim, b) in enumerate(zip(similarity, bonus))),
                        reverse=True)
        best_sim, best_idx = ranked[0]
        evidence = sorted(token_set & candidates[best_idx][1])
        if best_sim > 0 and evidence:
            return candidates[best_idx][0], evidence, "form option"

    # 2) fall back to a general theme
    best_theme, best_hits = None, []
    for theme, stems in _THEME_STEMS.items():
        hits = sorted(token_set & stems)
        if len(hits) > len(best_hits):
            best_theme, best_hits = theme, hits
    if best_theme:
        return best_theme.title(), best_hits, "keyword theme"
    return None, [], None


def find_product_interests(text):
    """Product words mentioned in the text, e.g. ['ring', 'necklace']."""
    found = []
    for token in preprocess(text):
        word = _PRODUCT_STEMS.get(token)
        if word and word not in found:
            found.append(word)
    return found
