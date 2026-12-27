# -*- coding: utf-8 -*-
"""
目录监控模块（多文件感知）

递归监控指定目录中的文件变化，支持本地目录（含 WebDAV 挂载）与原生只读
WebDAV，使用 SQLite 本地持久化索引、增量扫描与稳定二次确认。
"""

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from core.monitor.base import BaseMonitor
from core.monitor.file_source import (
    DirRecord,
    LocalFileSource,
    ScanResult,
    SourceEntry,
    SourceError,
    SourceNotFound,
    StatInfo,
    WebDAVFileSource,
    normalize_rel_path,
)
from core.monitor.directory_merge import DirectoryMergeBuffer
from core.monitor.sampling import effective_sample_interval, parse_bool
from core.monitor.source_index import SourceIndex, get_data_dir, make_index_path

logger = logging.getLogger(__name__)


@dataclass
class FileInfo:
    """文件信息"""

    path: str
    name: str
    size: int
    mtime: float
    is_dir: bool

    @property
    def mtime_str(self) -> str:
        """格式化的修改时间"""
        return datetime.fromtimestamp(self.mtime).strftime("%Y-%m-%d %H:%M:%S")

    @property
    def size_str(self) -> str:
        """格式化的文件大小"""
        if self.is_dir:
            return "<目录>"
        size = float(self.size)
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024:
                return "%.1f %s" % (size, unit)
            size /= 1024
        return "%.1f TB" % size


@dataclass
class FileChange:
    """文件变化信息"""

    change_type: str
    file_info: FileInfo
    suggested_action: str = ""


@dataclass
class DirectorySnapshot:
    """目录快照"""

    scan_time: datetime
    files: Dict[str, FileInfo] = field(default_factory=dict)


@dataclass
class _PendingItem:
    change: FileChange
    signature: Tuple[Any, ...]
    first_seen: float
    last_seen: float
    entry: Optional[SourceEntry] = None
    next_sample_at: Optional[float] = None


