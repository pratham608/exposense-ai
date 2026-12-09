"""Phase 3 tests: dynamic form builder, intent options, data isolation.

Run from the project root with:  python -m tests.test_forms
"""
import os
import tempfile

import config
from database.connection import get_db
from database.schema import init_db
from services import auth_service as auth
from services import form_service as fs
from services.form_service import FormError


def expect_error(func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except FormError as err:
        return str(err)
    raise AssertionError(f"{func.__name__} should have raised FormError")


def labels(form):
    return [f["label"] for f in form["fields"]]


def option_labels(field):
    return [o["option_label"] for o in field["options"]]


def run():
    db = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(db)
    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels",
                                     "Jewellery", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty",
                                     "Real Estate", db_path=db)
    a, b = A["business_id"], B["business_id"]

    # 1. New form: 3 mandatory fields + intent field with category suggestions
    fid = fs.create_form(a, "Diwali Enquiry", "Festive offers", db_path=db)
    form = fs.get_form(a, fid, db_path=db)
    assert [f["system_key"] for f in form["fields"]] == ["name", "phone", "email", "intent"]
    assert all(f["is_required"] for f in form["fields"][:3])
    assert option_labels(form["fields"][3]) == config.INTENT_SUGGESTIONS["Jewellery"]
    assert form["status"] == "draft"
    print("PASS: new form has mandatory fields + intent options from the database")

    # 2. Businesses are independent
    fid_b = fs.create_form(b, "Property Enquiry", db_path=db)
    form_b = fs.get_form(b, fid_b, db_path=db)
    assert option_labels(form_b["fields"][3]) == ["Investment", "Personal Use", "Rental Purpose"]
    intent_a = form["fields"][3]
    fs.add_option(a, intent_a["id"], "Corporate Gifting", db_path=db)
    form_b = fs.get_form(b, fid_b, db_path=db)
    assert "Corporate Gifting" not in option_labels(form_b["fields"][3])
    print("PASS: two businesses have independent intent options")

    # 3. Mandatory fields are protected
    name_id = form["fields"][0]["id"]
    expect_error(fs.delete_field, a, name_id, db_path=db)
    expect_error(fs.update_field, a, name_id, is_required=False, db_path=db)
    expect_error(fs.update_field, a, name_id, field_type="number", db_path=db)
    fs.update_field(a, name_id, label="Full Name", db_path=db)
    assert fs.get_form(a, fid, db_path=db)["fields"][0]["label"] == "Full Name"
    print("PASS: name/phone/email cannot be removed or made optional (label can change)")

    # 4. Custom fields of every type
    ids = {}
    for ftype in fs.FIELD_TYPES:
        opts = ["One", "Two", "Three"] if ftype in fs.CHOICE_TYPES else None
        ids[ftype] = fs.add_field(a, fid, f"Custom {ftype}", ftype,
                                  is_required=(ftype == "number"), options=opts, db_path=db)
    form = fs.get_form(a, fid, db_path=db)
    assert len(form["fields"]) == 4 + len(fs.FIELD_TYPES)
    types_in_form = {f["field_type"] for f in form["fields"]}
    assert set(fs.FIELD_TYPES) <= types_in_form
    radio = next(f for f in form["fields"] if f["id"] == ids["radio"])
    assert option_labels(radio) == ["One", "Two", "Three"]
    num = next(f for f in form["fields"] if f["id"] == ids["number"])
    assert num["is_required"] is True
    print("PASS: all 7 field types can be added (required/optional, with options)")

    # 5. Label / type validation
    expect_error(fs.add_field, a, fid, "custom SHORT_TEXT", "short_text", db_path=db)
    expect_error(fs.add_field, a, fid, "Full name", "short_text", db_path=db)
    expect_error(fs.add_field, a, fid, "   ", "short_text", db_path=db)
    expect_error(fs.add_field, a, fid, "Weird", "hologram", db_path=db)
    expect_error(fs.add_field, a, fid, "Pick", "dropdown", options=["x", "X"], db_path=db)
    print("PASS: duplicate labels, empty labels, unknown types and duplicate options rejected")

    # 6. Options: add, rename, delete, reorder
    fid2 = fs.create_form(a, "Options Test", prefill_intent=False, db_path=db)
    intent_id = fs.add_intent_field(a, fid2, options=["Alpha", "Beta"], db_path=db)
    fs.add_option(a, intent_id, "Gamma", db_path=db)
    expect_error(fs.add_option, a, intent_id, "gamma", db_path=db)
    f2 = fs.get_form(a, fid2, db_path=db)
    opts = f2["fields"][-1]["options"]
    fs.update_option(a, opts[0]["id"], "Alpha Prime", db_path=db)
    expect_error(fs.update_option, a, opts[0]["id"], "Beta", db_path=db)
    fs.move_option(a, opts[2]["id"], "up", db_path=db)       # Gamma above Beta
    assert option_labels(fs.get_form(a, fid2, db_path=db)["fields"][-1]) == ["Alpha Prime", "Gamma", "Beta"]
    fs.move_option(a, opts[0]["id"], "up", db_path=db)       # already first: no change
    fs.move_option(a, opts[0]["id"], "down", db_path=db)
    assert option_labels(fs.get_form(a, fid2, db_path=db)["fields"][-1]) == ["Gamma", "Alpha Prime", "Beta"]
    fs.delete_option(a, opts[1]["id"], db_path=db)
    last = fs.get_form(a, fid2, db_path=db)["fields"][-1]
    assert option_labels(last) == ["Gamma", "Alpha Prime"]
    assert [o["sort_order"] for o in last["options"]] == [0, 1]
    text_field = fs.add_field(a, fid2, "Notes", "long_text", db_path=db)
    expect_error(fs.add_option, a, text_field, "nope", db_path=db)
    print("PASS: options can be created, edited, deleted and reordered")

    # 7. Reorder fields
    f2 = fs.get_form(a, fid2, db_path=db)
    assert labels(f2)[-2:] == [fs.DEFAULT_INTENT_LABEL, "Notes"]
    fs.move_field(a, text_field, "up", db_path=db)
    assert labels(fs.get_form(a, fid2, db_path=db))[-2:] == ["Notes", fs.DEFAULT_INTENT_LABEL]
    fs.move_field(a, f2["fields"][0]["id"], "up", db_path=db)   # first one: no error
    fs.delete_field(a, text_field, db_path=db)
    orders = [f["sort_order"] for f in fs.get_form(a, fid2, db_path=db)["fields"]]
    assert orders == list(range(len(orders)))
    print("PASS: fields can be reordered and deleted (order stays 0,1,2...)")

    # 8. Only one intent field; type rules
    expect_error(fs.add_intent_field, a, fid2, options=["x", "y"], db_path=db)
    expect_error(fs.update_field, a, intent_id, field_type="checkbox", db_path=db)
    fs.update_field(a, intent_id, field_type="radio", db_path=db)
    fs.delete_field(a, intent_id, db_path=db)
    fs.add_intent_field(a, fid2, "Occasion", "radio", ["Wedding", "Gift"], db_path=db)
    print("PASS: one intent field per form; it can be removed and re-added")

    # 9. Data isolation: business B cannot touch business A's data
    some_field = fs.get_form(a, fid, db_path=db)["fields"][4]["id"]
    some_option = intent_a["options"][0]["id"]
    expect_error(fs.get_form, b, fid, db_path=db)
    expect_error(fs.update_form_details, b, fid, "Hacked", db_path=db)
    expect_error(fs.add_field, b, fid, "Spy", "short_text", db_path=db)
    expect_error(fs.update_field, b, some_field, label="Hacked", db_path=db)
    expect_error(fs.delete_field, b, some_field, db_path=db)
    expect_error(fs.move_field, b, some_field, "up", db_path=db)
    expect_error(fs.add_option, b, intent_a["id"], "Spy", db_path=db)
    expect_error(fs.update_option, b, some_option, "Hacked", db_path=db)
    expect_error(fs.delete_option, b, some_option, db_path=db)
    expect_error(fs.move_option, b, some_option, "up", db_path=db)
    expect_error(fs.delete_form, b, fid, db_path=db)
    assert fs.get_form(a, fid, db_path=db)["title"] == "Diwali Enquiry"
    assert all(f["id"] != fid for f in fs.list_forms(b, db_path=db))
    print("PASS: a business cannot read or change another business's forms")

    # 10. Publish checklist
    fid3 = fs.create_form(a, "Checklist", prefill_intent=False, db_path=db)
    res = fs.validate_for_publish(fs.get_form(a, fid3, db_path=db))
    assert res["errors"] == [] and len(res["warnings"]) == 1      # no intent -> warning only
    dd = fs.add_field(a, fid3, "Metal", "dropdown", options=["Gold"], db_path=db)
    res = fs.validate_for_publish(fs.get_form(a, fid3, db_path=db))
    assert len(res["errors"]) == 1
    fs.add_option(a, dd, "Silver", db_path=db)
    res = fs.validate_for_publish(fs.get_form(a, fid3, db_path=db))
    assert res["errors"] == []
    print("PASS: publish checklist finds forms that are not ready")

    # 11. Delete a form (cascade) + listing
    forms = fs.list_forms(a, db_path=db)
    assert len(forms) == 3 and all(f["field_count"] >= 3 for f in forms)
    fs.delete_form(a, fid3, db_path=db)
    with get_db(db) as conn:
        left = conn.execute("SELECT COUNT(*) FROM form_fields WHERE form_id = ?", (fid3,)).fetchone()[0]
        orphan = conn.execute("SELECT COUNT(*) FROM field_options WHERE field_id NOT IN "
                              "(SELECT id FROM form_fields)").fetchone()[0]
    assert left == 0 and orphan == 0 and len(fs.list_forms(a, db_path=db)) == 2
    print("PASS: deleting a draft form removes its fields and options")

    print("\nAll Phase 3 tests passed.")


if __name__ == "__main__":
    run()
