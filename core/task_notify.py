# -*- coding: utf-8 -*-
"""
任务通知独立队列与发送封装

通知发送与监控检测解耦，慢通知不会阻塞检测线程，也不会清空监控索引/快照。
"""

import logging
import queue
import threading
from concurrent.futures import Future
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from core.task_monitor import build_training_info, build_training_monitor

logger = logging.getLogger(__name__)

CHANNEL_ATTRS = (
    ('webhook', '_notifier'),
    ('generic_webhook', '_generic_notifier'),
    ('email', '_email_notifier'),
    ('wecom', '_wecom_notifier'),
)

_SENTINEL = object()


class NotificationDispatcher:
    """独立通知队列，使用守护线程执行发送任务"""

    def __init__(self, workers: int = 4):
        self._queue: 'queue.Queue' = queue.Queue()
        self._workers: list = []
        self._worker_count = max(1, int(workers))
        self._lock = threading.Lock()
        self._started = False
        self._closed = False

    def _ensure_started(self):
        with self._lock:
            if self._started or self._closed:
                return
            for index in range(self._worker_count):
                thread = threading.Thread(
                    target=self._worker_loop,
                    name='tasknya-notify-{}'.format(index + 1),
                    daemon=True,
                )
                thread.start()
                self._workers.append(thread)
            self._started = True

    def _worker_loop(self):
        while True:
            item = self._queue.get()
            if item is _SENTINEL:
                return
            future, func, args, kwargs = item
            if future.set_running_or_notify_cancel():
                try:
                    result = func(*args, **kwargs)
                except Exception as exc:
                    future.set_exception(exc)
                else:
                    future.set_result(result)

    def submit(self, func: Callable, *args, **kwargs) -> Future:
        if self._closed:
            raise RuntimeError('通知队列已关闭')
        self._ensure_started()
        future: Future = Future()
        self._queue.put((future, func, args, kwargs))
        return future

    def shutdown(self, wait: bool = False):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            started = self._started
        if started:
            for _ in self._workers:
                self._queue.put(_SENTINEL)
        if wait:
            for thread in list(self._workers):
                thread.join(timeout=2.0)
        self._workers = []


def deliver_with_training_monitor(training_monitor, training_info: Dict[str, Any]) -> Dict[str, Any]:
    """复用 TrainingMonitor 的通知器发送，并记录各渠道结果"""
    records: Dict[str, Any] = {}
    originals = []
    has_notifier_attrs = False

    for channel, attr in CHANNEL_ATTRS:
        notifier = getattr(training_monitor, attr, None)
        if notifier is None:
            continue
        has_notifier_attrs = True
        if not getattr(notifier, 'enabled', False):
            continue
        original_send = getattr(notifier, 'send', None)
        if not callable(original_send):
            continue

        def make_wrapper(channel_name, send_func):
            def wrapped(info):
                try:
                    result = bool(send_func(info))
                except Exception as exc:
                    logger.error('通知渠道 %s 发送异常: %s', channel_name, exc)
                    result = False
                records[channel_name] = result
                return result
            return wrapped

        try:
            setattr(notifier, 'send', make_wrapper(channel, original_send))
            originals.append((notifier, original_send))
        except Exception:
            pass

    try:
        success = bool(training_monitor.send_notification(training_info))
    except Exception as exc:
        logger.error('发送通知失败: %s', exc)
        success = False
    finally:
        for notifier, original_send in originals:
            try:
                setattr(notifier, 'send', original_send)
            except Exception:
                pass

    if records:
        delivery = dict(records)
        delivery['results'] = dict(records)
        return delivery
    if has_notifier_attrs:
        return {'success': success}
    return {'success': success}


def _fallback_deliver(config: Dict[str, Any], training_info: Dict[str, Any]) -> Dict[str, Any]:
    """TrainingMonitor 构造失败时的兜底发送"""
    from core.notifier import (
        WebhookNotifier,
        GenericWebhookNotifier,
        EmailNotifier,
        WeComNotifier,
    )

    notifier_specs = (
        ('webhook', WebhookNotifier, config.get('webhook', {})),
        ('generic_webhook', GenericWebhookNotifier, config.get('generic_webhook', {})),
        ('email', EmailNotifier, config.get('email', {})),
        ('wecom', WeComNotifier, config.get('wecom', {})),
    )
    delivery: Dict[str, Any] = {}
    for channel, notifier_cls, channel_config in notifier_specs:
        try:
            notifier = notifier_cls(channel_config)
            if not getattr(notifier, 'enabled', False):
                continue
            delivery[channel] = bool(notifier.send(training_info))
        except Exception as exc:
            logger.error('通知渠道 %s 发送异常: %s', channel, exc)
            delivery[channel] = False
    if delivery:
        result = dict(delivery)
        result['results'] = dict(delivery)
        return result
    return delivery


def send_task_notification(config: Dict[str, Any],
                           start_time: datetime,
                           end_time: datetime,
                           method: str,
                           detail: str,
                           report: Optional[Dict[str, Any]] = None,
                           project_name: Optional[str] = None) -> Dict[str, Any]:
    """构造任务通知并发送，返回各渠道结果"""
    training_info = build_training_info(
        config=config,
        start_time=start_time,
        end_time=end_time,
        method=method,
        detail=detail,
        report=report,
        project_name=project_name,
    )
    try:
        training_monitor = build_training_monitor(config)
    except Exception as exc:
        logger.warning('构造 TrainingMonitor 失败，使用兜底通知器: %s', exc)
        return _fallback_deliver(config, training_info)
    return deliver_with_training_monitor(training_monitor, training_info)
