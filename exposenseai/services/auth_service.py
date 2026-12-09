"""Business logic for registration, login and business profile.

No Streamlit code lives here, so this file can be tested on its own.
Every function that touches business data is told WHICH user/business it
is acting for, so one business can never edit another one's data.
"""
import sqlite3

import config
from database.connection import get_db
from utils.rate_limit import RateLimiter
from utils.security import (
    hash_password,
    is_valid_email,
    normalize_email,
    normalize_whatsapp,
    password_problems,
    verify_password,
)


class AuthError(Exception):
    """Raised with a user-friendly message when something is not allowed."""


# A fake hash used so that 'unknown email' takes about as long as 'wrong
# password'. This stops people from discovering which emails are registered.
_DUMMY_HASH = hash_password("dummy-password-for-timing-1")


def _clean_business_fields(business_name, category, whatsapp_number):
    """Validate and tidy the business profile fields (shared by register/update)."""
    name = (business_name or "").strip()
    if not 2 <= len(name) <= 100:
        raise AuthError("Business name must be between 2 and 100 characters.")
    if category not in config.BUSINESS_CATEGORIES:
        raise AuthError("Please choose a valid business category.")
    try:
        whatsapp = normalize_whatsapp(whatsapp_number)
    except ValueError as err:
        raise AuthError(str(err))
    return name, category, whatsapp


def register_business_owner(email, password, business_name, category,
                            whatsapp_number=None, db_path=None):
    """Create a user + business. Returns the same info dict as login()."""
    email = normalize_email(email)
    if not is_valid_email(email):
        raise AuthError("Please enter a valid email address.")

    problems = password_problems(password or "")
    if problems:
        raise AuthError(" ".join(problems))

    name, category, whatsapp = _clean_business_fields(
        business_name, category, whatsapp_number
    )

    try:
        # One transaction: either BOTH rows are saved or NEITHER.
        with get_db(db_path) as conn:
            cur = conn.execute(
                "INSERT INTO users (email, password_hash) VALUES (?, ?)",
                (email, hash_password(password)),
            )
            user_id = cur.lastrowid
            cur = conn.execute(
                "INSERT INTO businesses (user_id, business_name, category, "
                "whatsapp_number) VALUES (?, ?, ?, ?)",
                (user_id, name, category, whatsapp),
            )
            business_id = cur.lastrowid
    except sqlite3.IntegrityError:
        # The UNIQUE rule on users.email was violated
        raise AuthError("An account with this email already exists.")

    return {
        "user_id": user_id,
        "email": email,
        "business_id": business_id,
        "business_name": name,
        "category": category,
    }


# Phase 10: pause login for an email after too many wrong passwords.
_login_limiter = RateLimiter(config.LOGIN_MAX_FAILED_ATTEMPTS, config.LOGIN_LOCK_SECONDS)


def login(email, password, db_path=None):
    """Check credentials. Returns user/business info dict or raises AuthError.

    After LOGIN_MAX_FAILED_ATTEMPTS wrong passwords for the same email, login for
    that email is paused for LOGIN_LOCK_SECONDS (also for emails that do not
    exist, so the pause does not reveal which accounts exist).
    """
    email = normalize_email(email)
    generic_error = AuthError("Invalid email or password.")

    if _login_limiter.is_blocked(email):
        minutes = -(-_login_limiter.seconds_until_free(email) // 60)    # round up
        raise AuthError(f"Too many failed attempts. Please try again in "
                        f"{minutes} minute(s).")

    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT u.id AS user_id, u.email, u.password_hash, "
            "       b.id AS business_id, b.business_name, b.category "
            "FROM users u JOIN businesses b ON b.user_id = u.id "
            "WHERE u.email = ?",
            (email,),
        ).fetchone()

    if row is None:
        verify_password(password or "", _DUMMY_HASH)  # equalise timing
        _login_limiter.hit(email)
        raise generic_error
    if not verify_password(password or "", row["password_hash"]):
        _login_limiter.hit(email)
        raise generic_error
    _login_limiter.reset(email)

    return {
        "user_id": row["user_id"],
        "email": row["email"],
        "business_id": row["business_id"],
        "business_name": row["business_name"],
        "category": row["category"],
    }


def get_business_profile(user_id, db_path=None):
    """Return the business profile that belongs to this user (dict)."""
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT id, business_name, category, whatsapp_number, created_at "
            "FROM businesses WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        raise AuthError("Business profile not found.")
    return dict(row)


def update_business_profile(user_id, business_name, category,
                            whatsapp_number=None, db_path=None):
    """Update the profile of the business owned by user_id (and nobody else)."""
    name, category, whatsapp = _clean_business_fields(
        business_name, category, whatsapp_number
    )
    with get_db(db_path) as conn:
        # WHERE user_id = ? is the data-isolation guard
        cur = conn.execute(
            "UPDATE businesses SET business_name = ?, category = ?, "
            "whatsapp_number = ? WHERE user_id = ?",
            (name, category, whatsapp, user_id),
        )
        if cur.rowcount == 0:
            raise AuthError("Business profile not found.")
    return {"business_name": name, "category": category,
            "whatsapp_number": whatsapp}


def change_password(user_id, old_password, new_password, db_path=None):
    """Change a user's password after verifying the old one."""
    problems = password_problems(new_password or "")
    if problems:
        raise AuthError(" ".join(problems))

    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row is None or not verify_password(old_password or "", row["password_hash"]):
            raise AuthError("Current password is incorrect.")
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(new_password), user_id),
        )
