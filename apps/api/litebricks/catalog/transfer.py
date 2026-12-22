"""Copies a whole metastore between Postgres and a SQLite file. Backups always hold the SQLite file, so one can be made
on one VM and restored on several, or the other way round.
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

from ..config import Settings
from ..errors import BadRequest

BATCH = 2000


def _empty_sqlite(s: Settings, home: Path) -> Path:
    """A new SQLite metastore with every table that this version has."""
    from ..runtime import Runtime

    local = replace(s, home=home, metastore_url="", storage_uri=None)
    local.ensure_dirs()
    Runtime(local).close()
    return local.metastore_path


def _tables(db: sqlite3.Connection) -> list[str]:
    """Every table, those that others refer to first."""
    names = [
        r[0]
        for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")
    ]
    needs = {t: {r[2] for r in db.execute(f"PRAGMA foreign_key_list({t})")} - {t} for t in names}
    done: list[str] = []
    while len(done) < len(names):
        done += [t for t in names if t not in done and needs[t] <= set(done)]
    return done


def _columns(db: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in db.execute(f"PRAGMA table_info({table})")]


def _list(columns: list[str]) -> str:
    return ", ".join(f'"{c}"' for c in columns)


def _batches(cursor) -> Iterator[list[tuple]]:
    while rows := cursor.fetchmany(BATCH):
        yield rows


def save(s: Settings, target: Path) -> None:
    """The metastore in Postgres as the SQLite file ``target``; one consistent moment, also while others write."""
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        made = _empty_sqlite(s, Path(tmp))
        with closing(sqlite3.connect(made)) as to, closing(psycopg2.connect(s.metastore_url)) as pg:
            pg.set_session(isolation_level="REPEATABLE READ", readonly=True)
            to.execute("PRAGMA foreign_keys=OFF")
            for table in _tables(to):
                columns = _columns(to, table)
                to.execute(f"DELETE FROM {table}")
                with pg.cursor() as c:
                    c.execute(
                        "SELECT 1 FROM information_schema.columns WHERE table_name=%s AND column_name='rowid'", (table,)
                    )
                    order = " ORDER BY rowid" if c.fetchone() else ""
                with pg.cursor(name="copy") as c:  # a cursor on the server: the history can be long
                    c.execute(f"SELECT {_list(columns)} FROM {table}{order}")
                    marks = ",".join("?" * len(columns))
                    for rows in _batches(c):
                        to.executemany(f"INSERT INTO {table}({_list(columns)}) VALUES ({marks})", rows)
            to.commit()
            to.execute("PRAGMA journal_mode=DELETE")  # everything in the one file
        made.replace(target)


def load(source: Path, s: Settings) -> None:
    """Fill an empty Postgres metastore from a SQLite file. Refuses when someone has used it already."""
    from ..runtime import Runtime

    Runtime(s).close()  # makes the tables
    with closing(sqlite3.connect(source)) as db, closing(psycopg2.connect(s.metastore_url)) as pg, pg, pg.cursor() as c:
        c.execute(
            "SELECT EXISTS (SELECT 1 FROM tables) OR EXISTS (SELECT 1 FROM jobs)"
            " OR EXISTS (SELECT 1 FROM connections) OR (SELECT COUNT(*) FROM principals) > 1"
        )
        if c.fetchone()[0]:
            raise BadRequest("The Postgres metastore is in use. Restore into a new, empty database")
        tables = _tables(db)
        for table in reversed(tables):
            c.execute(f"DELETE FROM {table}")
        for table in tables:
            _load_table(db, c, table)


def _load_table(db: sqlite3.Connection, c, table: str) -> None:
    c.execute(
        "SELECT column_name, is_identity FROM information_schema.columns"
        " WHERE table_name=%s AND table_schema=current_schema()",
        (table,),
    )
    there = dict(c.fetchall())
    columns = [x for x in _columns(db, table) if x in there]
    if not columns:
        return  # a table of another version
    for rows in _batches(db.execute(f"SELECT {_list(columns)} FROM {table} ORDER BY rowid")):
        execute_values(c, f"INSERT INTO {table}({_list(columns)}) VALUES %s", rows)
    for column in columns:
        if there[column] == "YES":  # the next number must be higher than all that came along
            c.execute(
                f"SELECT setval(pg_get_serial_sequence(%s, %s), COALESCE((SELECT MAX({column}) FROM {table}), 0) + 1)",
                (table, column),
            )
