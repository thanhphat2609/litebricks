"""Composition root: builds every service from a Settings object.

The API server creates one Runtime for its lifetime; the user-facing SDK builds one from
``$LITEBRICKS_HOME`` inside job subprocesses. Both open the same metastore.
"""

from __future__ import annotations

from .catalog.models import Principal
from .catalog.service import CatalogService
from .catalog.store import Metastore
from .config import Settings, load_settings

DEFAULT_ADMIN = "admin"
DEFAULT_CATALOG = "main"
DEFAULT_SCHEMA = "default"


class Runtime:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.storage.ensure_ready()
        self.store = Metastore(settings.metastore_path, settings.metastore_url)
        self.catalog = CatalogService(settings, self.store)
        from .catalog.personal import PersonalDatabases

        self.databases = PersonalDatabases(self.catalog)
        from .connections.service import ConnectionService

        self.connections = ConnectionService(self)
        from .workspace.files import WorkspaceService

        self.workspace = WorkspaceService(settings)
        self._bootstrap()
        from .catalog.accounts import AccountService

        self.accounts = AccountService(self)
        # Engine / jobs services attach themselves below (imported lazily to avoid import cycles).
        from .engine.sql import SqlService
        from .engine.tables import TableService

        self.tables = TableService(self)
        self.sql = SqlService(self)
        from .jobs.service import JobService

        self.jobs = JobService(self)
        from .notebooks.service import NotebookService

        self.notebooks = NotebookService(self)
        from .upkeep.service import Upkeep

        self.upkeep = Upkeep(self)

    @classmethod
    def open(cls, home=None, **overrides) -> Runtime:
        return cls(load_settings(home, **overrides))

    def _bootstrap(self) -> None:
        self.catalog.create_user(DEFAULT_ADMIN, is_admin=True, exist_ok=True)
        admin = self.catalog.get_principal(DEFAULT_ADMIN)
        self.catalog.create_catalog(admin, DEFAULT_CATALOG, "Default catalog", if_not_exists=True)
        self.catalog.create_schema(admin, DEFAULT_CATALOG, DEFAULT_SCHEMA, "Default schema", if_not_exists=True)

    def principal(self, name: str = DEFAULT_ADMIN) -> Principal:
        return self.catalog.get_principal(name)

    def close(self) -> None:
        """Stop the scheduler and kill any running job subprocesses."""
        self.upkeep.stop()
        self.jobs.shutdown()
        self.settings.storage.flush_uploads()
        self.store.close()
