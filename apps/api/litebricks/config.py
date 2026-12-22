"""Runtime configuration and on-disk layout."""

from __future__ import annotations

import os
import re
import socket
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from .errors import InvalidName

ENV_HOME = "LITEBRICKS_HOME"
ENV_STORAGE_URI = "LITEBRICKS_STORAGE_URI"
ENV_METASTORE_URL = "LITEBRICKS_METASTORE_URL"
ENV_SECRET_KEY_FILE = "LITEBRICKS_SECRET_KEY_FILE"
ENV_VM = "LITEBRICKS_VM"
ENV_AUTH_MODE = "LITEBRICKS_AUTH_MODE"
ENV_ADMIN_EMAIL = "LITEBRICKS_ADMIN_EMAIL"
ENV_EMAIL_DOMAINS = "LITEBRICKS_ALLOWED_EMAIL_DOMAINS"
ENV_EMAILS = "LITEBRICKS_ALLOWED_EMAILS"
ENV_PUBLIC_URL = "LITEBRICKS_PUBLIC_URL"
ENV_GOOGLE_ID = "GOOGLE_CLIENT_ID"
ENV_GOOGLE_SECRET = "GOOGLE_CLIENT_SECRET"
ENV_EXECUTION = "LITEBRICKS_EXECUTION"
ENV_QUEUES = "LITEBRICKS_QUEUES"
ENV_DUCKDB_MEMORY = "LITEBRICKS_DUCKDB_MEMORY_LIMIT"
ENV_DUCKDB_THREADS = "LITEBRICKS_DUCKDB_THREADS"
ENV_PARALLEL_TASKS = "LITEBRICKS_MAX_PARALLEL_TASKS"
ENV_NOTEBOOKS = "LITEBRICKS_MAX_NOTEBOOKS"
ENV_NOTEBOOK_IDLE = "LITEBRICKS_NOTEBOOK_IDLE_MINUTES"
ENV_COMPACT = "LITEBRICKS_COMPACT_FILES"
ENV_LEASE_SECONDS = "LITEBRICKS_LEASE_SECONDS"
ENV_SANDBOX = "LITEBRICKS_SANDBOX"
_QUEUE_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
_MEMORY_RE = re.compile(r"^\d+(\.\d+)?\s*([KMGT]i?B|B)$", re.IGNORECASE)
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
    compact_files: int = 50  # join small files after a write that leaves this many too many; 0 = never
    execution: str = "local"  # "local": the server also runs tasks; "queue": only `litebricks worker` processes do
    queues: tuple = ("etl", "heavy")  # the first one is the default
    max_parallel_tasks: int = 4  # tasks at the same time in the server's own worker
    max_notebooks: int = 8  # open notebooks at the same time in the server's own worker
    notebook_idle_minutes: int = 30  # an unused notebook gives its memory back after this time
    lease_seconds: float = 30.0  # a worker silent for this long is dead and its tasks are queued again
    query_timeout_seconds: int = 300
    sandbox: str = "process"  # where Python cells run: "process", or "docker" to keep people apart (sandbox/client.py)
    sandbox_image: str = "litebricks:local"
    sandbox_memory: str = "2g"  # per open notebook or task
    sandbox_cpus: float = 2.0
    sandbox_network: str = "litebricks-sandbox"  # must not reach the storage or a database; "none" = no internet
    auth_disabled: bool = False
    storage_uri: str | None = (
        None  # az://container[/prefix] for Delta table data; None = local disk under <home>/catalogs
    )
    metastore_url: str = field(default="", repr=False)  # postgresql://... for several VMs; empty = SQLite under <home>
    secret_key_file: str = ""  # the key for saved passwords, the same on every VM; empty = <home>/secret.key
    vm: str = field(default_factory=socket.gethostname)  # shown on the Compute page
    auth_mode: str = "token"  # "token", "google", or "email" (demo, NOT verified; see catalog/accounts.py)
    admin_email: str = "admin@gmail.com"
    allowed_email_domains: tuple = ("gmail.com",)
    allowed_emails: tuple = ()  # single addresses that may sign in as well
    public_url: str = ""  # https://..., where browsers reach this server; Google sends people back to it
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)

    @cached_property
    def storage(self):
        from .storage import Storage

        return Storage(self)

    @property
    def default_queue(self) -> str:
        return self.queues[0]

    @property
    def metastore_path(self) -> Path:
        return self.home / "metastore.db"

    @property
    def secret_key_path(self) -> Path:
        return Path(self.secret_key_file) if self.secret_key_file else self.home / "secret.key"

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


