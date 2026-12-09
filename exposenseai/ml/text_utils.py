"""Text pre-processing for the NLP part (Phase 7).

Steps: lower-case -> remove punctuation -> split into words -> remove stop
words -> light stemming (rings -> ring, booking -> book).

Negations (not, no, never, nahi ...) are deliberately KEPT, because
"not interested" means the opposite of "interested".
Hinglish words (e.g. 'kharidna', 'mehnga') are simply kept as normal words.
"""
import re

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

# Small stop-word list. Negations are NOT in it on purpose.
STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "am", "to", "of",
    "and", "or", "in", "on", "at", "for", "with", "he", "she", "it", "they", "we",
    "i", "you", "his", "her", "their", "this", "that", "so", "will", "would",
    "also", "has", "have", "had", "as", "by", "from", "our", "us", "me", "my",
    # common Hinglish filler words
    "hai", "hain", "ho", "ka", "ki", "ke", "ko", "se", "mein", "bhi", "aur", "to",
}


def _stem(word):
    """Very light stemmer: plural 's', then 'ing' / 'ed'."""
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    for suffix in ("ing", "ed"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[:-len(suffix)]
    return word


def preprocess(text):
    """Return the cleaned list of word stems for a piece of text."""
    text = (text or "").lower().replace("'", "").replace("\u2019", "")
    return [_stem(w) for w in _TOKEN_RE.findall(text) if w not in STOPWORDS]
