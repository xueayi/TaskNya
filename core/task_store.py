# -*- coding: utf-8 -*-
"""
多任务 SQLite 存储：任务、草稿、配置版本与历史记录
"""

import json
import logging
import os
import sqlite3
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from core.task_models import TaskRecord

logger = logging.getLogger(__name__)


def _now_str() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _loads(value: Optional[str], default: Any) -> Any:
    if value is None or value == '':
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class TaskStore:
    """基于 SQLite 的任务持久化层"""

    def __init__(self, data_dir: str):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.db_path = os.path.join(self.data_dir, 'tasks.db')
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA busy_timeout = 5000')
        return conn

    def _init_db(self):
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        config TEXT NOT NULL,
                        draft TEXT,
                        version INTEGER NOT NULL DEFAULT 1,
                        status TEXT NOT NULL DEFAULT 'stopped',
                        pending_count INTEGER NOT NULL DEFAULT 0,
                        scanned_count INTEGER NOT NULL DEFAULT 0,
                        last_success TEXT,
                        error TEXT,
                        created_at TEXT,
                        updated_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS task_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        task_id TEXT NOT NULL,
                        timestamp TEXT NOT NULL,
                        method TEXT,
                        detail TEXT,
                        report TEXT,
                        delivery TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_task_history_task
                        ON task_history (task_id, id);
                    CREATE TABLE IF NOT EXISTS task_config_versions (
                        task_id TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        name TEXT,
                        config TEXT NOT NULL,
                        created_at TEXT,
                        PRIMARY KEY (task_id, version)
                    );
                    CREATE TABLE IF NOT EXISTS task_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def _row_to_task(self, row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            id=row['id'],
            name=row['name'],
            config=_loads(row['config'], {}),
            draft=_loads(row['draft'], None),
            version=int(row['version'] or 1),
            status=row['status'] or 'stopped',
            pending_count=int(row['pending_count'] or 0),
            scanned_count=int(row['scanned_count'] or 0),
            last_success=row['last_success'],
            error=row['error'],
            created_at=row['created_at'] or '',
            updated_at=row['updated_at'] or '',
        )

    def load_tasks(self) -> List[TaskRecord]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    'SELECT * FROM tasks ORDER BY created_at ASC, id ASC'
                ).fetchall()
                return [self._row_to_task(row) for row in rows]
            finally:
                conn.close()

    def get_task(self, task_id: str) -> Optional[TaskRecord]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    'SELECT * FROM tasks WHERE id = ?', (task_id,)
                ).fetchone()
                return self._row_to_task(row) if row else None
            finally:
                conn.close()

    def insert_task(self, task: TaskRecord):
        now = _now_str()
        task.created_at = task.created_at or now
        task.updated_at = task.updated_at or now
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO tasks (
                        id, name, config, draft, version, status,
                        pending_count, scanned_count, last_success, error,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task.id,
                        task.name,
                        _dumps(task.config),
                        _dumps(task.draft) if task.draft is not None else None,
                        int(task.version),
                        task.status,
                        int(task.pending_count),
                        int(task.scanned_count),
                        task.last_success,
                        task.error,
                        task.created_at,
                        task.updated_at,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        self.save_config_version(task)

    def update_task(self, task: TaskRecord):
        task.updated_at = _now_str()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE tasks SET
                        name = ?, config = ?, draft = ?, version = ?, status = ?,
                        pending_count = ?, scanned_count = ?, last_success = ?,
                        error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        task.name,
                        _dumps(task.config),
                        _dumps(task.draft) if task.draft is not None else None,
                        int(task.version),
                        task.status,
                        int(task.pending_count),
                        int(task.scanned_count),
                        task.last_success,
                        task.error,
                        task.updated_at,
                        task.id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def save_config_version(self, task: TaskRecord):
        """保存任务某一版本的完整配置"""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO task_config_versions (
                        task_id, version, name, config, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        task.id,
                        int(task.version),
                        task.name,
                        _dumps(task.config),
                        task.updated_at or _now_str(),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_config_version(self, task_id: str, version: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT config FROM task_config_versions
                    WHERE task_id = ? AND version = ?
                    """,
                    (task_id, int(version)),
                ).fetchone()
                if not row:
                    return None
                return _loads(row['config'], {})
            finally:
                conn.close()

    def delete_config_version(self, task_id: str, version: int):
        """删除指定任务版本快照（用于失败回滚）"""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    'DELETE FROM task_config_versions WHERE task_id = ? AND version = ?',
                    (task_id, int(version)),
                )
                conn.commit()
            finally:
                conn.close()

    def delete_task(self, task_id: str):
        with self._lock:
            conn = self._connect()
            try:
                conn.execute('DELETE FROM tasks WHERE id = ?', (task_id,))
                conn.execute('DELETE FROM task_history WHERE task_id = ?', (task_id,))
                conn.execute(
                    'DELETE FROM task_config_versions WHERE task_id = ?', (task_id,)
                )
                conn.commit()
            finally:
                conn.close()

    def add_history(self,
                    task_id: str,
                    timestamp: str,
                    method: str,
                    detail: str,
                    report: Any = None,
                    delivery: Any = None) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO task_history (
                        task_id, timestamp, method, detail, report, delivery
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        timestamp,
                        method,
                        detail,
                        _dumps(report) if report is not None else None,
                        _dumps(delivery if delivery is not None else {}),
                    ),
                )
                conn.commit()
                return int(cursor.lastrowid)
            finally:
                conn.close()

    def update_history_delivery(self, history_id: int, delivery: Any):
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    'UPDATE task_history SET delivery = ? WHERE id = ?',
                    (_dumps(delivery if delivery is not None else {}), int(history_id)),
                )
                conn.commit()
            finally:
                conn.close()

    def list_history(self, task_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT timestamp, method, detail, report, delivery
                    FROM task_history WHERE task_id = ?
                    ORDER BY id DESC
                    """,
                    (task_id,),
                ).fetchall()
                history = []
                for row in rows:
                    history.append({
                        'timestamp': row['timestamp'],
                        'method': row['method'],
                        'detail': row['detail'],
                        'report': _loads(row['report'], None),
                        'delivery': _loads(row['delivery'], {}),
                    })
                return history
            finally:
                conn.close()

    def get_meta(self, key: str) -> Optional[str]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    'SELECT value FROM task_meta WHERE key = ?', (key,)
                ).fetchone()
                return row['value'] if row else None
            finally:
                conn.close()

    def set_meta(self, key: str, value: str):
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    'INSERT OR REPLACE INTO task_meta (key, value) VALUES (?, ?)',
                    (key, value),
                )
                conn.commit()
            finally:
                conn.close()
