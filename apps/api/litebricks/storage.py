"""Where Delta table data lives: local disk (default) or Azure Blob Storage (``az://container/prefix``).

One code path for every environment. Set ``LITEBRICKS_STORAGE_URI=az://litebricks`` and only the credentials change:

* local / CI / demo: the Azurite emulator, ``AZURE_STORAGE_CONNECTION_STRING="UseDevelopmentStorage=true"``
* a real storage account: ``AZURE_STORAGE_CONNECTION_STRING`` or ``AZURE_STORAGE_ACCOUNT_NAME`` +
  ``AZURE_STORAGE_ACCOUNT_KEY`` (or ``AZURE_STORAGE_SAS_TOKEN``); with only the account name set, the VM's managed
  identity is used.

Everything durable moves to blob: managed Delta tables, volumes, the workspace and run logs (see
docs/architecture/overview.md). Nodes keep only local scratch / cache copies (a task's script folder, a volume mirror,
the log being written).
"""

from __future__ import annotations

import os
import shutil
import time
from contextlib import suppress
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from .config import is_within
from .errors import BadRequest

if TYPE_CHECKING:
    from .config import Settings

SCHEME = "az://"
# Well-known Azurite development account (public, documented by Microsoft; not a secret).
_EMULATOR_ACCOUNT = "devstoreaccount1"
_EMULATOR_KEY = "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="
_EMULATOR_BLOB = f"http://127.0.0.1:10000/{_EMULATOR_ACCOUNT}"


def is_remote(location: str | None) -> bool:
    return bool(location) and location.lower().startswith(SCHEME)


def parse_connection_string(cs: str) -> dict[str, str]:
    """Parse an Azure Storage connection string (``UseDevelopmentStorage=true`` means Azurite defaults)."""
    parts = dict(p.split("=", 1) for p in cs.strip().split(";") if "=" in p)
    if parts.get("UseDevelopmentStorage", "").lower() == "true":
        parts = {
            "AccountName": _EMULATOR_ACCOUNT,
            "AccountKey": _EMULATOR_KEY,
            "BlobEndpoint": parts.get("DevelopmentStorageProxyUri", _EMULATOR_BLOB),
        }
    return parts


