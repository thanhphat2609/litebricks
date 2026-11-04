import os
import uuid

import pytest

from litebricks.runtime import Runtime

# LITEBRICKS_TEST_AZURE=all runs the WHOLE suite with Delta data on Azure Blob (Azurite or a real account; see test_storage.py),
# one blob prefix per test, removed afterwards.
AZURE_ALL = os.environ.get("LITEBRICKS_TEST_AZURE") == "all"


@pytest.fixture
def rt(tmp_path, monkeypatch):
    if AZURE_ALL:
        monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING",
                           os.environ.get("AZURE_STORAGE_CONNECTION_STRING") or "UseDevelopmentStorage=true")
        r = Runtime.open(tmp_path / "home", storage_uri=f"az://litebricks-test/suite-{uuid.uuid4().hex[:10]}")
    else:
        r = Runtime.open(tmp_path / "home")
    yield r
    if AZURE_ALL:
        r.settings.storage._delete_prefix(r.settings.storage.prefix)
    r.close()


@pytest.fixture
def admin(rt):
    return rt.principal("admin")


def make_user(rt, name, *grants):
    """Create a user; grants are (securable_type, name, [privileges]) tuples applied by admin."""
    rt.catalog.create_user(name)
    a = rt.principal("admin")
    for stype, sname, privs in grants:
        rt.catalog.grant(a, stype, sname, name, privs)
    return rt.principal(name)
