"""A bounded cache of published bytes. SQLite and input fingerprints own freshness."""

from collections import OrderedDict
from threading import Lock
from contextlib import closing
import json
import sqlite3
import os

from processlab.report import dataset_id


class Published:
    def __init__(self, path, cap_bytes=12 * 1024 * 1024):
        self.path = path
        self.cap = cap_bytes
        self.cache = OrderedDict()
        self.lock = Lock()
        self.hits = self.misses = 0

    def _revision(self):
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path, timeout=8)) as db:
            try:
                return db.execute(
                    "SELECT key,tick,(SELECT MAX(rowid) FROM decisions) FROM inputs CROSS JOIN clock"
                ).fetchone()
            except sqlite3.OperationalError as exc:
                if "no such table" not in str(exc):
                    raise
                return None

    def current_tick(self) -> int:
        """Read the matching clock without initializing or publishing a dashboard."""
        version = self._revision()
        return version[1] if version and version[0] == dataset_id() else 0

    def get(self, view, build):
        # Coalesce cold reads. A concurrent reviewer/worker still commits independently.
        with self.lock:
            source = dataset_id()
            version = self._revision()
            key = (
                source,
                version,
                view.line,
                view.price,
                view.remaining,
                bool(os.getenv("PROCESS_MODEL", "").strip()),
                os.getenv("PROCESS_ALLOW_EXTERNAL_MODEL", ""),
            )
            if version and version[0] == source and key in self.cache:
                self.hits += 1
                self.cache.move_to_end(key)
                return self.cache[key]
            self.misses += 1
            result = build()
            payload = json.dumps(
                result, separators=(",", ":"), ensure_ascii=False, allow_nan=False
            ).encode()
            # Only store if the database did not change across the build.
            if (
                version
                and version[0] == source
                and version == self._revision()
                and result["report"]["dataset_id"] == source
                and len(payload) <= self.cap
            ):
                self.cache[key] = payload
                while sum(map(len, self.cache.values())) > self.cap:
                    self.cache.popitem(last=False)
            return payload