def _extract_config(config: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if not isinstance(config, dict):
        return {}, {}
    nested = config.get("monitor")
    if isinstance(nested, dict):
        return nested, config
    return config, config


def _parse_delay(value: Any, default: float) -> float:
    if value is None or value == "":
        return float(default)
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip()
    try:
        return max(0.0, float(text))
    except (TypeError, ValueError):
        pass
    simple_seconds = re.match(r"^(\d+(?:\.\d+)?)\s*s$", text, re.IGNORECASE)
    if simple_seconds:
        return max(0.0, float(simple_seconds.group(1)))
    try:
        from core.utils.time_parser import parse_time_to_seconds

        return max(0.0, float(parse_time_to_seconds(text)))
    except Exception:
        return float(default)


def _normalize_keywords(keywords: Any) -> List[str]:
    if not keywords:
        return []
    if isinstance(keywords, str):
        keywords = [keywords]
    result: List[str] = []
    for keyword in keywords:
        if keyword is None:
            continue
        text = str(keyword)
        if text:
            result.append(text)
    return result


def _parent_of(path: str) -> str:
    if not path or "/" not in path:
        return ""
    return path.rsplit("/", 1)[0]


def _path_has_pending(dir_path: str, pending_paths: Set[str]) -> bool:
    if not pending_paths:
        return False
    if not dir_path:
        return True
    prefix = dir_path + "/"
    for path in pending_paths:
        if path == dir_path or path.startswith(prefix):
            return True
    return False


class DirectoryMonitor(BaseMonitor):
    """
    目录监控器（多文件感知）

    支持本地路径、WebDAV 挂载路径与原生只读 WebDAV，提供增量扫描、
    SQLite 持久化索引、按大小与 mtime 的逐项稳定确认和合并报告。
    """

    def __init__(self, config: Dict[str, Any]):
        """初始化目录监控器。"""
        monitor_cfg, root_cfg = _extract_config(config)
        self._config = monitor_cfg
        self._enabled = bool(monitor_cfg.get("check_directory_enabled", False))
        self.scan_path = monitor_cfg.get("check_directory_path", "") or ""
        if not isinstance(self.scan_path, str):
            self.scan_path = str(self.scan_path)

        source_raw = str(monitor_cfg.get("check_directory_source", "path") or "path").strip().lower()
        if source_raw in ("local", "filesystem", "fs"):
            source_raw = "path"
        elif source_raw in ("dav", "web_dav"):
            source_raw = "webdav"
        self.source_type = source_raw

        self.webdav_url = (
            monitor_cfg.get("webdav_url")
            or monitor_cfg.get("check_directory_webdav_url")
            or ""
        )
        if not isinstance(self.webdav_url, str):
            self.webdav_url = str(self.webdav_url)
        self.webdav_username = (
            monitor_cfg.get("webdav_username")
            or monitor_cfg.get("check_directory_webdav_username")
            or ""
        )
        self.webdav_password = (
            monitor_cfg.get("webdav_password")
            or monitor_cfg.get("check_directory_webdav_password")
            or ""
        )
        if self.source_type == "path" and self.scan_path.startswith(("http://", "https://")):
            self.source_type = "webdav"
            if not self.webdav_url:
                self.webdav_url = self.scan_path
            self.scan_path = ""

        self.include_folders = bool(monitor_cfg.get("check_directory_include_folders", False))
        self.exclude_keywords = _normalize_keywords(
            monitor_cfg.get("check_directory_exclude_keywords", [])
        )
        report_raw = monitor_cfg.get("check_directory_report_path", None)
        if report_raw is None or report_raw == "":
            self.report_path = None
        else:
            self.report_path = str(report_raw)
        self.recheck_delay = _parse_delay(
            monitor_cfg.get("check_directory_recheck_delay", 60), 60.0
        )
        self.sample_interval = _parse_delay(
            monitor_cfg.get("check_directory_sample_interval", 30), 30.0
        )
        self.merge_enabled = parse_bool(
            monitor_cfg.get("check_directory_merge_enabled", False), False
        )
        self.merge_quiet = _parse_delay(
            monitor_cfg.get("check_directory_merge_quiet", 150), 150.0
        )
        self.merge_max_wait = _parse_delay(
            monitor_cfg.get("check_directory_merge_max_wait", 600), 600.0
        )
        self.merge_min_interval = _parse_delay(
            monitor_cfg.get("check_directory_merge_min_interval", 600), 600.0
        )
        self.group_by_folder = parse_bool(
            monitor_cfg.get("check_directory_group_by_folder", False), False
        )
        self.fold_volumes = parse_bool(
            monitor_cfg.get("check_directory_fold_volumes", False), False
        )
        raw_fold_min = monitor_cfg.get("check_directory_fold_min", 3)
        try:
            if raw_fold_min in (None, ""):
                self.fold_min = 3
            else:
                parsed_fold_min = int(raw_fold_min)
                self.fold_min = (
                    3 if parsed_fold_min < 1 else max(2, parsed_fold_min)
                )
        except (TypeError, ValueError):
            self.fold_min = 3
        self.action_keywords = monitor_cfg.get("check_directory_action_keywords", {})
        if not isinstance(self.action_keywords, dict):
            self.action_keywords = {}

        self.detect_added = bool(monitor_cfg.get("check_directory_detect_added", True))
        self.detect_removed = bool(monitor_cfg.get("check_directory_detect_removed", True))
        self.detect_modified = bool(monitor_cfg.get("check_directory_detect_modified", False))
        self.continuous_mode = bool(monitor_cfg.get("check_directory_continuous_mode", False))

        self.task_id = str(
            monitor_cfg.get("task_id") or root_cfg.get("task_id") or "default"
        )
        self.data_dir = get_data_dir()
        self.index_path = make_index_path(self.task_id, self.data_dir)
        self._index = SourceIndex(self.task_id, self.data_dir)

        default_workers = 8 if self.source_type == "webdav" else 1
        try:
            raw_workers = monitor_cfg.get("check_directory_max_workers")
            self.max_workers = max(
                1, min(32, int(raw_workers if raw_workers is not None else default_workers))
            )
        except (TypeError, ValueError):
            self.max_workers = default_workers
        default_batch = 16 if self.source_type == "webdav" else 64
        try:
            raw_batch = monitor_cfg.get("check_directory_batch_size")
            self.batch_size = max(
                1, int(raw_batch if raw_batch is not None else default_batch)
            )
        except (TypeError, ValueError):
            self.batch_size = default_batch
        self.full_verify_interval = _parse_delay(
            monitor_cfg.get("check_directory_full_verify_interval", 300), 300.0
        )
        self.watch_enabled = bool(monitor_cfg.get("check_directory_watch", True))
        try:
            self.webdav_timeout = max(
                0.1, float(monitor_cfg.get("webdav_timeout", 15.0) or 15.0)
            )
        except (TypeError, ValueError):
            self.webdav_timeout = 15.0

        self._runtime_source = None
        self._source_identity: Optional[str] = None

        self._snapshot_cache: Optional[DirectorySnapshot] = None
        self._pending_changes: Optional[List[FileChange]] = None
        self._pending_timestamp: Optional[float] = None
        self._pending: Dict[Tuple[str, str], _PendingItem] = {}
        self._merge_buffer = DirectoryMergeBuffer(
            quiet=self.merge_quiet,
            max_wait=self.merge_max_wait,
            min_interval=self.merge_min_interval,
        )
        self._initialized = False
        self._baseline_ready = False
        self._recovering = False
        self._had_error = False
        self._status = "initializing"
        self._scanned_count = 0
        self._last_full_verify = 0.0
        self._audit_interval = self.full_verify_interval
        self._root_identity: Optional[str] = None
        self._source_error: Optional[str] = None
        self._last_report_data: Optional[Dict[str, Any]] = None

    @property
    def name(self) -> str:
        return "目录监控"

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def status(self) -> str:
        return self._status

    @property
    def pending_count(self) -> int:
        return len(self._pending) + len(self._merge_buffer)

    @property
    def scanned_count(self) -> int:
        return self._scanned_count

    @property
    def effective_sample_interval(self) -> float:
        return effective_sample_interval(self.recheck_delay, self.sample_interval)

    @property
    def last_error(self) -> Optional[str]:
        return self._source_error

    def _has_outstanding(self) -> bool:
        return bool(self._pending or self._merge_buffer)

    def _pending_paths(self) -> Set[str]:
        paths = {key[1] for key in self._pending.keys()}
        if self.merge_enabled:
            paths |= self._merge_buffer.paths()
        return paths

    @property
    def _last_snapshot(self) -> Optional[DirectorySnapshot]:
        if self._snapshot_cache is None and self._baseline_ready:
            self._snapshot_cache = self._snapshot_from_index()
        return self._snapshot_cache

    @_last_snapshot.setter
    def _last_snapshot(self, value: Optional[DirectorySnapshot]):
        self._snapshot_cache = value

    # ------------------------------------------------------------------
    # 运行时构建
    # ------------------------------------------------------------------
    def _report_file_path(self) -> str:
        if self.report_path:
            return self.report_path
        raw_task_id = str(self.task_id).strip() if self.task_id not in (None, "") else "default"
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_task_id).strip("._-") or "task"
        if safe != raw_task_id or len(safe) > 100:
            digest = hashlib.sha1(raw_task_id.encode("utf-8")).hexdigest()[:8]
            safe = "%s_%s" % (safe[:80], digest)
        return os.path.join(self.data_dir, "reports", "%s.txt" % safe)

    def _build_source_identity(self) -> str:
        payload = {
            "kind": "directory-source-v1",
            "source": self.source_type,
            "path": (
                "%s|%s" % (self.webdav_url, normalize_rel_path(self.scan_path.lstrip("/")))
                if self.source_type == "webdav"
                else os.path.abspath(os.path.expanduser(self.scan_path))
                if self.scan_path
                else ""
            ),
            "include_folders": self.include_folders,
            "exclude": sorted(set(keyword.lower() for keyword in self.exclude_keywords)),
        }
        if self.source_type == "webdav":
            payload["username"] = self.webdav_username
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return "dir:%s:%s" % (self.source_type, hashlib.sha1(raw.encode("utf-8")).hexdigest())

    def _ensure_runtime(self):
        if self._runtime_source is not None:
            return
        if self.source_type == "webdav":
            self._runtime_source = WebDAVFileSource(
                base_url=self.webdav_url,
                root_path=self.scan_path,
                username=self.webdav_username,
                password=self.webdav_password,
                timeout=self.webdav_timeout,
                max_workers=self.max_workers,
                batch_size=self.batch_size,
                exclude_keywords=self.exclude_keywords,
                include_folders=self.include_folders,
            )
        else:
            ignore_paths: List[str] = [self.index_path]
            ignore_paths.extend([self.index_path + "-wal", self.index_path + "-shm"])
            report_file = self._report_file_path()
            if report_file:
                report_abs = os.path.abspath(os.path.expanduser(report_file))
                ignore_paths.append(report_abs)
                if self.scan_path:
                    abs_root = os.path.abspath(os.path.expanduser(self.scan_path))
                    parent = os.path.dirname(report_abs)
                    while parent != abs_root and parent.startswith(abs_root + os.sep):
                        if os.path.exists(parent):
                            break
                        ignore_paths.append(parent)
                        parent = os.path.dirname(parent)
            ignore_prefixes: List[str] = []
            if self.scan_path:
                abs_root = os.path.abspath(os.path.expanduser(self.scan_path))
                abs_data = os.path.abspath(self.data_dir)
                if abs_data != abs_root and abs_data.startswith(abs_root + os.sep):
                    ignore_prefixes.append(abs_data)
                abs_index_dir = os.path.abspath(os.path.dirname(self.index_path))
                if (
                    abs_index_dir != abs_root
                    and abs_index_dir.startswith(abs_root + os.sep)
                    and not any(
                        abs_index_dir == prefix or abs_index_dir.startswith(prefix + os.sep)
                        for prefix in ignore_prefixes
                    )
                ):
                    ignore_prefixes.append(abs_index_dir)
            self._runtime_source = LocalFileSource(
                root=self.scan_path,
                exclude_keywords=self.exclude_keywords,
                include_folders=self.include_folders,
                ignore_paths=ignore_paths,
                ignore_prefixes=ignore_prefixes,
                max_workers=self.max_workers,
                batch_size=self.batch_size,
                watch=self.watch_enabled,
            )
        self._source_identity = self._build_source_identity()
        if not self._index.source_matches(self._source_identity):
            self._index.reset_for_new_source(self._source_identity)

    def _validate_target(self) -> Tuple[bool, Optional[str]]:
        if self.source_type == "webdav":
            if not self.webdav_url:
                return False, "未配置WebDAV地址"
            return True, None
        if self.source_type != "path":
            return False, "不支持的目录源"
        if not self.scan_path:
            return False, "路径不存在"
        return True, None

    # ------------------------------------------------------------------
    # 扫描与状态
    # ------------------------------------------------------------------
    def _entry_to_file_info(self, entry: SourceEntry) -> FileInfo:
        name = entry.path.rsplit("/", 1)[-1] if entry.path else ""
        return FileInfo(
            path=entry.path,
            name=name,
            size=int(entry.size),
            mtime=float(entry.mtime),
            is_dir=bool(entry.is_dir),
        )

    def _snapshot_from_index(self) -> DirectorySnapshot:
        snapshot = DirectorySnapshot(scan_time=datetime.now())
        for path, entry in self._index.all_entries().items():
            snapshot.files[path] = self._entry_to_file_info(entry)
        return snapshot

    def _clear_pending_state(self):
        self._pending.clear()
        self._merge_buffer.clear()
        self._pending_changes = None
        self._pending_timestamp = None

    def _pending_recheck_dirs(self) -> Set[str]:
        """返回待确认项所在的父目录，用于事件加速时逐项复核。"""
        dirs: Set[str] = set()
        paths = {key[1] for key in self._pending.keys()}
        if self.merge_enabled:
            paths |= self._merge_buffer.paths()
        for path in paths:
            if not path or "/" not in path:
                dirs.add("")
            else:
                dirs.add(path.rsplit("/", 1)[0])
        return dirs

    def _handle_scan_error(self, message: str, method: str) -> Tuple[bool, str, Optional[str]]:
        self._source_error = message
        self._had_error = True
        if self._baseline_ready or self._initialized:
            self._recovering = True
        self._clear_pending_state()
        self._status = "error"
        logger.warning("目录监控扫描异常: %s", message)
        return False, method, None

    def _execute_scan(
        self,
        force_full: bool,
        baseline: bool,
        now: float,
        audit_dirs: bool = False,
    ) -> ScanResult:
        self._ensure_runtime()
        source = self._runtime_source

        def _on_progress(count: int, batches: int):
            self._scanned_count = int(count)

        if self.source_type == "webdav":
            result = source.scan(
                self._index,
                force_full=force_full,
                on_progress=_on_progress,
            )
            if result.method == "webdav-propfind":
                self._last_full_verify = now
            return result

        if not baseline and not force_full:
            watch_active = bool(getattr(source, "watch_active", False))
            if watch_active and not audit_dirs:
                hint_dirs = set(source.consume_watch_dirs())
                hint_dirs.update(self._pending_recheck_dirs())
                return source.scan(
                    self._index,
                    force_full=False,
                    hint_dirs=hint_dirs,
                    detect_modified=self.detect_modified,
                    on_progress=_on_progress,
                )

        if not baseline and not force_full and self.detect_modified:
            force_full = True

        result = source.scan(
            self._index,
            force_full=force_full,
            target_dirs=None,
            detect_modified=self.detect_modified,
            audit_dirs=bool(audit_dirs and not force_full),
            on_progress=_on_progress,
        )
        if not result.is_delta:
            self._last_full_verify = now
        return result

    def _local_root_identity(self) -> Optional[str]:
        if self.source_type != "path" or not self.scan_path:
            return None
        try:
            st = os.stat(os.path.abspath(os.path.expanduser(self.scan_path)))
        except OSError:
            return None
        return "%d:%d" % (int(st.st_dev), int(st.st_ino))

    def _is_empty_local_result(self, result: ScanResult) -> bool:
        if result.entries or result.removed_paths:
            return False
        return not any(result.dirs.keys())

    def _run_baseline(self, now: float) -> Tuple[bool, str, Optional[str]]:
        recovering = bool(
            self._recovering or (self._had_error and self._baseline_ready)
        )
        self._status = "recovering" if recovering else "initializing"
        force_full = recovering
        try:
            result = self._execute_scan(force_full=force_full, baseline=True, now=now)
        except SourceNotFound as exc:
            return self._handle_scan_error(str(exc) or "路径不存在", "路径不存在")
        except SourceError as exc:
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return self._handle_scan_error(str(exc), method)
        except Exception as exc:
            logger.exception("目录监控初始化失败")
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return self._handle_scan_error(str(exc), method)

        if not result.complete:
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return self._handle_scan_error(result.error or "扫描不完整", method)

        root_identity = self._local_root_identity()
        self._clear_pending_state()
        if result.is_delta:
            self._apply_silent_result(result)
        else:
            extra_meta = (
                {"local_root_identity": root_identity} if root_identity else None
            )
            self._index.replace_all(
                result.entries, result.dirs, extra_meta=extra_meta
            )
            self._update_sync_token(result, pending_exists=False)
        self._snapshot_cache = None

        self._scanned_count = self._index.entry_count()
        self._initialized = True
        self._baseline_ready = True
        self._recovering = False
        self._had_error = False
        self._source_error = None
        self._last_full_verify = now
        self._audit_interval = self.full_verify_interval
        if root_identity:
            self._root_identity = root_identity
        self._status = "recovering" if recovering else "running"

        source = self._runtime_source
        if hasattr(source, "clear_watch_events"):
            source.clear_watch_events()

        return False, ("恢复中" if recovering else "初始化中"), None

    def _apply_silent_result(self, result: ScanResult):
        if result.entries:
            self._index.upsert_entries(result.entries.values())
        if result.removed_paths:
            self._index.delete_entries_under(result.removed_paths)
            self._index.delete_dirs_under(result.removed_paths)
        if result.dirs:
            self._index.upsert_dirs(result.dirs)
        self._update_sync_token(result, pending_exists=False)

    def _update_sync_token(self, result: ScanResult, pending_exists: bool):
        if self.source_type != "webdav":
            return
        if result.token_invalid:
            self._index.meta_delete("webdav_sync_token")
            return
        if result.sync_token:
            if result.is_delta and pending_exists:
                return
            self._index.meta_set("webdav_sync_token", result.sync_token)

    # ------------------------------------------------------------------
    # 差异与确认
    # ------------------------------------------------------------------
    def _make_change(
        self,
        change_type: str,
        entry: SourceEntry,
    ) -> Tuple[FileChange, Tuple[Any, ...]]:
        info = self._entry_to_file_info(entry)
        action = self._suggest_action(info.name, change_type)
        change = FileChange(change_type=change_type, file_info=info, suggested_action=action)
        signature = (
            change_type,
            info.path,
            bool(entry.is_dir),
            int(entry.size or 0),
            entry.mtime_key(),
            entry.etag if entry.etag else None,
        )
        return change, signature

    def _removed_change(
        self, old: SourceEntry
    ) -> Tuple[FileChange, Tuple[Any, ...]]:
        info = self._entry_to_file_info(old)
        action = self._suggest_action(info.name, "removed")
        change = FileChange(change_type="removed", file_info=info, suggested_action=action)
        signature = (
            "removed",
            info.path,
            bool(old.is_dir),
            int(old.size or 0),
            old.mtime_key(),
            old.etag if old.etag else None,
        )
        return change, signature

    @staticmethod
    def _state_to_entry(rel: str, state: StatInfo) -> SourceEntry:
        return SourceEntry(
            path=rel,
            size=0 if state.is_dir else int(state.size or 0),
            mtime=float(state.mtime or 0.0),
            mtime_ns=state.mtime_ns,
            is_dir=bool(state.is_dir),
            etag=state.etag,
            parent=_parent_of(rel),
        )

    def _compute_full_changes(
        self, current_entries: Dict[str, SourceEntry]
    ) -> List[Tuple[FileChange, Tuple[Any, ...]]]:
        old_entries = self._index.all_entries()
        changes: List[Tuple[FileChange, Tuple[Any, ...]]] = []
        for path, entry in current_entries.items():
            old = old_entries.get(path)
            if old is None:
                changes.append(self._make_change("added", entry))
                continue
            if old.is_dir != entry.is_dir:
                changes.append(self._removed_change(old))
                changes.append(self._make_change("added", entry))
                continue
            if not old.same_state(entry):
                changes.append(self._make_change("modified", entry))
        for path, old in old_entries.items():
            if path not in current_entries:
                changes.append(self._removed_change(old))
        return changes

    def _compute_delta_changes(
        self, result: ScanResult
    ) -> List[Tuple[FileChange, Tuple[Any, ...]]]:
        changes: List[Tuple[FileChange, Tuple[Any, ...]]] = []
        changed_paths: Set[str] = set(result.entries.keys())
        for path, entry in result.entries.items():
            old = self._index.get_entry(path)
            if old is None:
                changes.append(self._make_change("added", entry))
                continue
            if old.is_dir != entry.is_dir:
                changes.append(self._removed_change(old))
                changes.append(self._make_change("added", entry))
                continue
            if not old.same_state(entry):
                changes.append(self._make_change("modified", entry))

        for path in result.dirs.keys():
            if path in result.entries or path in result.removed_paths:
                continue
            old = self._index.get_entry(path)
            if old is not None and not old.is_dir:
                changes.append(self._removed_change(old))

        seen_removed: Set[str] = set()
        for prefix in result.removed_paths:
            for old in self._index.find_entries_under(prefix):
                if old.path in seen_removed or old.path in changed_paths:
                    continue
                seen_removed.add(old.path)
                changes.append(self._removed_change(old))
        return changes

    def _change_is_reportable(self, change_type: str) -> bool:
        if change_type == "added":
            return self.detect_added
        if change_type == "removed":
            return self.detect_removed
        if change_type == "modified":
            return self.detect_modified
        return False

    def _apply_changes_to_index(
        self,
        changes: Iterable[FileChange],
        result_entries: Dict[str, SourceEntry],
    ):
        upserts: Dict[str, SourceEntry] = {}
        dir_upserts: Dict[str, DirRecord] = {}
        delete_paths: List[str] = []
        delete_dir_prefixes: List[str] = []
        for change in changes:
            path = change.file_info.path
            if change.change_type in ("added", "modified"):
                entry = result_entries.get(path)
                if entry is None:
                    entry = self._index.get_entry(path)
                if entry is not None:
                    upserts[path] = entry
                    if entry.is_dir:
                        mtime_ns = (
                            entry.mtime_ns
                            if entry.mtime_ns is not None
                            else int(float(entry.mtime or 0.0) * 1_000_000_000)
                        )
                        dir_upserts[path] = DirRecord(
                            path, int(mtime_ns), 0, _parent_of(path)
                        )
            elif change.change_type == "removed":
                delete_paths.append(path)
                delete_dir_prefixes.append(path)
        if delete_dir_prefixes:
            self._index.delete_dirs_under(delete_dir_prefixes)
        if upserts:
            self._index.upsert_entries(upserts.values())
        if dir_upserts:
            self._index.upsert_dirs(dir_upserts)
        if delete_paths:
            existing_after_delete = [
                path for path in delete_paths if path not in upserts
            ]
            if existing_after_delete:
                self._index.delete_entries(existing_after_delete)
        return bool(upserts or delete_paths)

    def _delete_removed_dirs(
        self,
        result: ScanResult,
        pending_paths: Set[str],
    ):
        candidates: Set[str] = set(result.removed_paths)
        for removed in getattr(result, "removed_dirs", []) or []:
            candidates.add(removed)
        for prefix in candidates:
            if not prefix:
                continue
            if not _path_has_pending(prefix, pending_paths):
                self._index.delete_dirs_under([prefix])

    def _commit_dirs(
        self,
        result: ScanResult,
        pending_paths: Set[str],
    ):
        if not result.dirs:
            return
        if result.is_delta:
            to_upsert = {
                path: record
                for path, record in result.dirs.items()
                if not _path_has_pending(path, pending_paths)
            }
            if to_upsert:
                self._index.upsert_dirs(to_upsert)
            return

        old_dirs = self._index.all_dirs()
        desired = {
            path: record
            for path, record in result.dirs.items()
            if not _path_has_pending(path, pending_paths)
        }
        for path, record in old_dirs.items():
            if path not in desired and _path_has_pending(path, pending_paths):
                desired[path] = record
        self._index.replace_dirs(desired)

    def _refresh_pending_metadata(self):
        changes = [item.change for item in self._pending.values()]
        if self.merge_enabled:
            changes.extend(item.change for item in self._merge_buffer.items())
        self._pending_changes = changes if changes else None
        stamps = [item.first_seen for item in self._pending.values()]
        if self.merge_enabled:
            stamps.extend(item.stable_at for item in self._merge_buffer.items())
        self._pending_timestamp = min(stamps) if stamps else None

    def _refresh_status(self):
        self._status = "rechecking" if self._has_outstanding() else "running"

    @staticmethod
    def _sort_changes(changes: List[FileChange]) -> List[FileChange]:
        type_order = {"added": 0, "removed": 1, "modified": 2}
        changes.sort(
            key=lambda change: (
                type_order.get(change.change_type, 9),
                change.file_info.path,
            )
        )
        return changes

    def _waiting_method(self) -> str:
        if self.merge_enabled and self._merge_buffer:
            return "等待合并"
        return "等待二次确认"

    def _ingest_changes(
        self,
        all_changes: List[Tuple[FileChange, Tuple[Any, ...]]],
        entries_map: Dict[str, SourceEntry],
        now: float,
        observed_paths: Optional[Set[str]] = None,
        confirmed_at: Optional[float] = None,
    ) -> Tuple[List[FileChange], bool]:
        confirmation_time = now if confirmed_at is None else float(confirmed_at)
        reportable = [
            pair for pair in all_changes if self._change_is_reportable(pair[0].change_type)
        ]
        silent_changes = [
            change
            for change, _signature in all_changes
            if not self._change_is_reportable(change.change_type)
        ]

        current_map: Dict[Tuple[str, str], Tuple[FileChange, Tuple[Any, ...]]] = {}
        for change, signature in reportable:
            current_map[(change.change_type, change.file_info.path)] = (change, signature)

        def _in_scope(path: str) -> bool:
            return observed_paths is None or path in observed_paths

        for key in list(self._pending.keys()):
            if _in_scope(key[1]) and key not in current_map:
                del self._pending[key]
        if self.merge_enabled and self._merge_buffer:
            for key in list(self._merge_buffer.keys()):
                if _in_scope(key[1]) and key not in current_map:
                    self._merge_buffer.discard(key)

        confirmed: List[FileChange] = []
        confirmed_entries: Dict[str, SourceEntry] = {}
        effective = self.effective_sample_interval

        for key, (change, signature) in current_map.items():
            path = change.file_info.path
            entry = entries_map.get(path)
            if self.merge_enabled and self._merge_buffer.contains(key):
                existing = self._merge_buffer.get(key)
                if existing is not None and existing.signature == signature:
                    existing.change = change
                    if entry is not None:
                        existing.entry = entry
                    continue
                self._merge_buffer.discard(key)

            item = self._pending.get(key)
            if item is not None and item.signature == signature:
                item.last_seen = now
                item.change = change
                if entry is not None:
                    item.entry = entry
                if self.recheck_delay <= 0:
                    confirm_now = True
                else:
                    confirm_deadline = item.first_seen + self.recheck_delay
                    confirm_now = now >= confirm_deadline - 1e-9
                    if not confirm_now and (
                        item.next_sample_at is None
                        or now >= item.next_sample_at - 1e-9
                    ):
                        next_at = (
                            now + effective
                            if effective > 0
                            else confirm_deadline
                        )
                        item.next_sample_at = min(next_at, confirm_deadline)
                if confirm_now:
                    del self._pending[key]
                    if self.merge_enabled:
                        self._merge_buffer.add(
                            key,
                            item.change,
                            item.signature,
                            item.entry,
                            now,
                            confirmed_at=confirmation_time,
                        )
                    else:
                        confirmed.append(item.change)
                        if item.entry is not None:
                            confirmed_entries[path] = item.entry
                continue

            if item is not None:
                self._pending.pop(key, None)
            if self.recheck_delay <= 0:
                if self.merge_enabled:
                    self._merge_buffer.add(
                        key,
                        change,
                        signature,
                        entry,
                        now,
                        confirmed_at=confirmation_time,
                    )
                else:
                    confirmed.append(change)
                    if entry is not None:
                        confirmed_entries[path] = entry
                continue

            next_sample_at = (
                now + effective if effective > 0 else now + self.recheck_delay
            )
            next_sample_at = min(next_sample_at, now + self.recheck_delay)
            self._pending[key] = _PendingItem(
                change=change,
                signature=signature,
                first_seen=now,
                last_seen=now,
                entry=entry,
                next_sample_at=next_sample_at,
            )

        index_changed = False
        if silent_changes:
            index_changed = (
                self._apply_changes_to_index(silent_changes, entries_map) or index_changed
            )
        if confirmed and not self.merge_enabled:
            index_changed = (
                self._apply_changes_to_index(confirmed, confirmed_entries) or index_changed
            )
        return confirmed, index_changed

    def _maybe_flush_merge(self, now: float) -> Optional[str]:
        if not self.merge_enabled or not self._merge_buffer:
            return None
        if not self._merge_buffer.is_due(now, has_pending=bool(self._pending)):
            return None
        items = self._merge_buffer.items()
        if not items:
            self._merge_buffer.clear()
            return None
        changes = [item.change for item in items]
        entries = {
            item.change.file_info.path: item.entry
            for item in items
            if item.entry is not None
        }
        self._merge_buffer.clear()
        self._merge_buffer.mark_flushed(now)
        self._apply_changes_to_index(changes, entries)
        self._snapshot_cache = None
        self._sort_changes(changes)
        confirmed_at = max(item.confirmation_time for item in items)
        report = self._generate_report(changes, confirmed_at=confirmed_at)
        self._refresh_pending_metadata()
        self._refresh_status()
        return report

    def _process_scan_result(
        self,
        result: ScanResult,
        now: float,
        completed_at: Optional[float] = None,
    ) -> Tuple[bool, str, Optional[str]]:
        resolution_time = now if completed_at is None else float(completed_at)
        if result.is_delta:
            all_changes = self._compute_delta_changes(result)
            observed_paths = self._delta_observed_paths(result)
        else:
            all_changes = self._compute_full_changes(result.entries)
            observed_paths = None

        confirmed, index_changed = self._ingest_changes(
            all_changes,
            result.entries,
            now,
            observed_paths=observed_paths,
            confirmed_at=resolution_time,
        )
        self._refresh_pending_metadata()

        report: Optional[str] = None
        if self.merge_enabled:
            revalidated, extra_changed = self._revalidate_merge_buffer(
                observed_paths, now, completed_at=completed_at
            )
            index_changed = index_changed or extra_changed
            if revalidated:
                report = self._maybe_flush_merge(now)
        elif confirmed:
            self._sort_changes(confirmed)
            report = self._generate_report(confirmed, confirmed_at=resolution_time)

        pending_paths = self._pending_paths()
        self._delete_removed_dirs(result, pending_paths)
        self._commit_dirs(result, pending_paths)
        self._update_sync_token(result, pending_exists=self._has_outstanding())

        if index_changed or report is not None:
            self._snapshot_cache = None
        self._scanned_count = self._index.entry_count()
        self._refresh_status()

        if report is not None:
            return True, "目录变化检测", report
        if self._has_outstanding():
            return False, self._waiting_method(), None
        return False, "未完成", None

    def _delta_observed_paths(self, result: ScanResult) -> Set[str]:
        """计算 delta 扫描真正复核过的路径，避免误删未涉及的待确认状态。"""
        observed: Set[str] = set(result.entries.keys())
        observed.update(result.dirs.keys())
        observed.update(result.removed_paths)
        removed_prefixes = list(result.removed_paths)
        observed_dirs = set(getattr(result, "observed_dirs", ()) or ())
        candidates = {key[1] for key in self._pending.keys()}
        if self.merge_enabled:
            candidates |= self._merge_buffer.paths()
        for path in candidates:
            if path in observed:
                continue
            if _parent_of(path) in observed_dirs:
                observed.add(path)
                continue
            for prefix in removed_prefixes:
                if not prefix or path == prefix or path.startswith(prefix + "/"):
                    observed.add(path)
                    break
        return observed

    def _revalidate_merge_buffer(
        self,
        observed_paths: Optional[Set[str]],
        now: float,
        completed_at: Optional[float] = None,
    ) -> Tuple[bool, bool]:
        """合并到期恰逢常规扫描时，先复核本轮未覆盖的待合并路径。"""
        if not self.merge_enabled or not self._merge_buffer:
            return True, False
        if not self._merge_buffer.is_due(now, has_pending=bool(self._pending)):
            return True, False
        if observed_paths is None:
            return True, False
        missing = self._merge_buffer.paths() - observed_paths
        if not missing:
            return True, False
        try:
            states = self._sample_states(missing)
        except Exception as exc:
            logger.warning("合并到期复核路径采样失败，暂缓发送: %s", exc)
            return False, False
        revalidated_at = time.time() if completed_at is not None else None
        _, index_changed = self._ingest_sampled_states(
            states, now, completed_at=revalidated_at
        )
        self._refresh_pending_metadata()
        return True, index_changed

    # ------------------------------------------------------------------
    # 定向采样与合并刷新
    # ------------------------------------------------------------------
    def next_due_time(self) -> Optional[float]:
        """返回下一次定向采样或合并刷新的时间戳（epoch 秒）。"""
        if not self._initialized or not self._baseline_ready or self._recovering:
            return None
        deadlines: List[float] = []
        for item in self._pending.values():
            if item.next_sample_at is not None:
                deadlines.append(item.next_sample_at)
            elif self.recheck_delay > 0:
                deadlines.append(item.first_seen + self.recheck_delay)
        if self.merge_enabled:
            ready = self._merge_buffer.ready_at(has_pending=bool(self._pending))
            if ready is not None:
                deadlines.append(ready)
        return min(deadlines) if deadlines else None

    def _sample_states(self, paths: Iterable[str]) -> Dict[str, StatInfo]:
        self._ensure_runtime()
        source = self._runtime_source
        ordered = sorted({path for path in paths if path is not None})
        if self.source_type == "webdav":
            return source.stat_many(ordered)
        return source.stat_entries(ordered)

    def _ingest_sampled_states(
        self,
        states: Dict[str, StatInfo],
        now: float,
        completed_at: Optional[float] = None,
    ) -> Tuple[List[FileChange], bool]:
        entries: Dict[str, SourceEntry] = {}
        removed_paths: Set[str] = set()
        for rel, state in states.items():
            if state.exists:
                entries[rel] = self._state_to_entry(rel, state)
            else:
                removed_paths.add(rel)

        result = ScanResult(
            entries=entries,
            removed_paths=removed_paths,
            is_delta=True,
            complete=True,
            method="sample",
        )
        all_changes = self._compute_delta_changes(result)
        return self._ingest_changes(
            all_changes,
            entries,
            now,
            observed_paths=set(states.keys()),
            confirmed_at=completed_at,
        )

    def _process_sampled_states(
        self,
        states: Dict[str, StatInfo],
        now: float,
        completed_at: Optional[float] = None,
    ) -> Tuple[bool, str, Optional[str]]:
        resolution_time = now if completed_at is None else float(completed_at)
        confirmed, index_changed = self._ingest_sampled_states(
            states, now, completed_at=resolution_time
        )
        self._refresh_pending_metadata()

        report: Optional[str] = None
        if self.merge_enabled:
            report = self._maybe_flush_merge(now)
        elif confirmed:
            self._sort_changes(confirmed)
            report = self._generate_report(confirmed, confirmed_at=resolution_time)

        if index_changed or report is not None:
            self._snapshot_cache = None
            self._scanned_count = self._index.entry_count()
        self._refresh_status()

        if report is not None:
            return True, "目录变化检测", report
        if self._has_outstanding():
            return False, self._waiting_method(), None
        return False, "未完成", None

    def sample(self) -> Tuple[bool, str, Optional[str]]:
        """独立唤醒采样：仅复核待确认/待合并路径，不扫描整棵目录树。"""
        if not self._enabled:
            return False, "未启用", None

        valid, reason = self._validate_target()
        if not valid:
            self._status = "error"
            self._source_error = reason
            logger.warning("目录监控配置无效: %s", reason)
            return False, reason or "路径不存在", None

        if not self._initialized or not self._baseline_ready or self._recovering:
            return self.check()

        try:
            self._ensure_runtime()
        except Exception as exc:
            return self._handle_scan_error(str(exc), "扫描失败")

        if self.source_type == "path":
            current_identity = self._local_root_identity()
            stored_identity = self._root_identity or self._index.meta_get(
                "local_root_identity"
            )
            if (
                current_identity
                and stored_identity
                and current_identity != stored_identity
            ):
                return self._handle_scan_error(
                    "挂载目录标识变化，疑似挂载已断开", "扫描失败"
                )

        paths = self._pending_paths()
        if not paths:
            self._refresh_status()
            return False, "未完成", None

        now = time.time()
        try:
            states = self._sample_states(paths)
        except SourceNotFound as exc:
            return self._handle_scan_error(str(exc) or "路径不存在", "路径不存在")
        except SourceError as exc:
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return self._handle_scan_error(str(exc), method)
        except Exception as exc:
            logger.exception("目录监控采样失败")
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return self._handle_scan_error(str(exc), method)

        completed_at = time.time()
        self._source_error = None
        return self._process_sampled_states(states, now, completed_at=completed_at)

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    def check(self) -> Tuple[bool, str, Optional[str]]:
        """
        检查目录变化。

        Returns:
            (是否触发, 方式/状态描述, 报告或详情)
        """
        if not self._enabled:
            return False, "未启用", None

        valid, reason = self._validate_target()
        if not valid:
            self._status = "error"
            self._source_error = reason
            logger.warning("目录监控配置无效: %s", reason)
            return False, reason or "路径不存在", None

        try:
            self._ensure_runtime()
        except Exception as exc:
            return self._handle_scan_error(str(exc), "扫描失败")

        now = time.time()
        if not self._initialized or not self._baseline_ready or self._recovering:
            return self._run_baseline(now)

        if self.source_type == "path":
            current_identity = self._local_root_identity()
            stored_identity = self._root_identity or self._index.meta_get(
                "local_root_identity"
            )
            if (
                current_identity
                and stored_identity
                and current_identity != stored_identity
            ):
                return self._handle_scan_error(
                    "挂载目录标识变化，疑似挂载已断开", "扫描失败"
                )

        self._refresh_status()
        if self.detect_modified:
            periodic_interval = self.full_verify_interval
        else:
            periodic_interval = self._audit_interval
        periodic_due = bool(
            periodic_interval > 0
            and now - self._last_full_verify >= periodic_interval
        )
        if self.source_type == "webdav" or self.detect_modified:
            force_full = periodic_due
            audit_dirs = False
        else:
            force_full = False
            audit_dirs = periodic_due
        try:
            result = self._execute_scan(
                force_full=force_full,
                baseline=False,
                now=now,
                audit_dirs=audit_dirs,
            )
        except SourceNotFound as exc:
            return self._handle_scan_error(str(exc) or "路径不存在", "路径不存在")
        except SourceError as exc:
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return self._handle_scan_error(str(exc), method)
        except Exception as exc:
            logger.exception("目录监控扫描失败")
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return self._handle_scan_error(str(exc), method)

        if not result.complete:
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return self._handle_scan_error(result.error or "扫描不完整", method)

        completed_at = time.time()
        self._source_error = None
        outcome = self._process_scan_result(
            result, now, completed_at=completed_at
        )
        if result.method == "local-audit":
            if result.entries or result.removed_paths or result.dirs:
                self._audit_interval = self.full_verify_interval
            elif self.full_verify_interval > 0:
                cap = max(self.full_verify_interval, 3600.0)
                self._audit_interval = min(
                    max(self._audit_interval * 2, self.full_verify_interval), cap
                )
            self._last_full_verify = now
        elif (
            result.is_delta
            and not self.detect_modified
            and (result.entries or result.removed_paths or result.dirs)
        ):
            self._audit_interval = self.full_verify_interval
        return outcome

    # ------------------------------------------------------------------
    # 兼容旧内部接口
    # ------------------------------------------------------------------
    def _scan_directory(self) -> DirectorySnapshot:
        """直接执行一次完整扫描并返回快照（兼容旧调用）。"""
        snapshot = DirectorySnapshot(scan_time=datetime.now())
        try:
            self._ensure_runtime()
            result = self._runtime_source.scan(
                self._index,
                force_full=True,
                on_progress=None,
            )
            if not result.complete:
                return snapshot
            for path, entry in result.entries.items():
                snapshot.files[path] = self._entry_to_file_info(entry)
        except Exception as exc:
            logger.error("扫描目录失败: %s", exc)
        return snapshot

    def _should_exclude(self, path: str) -> bool:
        """检查路径是否应被排除。"""
        lowered = str(path).lower()
        for keyword in self.exclude_keywords:
            if keyword.lower() in lowered:
                return True
        return False

    def _detect_changes(
        self,
        old_snapshot: DirectorySnapshot,
        new_snapshot: DirectorySnapshot,
    ) -> List[FileChange]:
        """检测两个快照之间的差异（兼容旧调用）。"""
        changes: List[FileChange] = []
        old_files = old_snapshot.files
        new_files = new_snapshot.files
        if self.detect_added:
            for path, info in new_files.items():
                if path not in old_files:
                    action = self._suggest_action(info.name, "added")
                    changes.append(FileChange("added", info, action))
        if self.detect_removed:
            for path, info in old_files.items():
                if path not in new_files:
                    action = self._suggest_action(info.name, "removed")
                    changes.append(FileChange("removed", info, action))
        if self.detect_modified:
            for path, new_info in new_files.items():
                old_info = old_files.get(path)
                if old_info is None:
                    continue
                if old_info.is_dir != new_info.is_dir:
                    action = self._suggest_action(new_info.name, "modified")
                    changes.append(FileChange("modified", new_info, action))
                elif old_info.size != new_info.size or old_info.mtime != new_info.mtime:
                    action = self._suggest_action(new_info.name, "modified")
                    changes.append(FileChange("modified", new_info, action))
        return changes

    def _changes_match(
        self,
        changes1: List[FileChange],
        changes2: List[FileChange],
    ) -> bool:
        """检查两组变化是否稳定一致（类型、路径、大小与 mtime）。"""
        if len(changes1) != len(changes2):
            return False

        def _key(change: FileChange):
            info = change.file_info
            return (change.change_type, info.path, info.size, info.mtime, info.is_dir)

        return {_key(change) for change in changes1} == {
            _key(change) for change in changes2
        }

    def _suggest_action(self, filename: str, change_type: str) -> str:
        filename_lower = filename.lower()
        for action, keywords in self.action_keywords.items():
            if isinstance(keywords, list):
                for keyword in keywords:
                    if str(keyword).lower() in filename_lower:
                        return action
            elif isinstance(keywords, str):
                if keywords.lower() in filename_lower:
                    return action
        return ""

    def _format_file_info(self, change: FileChange) -> Dict[str, Any]:
        info = change.file_info
        return {
            "type": change.change_type,
            "path": info.path,
            "name": info.name,
            "size": info.size if not info.is_dir else 0,
            "size_str": info.size_str,
            "mtime": info.mtime_str,
            "is_dir": info.is_dir,
            "action": change.suggested_action,
        }

    def _format_confirmed_at(self, value: Any) -> str:
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(value, (int, float)):
            try:
                return datetime.fromtimestamp(float(value)).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
            except (OverflowError, OSError, ValueError):
                return ""
        return str(value).strip() if value else ""

    def _generate_report(
        self,
        changes: List[FileChange],
        confirmed_at: Any = None,
    ) -> str:
        """生成变化报告并保存。"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        confirmed_text = self._format_confirmed_at(confirmed_at) or timestamp
        added = [change for change in changes if change.change_type == "added"]
        removed = [change for change in changes if change.change_type == "removed"]
        modified = [change for change in changes if change.change_type == "modified"]
        unique_actions = sorted(
            set(change.suggested_action for change in changes if change.suggested_action)
        )
        self._last_report_data = {
            "timestamp": timestamp,
            "confirmed_at": confirmed_text,
            "scan_path": self.scan_path,
            "total_changes": len(changes),
            "added_count": len(added),
            "removed_count": len(removed),
            "modified_count": len(modified),
            "added_files": [self._format_file_info(change) for change in added],
            "removed_files": [self._format_file_info(change) for change in removed],
            "modified_files": [self._format_file_info(change) for change in modified],
            "all_changes": [self._format_file_info(change) for change in changes],
            "summary": "新增 %d, 删除 %d, 修改 %d"
            % (len(added), len(removed), len(modified)),
            "actions": unique_actions,
            "group_by_folder": bool(self.group_by_folder),
            "fold_volumes": bool(self.fold_volumes),
            "fold_min": int(self.fold_min),
        }

        lines = [
            "=== 目录变化报告 ===",
            "时间: %s" % timestamp,
            "路径: %s" % self.scan_path,
            "变化统计: %s" % self._last_report_data["summary"],
            "",
        ]
        type_names = {"added": "新增", "removed": "删除", "modified": "修改"}
        for change in changes:
            type_name = type_names.get(change.change_type, change.change_type)
            info = change.file_info
            line = "[%s] %s" % (type_name, info.path)
            if not info.is_dir:
                line += " (%s)" % info.size_str
            line += " - %s" % info.mtime_str
            if change.suggested_action:
                line += " [建议] %s" % change.suggested_action
            lines.append(line)
        lines.append("")
        report = "\n".join(lines)
        self._save_report(report)
        return report

    def get_report_data(self) -> Optional[Dict[str, Any]]:
        """获取最后一次报告的结构化数据。"""
        return self._last_report_data

    def _save_report(self, report: str):
        try:
            report_file = os.path.abspath(
                os.path.expanduser(self._report_file_path())
            )
            parent = os.path.dirname(report_file)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(report_file, "a", encoding="utf-8") as handle:
                handle.write(report)
                handle.write("\n\n")
            logger.info("报告已保存到: %s", report_file)
        except Exception as exc:
            logger.error("保存报告失败: %s", exc)

    def reset(self):
        """重置监控状态，下次检查将静默建立新基线。"""
        self._last_snapshot = None
        self._pending_changes = None
        self._pending_timestamp = None
        self._pending.clear()
        self._merge_buffer.reset()
        self._initialized = False
        self._baseline_ready = False
        self._recovering = False
        self._had_error = False
        self._status = "initializing"
        self._scanned_count = 0
        self._last_full_verify = 0.0
        self._audit_interval = self.full_verify_interval
        if self._runtime_source is not None and hasattr(
            self._runtime_source, "clear_watch_events"
        ):
            self._runtime_source.clear_watch_events()

    def close(self):
        """释放文件源与 SQLite 连接。"""
        if self._runtime_source is not None and hasattr(self._runtime_source, "close"):
            self._runtime_source.close()
        self._runtime_source = None
        if self._index is not None:
            self._index.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
