# -*- coding: utf-8 -*-
"""
文件监控模块

检测指定文件是否存在，支持检测文件创建和删除。
支持本地路径与原生只读 WebDAV，使用 SQLite 持久化状态，
并按文件大小与 mtime 进行稳定确认。
"""

import logging
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

from core.monitor.base import BaseMonitor
from core.monitor.file_source import (
    SourceError,
    StatInfo,
    WebDAVFileSource,
    stat_local_path,
)
from core.monitor.sampling import effective_sample_interval
from core.monitor.source_index import SourceIndex, get_data_dir, make_index_path

logger = logging.getLogger(__name__)


def _extract_config(config: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if not isinstance(config, dict):
        return {}, {}
    nested = config.get("monitor")
    if isinstance(nested, dict):
        return nested, config
    return config, config


def _parse_delay(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return float(default)
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip()
    if not text:
        return float(default)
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


class FileMonitor(BaseMonitor):
    """
    文件存在监控器

    当指定的文件状态发生变化时（创建或删除），视为任务完成。
    支持二次确认、来源异常恢复静默建档，以及本地/WebDAV 文件源。
    """

    def __init__(self, config: Dict[str, Any]):
        monitor_cfg, root_cfg = _extract_config(config)
        self._enabled = bool(monitor_cfg.get("check_file_enabled", False))
        self.file_path = monitor_cfg.get("check_file_path", "") or ""
        if not isinstance(self.file_path, str):
            self.file_path = str(self.file_path)
        self.detect_deletion = bool(monitor_cfg.get("check_file_detect_deletion", False))
        self.recheck_delay = _parse_delay(
            monitor_cfg.get("check_file_recheck_delay", 0), 0.0
        )
        self.sample_interval = _parse_delay(
            monitor_cfg.get("check_file_sample_interval", 30), 30.0
        )

        source_raw = str(monitor_cfg.get("check_file_source", "path") or "path").strip().lower()
        if source_raw in ("local", "filesystem", "fs"):
            source_raw = "path"
        elif source_raw in ("dav", "web_dav"):
            source_raw = "webdav"
        if source_raw == "path" and self.file_path.startswith(("http://", "https://")):
            source_raw = "webdav"
        self.source_type = source_raw

        self.webdav_url = (
            monitor_cfg.get("webdav_url")
            or monitor_cfg.get("check_file_webdav_url")
            or ""
        )
        if not isinstance(self.webdav_url, str):
            self.webdav_url = str(self.webdav_url)
        self.webdav_username = (
            monitor_cfg.get("webdav_username")
            or monitor_cfg.get("check_file_webdav_username")
            or ""
        )
        self.webdav_password = (
            monitor_cfg.get("webdav_password")
            or monitor_cfg.get("check_file_webdav_password")
            or ""
        )
        try:
            self.webdav_timeout = max(
                0.1, float(monitor_cfg.get("webdav_timeout", 15.0) or 15.0)
            )
        except (TypeError, ValueError):
            self.webdav_timeout = 15.0

        self.task_id = str(
            monitor_cfg.get("task_id") or root_cfg.get("task_id") or "default"
        )
        self.data_dir = get_data_dir()
        self.index_path = make_index_path(self.task_id, self.data_dir)
        self._index = SourceIndex(self.task_id, self.data_dir)

        if self.source_type == "webdav":
            self._source_identity = "filewebdav:%s|%s|%s" % (
                self.webdav_url,
                self.webdav_username,
                self.file_path,
            )
        else:
            local_path = os.path.abspath(os.path.expanduser(self.file_path)) if self.file_path else ""
            self._source_identity = "filepath:%s" % local_path

        self._runtime_source = None
        self._initial_exists: Optional[bool] = None
        self._last_state: Optional[StatInfo] = None
        self._pending_trigger: Optional[str] = None
        self._pending_signature: Optional[Tuple[Any, ...]] = None
        self._pending_timestamp: Optional[float] = None
        self._next_sample_at: Optional[float] = None
        self._initialized = False
        self._baseline_ready = False
        self._recovering = False
        self._had_error = False
        self._status = "initializing"
        self._scanned_count = 0
        self._source_error: Optional[str] = None

    @property
    def name(self) -> str:
        return "文件监控"

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def status(self) -> str:
        return self._status

    @property
    def pending_count(self) -> int:
        return 1 if self._pending_trigger is not None else 0

    @property
    def scanned_count(self) -> int:
        return self._scanned_count

    @property
    def effective_sample_interval(self) -> float:
        return effective_sample_interval(self.recheck_delay, self.sample_interval)

    @property
    def last_error(self) -> Optional[str]:
        return self._source_error

    def _ensure_runtime(self):
        if self.source_type != "webdav" or self._runtime_source is not None:
            return
        self._runtime_source = WebDAVFileSource(
            base_url=self.webdav_url,
            root_path="",
            username=self.webdav_username,
            password=self.webdav_password,
            timeout=self.webdav_timeout,
            max_workers=1,
            batch_size=1,
        )

    def _stat_file(self) -> StatInfo:
        if self.source_type == "webdav":
            self._ensure_runtime()
            return self._runtime_source.stat_file(self.file_path)
        if self.source_type != "path":
            raise SourceError("不支持的文件源类型: %s" % self.source_type)
        return stat_local_path(self.file_path)

    def _persist_state(self, state: StatInfo):
        try:
            self._index.save_file_state(self._source_identity, state)
        except Exception:
            logger.debug("保存文件监控状态失败", exc_info=True)

    def _clear_pending(self):
        self._pending_trigger = None
        self._pending_signature = None
        self._pending_timestamp = None
        self._next_sample_at = None

    def _confirm_state(self, state: StatInfo, current_exists: bool):
        self._initial_exists = bool(current_exists)
        self._last_state = state
        self._clear_pending()
        self._status = "running"
        self._persist_state(state)

    @staticmethod
    def _state_signature(
        trigger_type: str, state: StatInfo, path: str
    ) -> Tuple[Any, ...]:
        mtime_key = state.mtime_ns if state.mtime_ns is not None else state.mtime
        etag_key = state.etag if state.etag else None
        return (
            trigger_type,
            path,
            bool(state.is_dir),
            0 if state.is_dir else int(state.size or 0),
            mtime_key,
            etag_key,
        )

    def next_due_time(self) -> Optional[float]:
        """返回待确认项下一次采样的时间戳（epoch 秒）。"""
        if (
            self._pending_trigger is None
            or self._pending_timestamp is None
            or self.recheck_delay <= 0
        ):
            return None
        if self._next_sample_at is not None:
            return self._next_sample_at
        return self._pending_timestamp + self.effective_sample_interval

    def sample(self) -> Tuple[bool, str, Optional[str]]:
        """独立唤醒采样：单文件采样与常规检查共用同一次 stat。"""
        return self.check()

    def check(self) -> Tuple[bool, str, Optional[str]]:
        """
        检查目标文件状态。

        Returns:
            (是否触发, 方式/状态描述, 文件路径或 None)
        """
        if not self._enabled:
            return False, "未启用", None

        if not self.file_path:
            logger.warning("文件监控已启用但未设置文件路径")
            self._status = "error"
            self._source_error = "未设置路径"
            return False, "未设置路径", None

        try:
            state = self._stat_file()
        except SourceError as exc:
            self._source_error = str(exc)
            self._had_error = True
            if self._baseline_ready or self._initialized:
                self._recovering = True
            self._clear_pending()
            self._status = "error"
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            logger.warning("文件监控扫描异常: %s", exc)
            return False, method, None
        except Exception as exc:
            logger.exception("文件监控扫描失败")
            self._source_error = str(exc)
            self._had_error = True
            if self._baseline_ready or self._initialized:
                self._recovering = True
            self._clear_pending()
            self._status = "error"
            method = "连接失败" if self.source_type == "webdav" else "扫描失败"
            return False, method, None

        now = time.time()
        self._source_error = None
        self._scanned_count = 1

        if not self._initialized or not self._baseline_ready or self._recovering:
            recovering = bool(
                self._recovering or (self._had_error and self._baseline_ready)
            )
            self._status = "recovering" if recovering else "initializing"
            self._confirm_state(state, bool(state.exists))
            self._initialized = True
            self._baseline_ready = True
            self._recovering = False
            self._had_error = False
            self._status = "recovering" if recovering else "running"
            return False, ("恢复中" if recovering else "初始化中"), None

        current_exists = bool(state.exists)
        trigger_type: Optional[str] = None
        method = ""
        if current_exists and not self._initial_exists:
            trigger_type = "created"
            method = "目标文件检测"
        elif self.detect_deletion and not current_exists and self._initial_exists:
            trigger_type = "deleted"
            method = "文件删除检测"

        if trigger_type is None:
            if self._pending_trigger is not None:
                logger.info("文件状态回退，重置待确认状态")
                self._clear_pending()
            self._status = "running"
            return False, "未完成", None

        signature = self._state_signature(trigger_type, state, self.file_path)
        if self.recheck_delay <= 0:
            self._confirm_state(state, current_exists)
            logger.info("触发: %s - %s", method, self.file_path)
            return True, method, self.file_path

        if (
            self._pending_trigger == trigger_type
            and self._pending_signature == signature
        ):
            pending_since = (
                self._pending_timestamp
                if self._pending_timestamp is not None
                else now
            )
            if now - pending_since >= self.recheck_delay:
                logger.info("二次确认通过: %s", method)
                self._confirm_state(state, current_exists)
                return True, method, self.file_path
            confirm_deadline = pending_since + self.recheck_delay
            if (
                self._next_sample_at is None
                or now >= self._next_sample_at - 1e-9
            ):
                self._next_sample_at = min(
                    now + self.effective_sample_interval, confirm_deadline
                )
            self._status = "rechecking"
            return False, "等待二次确认", None

        effective = self.effective_sample_interval
        self._pending_trigger = trigger_type
        self._pending_signature = signature
        self._pending_timestamp = now
        self._next_sample_at = min(now + effective, now + self.recheck_delay)
        self._status = "rechecking"
        logger.info(
            "检测到 %s，等待 %s 秒进行二次确认", trigger_type, self.recheck_delay
        )
        return False, "等待二次确认", None

    def reset(self):
        """重置监控状态。"""
        self._initial_exists = None
        self._last_state = None
        self._pending_trigger = None
        self._pending_signature = None
        self._pending_timestamp = None
        self._next_sample_at = None
        self._initialized = False
        self._baseline_ready = False
        self._recovering = False
        self._had_error = False
        self._status = "initializing"
        self._scanned_count = 0

    def close(self):
        """释放 WebDAV 会话与 SQLite 连接。"""
        if self._runtime_source is not None:
            self._runtime_source.close()
            self._runtime_source = None
        if self._index is not None:
            self._index.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
