"""Email sign-in (demo mode): admin email, ask-the-name-once, thanh_phat storage names, unique names."""

import pytest
from fastapi.testclient import TestClient

from litebricks.api.app import create_app
from litebricks.catalog.accounts import NameTaken, canonical_email, slugify_name
from litebricks.errors import BadRequest, NotFound
from litebricks.runtime import Runtime


@pytest.fixture
def ert(tmp_path, monkeypatch):
    """A runtime with email sign-in turned on (blob-backed when LITEBRICKS_TEST_AZURE=all, like the rt fixture)."""
    import os
    import uuid

    kw = {"auth_mode": "email"}
    if os.environ.get("LITEBRICKS_TEST_AZURE") == "all":
        monkeypatch.setenv(
            "AZURE_STORAGE_CONNECTION_STRING",
            os.environ.get("AZURE_STORAGE_CONNECTION_STRING") or "UseDevelopmentStorage=true",
        )
        kw["storage_uri"] = f"az://litebricks-test/email-{uuid.uuid4().hex[:10]}"
    r = Runtime.open(tmp_path / "home", **kw)
    yield r
    if kw.get("storage_uri"):
        r.settings.storage._delete_prefix(r.settings.storage.prefix)
    r.close()


# ================================================================ pure helpers
@pytest.mark.parametrize(
    "raw,canon",
    [
        ("Admin@Gmail.com", "admin@gmail.com"),
        (
            "  T.hanh.Phat+demo@gmail.com ",
            "thanhphat@gmail.com",
        ),  # Gmail ignores dots and +tags: one person, one account
        ("someone@googlemail.com", "someone@gmail.com"),
    ],
)
def test_canonical_email(raw, canon):
    assert canonical_email(raw, ("gmail.com",)) == canon


@pytest.mark.parametrize("raw", ["", "nope", "a@b", "a b@gmail.com", "@gmail.com", ".@gmail.com", "x@yahoo.com"])
def test_bad_or_disallowed_email(raw):
    with pytest.raises(BadRequest):
        canonical_email(raw, ("gmail.com",))


@pytest.mark.parametrize(
    "name,slug",
    [
        ("Thanh Phat", "thanh_phat"),
        ("  thanh   PHAT  ", "thanh_phat"),
        ("Nguyễn Thành-Phát", "nguyen_thanh_phat"),
        ("Đặng Văn A", "dang_van_a"),
        ("Mary O'Neil", "mary_oneil"),
    ],
)
def test_slugify(name, slug):
    assert slugify_name(name) == slug


@pytest.mark.parametrize("name", ["", "a", "1abc", "!!!", "_x", "x" * 41, "   "])
def test_slugify_rejects(name):
    with pytest.raises(BadRequest):
        slugify_name(name)


# ================================================================ the flow
def test_disabled_by_default(rt):
    with pytest.raises(NotFound, match="not enabled"):
        rt.accounts.login("someone@gmail.com")


def test_admin_email_goes_to_admin(ert):
    r = ert.accounts.login("Admin@gmail.com")
    assert r["status"] == "OK" and r["user"]["name"] == "admin" and r["user"]["is_admin"] is True
    assert ert.catalog.authenticate(r["token"]).is_admin
    again = ert.accounts.login("admin@gmail.com", name="Whatever")  # a name is never asked or used for the admin
    assert again["user"]["display_name"] == "Admin"


def test_new_email_is_asked_for_a_name_once(ert):
    first = ert.accounts.login("thanh@gmail.com")
    assert first == {"status": "NEEDS_NAME", "email": "thanh@gmail.com"}
    assert [p["name"] for p in ert.catalog.list_principals() if p["name"] != "system"] == [
        "admin"
    ]  # nothing created yet

    reg = ert.accounts.login("thanh@gmail.com", name="Thanh Phat")
    assert reg["status"] == "OK" and reg["is_new"] and reg["user"]["name"] == "thanh_phat"
    assert reg["user"]["display_name"] == "Thanh Phat" and not reg["user"]["is_admin"]
    assert ert.catalog.authenticate(reg["token"]).name == "thanh_phat"

    back = ert.accounts.login("Thanh@Gmail.com")  # next time: recognised, not asked
    assert back["status"] == "OK" and not back["is_new"]
    assert back["user"]["name"] == "thanh_phat" and back["user"]["display_name"] == "Thanh Phat"
    assert ert.accounts.login("t.hanh+x@gmail.com")["user"]["name"] == "thanh_phat"  # Gmail alias of the same address


