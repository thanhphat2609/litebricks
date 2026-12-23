"""Checks the names of people, groups and objects."""

from __future__ import annotations

import re

from ..config import norm_ident
from ..errors import InvalidName
from .models import ACCOUNT_USERS

_PRINCIPAL_RE = re.compile(r"^[a-z0-9_.@+\-]{1,254}$")


def norm_principal(name: str) -> str:
    n = (name or "").strip().lower()
    if n == ACCOUNT_USERS:
        return n
    if not _PRINCIPAL_RE.match(n):
        raise InvalidName(f"The name '{name}' cannot be used: use letters, digits and _ . @ + - without spaces")
    return n


def split_name(full_name: str, parts: int, what: str) -> list[str]:
    segs = [s for s in full_name.strip().split(".")]
    if len(segs) != parts:
        raise InvalidName(
            f"Expected a {parts}-level name for {what} (got '{full_name}'): "
            + ".".join(["catalog", "schema", "name"][:parts])
        )
    return [norm_ident(s, what) for s in segs]
