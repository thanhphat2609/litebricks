"""Azure Blob storage for Delta tables.

Unit tests always run. The integration tests need an Azure Storage endpoint and are skipped otherwise: start Azurite
(``npx azurite --blobHost 127.0.0.1 --skipApiVersionCheck``) and set ``LITEBRICKS_TEST_AZURE=1`` (uses the Azurite dev account),
or point ``AZURE_STORAGE_CONNECTION_STRING`` at a real account and set ``LITEBRICKS_TEST_AZURE=1``.
``LITEBRICKS_TEST_AZURE=all`` runs the entire suite on Azure Blob (see conftest.py).
"""
import os
import uuid

import polars as pl
import pytest

from litebricks.config import Settings
from litebricks.errors import BadRequest
from litebricks.runtime import Runtime
from litebricks.storage import Storage, is_remote, parse_connection_string

AZURE = os.environ.get("LITEBRICKS_TEST_AZURE") in ("1", "all")


def test_local_by_default(tmp_path):
    s = Settings(home=tmp_path)
    assert not s.storage.remote and s.storage.options is None
    assert s.storage.table_location("c", "s", "t") == str(tmp_path / "catalogs" / "c" / "s" / "t")


def test_table_location_with_prefix(tmp_path):
    st = Storage(Settings(home=tmp_path, storage_uri="az://litebricks/demo/dev"))
    assert st.table_location("main", "gold", "sales") == "az://litebricks/demo/dev/catalogs/main/gold/sales"
    assert is_remote(st.table_location("a", "b", "c"))


@pytest.mark.parametrize("uri", ["s3://bucket/x", "litebricks", "az://", "az:///x"])
def test_bad_uri(tmp_path, uri):
    with pytest.raises(BadRequest):
        Storage(Settings(home=tmp_path, storage_uri=uri))


def test_options_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AZURITE_BLOB_STORAGE_URL", "")   # storage.py sets this variable; setenv makes pytest undo it
    for k in ("AZURE_STORAGE_CONNECTION_STRING", "AZURE_STORAGE_ACCOUNT_NAME", "AZURE_STORAGE_ACCOUNT_KEY",
              "AZURE_STORAGE_SAS_TOKEN", "AZURE_CLIENT_ID"):
        monkeypatch.delenv(k, raising=False)
    mk = lambda: Storage(Settings(home=tmp_path, storage_uri="az://c"))
    with pytest.raises(BadRequest, match="not configured"):
        mk().options
    monkeypatch.setenv("AZURE_STORAGE_ACCOUNT_NAME", "acct")
    assert mk().options == {"azure_storage_account_name": "acct"}          # managed identity
    monkeypatch.setenv("AZURE_STORAGE_ACCOUNT_KEY", "k")
    assert mk().options["azure_storage_account_key"] == "k"
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "UseDevelopmentStorage=true")
    o = mk().options
    assert o["azure_storage_account_name"] == "devstoreaccount1" and o["azure_allow_http"] == "true"
    assert o["azure_storage_use_emulator"] == "true" and os.environ["AZURITE_BLOB_STORAGE_URL"] == "http://127.0.0.1:10000"
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING",
                       "AccountName=devstoreaccount1;AccountKey=k;BlobEndpoint=http://azurite:10000/devstoreaccount1")
    mk().options
    assert os.environ["AZURITE_BLOB_STORAGE_URL"] == "http://azurite:10000"        # docker service host, not 127.0.0.1
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING",
                       "AccountName=real;AccountKey=k;EndpointSuffix=core.windows.net")
    assert "azure_storage_use_emulator" not in mk().options


def test_parse_connection_string():
    p = parse_connection_string("AccountName=a;AccountKey=k==;BlobEndpoint=https://a.blob.core.windows.net/")
    assert p["AccountKey"] == "k==" and p["AccountName"] == "a"


