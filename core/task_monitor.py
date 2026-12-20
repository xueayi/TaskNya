# -*- coding: utf-8 -*-
"""
TrainingMonitor 适配层

兼容 TrainingMonitor(config=...) 与旧版 TrainingMonitor(config_path=...) 两种构造方式，
并从 TrainingMonitor 中提取检测器列表。
"""

import copy
import inspect
import logging
import os
import tempfile
from datetime import datetime
from typing import Any, Dict, List, Optional

import yaml

from core.notifier import MessageBuilder
from core.task_config import parse_seconds
from core.utils import get_gpu_info

logger = logging.getLogger(__name__)


def resolve_training_monitor_class():
    """解析 TrainingMonitor 类，支持测试中替换 core.tasks 或 main 中的类"""
    try:
        import core.tasks as tasks_module
        override = getattr(tasks_module, 'TrainingMonitor', None)
        if override is not None:
            return override
    except Exception:
        pass

    import main as main_module
    cls = getattr(main_module, 'TrainingMonitor', None)
    if cls is None:
        raise RuntimeError('无法导入 TrainingMonitor')
    return cls


def _accepts_config_kwarg(cls) -> bool:
    try:
        signature = inspect.signature(cls.__init__)
    except (TypeError, ValueError):
        return True
    for name, parameter in signature.parameters.items():
        if name == 'self':
            continue
        if name == 'config':
            return True
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def build_training_monitor(config: Dict[str, Any]):
    """
    构造 TrainingMonitor。
    优先使用 config=完整配置字典；旧版仅支持 config_path 时写入临时 YAML 兼容。
    """
    cls = resolve_training_monitor_class()
    config_copy = copy.deepcopy(config)

    if _accepts_config_kwarg(cls):
        monitor = cls(config=config_copy)
        _restore_monitor_delays(monitor, config)
        return monitor

    fd, temp_path = tempfile.mkstemp(prefix='tasknya_task_', suffix='.yaml')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            yaml.safe_dump(
                config_copy,
                handle,
                allow_unicode=True,
                default_flow_style=False,
            )
        monitor = cls(config_path=temp_path)
        _restore_monitor_delays(monitor, config)
        return monitor
    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass


def get_monitors(training_monitor) -> List[Any]:
    """从 TrainingMonitor 中提取监控器列表"""
    manager = getattr(training_monitor, '_monitor_manager', None)
    monitors = getattr(manager, 'monitors', None) if manager is not None else None
    if monitors is None:
        monitors = getattr(training_monitor, 'monitors', None)
    if monitors is None:
        return []
    try:
        return list(monitors)
    except TypeError:
        return []


def _restore_monitor_delays(training_monitor, config: Dict[str, Any]):
    """
    共享配置校验会把小于 1 秒的复核延迟归零，
    这里按任务原始配置恢复监控器实例上的二次确认延迟。
    """
    monitor_cfg = config.get('monitor', {}) if isinstance(config, dict) else {}
    raw_file_delay = monitor_cfg.get('check_file_recheck_delay')
    raw_dir_delay = monitor_cfg.get('check_directory_recheck_delay')
    if raw_file_delay is None and raw_dir_delay is None:
        return

    resolved_config = getattr(training_monitor, 'config', None)
    if isinstance(resolved_config, dict) and isinstance(resolved_config.get('monitor'), dict):
        if raw_file_delay is not None:
            resolved_config['monitor']['check_file_recheck_delay'] = monitor_cfg.get(
                'check_file_recheck_delay'
            )
        if raw_dir_delay is not None:
            resolved_config['monitor']['check_directory_recheck_delay'] = monitor_cfg.get(
                'check_directory_recheck_delay'
            )

    for monitor in get_monitors(training_monitor):
        name = str(getattr(monitor, 'name', '') or '')
        combined = '{} {}'.format(name, type(monitor).__name__).lower()
        raw_delay = None
        if 'directory' in combined or '目录' in name:
            raw_delay = raw_dir_delay
        elif 'file' in combined or '文件' in name:
            raw_delay = raw_file_delay
        if raw_delay is None or not hasattr(monitor, 'recheck_delay'):
            continue
        delay = parse_seconds(raw_delay, default=-1.0)
        if delay >= 0:
            monitor.recheck_delay = delay


def should_include_gpu_info(config: Dict[str, Any], method: str) -> bool:
    """与旧版 main.py 保持一致的 GPU 信息包含规则"""
    monitor = config.get('monitor', {}) if isinstance(config, dict) else {}
    webhook = config.get('webhook', {}) if isinstance(config, dict) else {}
    generic = config.get('generic_webhook', {}) if isinstance(config, dict) else {}
    if method == 'GPU功耗检测':
        return True
    if monitor.get('check_gpu_power_enabled', False):
        return True
    if webhook.get('include_gpu_info', True):
        return True
    if generic.get('enabled', False):
        return True
    return False


def build_training_info(config: Dict[str, Any],
                        start_time: datetime,
                        end_time: datetime,
                        method: str,
                        detail: Optional[str] = None,
                        report: Optional[Dict[str, Any]] = None,
                        project_name: Optional[str] = None,
                        include_gpu: bool = True) -> Dict[str, Any]:
    """构建通知任务信息"""
    monitor_config = config.get('monitor', {}) if isinstance(config, dict) else {}
    webhook_config = config.get('webhook', {}) if isinstance(config, dict) else {}
    builder = MessageBuilder(webhook_config)
    resolved_name = (
        project_name
        or monitor_config.get('project_name')
        or '监控任务'
    )
    gpu_info = None
    if include_gpu and should_include_gpu_info(config, method):
        try:
            gpu_info = get_gpu_info()
        except Exception as exc:
            logger.debug('获取 GPU 信息失败: %s', exc)
            gpu_info = None
    info = builder.build_training_info(
        start_time=start_time,
        end_time=end_time,
        project_name=resolved_name,
        method=method,
        detail=detail,
        gpu_info=gpu_info,
    )
    if report:
        info['report'] = report
    return info