def _number(name: str, kind: type, minimum: float):
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return None
    try:
        value = kind(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got '{raw}'") from None
    if not value >= minimum:
        raise ValueError(f"{name} must be at least {minimum}, got '{raw}'")
    return value


def _engine_settings(overrides: dict) -> None:
    """Limits, queues and where tasks run, from the environment. Only sets what the environment gives."""
    env = os.environ
    found = {
        "execution": (env.get(ENV_EXECUTION) or "").strip().lower() or None,
        "queues": tuple(dict.fromkeys(q.strip() for q in (env.get(ENV_QUEUES) or "").split(",") if q.strip())) or None,
        "duckdb_memory_limit": (env.get(ENV_DUCKDB_MEMORY) or "").strip() or None,
        "compact_files": _number(ENV_COMPACT, int, 0),
        "duckdb_threads": _number(ENV_DUCKDB_THREADS, int, 1),
        "max_parallel_tasks": _number(ENV_PARALLEL_TASKS, int, 1),
        "max_notebooks": _number(ENV_NOTEBOOKS, int, 1),
        "notebook_idle_minutes": _number(ENV_NOTEBOOK_IDLE, int, 1),
        "lease_seconds": _number(ENV_LEASE_SECONDS, float, 1),
        "sandbox": (env.get(ENV_SANDBOX) or "").strip().lower() or None,
        "sandbox_image": env.get(f"{ENV_SANDBOX}_IMAGE") or None,
        "sandbox_memory": env.get(f"{ENV_SANDBOX}_MEMORY") or None,
        "sandbox_cpus": _number(f"{ENV_SANDBOX}_CPUS", float, 0.1),
        "sandbox_network": env.get(f"{ENV_SANDBOX}_NETWORK") or None,
    }
    for key, value in found.items():
        if value is not None:
            overrides.setdefault(key, value)
    if overrides.get("execution", "local") not in ("local", "queue"):
        raise ValueError(f"{ENV_EXECUTION} must be 'local' or 'queue', got '{overrides['execution']}'")
    if overrides.get("sandbox", "process") not in ("process", "docker"):
        raise ValueError(f"{ENV_SANDBOX} must be 'process' or 'docker', got '{overrides['sandbox']}'")
    for q in overrides.get("queues", ()):
        if q == "interactive":
            raise ValueError(f"{ENV_QUEUES}: 'interactive' is always there, for open notebooks; do not list it")
        if not _QUEUE_RE.match(q):
            raise ValueError(f"{ENV_QUEUES}: invalid queue name '{q}' (lower-case letters, digits and '-')")
    if not _MEMORY_RE.match(overrides.get("duckdb_memory_limit", "2GB")):
        raise ValueError(f"{ENV_DUCKDB_MEMORY} must look like 2GB or 800MB, got '{overrides['duckdb_memory_limit']}'")


def _shared_settings(overrides: dict) -> None:
    """What the machines of one installation share."""
    for key, name in (("metastore_url", ENV_METASTORE_URL), ("secret_key_file", ENV_SECRET_KEY_FILE), ("vm", ENV_VM)):
        if value := (os.environ.get(name) or "").strip():
            overrides.setdefault(key, value)
    url = overrides.get("metastore_url", "")
    if url and not url.startswith(("postgresql://", "postgres://")):
        raise ValueError(f"{ENV_METASTORE_URL} must start with postgresql://")


def _list(name: str) -> tuple:
    return tuple(x.strip().lower() for x in (os.environ.get(name) or "").split(",") if x.strip())


def _sign_in_settings(overrides: dict) -> None:
    """Who may sign in, and how."""
    env = os.environ
    mode = overrides.setdefault("auth_mode", (env.get(ENV_AUTH_MODE) or "token").strip().lower())
    if mode not in ("token", "email", "google"):
        raise ValueError(f"{ENV_AUTH_MODE} must be 'token', 'google' or 'email', got '{mode}'")
    google = {
        "admin_email": (ENV_ADMIN_EMAIL, (env.get(ENV_ADMIN_EMAIL) or "").strip()),
        "public_url": (ENV_PUBLIC_URL, (env.get(ENV_PUBLIC_URL) or "").strip().rstrip("/")),
        "google_client_id": (ENV_GOOGLE_ID, (env.get(ENV_GOOGLE_ID) or "").strip()),
        "google_client_secret": (ENV_GOOGLE_SECRET, (env.get(ENV_GOOGLE_SECRET) or "").strip()),
    }
    for key, (_, value) in google.items():
        if value:
            overrides.setdefault(key, value)
    domains, emails = _list(ENV_EMAIL_DOMAINS), _list(ENV_EMAILS)
    overrides.setdefault("allowed_emails", emails)
    if mode != "google":
        overrides.setdefault("allowed_email_domains", domains or ("gmail.com",))
        return
    # with real people, nothing is allowed by default: a default admin address would belong to a stranger
    overrides.setdefault("allowed_email_domains", domains)
    missing = [name for key, (name, _) in google.items() if not overrides.get(key)]
    if not overrides["allowed_email_domains"] and not overrides["allowed_emails"]:
        missing.append(f"{ENV_EMAILS} (or {ENV_EMAIL_DOMAINS})")
    if missing:
        raise ValueError(f"{ENV_AUTH_MODE}=google also needs {', '.join(missing)}")
    if not re.match(r"^(https://|http://(localhost|127\.0\.0\.1)(:|$))", overrides["public_url"]):
        raise ValueError(f"{ENV_PUBLIC_URL} must start with https:// (http:// only for localhost)")


def load_settings(home: str | os.PathLike | None = None, create: bool = True, **overrides) -> Settings:
    """Resolve settings. Priority: explicit arg > $LITEBRICKS_HOME > ./lb_data."""
    root = Path(home or os.environ.get(ENV_HOME) or "lb_data").expanduser().resolve()
    overrides.setdefault("storage_uri", os.environ.get(ENV_STORAGE_URI) or None)
    _sign_in_settings(overrides)
    _engine_settings(overrides)
    _shared_settings(overrides)
    s = Settings(home=root, **overrides)
    if create:
        s.ensure_dirs()
    return s


def is_within(child: Path, parent: Path) -> bool:
    """True if `child` resolves to a location inside `parent` (symlink/.. safe)."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False
