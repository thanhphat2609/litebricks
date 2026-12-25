"""Python cells run apart from the storage key. The Docker tests need LITEBRICKS_TEST_DOCKER=1 and the image."""

import io
import json
import os
import subprocess
import time

import polars as pl
import pytest
from conftest import make_user
from test_jobs import T, log, script
from test_notebooks import cells, wait_idle

from litebricks.errors import BadRequest, PermissionDenied
from litebricks.jobs.process import task_env
from litebricks.notebooks.format import Cell, dump
from litebricks.notebooks.runner import CellError, NotebookRunner
from litebricks.runtime import Runtime
from litebricks.sandbox import docker, wire
from litebricks.sandbox.client import clean

needs_docker = pytest.mark.skipif(not os.environ.get("LITEBRICKS_TEST_DOCKER"), reason="LITEBRICKS_TEST_DOCKER not set")


# ================================================================ the pipe
def test_wire_keeps_frames_and_order():
    f = io.BytesIO()
    df = pl.DataFrame({"n": range(300_000), "s": ["đ"] * 300_000, "l": [[1, 2]] * 300_000})
    wire.send(f, {"data": True})
    wire.send_frame(f, df.to_arrow())
    wire.send_frame(f, df.head(0).to_arrow())
    wire.send(f, {"after": 1})
    f.seek(0)
    assert wire.receive(f) == {"data": True}
    assert wire.receive_frame(f).equals(df)
    assert wire.receive_frame(f).schema == df.schema
    assert wire.receive(f) == {"after": 1}
    with pytest.raises(wire.Closed):
        wire.receive(f)


def test_bad_data_from_the_other_side():
    bad = io.BytesIO(b"\x00\x00\x00\x03xyz\x00\x00\x00\x00\x00\x00\x00\x02{}")
    with pytest.raises(ValueError, match="could not be read"):
        wire.receive_frame(bad)
    assert wire.receive(bad) == {}  # still in step
    for broken in (b"\xff\xff\xff\xff", b"\x00\x00\x00\x02[]", b"\x00\x00\x00\x01{"):
        with pytest.raises(wire.Closed):
            wire.receive(io.BytesIO(broken))
    assert clean({"type": "html", "text": "<b>"}) is None and clean("x") is None
    assert clean({"type": "table", "columns": [{"name": "a", "x": 1}], "rows": [[1], [1, 2], "no"]}) == {
        "type": "table",
        "columns": [{"name": "a", "type": "None"}],
        "rows": [[1]],
        "truncated": False,
    }


# ================================================================ running cells
def runner_for(rt, user, **kw):
    r = NotebookRunner(rt, user, **kw)

    def run(source, kind="python", name=None):
        out = []
        r.run(Cell(kind, source, name), out.append)
        return out

    run.runner = r
    return run


@pytest.fixture
def cell(rt):
    make_user(rt, "an")
    run = runner_for(rt, "an")
    yield run
    run.runner.close()


def test_sql_only_notebooks_start_no_python(cell):
    cell("SELECT 1 AS a", "sql", "one")
    assert cell("SELECT a + 1 AS b FROM one", "sql")[0]["rows"] == [[2]]
    assert cell.runner.sandbox is None


def test_no_keys_in_the_environment(cell, monkeypatch):
    monkeypatch.setenv("AZURE_STORAGE_ACCOUNT_KEY", "k")
    monkeypatch.setenv("LITEBRICKS_HOME", "/x")
    out = cell("import os\n[k for k in os.environ if k.startswith(('AZURE', 'LITEBRICKS', 'GOOGLE'))]")
    assert out[0]["text"] == "[]\n"


def test_frames_that_fail_are_explained(cell):
    cell("import polars as pl\nbad = pl.LazyFrame({'a': [1]}).select('nope')\nok = pl.DataFrame({'a': [1]})")
    with pytest.raises(CellError, match="'bad' could not be computed: ColumnNotFoundError"):
        cell("SELECT * FROM bad", "sql")
    assert cell("SELECT * FROM ok", "sql")[0]["rows"] == [[1]]  # the pipe is still in step
    with pytest.raises(CellError, match="Python stopped .exit code 3"):
        cell("import os\nos._exit(3)")
    assert cell("1 + 1")[0]["text"] == "2\n"


