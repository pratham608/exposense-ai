"""Password hashing and input validation helpers."""
import re

import bcrypt

# Simple email pattern: something@something.tld
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
# WhatsApp numbers must include the country code, e.g. +919876543210
_WHATSAPP_RE = re.compile(r"^\+\d{10,15}$")

# Customer phone: optional +, then 7-15 digits (international standard length)
_PHONE_RE = re.compile(r"^\+?\d{7,15}$")

# bcrypt only reads the first 72 bytes of a password
MAX_PASSWORD_BYTES = 72
MIN_PASSWORD_LENGTH = 8


# ---------------- passwords ----------------
def hash_password(password: str) -> str:
    """Return a salted bcrypt hash (a text string safe to store in the DB)."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Check a typed password against a stored hash."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        # Malformed hash or password -> treat as 'does not match'
        return False


def password_problems(password: str) -> list:
    """Return a list of reasons why a password is too weak (empty = OK)."""
    problems = []
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        problems.append("Password is too long (maximum 72 bytes).")
    if not re.search(r"[A-Za-z]", password):
        problems.append("Password must contain at least one letter.")
    if not re.search(r"\d", password):
        problems.append("Password must contain at least one number.")
    return problems


# ---------------- other inputs ----------------
def normalize_email(email: str) -> str:
    """Trim spaces and lower-case, so 'A@x.com ' and 'a@x.com' are the same."""
    return (email or "").strip().lower()


def is_valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match(email or ""))


def normalize_whatsapp(number):
    """Clean a WhatsApp number. Returns None if empty, raises ValueError if invalid."""
    if number is None or not number.strip():
        return None
    cleaned = re.sub(r"[\s\-()]", "", number.strip())
    if not _WHATSAPP_RE.match(cleaned):
        raise ValueError(
            "WhatsApp number must start with + and the country code, "
            "e.g. +919876543210."
        )
    return cleaned


def normalize_phone(number):
    """Clean a customer's phone number. Raises ValueError if it is not valid.

    Spaces, dashes, dots and brackets are removed, so '98765 43210' and
    '+91-98765-43210' are both accepted.
    """
    cleaned = re.sub(r"[\s\-().]", "", (number or "").strip())
    if not _PHONE_RE.match(cleaned):
        raise ValueError(
            "Please enter a valid phone number (7-15 digits, "
            "optionally starting with + and the country code)."
        )
    return cleaned
