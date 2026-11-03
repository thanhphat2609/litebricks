import pytest

from litebricks.runtime import Runtime


@pytest.fixture
def rt(tmp_path):
    r = Runtime.open(tmp_path / "home")
    yield r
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
