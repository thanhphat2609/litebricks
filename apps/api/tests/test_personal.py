"""My workspace, my database: every user gets a catalog of their own at the first sign-in."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from test_email_login import ert  # noqa: F401 - fixture

from litebricks.errors import BadRequest, NotFound, PermissionDenied


@pytest.fixture
def two(ert):  # noqa: F811
    for mail, name in (("an@gmail.com", "An"), ("binh@gmail.com", "Binh")):
        ert.accounts.login(mail, name=name)
    return ert, ert.principal("an"), ert.principal("binh")


def test_new_user_can_work_without_an_admin(two):
    rt, an, _ = two
    assert [c.name for c in rt.catalog.list_catalogs(an)] == ["an"]
    assert {s.name for s in rt.catalog.list_schemas(an, "an")} == {"raw", "silver", "gold"}
    rt.sql.execute(an, "CREATE TABLE an.raw.t AS SELECT 1 AS id")
    assert rt.sql.execute(an, "SELECT * FROM an.raw.t").rows == [[1]]
    assert rt.workspace.fs.is_dir("Users/an")


def test_others_see_it_only_after_sharing(two):
    rt, an, binh = two
    rt.sql.execute(an, "CREATE TABLE an.gold.sales AS SELECT 1 AS id")
    rt.sql.execute(an, "CREATE TABLE an.gold.secret AS SELECT 2 AS id")
    assert [c.name for c in rt.catalog.list_catalogs(binh)] == ["binh"]
    with pytest.raises((PermissionDenied, NotFound)):
        rt.sql.execute(binh, "SELECT * FROM an.gold.sales")

    rt.catalog.share(an, "table", "an.gold.sales", "binh")
    assert rt.sql.execute(binh, "SELECT * FROM an.gold.sales").rows == [[1]]
    assert [t.name for t in rt.catalog.list_tables(binh, "an", "gold")] == ["sales"]  # and nothing else
    for denied in (
        "SELECT * FROM an.gold.secret",
        "INSERT INTO an.gold.sales VALUES (3)",
        "CREATE TABLE an.gold.x AS SELECT 1 a",
    ):
        with pytest.raises((PermissionDenied, NotFound)):
            rt.sql.execute(binh, denied)

    rt.catalog.share(an, "schema", "an.gold", "binh", write=True)
    rt.sql.execute(binh, "INSERT INTO an.gold.sales VALUES (3)")
    assert rt.sql.execute(binh, "SELECT count(*) FROM an.gold.secret").rows == [[1]]


def test_sql_grants_work_too(two):
    rt, an, binh = two
    rt.sql.execute(an, "CREATE TABLE an.gold.t AS SELECT 7 AS id")
    for g in ("USE CATALOG ON CATALOG an", "USE SCHEMA ON SCHEMA an.gold", "SELECT ON TABLE an.gold.t"):
        rt.sql.execute(an, f"GRANT {g} TO binh")
    assert rt.sql.execute(binh, "SELECT id FROM an.gold.t").rows == [[7]]


def test_only_the_owner_can_share(two):
    rt, an, binh = two
    rt.catalog.share(an, "catalog", "an", "binh", write=True)
    with pytest.raises(PermissionDenied):
        rt.catalog.share(binh, "schema", "an.raw", "admin")
    with pytest.raises(NotFound):
        rt.catalog.share(an, "schema", "an.raw", "nobody")
    with pytest.raises(BadRequest, match="your own"):
        rt.catalog.share(an, "schema", "an.raw", "an")


def test_signing_in_again_keeps_what_the_user_changed(two):
    rt, an, _ = two
    rt.catalog.delete_schema(an, "an.silver")
    rt.accounts.login("an@gmail.com")
    assert {s.name for s in rt.catalog.list_schemas(an, "an")} == {"raw", "gold"}
    rt.catalog.delete_catalog(an, "an", force=True)
    assert rt.accounts.login("an@gmail.com")["user"]["database"] == "an"  # dropped: they get a new, empty one
    assert len(rt.catalog.list_schemas(an, "an")) == 3


def test_a_name_that_is_taken_or_a_keyword(rt, admin):
    rt.catalog.create_catalog(admin, "sales")
    names = {
        u: rt.databases.ensure(rt.catalog.create_user(u)) for u in ("sales", "select", "temp", "a.b@x.com", "9lives")
    }
    assert names == {
        "sales": "sales_2",
        "select": "select_db",
        "temp": "temp_db",
        "a.b@x.com": "a_b",
        "9lives": "u_9lives",
    }
    for u, db in names.items():
        assert rt.databases.ensure(rt.principal(u)) == db  # the same one every time
        rt.sql.execute(rt.principal(u), f"CREATE TABLE {db}.raw.t AS SELECT 1 AS id")
    assert rt.catalog._catalog("sales").owner == "admin"
    assert rt.databases.ensure(admin) == "main"


def test_two_requests_at_once_make_one_database(rt):
    p = rt.catalog.create_user("cam")
    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(lambda _: rt.databases.ensure(p), range(16))) == {"cam"}
    assert [c.name for c in rt.catalog.list_catalogs(p)] == ["cam"]
