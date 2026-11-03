from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

ACCOUNT_USERS = "account users"

SecurableType = Literal["METASTORE", "CATALOG", "SCHEMA", "TABLE", "VOLUME"]
TableType = Literal["MANAGED", "EXTERNAL", "VIEW"]


@dataclass(frozen=True)
class Principal:
    """The identity an operation runs as."""
    name: str
    is_admin: bool = False
    groups: frozenset[str] = field(default_factory=frozenset)

    @property
    def names(self) -> set[str]:
        """Every principal name whose grants apply to this identity."""
        return {self.name, ACCOUNT_USERS} | set(self.groups)

    @staticmethod
    def system() -> "Principal":
        """Trusted internal identity (admin). Never constructed from user input."""
        return Principal(name="system", is_admin=True)


class CatalogInfo(BaseModel):
    name: str
    owner: str
    comment: str | None = None
    created_at: str
    updated_at: str


class SchemaInfo(BaseModel):
    catalog: str
    name: str
    full_name: str
    owner: str
    comment: str | None = None
    created_at: str
    updated_at: str


class TableInfo(BaseModel):
    catalog: str
    schema_name: str
    name: str
    full_name: str
    table_type: TableType
    data_format: str = "DELTA"
    storage_location: str | None = None
    view_definition: str | None = None
    owner: str
    comment: str | None = None
    created_at: str
    updated_at: str


class VolumeInfo(BaseModel):
    catalog: str
    schema_name: str
    name: str
    full_name: str
    volume_type: Literal["MANAGED", "EXTERNAL"]
    storage_location: str
    owner: str
    comment: str | None = None
    created_at: str
    updated_at: str


class GrantInfo(BaseModel):
    securable_type: str
    securable_name: str
    principal: str
    privilege: str
    granted_by: str
    granted_at: str
