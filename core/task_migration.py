# -*- coding: utf-8 -*-
"""
旧版 YAML 配置迁移

旧配置迁为 default 任务，保留旧 OR 条件与目录持续规则；
旧的多卡片 __N 后缀字段拆分为独立任务，默认处于待启用（stopped）状态。
"""

import copy
import logging
import os
import re
from typing import Any, Dict, List, Optional, Set

import yaml

from core.task_config import normalize_config, to_bool
from core.task_models import TaskRecord, STATUS_STOPPED

logger = logging.getLogger(__name__)

SUFFIX_PATTERN = re.compile(r'^(?P<base>.+)__(?P<num>\d+)$')
ENABLED_PATTERN = re.compile(r'^check_.*_enabled$')
KNOWN_SECTIONS = ('monitor', 'webhook', 'generic_webhook', 'wecom', 'email')
LEGACY_RECHECK_DELAY_DEFAULTS = (
    ('check_file_enabled', 'check_file_recheck_delay', 0),
    ('check_directory_enabled', 'check_directory_recheck_delay', 20),
)
LEGACY_DIRECTORY_ONLY_CONTINUOUS_KEY = '_legacy_directory_only_continuous'


def load_legacy_yaml(path: Optional[str]) -> Optional[Dict[str, Any]]:
    """安全读取旧版 YAML 配置"""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
        if isinstance(data, dict):
            return data
        logger.warning('旧配置文件内容不是对象，跳过迁移: %s', path)
    except Exception as exc:
        logger.warning('读取旧配置失败，跳过迁移: %s (%s)', path, exc)
    return None


def _collect_suffixes(data: Dict[str, Any]) -> Set[int]:
    suffixes: Set[int] = set()
    for value in data.values():
        if isinstance(value, dict):
            for key in value.keys():
                if not isinstance(key, str):
                    continue
                match = SUFFIX_PATTERN.match(key)
                if match:
                    suffixes.add(int(match.group('num')))
    return suffixes


def _strip_suffixed_keys(section: Dict[str, Any]) -> Dict[str, Any]:
    result = {}
    for key, value in section.items():
        if isinstance(key, str) and SUFFIX_PATTERN.match(key):
            continue
        result[key] = copy.deepcopy(value)
    return result


def _apply_suffix_overrides(base_raw: Dict[str, Any],
                            original: Dict[str, Any],
                            suffix: int) -> Dict[str, Any]:
    result = copy.deepcopy(base_raw)
    suffix_text = '__{}'.format(suffix)
    for section_name, section_value in original.items():
        if not isinstance(section_value, dict):
            continue
        target = result.get(section_name)
        if not isinstance(target, dict):
            target = {}
            result[section_name] = target
        for key, value in section_value.items():
            if not isinstance(key, str) or not key.endswith(suffix_text):
                continue
            base_key = key[:-len(suffix_text)]
            if base_key:
                target[base_key] = copy.deepcopy(value)
    return result


def _legacy_continuous(monitor: Dict[str, Any]) -> bool:
    if 'continuous_mode' in monitor:
        return to_bool(monitor.get('continuous_mode'), False)
    if 'check_directory_continuous_mode' in monitor:
        return to_bool(monitor.get('check_directory_continuous_mode'), False)
    # 旧版默认目录持续开关为开启
    if to_bool(monitor.get('check_directory_enabled'), False):
        return True
    return False


def _apply_legacy_recheck_delay_defaults(monitor: Dict[str, Any]) -> None:
    for enabled_key, delay_key, legacy_default in LEGACY_RECHECK_DELAY_DEFAULTS:
        if enabled_key in monitor and delay_key not in monitor:
            monitor[delay_key] = legacy_default


def _finalize_legacy_monitor(raw: Dict[str, Any],
                             original_monitor: Dict[str, Any],
                             suffix: Optional[int] = None) -> Dict[str, Any]:
    monitor = raw.setdefault('monitor', {})
    if not isinstance(monitor, dict):
        monitor = {}
        raw['monitor'] = monitor

    if suffix is None:
        condition_mode = monitor.get('condition_mode') or 'or'
        continuous_mode = _legacy_continuous(monitor)
    else:
        suffixed_mode = original_monitor.get('condition_mode__{}'.format(suffix))
        condition_mode = suffixed_mode or 'or'
        dir_cont_key = 'check_directory_continuous_mode__{}'.format(suffix)
        if dir_cont_key in original_monitor:
            continuous_mode = to_bool(original_monitor.get(dir_cont_key), False)
        elif to_bool(monitor.get('check_directory_enabled'), False):
            continuous_mode = _legacy_continuous(monitor)
        else:
            continuous_mode = False

    monitor['condition_mode'] = condition_mode
    monitor['continuous_mode'] = continuous_mode
    _apply_legacy_recheck_delay_defaults(monitor)
    if continuous_mode:
        monitor[LEGACY_DIRECTORY_ONLY_CONTINUOUS_KEY] = True
    return raw


