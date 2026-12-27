# -*- coding: utf-8 -*-
"""
文件源模块

提供本地目录（含 WebDAV 挂载）与原生只读 WebDAV 的统一扫描接口。
本地源使用 scandir、目录签名增量校验和可选的本地事件加速；
WebDAV 源使用 PROPFIND，并在服务器支持时优先使用 RFC 6578 sync-collection。
"""

import logging
import os
import stat as stat_module
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import quote, unquote, urljoin, urlparse

import requests

logger = logging.getLogger(__name__)

DAV_NS = "DAV:"


def _dav(tag: str) -> str:
    return "{%s}%s" % (DAV_NS, tag)


def parent_of(path: str) -> str:
    """返回 POSIX 相对路径的父目录，根目录使用空字符串。"""
    if not path or "/" not in path:
        return ""
    return path.rsplit("/", 1)[0]


def normalize_rel_path(path: str) -> str:
    """规范化相对路径为 POSIX 形式，根目录返回空字符串。"""
    if not path:
        return ""
    text = str(path).replace("\\", "/")
    parts = []
    for part in text.split("/"):
        if not part or part == ".":
            continue
        parts.append(part)
    return "/".join(parts)


class SourceError(Exception):
    """文件源访问异常。"""

    def __init__(self, message: str, status_code: Optional[int] = None, retryable: bool = True):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class SourceNotFound(SourceError):
    """根路径或目标路径不存在。"""


class SourceUnsupported(SourceError):
    """服务器不支持请求的扩展能力。"""


class _SyncUnsupported(SourceUnsupported):
    pass


class _SyncTokenInvalid(SourceError):
    pass


class SourceEntry:
    """统一文件项模型。"""

    __slots__ = ("path", "size", "mtime", "mtime_ns", "is_dir", "etag", "parent")

    def __init__(
        self,
        path: str,
        size: int,
        mtime: float,
        mtime_ns: Optional[int] = None,
        is_dir: bool = False,
        etag: Optional[str] = None,
        parent: str = "",
    ):
        self.path = path
        self.size = size
        self.mtime = mtime
        self.mtime_ns = mtime_ns
        self.is_dir = is_dir
        self.etag = etag
        self.parent = parent if parent else parent_of(path)

    def mtime_key(self) -> Any:
        return self.mtime_ns if self.mtime_ns is not None else self.mtime

    def same_state(self, other: "SourceEntry") -> bool:
        if (
            self.is_dir != other.is_dir
            or self.size != other.size
            or self.mtime_key() != other.mtime_key()
        ):
            return False
        if self.etag and other.etag and self.etag != other.etag:
            return False
        return True

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, SourceEntry):
            return NotImplemented
        return (
            self.path == other.path
            and self.size == other.size
            and self.mtime == other.mtime
            and self.mtime_ns == other.mtime_ns
            and self.is_dir == other.is_dir
            and self.etag == other.etag
            and self.parent == other.parent
        )

    def __repr__(self) -> str:
        return (
            "SourceEntry(path=%r, size=%r, mtime=%r, mtime_ns=%r, "
            "is_dir=%r, etag=%r, parent=%r)"
            % (
                self.path,
                self.size,
                self.mtime,
                self.mtime_ns,
                self.is_dir,
                self.etag,
                self.parent,
            )
        )


@dataclass
class DirRecord:
    """目录签名记录。"""

    path: str
    mtime_ns: int
    ctime_ns: int
    parent: str = ""

    def __post_init__(self):
        if not self.parent and self.path:
            self.parent = parent_of(self.path)


@dataclass
class StatInfo:
    """单文件状态。"""

    exists: bool = False
    is_dir: bool = False
    size: int = 0
    mtime: float = 0.0
    mtime_ns: Optional[int] = None
    etag: Optional[str] = None

    def signature(self) -> Tuple[Any, ...]:
        return (
            self.exists,
            self.is_dir,
            self.size,
            self.mtime_ns if self.mtime_ns is not None else self.mtime,
            self.etag,
        )


@dataclass
class ScanResult:
    """扫描结果。is_delta 为 True 时 entries/removed_paths 仅包含变化项。"""

    entries: Dict[str, SourceEntry] = field(default_factory=dict)
    dirs: Dict[str, DirRecord] = field(default_factory=dict)
    removed_paths: Set[str] = field(default_factory=set)
    is_delta: bool = False
    complete: bool = True
    error: Optional[str] = None
    method: str = ""
    scanned_count: int = 0
    requests: int = 0
    batches: int = 0
    elapsed: float = 0.0
    sync_token: Optional[str] = None
    token_invalid: bool = False
    observed_dirs: Set[str] = field(default_factory=set)


def _normalize_keywords(keywords: Any) -> List[str]:
    if not keywords:
        return []
    if isinstance(keywords, str):
        keywords = [keywords]
    result = []
    for keyword in keywords:
        if keyword is None:
            continue
        text = str(keyword).strip()
        if text:
            result.append(text.lower())
    return result


def _is_excluded(rel_path: str, keywords: List[str]) -> bool:
    if not keywords:
        return False
    lowered = rel_path.lower()
    for keyword in keywords:
        if keyword in lowered:
            return True
    return False


def _stat_to_source_entry(rel_path: str, st: os.stat_result, is_dir: bool, parent: str) -> SourceEntry:
    return SourceEntry(
        path=rel_path,
        size=0 if is_dir else int(st.st_size),
        mtime=float(st.st_mtime),
        mtime_ns=int(st.st_mtime_ns),
        is_dir=is_dir,
        etag=None,
        parent=parent,
    )