# ------------------------------------------------------------------ integration (Azurite or a real account)
@pytest.fixture
def az_rt(tmp_path, monkeypatch):
    if not AZURE:
        pytest.skip("set LITEBRICKS_TEST_AZURE=1 with Azurite running (or a real account) to run")
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING",
                       os.environ.get("AZURE_STORAGE_CONNECTION_STRING") or "UseDevelopmentStorage=true")
    prefix = f"pytest-{uuid.uuid4().hex[:8]}"
    r = Runtime.open(tmp_path / "home", storage_uri=f"az://litebricks-test/{prefix}")
    yield r
    r.settings.storage.rm_namespace("main")      # tidy: nothing left behind in the container
    r.close()


def blobs(rt):
    st = rt.settings.storage
    return [b.name for b in st._container.list_blobs(name_starts_with=st.prefix + "/")]


def test_azure_roundtrip(az_rt):
    rt, p = az_rt, az_rt.principal("admin")
    df = pl.DataFrame({"id": [1, 2, 3], "v": ["a", "b", "c"]})
    r = rt.tables.write(p, "main.default.t", df)
    assert r["created"] and r["version"] == 0
    info = rt.catalog.find_table("main.default.t")
    assert info.storage_location.startswith("az://litebricks-test/pytest-")
    assert any("_delta_log" in b for b in blobs(rt))                     # data is really in blob, not on disk
    assert not (rt.settings.catalogs_dir / "main" / "default" / "t").exists()

    rt.tables.write(p, "main.default.t", df, mode="append")
    assert rt.tables.read(p, "main.default.t").height == 6
    assert rt.tables.read(p, "main.default.t", version=0).height == 3     # time travel
    res = rt.sql.execute(p, "SELECT count(*) AS n, sum(id) AS s FROM t", catalog="main", schema="default")
    assert [tuple(x) for x in res.rows] == [(6, 12)]                      # DuckDB over blob
    rt.sql.execute(p, "CREATE TABLE ctas AS SELECT * FROM t WHERE id > 1", catalog="main", schema="default")
    assert rt.tables.read(p, "main.default.ctas").height == 4
    rt.sql.execute(p, "DELETE FROM t WHERE id = 1", catalog="main", schema="default")
    assert rt.tables.read(p, "main.default.t").height == 4


def test_azure_drop_and_schema_cleanup(az_rt):
    rt, p = az_rt, az_rt.principal("admin")
    rt.tables.write(p, "main.default.a", pl.DataFrame({"x": [1]}))
    rt.tables.write(p, "main.default.b", pl.DataFrame({"x": [2]}))
    rt.tables.drop(p, "main.default.a")
    left = blobs(rt)
    assert left and all("/default/b/" in b for b in left)
    rt.catalog.create_schema(p, "main", "tmp")
    rt.tables.write(p, "main.tmp.z", pl.DataFrame({"x": [3]}))
    rt.catalog.delete_schema(p, "main.tmp", force=True)
    assert all("/tmp/" not in b for b in blobs(rt))


def test_azure_concurrent_writers(az_rt):
    import threading
    rt, p = az_rt, az_rt.principal("admin")
    rt.tables.write(p, "main.default.c", pl.DataFrame({"x": [0]}))
    errs = []

    def w():
        try:
            rt.tables.write(p, "main.default.c", pl.DataFrame({"x": [1]}), mode="append")
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=w) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errs and rt.tables.read(p, "main.default.c").height == 5


def test_azure_external_table_adopts_existing(az_rt, tmp_path):
    rt, p = az_rt, az_rt.principal("admin")
    rt.tables.write(p, "main.default.src", pl.DataFrame({"x": [1, 2]}))
    loc = rt.catalog.find_table("main.default.src").storage_location
    assert rt.settings.storage.is_delta(loc)
    assert not rt.settings.storage.is_delta(loc + "_nope")
    rt.tables.create_table(p, "main.default.ext", __import__("pyarrow").schema([]), external_location=loc)
    assert rt.tables.read(p, "main.default.ext").height == 2


