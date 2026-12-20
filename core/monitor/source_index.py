# -*- coding: utf-8 -*-
"""
SQLite 本地持久化索引

按 TASKNYA_DATA_DIR（默认 data）与 task_id 隔离，保存目录/文件基线、
WebDAV sync-token 与单文件状态。索引写入使用 WAL 模式。
"""

import hashlib
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from core.monitor.file_source import DirRecord, SourceEntry, StatInfo, parent_of

logger = logging.getLogger(__name__)


def get_data_dir() -> str:
    """返回数据目录，TASKNYA_DATA_DIR 未设置时默认为 data。"""
    raw = os.environ.get("TASKNYA_DATA_DIR") or "data"
    return os.path.abspath(os.path.expanduser(raw))


def sanitize_task_id(task_id: Any) -> str:
    text = str(task_id).strip() if task_id not in (None, "") else "default"
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", text).strip("._-") or "task"
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    return "%s_%s" % (safe[:64], digest)


def make_index_path(task_id: Any, data_dir: Optional[str] = None) -> str:
    base = os.path.abspath(os.path.expanduser(data_dir)) if data_dir else get_data_dir()
    return os.path.join(base, "monitor_index", "%s.sqlite3" % sanitize_task_id(task_id))


class SourceIndex:
    """线程安全的轻量 SQLite 索引。"""

    def __init__(self, task_id: Any = "default", data_dir: Optional[str] = None):
        self.task_id = str(task_id).strip() if task_id not in (None, "") else "default"
        self.data_dir = os.path.abspath(os.path.expanduser(data_dir)) if data_dir else get_data_dir()
        self.index_dir = os.path.join(self.data_dir, "monitor_index")
        self.path = make_index_path(self.task_id, self.data_dir)
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()
        self._entry_count: Optional[int] = None
        self._fresh_db = False
        self._pending_source_identity: Optional[str] = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        os.makedirs(self.index_dir, exist_ok=True)
        fresh = not os.path.exists(self.path)
        conn = sqlite3.connect(self.path, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=10000")
            self._create_schema(conn)
        except Exception:
            conn.close()
            raise
        self._conn = conn
        self._fresh_db = fresh
        return conn

    @staticmethod
    def _create_schema(conn: sqlite3.Connection):
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS entries (
                path TEXT PRIMARY KEY,
                size INTEGER NOT NULL DEFAULT 0,
                mtime REAL NOT NULL DEFAULT 0,
                mtime_ns INTEGER,
                is_dir INTEGER NOT NULL DEFAULT 0,
                etag TEXT,
                parent TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS dirs (
                path TEXT PRIMARY KEY,
                mtime_ns INTEGER NOT NULL DEFAULT 0,
                ctime_ns INTEGER NOT NULL DEFAULT 0,
                parent TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS file_states (
                key TEXT PRIMARY KEY,
                exists_flag INTEGER NOT NULL DEFAULT 0,
                is_dir INTEGER NOT NULL DEFAULT 0,
                size INTEGER NOT NULL DEFAULT 0,
                mtime REAL NOT NULL DEFAULT 0,
                mtime_ns INTEGER,
                etag TEXT,
                updated_at REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_entries_parent ON entries(parent);
            CREATE INDEX IF NOT EXISTS idx_dirs_parent ON dirs(parent);
            """
        )
        conn.commit()

    def _ensure_open(self) -> sqlite3.Connection:
        with self._lock:
            return self._connect()

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> SourceEntry:
        return SourceEntry(
            path=row["path"],
            size=int(row["size"] or 0),
            mtime=float(row["mtime"] or 0.0),
            mtime_ns=row["mtime_ns"],
            is_dir=bool(row["is_dir"]),
            etag=row["etag"],
            parent=row["parent"] or "",
        )

    @staticmethod
    def _row_to_dir(row: sqlite3.Row) -> DirRecord:
        return DirRecord(
            path=row["path"],
            mtime_ns=int(row["mtime_ns"] or 0),
            ctime_ns=int(row["ctime_ns"] or 0),
            parent=row["parent"] or "",
        )

    @staticmethod
    def _like_prefix(prefix: str) -> str:
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return escaped + "/%"

    @staticmethod
    def _insert_flat_chunked(
        conn: sqlite3.Connection,
        table: str,
        columns: str,
        placeholder_count: int,
        flat_values: List[Any],
        row_count: int,
        chunk_size: int = 100,
    ):
        if row_count <= 0:
            return
        prefix = "INSERT INTO %s(%s) VALUES " % (table, columns)
        one = "(%s)" % ",".join("?" for _ in range(placeholder_count))
        if row_count <= chunk_size:
            conn.execute(prefix + ",".join([one] * row_count), flat_values)
            return
        for start in range(0, row_count, chunk_size):
            count = min(chunk_size, row_count - start)
            begin = start * placeholder_count
            end = begin + count * placeholder_count
            conn.execute(
                prefix + ",".join([one] * count),
                flat_values[begin:end],
            )

    def close(self):
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None
                    self._entry_count = None
                    self._fresh_db = False
                    self._pending_source_identity = None

    # ---- meta ----
    def meta_get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._lock:
            conn = self._ensure_open()
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return row["value"] if row is not None else default

    def meta_set(self, key: str, value: Optional[str]):
        with self._lock:
            conn = self._ensure_open()
            if value is None:
                conn.execute("DELETE FROM meta WHERE key = ?", (key,))
            else:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(value)),
                )
            conn.commit()

    def meta_delete(self, key: str):
        self.meta_set(key, None)

    def source_matches(self, identity: str) -> bool:
        if self._conn is not None and self._fresh_db:
            return False
        return self.meta_get("source_identity") == identity

    def reset_for_new_source(self, identity: str):
        with self._lock:
            conn = self._ensure_open()
            if self._fresh_db:
                self._entry_count = 0
                self._pending_source_identity = identity
                return
            with conn:
                conn.execute("DELETE FROM entries")
                conn.execute("DELETE FROM dirs")
                conn.execute(
                    "DELETE FROM meta WHERE key IN "
                    "('webdav_sync_token', 'local_root_identity')"
                )
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES('source_identity', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (identity,),
                )
            self._entry_count = 0
            self._fresh_db = False
            self._pending_source_identity = None

    # ---- entries ----
    def entry_count(self) -> int:
        with self._lock:
            if self._entry_count is None:
                conn = self._ensure_open()
                row = conn.execute("SELECT COUNT(*) AS c FROM entries").fetchone()
                self._entry_count = int(row["c"] or 0)
            return self._entry_count

    def get_entry(self, path: str) -> Optional[SourceEntry]:
        with self._lock:
            conn = self._ensure_open()
            row = conn.execute("SELECT * FROM entries WHERE path = ?", (path,)).fetchone()
            return self._row_to_entry(row) if row is not None else None

    def all_entries(self) -> Dict[str, SourceEntry]:
        with self._lock:
            conn = self._ensure_open()
            rows = conn.execute("SELECT * FROM entries").fetchall()
            return {row["path"]: self._row_to_entry(row) for row in rows}

    def entries_in_dir(self, parent: str) -> Dict[str, SourceEntry]:
        with self._lock:
            conn = self._ensure_open()
            rows = conn.execute(
                "SELECT * FROM entries WHERE parent = ? AND path != ?",
                (parent, parent),
            ).fetchall()
            return {row["path"]: self._row_to_entry(row) for row in rows}

    def paths_by_parent(self) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]]]:
        """单次查询返回按父目录分组的条目路径与目录路径，供批量枚举复用。"""
        with self._lock:
            conn = self._ensure_open()
            entry_rows = conn.execute("SELECT path, parent FROM entries").fetchall()
            dir_rows = conn.execute("SELECT path, parent FROM dirs").fetchall()
        entries: Dict[str, Set[str]] = {}
        for row in entry_rows:
            entries.setdefault(row["parent"] or "", set()).add(row["path"])
        dirs: Dict[str, Set[str]] = {}
        for row in dir_rows:
            dirs.setdefault(row["parent"] or "", set()).add(row["path"])
        return entries, dirs

    def entry_paths_in_dir(self, parent: str) -> Set[str]:
        with self._lock:
            conn = self._ensure_open()
            rows = conn.execute(
                "SELECT path FROM entries WHERE parent = ? AND path != ?",
                (parent, parent),
            ).fetchall()
            return {row["path"] for row in rows}

    def find_entries_under(self, prefix: str) -> List[SourceEntry]:
        with self._lock:
            conn = self._ensure_open()
            if not prefix:
                rows = conn.execute("SELECT * FROM entries").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM entries WHERE path = ? OR path LIKE ? ESCAPE '\\'",
                    (prefix, self._like_prefix(prefix)),
                ).fetchall()
            return [self._row_to_entry(row) for row in rows]

    def _insert_entry(self, conn: sqlite3.Connection, entry: SourceEntry):
        conn.execute(
            "INSERT INTO entries(path, size, mtime, mtime_ns, is_dir, etag, parent) "
            "VALUES(?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(path) DO UPDATE SET size = excluded.size, mtime = excluded.mtime, "
            "mtime_ns = excluded.mtime_ns, is_dir = excluded.is_dir, "
            "etag = excluded.etag, parent = excluded.parent",
            (
                entry.path,
                int(entry.size or 0),
                float(entry.mtime or 0.0),
                entry.mtime_ns,
                1 if entry.is_dir else 0,
                entry.etag,
                entry.parent if entry.parent is not None else parent_of(entry.path),
            ),
        )

    def upsert_entries(self, entries: Iterable[SourceEntry]):
        items = list(entries)
        if not items:
            return
        with self._lock:
            conn = self._ensure_open()
            existing: Set[str] = set()
            paths = [item.path for item in items]
            chunk_size = 400
            for start in range(0, len(paths), chunk_size):
                chunk = paths[start : start + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    "SELECT path FROM entries WHERE path IN (%s)" % placeholders, chunk
                ).fetchall()
                existing.update(row["path"] for row in rows)
            with conn:
                conn.executemany(
                    "INSERT INTO entries(path, size, mtime, mtime_ns, is_dir, etag, parent) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(path) DO UPDATE SET size = excluded.size, mtime = excluded.mtime, "
                    "mtime_ns = excluded.mtime_ns, is_dir = excluded.is_dir, "
                    "etag = excluded.etag, parent = excluded.parent",
                    [
                        (
                            item.path,
                            int(item.size or 0),
                            float(item.mtime or 0.0),
                            item.mtime_ns,
                            1 if item.is_dir else 0,
                            item.etag,
                            item.parent if item.parent is not None else parent_of(item.path),
                        )
                        for item in items
                    ],
                )
            if self._entry_count is not None:
                added = sum(1 for item in items if item.path not in existing)
                self._entry_count += added

    def delete_entries(self, paths: Iterable[str]):
        unique_paths = list({path for path in paths if path is not None})
        if not unique_paths:
            return
        with self._lock:
            conn = self._ensure_open()
            deleted = 0
            with conn:
                for path in unique_paths:
                    cursor = conn.execute("DELETE FROM entries WHERE path = ?", (path,))
                    deleted += cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
            if self._entry_count is not None:
                self._entry_count = max(0, self._entry_count - deleted)

    def delete_entries_under(self, prefixes: Iterable[str]):
        for prefix in {p for p in prefixes if p is not None}:
            if not prefix:
                continue
            old_count = len(self.find_entries_under(prefix))
            with self._lock:
                conn = self._ensure_open()
                with conn:
                    conn.execute(
                        "DELETE FROM entries WHERE path = ? OR path LIKE ? ESCAPE '\\'",
                        (prefix, self._like_prefix(prefix)),
                    )
                if self._entry_count is not None:
                    self._entry_count = max(0, self._entry_count - old_count)

    def replace_all(
        self,
        entries: Dict[str, SourceEntry],
        dirs: Dict[str, DirRecord],
        extra_meta: Optional[Dict[str, str]] = None,
    ):
        with self._lock:
            conn = self._ensure_open()
            merged_meta: Dict[str, str] = {}
            if self._pending_source_identity:
                merged_meta["source_identity"] = self._pending_source_identity
            if extra_meta:
                merged_meta.update(extra_meta)
            entry_values: List[Any] = []
            extend_entries = entry_values.extend
            for entry in entries.values():
                extend_entries(
                    (
                        entry.path,
                        entry.size,
                        entry.mtime,
                        entry.mtime_ns,
                        entry.is_dir,
                        entry.etag,
                        entry.parent,
                    )
                )
            dir_values: List[Any] = []
            extend_dirs = dir_values.extend
            for record in dirs.values():
                extend_dirs(
                    (
                        record.path,
                        record.mtime_ns,
                        record.ctime_ns,
                        record.parent,
                    )
                )
            with conn:
                if not self._fresh_db:
                    conn.execute("DELETE FROM entries")
                    conn.execute("DELETE FROM dirs")
                self._insert_flat_chunked(
                    conn,
                    "entries",
                    "path, size, mtime, mtime_ns, is_dir, etag, parent",
                    7,
                    entry_values,
                    len(entries),
                )
                self._insert_flat_chunked(
                    conn,
                    "dirs",
                    "path, mtime_ns, ctime_ns, parent",
                    4,
                    dir_values,
                    len(dirs),
                )
                if merged_meta:
                    conn.executemany(
                        "INSERT INTO meta(key, value) VALUES(?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        [(str(key), str(value)) for key, value in merged_meta.items()],
                    )
            self._entry_count = len(entries)
            self._fresh_db = False
            self._pending_source_identity = None

    # ---- dirs ----
    def all_dirs(self) -> Dict[str, DirRecord]:
        with self._lock:
            conn = self._ensure_open()
            rows = conn.execute("SELECT * FROM dirs").fetchall()
            return {row["path"]: self._row_to_dir(row) for row in rows}

    def dirs_in_dir(self, parent: str) -> Dict[str, DirRecord]:
        with self._lock:
            conn = self._ensure_open()
            rows = conn.execute(
                "SELECT * FROM dirs WHERE parent = ? AND path != ?",
                (parent, parent),
            ).fetchall()
            return {row["path"]: self._row_to_dir(row) for row in rows}

    def dir_paths_in_dir(self, parent: str) -> Set[str]:
        with self._lock:
            conn = self._ensure_open()
            rows = conn.execute(
                "SELECT path FROM dirs WHERE parent = ? AND path != ?",
                (parent, parent),
            ).fetchall()
            return {row["path"] for row in rows}

    def upsert_dirs(self, dirs: Dict[str, DirRecord]):
        if not dirs:
            return
        with self._lock:
            conn = self._ensure_open()
            with conn:
                conn.executemany(
                    "INSERT INTO dirs(path, mtime_ns, ctime_ns, parent) VALUES(?, ?, ?, ?) "
                    "ON CONFLICT(path) DO UPDATE SET mtime_ns = excluded.mtime_ns, "
                    "ctime_ns = excluded.ctime_ns, parent = excluded.parent",
                    [
                        (
                            record.path,
                            int(record.mtime_ns),
                            int(record.ctime_ns),
                            record.parent,
                        )
                        for record in dirs.values()
                    ],
                )

    def replace_dirs(self, dirs: Dict[str, DirRecord]):
        with self._lock:
            conn = self._ensure_open()
            with conn:
                conn.execute("DELETE FROM dirs")
                conn.executemany(
                    "INSERT INTO dirs(path, mtime_ns, ctime_ns, parent) VALUES(?, ?, ?, ?)",
                    [
                        (
                            record.path,
                            int(record.mtime_ns),
                            int(record.ctime_ns),
                            record.parent,
                        )
                        for record in dirs.values()
                    ],
                )

    def delete_dirs_under(self, prefixes: Iterable[str]):
        for prefix in {p for p in prefixes if p is not None}:
            if not prefix:
                continue
            with self._lock:
                conn = self._ensure_open()
                with conn:
                    conn.execute(
                        "DELETE FROM dirs WHERE path = ? OR path LIKE ? ESCAPE '\\'",
                        (prefix, self._like_prefix(prefix)),
                    )

    # ---- single file states ----
    def save_file_state(self, key: str, state: StatInfo):
        with self._lock:
            conn = self._ensure_open()
            with conn:
                conn.execute(
                    "INSERT INTO file_states(key, exists_flag, is_dir, size, mtime, mtime_ns, etag, updated_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET exists_flag = excluded.exists_flag, "
                    "is_dir = excluded.is_dir, size = excluded.size, mtime = excluded.mtime, "
                    "mtime_ns = excluded.mtime_ns, etag = excluded.etag, updated_at = excluded.updated_at",
                    (
                        key,
                        1 if state.exists else 0,
                        1 if state.is_dir else 0,
                        int(state.size or 0),
                        float(state.mtime or 0.0),
                        state.mtime_ns,
                        state.etag,
                        time.time(),
                    ),
                )

    def load_file_state(self, key: str) -> Optional[StatInfo]:
        with self._lock:
            conn = self._ensure_open()
            row = conn.execute("SELECT * FROM file_states WHERE key = ?", (key,)).fetchone()
            if row is None:
                return None
            return StatInfo(
                exists=bool(row["exists_flag"]),
                is_dir=bool(row["is_dir"]),
                size=int(row["size"] or 0),
                mtime=float(row["mtime"] or 0.0),
                mtime_ns=row["mtime_ns"],
                etag=row["etag"],
            )