class _LocalWatchAccelerator:
    """可选的 watchdog 本地事件加速器。不可用时静默降级。"""

    def __init__(self, root: str):
        self.root = os.path.abspath(os.path.expanduser(root))
        self._real_root = os.path.realpath(self.root)
        self.available = False
        self._observer = None
        self._lock = threading.Lock()
        self._dirs: Set[str] = set()
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except Exception:
            return

        accelerator = self

        class _Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                try:
                    event_type = getattr(event, "event_type", "")
                    if event_type in ("opened", "closed_no_write"):
                        return
                    paths = [getattr(event, "src_path", None), getattr(event, "dest_path", None)]
                    for raw_path in paths:
                        if not raw_path:
                            continue
                        rel = accelerator._to_rel_dir(raw_path, getattr(event, "is_directory", False))
                        if rel is not None:
                            with accelerator._lock:
                                accelerator._dirs.add(rel)
                except Exception:
                    logger.debug("本地事件处理失败", exc_info=True)

        candidates = [Observer]
        if sys.platform == "darwin":
            try:
                from watchdog.observers.polling import PollingObserver

                candidates.append(PollingObserver)
            except Exception:
                pass
        for observer_cls in candidates:
            observer = None
            try:
                observer = observer_cls()
                observer.daemon = True
                observer.schedule(_Handler(), self._real_root, recursive=True)
                observer.start()
                self._observer = observer
                self.available = True
                return
            except Exception:
                if observer is not None:
                    try:
                        observer.stop()
                        observer.join(timeout=0.5)
                    except Exception:
                        pass
        self._observer = None
        self.available = False

    def _to_rel_dir(self, raw_path: str, is_directory: bool) -> Optional[str]:
        try:
            abs_path = os.path.abspath(raw_path)
            rel = None
            for base in (self._real_root, self.root):
                if abs_path == base or abs_path.startswith(base + os.sep):
                    rel = os.path.relpath(abs_path, base)
                    break
            if rel is None:
                resolved = os.path.realpath(abs_path)
                for base in (self._real_root, self.root):
                    if resolved == base or resolved.startswith(base + os.sep):
                        rel = os.path.relpath(resolved, base)
                        break
            if rel is None:
                return None
            if rel == ".":
                return ""
            rel = normalize_rel_path(rel)
            return parent_of(rel)
        except Exception:
            return None

    @property
    def alive(self) -> bool:
        return bool(self.available and self._observer is not None and self._observer.is_alive())

    def drain_dirs(self) -> Set[str]:
        with self._lock:
            result = set(self._dirs)
            self._dirs.clear()
            return result

    def clear(self):
        with self._lock:
            self._dirs.clear()

    def stop(self):
        observer = self._observer
        self._observer = None
        self.available = False
        if observer is not None:
            try:
                observer.stop()
                observer.join(timeout=1.0)
            except Exception:
                pass


@dataclass
class _LocalDirScan:
    rel: str
    dir_record: Optional[DirRecord]
    entries: Dict[str, SourceEntry]
    child_dirs: List[str]
    errors: List[str]
    child_dir_stats: Dict[str, os.stat_result] = field(default_factory=dict)


