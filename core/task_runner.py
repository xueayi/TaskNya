# -*- coding: utf-8 -*-
"""
单任务运行器

每个运行中的任务持有独立线程，周期内并行执行各类型监控器检查；
慢检查通过守护线程与停止事件隔离，不会阻塞其他任务。
"""

import logging
import queue
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from core.task_config import parse_seconds, to_bool
from core.task_engine import ConditionEngine
from core.task_models import (
    STATUS_COMPLETED,
    STATUS_ERROR,
    STATUS_INITIALIZING,
    STATUS_RECHECKING,
    STATUS_RECOVERING,
    STATUS_RUNNING,
    STATUS_STOPPED,
)
from core.task_monitor import get_monitors

logger = logging.getLogger(__name__)

# 无独立事件时周期探测热配置更新的上限（秒），避免以原 0.05s 频率忙轮询。
CONFIG_RECHECK_INTERVAL = 0.5


def release_training_monitor(training_monitor) -> None:
    """释放训练监控器持有的文件源/索引/会话等资源"""
    if training_monitor is None:
        return
    if getattr(training_monitor, '_tasknya_released', False):
        return
    try:
        setattr(training_monitor, '_tasknya_released', True)
    except Exception:
        pass
    released = set()
    try:
        monitors = list(get_monitors(training_monitor))
    except Exception:
        monitors = []
    manager = getattr(training_monitor, '_monitor_manager', None)
    if manager is not None:
        manager_monitors = getattr(manager, 'monitors', None)
        if isinstance(manager_monitors, (list, tuple)):
            monitors.extend(list(manager_monitors))
    for monitor in monitors:
        if monitor is None or id(monitor) in released:
            continue
        released.add(id(monitor))
        for attr in ('close', 'shutdown'):
            closer = getattr(monitor, attr, None)
            if callable(closer):
                try:
                    closer()
                except Exception as exc:
                    logger.debug('释放监控器资源失败: %s', exc)
                break
    for attr in ('_api_server', 'api_server'):
        server = getattr(training_monitor, attr, None)
        if server is not None and id(server) not in released:
            released.add(id(server))
            stopper = getattr(server, 'stop', None)
            if callable(stopper):
                try:
                    stopper()
                except Exception as exc:
                    logger.debug('停止 API 触发服务失败: %s', exc)
    for attr in ('close', 'shutdown'):
        closer = getattr(training_monitor, attr, None)
        if callable(closer):
            try:
                closer()
            except Exception as exc:
                logger.debug('释放训练监控器资源失败: %s', exc)
            break


class _FallbackMonitor:
    """兼容仅有 is_training_complete() 的旧 TrainingMonitor"""

    def __init__(self, check_func):
        self._check_func = check_func
        self.name = '监控'
        self.enabled = True
        self.status = 'running'
        self.pending_count = 0
        self.scanned_count = 0

    def check(self):
        return self._check_func()


def _parse_timeout(value: Any) -> Optional[float]:
    if value is None or value == '' or value is False:
        return None
    if isinstance(value, (int, float)):
        return float(value) if float(value) > 0 else None
    parsed = parse_seconds(value, 0.0)
    return parsed if parsed > 0 else None