def _build_default_task(data: Dict[str, Any]) -> TaskRecord:
    base_raw: Dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            base_raw[key] = _strip_suffixed_keys(value)
        else:
            base_raw[key] = copy.deepcopy(value)

    original_monitor = data.get('monitor') if isinstance(data.get('monitor'), dict) else {}
    _finalize_legacy_monitor(base_raw, original_monitor)
    config = normalize_config(base_raw)
    project_name = str(config.get('monitor', {}).get('project_name') or '').strip()
    name = project_name or '默认任务'
    return TaskRecord(
        id='default',
        name=name,
        config=config,
        draft=None,
        version=1,
        status=STATUS_STOPPED,
    )


def _build_extra_task(data: Dict[str, Any], base_raw: Dict[str, Any], suffix: int) -> TaskRecord:
    original_monitor = data.get('monitor') if isinstance(data.get('monitor'), dict) else {}
    extra_raw = _apply_suffix_overrides(base_raw, data, suffix)
    extra_monitor = extra_raw.setdefault('monitor', {})
    if not isinstance(extra_monitor, dict):
        extra_monitor = {}
        extra_raw['monitor'] = extra_monitor

    # 额外卡片只启用自身带后缀的检测开关，避免继承基础卡片的检测项
    for key in list(extra_monitor.keys()):
        if ENABLED_PATTERN.match(key):
            if '{}__{}'.format(key, suffix) not in original_monitor:
                extra_monitor[key] = False

    base_project_name = ''
    if isinstance(base_raw.get('monitor'), dict):
        base_project_name = str(base_raw['monitor'].get('project_name') or '').strip()
    suffixed_name_key = 'project_name__{}'.format(suffix)
    if suffixed_name_key in original_monitor and str(original_monitor[suffixed_name_key] or '').strip():
        extra_monitor['project_name'] = str(original_monitor[suffixed_name_key]).strip()
    elif base_project_name:
        extra_monitor['project_name'] = '{} #{}'.format(base_project_name, suffix)
    else:
        extra_monitor['project_name'] = '任务 #{}'.format(suffix)

    _finalize_legacy_monitor(extra_raw, original_monitor, suffix=suffix)
    config = normalize_config(extra_raw)
    name = str(config.get('monitor', {}).get('project_name') or '任务 #{}'.format(suffix)).strip()
    return TaskRecord(
        id='default_{}'.format(suffix),
        name=name,
        config=config,
        draft=None,
        version=1,
        status=STATUS_STOPPED,
    )


def _build_tasks_from_top_level(tasks_data: Any) -> List[TaskRecord]:
    tasks: List[TaskRecord] = []
    if isinstance(tasks_data, dict):
        items = list(tasks_data.items())
        for task_id, item in items:
            if isinstance(item, dict) and isinstance(item.get('config'), dict):
                raw_config = item.get('config')
                name = item.get('name') or raw_config.get('monitor', {}).get('project_name') or task_id
                tasks.append(TaskRecord(
                    id=str(item.get('id') or task_id),
                    name=str(name),
                    config=normalize_config(raw_config),
                    draft=normalize_config(item['draft']) if isinstance(item.get('draft'), dict) else None,
                    version=int(item.get('version') or 1),
                    status=STATUS_STOPPED,
                ))
    elif isinstance(tasks_data, list):
        for index, item in enumerate(tasks_data):
            if not isinstance(item, dict):
                continue
            raw_config = item.get('config') if isinstance(item.get('config'), dict) else item
            if not isinstance(raw_config, dict) or 'monitor' not in raw_config:
                continue
            name = item.get('name') or raw_config.get('monitor', {}).get('project_name') or '任务 {}'.format(index + 1)
            tasks.append(TaskRecord(
                id=str(item.get('id') or 'default_{}'.format(index + 1)),
                name=str(name),
                config=normalize_config(raw_config),
                draft=normalize_config(item['draft']) if isinstance(item.get('draft'), dict) else None,
                version=int(item.get('version') or 1),
                status=STATUS_STOPPED,
            ))
    return tasks


def build_legacy_tasks(data: Optional[Dict[str, Any]]) -> List[TaskRecord]:
    """将旧 YAML 字典转换为任务列表"""
    if not isinstance(data, dict):
        return []

    if 'tasks' in data:
        tasks = _build_tasks_from_top_level(data.get('tasks'))
        if tasks:
            return tasks

    if not any(isinstance(data.get(section), dict) for section in KNOWN_SECTIONS):
        return []

    tasks: List[TaskRecord] = []
    try:
        default_task = _build_default_task(data)
        tasks.append(default_task)
    except Exception as exc:
        logger.warning('迁移旧默认配置失败: %s', exc)
        return []

    suffixes = _collect_suffixes(data)
    if suffixes:
        base_raw: Dict[str, Any] = {}
        for key, value in data.items():
            if isinstance(value, dict):
                base_raw[key] = _strip_suffixed_keys(value)
            else:
                base_raw[key] = copy.deepcopy(value)
        for suffix in sorted(suffixes):
            try:
                tasks.append(_build_extra_task(data, base_raw, suffix))
            except Exception as exc:
                logger.warning('迁移旧卡片 __%s 失败: %s', suffix, exc)
    return tasks