class Storage:
    """Resolves table locations and wraps the few non-Delta operations (exists / delete) for local or blob data."""

    def __init__(self, settings: Settings):
        self.settings = settings
        uri = (settings.storage_uri or "").strip()
        self.remote = bool(uri)
        if not self.remote:
            self.container = self.prefix = ""
            return
        if not is_remote(uri):
            raise BadRequest(f"LITEBRICKS_STORAGE_URI must look like az://<container>[/<prefix>], got '{uri}'")
        rest = uri[len(SCHEME) :]
        container, _, prefix = rest.strip("/").partition("/")
        if rest.startswith("/"):
            raise BadRequest(f"LITEBRICKS_STORAGE_URI has an empty container name: '{uri}'")
        if not container:
            raise BadRequest("LITEBRICKS_STORAGE_URI is missing the container name (az://<container>[/<prefix>])")
        self.container, self.prefix = container, prefix.strip("/")

    # ---------------------------------------------------------------- locations
    def _blob_path(self, *parts: str) -> str:
        return "/".join(p for p in (self.prefix, *parts) if p)

    def fs(self, kind: str):
        """File tree for ``workspace`` / ``runs`` / ``volumes``: a local folder, or the same tree in blob storage."""
        from .filestore import BlobFS, LocalFS

        if self.remote:
            return BlobFS(self, kind)
        s = self.settings
        return LocalFS({"workspace": s.workspace_dir, "runs": s.runs_dir, "volumes": s.volumes_dir}[kind])

    def volume_location(self, catalog: str, schema: str, volume: str) -> str:
        if not self.remote:
            return str(self.settings.volumes_dir / catalog / schema / volume)
        return f"{SCHEME}{self.container}/{self._blob_path('volumes', catalog, schema, volume)}"

    def volume_relative(self, location: str) -> str:
        """Path of a managed volume inside the ``volumes`` file tree (blob only)."""
        head = self._blob_path("volumes") + "/"
        rel = self._relative(location)
        if not rel.startswith(head):
            raise BadRequest(
                "External volumes on Azure storage are not supported; use a managed volume or a local path"
            )
        return rel[len(head) :]

    def volume_local(self, location: str, rel: str = "", write: bool = False) -> Path:
        """Local path for a blob volume: a mirror in the cache (write=True: flush_uploads sends it back)."""
        vol_rel = self.volume_relative(location)
        self.flush_uploads()  # make earlier writes visible to everyone before mirroring
        cache = self.settings.home / "cache" / "volumes" / vol_rel
        self.fs("volumes").sync_down(vol_rel, cache)
        if write:
            self._pending_uploads[str(cache)] = (cache, vol_rel)
        return cache / rel if rel else cache

    @cached_property
    def _pending_uploads(self) -> dict:
        return {}

    def flush_uploads(self) -> int:
        """Upload files written through ``volume_local(..., write=True)`` back to blob. Called at process exit and on
        close.
        """
        n = 0
        for cache, vol_rel in list(self._pending_uploads.values()):
            n += self.fs("volumes").sync_up(cache, vol_rel)
        return n

    def table_location(self, catalog: str, schema: str, table: str) -> str:
        if not self.remote:
            return str(self.settings.catalogs_dir / catalog / schema / table)
        return f"{SCHEME}{self.container}/{self._blob_path('catalogs', catalog, schema, table)}"

    # ---------------------------------------------------------------- credentials
    @cached_property
    def options(self) -> dict[str, str] | None:
        """``storage_options`` for deltalake / Polars; None for local data."""
        if not self.remote:
            return None
        env = os.environ
        # Compose passes unset settings as "". delta-rs reads the environment too, and would sign with an empty key
        # instead of asking for the managed identity.
        for name in [k for k, v in env.items() if k.startswith("AZURE_") and not v]:
            del env[name]
        cs = env.get("AZURE_STORAGE_CONNECTION_STRING")
        opts: dict[str, str] = {}
        if cs:
            p = parse_connection_string(cs)
            opts["azure_storage_account_name"] = p.get("AccountName", "")
            if p.get("AccountKey"):
                opts["azure_storage_account_key"] = p["AccountKey"]
            if p.get("SharedAccessSignature"):
                opts["azure_storage_sas_key"] = p["SharedAccessSignature"]
            if p.get("AccountName") == _EMULATOR_ACCOUNT:
                # Azurite. delta-rs only works fully with the emulator flag (a plain custom endpoint fails
                # overwrite/delete with "Invalid table version"), but the flag alone always connects to 127.0.0.1 and
                # ignores any endpoint option. The host is therefore passed through the AZURITE_BLOB_STORAGE_URL
                # variable that object_store reads, which is what makes a docker service name such as
                # http://azurite:10000 work.
                u = urlparse(p.get("BlobEndpoint") or _EMULATOR_BLOB)
                os.environ["AZURITE_BLOB_STORAGE_URL"] = f"{u.scheme}://{u.netloc}"
                opts["azure_storage_use_emulator"] = "true"
                opts["azure_allow_http"] = "true"
        else:
            name = env.get("AZURE_STORAGE_ACCOUNT_NAME")
            if not name:
                raise BadRequest(
                    "Azure storage is not configured: set AZURE_STORAGE_CONNECTION_STRING, or "
                    "AZURE_STORAGE_ACCOUNT_NAME with a key / SAS token (or a managed identity)"
                )
            opts["azure_storage_account_name"] = name
            if env.get("AZURE_STORAGE_ACCOUNT_KEY"):
                opts["azure_storage_account_key"] = env["AZURE_STORAGE_ACCOUNT_KEY"]
            elif env.get("AZURE_STORAGE_SAS_TOKEN"):
                opts["azure_storage_sas_key"] = env["AZURE_STORAGE_SAS_TOKEN"]
            elif env.get("AZURE_CLIENT_ID"):
                opts["azure_storage_client_id"] = env["AZURE_CLIENT_ID"]  # user-assigned managed identity
        return opts

    @cached_property
    def _service(self):
        from azure.storage.blob import BlobServiceClient

        _ = self.options  # removes empty settings
        env = os.environ
        cs = env.get("AZURE_STORAGE_CONNECTION_STRING")
        if cs:
            p = parse_connection_string(cs)
            if p.get("AccountKey") and p.get("BlobEndpoint"):
                full = (
                    f"DefaultEndpointsProtocol={'http' if p['BlobEndpoint'].startswith('http://') else 'https'};"
                    f"AccountName={p['AccountName']};AccountKey={p['AccountKey']};BlobEndpoint={p['BlobEndpoint']};"
                )
                return BlobServiceClient.from_connection_string(full)
            return BlobServiceClient.from_connection_string(cs)
        name = env["AZURE_STORAGE_ACCOUNT_NAME"]
        url = f"https://{name}.blob.core.windows.net"
        if env.get("AZURE_STORAGE_ACCOUNT_KEY"):
            return BlobServiceClient(url, credential=env["AZURE_STORAGE_ACCOUNT_KEY"])
        if env.get("AZURE_STORAGE_SAS_TOKEN"):
            return BlobServiceClient(url, credential=env["AZURE_STORAGE_SAS_TOKEN"])
        from azure.identity import DefaultAzureCredential

        return BlobServiceClient(
            url, credential=DefaultAzureCredential(managed_identity_client_id=env.get("AZURE_CLIENT_ID"))
        )

    @property
    def _container(self):
        return self._service.get_container_client(self.container)

    def ensure_ready(self, wait_seconds: float = 30.0) -> None:
        """Remote only: make sure the container exists. Retries briefly so a container starting next to Azurite
        recovers.
        """
        if not self.remote:
            return
        _ = self.options  # validates credentials configuration early
        from azure.core.exceptions import ResourceExistsError

        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                with suppress(ResourceExistsError):
                    self._container.create_container()
                return
            except Exception as e:  # noqa: BLE001
                if time.monotonic() >= deadline:
                    raise BadRequest(f"Cannot reach Azure storage container '{self.container}': {e}") from None
                time.sleep(1.0)

    # ---------------------------------------------------------------- operations
    def is_delta(self, location: str | None) -> bool:
        if not location:
            return False
        if not is_remote(location):
            return (Path(location) / "_delta_log").is_dir()
        if not self.remote:
            raise BadRequest("An az:// location needs LITEBRICKS_STORAGE_URI to be set")
        prefix = self._relative(location).rstrip("/") + "/_delta_log/"
        return next(iter(self._container.list_blobs(name_starts_with=prefix, results_per_page=1)), None) is not None

    def _relative(self, location: str) -> str:
        head = f"{SCHEME}{self.container}/"
        if not location.startswith(head):
            raise BadRequest(f"Location '{location}' is outside the configured container '{self.container}'")
        return location[len(head) :]

    def _delete_prefix(self, blob_prefix: str) -> None:
        for b in list(self._container.list_blobs(name_starts_with=blob_prefix.rstrip("/") + "/")):
            self._container.delete_blob(b.name)

    def rm_managed(self, location: str | None) -> None:
        """Delete a MANAGED table's or volume's data. Refuses anything outside ``<root>/catalogs/`` and
        ``<root>/volumes/``.
        """
        if not location:
            return
        if is_remote(location):
            rel = self._relative(location)
            if not any(rel.startswith(self._blob_path(k) + "/") for k in ("catalogs", "volumes")):
                return
            self._delete_prefix(rel)
        elif Path(location).exists() and any(
            is_within(Path(location), d) for d in (self.settings.catalogs_dir, self.settings.volumes_dir)
        ):
            shutil.rmtree(location, ignore_errors=True)

    def rm_namespace(self, catalog: str, schema: str | None = None) -> None:
        """Remote only: delete everything stored under a catalog / schema (local dirs are removed by the catalog
        service).
        """
        if self.remote:
            for kind in ("catalogs", "volumes"):
                self._delete_prefix(self._blob_path(kind, catalog, *([schema] if schema else [])))
