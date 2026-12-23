import pytest

from litebricks.catalog.service import CatalogService
from litebricks.catalog.store import Metastore
from litebricks.config import load_settings
from litebricks.errors import AlreadyExists, BadRequest, Conflict, InvalidName, NotFound, PermissionDenied


@pytest.fixture
def cat(tmp_path):
    s = load_settings(tmp_path / "home")
    svc = CatalogService(s, Metastore(s.metastore_path, s.metastore_url))
    svc.create_user("admin", is_admin=True)
    return svc


@pytest.fixture
def admin(cat):
    return cat.get_principal("admin")


def mkuser(cat, name):
    cat.create_user(name)
    return cat.get_principal(name)


# ---------------------------------------------------------------- names
@pytest.mark.parametrize("bad", ["", "1abc", "a-b", "a b", "a.b", "__x", "x" * 129, "../x", "a/b"])
def test_invalid_identifiers_rejected(cat, admin, bad):
    with pytest.raises(InvalidName):
        cat.create_catalog(admin, bad)


def test_identifiers_are_case_insensitive(cat, admin):
    cat.create_catalog(admin, "Sales")
    assert cat.get_catalog(admin, "SALES").name == "sales"
    with pytest.raises(AlreadyExists):
        cat.create_catalog(admin, "sALES")


# ---------------------------------------------------------------- crud
def test_catalog_schema_table_lifecycle(cat, admin):
    cat.create_catalog(admin, "c1", comment="hello")
    cat.create_schema(admin, "c1", "s1")
    info = cat.register_table(admin, "c1.s1.t1", "MANAGED")
    assert info.full_name == "c1.s1.t1" and info.owner == "admin"
    assert info.storage_location.endswith("t1")
    assert [t.name for t in cat.list_tables(admin, "c1", "s1")] == ["t1"]
    with pytest.raises(AlreadyExists):
        cat.register_table(admin, "c1.s1.t1", "MANAGED")
    cat.update_table(admin, "c1.s1.t1", comment="note")
    assert cat.get_table(admin, "c1.s1.t1").comment == "note"
    cat.unregister_table(admin, "c1.s1.t1")
    with pytest.raises(NotFound):
        cat.get_table(admin, "c1.s1.t1")


def test_if_not_exists(cat, admin):
    a = cat.create_catalog(admin, "c1")
    b = cat.create_catalog(admin, "c1", if_not_exists=True)
    assert a.created_at == b.created_at


def test_three_level_name_enforced(cat, admin):
    with pytest.raises(InvalidName):
        cat.register_table(admin, "s1.t1", "MANAGED")