def test_scripts_need_an_admin_when_people_are_kept_apart(tmp_path):
    rt = Runtime.open(tmp_path / "home", sandbox="docker")
    try:
        an = make_user(rt, "an")
        rt.workspace.write(an, "Users/an/a.py", "print(1)")
        rt.workspace.write(an, "Users/an/a.nb.py", "")
        with pytest.raises(PermissionDenied, match="Use a notebook"):
            rt.jobs.create_job(an, "j", [T("a", "Users/an/a.py")])
        rt.jobs.create_job(an, "j", [T("a", "Users/an/a.nb.py")])
    finally:
        rt.close()


def test_docker_command_gives_nothing_away(rt):
    cmd = " ".join(docker.command(rt.settings, "n", "t", "w", "m"))
    for part in ("--read-only", "--cap-drop ALL", "no-new-privileges", "--memory 2g", "--network litebricks-sandbox"):
        assert part in cmd
    assert "--volume" not in cmd and " -v " not in cmd and "docker.sock" not in cmd and "KEY" not in cmd


def test_a_container_says_which_installation_it_belongs_to(tmp_path, new_metastore):
    ids = []
    for home in ("one", "one", "two"):
        if home == "two":
            new_metastore()
        rt = Runtime.open(tmp_path / home)
        ids.append(rt.store.installation)
        assert task_env(rt, "an", "t", "w")["LITEBRICKS_SANDBOX_WORKER"] == f"{ids[-1]}/w"
        rt.close()
    assert ids[0] == ids[1] != ids[2]


# ================================================================ with real containers
@pytest.fixture
def drt(tmp_path):
    rt = Runtime.open(tmp_path / "home", sandbox="docker", sandbox_memory="600m")
    docker.ensure_network(rt.settings.sandbox_network)
    yield rt
    rt.close()
    end = time.monotonic() + 10  # Docker removes them in the background
    while containers() and time.monotonic() < end:
        time.sleep(0.1)
    assert containers() == []


def containers():
    out = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"label={docker.TASK}"], capture_output=True, text=True, check=True
    )
    return out.stdout.split()


ATTACK = """
import json, os, pathlib, socket, subprocess
found = {}
for p in %(paths)s:
    try:
        found[p] = pathlib.Path(p).read_bytes()[:20].hex()
    except OSError:
        pass
def reach(host, port):
    try:
        socket.create_connection((host, port), 2).close()
        return True
    except OSError:
        return False
def write(p):
    try:
        pathlib.Path(p).write_text('x')
        return True
    except OSError:
        return False
status = pathlib.Path('/proc/self/status').read_text()
print(json.dumps({
    'found': found,
    'env': [k for k in os.environ if k.startswith(('AZURE', 'LITEBRICKS')) and k != 'LITEBRICKS_HOME'],
    'storage': reach('azurite', 10000) or reach(%(storage)s, 10000),
    'data': os.listdir('/data'),
    'writes': [p for p in ('/etc/x', '/data/x', '/usr/x') if write(p)],
    'uid': os.getuid(),
    'caps': [x.split()[1] for x in status.splitlines() if x.startswith('CapEff')][0],
    'pids': len([x for x in os.listdir('/proc') if x.isdigit()]) < 10,
}))
"""  # LITEBRICKS_HOME is a constant of the image, /data, which is empty here


