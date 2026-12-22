"""Works on the SQL text: splits statements, hides secrets, and matches the Databricks-style commands."""

from __future__ import annotations

import re


def split_statements(sql: str) -> list[str]:
    """Split on top-level ';', dropping comments, honouring '..', "..", `..` quoting."""
    out: list[str] = []
    buf: list[str] = []
    i, n, quote = 0, len(sql), None
    while i < n:
        ch = sql[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                if i + 1 < n and sql[i + 1] == quote:
                    buf.append(sql[i + 1])
                    i += 1
                else:
                    quote = None
        elif ch in "'\"`":
            quote = ch
            buf.append(ch)
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
            buf.append(" ")
            continue
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
            buf.append(" ")
            continue
        elif ch == ";":
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    out.append("".join(buf))
    return [s.strip() for s in out if s.strip()]


_SECRET_RE = re.compile(r"(?i)\b(password|passwd|secret|token)(\s*=?\s*)'(?:[^']|'')*'")


def _is_connection_ddl(sql: str | None) -> bool:
    return bool(sql) and re.match(r"\s*(CREATE|ALTER)\s+(OR\s+REPLACE\s+)?CONNECTION\b", sql, re.IGNORECASE) is not None


def redact_secrets(text: str | None) -> str | None:
    """Mask quoted values of password/secret/token keys (used for query history of CREATE CONNECTION)."""
    return None if text is None else _SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}'***'", text)


def _unq(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "`\"'":
        s = s[1:-1]
    return s


def _name(s: str) -> str:
    """Normalise a dotted name from a command, allowing `quoted.parts`."""
    parts = re.findall(r"`[^`]*`|\"[^\"]*\"|[^.`\"]+", s.strip())
    return ".".join(_unq(p).strip() for p in parts if p != ".")


def _sqlstr(s: str | None) -> str | None:
    return None if s is None else s.replace("''", "'")


def _R(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.IGNORECASE | re.DOTALL)


_NAME = r"((?:`[^`]+`|\"[^\"]+\"|[\w@+\-]+)(?:\.(?:`[^`]+`|\"[^\"]+\"|[\w@+\-]+))*)"
_IFNE = r"(IF\s+NOT\s+EXISTS\s+)?"
_COMMENT = r"(?:\s+COMMENT\s+'((?:[^']|'')*)')?"
_SECURABLE = r"(CATALOG|SCHEMA|TABLE|VOLUME|CONNECTION)"
CMD = {
    "use": _R(rf"^USE\s+(?:(CATALOG|SCHEMA|DATABASE)\s+)?{_NAME}$"),
    "create_connection": _R(
        rf"^CREATE\s+CONNECTION\s+{_IFNE}{_NAME}\s+TYPE\s+(\w+)(?:\s+COMMENT\s+'((?:[^']|'')*)')?\s+OPTIONS\s*\((.*)\)$"
    ),
    "show_connections": _R(r"^SHOW\s+CONNECTIONS$"),
    "drop_connection": _R(rf"^DROP\s+CONNECTION\s+(IF\s+EXISTS\s+)?{_NAME}$"),
    "show_catalogs": _R(r"^SHOW\s+CATALOGS$"),
    "show_schemas": _R(rf"^SHOW\s+(?:SCHEMAS|DATABASES)(?:\s+(?:IN|FROM)\s+{_NAME})?$"),
    "show_tables": _R(rf"^SHOW\s+TABLES(?:\s+(?:IN|FROM)\s+{_NAME})?$"),
    "show_volumes": _R(rf"^SHOW\s+VOLUMES(?:\s+(?:IN|FROM)\s+{_NAME})?$"),
    "show_grants": _R(rf"^SHOW\s+GRANTS\s+ON\s+(?:{_SECURABLE}\s+{_NAME}|(METASTORE))$"),
    "create_catalog": _R(rf"^CREATE\s+CATALOG\s+{_IFNE}{_NAME}{_COMMENT}$"),
    "create_schema": _R(rf"^CREATE\s+(?:SCHEMA|DATABASE)\s+{_IFNE}{_NAME}{_COMMENT}$"),
    "create_volume": _R(rf"^CREATE\s+VOLUME\s+{_IFNE}{_NAME}{_COMMENT}$"),
    "drop_container": _R(rf"^DROP\s+(CATALOG|SCHEMA|DATABASE|VOLUME)\s+(IF\s+EXISTS\s+)?{_NAME}(\s+CASCADE)?$"),
    "grant": _R(rf"^GRANT\s+(.+?)\s+ON\s+(?:{_SECURABLE}\s+{_NAME}|(METASTORE))\s+TO\s+(.+)$"),
    "revoke": _R(rf"^REVOKE\s+(.+?)\s+ON\s+(?:{_SECURABLE}\s+{_NAME}|(METASTORE))\s+FROM\s+(.+)$"),
    "describe": _R(rf"^(?:DESCRIBE|DESC)\s+(?:(DETAIL|HISTORY|EXTENDED|TABLE)\s+)?{_NAME}$"),
    "optimize": _R(rf"^OPTIMIZE\s+{_NAME}$"),
    "vacuum": _R(rf"^VACUUM\s+{_NAME}(?:\s+RETAIN\s+(\d+)\s+HOURS?)?(\s+DRY\s+RUN)?$"),
    "restore": _R(rf"^RESTORE\s+(?:TABLE\s+)?{_NAME}\s+TO\s+(?:(VERSION)|(TIMESTAMP))\s+AS\s+OF\s+(\d+|'[^']*')$"),
    "truncate": _R(rf"^TRUNCATE\s+TABLE\s+{_NAME}$"),
    "comment_on": _R(rf"^COMMENT\s+ON\s+{_SECURABLE}\s+{_NAME}\s+IS\s+'((?:[^']|'')*)'$"),
    "alter_owner": _R(rf"^ALTER\s+{_SECURABLE}\s+{_NAME}\s+OWNER\s+TO\s+(.+)$"),
}