class LocalFileSource:
    """本地目录源，支持 WebDAV 挂载路径。"""

    def __init__(
        self,
        root: str,
        exclude_keywords: Any = None,
        include_folders: bool = False,
        ignore_paths: Optional[Iterable[str]] = None,
        ignore_prefixes: Optional[Iterable[str]] = None,
        max_workers: int = 8,
        batch_size: int = 16,
        watch: bool = True,
    ):
        self.root = os.path.abspath(os.path.expanduser(root)) if root else ""
        self.exclude_keywords = _normalize_keywords(exclude_keywords)
        self.include_folders = bool(include_folders)
        self.max_workers = max(1, min(32, int(max_workers or 8)))
        self.batch_size = max(1, int(batch_size or self.max_workers * 2))
        self.ignore_paths = {
            os.path.abspath(os.path.expanduser(path)) for path in (ignore_paths or []) if path
        }
        self.ignore_prefixes = {
            os.path.abspath(os.path.expanduser(path)) for path in (ignore_prefixes or []) if path
        }
        root_prefix = self.root + os.sep if self.root else ""
        self._ignore_rel_paths: Set[str] = {
            path[len(root_prefix) :].replace(os.sep, "/")
            for path in self.ignore_paths
            if root_prefix and path.startswith(root_prefix)
        }
        self._ignore_rel_prefixes: Tuple[str, ...] = tuple(
            sorted(
                {
                    path[len(root_prefix) :].replace(os.sep, "/")
                    for path in self.ignore_prefixes
                    if root_prefix and path.startswith(root_prefix)
                },
                key=len,
                reverse=True,
            )
        )
        outside_paths = {
            path
            for path in self.ignore_paths
            if not (root_prefix and path.startswith(root_prefix))
        }
        outside_prefixes = {
            path
            for path in self.ignore_prefixes
            if not (root_prefix and path.startswith(root_prefix))
        }
        outside_applies = any(
            self.root == path or self.root.startswith(path + os.sep)
            for path in (outside_paths | outside_prefixes)
        )
        self._has_abs_filters = bool(
            self.exclude_keywords or outside_applies
        )
        self._ignore_rel_parents: Set[str] = {
            parent_of(path) for path in self._ignore_rel_paths
        }
        for prefix in self._ignore_rel_prefixes:
            self._ignore_rel_parents.add(parent_of(prefix))
            self._ignore_rel_parents.add(prefix)
        self._has_rel_filters = bool(
            self._ignore_rel_paths or self._ignore_rel_prefixes
        )
        self._executor: Optional[ThreadPoolExecutor] = None
        self._executor_lock = threading.Lock()
        self._watcher: Optional[_LocalWatchAccelerator] = None
        if watch and self.root and os.path.isdir(self.root):
            self._watcher = _LocalWatchAccelerator(self.root)
            if not self._watcher.available:
                self._watcher = None

    def source_identity(self) -> str:
        return "path:%s" % self.root

    @property
    def watch_active(self) -> bool:
        return bool(self._watcher is not None and self._watcher.alive)

    def consume_watch_dirs(self) -> Set[str]:
        if self._watcher is None or not self._watcher.alive:
            return set()
        return self._watcher.drain_dirs()

    def clear_watch_events(self):
        if self._watcher is not None:
            self._watcher.clear()

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._executor_lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self.max_workers, thread_name_prefix="tasknya-scan"
                )
            return self._executor

    def close(self):
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None
        with self._executor_lock:
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=False)

    def _abs_path(self, rel_path: str) -> str:
        if not rel_path:
            return self.root
        return os.path.join(self.root, *rel_path.split("/"))

    def _is_ignored(self, rel_path: str, abs_path: str) -> bool:
        if _is_excluded(rel_path, self.exclude_keywords):
            return True
        if abs_path in self.ignore_paths:
            return True
        for prefix in self.ignore_prefixes:
            if abs_path == prefix or abs_path.startswith(prefix + os.sep):
                return True
        return False

    def _scan_local_dir(
        self, rel: str, dir_stat: Optional[os.stat_result] = None
    ) -> _LocalDirScan:
        abs_dir = self._abs_path(rel)
        errors: List[str] = []
        entries: Dict[str, SourceEntry] = {}
        child_dirs: List[str] = []
        child_dir_stats: Dict[str, os.stat_result] = {}
        if dir_stat is None:
            try:
                dir_stat = os.stat(abs_dir)
            except OSError as exc:
                return _LocalDirScan(rel, None, {}, [], ["%s: %s" % (rel or ".", exc)])
        dir_record = DirRecord(
            path=rel,
            mtime_ns=int(dir_stat.st_mtime_ns),
            ctime_ns=int(dir_stat.st_ctime_ns),
            parent=parent_of(rel),
        )
        has_abs_filters = self._has_abs_filters
        rel_ignores = self._ignore_rel_paths
        rel_prefixes = self._ignore_rel_prefixes
        rel_filters_here = self._has_rel_filters and rel in self._ignore_rel_parents
        include_folders = self.include_folders
        is_ignored = self._is_ignored
        source_entry = SourceEntry
        is_dir_mode = stat_module.S_ISDIR
        path_prefix = abs_dir if abs_dir.endswith(os.sep) else abs_dir + os.sep

        def _ignored_child(child_rel: str, child_abs: str) -> bool:
            if has_abs_filters and is_ignored(child_rel, child_abs):
                return True
            if rel_filters_here:
                if child_rel in rel_ignores:
                    return True
                for prefix in rel_prefixes:
                    if child_rel == prefix or child_rel.startswith(prefix + "/"):
                        return True
            return False

        try:
            with os.scandir(abs_dir) as it:
                for de in it:
                    name = de.name
                    child_rel = "%s/%s" % (rel, name) if rel else name
                    child_abs = path_prefix + name
                    if (has_abs_filters or rel_filters_here) and _ignored_child(
                        child_rel, child_abs
                    ):
                        continue
                    try:
                        st = de.stat(follow_symlinks=True)
                        is_dir = is_dir_mode(st.st_mode)
                        if is_dir and de.is_symlink():
                            is_dir = False
                        if is_dir:
                            child_dirs.append(child_rel)
                            child_dir_stats[child_rel] = st
                            if include_folders:
                                entries[child_rel] = source_entry(
                                    child_rel,
                                    0,
                                    st.st_mtime,
                                    st.st_mtime_ns,
                                    True,
                                    None,
                                    rel,
                                )
                        else:
                            entries[child_rel] = source_entry(
                                child_rel,
                                st.st_size,
                                st.st_mtime,
                                st.st_mtime_ns,
                                False,
                                None,
                                rel,
                            )
                    except OSError as exc:
                        errors.append("%s: %s" % (child_rel, exc))
        except OSError as exc:
            errors.append("%s: %s" % (rel or ".", exc))

        return _LocalDirScan(
            rel, dir_record, entries, child_dirs, errors, child_dir_stats
        )

    def _scan_full(
        self,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> ScanResult:
        start = time.time()
        if not self.root:
            raise SourceNotFound("目录不存在: %s" % self.root)
        try:
            root_stat = os.stat(self.root)
        except OSError as exc:
            raise SourceNotFound("目录不存在: %s" % self.root) from exc
        if not stat_module.S_ISDIR(root_stat.st_mode):
            raise SourceNotFound("目录不存在: %s" % self.root)

        entries: Dict[str, SourceEntry] = {}
        dirs: Dict[str, DirRecord] = {
            "": DirRecord("", int(root_stat.st_mtime_ns), int(root_stat.st_ctime_ns), "")
        }
        errors: List[str] = []
        queue: List[str] = [""]
        batches = 0
        pre_stats: Dict[str, os.stat_result] = {"": root_stat}
        if self.max_workers <= 1:
            cursor = 0
            while cursor < len(queue):
                rel = queue[cursor]
                cursor += 1
                result = self._scan_local_dir(rel, pre_stats.pop(rel, None))
                if result.errors:
                    errors.extend(result.errors)
                if result.dir_record is not None:
                    dirs[result.rel] = result.dir_record
                entries.update(result.entries)
                queue.extend(result.child_dirs)
                pre_stats.update(result.child_dir_stats)
                batches += 1
                if on_progress is not None:
                    on_progress(len(entries), batches)
        else:
            executor = self._get_executor()
            while queue:
                batch = queue[: self.batch_size]
                queue = queue[self.batch_size:]
                futures = [
                    executor.submit(self._scan_local_dir, rel, pre_stats.pop(rel, None))
                    for rel in batch
                ]
                for future in futures:
                    try:
                        result = future.result()
                    except Exception as exc:
                        errors.append(str(exc))
                        continue
                    if result.errors:
                        errors.extend(result.errors)
                    if result.dir_record is not None:
                        dirs[result.rel] = result.dir_record
                    entries.update(result.entries)
                    queue.extend(result.child_dirs)
                    pre_stats.update(result.child_dir_stats)
                batches += 1
                if on_progress is not None:
                    on_progress(len(entries), batches)

        complete = not errors
        return ScanResult(
            entries=entries,
            dirs=dirs,
            is_delta=False,
            complete=complete,
            error="; ".join(errors[:3]) if errors else None,
            method="local-full",
            scanned_count=len(entries),
            requests=len(dirs),
            batches=batches,
            elapsed=time.time() - start,
        )

    def _stat_dirs_batch(self, rels: List[str]) -> List[Tuple[str, Optional[DirRecord], Optional[str]]]:
        if not rels:
            return []

        def _stat_one(rel: str):
            abs_dir = self._abs_path(rel)
            try:
                st = os.stat(abs_dir)
                if not stat_module.S_ISDIR(st.st_mode):
                    return rel, None, "not_dir"
                return (
                    rel,
                    DirRecord(rel, int(st.st_mtime_ns), int(st.st_ctime_ns), parent_of(rel)),
                    None,
                )
            except FileNotFoundError:
                return rel, None, "missing"
            except OSError as exc:
                return rel, None, str(exc)

        if len(rels) >= 32 and self.max_workers > 1:
            executor = self._get_executor()
            futures = [executor.submit(_stat_one, rel) for rel in rels]
            return [future.result() for future in futures]
        return [_stat_one(rel) for rel in rels]

    def stat_entries(self, rel_paths: Iterable[str]) -> Dict[str, StatInfo]:
        """定向采样待确认路径。任一路径异常均抛 SourceError，不误判为删除。"""
        if not self.root or not os.path.isdir(self.root):
            raise SourceNotFound("目录不存在: %s" % self.root)
        try:
            root_stat = os.stat(self.root)
        except OSError as exc:
            raise SourceError("读取目录状态失败: %s" % exc) from exc
        if not stat_module.S_ISDIR(root_stat.st_mode):
            raise SourceNotFound("目录不存在: %s" % self.root)

        results: Dict[str, StatInfo] = {}
        for raw_path in rel_paths:
            if raw_path is None:
                continue
            rel = normalize_rel_path(str(raw_path))
            if rel in results:
                continue
            abs_path = self._abs_path(rel)
            try:
                st = os.stat(abs_path)
                is_dir = stat_module.S_ISDIR(st.st_mode) and not os.path.islink(abs_path)
                results[rel] = StatInfo(
                    exists=True,
                    is_dir=is_dir,
                    size=0 if is_dir else int(st.st_size),
                    mtime=float(st.st_mtime),
                    mtime_ns=int(st.st_mtime_ns),
                )
            except (FileNotFoundError, NotADirectoryError):
                self._guard_missing_on_mount(abs_path)
                results[rel] = StatInfo(exists=False)
            except OSError as exc:
                raise SourceError("读取文件状态失败: %s" % exc) from exc
        return results

    @staticmethod
    def _guard_missing_on_mount(abs_path: str):
        parent = os.path.dirname(abs_path)
        try:
            if parent and os.path.ismount(parent):
                with os.scandir(parent) as entries:
                    if next(entries, None) is None:
                        raise SourceError("挂载目录为空或已断开，跳过删除")
        except SourceError:
            raise
        except OSError:
            pass

    def _diff_local_dir(
        self,
        rel: str,
        dir_record: DirRecord,
        index: Any,
        detect_modified: bool,
        entries: Dict[str, SourceEntry],
        removed_paths: Set[str],
        dir_updates: Dict[str, DirRecord],
        errors: List[str],
        known_entry_paths: Optional[Set[str]] = None,
        known_dir_paths: Optional[Set[str]] = None,
        known_entries: Optional[Dict[str, SourceEntry]] = None,
    ) -> Tuple[List[str], int]:
        abs_dir = self._abs_path(rel)
        if known_entry_paths is None:
            known_entry_paths = index.entry_paths_in_dir(rel)
        if known_dir_paths is None:
            known_dir_paths = index.dir_paths_in_dir(rel)
        current_names: Set[str] = set()
        child_dirs: List[str] = []
        total_children = 0
        has_filters = bool(
            self._has_abs_filters
            or (self._has_rel_filters and rel in self._ignore_rel_parents)
        )
        include_folders = self.include_folders
        is_ignored = self._is_ignored
        source_entry = SourceEntry
        get_entry = index.get_entry if known_entries is None else known_entries.get

        try:
            with os.scandir(abs_dir) as it:
                for de in it:
                    name = de.name
                    child_rel = "%s/%s" % (rel, name) if rel else name
                    total_children += 1
                    current_names.add(name)
                    if has_filters and is_ignored(child_rel, de.path):
                        continue
                    if not detect_modified:
                        if child_rel in known_entry_paths and child_rel not in known_dir_paths:
                            continue
                        if child_rel in known_dir_paths:
                            child_dirs.append(child_rel)
                            if include_folders and child_rel not in known_entry_paths:
                                try:
                                    st = de.stat(follow_symlinks=False)
                                    entries[child_rel] = source_entry(
                                        child_rel,
                                        0,
                                        float(st.st_mtime),
                                        int(st.st_mtime_ns),
                                        True,
                                        None,
                                        rel,
                                    )
                                except OSError as exc:
                                    errors.append("%s: %s" % (child_rel, exc))
                            continue
                    try:
                        if de.is_dir(follow_symlinks=False):
                            child_dirs.append(child_rel)
                            was_dir = child_rel in known_dir_paths
                            was_entry = child_rel in known_entry_paths
                            if not was_dir:
                                if was_entry:
                                    removed_paths.add(child_rel)
                                if include_folders:
                                    st = de.stat(follow_symlinks=False)
                                    entries[child_rel] = source_entry(
                                        child_rel,
                                        0,
                                        float(st.st_mtime),
                                        int(st.st_mtime_ns),
                                        True,
                                        None,
                                        rel,
                                    )
                            elif include_folders:
                                if not was_entry:
                                    st = de.stat(follow_symlinks=False)
                                    entries[child_rel] = source_entry(
                                        child_rel,
                                        0,
                                        float(st.st_mtime),
                                        int(st.st_mtime_ns),
                                        True,
                                        None,
                                        rel,
                                    )
                                elif detect_modified:
                                    st = de.stat(follow_symlinks=False)
                                    entry = source_entry(
                                        child_rel,
                                        0,
                                        float(st.st_mtime),
                                        int(st.st_mtime_ns),
                                        True,
                                        None,
                                        rel,
                                    )
                                    old = get_entry(child_rel)
                                    if old is not None and not entry.same_state(old):
                                        entries[child_rel] = entry
                        else:
                            was_dir = child_rel in known_dir_paths
                            was_entry = child_rel in known_entry_paths
                            if was_entry and not was_dir and not detect_modified:
                                continue
                            st = de.stat(follow_symlinks=True)
                            entry = source_entry(
                                child_rel,
                                int(st.st_size),
                                float(st.st_mtime),
                                int(st.st_mtime_ns),
                                False,
                                None,
                                rel,
                            )
                            if was_dir:
                                removed_paths.add(child_rel)
                                entries[child_rel] = entry
                            elif was_entry:
                                old = get_entry(child_rel)
                                if old is None or old.is_dir or not entry.same_state(old):
                                    entries[child_rel] = entry
                            else:
                                entries[child_rel] = entry
                    except OSError as exc:
                        errors.append("%s: %s" % (child_rel, exc))
        except FileNotFoundError:
            removed_paths.add(rel)
            return [], 0
        except OSError as exc:
            errors.append("%s: %s" % (rel or ".", exc))
            return [], 0

        for path in known_entry_paths:
            name = path.rsplit("/", 1)[-1]
            if name not in current_names:
                removed_paths.add(path)
        for path in known_dir_paths:
            name = path.rsplit("/", 1)[-1]
            if name not in current_names:
                removed_paths.add(path)
        return child_dirs, total_children

    def _scan_incremental(
        self,
        index: Any,
        detect_modified: bool,
        target_dirs: Optional[Set[str]] = None,
        hint_dirs: Optional[Set[str]] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
        audit_dirs: bool = False,
    ) -> ScanResult:
        start = time.time()
        if not self.root or not os.path.isdir(self.root):
            raise SourceNotFound("目录不存在: %s" % self.root)
        known_dirs = index.all_dirs()
        if not known_dirs or "" not in known_dirs:
            return self._scan_full(on_progress=on_progress)
        if detect_modified and target_dirs is None and hint_dirs is None and not audit_dirs:
            return self._scan_full(on_progress=on_progress)

        known_children: Dict[str, Set[str]] = {}
        for path in known_dirs:
            if not path:
                continue
            known_children.setdefault(parent_of(path), set()).add(path)

        entries: Dict[str, SourceEntry] = {}
        dir_updates: Dict[str, DirRecord] = {}
        removed_paths: Set[str] = set()
        observed_dirs: Set[str] = set()
        errors: List[str] = []
        batches = 0
        seen_dirs: Set[str] = set()
        all_entry_paths_by_parent: Optional[Dict[str, Set[str]]] = None
        use_audit = bool(audit_dirs and target_dirs is None)
        if use_audit and hasattr(index, "paths_by_parent"):
            all_entry_paths_by_parent, _dir_map = index.paths_by_parent()

        forced_dirs: Set[str] = set()
        force_all = False
        if target_dirs is not None:
            queue = sorted(
                normalize_rel_path(path)
                for path in target_dirs
                if path == "" or path in known_dirs or os.path.isdir(self._abs_path(normalize_rel_path(path)))
            )
            force_all = True
        elif use_audit:
            queue = sorted(known_dirs.keys())
            force_all = True
        else:
            queue = [""]
            if hint_dirs:
                for raw_path in sorted(hint_dirs):
                    rel_hint = normalize_rel_path(raw_path)
                    if rel_hint == "":
                        forced_dirs.add("")
                        continue
                    if rel_hint in known_dirs or os.path.isdir(
                        self._abs_path(rel_hint)
                    ):
                        forced_dirs.add(rel_hint)
                        if rel_hint not in queue:
                            queue.append(rel_hint)
        enqueued: Set[str] = set(queue)

        while queue:
            batch = queue[: self.batch_size]
            queue = queue[self.batch_size:]
            batch = [rel for rel in batch if rel not in seen_dirs]
            if not batch:
                continue
            seen_dirs.update(batch)

            stat_results = self._stat_dirs_batch(batch)

            for rel, dir_record, err in stat_results:
                if err == "missing":
                    if rel == "":
                        raise SourceNotFound("目录不存在: %s" % self.root)
                    removed_paths.add(rel)
                    continue
                if err == "not_dir":
                    if rel == "":
                        raise SourceNotFound("目录不存在: %s" % self.root)
                    removed_paths.add(rel)
                    continue
                if err is not None or dir_record is None:
                    errors.append("%s: %s" % (rel or ".", err or "stat失败"))
                    continue

                known = known_dirs.get(rel)
                if force_all:
                    changed = True
                else:
                    changed = (
                        rel in forced_dirs
                        or known is None
                        or known.mtime_ns != dir_record.mtime_ns
                        or known.ctime_ns != dir_record.ctime_ns
                    )

                if not changed:
                    for child_dir in known_children.get(rel, ()):
                        if child_dir not in seen_dirs and child_dir not in enqueued:
                            queue.append(child_dir)
                            enqueued.add(child_dir)
                    continue

                if (
                    known is None
                    or known.mtime_ns != dir_record.mtime_ns
                    or known.ctime_ns != dir_record.ctime_ns
                ):
                    dir_updates[rel] = dir_record

                known_entry_paths = None
                if all_entry_paths_by_parent is not None:
                    known_entry_paths = all_entry_paths_by_parent.get(rel, set())
                observed_dirs.add(rel)
                children, _child_count = self._diff_local_dir(
                    rel,
                    dir_record,
                    index,
                    detect_modified,
                    entries,
                    removed_paths,
                    dir_updates,
                    errors,
                    known_entry_paths=known_entry_paths,
                    known_dir_paths=known_children.get(rel, set()),
                )
                for child_dir in children:
                    if target_dirs is not None and child_dir in known_dirs:
                        continue
                    if child_dir not in seen_dirs and child_dir not in enqueued:
                        queue.append(child_dir)
                        enqueued.add(child_dir)

            batches += 1
            if on_progress is not None:
                on_progress(len(entries), batches)

        complete = not errors
        return ScanResult(
            entries=entries,
            dirs=dir_updates,
            removed_paths=removed_paths,
            observed_dirs=observed_dirs,
            is_delta=True,
            complete=complete,
            error="; ".join(errors[:3]) if errors else None,
            method="local-audit" if use_audit else "local-incremental",
            scanned_count=len(entries),
            requests=len(seen_dirs),
            batches=batches,
            elapsed=time.time() - start,
        )

    def scan(
        self,
        index: Any,
        force_full: bool = False,
        target_dirs: Optional[Set[str]] = None,
        hint_dirs: Optional[Set[str]] = None,
        detect_modified: bool = False,
        audit_dirs: bool = False,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> ScanResult:
        if force_full:
            return self._scan_full(on_progress=on_progress)
        if target_dirs is not None:
            return self._scan_incremental(
                index,
                detect_modified=detect_modified,
                target_dirs=target_dirs,
                on_progress=on_progress,
            )
        if hint_dirs is not None:
            return self._scan_incremental(
                index,
                detect_modified=detect_modified,
                hint_dirs=hint_dirs,
                audit_dirs=audit_dirs,
                on_progress=on_progress,
            )
        if detect_modified:
            return self._scan_full(on_progress=on_progress)
        return self._scan_incremental(
            index,
            detect_modified=False,
            target_dirs=None,
            audit_dirs=audit_dirs,
            on_progress=on_progress,
        )


def stat_local_path(path: str) -> StatInfo:
    """读取本地单文件状态；权限等异常抛出 SourceError，不误判为删除。"""
    if not path:
        return StatInfo(exists=False)
    try:
        st = os.stat(os.path.expanduser(path))
        is_dir = stat_module.S_ISDIR(st.st_mode)
        return StatInfo(
            exists=True,
            is_dir=is_dir,
            size=0 if is_dir else int(st.st_size),
            mtime=float(st.st_mtime),
            mtime_ns=int(st.st_mtime_ns),
        )
    except (FileNotFoundError, NotADirectoryError):
        abs_path = os.path.abspath(os.path.expanduser(path))
        parent = os.path.dirname(abs_path)
        try:
            if parent and os.path.ismount(parent):
                with os.scandir(parent) as entries:
                    if next(entries, None) is None:
                        raise SourceError("挂载目录为空或已断开，跳过删除")
        except SourceError:
            raise
        except OSError:
            pass
        return StatInfo(exists=False)
    except OSError as exc:
        raise SourceError("读取文件状态失败: %s" % exc) from exc


PROPFIND_BODY = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<d:propfind xmlns:d="DAV:"><d:prop>'
    "<d:getlastmodified/><d:getcontentlength/>"
    "<d:resourcetype/><d:getetag/>"
    "</d:prop></d:propfind>"
)


def _quote_rel_path(rel_path: str) -> str:
    normalized = normalize_rel_path(rel_path)
    if not normalized:
        return ""
    return "/".join(quote(segment, safe="") for segment in normalized.split("/"))


def join_webdav_url(base_url: str, rel_path: str, directory: bool = False) -> str:
    """将相对路径安全拼接到 WebDAV 根地址。"""
    if rel_path and str(rel_path).startswith(("http://", "https://")):
        url = str(rel_path)
    else:
        base = (base_url or "").rstrip("/")
        quoted = _quote_rel_path(str(rel_path or "").lstrip("/"))
        if quoted:
            url = "%s/%s" % (base, quoted)
        else:
            url = base
    if directory and not url.endswith("/"):
        url += "/"
    return url


def _parse_http_datetime(text: Optional[str]) -> float:
    if not text:
        return 0.0
    try:
        parsed = parsedate_to_datetime(text)
        if parsed is None:
            return 0.0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return float(parsed.timestamp())
    except Exception:
        return 0.0


def _parse_content_length(text: Optional[str]) -> int:
    if not text:
        return 0
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return 0


@dataclass
class _DavResponse:
    rel: Optional[str]
    url: str
    is_dir: bool = False
    size: int = 0
    mtime: float = 0.0
    etag: Optional[str] = None
    removed: bool = False
    partial: bool = False
    present: bool = False


class WebDAVFileSource:
    """原生只读 WebDAV 源。"""

    def __init__(
        self,
        base_url: str,
        root_path: str = "",
        username: str = "",
        password: str = "",
        timeout: float = 15.0,
        max_workers: int = 8,
        batch_size: int = 16,
        exclude_keywords: Any = None,
        include_folders: bool = False,
        verify_ssl: bool = True,
    ):
        self.base_url = (base_url or "").strip().rstrip("/")
        self.root_path = normalize_rel_path(str(root_path or "").lstrip("/"))
        self.username = username or ""
        self.password = password or ""
        self.timeout = max(0.1, float(timeout or 15.0))
        self.max_workers = max(1, min(32, int(max_workers or 8)))
        self.batch_size = max(1, int(batch_size or self.max_workers * 2))
        self.exclude_keywords = _normalize_keywords(exclude_keywords)
        self.include_folders = bool(include_folders)
        self.verify_ssl = bool(verify_ssl)
        self.root_url = join_webdav_url(self.base_url, self.root_path, directory=True)
        self._sync_available: Optional[bool] = None
        self._thread_local = threading.local()
        self._sessions: List[requests.Session] = []
        self._sessions_lock = threading.Lock()
        self._executor: Optional[ThreadPoolExecutor] = None
        self._executor_lock = threading.Lock()

    def source_identity(self) -> str:
        return "webdav:%s|%s|%s" % (self.base_url, self.root_path, self.username)

    def _get_session(self) -> requests.Session:
        session = getattr(self._thread_local, "session", None)
        if session is None:
            session = requests.Session()
            if self.username or self.password:
                session.auth = (self.username, self.password)
            session.verify = self.verify_ssl
            self._thread_local.session = session
            with self._sessions_lock:
                self._sessions.append(session)
        return session

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._executor_lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self.max_workers, thread_name_prefix="tasknya-webdav"
                )
            return self._executor

    def close(self):
        with self._executor_lock:
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=False)
        with self._sessions_lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for session in sessions:
            try:
                session.close()
            except Exception:
                pass

    def _request(self, method: str, url: str, data: Optional[str] = None, headers: Optional[Dict[str, str]] = None):
        session = self._get_session()
        try:
            return session.request(
                method,
                url,
                data=data.encode("utf-8") if isinstance(data, str) else data,
                headers=headers or {},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise SourceError("WebDAV请求失败: %s" % exc.__class__.__name__, retryable=True) from exc

    def _entry_url(self, rel_path: str, directory: bool = False) -> str:
        text = str(rel_path or "")
        if text.startswith(("http://", "https://")):
            return text
        rel = normalize_rel_path(text.lstrip("/"))
        return join_webdav_url(self.root_url, rel, directory=directory)

    def _href_to_rel(self, href: Optional[str], request_url: str) -> Optional[str]:
        if not href:
            return None
        abs_url = urljoin(request_url, href)
        href_path = unquote(urlparse(abs_url).path).rstrip("/")
        base_path = unquote(urlparse(self.root_url).path).rstrip("/")
        if base_path:
            if href_path == base_path:
                return ""
            if href_path.startswith(base_path + "/"):
                return normalize_rel_path(href_path[len(base_path) + 1 :])
            return None
        return normalize_rel_path(href_path.lstrip("/"))

    def _parse_multistatus(self, xml_root: ET.Element, request_url: str) -> Tuple[List[_DavResponse], Optional[str], bool]:
        responses: List[_DavResponse] = []
        partial = False
        new_token = xml_root.findtext(_dav("sync-token"))
        if new_token is None:
            token_el = xml_root.find(".//" + _dav("sync-token"))
            if token_el is not None:
                new_token = token_el.text
        if new_token is not None:
            new_token = new_token.strip() or None

        for response in xml_root.findall(_dav("response")):
            href = response.findtext(_dav("href"))
            rel = self._href_to_rel(href, request_url)
            abs_url = urljoin(request_url, href) if href else request_url
            top_status = response.findtext(_dav("status")) or ""
            propstats = response.findall(_dav("propstat"))
            present = False
            removed = False
            is_dir = False
            size = 0
            mtime = 0.0
            etag = None
            response_partial = False

            if not propstats:
                if " 404 " in top_status or " 410 " in top_status:
                    removed = True
                elif " 507 " in top_status:
                    response_partial = True
                elif " 200 " in top_status:
                    present = True
            else:
                for propstat in propstats:
                    status_text = propstat.findtext(_dav("status")) or ""
                    prop = propstat.find(_dav("prop"))
                    if " 507 " in status_text:
                        response_partial = True
                    if " 200 " in status_text and prop is not None:
                        present = True
                        resourcetype = prop.find(_dav("resourcetype"))
                        is_dir = resourcetype is not None and resourcetype.find(_dav("collection")) is not None
                        size = _parse_content_length(prop.findtext(_dav("getcontentlength")))
                        mtime = _parse_http_datetime(prop.findtext(_dav("getlastmodified")))
                        etag_text = prop.findtext(_dav("getetag"))
                        etag = etag_text.strip() if etag_text else None
                    elif " 404 " in status_text or " 410 " in status_text:
                        removed = True
                if present:
                    removed = False
                elif not response_partial:
                    removed = True

            if response_partial:
                partial = True
            responses.append(
                _DavResponse(
                    rel=rel,
                    url=abs_url,
                    is_dir=is_dir,
                    size=size,
                    mtime=mtime,
                    etag=etag,
                    removed=removed,
                    partial=response_partial,
                    present=present,
                )
            )
        return responses, new_token, partial

    def _propfind(self, url: str, depth: int) -> Tuple[List[_DavResponse], ET.Element]:
        response = self._request(
            "PROPFIND",
            url,
            data=PROPFIND_BODY,
            headers={"Depth": str(depth), "Content-Type": "application/xml; charset=utf-8"},
        )
        status = response.status_code
        if status == 404:
            raise SourceNotFound("WebDAV路径不存在", status_code=status)
        if status in (401, 403):
            raise SourceError("WebDAV认证失败或无权限", status_code=status)
        if status == 405:
            raise SourceError("WebDAV服务器不支持PROPFIND", status_code=status)
        if status not in (200, 207):
            raise SourceError("WebDAV返回异常状态: %s" % status, status_code=status)
        try:
            xml_root = ET.fromstring(response.content)
        except ET.ParseError as exc:
            raise SourceError("WebDAV响应XML解析失败") from exc
        responses, _token, _partial = self._parse_multistatus(xml_root, url)
        return responses, xml_root

    def _propfind_dir(self, rel: str, url: str):
        try:
            responses, _xml_root = self._propfind(url, depth=1)
        except SourceError as exc:
            return rel, {}, [], {}, str(exc)

        entries: Dict[str, SourceEntry] = {}
        child_dirs: List[Tuple[str, str]] = []
        dirs: Dict[str, DirRecord] = {}

        for item in responses:
            if item.rel is None:
                continue
            if item.rel == rel:
                if item.is_dir:
                    dirs[rel] = DirRecord(
                        rel, int(item.mtime * 1_000_000_000), 0, parent_of(rel)
                    )
                continue
            if not item.rel or item.removed:
                continue
            if _is_excluded(item.rel, self.exclude_keywords):
                continue
            parent = parent_of(item.rel)
            if item.is_dir:
                dirs[item.rel] = DirRecord(
                    item.rel, int(item.mtime * 1_000_000_000), 0, parent
                )
                child_dirs.append((item.rel, item.url))
                if self.include_folders:
                    entries[item.rel] = SourceEntry(
                        path=item.rel,
                        size=0,
                        mtime=item.mtime,
                        mtime_ns=int(item.mtime * 1_000_000_000),
                        is_dir=True,
                        etag=item.etag,
                        parent=parent,
                    )
            else:
                entries[item.rel] = SourceEntry(
                    path=item.rel,
                    size=item.size,
                    mtime=item.mtime,
                    mtime_ns=int(item.mtime * 1_000_000_000),
                    is_dir=False,
                    etag=item.etag,
                    parent=parent,
                )
        return rel, entries, child_dirs, dirs, None

    def _scan_propfind(
        self,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> ScanResult:
        start = time.time()
        entries: Dict[str, SourceEntry] = {}
        dirs: Dict[str, DirRecord] = {}
        errors: List[str] = []
        pending: List[Tuple[str, str]] = [("", self.root_url)]
        batches = 0
        requests_count = 0
        executor = self._get_executor()

        while pending:
            batch = pending[: self.batch_size]
            pending = pending[self.batch_size:]
            futures = [executor.submit(self._propfind_dir, rel, url) for rel, url in batch]
            for future in futures:
                rel, child_entries, child_dirs, child_dir_records, error = future.result()
                requests_count += 1
                if error:
                    if rel == "":
                        raise SourceError(error)
                    errors.append(error)
                    continue
                entries.update(child_entries)
                dirs.update(child_dir_records)
                for child_rel, child_url in child_dirs:
                    pending.append((child_rel, child_url))
            batches += 1
            if on_progress is not None:
                on_progress(len(entries), batches)

        complete = not errors
        return ScanResult(
            entries=entries,
            dirs=dirs,
            is_delta=False,
            complete=complete,
            error="; ".join(errors[:3]) if errors else None,
            method="webdav-propfind",
            scanned_count=len(entries),
            requests=requests_count,
            batches=batches,
            elapsed=time.time() - start,
        )

    def _sync_collection(self, token: Optional[str]) -> ScanResult:
        start = time.time()
        escaped_token = (token or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<d:sync-collection xmlns:d="DAV:">'
            "<d:sync-token>%s</d:sync-token>"
            "<d:sync-level>infinite</d:sync-level>"
            "<d:prop><d:getlastmodified/><d:getcontentlength/>"
            "<d:resourcetype/><d:getetag/></d:prop>"
            "</d:sync-collection>"
        ) % escaped_token

        response = self._request(
            "REPORT",
            self.root_url,
            data=body,
            headers={"Content-Type": "application/xml; charset=utf-8"},
        )
        status = response.status_code
        if status == 207:
            try:
                xml_root = ET.fromstring(response.content)
            except ET.ParseError as exc:
                raise _SyncUnsupported("sync-collection响应解析失败") from exc
            responses, new_token, partial = self._parse_multistatus(xml_root, self.root_url)
            if token is None and not new_token:
                raise _SyncUnsupported("服务器未返回sync-token")
            entries: Dict[str, SourceEntry] = {}
            dirs: Dict[str, DirRecord] = {}
            removed_paths: Set[str] = set()
            for item in responses:
                if item.rel is None:
                    continue
                if item.rel == "":
                    if item.is_dir and item.present:
                        dirs[""] = DirRecord("", int(item.mtime * 1_000_000_000), 0, "")
                    continue
                if item.removed:
                    removed_paths.add(item.rel)
                    continue
                if not item.present:
                    continue
                if _is_excluded(item.rel, self.exclude_keywords):
                    continue
                parent = parent_of(item.rel)
                if item.is_dir:
                    dirs[item.rel] = DirRecord(
                        item.rel, int(item.mtime * 1_000_000_000), 0, parent
                    )
                    if self.include_folders:
                        entries[item.rel] = SourceEntry(
                            path=item.rel,
                            size=0,
                            mtime=item.mtime,
                            mtime_ns=int(item.mtime * 1_000_000_000),
                            is_dir=True,
                            etag=item.etag,
                            parent=parent,
                        )
                else:
                    entries[item.rel] = SourceEntry(
                        path=item.rel,
                        size=item.size,
                        mtime=item.mtime,
                        mtime_ns=int(item.mtime * 1_000_000_000),
                        is_dir=False,
                        etag=item.etag,
                        parent=parent,
                    )
            return ScanResult(
                entries=entries,
                dirs=dirs,
                removed_paths=removed_paths,
                is_delta=bool(token),
                complete=not partial,
                error="sync-collection返回部分结果" if partial else None,
                method="webdav-sync",
                scanned_count=len(entries),
                requests=1,
                batches=1,
                elapsed=time.time() - start,
                sync_token=new_token or token,
            )

        if status == 401:
            raise SourceError("WebDAV认证失败", status_code=status)
        if status == 403 and b"valid-sync-token" in (response.content or b""):
            raise _SyncTokenInvalid("sync-token已失效", status_code=status)
        if status == 415:
            raise _SyncUnsupported("服务器不支持sync-collection", status_code=status)
        if status in (400, 403, 404, 405, 409, 412, 422, 501, 507):
            if token is not None and status in (400, 403, 404, 409, 412, 422, 507):
                raise _SyncTokenInvalid("sync-token已失效", status_code=status)
            raise _SyncUnsupported("服务器不支持sync-collection", status_code=status)
        raise SourceError("WebDAV sync-collection异常状态: %s" % status, status_code=status)

    def scan(
        self,
        index: Any = None,
        force_full: bool = False,
        on_progress: Optional[Callable[[int, int], None]] = None,
        **kwargs,
    ) -> ScanResult:
        if not self.base_url:
            raise SourceNotFound("未配置WebDAV地址")
        token = None
        if index is not None:
            token = index.meta_get("webdav_sync_token")

        if not force_full and self._sync_available is not False:
            try:
                result = self._sync_collection(token)
                self._sync_available = True
                return result
            except _SyncUnsupported:
                self._sync_available = False
                logger.info("WebDAV服务器不支持sync-collection，回退PROPFIND")
                result = self._scan_propfind(on_progress=on_progress)
                if token:
                    result.token_invalid = True
                return result
            except _SyncTokenInvalid:
                logger.info("WebDAV sync-token失效，回退完整PROPFIND")
                result = self._scan_propfind(on_progress=on_progress)
                result.token_invalid = True
                result.sync_token = None
                return result

        return self._scan_propfind(on_progress=on_progress)

    def stat_file(self, rel_path: str) -> StatInfo:
        """读取单个远程文件状态（PROPFIND Depth: 0）。"""
        if not rel_path:
            return StatInfo(exists=False)
        if str(rel_path).startswith(("http://", "https://")):
            url = str(rel_path)
            rel = None
        else:
            rel = normalize_rel_path(str(rel_path).lstrip("/"))
            url = self._entry_url(rel, directory=False)
        try:
            responses, _xml_root = self._propfind(url, depth=0)
        except SourceNotFound:
            return StatInfo(exists=False)
        except SourceError as exc:
            if exc.status_code == 404:
                return StatInfo(exists=False)
            raise
        if any(item.partial for item in responses):
            raise SourceError("WebDAV定向采样结果不完整")
        for item in responses:
            if item.rel is not None and rel is not None and item.rel != rel and item.rel != "":
                continue
            if item.removed or not item.present:
                continue
            return StatInfo(
                exists=True,
                is_dir=item.is_dir,
                size=0 if item.is_dir else item.size,
                mtime=item.mtime,
                mtime_ns=int(item.mtime * 1_000_000_000),
                etag=item.etag,
            )
        return StatInfo(exists=False)

    def stat_many(self, rel_paths: Iterable[str]) -> Dict[str, StatInfo]:
        """定向采样多个远程路径。

        同一父目录下多个待确认路径合并为一次 Depth: 1 PROPFIND，
        父目录下仅单个路径时使用 Depth: 0 PROPFIND，避免 N+1。
        """
        requested: List[str] = []
        seen: Set[str] = set()
        for raw_path in rel_paths:
            if raw_path is None:
                continue
            rel = normalize_rel_path(str(raw_path).lstrip("/"))
            if rel in seen:
                continue
            seen.add(rel)
            requested.append(rel)

        results: Dict[str, StatInfo] = {rel: StatInfo(exists=False) for rel in requested}
        if not requested:
            return results

        groups: Dict[str, List[str]] = {}
        for rel in requested:
            groups.setdefault(parent_of(rel), []).append(rel)

        if len(groups) > 1 and self.max_workers > 1:
            executor = self._get_executor()
            futures = [
                executor.submit(self._stat_group, parent_rel, paths)
                for parent_rel, paths in groups.items()
            ]
            for future in futures:
                results.update(future.result())
        else:
            for parent_rel, paths in groups.items():
                results.update(self._stat_group(parent_rel, paths))
        return results

    def _stat_group(self, parent_rel: str, rels: List[str]) -> Dict[str, StatInfo]:
        if len(rels) == 1:
            rel = rels[0]
            return {rel: self._stat_single(rel)}

        group_result: Dict[str, StatInfo] = {rel: StatInfo(exists=False) for rel in rels}
        url = self._entry_url(parent_rel, directory=True)
        try:
            responses, _xml_root = self._propfind(url, depth=1)
        except SourceNotFound:
            if not parent_rel:
                raise
            return group_result
        except SourceError as exc:
            if exc.status_code == 404 and parent_rel:
                return group_result
            raise

        if any(item.partial for item in responses):
            raise SourceError("WebDAV定向采样结果不完整")
        wanted = set(rels)
        for item in responses:
            if item.rel not in wanted:
                continue
            if item.removed or not item.present:
                continue
            group_result[item.rel] = StatInfo(
                exists=True,
                is_dir=item.is_dir,
                size=0 if item.is_dir else item.size,
                mtime=item.mtime,
                mtime_ns=int(item.mtime * 1_000_000_000),
                etag=item.etag,
            )
        return group_result

    def _stat_single(self, rel: str) -> StatInfo:
        try:
            responses, _xml_root = self._propfind(
                self._entry_url(rel, directory=False), depth=0
            )
        except SourceNotFound:
            return StatInfo(exists=False)
        except SourceError as exc:
            if exc.status_code == 404:
                return StatInfo(exists=False)
            raise
        if any(item.partial for item in responses):
            raise SourceError("WebDAV定向采样结果不完整")
        for item in responses:
            if item.rel is not None and item.rel != rel and item.rel != "":
                continue
            if item.removed or not item.present:
                continue
            return StatInfo(
                exists=True,
                is_dir=item.is_dir,
                size=0 if item.is_dir else item.size,
                mtime=item.mtime,
                mtime_ns=int(item.mtime * 1_000_000_000),
                etag=item.etag,
            )
        return StatInfo(exists=False)
