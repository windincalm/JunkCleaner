"""SQLite 审计日志：每次清理留痕，可按次追溯。"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterable, List, Optional

from .models import ActionResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL NOT NULL,
    finished_at REAL,
    kind TEXT NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 1,
    item_count INTEGER NOT NULL DEFAULT 0,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    host TEXT, user TEXT, note TEXT,
    verification TEXT
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    item_id TEXT, path TEXT NOT NULL, category TEXT, safety TEXT,
    size INTEGER NOT NULL DEFAULT 0, mode TEXT,
    status TEXT NOT NULL, error TEXT, code TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_actions_run ON actions(run_id);
"""

# 老库升级：CREATE TABLE IF NOT EXISTS 不会给已存在的表补列，这里逐列 ALTER。
# 列已存在时 SQLite 抛 OperationalError，直接忽略即可。
MIGRATIONS = (
    ("actions", "code", "TEXT"),
    ("runs", "verification", "TEXT"),
)


class Journal:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)) or ".", exist_ok=True)
        with self._conn() as conn:
            conn.executescript(SCHEMA)
            for table, column, ddl in MIGRATIONS:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                except sqlite3.OperationalError:
                    pass  # 列已经有了，迁移过

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            yield conn
            conn.commit()
        finally:
            conn.close()

    def start_run(self, kind: str, dry_run: bool = True, host: str = "", user: str = "", note: str = "") -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO runs (started_at, kind, dry_run, host, user, note) VALUES (?,?,?,?,?,?)",
                (time.time(), kind, 1 if dry_run else 0, host, user, note),
            )
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, item_count: int, total_bytes: int,
                   verification: Optional[Dict[str, Any]] = None) -> None:
        blob = ""
        if verification:
            try:
                blob = json.dumps(verification, ensure_ascii=False, sort_keys=True)
            except (TypeError, ValueError):
                blob = ""
        with self._conn() as conn:
            conn.execute(
                "UPDATE runs SET finished_at=?, item_count=?, total_bytes=?, verification=? WHERE id=?",
                (time.time(), item_count, total_bytes, blob, run_id),
            )

    def record_actions(self, run_id: int, actions: Iterable[ActionResult]) -> None:
        rows = [
            (run_id, a.item_id, a.path, a.category, a.safety, a.size, a.mode,
             a.status, a.error, getattr(a, "code", ""), time.time())
            for a in actions
        ]
        if not rows:
            return
        with self._conn() as conn:
            conn.executemany(
                "INSERT INTO actions (run_id, item_id, path, category, safety, size, mode, status, error, code, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )

    def recent_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()]

    def run_actions(self, run_id: int) -> List[Dict[str, Any]]:
        """某一次执行的全部动作（带回 code），审计页按次追溯用。"""
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM actions WHERE run_id=? ORDER BY id", (run_id,)
            ).fetchall()]

    def deleted_count(self) -> int:
        with self._conn() as conn:
            return int(conn.execute(
                "SELECT count(1) FROM actions WHERE status='deleted'"
            ).fetchone()[0])
