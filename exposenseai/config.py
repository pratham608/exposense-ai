"""Central configuration for ExpoSenseAI."""
import os
from pathlib import Path

from dotenv import load_dotenv

# Folder that contains this file = project root
BASE_DIR = Path(__file__).resolve().parent

# Load values from a .env file if it exists
load_dotenv(BASE_DIR / ".env")

# --- Paths ---
DATA_DIR = BASE_DIR / "data"
QR_DIR = BASE_DIR / "qr_codes"
DB_PATH = DATA_DIR / "exposenseai.db"

# --- App settings ---
APP_NAME = "ExpoSenseAI"
# QR codes will encode: APP_BASE_URL + "/?form=<token>"
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8501")

# DEBUG_MODE=true shows the developer "System Status" page in the sidebar.
# Set it to false when you deploy the app for real users.
DEBUG_MODE = os.getenv("DEBUG_MODE", "true").strip().lower() == "true"

# Business categories offered at registration (Phase 2)
BUSINESS_CATEGORIES = [
    "Jewellery",
    "Clothing & Fashion",
    "Real Estate",
    "Event Management",
    "Other",
]

# --- Form builder (Phase 3) ---
# Starting suggestions for the Intent field. They are only a convenience:
# once copied into the database they are normal options that the business
# owner can edit, delete or reorder freely.
INTENT_SUGGESTIONS = {
    "Jewellery": ["Wedding Purpose", "Engagement", "Anniversary",
                  "Gifting", "Personal Use", "Festive Shopping"],
    "Clothing & Fashion": ["Wedding Wear", "Party Wear", "Casual Wear",
                           "Festive Wear", "Office Wear", "Gifting"],
    "Real Estate": ["Investment", "Personal Use", "Rental Purpose"],
    "Event Management": ["Wedding", "Corporate Event", "Birthday Party",
                         "Exhibition / Trade Show", "Other Event"],
    "Other": ["General Enquiry", "Pricing Details", "Product Demo", "Support"],
}

# Safety limits for one form
MAX_FIELDS_PER_FORM = 30
MAX_OPTIONS_PER_FIELD = 30

# --- Lead capture (Phase 5) ---
# If the same phone + email submits the same form again within this many
# minutes, it is treated as an accidental duplicate (page refresh, double tap).
DUPLICATE_WINDOW_MINUTES = 5
MAX_SHORT_TEXT_LENGTH = 200
MAX_LONG_TEXT_LENGTH = 2000

# --- Lead dashboard (Phase 6) ---
# Timestamps are stored in UTC. They are shown (and date filters work) in this
# local time. 330 minutes = India Standard Time (UTC+5:30).
TIMEZONE_OFFSET_MINUTES = 330
TIMEZONE_LABEL = "IST"
DASHBOARD_PAGE_SIZE = 25
MAX_NOTE_LENGTH = 2000

# --- AI / machine learning (Phase 7) ---
# The models are trained on SYNTHETIC (generated) data. See docs/AI_MODEL_DOCUMENTATION.md.
ML_ARTIFACT_DIR = BASE_DIR / "ml" / "artifacts"   # trained models are saved here
ML_RANDOM_SEED = 42                               # same seed = same demo data
SYNTHETIC_SAMPLES = 3000                          # rows of synthetic training data
HOT_THRESHOLD = 70                                # lead score >= 70  -> Hot
WARM_THRESHOLD = 40                               # lead score 40-69 -> Warm, below -> Cold
# Score every new lead automatically (also after a note / status change).
# A failure in the AI part never stops a customer's submission from being saved.
AUTO_ANALYZE_LEADS = True

# --- Next best action (Phase 8) ---
# Thresholds of the rule-based recommendation engine (ml/recommender.py).
NBA_LOW_COMPLETENESS = 0.5   # less than 50% of the extra fields answered = "little information"
NBA_STRONG_INTENT = 0.7      # purchase intent in the text at/above this = strong
NBA_WEAK_INTENT = 0.35       # purchase intent in the text below this = hesitant
NBA_STALE_DAYS = 7           # a contacted lead older than this needs a follow-up

# --- Security limits (Phase 10, see utils/rate_limit.py) ---
LOGIN_MAX_FAILED_ATTEMPTS = 5        # wrong passwords allowed ...
LOGIN_LOCK_SECONDS = 15 * 60         # ... per email, then login is paused this long
PUBLIC_SUBMIT_LIMIT = 120            # max form submissions per form ...
PUBLIC_SUBMIT_WINDOW_SECONDS = 600   # ... in this many seconds (spam / WhatsApp flooding)

# --- WhatsApp (empty = mock mode is used) ---
WHATSAPP_API_TOKEN = os.getenv("WHATSAPP_API_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
# Phase 9: optional settings for real sending
WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v20.0")
# Approved message template (4 body variables: name, phone, email, intent).
# Needed to message an owner who has not written to your number in 24 hours.
# Empty = send a plain text message instead.
WHATSAPP_TEMPLATE_NAME = os.getenv("WHATSAPP_TEMPLATE_NAME", "")
WHATSAPP_TEMPLATE_LANGUAGE = os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en")
WHATSAPP_TIMEOUT_SECONDS = 8      # the customer waits at most this long for the API
NOTIFY_NEW_LEADS = True           # False = do not send / log new-lead notifications
