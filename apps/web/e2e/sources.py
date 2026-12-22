"""Makes small SQLite copies of the demo's three source databases: python sources.py <folder>."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "api" / "tests"))
from demo_sources import SOURCES  # noqa: E402

for name, statements in SOURCES.items():
    with sqlite3.connect(Path(sys.argv[1]) / f"{name}.db") as c:
        for s in statements:
            c.execute(s)
