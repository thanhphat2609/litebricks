"""Small settings that an admin changes in the web app; they are in the table ``meta``."""

from __future__ import annotations

import json
from typing import Any

from ..catalog.store import Metastore


def get(store: Metastore, key: str) -> Any:
    row = store.query_one("SELECT value FROM meta WHERE key=?", (key,))
    return json.loads(row["value"]) if row else None


def put(store: Metastore, key: str, value: Any) -> None:
    if value is None:
        store.execute("DELETE FROM meta WHERE key=?", (key,))
        return
    store.execute(
        "INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )
