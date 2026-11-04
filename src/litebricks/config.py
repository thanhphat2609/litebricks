"""Runtime configuration and on-disk layout."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from .errors import InvalidName

ENV_HOME = "LITEBRICKS_HOME"
ENV_STORAGE_URI = "LITEBRICKS_STORAGE_URI"
ENV_AUTH_MODE = "LITEBRICKS_AUTH_MODE"
ENV_ADMIN_EMAIL = "LITEBRICKS_ADMIN_EMAIL"
ENV_EMAIL_DOMAINS = "LITEBRICKS_ALLOWED_EMAIL_DOMAINS"
_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,127}$")


def norm_ident(value: str, what: str = "name") -> str:
    """Validate and lowercase an identifier (catalog / schema / table / volume).

    Identifiers are case-insensitive (stored lowercase) like Unity Catalog. The leading
    double underscore is reserved for internal aliases used by the SQL rewriter.
    """
    if not isinstance(value, str):
        raise InvalidName(f"{what} must be a string")
    v = value.strip().lower()
    if not _IDENT_RE.match(v) or v.startswith("__"):
        raise InvalidName(
            f"Invalid {what} '{value}': use letters, digits and underscores, "
            "starting with a letter or single underscore (max 128 chars)"
        )
    return v


@dataclass(frozen=True)
class Settings:
    home: Path
    host: str = "127.0.0.1"
    port: int = 8000
    duckdb_threads: int = 4
    duckdb_memory_limit: str = "2GB"
    max_result_rows: int = 10_000
    max_parallel_runs: int = 4
    query_timeout_seconds: int = 300
    auth_disabled: bool = False
    storage_uri: str | None = None   # az://container[/prefix] for Delta table data; None = local disk under <home>/catalogs
    auth_mode: str = "token"         # "token" (access tokens) or "email" (demo email sign-in, NOT verified; see catalog/accounts.py)
    admin_email: str = "admin@gmail.com"
    allowed_email_domains: tuple = ("gmail.com",)

    @cached_property
    def storage(self):
        from .storage import Storage
        return Storage(self)

    @property
    def metastore_path(self) -> Path:
        return self.home / "metastore.db"

    @property
    def catalogs_dir(self) -> Path:
        return self.home / "catalogs"

    @property
    def volumes_dir(self) -> Path:
        return self.home / "volumes"

    @property
    def workspace_dir(self) -> Path:
        return self.home / "workspace"

    @property
    def runs_dir(self) -> Path:
        return self.home / "runs"

    def ensure_dirs(self) -> None:
        for d in (self.home, self.catalogs_dir, self.volumes_dir, self.workspace_dir, self.runs_dir):
            d.mkdir(parents=True, exist_ok=True)


def load_settings(home: str | os.PathLike | None = None, **overrides) -> Settings:
    """Resolve settings. Priority: explicit arg > $LITEBRICKS_HOME > ./lb_data."""
    root = Path(home or os.environ.get(ENV_HOME) or "lb_data").expanduser().resolve()
    overrides.setdefault("storage_uri", os.environ.get(ENV_STORAGE_URI) or None)
    overrides.setdefault("auth_mode", (os.environ.get(ENV_AUTH_MODE) or "token").strip().lower())
    overrides.setdefault("admin_email", (os.environ.get(ENV_ADMIN_EMAIL) or "admin@gmail.com").strip())
    overrides.setdefault("allowed_email_domains", tuple(
        d.strip().lower() for d in (os.environ.get(ENV_EMAIL_DOMAINS) or "gmail.com").split(",") if d.strip()))
    if overrides["auth_mode"] not in ("token", "email"):
        raise ValueError(f"{ENV_AUTH_MODE} must be 'token' or 'email', got '{overrides['auth_mode']}'")
    s = Settings(home=root, **overrides)
    s.ensure_dirs()
    return s


def is_within(child: Path, parent: Path) -> bool:
    """True if `child` resolves to a location inside `parent` (symlink/.. safe)."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False