def test_storage_folder_uses_the_underscore_name(ert):
    ert.accounts.login("thanh@gmail.com", name="Thanh Phat")
    fs = ert.workspace.fs
    assert fs.is_dir("Users/thanh_phat")
    assert [e.name for e in fs.listdir("Users")] == [
        "thanh_phat"
    ]  # exact spelling (listing, since Windows ignores case)
    if ert.settings.storage.remote:  # in blob the path really is workspace/Users/thanh_phat/
        names = [
            b.name
            for b in ert.settings.storage._container.list_blobs(name_starts_with=ert.settings.storage.prefix + "/")
        ]
        assert any("/workspace/Users/thanh_phat/" in n for n in names)


def test_same_name_from_another_email_is_refused_then_another_name_works(ert):
    ert.accounts.login("thanh@gmail.com", name="Thanh Phat")
    for clash in ("Thanh Phat", "thanh phat", "  THANH   PHAT ", "thanh_phat"):
        with pytest.raises(NameTaken, match="choose another name"):
            ert.accounts.login("other@gmail.com", name=clash)
    assert ert.accounts.login("other@gmail.com")["status"] == "NEEDS_NAME"  # still not registered
    ok = ert.accounts.login("other@gmail.com", name="Thanh Phat 2")
    assert ok["user"]["name"] == "thanh_phat_2"


def test_name_cannot_clash_with_existing_or_reserved_accounts(ert):
    ert.catalog.create_user("bob")
    with pytest.raises(NameTaken):
        ert.accounts.login("b@gmail.com", name="Bob")
    for reserved in ("Admin", "system", "Root"):
        with pytest.raises(NameTaken, match="reserved"):
            ert.accounts.login("c@gmail.com", name=reserved)


def test_only_allowed_domains(ert):
    with pytest.raises(BadRequest, match="gmail.com"):
        ert.accounts.login("someone@yahoo.com", name="Someone")


# ================================================================ HTTP
def test_http_flow(ert):
    c = TestClient(create_app(ert, run_scheduler=False))
    assert c.get("/api/2.0/auth/config").json() == {"mode": "email"}  # no admin address leaked
    r = c.post("/api/2.0/auth/email", json={"email": "thanh@gmail.com"})
    assert r.status_code == 200 and r.json()["status"] == "NEEDS_NAME"
    r = c.post("/api/2.0/auth/email", json={"email": "thanh@gmail.com", "name": "Thanh Phat"})
    assert r.status_code == 200
    token = r.json()["token"]
    me = c.get("/api/2.0/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert (me["name"], me["display_name"], me["email"], me["is_admin"]) == (
        "thanh_phat",
        "Thanh Phat",
        "thanh@gmail.com",
        False,
    )
    assert me["home"] == "Users/thanh_phat"
    clash = c.post("/api/2.0/auth/email", json={"email": "x@gmail.com", "name": "thanh phat"})
    assert clash.status_code == 409 and clash.json()["error_code"] == "NAME_TAKEN"
    assert "choose another name" in clash.json()["message"]
    admin = c.post("/api/2.0/auth/email", json={"email": "admin@gmail.com"}).json()
    assert c.get("/api/2.0/principals", headers={"Authorization": f"Bearer {admin['token']}"}).status_code == 200
    assert c.get("/api/2.0/principals", headers={"Authorization": f"Bearer {token}"}).status_code in (200, 403)


def test_http_disabled_in_token_mode(rt):
    c = TestClient(create_app(rt, run_scheduler=False))
    assert c.get("/api/2.0/auth/config").json() == {"mode": "token"}
    assert c.post("/api/2.0/auth/email", json={"email": "admin@gmail.com"}).status_code == 404


def test_signin_is_rate_limited(ert):
    c = TestClient(create_app(ert, run_scheduler=False))
    codes = [c.post("/api/2.0/auth/email", json={"email": "a@gmail.com"}).status_code for _ in range(35)]
    assert 429 in codes and codes[0] == 200


def test_old_token_login_still_works_in_email_mode(ert):
    c = TestClient(create_app(ert, run_scheduler=False))
    tok = (ert.settings.home / "admin_token").read_text()
    assert c.get("/api/2.0/me", headers={"Authorization": f"Bearer {tok}"}).json()["name"] == "admin"
