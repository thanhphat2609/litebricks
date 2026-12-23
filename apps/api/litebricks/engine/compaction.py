"""Many small files make a table slow. Compaction joins them; it runs by itself after a write that leaves too many."""

from __future__ import annotations

import logging
from collections import defaultdict

import pyarrow as pa
from deltalake import DeltaTable

from ..catalog.models import Principal

log = logging.getLogger("litebricks.compaction")
SMALL_FILE = 32 * 1024 * 1024
TARGET_FILE = 128 * 1024 * 1024


def small_files(dt: DeltaTable) -> int:
    """How many files compaction would save. Files are only joined inside one partition."""
    files = pa.table(dt.get_add_actions(flatten=True)).to_pydict()
    parts = [k for k in files if k.startswith("partition.")]
    groups: dict[tuple, int] = defaultdict(int)
    for i, size in enumerate(files.get("size_bytes", [])):
        if size < SMALL_FILE:
            groups[tuple(files[k][i] for k in parts)] += 1
    return sum(n - 1 for n in groups.values())


class Compaction:
    def _compact(self, dt: DeltaTable) -> dict:
        threads = self.rt.settings.duckdb_threads
        m = dt.optimize.compact(target_size=TARGET_FILE, max_concurrent_tasks=threads)
        return {"files_removed": int(m.get("numFilesRemoved", 0)), "files_added": int(m.get("numFilesAdded", 0))}

    def optimize(self, p: Principal, full_name: str) -> dict:
        info = self._modify_access(p, self._norm(full_name))
        r = self._compact(self.open_delta(info))
        self.catalog.touch_table(info.full_name)
        self.store.audit(p.name, "OPTIMIZE", info.full_name, detail=r)
        return r

    def after_write(self, p: Principal, full_name: str, dt: DeltaTable) -> None:
        """Compact when it is worth it. The write itself is done, so a problem here must not fail it: another writer
        may have changed the same files, and the next write tries again.
        """
        limit = self.rt.settings.compact_files
        try:
            if limit and small_files(dt) >= limit:
                self.store.audit(p.name, "AUTO_OPTIMIZE", full_name, detail=self._compact(dt))
        except Exception as e:  # noqa: BLE001
            log.warning("Could not compact %s: %s", full_name, e)

    def old_files(self, full_name: str, hours: int) -> int:
        """UNCHECKED. How many files ``vacuum`` would remove; removes nothing."""
        dt = self.open_delta(self.catalog.find_table(full_name))
        return len(dt.vacuum(retention_hours=hours, dry_run=True, enforce_retention_duration=True))

    def vacuum(self, p: Principal, full_name: str, retention_hours: int = 168, dry_run: bool = False) -> dict:
        info = self._modify_access(p, self._norm(full_name))
        files = self.open_delta(info).vacuum(
            retention_hours=retention_hours, dry_run=dry_run, enforce_retention_duration=True
        )
        self.store.audit(p.name, "VACUUM", info.full_name, detail={"files": len(files), "dry_run": dry_run})
        return {"files": len(files), "dry_run": dry_run}
