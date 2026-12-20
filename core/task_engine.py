# -*- coding: utf-8 -*-
"""
任务条件引擎

支持 single/or/and 条件模式、本轮事件记忆、二次复核、持续任务去重，
并在复核阶段校验文件/目录事件是否仍然有效（文件生成后删除不能通过）。
"""

import copy
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from core.task_config import parse_seconds, to_bool

logger = logging.getLogger(__name__)


class ConditionEngine:
    """单个任务的条件判定状态机"""

    def __init__(self):
        self.events: Dict[str, Dict[str, Any]] = {}
        self.external_events: Dict[str, Dict[str, Any]] = {}
        self.notified: Dict[str, Tuple[str, str, str]] = {}
        self.pending_keys: Set[str] = set()
        self.recheck_deadline: Optional[float] = None
        self._lock = threading.RLock()

    @staticmethod
    def classify_monitor(monitor: Any) -> str:
        name = str(getattr(monitor, 'name', '') or '')
        class_name = type(monitor).__name__
        combined = '{} {}'.format(name, class_name).lower()
        if 'directory' in combined or '目录' in name:
            return 'directory'
        if 'file' in combined or '文件' in name:
            return 'file'
        if 'log' in combined or '日志' in name:
            return 'log'
        if 'gpu' in combined:
            return 'gpu'
        if 'http' in combined:
            return 'http'
        if 'api' in combined or '触发' in name:
            return 'api'
        return name or class_name or 'monitor'

    @property
    def rechecking(self) -> bool:
        return bool(self.pending_keys)

    def reset(self):
        self.events.clear()
        self.external_events.clear()
        self.notified.clear()
        self.pending_keys.clear()
        self.recheck_deadline = None

    def set_external_event(self,
                           key: str,
                           method: Any = 'API触发',
                           detail: Any = '') -> None:
        """记录外部被动触发事件（如 API 条件），供后续周期参与条件判定"""
        event = {
            'key': key,
            'monitor_name': str(method or 'API触发'),
            'method': str(method or 'API触发'),
            'detail': str(detail) if detail is not None else '',
            'report': None,
        }
        with self._lock:
            self.external_events[key] = event

    def _has_event(self, key: str) -> bool:
        return key in self.events or key in self.external_events

    def _event_for(self, key: str) -> Optional[Dict[str, Any]]:
        event = self.events.get(key)
        if event is not None:
            return event
        return self.external_events.get(key)

    @staticmethod
    def _signature(key: str, method: Any, detail: Any) -> Tuple[str, str, str]:
        return (key, str(method or ''), str(detail or ''))

    def _build_event(self,
                     key: str,
                     monitor: Any,
                     method: Any,
                     detail: Any) -> Dict[str, Any]:
        report = None
        if key == 'directory' and hasattr(monitor, 'get_report_data'):
            try:
                data = monitor.get_report_data()
                if isinstance(data, dict):
                    report = copy.deepcopy(data)
            except Exception as exc:
                logger.debug('读取目录报告数据失败: %s', exc)
        return {
            'key': key,
            'monitor_name': str(getattr(monitor, 'name', key) or key),
            'method': str(method or '监控触发'),
            'detail': str(detail) if detail is not None else '',
            'report': report,
        }

    def validate_event(self,
                       key: str,
                       event: Dict[str, Any],
                       config: Dict[str, Any]) -> bool:
        """复核事件是否仍然成立"""
        monitor_cfg = config.get('monitor', {}) if isinstance(config, dict) else {}
        method = str(event.get('method') or '')
        detail = event.get('detail')

        if key == 'file':
            path = detail if isinstance(detail, str) and detail else monitor_cfg.get('check_file_path')
            if not path:
                return True
            source = str(monitor_cfg.get('check_file_source', 'path') or 'path').lower()
            if source == 'webdav' or str(path).startswith(('http://', 'https://')):
                return True
            if '删除' in method or 'deleted' in method.lower():
                return not os.path.exists(path)
            return os.path.exists(path)

        if key == 'log':
            log_path = monitor_cfg.get('check_log_path')
            if not log_path:
                return True
            if not os.path.exists(log_path):
                return False
            mode = monitor_cfg.get('check_log_mode', 'full')
            marker = detail if isinstance(detail, str) else ''
            if mode != 'incremental' and marker:
                try:
                    with open(log_path, 'r', encoding='utf-8', errors='ignore') as handle:
                        return marker in handle.read()
                except OSError:
                    return False
            return True

        if key == 'directory':
            source = monitor_cfg.get('check_directory_source', 'path')
            if source == 'webdav':
                return True
            report = event.get('report')
            if not isinstance(report, dict):
                return True
            scan_path = report.get('scan_path') or monitor_cfg.get('check_directory_path')
            if not scan_path:
                return True
            for item in report.get('added_files') or []:
                rel = item.get('path') if isinstance(item, dict) else None
                if rel and not os.path.exists(os.path.join(scan_path, rel)):
                    return False
            for item in report.get('removed_files') or []:
                rel = item.get('path') if isinstance(item, dict) else None
                if rel and os.path.exists(os.path.join(scan_path, rel)):
                    return False
            for item in report.get('modified_files') or []:
                rel = item.get('path') if isinstance(item, dict) else None
                if rel and not os.path.exists(os.path.join(scan_path, rel)):
                    return False
            return True

        return True

    def _revalidate_events(self, enabled_keys: List[str], config: Dict[str, Any]):
        for key in list(self.events.keys()):
            if key not in enabled_keys or not self.validate_event(key, self.events[key], config):
                self.events.pop(key, None)
        self.pending_keys &= set(self.events.keys())
        if not self.pending_keys:
            self.recheck_deadline = None

    def _compute_candidate(self,
                           mode: str,
                           enabled_keys: List[str],
                           fresh_keys: Set[str]) -> List[str]:
        if mode == 'and':
            if not enabled_keys:
                return []
            if all(self._has_event(key) for key in enabled_keys):
                if fresh_keys or self.pending_keys:
                    return list(enabled_keys)
            return []

        keys: Set[str] = set()
        if self.pending_keys:
            keys |= set(self.pending_keys) & set(self.events.keys())
        keys |= set(fresh_keys) & set(self.events.keys())
        return [key for key in enabled_keys if key in keys]

    def _trigger_result(self,
                        mode: str,
                        candidate_keys: List[str],
                        enabled_keys: List[str]) -> Dict[str, Any]:
        ordered_keys = [key for key in enabled_keys if key in candidate_keys]
        selected = [
            self._event_for(key) for key in ordered_keys if self._has_event(key)
        ]
        selected = [event for event in selected if event is not None]
        if not selected:
            return self._empty_result(False)

        if mode == 'and' and len(selected) > 1:
            method = ' + '.join(event['method'] for event in selected)
            details = [event['detail'] for event in selected if event['detail']]
            detail = '; '.join(details)
        else:
            method = selected[0]['method']
            detail = selected[0]['detail']

        report = None
        for event in selected:
            if event.get('report'):
                report = event['report']
                break

        for key in ordered_keys:
            event = self._event_for(key)
            if event:
                self.notified[key] = self._signature(key, event['method'], event['detail'])

        self.events.clear()
        self.external_events.clear()
        self.pending_keys.clear()
        self.recheck_deadline = None
        return {
            'triggered': True,
            'method': method,
            'detail': detail,
            'report': report,
            'rechecking': False,
            'keys': ordered_keys,
        }

    @staticmethod
    def _empty_result(rechecking: bool) -> Dict[str, Any]:
        return {
            'triggered': False,
            'method': '',
            'detail': '',
            'report': None,
            'rechecking': bool(rechecking),
            'keys': [],
        }

    def process_cycle(self,
                      results: List[Tuple[Any, Any]],
                      enabled_monitors: List[Any],
                      config: Dict[str, Any],
                      now: Optional[float] = None) -> Dict[str, Any]:
        """
        处理一轮监控检测结果。

        Args:
            results: [(monitor, (triggered, method, detail) | Exception)]
            enabled_monitors: 所有启用的监控器
            config: 当前任务完整配置
            now: 当前时间戳
        """
        with self._lock:
            return self._process_cycle_locked(results, enabled_monitors, config, now)

    def _process_cycle_locked(self,
                              results: List[Tuple[Any, Any]],
                              enabled_monitors: List[Any],
                              config: Dict[str, Any],
                              now: Optional[float]) -> Dict[str, Any]:
        current_time = time.time() if now is None else now
        monitor_cfg = config.get('monitor', {}) if isinstance(config, dict) else {}
        mode = monitor_cfg.get('condition_mode', 'single')
        if mode not in ('single', 'or', 'and'):
            mode = 'single'
        continuous = to_bool(monitor_cfg.get('continuous_mode'), False)
        recheck_delay = parse_seconds(
            monitor_cfg.get('recheck_delay', monitor_cfg.get('check_recheck_delay', 0)),
            0.0,
        )

        enabled_keys: List[str] = []
        for monitor in enabled_monitors:
            key = self.classify_monitor(monitor)
            if key not in enabled_keys:
                enabled_keys.append(key)

        # 检查 API 事件在 AND 模式下作为真实条件参与判定
        api_enabled = to_bool(monitor_cfg.get('check_api_enabled'), False)
        if mode == 'and' and api_enabled and 'api' not in enabled_keys:
            enabled_keys.append('api')
        if not (mode == 'and' and api_enabled):
            self.external_events.pop('api', None)

        # 每轮先复核已有事件（包括文件是否已删除）
        self._revalidate_events(enabled_keys, config)

        results_by_key: Dict[str, Tuple[Any, bool, Any, Any]] = {}
        for monitor, outcome in results:
            key = self.classify_monitor(monitor)
            if isinstance(outcome, Exception):
                continue
            if not isinstance(outcome, (tuple, list)) or len(outcome) < 3:
                continue
            results_by_key[key] = (monitor, bool(outcome[0]), outcome[1], outcome[2])

        fresh_keys: Set[str] = set()
        for key in list(self.external_events.keys()):
            if key in enabled_keys:
                fresh_keys.add(key)
            else:
                self.external_events.pop(key, None)
        for key in enabled_keys:
            item = results_by_key.get(key)
            if not item:
                continue
            monitor, triggered, method, detail = item
            if triggered:
                event = self._build_event(key, monitor, method, detail)
                signature = self._signature(key, event['method'], event['detail'])
                already_notified = continuous and self.notified.get(key) == signature
                self.events[key] = event
                if not already_notified:
                    fresh_keys.add(key)
            else:
                self.notified.pop(key, None)
                # 对瞬时状态类监控，未触发意味着本轮条件已不成立
                if key in ('http', 'gpu'):
                    self.events.pop(key, None)
                    self.pending_keys.discard(key)

        if not enabled_keys:
            self.events.clear()
            self.external_events.clear()
            self.pending_keys.clear()
            self.recheck_deadline = None
            return self._empty_result(False)

        # 已有复核进行中
        if self.pending_keys:
            if mode != 'and':
                self.pending_keys |= fresh_keys
            candidate = self._compute_candidate(mode, enabled_keys, fresh_keys)
            if not candidate:
                self.pending_keys.clear()
                self.recheck_deadline = None
                return self._empty_result(False)

            if mode != 'and':
                self.pending_keys &= set(candidate)

            if self.recheck_deadline is not None and current_time < self.recheck_deadline:
                return self._empty_result(True)

            # 到达复核时间，再次校验全部候选事件
            valid_candidate = []
            for key in candidate:
                event = self.events.get(key)
                if event is None and key in self.external_events:
                    valid_candidate.append(key)
                elif event and self.validate_event(key, event, config):
                    valid_candidate.append(key)
                else:
                    self.events.pop(key, None)
                    self.external_events.pop(key, None)
                    self.pending_keys.discard(key)
            if not valid_candidate:
                self.pending_keys.clear()
                self.recheck_deadline = None
                return self._empty_result(False)
            if mode == 'and' and set(valid_candidate) != set(enabled_keys):
                self.pending_keys.clear()
                self.recheck_deadline = None
                return self._empty_result(False)
            return self._trigger_result(mode, valid_candidate, enabled_keys)

        # 无复核进行中，检查是否产生新候选
        candidate = self._compute_candidate(mode, enabled_keys, fresh_keys)
        if not candidate:
            return self._empty_result(False)

        if recheck_delay > 0:
            self.pending_keys = set(candidate)
            self.recheck_deadline = current_time + recheck_delay
            return self._empty_result(True)

        return self._trigger_result(mode, candidate, enabled_keys)