# ------------------------------------------------------------------ workspace, run logs and volumes on blob
def test_azure_workspace_roundtrip(az_rt):
    rt, p = az_rt, az_rt.principal("admin")
    rt.workspace.mkdirs(p, "Users/admin/etl")
    rt.workspace.write(p, "Users/admin/etl/a.py", "print('hi')\n")
    assert rt.workspace.read(p, "Users/admin/etl/a.py")["content"] == "print('hi')\n"
    assert [e["name"] for e in rt.workspace.list(p, "Users/admin/etl")] == ["a.py"]
    assert any(b.endswith("workspace/Users/admin/etl/a.py") for b in blobs(rt))     # in blob, not on disk
    assert not (rt.settings.workspace_dir / "Users" / "admin" / "etl" / "a.py").exists()
    rt.workspace.move(p, "Users/admin/etl/a.py", "Users/admin/b.py")
    assert [e["name"] for e in rt.workspace.list(p, "Users/admin")] == ["etl", "b.py"]
    with pytest.raises(Exception, match="not empty"):
        rt.workspace.delete(p, "Users/admin")
    rt.workspace.delete(p, "Users/admin", recursive=True)
    assert not any("/workspace/Users/admin" in b for b in blobs(rt))


def test_azure_workspace_is_jailed_per_user(az_rt):
    rt = az_rt
    rt.catalog.create_user("bob")
    bob = rt.principal("bob")
    rt.workspace.write(bob, "Users/bob/x.txt", "x")
    with pytest.raises(Exception, match="own folder"):
        rt.workspace.read(bob, "Users/admin/x.txt")
    assert [e["name"] for e in rt.workspace.list(bob, "Users")] == ["bob"]


def test_azure_job_script_and_log_live_in_blob(az_rt):
    rt, p = az_rt, az_rt.principal("admin")
    rt.workspace.write(p, "etl/hello.py", "import litebricks as lb\nprint('hello from blob')\n"
                                         "lb.write_table(lb.sql('select 1 as x'), 'main.default.hello', mode='overwrite')\n")
    job = rt.jobs.create_job(p, "j", [{"task_key": "t", "file_path": "etl/hello.py"}])
    run = rt.jobs.wait(rt.jobs.run_now(p, job["id"])["id"], 120)
    log = rt.jobs.get_task_log(p, run["id"], "t")["text"]
    assert run["status"] == "SUCCESS", log
    assert "hello from blob" in log
    assert rt.tables.read(p, "main.default.hello")["x"].to_list() == [1]
    assert not (rt.settings.home / "scratch").exists() or not any((rt.settings.home / "scratch").iterdir())   # scratch cleaned
    # the log is in blob: remove the node-local copy and read it back
    import shutil
    shutil.rmtree(rt.settings.runs_dir / run["id"])
    assert "hello from blob" in rt.jobs.get_task_log(p, run["id"], "t")["text"]


def test_azure_volume_files_in_blob(az_rt):
    rt, p = az_rt, az_rt.principal("admin")
    rt.catalog.create_volume(p, "main.default.raw")
    vol = rt.catalog.get_volume(p, "main.default.raw") if hasattr(rt.catalog, "get_volume") else None
    f = rt.catalog.resolve_volume_path(p, "/Volumes/main/default/raw/a.csv", write=True)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("id,v\n1,a\n2,b\n")
    res = rt.sql.execute(p, "SELECT count(*) FROM read_csv('/Volumes/main/default/raw/a.csv')", catalog="main", schema="default")
    assert [tuple(r) for r in res.rows] == [(2,)]
    assert rt.settings.storage.flush_uploads() >= 0
    assert any(b.endswith("volumes/main/default/raw/a.csv") for b in blobs(rt))
    import shutil
    shutil.rmtree(rt.settings.home / "cache")                                  # a fresh node: no local copy
    again = rt.catalog.resolve_volume_path(p, "/Volumes/main/default/raw/a.csv")
    assert again.read_text() == "id,v\n1,a\n2,b\n"
    rt.catalog.delete_volume(p, "main.default.raw")
    assert not any("volumes/main/default/raw" in b for b in blobs(rt))