@needs_docker
def test_a_cell_cannot_reach_keys_or_other_people(drt):
    an, _ = make_user(drt, "an"), make_user(drt, "bob")
    home = drt.settings.home
    script(drt, "Users/bob/private.txt", "secret of bob")
    script(drt, "Users/an/helper.py", "FACTOR = 3")
    secrets = [str(home / "metastore.db"), str(home / "secret.key"), str(home / "workspace/Users/bob/private.txt")]
    assert (home / "metastore.db").exists()
    source = ATTACK % {
        "storage": repr(os.environ.get("LITEBRICKS_TEST_STORAGE_IP", "azurite")),
        "paths": repr([*secrets, "/var/run/docker.sock", "../bob/private.txt"]),
    }
    drt.notebooks.write(an, "Users/an/x.nb.py", [])
    drt.notebooks.run(an, "Users/an/x.nb.py", cells(source, "from helper import FACTOR\nFACTOR * 2"))
    got = wait_idle(drt, an, "Users/an/x.nb.py")["cells"]
    errors = [o["text"] for c in got for o in c["outputs"] if o["type"] == "error"]
    assert ([c["status"] for c in got], errors) == (["SUCCESS", "SUCCESS"], [])
    assert json.loads(got[0]["outputs"][0]["text"]) == {
        "found": {},
        "env": [],
        "storage": False,
        "data": [],
        "writes": [],
        "uid": 10001,
        "caps": "0" * 16,
        "pids": True,
    }
    assert got[1]["outputs"][0]["text"] == "6\n"


@needs_docker
def test_stop_memory_and_cleaning_up(drt):
    p, nb = drt.principal("admin"), "demo.nb.py"
    drt.notebooks.write(p, nb, [])
    drt.notebooks.run(p, nb, cells("y = 7", "import time\nprint('on')\ntime.sleep(60)"))
    end = time.monotonic() + 30
    while time.monotonic() < end and "on" not in str(drt.notebooks.state(p, nb)["cells"][1]["outputs"]):
        time.sleep(0.05)
    drt.notebooks.interrupt(p, nb)
    assert [c["status"] for c in wait_idle(drt, p)["cells"]] == ["SUCCESS", "CANCELED"]
    drt.notebooks.run(p, nb, cells("y", "x = b'x' * 3_000_000_000"))
    s = wait_idle(drt, p)
    assert s["cells"][0]["outputs"][0]["text"] == "7\n"
    assert "too much memory" in s["cells"][1]["outputs"][0]["text"]
    drt.notebooks.run(p, nb, cells("z = 1", "while True: pass"))
    while len(drt.notebooks.state(p, nb)["cells"][0]["outputs"]) and time.monotonic() < end:
        time.sleep(0.05)
    drt.notebooks.close(p, nb)  # while a cell is busy
    end = time.monotonic() + 20
    while containers() and time.monotonic() < end:
        time.sleep(0.2)
    assert containers() == []


@needs_docker
def test_a_job_with_frames_both_ways(drt):
    p = drt.principal("admin")
    code = "import polars as pl\nout = src.with_columns(pl.col('n') * 2)"
    nb = [Cell("sql", "SELECT range AS n FROM range(100000)", "src"), Cell("python", code)]
    nb.append(Cell("sql", "CREATE OR REPLACE TABLE main.default.res AS SELECT sum(n)::BIGINT AS s FROM out"))
    script(drt, "a.nb.py", dump(nb))
    run = drt.jobs.wait(drt.jobs.run_now(p, drt.jobs.create_job(p, "j", [T("a", "a.nb.py")])["id"])["id"], 60)
    assert run["status"] == "SUCCESS", log(drt, p, run, "a")
    assert drt.sql.execute(p, "SELECT * FROM main.default.res").rows == [[9999900000]]


@needs_docker
def test_containers_of_dead_workers_are_removed(drt):
    cmd = docker.command(drt.settings, "lb-old", "old", "ours/gone-worker", "litebricks.sandbox.child")
    subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + 20
    while not containers() and time.monotonic() < end:
        time.sleep(0.1)
    docker.sweep("ours", ["gone-worker"])
    docker.sweep("another-litebricks", [])  # on the same Docker: it does not know our workers
    assert len(containers()) == 1
    docker.sweep("ours", ["another"])
    assert containers() == []


@needs_docker
def test_a_missing_image_is_explained(tmp_path):
    rt = Runtime.open(tmp_path / "home", sandbox="docker", sandbox_image="nope:nope")
    try:
        with pytest.raises((CellError, BadRequest), match="Python could not be started: .*nope"):
            runner_for(rt, "admin")("1")
    finally:
        rt.close()