class TaskRunner:
    """单任务监控线程"""

    def __init__(self,
                 service,
                 task_id: str,
                 generation: int,
                 training_monitor,
                 config: Dict[str, Any],
                 task_name: str):
        self.service = service
        self.task_id = task_id
        self.generation = generation
        self.training_monitor = training_monitor
        self.config = config
        self.task_name = task_name
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.start_time = datetime.now()
        self.started_at = time.monotonic()
        self.engine = ConditionEngine()
        self._released = False
        self._release_lock = threading.Lock()

    def start(self):
        self.thread = threading.Thread(
            target=self._run,
            name='tasknya-task-{}'.format(self.task_id),
            daemon=True,
        )
        self.thread.start()

    def stop(self, timeout: float = 5.0) -> bool:
        self.stop_event.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=timeout)
        self.release_resources()
        return not self.is_alive()

    def is_alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def release_resources(self) -> None:
        with self._release_lock:
            if self._released:
                return
            self._released = True
            monitor = self.training_monitor
        release_training_monitor(monitor)

    def note_api_event(self, method: Any = 'API触发', detail: Any = '') -> bool:
        """将检查 API 事件注入 AND 条件引擎，旧手动触发流程不受影响"""
        config = self.service.get_runner_config(self.task_id, self.generation)
        if not isinstance(config, dict):
            return False
        monitor_cfg = config.get('monitor', {}) if isinstance(config.get('monitor'), dict) else {}
        if monitor_cfg.get('condition_mode') != 'and':
            return False
        if not to_bool(monitor_cfg.get('check_api_enabled'), False):
            return False
        monitors = [
            monitor for monitor in get_monitors(self.training_monitor)
            if getattr(monitor, 'enabled', True)
        ]
        other_keys = {
            ConditionEngine.classify_monitor(monitor)
            for monitor in monitors
        } - {'api'}
        if not other_keys:
            return False
        self.engine.set_external_event('api', method, detail)
        return True

    @staticmethod
    def _monitor_due_time(monitor: Any) -> Optional[float]:
        next_due = getattr(monitor, 'next_due_time', None)
        if callable(next_due):
            try:
                value = next_due()
            except Exception:
                value = None
            if value is not None:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    pass
        delay = getattr(monitor, 'recheck_delay', None)
        timestamp = getattr(monitor, '_pending_timestamp', None)
        if timestamp is None or delay is None:
            return None
        try:
            delay_value = float(delay)
            timestamp_value = float(timestamp)
        except (TypeError, ValueError):
            return None
        if delay_value <= 0:
            return None
        return timestamp_value + delay_value

    def _next_recheck_time(self,
                           monitors: List[Any],
                           engine: ConditionEngine) -> Optional[float]:
        deadlines: List[float] = []
        if engine.pending_keys and engine.recheck_deadline is not None:
            deadlines.append(float(engine.recheck_deadline))
        for monitor in monitors:
            due = self._monitor_due_time(monitor)
            if due is not None:
                deadlines.append(due)
        return min(deadlines) if deadlines else None

    def _due_monitors(self, monitors: List[Any]) -> List[Any]:
        now = time.time()
        due: List[Any] = []
        for monitor in monitors:
            deadline = self._monitor_due_time(monitor)
            if deadline is not None and now >= deadline - 1e-6:
                due.append(monitor)
        return due

    def _timeout_reached(self, config: Dict[str, Any]) -> bool:
        monitor_cfg = config.get('monitor', {}) if isinstance(config, dict) else {}
        timeout = _parse_timeout(monitor_cfg.get('timeout'))
        if timeout is None:
            return False
        return (time.monotonic() - self.started_at) >= timeout

    def _run_checks(self,
                    enabled_monitors: List[Any],
                    sample_only: bool = False) -> List[Tuple[Any, Any]]:
        if not enabled_monitors:
            return []

        results_queue: 'queue.Queue' = queue.Queue()

        def worker(monitor):
            try:
                sampler = getattr(monitor, 'sample', None) if sample_only else None
                if callable(sampler):
                    outcome = sampler()
                else:
                    outcome = monitor.check()
                if isinstance(outcome, bool):
                    outcome = (outcome, '监控触发', None)
                elif outcome is None:
                    outcome = (False, '未完成', None)
                elif isinstance(outcome, (tuple, list)) and len(outcome) >= 3:
                    outcome = (outcome[0], outcome[1], outcome[2])
                else:
                    outcome = RuntimeError('监控器返回值格式无效')
            except Exception as exc:
                outcome = exc
            results_queue.put((monitor, outcome))

        for monitor in enabled_monitors:
            thread = threading.Thread(
                target=worker,
                args=(monitor,),
                name='tasknya-check-{}'.format(self.task_id),
                daemon=True,
            )
            thread.start()

        results: List[Tuple[Any, Any]] = []
        remaining = len(enabled_monitors)
        while remaining > 0:
            if self.stop_event.is_set():
                break
            if not self.service.is_generation_active(self.task_id, self.generation):
                break
            try:
                item = results_queue.get(timeout=0.05)
            except queue.Empty:
                continue
            results.append(item)
            remaining -= 1
        return results

    @staticmethod
    def _collect_stats(monitors: List[Any],
                       outcome: Dict[str, Any]) -> Tuple[int, int, bool, bool, bool, bool, List[str]]:
        pending = 0
        scanned = 0
        monitor_rechecking = False
        monitor_error = False
        monitor_recovering = False
        monitor_initializing = False
        monitor_errors: List[str] = []
        for monitor in monitors:
            if not getattr(monitor, 'enabled', True):
                continue
            try:
                pending += max(0, int(getattr(monitor, 'pending_count', 0) or 0))
            except (TypeError, ValueError):
                pass
            try:
                scanned += max(0, int(getattr(monitor, 'scanned_count', 0) or 0))
            except (TypeError, ValueError):
                pass
            status = getattr(monitor, 'status', None)
            status_text = str(status).lower() if status is not None else ''
            if status_text == STATUS_RECHECKING:
                monitor_rechecking = True
            elif status_text == STATUS_ERROR:
                monitor_error = True
                detail = getattr(monitor, 'last_error', None) or getattr(monitor, 'error', None)
                monitor_errors.append(str(detail or '{} 异常'.format(
                    getattr(monitor, 'name', '监控器')
                )))
            elif status_text == STATUS_RECOVERING:
                monitor_recovering = True
            elif status_text == STATUS_INITIALIZING:
                monitor_initializing = True

        if outcome.get('rechecking') and pending <= 0:
            pending = max(len(outcome.get('keys') or []), 1)
        return (
            pending,
            scanned,
            monitor_rechecking,
            monitor_error,
            monitor_recovering,
            monitor_initializing,
            monitor_errors,
        )

    def _handle_trigger(self, outcome: Dict[str, Any], config: Dict[str, Any]):
        now = datetime.now()
        timestamp = now.strftime('%Y-%m-%d %H:%M:%S')
        method = outcome.get('method') or '监控触发'
        detail = outcome.get('detail') or ''
        report = outcome.get('report')
        monitor_cfg = config.get('monitor', {}) if isinstance(config, dict) else {}
        current_name = self.service.get_task_name(self.task_id) or self.task_name
        project_name = monitor_cfg.get('project_name') or current_name

        history_id = self.service.record_detection_trigger(
            self.task_id,
            self.generation,
            timestamp,
            method,
            detail,
            report,
        )
        if history_id is not None:
            self.service.enqueue_notification(
                task_id=self.task_id,
                config=config,
                start_time=self.start_time,
                end_time=now,
                method=method,
                detail=detail,
                report=report,
                project_name=project_name,
                history_id=history_id,
            )
        self.start_time = now

    @staticmethod
    def _should_continue_after_trigger(outcome: Dict[str, Any],
                                      monitor_cfg: Dict[str, Any]) -> bool:
        if not to_bool(monitor_cfg.get('continuous_mode'), False):
            return False
        if to_bool(monitor_cfg.get('_legacy_directory_only_continuous'), False):
            keys = [str(key) for key in (outcome.get('keys') or [])]
            if keys:
                return all(key == 'directory' for key in keys)
            return outcome.get('method') == '目录变化检测'
        return True

    def _process_cycle_results(self,
                               results: List[Tuple[Any, Any]],
                               monitors: List[Any],
                               enabled: List[Any],
                               config: Dict[str, Any],
                               had_error: bool) -> Tuple[bool, bool]:
        latest_config = self.service.get_runner_config(self.task_id, self.generation)
        if isinstance(latest_config, dict):
            config = latest_config
        errors = []
        for _, result in results:
            if isinstance(result, Exception):
                errors.append(str(result))

        outcome = self.engine.process_cycle(results, enabled, config, time.time())
        (
            pending,
            scanned,
            monitor_rechecking,
            monitor_error,
            monitor_recovering,
            monitor_initializing,
            monitor_errors,
        ) = self._collect_stats(monitors, outcome)
        monitor_cfg = config.get('monitor', {}) if isinstance(config, dict) else {}

        if outcome.get('triggered'):
            self._handle_trigger(outcome, config)
            if not self._should_continue_after_trigger(outcome, monitor_cfg):
                self.service.update_runtime(
                    self.task_id,
                    self.generation,
                    status=STATUS_COMPLETED,
                    pending_count=pending,
                    scanned_count=scanned,
                    error=None,
                )
                return False, True
            self.service.update_runtime(
                self.task_id,
                self.generation,
                status=STATUS_RUNNING,
                pending_count=pending,
                scanned_count=scanned,
                error=None,
            )
            return False, False

        if errors or monitor_error:
            all_errors = list(errors)
            for message in monitor_errors:
                if message not in all_errors:
                    all_errors.append(message)
            self.service.update_runtime(
                self.task_id,
                self.generation,
                status=STATUS_ERROR,
                pending_count=pending,
                scanned_count=scanned,
                error='; '.join(all_errors),
            )
            return True, False

        if monitor_recovering:
            status = STATUS_RECOVERING
        elif outcome.get('rechecking') or monitor_rechecking:
            status = STATUS_RECHECKING
        elif monitor_initializing:
            status = STATUS_INITIALIZING
        else:
            status = STATUS_RUNNING
        self.service.update_runtime(
            self.task_id,
            self.generation,
            status=status,
            pending_count=pending,
            scanned_count=scanned,
            error=None,
        )
        return False, False

    def _run(self):
        had_error = False
        monitors: List[Any] = []
        enabled: List[Any] = []
        interval: Optional[float] = None
        cycle_base = time.monotonic()
        poll_deadline = cycle_base
        first_cycle = True
        try:
            try:
                self.service.update_runtime(
                    self.task_id,
                    self.generation,
                    status=STATUS_INITIALIZING,
                    error=None,
                )
            except Exception:
                pass
            while not self.stop_event.is_set():
                config = self.service.get_runner_config(self.task_id, self.generation)
                if config is None:
                    return
                if not self.service.is_generation_active(self.task_id, self.generation):
                    return
                if self._timeout_reached(config):
                    self.service.update_runtime(
                        self.task_id,
                        self.generation,
                        status=STATUS_STOPPED,
                    )
                    return

                monitor_cfg = config.get('monitor', {}) if isinstance(config, dict) else {}
                new_interval = parse_seconds(monitor_cfg.get('check_interval'), 60.0)
                if new_interval <= 0:
                    new_interval = 0.05
                if interval is None:
                    interval = new_interval
                    poll_deadline = time.monotonic()
                elif abs(new_interval - interval) > 1e-9:
                    interval = new_interval
                    poll_deadline = cycle_base + interval

                now_mono = time.monotonic()
                recheck_at = self._next_recheck_time(monitors, self.engine)
                recheck_due = (
                    recheck_at is not None and time.time() >= recheck_at - 1e-6
                )
                full_due = now_mono >= poll_deadline - 1e-6

                if not full_due and not recheck_due:
                    wait_until = poll_deadline - time.monotonic()
                    if recheck_at is not None:
                        wait_until = min(wait_until, recheck_at - time.time())
                    wait_time = max(
                        0.001,
                        min(wait_until, CONFIG_RECHECK_INTERVAL),
                    )
                    self.stop_event.wait(wait_time)
                    continue

                full_cycle = full_due
                try:
                    if full_cycle:
                        if had_error:
                            self.service.update_runtime(
                                self.task_id,
                                self.generation,
                                status=STATUS_RECOVERING,
                            )
                        monitors = get_monitors(self.training_monitor)
                        fallback = getattr(self.training_monitor, 'is_training_complete', None)
                        enabled = [
                            monitor for monitor in monitors
                            if getattr(monitor, 'enabled', True)
                        ]
                        if not enabled and callable(fallback):
                            monitors = [_FallbackMonitor(fallback)]
                            enabled = monitors
                        if first_cycle:
                            initializing = any(
                                str(getattr(monitor, 'status', '')).lower()
                                == STATUS_INITIALIZING
                                for monitor in enabled
                            )
                            self.service.update_runtime(
                                self.task_id,
                                self.generation,
                                status=(
                                    STATUS_INITIALIZING if initializing else STATUS_RUNNING
                                ),
                            )
                        results = self._run_checks(enabled)
                    else:
                        due_monitors = self._due_monitors(monitors or enabled)
                        results = self._run_checks(due_monitors, sample_only=True)

                    if self.stop_event.is_set():
                        return
                    if not self.service.is_generation_active(self.task_id, self.generation):
                        return
                    had_error, finished = self._process_cycle_results(
                        results, monitors, enabled, config, had_error
                    )
                    if finished:
                        return
                    if full_cycle:
                        first_cycle = False
                except Exception as exc:
                    had_error = True
                    logger.exception('任务 %s 检测异常: %s', self.task_id, exc)
                    self.service.update_runtime(
                        self.task_id,
                        self.generation,
                        status=STATUS_ERROR,
                        error=str(exc),
                    )

                if full_cycle:
                    cycle_base = time.monotonic()
                    poll_deadline = cycle_base + interval
        except Exception as exc:
            logger.exception('任务 %s 运行线程异常: %s', self.task_id, exc)
            try:
                self.service.update_runtime(
                    self.task_id,
                    self.generation,
                    status=STATUS_ERROR,
                    error=str(exc),
                )
            except Exception:
                pass
        finally:
            try:
                self.service.runner_finished(self.task_id, self.generation)
            except Exception:
                pass
            try:
                self.release_resources()
            except Exception:
                pass
