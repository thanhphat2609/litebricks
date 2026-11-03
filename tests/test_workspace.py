import pytest

from conftest import make_user
from litebricks.errors import AlreadyExists, BadRequest, Conflict, NotFound, PermissionDenied


def test_admin_crud_and_listing_order(rt, admin):
    ws = rt.workspace
    ws.write(admin, "etl/a.py", "print(1)")
    ws.write(admin, "b.sql", "select 1")
    ws.mkdirs(admin, "empty")
    names = [e["name"] for e in ws.list(admin, "")]
    assert names == ["empty", "etl", "b.sql"]  # directories first, then files
    assert ws.read(admin, "etl/a.py")["content"] == "print(1)"
    with pytest.raises(AlreadyExists):
        ws.write(admin, "b.sql", "x", overwrite=False)
    ws.move(admin, "b.sql", "etl/b.sql")
    with pytest.raises(Conflict):
        ws.delete(admin, "etl")
    ws.delete(admin, "etl", recursive=True)
    with pytest.raises(NotFound):
        ws.read(admin, "etl/a.py")


@pytest.mark.parametrize("bad", ["../x", "a/../../x", "..\\x", "a/..", "x<y", "c:\\windows\\x"])
def test_path_traversal_and_bad_chars(rt, admin, bad):
    with pytest.raises((PermissionDenied, BadRequest)):
        rt.workspace.write(admin, bad, "x")


def test_cannot_delete_root_or_move_into_self(rt, admin):
    rt.workspace.write(admin, "d/f.txt", "x")
    with pytest.raises(PermissionDenied):
        rt.workspace.delete(admin, "", recursive=True)
    with pytest.raises(BadRequest):
        rt.workspace.move(admin, "d", "d/sub")


def test_binary_and_oversize_rejected(rt, admin):
    (rt.settings.workspace_dir / "bin.dat").write_bytes(b"\xff\xfe\x00\x81")
    with pytest.raises(BadRequest, match="UTF-8"):
        rt.workspace.read(admin, "bin.dat")
    with pytest.raises(BadRequest, match="MB"):
        rt.workspace.write(admin, "big.txt", "x" * (5 * 1024 * 1024 + 1))


def test_non_admin_confined_to_home_folder(rt, admin):
    rt.workspace.write(admin, "shared/secret.py", "SECRET")
    rt.workspace.write(admin, "Users/bob/private.py", "bob")
    alice = make_user(rt, "alice")
    ws = rt.workspace
    ws.write(alice, "Users/alice/mine.py", "ok")
    assert ws.read(alice, "Users/alice/mine.py")["content"] == "ok"
    for fn in (lambda: ws.read(alice, "shared/secret.py"), lambda: ws.read(alice, "Users/bob/private.py"),
               lambda: ws.write(alice, "shared/x.py", "x"), lambda: ws.write(alice, "Users/alicia/x.py", "x"),
               lambda: ws.delete(alice, "Users/bob/private.py"),
               lambda: ws.move(alice, "Users/alice/mine.py", "shared/m.py"),
               lambda: ws.list(alice, "shared")):
        with pytest.raises(PermissionDenied):
            fn()
    # virtual roots only reveal the caller's own folder
    assert [e["name"] for e in ws.list(alice, "")] == ["Users"]
    assert [e["name"] for e in ws.list(alice, "Users")] == ["alice"]
    assert [e["name"] for e in ws.list(alice, "Users/alice")] == ["mine.py"]
