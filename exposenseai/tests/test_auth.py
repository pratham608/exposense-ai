"""Phase 2 tests: registration, login, profile, data isolation.

Run from the project root with:  python -m tests.test_auth
"""
import os
import tempfile

from database.connection import get_db
from database.schema import init_db
from services import auth_service as auth
from services.auth_service import AuthError


def expect_error(func, *args, **kwargs):
    """Return the AuthError message, or fail if no error was raised."""
    try:
        func(*args, **kwargs)
    except AuthError as err:
        return str(err)
    raise AssertionError(f"{func.__name__} should have raised AuthError")


def run():
    db = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(db)

    # 1. Register works and returns ids
    a = auth.register_business_owner(
        "Owner.A@Example.com ", "secret123", "Shine Jewels", "Jewellery",
        "+91 98765 43210", db_path=db)
    assert a["email"] == "owner.a@example.com" and a["business_id"]
    print("PASS: registration works (email is cleaned and lower-cased)")

    # 2. Password is stored hashed, never as plain text
    with get_db(db) as conn:
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    assert stored != "secret123" and stored.startswith("$2")
    print("PASS: password is stored as a bcrypt hash")

    # 3. Duplicate email is rejected (even with different capitals)
    expect_error(auth.register_business_owner, "OWNER.A@example.com", "secret123",
                 "Copy Shop", "Jewellery", db_path=db)
    print("PASS: duplicate email is rejected")

    # 4. Validation rules
    expect_error(auth.register_business_owner, "not-an-email", "secret123",
                 "X Shop", "Jewellery", db_path=db)
    expect_error(auth.register_business_owner, "b@example.com", "short1",
                 "X Shop", "Jewellery", db_path=db)
    expect_error(auth.register_business_owner, "b@example.com", "onlyletters",
                 "X Shop", "Jewellery", db_path=db)
    expect_error(auth.register_business_owner, "b@example.com", "secret123",
                 "X Shop", "NotACategory", db_path=db)
    expect_error(auth.register_business_owner, "b@example.com", "secret123",
                 "X Shop", "Jewellery", "98765", db_path=db)
    print("PASS: bad email / weak password / bad category / bad WhatsApp rejected")

    # 5. Failed registration must not leave a half-created user behind
    with get_db(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    print("PASS: failed registrations leave no partial data")

    # 6. Login: right password, wrong password, unknown email
    info = auth.login("owner.a@example.com", "secret123", db_path=db)
    assert info["business_name"] == "Shine Jewels"
    msg_wrong = expect_error(auth.login, "owner.a@example.com", "wrongpass1", db_path=db)
    msg_unknown = expect_error(auth.login, "nobody@example.com", "secret123", db_path=db)
    assert msg_wrong == msg_unknown  # same message: does not reveal which emails exist
    print("PASS: login works; errors are identical for wrong password / unknown email")

    # 7. Data isolation: updating business B never touches business A
    b = auth.register_business_owner(
        "owner.b@example.com", "secret456", "Urban Wear", "Clothing & Fashion",
        db_path=db)
    auth.update_business_profile(b["user_id"], "Urban Wear Pro", "Clothing & Fashion",
                                 "+919999988888", db_path=db)
    prof_a = auth.get_business_profile(a["user_id"], db_path=db)
    prof_b = auth.get_business_profile(b["user_id"], db_path=db)
    assert prof_a["business_name"] == "Shine Jewels"
    assert prof_b["business_name"] == "Urban Wear Pro"
    assert prof_a["whatsapp_number"] == "+919876543210"
    print("PASS: two businesses are isolated from each other")

    # 8. Change password
    expect_error(auth.change_password, a["user_id"], "wrong-old1", "newpass123", db_path=db)
    auth.change_password(a["user_id"], "secret123", "newpass123", db_path=db)
    expect_error(auth.login, "owner.a@example.com", "secret123", db_path=db)
    auth.login("owner.a@example.com", "newpass123", db_path=db)
    print("PASS: password change works (old password stops working)")

    print("\nAll Phase 2 tests passed.")


if __name__ == "__main__":
    run()
