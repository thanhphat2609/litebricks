"""``litebricks backup`` and ``litebricks restore``: the data folder as one file.

Works while the server runs. The catalog is copied first, then the logs of the Delta tables, then their data files: a
data file is always written before the log that names it, so every table in the copy can be read. A catalog in Postgres
becomes a SQLite file here (``catalog/transfer.py``). With Azure Blob the tables, notebooks and logs of runs are not on
this disk; protect them in the storage account.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from . import __version__
from .catalog import transfer
from .config import Settings
from .errors import BadRequest

PREFIX, SUFFIX = "litebricks-", ".tgz"
DATABASE = "metastore.db"
KEYS = ("secret.key", "admin_token")
FOLDERS = ("workspace", "catalogs", "volumes", "runs")
INFO = "backup.json"


def create(s: Settings, target: Path, keep: int | None = None) -> Path:
    """Write a backup into the folder ``target`` and remove all but the ``keep`` newest ones."""
    if not s.metastore_url and not (s.home / DATABASE).is_file():
        raise BadRequest(f"There is no LiteBricks data in {s.home}")
    if any(target.resolve().is_relative_to((s.home / f).resolve()) for f in FOLDERS):
        raise BadRequest("Write the backup to a folder outside the data that is backed up")
    target.mkdir(parents=True, exist_ok=True)
    done = target / f"{PREFIX}{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}{SUFFIX}"
    part = done.with_suffix(".part")
    try:
        # it contains the encryption key: only for the owner, from the first byte on
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as raw:
            with tarfile.open(fileobj=raw, mode="w:gz", compresslevel=1) as tar:
                _write(s, tar)
            raw.flush()
            os.fsync(raw.fileno())
        check(part)
        part.replace(done)
    finally:
        part.unlink(missing_ok=True)
    if keep:
        for old in sorted(target.glob(f"{PREFIX}*{SUFFIX}"))[:-keep]:
            old.unlink()
    return done


def _write(s: Settings, tar: tarfile.TarFile) -> None:
    info = json.dumps({"version": __version__, "storage_uri": s.storage_uri}).encode()
    entry = tarfile.TarInfo(INFO)
    entry.size = len(info)
    tar.addfile(entry, io.BytesIO(info))
    with tempfile.TemporaryDirectory(dir=s.home) as tmp:
        copy = Path(tmp) / DATABASE
        if s.metastore_url:
            transfer.save(s, copy)
        else:
            with closing(sqlite3.connect(s.home / DATABASE)) as live, closing(sqlite3.connect(copy)) as to:
                live.backup(to)
        tar.add(copy, DATABASE)
    for name, file in zip(KEYS, (s.secret_key_path, s.home / KEYS[1]), strict=True):
        if file.is_file():
            tar.add(file, name)
    if not s.storage_uri:
        for f in _files(s.home):
            try:
                tar.add(f, f.relative_to(s.home).as_posix(), recursive=False)
            except FileNotFoundError:
                continue  # removed since we looked


def _files(home: Path) -> Iterator[Path]:
    everything = [f for name in FOLDERS for f in sorted((home / name).rglob("*")) if not f.is_symlink()]
    logs = [f for f in everything if "_delta_log" in f.parts]
    seen = set(logs)
    yield from logs
    # look again: the logs may name files that were written after the first look
    for name in FOLDERS:
        yield from (f for f in sorted((home / name).rglob("*")) if f not in seen and "_delta_log" not in f.parts)


def check(file: Path) -> dict:
    """Read the whole file. Raises when it is damaged or no backup; returns its description."""
    try:
        with tarfile.open(file, "r:gz") as tar:
            names = {m.name for m in tar}
            if not {INFO, DATABASE} <= names:
                raise BadRequest(f"{file} is not a LiteBricks backup")
            return json.load(tar.extractfile(INFO))
    except (tarfile.TarError, EOFError, OSError, ValueError) as e:
        raise BadRequest(f"{file} cannot be read: {e}") from None


def restore(file: Path, s: Settings) -> dict:
    """Put a backup into an empty data folder, and its catalog into Postgres when that is used. It never replaces
    data.
    """
    home = s.home
    info = check(file)
    if home.exists() and any(home.iterdir()):
        raise BadRequest(f"{home} is not empty. Stop LiteBricks, move this folder away, and try again")
    home.mkdir(parents=True, exist_ok=True)
    # next to the home, so that a failed try leaves the home empty; in a container that folder can be read-only
    near = home.parent if os.access(home.parent, os.W_OK) else None
    with tarfile.open(file, "r:gz") as tar, tempfile.TemporaryDirectory(dir=near) as tmp:
        if s.secret_key_file:
            _check_key(tar, s)
        tar.extract(DATABASE, tmp, filter="data")
        _check_database(Path(tmp) / DATABASE)
        if s.metastore_url:
            transfer.load(Path(tmp) / DATABASE, s)  # first: it refuses when the database is in use
        tar.extractall(home, filter="data")
        (home / DATABASE).unlink()
        if not s.metastore_url:
            shutil.move(Path(tmp) / DATABASE, home / DATABASE)
        if s.secret_key_file:
            (home / KEYS[0]).unlink(missing_ok=True)  # the key is in that file
    for name in KEYS:
        if (home / name).is_file():
            (home / name).chmod(0o600)
    return info


def _check_key(tar: tarfile.TarFile, s: Settings) -> None:
    """With a key file of its own, an installation can read the saved passwords only if it is the key of the backup."""
    if KEYS[0] not in tar.getnames():
        return
    here = s.secret_key_path.read_bytes().strip() if s.secret_key_path.is_file() else b""
    if tar.extractfile(KEYS[0]).read().strip() != here:
        raise BadRequest(f"{s.secret_key_path} is not the key of this backup. Put the backup's {KEYS[0]} there first")


def _check_database(file: Path) -> None:
    with closing(sqlite3.connect(file)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BadRequest("The catalog in this backup is damaged. Use an older backup")
        db.execute("DELETE FROM workers")  # none of them can still be running
        db.commit()
