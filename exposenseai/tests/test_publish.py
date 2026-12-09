"""Phase 4 tests: publishing, form versions and QR codes.

Run from the project root with:  python -m tests.test_publish
"""
import os
import tempfile
from pathlib import Path

from database.connection import get_db
from database.schema import init_db
from services import auth_service as auth
from services import form_service as fs
from services import publish_service as ps
from services.form_service import FormError

BASE = "http://localhost:8501"
PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def expect_error(func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except FormError as err:
        return str(err)
    raise AssertionError(f"{func.__name__} should have raised an error")


def run():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "test.db")
    qr_dir = Path(tmp) / "qr"
    init_db(db)
    kw = dict(db_path=db)
    pkw = dict(base_url=BASE, qr_dir=qr_dir, db_path=db)

    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels",
                                     "Jewellery", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty",
                                     "Real Estate", db_path=db)
    a, b = A["business_id"], B["business_id"]

    fid = fs.create_form(a, "Diwali Enquiry", "Festive offers", **kw)

    # 1. First publish: version 1, token, QR file, URL, status
    res = ps.publish_form(a, fid, **pkw)
    assert res["version_number"] == 1
    assert res["qr_url"] == f"{BASE}/?form={res['token']}"
    png = (qr_dir / res["image_filename"]).read_bytes()
    assert png.startswith(PNG_HEADER)
    status = ps.get_publish_status(a, fid, **kw)
    assert status["published"] and status["status"] == "published"
    assert status["active_version"] == 1 and not status["has_changes"]
    print("PASS: publish creates version 1, a token, a QR URL and a real PNG file")

    # 2. Publishing again with no changes is refused (printed QR stays valid)
    expect_error(ps.publish_form, a, fid, **pkw)
    assert len(ps.get_versions(a, fid, **kw)) == 1
    print("PASS: republishing without changes is refused (QR stays valid)")

    # 3. The published snapshot is frozen: editing the draft does not change it
    token1 = res["token"]
    intent = next(f for f in fs.get_form(a, fid, **kw)["fields"] if f["system_key"] == "intent")
    fs.add_option(a, intent["id"], "Corporate Gifting", **kw)
    assert ps.get_publish_status(a, fid, **kw)["has_changes"] is True
    live = ps.resolve_token(token1, **kw)
    assert "Corporate Gifting" not in next(
        f for f in live["snapshot"]["fields"] if f["key"] == "intent")["options"]
    print("PASS: editing the draft does not change the live version")

    # 4. Republish: version 2, new token/QR, old one outdated
    res2 = ps.publish_form(a, fid, **pkw)
    assert res2["version_number"] == 2 and res2["token"] != token1
    versions = ps.get_versions(a, fid, **kw)
    assert [v["version_number"] for v in versions] == [2, 1]
    assert [bool(v["is_active"]) for v in versions] == [True, False]
    with get_db(db) as conn:
        active_qr = conn.execute(
            "SELECT COUNT(*) FROM qr_codes q JOIN form_versions v ON v.id=q.form_version_id "
            "WHERE v.form_id=? AND q.is_active=1", (fid,)).fetchone()[0]
    assert active_qr == 1
    assert (qr_dir / res["image_filename"]).exists()       # old image kept for history
    print("PASS: republish creates version 2 + new QR; version 1 is marked outdated")

    # 5. Scanning: new token is live, old token is outdated, unknown token is None
    new_live = ps.resolve_token(res2["token"], **kw)
    assert new_live["is_live"] and new_live["business_id"] == a and new_live["form_id"] == fid
    assert "Corporate Gifting" in next(
        f for f in new_live["snapshot"]["fields"] if f["key"] == "intent")["options"]
    old = ps.resolve_token(token1, **kw)
    assert old is not None and old["is_live"] is False
    assert ps.resolve_token("does-not-exist", **kw) is None
    assert ps.resolve_token("", **kw) is None
    print("PASS: tokens resolve to the right business/form; old QR is not live")

    # 6. Two businesses: independent tokens, correct owner, no cross access
    fid_b = fs.create_form(b, "Property Enquiry", **kw)
    res_b = ps.publish_form(b, fid_b, **pkw)
    assert res_b["token"] not in (token1, res2["token"])
    rb = ps.resolve_token(res_b["token"], **kw)
    assert rb["business_id"] == b and rb["business_name"] == "Home Realty"
    expect_error(ps.publish_form, b, fid, **pkw)
    expect_error(ps.archive_form, b, fid, **kw)
    expect_error(ps.get_versions, b, fid, **kw)
    expect_error(ps.get_qr_image, b, res2["version_id"], qr_dir=qr_dir, db_path=db)
    expect_error(ps.get_publish_status, b, fid, **kw)
    assert [r["form_id"] for r in ps.list_published(b, **kw)] == [fid_b]
    print("PASS: businesses get separate QR codes and cannot access each other's")

    # 7. Publish is blocked while the form is not valid
    fid_bad = fs.create_form(a, "Broken", prefill_intent=False, **kw)
    dd = fs.add_field(a, fid_bad, "Metal", "dropdown", options=["Gold"], **kw)
    msg = expect_error(ps.publish_form, a, fid_bad, **pkw)
    assert "Metal" in msg
    assert ps.get_publish_status(a, fid_bad, **kw)["status"] == "draft"
    fs.add_option(a, dd, "Silver", **kw)
    ps.publish_form(a, fid_bad, **pkw)
    assert len(ps.list_published(a, **kw)) == 2           # multiple forms per business
    print("PASS: invalid forms cannot be published; one business can have many live forms")

    # 8. QR image download (and re-creation when the file is missing)
    data = ps.get_qr_image(a, res2["version_id"], qr_dir=qr_dir, db_path=db)
    assert data.startswith(PNG_HEADER)
    (qr_dir / res2["image_filename"]).unlink()
    assert ps.get_qr_image(a, res2["version_id"], qr_dir=qr_dir, db_path=db).startswith(PNG_HEADER)
    assert ps.download_name("Diwali Enquiry!", 2) == "diwali-enquiry_v2_qr.png"
    print("PASS: QR image can be downloaded and is re-created if the file is lost")

    # 9. A failed QR creation leaves nothing half-done
    fid_x = fs.create_form(a, "Rollback Test", prefill_intent=False, **kw)
    real = ps.make_qr_png
    def boom(url, path):
        Path(path).write_bytes(b"partial")
        raise OSError("disk full")
    ps.make_qr_png = boom
    try:
        try:
            ps.publish_form(a, fid_x, **pkw)
            raise AssertionError("should have failed")
        except OSError:
            pass
    finally:
        ps.make_qr_png = real
    with get_db(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM form_versions WHERE form_id=?", (fid_x,)).fetchone()[0] == 0
    assert fs.get_form(a, fid_x, **kw)["status"] == "draft"
    assert not any("form%d_" % fid_x in p.name for p in qr_dir.iterdir())
    print("PASS: if QR creation fails, the database change is rolled back")

    # 10. Archive switches the QR off; the form can be published again later
    ps.archive_form(a, fid, **kw)
    assert ps.resolve_token(res2["token"], **kw)["is_live"] is False
    assert ps.get_publish_status(a, fid, **kw)["status"] == "archived"
    assert fid not in [r["form_id"] for r in ps.list_published(a, **kw)]
    res3 = ps.publish_form(a, fid, **pkw)
    assert res3["version_number"] == 3
    assert ps.resolve_token(res3["token"], **kw)["is_live"]
    print("PASS: archiving switches the QR off; republishing makes version 3")

    # 11. Published forms cannot be deleted; drafts still can
    expect_error(fs.delete_form, a, fid, **kw)
    fs.delete_form(a, fid_x, **kw)
    print("PASS: published forms are protected from deletion")

    # 12. Snapshot can be turned back into a renderable form
    form = ps.snapshot_to_form(ps.resolve_token(res3["token"], **kw)["snapshot"])
    assert form["fields"][0]["id"] == 1 and form["fields"][0]["label"]
    intent_f = next(f for f in form["fields"] if f["system_key"] == "intent")
    assert "Corporate Gifting" in [o["option_label"] for o in intent_f["options"]]
    print("PASS: snapshot converts back into a form the public page can draw")

    # 13. Changing the web address (e.g. localhost -> phone/real domain) allows a fresh QR
    new_base = "http://192.168.1.7:8501"
    fid_u = fs.create_form(a, "Address Test", prefill_intent=False, **kw)
    ps.publish_form(a, fid_u, **pkw)
    st_same = ps.get_publish_status(a, fid_u, base_url=BASE, **kw)
    assert st_same["url_outdated"] is False and not st_same["has_changes"]
    st_new = ps.get_publish_status(a, fid_u, base_url=new_base, **kw)
    assert st_new["url_outdated"] is True and not st_new["has_changes"]
    res_u = ps.publish_form(a, fid_u, base_url=new_base, qr_dir=qr_dir, db_path=db)
    assert res_u["version_number"] == 2 and res_u["qr_url"].startswith(new_base)
    expect_error(ps.publish_form, a, fid_u, base_url=new_base, qr_dir=qr_dir, db_path=db)
    print("PASS: a changed web address allows a new QR code even if the form is unchanged")

    print("\nAll Phase 4 tests passed.")


if __name__ == "__main__":
    run()
