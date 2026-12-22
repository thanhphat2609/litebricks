"""Backup while the server works, restore into an empty folder, and damaged files."""

import os
import stat
import threading

import pytest
from test_jobs import script

from litebricks import backup
from litebricks.__main__ import main
from litebricks.config import load_settings
from litebricks.errors import BadRequest
from litebricks.runtime import Runtime


def test_backup_and_restore(rt, admin, tmp_path, new_metastore):
    rt.sql.execute(admin, "CREATE TABLE main.default.t AS SELECT 0 AS n")
    script(rt, "Users/admin/a.nb.py", "# %%\n1")
    rt.connections.create(admin, "shop", "postgres", {"host": "h", "user": "u", "database": "d"}, "pw-1")
    stop = threading.Event()

    def write():
        n = 0
        while not stop.is_set():
            n += 1
            rt.sql.execute(admin, f"INSERT INTO main.default.t SELECT {n}")

    t = threading.Thread(target=write)
    t.start()
    try:
        files = [backup.create(rt.settings, tmp_path / "backups")]
    finally:
        stop.set()
        t.join()
    if os.name != "nt":
        assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    new_metastore()
    info = backup.restore(files[0], load_settings(tmp_path / "new", create=False))
    assert info["storage_uri"] == rt.settings.storage_uri
    new = Runtime.open(tmp_path / "new", storage_uri=rt.settings.storage_uri)
    try:
        p = new.principal("admin")
        assert new.sql.execute(p, "SELECT count(*) = max(n) + 1 FROM main.default.t").rows == [[True]]
        assert new.workspace.read(p, "Users/admin/a.nb.py")["content"].startswith("# %%")
        restored = new.store.query_one("SELECT MAX(id) AS n, COUNT(*) AS c FROM audit_log")
        new.sql.execute(p, "INSERT INTO main.default.t SELECT -1")  # new rows get numbers that are not taken
        now = new.store.query_one("SELECT MAX(id) AS n, COUNT(*) AS c FROM audit_log")
        assert now["c"] > restored["c"] and now["n"] > restored["n"]
        assert new.connections.box.decrypt(new.store.query_one("SELECT secret FROM connections")["secret"]) == "pw-1"
    finally:
        new.close()


def test_refusals_and_damage(rt, tmp_path):
    with pytest.raises(BadRequest, match="outside"):
        backup.create(rt.settings, rt.settings.home / "workspace" / "b")
    file = backup.create(rt.settings, tmp_path / "b")
    with pytest.raises(BadRequest, match="not empty"):
        backup.restore(file, rt.settings)
    cut = tmp_path / "cut.tgz"
    cut.write_bytes(file.read_bytes()[:-2000])
    for bad in (cut, tmp_path / "none.tgz"):
        with pytest.raises(BadRequest, match="cannot be read"):
            backup.restore(bad, load_settings(tmp_path / "x", create=False))
    assert not (tmp_path / "x").exists()


def test_command_keeps_the_newest(rt, tmp_path, monkeypatch, capsys, new_metastore):
    folder, home = tmp_path / "b", str(rt.settings.home)
    for day in ("20260101-000000", "20260102-000000"):
        folder.mkdir(exist_ok=True)
        (folder / f"litebricks-{day}.tgz").write_bytes(b"old")
    (folder / "mine.txt").write_text("keep")
    if rt.settings.storage_uri:
        monkeypatch.setenv("LITEBRICKS_STORAGE_URI", rt.settings.storage_uri)
    assert main(["--home", home, "backup", str(folder), "--keep", "2"]) == 0
    names = sorted(f.name for f in folder.iterdir())
    assert len(names) == 3 and names[0] == "litebricks-20260102-000000.tgz" and names[-1] == "mine.txt"
    new_metastore()
    assert main(["--home", str(tmp_path / "r"), "restore", str(folder / names[1])]) == 0
    assert main(["--home", str(tmp_path / "r"), "restore", str(folder / names[1])]) == 1
    assert "not empty" in capsys.readouterr().err
