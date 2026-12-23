"""Turns names into tables: resolves them, checks permissions, expands views, and finds volume paths."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, SqlglotError

from ...catalog.models import Principal
from ...catalog.permissions import Evaluator
from ...config import norm_ident
from ...errors import BadRequest, PermissionDenied, UnsupportedSql
from ...storage import is_remote
from .results import Ctx, _BindState, _Bound
from .text import _name

MAX_VIEW_DEPTH = 8
DENIED_FUNCTIONS = {"duckdb_secrets", "which_secret", "duckdb_extensions"}
_VOL_RE = re.compile(r"^/Volumes/([^/]+)/([^/]+)/([^/]+)(?:/(.*))?$", re.IGNORECASE | re.DOTALL)


def _place(e: SqlglotError, stmt: str) -> str:
    """What is wrong, with the line and a mark below it. The web app finds the line in the editor with this mark."""
    where = e.errors[0] if isinstance(e, ParseError) and e.errors else {}
    line, word = where.get("line"), where.get("highlight") or ""
    lines = stmt.split("\n")
    if not line or line > len(lines):
        return ": " + re.sub(r"\x1b\[\d+m", "", str(e))
    text = lines[line - 1].rstrip()
    start = max(0, (where.get("col") or 0) - len(word))
    return f' near "{word}"\n{text}\n{" " * start}{"^" * max(1, len(word))}'


class Binder:
    def _parse(self, stmt: str) -> exp.Expression:
        try:
            tree = sqlglot.parse_one(stmt, read="duckdb")
        except SqlglotError as e:
            raise BadRequest(f"SQL syntax error{_place(e, stmt)}") from None
        if tree is None:
            raise BadRequest("Empty SQL statement")
        return tree

    def _qualify(self, name: str | list[str], ctx: Ctx, levels: int, what: str) -> str:
        raw = name if isinstance(name, list) else _name(name).split(".")
        parts = [norm_ident(x, what) for x in raw]
        if len(parts) > levels:
            raise BadRequest(f"Too many name parts in '{name}' for a {what}")
        need = levels - len(parts)
        if need:  # missing leading parts come from the session: [catalog, schema][:need]
            fill = [ctx.catalog, ctx.schema][:need]
            if any(d is None for d in fill):
                raise BadRequest(
                    f"'{name}' is not fully qualified and no current catalog/schema is set; "
                    "use catalog.schema.name or run USE CATALOG / USE SCHEMA first"
                )
            parts = fill + parts
        return ".".join(parts)

    def _table_name(self, t: exp.Table, ctx: Ctx) -> str:
        if not isinstance(t.this, exp.Identifier):
            raise BadRequest("Expected a table name")
        segs = [x for x in (t.catalog, t.db, t.name) if x]
        return self._qualify(segs, ctx, 3, "table")

    def _bind_top(self, p: Principal, tree: exp.Expression, ctx: Ctx) -> _Bound:
        tree = tree.copy()
        st = _BindState()
        self._bind(tree, self.catalog.authz(p), p, ctx, st, 0, ())
        return _Bound(tree, st.datasets, st.sources, st.volume_dirs)

    def _bind(
        self,
        tree: exp.Expression,
        ev: Evaluator,
        p: Principal,
        ctx: Ctx,
        st: _BindState,
        depth: int,
        stack: tuple[str, ...],
    ) -> None:
        if depth > MAX_VIEW_DEPTH:
            raise BadRequest(f"View nesting deeper than {MAX_VIEW_DEPTH}")
        # /Volumes/... string literals -> real paths (after READ VOLUME check)
        for lit in list(tree.find_all(exp.Literal)):
            if not (lit.is_string and lit.this.lower().startswith("/volumes/")):
                continue
            host = lit.find_ancestor(exp.Table)  # only file references in FROM, never ordinary strings
            if host is not None and not isinstance(host.this, exp.Identifier):
                real, root = self._volume_path(ev, lit.this, st)
                lit.replace(exp.Literal.string(real))
        for fn in tree.find_all(exp.Anonymous):
            if fn.name.lower() in DENIED_FUNCTIONS:
                raise PermissionDenied(f"Function '{fn.name}' is not allowed")
        ctes = {c.alias.lower() for c in tree.find_all(exp.CTE) if c.alias}
        for t in list(tree.find_all(exp.Table)):
            if not isinstance(t.this, exp.Identifier):
                continue  # table function such as range()/read_csv(); sandboxed at the DuckDB level
            if t.this.quoted and not t.db and not t.catalog and ("/" in t.name or "\\" in t.name):
                # FROM 'path/to/file' : a file reference, not a catalog table
                if t.name.lower().startswith("/volumes/"):
                    real, root = self._volume_path(ev, t.name, st)
                    t.set("this", exp.to_identifier(real, quoted=True))
                continue
            if not t.db and not t.catalog and t.name.lower() in ctes:
                continue
            frame = ctx.frames.get(t.name.lower()) if not t.db and not t.catalog else None
            if frame is not None:
                internal = st.aliases.setdefault((t.name.lower(), "frame"), f"__lb_{len(st.aliases)}")
                st.datasets[internal] = frame.data
                st.sources.extend(frame.sources)
                alias = t.args.get("alias")
                t.replace(
                    exp.Table(
                        this=exp.to_identifier(internal),
                        alias=alias.copy() if alias is not None else exp.TableAlias(this=exp.to_identifier(t.name)),
                    )
                )
                continue
            full = self._table_name(t, ctx)
            c, s, _ = full.split(".")
            ev.require_usage(c, s)
            info = self.catalog.find_table(full)
            ev.require("SELECT", "TABLE", info.full_name)
            st.sources.append(info.full_name)
            version = t.args.get("version")
            t.set("version", None)
            alias = t.args.get("alias")
            alias = alias.copy() if alias is not None else exp.TableAlias(this=exp.to_identifier(info.name))
            if info.table_type == "VIEW":
                if version is not None:
                    raise UnsupportedSql("Time travel is not supported on views")
                if info.full_name in stack:
                    raise BadRequest(f"Cyclic view definition involving '{info.full_name}'")
                body = self._parse(info.view_definition or "")
                owner = self.catalog.get_principal(info.owner)
                self._bind(body, self.catalog.authz(owner), owner, Ctx(), st, depth + 1, stack + (info.full_name,))
                t.replace(exp.Subquery(this=body, alias=alias))
                continue
            ver = None
            if version is not None:
                lit = version.expression
                ver = (int if version.name.upper() == "VERSION" else str)(lit.this)
            key = (info.full_name, ver)
            internal = st.aliases.get(key)
            if internal is None:
                internal = f"__lb_{len(st.aliases)}"
                st.aliases[key] = internal
                st.datasets[internal] = self.tables.arrow_dataset(info, ver)
            t.replace(exp.Table(this=exp.to_identifier(internal), alias=alias))

    def _volume_path(self, ev: Evaluator, path: str, st: _BindState) -> tuple[str, str]:
        """(real path, volume root) for a /Volumes path, checking READ VOLUME."""
        m = _VOL_RE.match(path.replace("\\", "/"))
        if not m:
            raise BadRequest(f"Invalid volume path '{path}'")
        c, s, v = (norm_ident(x, "volume path part") for x in m.group(1, 2, 3))
        rel = m.group(4) or ""
        ev.require_usage(c, s)
        info = self.catalog._volume(c, s, v)
        ev.require("READ VOLUME", "VOLUME", info.full_name)
        if ".." in PurePosixPath(rel).parts:
            raise PermissionDenied("Path escapes the volume root")
        location = info.storage_location
        if is_remote(location):  # blob volume: query the local mirror
            location = self.settings.storage.volume_local(location).as_posix()
        root = location.replace("\\", "/").rstrip("/")
        st.volume_dirs.append(root)
        st.sources.append(f"volume:{info.full_name}")
        return (f"{root}/{rel}" if rel else root), root
