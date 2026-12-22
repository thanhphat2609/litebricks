"""LiteBricks. ``import litebricks as lb`` inside a job gives you the SDK (loaded lazily)."""

__version__ = "0.2.0"

_SDK_NAMES = {
    "sql",
    "execute",
    "table",
    "read_table",
    "write_table",
    "param",
    "params",
    "volume_path",
    "current_user",
    "use",
    "runtime",
    "run_id",
    "connection",
    "read_sql",
    "mysql_connection",
    "sqlserver_connection",
    "postgres_connection",
}


def __getattr__(name: str):
    if name in _SDK_NAMES:
        from . import sdk

        return getattr(sdk, name)
    raise AttributeError(f"module 'litebricks' has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | _SDK_NAMES)