def test_non_empty_catalog_needs_force(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    with pytest.raises(Conflict):
        cat.delete_catalog(admin, "c1")
    cat.delete_catalog(admin, "c1", force=True)
    with pytest.raises(NotFound):
        cat.get_catalog(admin, "c1")


def test_force_delete_cascades_children_and_grants(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    cat.register_table(admin, "c1.s1.t1", "MANAGED")
    mkuser(cat, "u1")
    cat.grant(admin, "TABLE", "c1.s1.t1", "u1", ["SELECT"])
    cat.delete_catalog(admin, "c1", force=True)
    assert cat.store.query("SELECT * FROM tables") == []
    assert cat.store.query("SELECT * FROM grants") == []


def test_catalog_delete_removes_managed_dir(cat, admin):
    cat.create_catalog(admin, "c1")
    d = cat.settings.catalogs_dir / "c1"
    assert d.exists()
    cat.delete_catalog(admin, "c1")
    assert not d.exists()


def test_external_table_admin_only_and_data_kept(cat, admin, tmp_path):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    ext = tmp_path / "ext"
    ext.mkdir()
    (ext / "keep.txt").write_text("x")
    cat.register_table(admin, "c1.s1.e", "EXTERNAL", storage_location=str(ext))
    cat.unregister_table(admin, "c1.s1.e")
    assert (ext / "keep.txt").exists()  # metadata only
    u = mkuser(cat, "u1")
    cat.grant(admin, "CATALOG", "c1", "u1", ["USE CATALOG"])
    cat.grant(admin, "SCHEMA", "c1.s1", "u1", ["USE SCHEMA", "CREATE TABLE"])
    with pytest.raises(PermissionDenied):
        cat.register_table(u, "c1.s1.e2", "EXTERNAL", storage_location=str(ext))


# ---------------------------------------------------------------- permissions
def test_new_user_sees_and_can_do_nothing(cat, admin):
    cat.create_catalog(admin, "c1")
    u = mkuser(cat, "u1")
    assert cat.list_catalogs(u) == []
    with pytest.raises(PermissionDenied):
        cat.get_catalog(u, "c1")
    with pytest.raises(PermissionDenied):
        cat.create_catalog(u, "c2")


def test_usage_chain_is_required_for_select(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    cat.register_table(admin, "c1.s1.t1", "MANAGED")
    u = mkuser(cat, "u1")
    cat.grant(admin, "TABLE", "c1.s1.t1", "u1", ["SELECT"])
    with pytest.raises(PermissionDenied, match="USE CATALOG"):
        cat.get_table(u, "c1.s1.t1")
    cat.grant(admin, "CATALOG", "c1", "u1", ["USE CATALOG"])
    with pytest.raises(PermissionDenied, match="USE SCHEMA"):
        cat.get_table(u, "c1.s1.t1")
    cat.grant(admin, "SCHEMA", "c1.s1", "u1", ["USE SCHEMA"])
    assert cat.get_table(u, "c1.s1.t1").name == "t1"


def test_grant_inherits_downward_and_revoke_works(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    cat.register_table(admin, "c1.s1.t1", "MANAGED")
    cat.register_table(admin, "c1.s1.t2", "MANAGED")
    u = mkuser(cat, "u1")
    cat.grant(admin, "CATALOG", "c1", "u1", ["USE CATALOG", "USE SCHEMA", "SELECT"])
    assert {t.name for t in cat.list_tables(u, "c1", "s1")} == {"t1", "t2"}
    cat.revoke(admin, "CATALOG", "c1", "u1", ["SELECT"])
    assert cat.list_tables(u, "c1", "s1") == []


def test_all_privileges_expands(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    cat.register_table(admin, "c1.s1.t1", "MANAGED")
    u = mkuser(cat, "u1")
    cat.grant(admin, "CATALOG", "c1", "u1", ["ALL PRIVILEGES"])
    ev = cat.authz(u)
    assert ev.has("SELECT", "TABLE", "c1.s1.t1") and ev.has("MODIFY", "TABLE", "c1.s1.t1")
    assert ev.can_use_schema("c1", "s1")


def test_invalid_privilege_for_securable_rejected(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    cat.register_table(admin, "c1.s1.t1", "MANAGED")
    mkuser(cat, "u1")
    with pytest.raises(BadRequest):
        cat.grant(admin, "TABLE", "c1.s1.t1", "u1", ["USE CATALOG"])


def test_grant_to_unknown_principal_rejected(cat, admin):
    cat.create_catalog(admin, "c1")
    with pytest.raises(NotFound):
        cat.grant(admin, "CATALOG", "c1", "ghost", ["USE CATALOG"])


def test_only_owner_or_admin_can_grant(cat, admin):
    cat.create_catalog(admin, "c1")
    u = mkuser(cat, "u1")
    mkuser(cat, "u2")
    cat.grant(admin, "CATALOG", "c1", "u1", ["USE CATALOG", "SELECT"])
    with pytest.raises(PermissionDenied):
        cat.grant(u, "CATALOG", "c1", "u2", ["USE CATALOG"])


def test_ownership_transfer_and_owner_rights(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    u = mkuser(cat, "u1")
    cat.set_owner(admin, "CATALOG", "c1", "u1")
    assert cat.authz(u).has("USE CATALOG", "CATALOG", "c1")
    cat.create_schema(u, "c1", "s2")
    mkuser(cat, "u2")
    cat.grant(u, "SCHEMA", "c1.s2", "u2", ["USE SCHEMA"])


def test_schema_owner_does_not_bypass_use_catalog(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    u = mkuser(cat, "u1")
    cat.set_owner(admin, "SCHEMA", "c1.s1", "u1")
    with pytest.raises(PermissionDenied, match="USE CATALOG"):
        cat.register_table(u, "c1.s1.t", "MANAGED")


def test_group_grants_apply_transitively(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_group("eng")
    cat.create_group("all_eng")
    mkuser(cat, "u1")
    cat.add_group_member("eng", "u1")
    cat.add_group_member("all_eng", "eng")
    cat.grant(admin, "CATALOG", "c1", "all_eng", ["USE CATALOG"])
    u = cat.get_principal("u1")
    assert cat.get_catalog(u, "c1").name == "c1"


def test_leaving_a_group_takes_its_grants_away(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_group("eng")
    mkuser(cat, "u1")
    cat.grant(admin, "CATALOG", "c1", "eng", ["USE CATALOG"])
    cat.add_group_member("eng", "u1")
    assert cat.list_groups() == {"eng": ["u1"]}
    cat.remove_group_member("eng", "u1")
    assert cat.list_groups() == {"eng": []}
    assert cat.list_catalogs(cat.get_principal("u1")) == []
    with pytest.raises(NotFound):
        cat.remove_group_member("eng", "u1")


def test_account_users_grant(cat, admin):
    cat.create_catalog(admin, "c1")
    u = mkuser(cat, "u1")
    cat.grant(admin, "CATALOG", "c1", "account users", ["USE CATALOG"])
    assert [c.name for c in cat.list_catalogs(u)] == ["c1"]


# ---------------------------------------------------------------- volumes
def test_volume_path_resolution_and_escape(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    v = cat.create_volume(admin, "c1.s1.raw")
    p = cat.resolve_volume_path(admin, "/Volumes/c1/s1/raw/a/b.csv")
    assert str(p).startswith(str(__import__("pathlib").Path(v.storage_location).resolve()))
    with pytest.raises(PermissionDenied):
        cat.resolve_volume_path(admin, "/Volumes/c1/s1/raw/../../../etc/passwd")
    with pytest.raises(BadRequest):
        cat.resolve_volume_path(admin, "/tmp/x")


def test_volume_requires_read_privilege(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    cat.create_volume(admin, "c1.s1.raw")
    u = mkuser(cat, "u1")
    cat.grant(admin, "CATALOG", "c1", "u1", ["USE CATALOG", "USE SCHEMA"])
    with pytest.raises(PermissionDenied):
        cat.resolve_volume_path(u, "/Volumes/c1/s1/raw/x")
    cat.grant(admin, "VOLUME", "c1.s1.raw", "u1", ["READ VOLUME"])
    cat.resolve_volume_path(u, "/Volumes/c1/s1/raw/x")
    with pytest.raises(PermissionDenied):
        cat.resolve_volume_path(u, "/Volumes/c1/s1/raw/x", write=True)


# ---------------------------------------------------------------- lineage / audit
def test_lineage_and_visibility(cat, admin):
    cat.create_catalog(admin, "c1")
    cat.create_schema(admin, "c1", "s1")
    for t in ("a", "b"):
        cat.register_table(admin, f"c1.s1.{t}", "MANAGED")
    cat.store.add_lineage(["c1.s1.a"], "c1.s1.b", "SQL")
    lin = cat.get_lineage(admin, "c1.s1.b")
    assert [x["name"] for x in lin["upstream"]] == ["c1.s1.a"]
    u = mkuser(cat, "u1")
    cat.grant(admin, "CATALOG", "c1", "u1", ["USE CATALOG", "USE SCHEMA"])
    cat.grant(admin, "TABLE", "c1.s1.b", "u1", ["SELECT"])
    assert cat.get_lineage(u, "c1.s1.b")["upstream"] == []  # cannot see table a


def test_audit_admin_only(cat, admin):
    cat.create_catalog(admin, "c1")
    assert any(a["action"] == "CREATE_CATALOG" for a in cat.list_audit(admin))
    with pytest.raises(PermissionDenied):
        cat.list_audit(mkuser(cat, "u1"))
