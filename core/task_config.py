# -*- coding: utf-8 -*-
"""
任务配置处理：合并、规范化、校验、脱敏与版本差异判断
"""

import copy
import math
import re
from typing import Any, Dict, Iterable, Optional

from core.config import ConfigManager, DEFAULT_CONFIG, normalize_monitor_sampling_fields
from core.task_models import TaskValidationError
from core.utils.anime_quote import body_contains_anime_quote

try:
    from core.config import (
        mask_config as _shared_mask_config,
        restore_masked_config as _shared_restore_config,
    )
except ImportError:
    _shared_mask_config = None
    _shared_restore_config = None


MASK_VALUE = '***'

_SAFE_HEADER_NAMES = {
    'accept',
    'accept-encoding',
    'cache-control',
    'content-length',
    'content-type',
    'user-agent',
}

SENSITIVE_KEY_PARTS = (
    'password',
    'passwd',
    'secret',
    'token',
    'api_key',
    'apikey',
    'access_key',
    'private_key',
    'authorization',
    'cookie',
)

HOT_MONITOR_KEYS = {
    'project_name',
    'check_interval',
    'timeout',
    'logprint',
    'condition_mode',
    'continuous_mode',
    'recheck_delay',
    'check_recheck_delay',
    'check_api_enabled',
    'check_api_port',
    'check_api_auth_token',
    'task_id',
}

HOT_SECTIONS = {
    'webhook',
    'generic_webhook',
    'wecom',
    'email',
}

ALLOWED_CONDITION_MODES = ('single', 'or', 'and')
ALLOWED_DIRECTORY_SOURCES = ('path', 'webdav')
ALLOWED_WEBHOOK_STYLES = ('custom', 'text', 'markdown')


def is_sensitive_key(key: Any) -> bool:
    """判断配置键名是否属于敏感字段"""
    if not isinstance(key, str):
        return False
    normalized = key.strip().lower().replace('-', '_')
    return any(part in normalized for part in SENSITIVE_KEY_PARTS)


def to_bool(value: Any, default: bool = False) -> bool:
    """宽松布尔转换"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ('true', '1', 'yes', 'on', 'enabled'):
            return True
        if lowered in ('false', '0', 'no', 'off', 'disabled', ''):
            return False
    return bool(value)


def deep_merge(base: Any, override: Any) -> Any:
    """递归合并字典，列表和标量直接覆盖"""
    if isinstance(base, dict) and isinstance(override, dict):
        result = copy.deepcopy(base)
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = deep_merge(result[key], value)
            else:
                result[key] = copy.deepcopy(value)
        return result
    if override is None and isinstance(base, dict):
        return copy.deepcopy(base)
    return copy.deepcopy(override)


def mask_config(config: Any) -> Any:
    """深度脱敏配置，敏感值统一替换为 ***"""
    if _shared_mask_config is not None and isinstance(config, dict):
        return _mask_headers(_shared_mask_config(config))
    if isinstance(config, dict):
        result = {}
        for key, value in config.items():
            result[key] = _mask_value(value, is_sensitive_key(key))
        return _mask_headers(result)
    return _mask_headers(_mask_value(config, False))


def _mask_headers(value: Any) -> Any:
    """对 headers 字典中的认证类值统一脱敏，保留常见公共头"""
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            key_text = str(key)
            is_headers = key_text.strip().lower().endswith('headers')
            if is_headers and isinstance(item, dict):
                masked_headers = {}
                for header_name, header_value in item.items():
                    header_key = str(header_name).strip().lower()
                    if (
                        header_key not in _SAFE_HEADER_NAMES
                        and header_value is not None
                        and header_value != ''
                    ):
                        masked_headers[header_name] = MASK_VALUE
                    else:
                        masked_headers[header_name] = copy.deepcopy(header_value)
                result[key] = masked_headers
            elif is_headers and isinstance(item, list):
                result[key] = [
                    _mask_header_entry(entry) for entry in item
                ]
            else:
                result[key] = _mask_headers(item)
        return result
    if isinstance(value, list):
        return [_mask_headers(item) for item in value]
    return copy.deepcopy(value)


def _mask_header_entry(entry: Any) -> Any:
    if isinstance(entry, dict):
        masked = {}
        for header_name, header_value in entry.items():
            header_key = str(header_name).strip().lower()
            if (
                header_key not in _SAFE_HEADER_NAMES
                and header_value is not None
                and header_value != ''
            ):
                masked[header_name] = MASK_VALUE
            else:
                masked[header_name] = copy.deepcopy(header_value)
        return masked
    if isinstance(entry, list):
        return [_mask_header_entry(item) for item in entry]
    return copy.deepcopy(entry)


def _mask_value(value: Any, sensitive: bool) -> Any:
    if isinstance(value, dict):
        return {k: _mask_value(v, sensitive or is_sensitive_key(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_value(item, sensitive) for item in value]
    if sensitive and value is not None and value != '':
        return MASK_VALUE
    return copy.deepcopy(value)


def restore_masked_config(new_config: Any, old_config: Any) -> Any:
    """提交的 *** 敏感值按旧配置原样保留"""
    if _shared_restore_config is not None and isinstance(new_config, dict):
        return _shared_restore_config(new_config, old_config if isinstance(old_config, dict) else {})
    if isinstance(new_config, dict):
        old_dict = old_config if isinstance(old_config, dict) else {}
        result = {}
        for key, value in new_config.items():
            sensitive = is_sensitive_key(key)
            old_value = old_dict.get(key) if key in old_dict else None
            if sensitive and value == MASK_VALUE and old_value is not None:
                result[key] = copy.deepcopy(old_value)
            elif isinstance(value, (dict, list)):
                result[key] = restore_masked_config(value, old_value)
            else:
                result[key] = copy.deepcopy(value)
        return result
    if isinstance(new_config, list):
        old_list = old_config if isinstance(old_config, list) else []
        result = []
        for index, item in enumerate(new_config):
            old_item = old_list[index] if index < len(old_list) else None
            if item == MASK_VALUE and old_item is not None:
                result.append(copy.deepcopy(old_item))
            elif isinstance(item, (dict, list)):
                result.append(restore_masked_config(item, old_item))
            else:
                result.append(copy.deepcopy(item))
        return result
    if new_config == MASK_VALUE and old_config is not None:
        return copy.deepcopy(old_config)
    return copy.deepcopy(new_config)


def _parse_numeric_interval(value: Any) -> Optional[float]:
    """提取小于 1 的数值型间隔，用于支持快速测试"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if 0 < number < 1:
            return number
        return None
    if isinstance(value, str):
        text = value.strip()
        if re.match(r'^\d*\.\d+$', text):
            number = float(text)
            if 0 < number < 1:
                return number
    return None


def normalize_config(raw_config: Any,
                     base_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    规范化任务配置：
    - 与默认配置/基准配置合并
    - 补充新字段默认值
    - 保留数值型小数间隔
    - 校验字段合法性
    """
    if not isinstance(raw_config, dict):
        raise TaskValidationError('config 必须是对象')

    is_new_task = not isinstance(base_config, dict)
    base = copy.deepcopy(base_config) if isinstance(base_config, dict) else copy.deepcopy(DEFAULT_CONFIG)
    raw_monitor = raw_config.get('monitor') if isinstance(raw_config.get('monitor'), dict) else {}
    base_monitor = base.get('monitor') if isinstance(base.get('monitor'), dict) else {}
    raw_generic = raw_config.get('generic_webhook') if isinstance(raw_config.get('generic_webhook'), dict) else {}
    base_generic = base.get('generic_webhook') if isinstance(base.get('generic_webhook'), dict) else {}

    raw_has_include = (
        'include_anime_quote' in raw_generic
        and raw_generic.get('include_anime_quote') is not None
        and raw_generic.get('include_anime_quote') != ''
    )
    base_has_include = (
        not is_new_task
        and 'include_anime_quote' in base_generic
        and base_generic.get('include_anime_quote') is not None
        and base_generic.get('include_anime_quote') != ''
    )
    inferred_include = None
    if not raw_has_include and not base_has_include:
        if 'body' in raw_generic and raw_generic.get('body') is not None:
            include_source_body = raw_generic.get('body')
        elif 'body' in base_generic and base_generic.get('body') is not None:
            include_source_body = base_generic.get('body')
        else:
            include_source_body = DEFAULT_CONFIG.get('generic_webhook', {}).get('body')
        inferred_include = body_contains_anime_quote(include_source_body)

    raw_interval = raw_monitor.get('check_interval', base_monitor.get('check_interval'))
    raw_timeout = raw_monitor.get('timeout', base_monitor.get('timeout'))
    raw_file_delay = raw_monitor.get(
        'check_file_recheck_delay', base_monitor.get('check_file_recheck_delay')
    )
    raw_dir_delay = raw_monitor.get(
        'check_directory_recheck_delay', base_monitor.get('check_directory_recheck_delay')
    )
    raw_recheck = raw_monitor.get('recheck_delay', base_monitor.get('recheck_delay'))

    merged = deep_merge(base, raw_config)

    # 确保核心配置段始终为字典
    for section in ('monitor', 'webhook', 'generic_webhook', 'wecom', 'email'):
        if not isinstance(merged.get(section), dict):
            merged[section] = copy.deepcopy(DEFAULT_CONFIG.get(section, {}))

    monitor = merged['monitor']
    generic = merged['generic_webhook']
    if inferred_include is not None:
        generic['include_anime_quote'] = inferred_include

    # 新任务未显式配置文件/目录稳定期时均默认 60 秒，显式 0 保留
    for delay_key in ('check_file_recheck_delay', 'check_directory_recheck_delay'):
        raw_has_value = (
            delay_key in raw_monitor
            and raw_monitor.get(delay_key) is not None
            and raw_monitor.get(delay_key) != ''
        )
        if raw_has_value:
            continue
        if is_new_task or delay_key not in base_monitor or base_monitor.get(delay_key) in (None, ''):
            monitor[delay_key] = 60

    # 稳定性检测采样与目录智能合并字段：旧配置缺少时补齐默认值
    sampling_defaults = DEFAULT_CONFIG.get('monitor', {})
    for key in (
        'check_file_sample_interval',
        'check_directory_sample_interval',
        'check_directory_merge_enabled',
        'check_directory_merge_quiet',
        'check_directory_merge_max_wait',
        'check_directory_merge_min_interval',
        'check_directory_group_by_folder',
        'check_directory_fold_volumes',
        'check_directory_fold_min',
    ):
        if key not in monitor or monitor.get(key) in (None, ''):
            monitor[key] = copy.deepcopy(sampling_defaults.get(key))

    try:
        normalize_monitor_sampling_fields(monitor)
    except (ValueError, TypeError) as exc:
        raise TaskValidationError(f'monitor 稳定性检测/合并配置无效: {exc}') from exc

    # 条件模式：显式提交优先，其次继承基准配置，默认单条件
    if 'condition_mode' in raw_monitor:
        condition_mode = raw_monitor.get('condition_mode')
    elif 'condition_mode' in base_monitor:
        condition_mode = base_monitor.get('condition_mode')
    else:
        condition_mode = 'single'
    if isinstance(condition_mode, str):
        condition_mode = condition_mode.strip().lower()
    if condition_mode in (None, ''):
        condition_mode = 'single'
    if condition_mode not in ALLOWED_CONDITION_MODES:
        raise TaskValidationError(
            'monitor.condition_mode 必须是 single、or 或 and'
        )
    monitor['condition_mode'] = condition_mode

    # 持续模式：显式提交优先，其次继承基准配置，再兼容旧目录持续开关，默认关闭
    if 'continuous_mode' in raw_monitor:
        continuous_mode = to_bool(raw_monitor.get('continuous_mode'), False)
    elif 'continuous_mode' in base_monitor:
        continuous_mode = to_bool(base_monitor.get('continuous_mode'), False)
    elif 'check_directory_continuous_mode' in raw_monitor:
        continuous_mode = to_bool(raw_monitor.get('check_directory_continuous_mode'), False)
    else:
        continuous_mode = False
    monitor['continuous_mode'] = continuous_mode

    # 目录来源与 WebDAV 字段
    if 'check_directory_source' in raw_monitor:
        source = raw_monitor.get('check_directory_source')
    elif 'check_directory_source' in base_monitor:
        source = base_monitor.get('check_directory_source')
    else:
        source = 'path'
    if isinstance(source, str):
        source = source.strip().lower()
    if source in (None, ''):
        source = 'path'
    if source not in ALLOWED_DIRECTORY_SOURCES:
        raise TaskValidationError('monitor.check_directory_source 必须是 path 或 webdav')
    monitor['check_directory_source'] = source
    for key in ('webdav_url', 'webdav_username', 'webdav_password'):
        if key not in monitor:
            monitor[key] = ''

    # 通用 Webhook 新字段
    if 'style' in generic:
        style = generic.get('style')
    elif 'style' in base.get('generic_webhook', {}):
        style = base.get('generic_webhook', {}).get('style')
    else:
        style = 'custom'
    if isinstance(style, str):
        style = style.strip().lower()
    if style in (None, ''):
        style = 'custom'
    if style not in ALLOWED_WEBHOOK_STYLES:
        raise TaskValidationError('generic_webhook.style 必须是 custom、text 或 markdown')
    generic['style'] = style
    try:
        generic['max_items'] = int(generic.get('max_items', 10))
    except (TypeError, ValueError):
        raise TaskValidationError('generic_webhook.max_items 必须是整数')
    if generic['max_items'] < 1:
        raise TaskValidationError('generic_webhook.max_items 必须大于 0')
    if 'report_url' not in generic:
        generic['report_url'] = ''

    # 校验并解析时间/数值字段
    if not ConfigManager.validate_config(merged):
        raise TaskValidationError('配置字段格式无效')

    # 保留小于 1 秒的数值间隔，便于快速调度与测试
    monitor = merged['monitor']
    for key, raw_value in (
        ('check_interval', raw_interval),
        ('timeout', raw_timeout),
        ('check_file_recheck_delay', raw_file_delay),
        ('check_directory_recheck_delay', raw_dir_delay),
        ('recheck_delay', raw_recheck),
    ):
        numeric = _parse_numeric_interval(raw_value)
        if numeric is not None:
            monitor[key] = numeric
        elif key in ('recheck_delay',) and raw_value is not None:
            parsed = parse_seconds(raw_value, default=-1.0)
            if parsed < 0:
                raise TaskValidationError('monitor.recheck_delay 必须是数字')
            monitor[key] = parsed

    return merged


def config_requires_rebuild(old_config: Dict[str, Any],
                            new_config: Dict[str, Any]) -> bool:
    """判断配置变更是否需要重建运行中的监控器"""
    old = old_config if isinstance(old_config, dict) else {}
    new = new_config if isinstance(new_config, dict) else {}

    old_monitor = old.get('monitor') if isinstance(old.get('monitor'), dict) else {}
    new_monitor = new.get('monitor') if isinstance(new.get('monitor'), dict) else {}

    old_monitor_detection = {
        k: v for k, v in old_monitor.items() if k not in HOT_MONITOR_KEYS
    }
    new_monitor_detection = {
        k: v for k, v in new_monitor.items() if k not in HOT_MONITOR_KEYS
    }
    if old_monitor_detection != new_monitor_detection:
        return True

    top_keys = (set(old.keys()) | set(new.keys())) - HOT_SECTIONS - {'monitor'}
    for key in top_keys:
        if old.get(key) != new.get(key):
            return True
    return False


def parse_seconds(value: Any, default: float = 0.0) -> float:
    """解析间隔/延迟为秒，失败返回默认值"""
    if value is None or value == '':
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip()
    if not text:
        return default
    candidate = text[:-1].strip() if text.lower().endswith('s') else text
    try:
        numeric = float(candidate)
    except ValueError:
        numeric = None
    if numeric is not None:
        if not math.isfinite(numeric) or numeric < 0:
            return default
        return numeric
    try:
        from core.utils.time_parser import parse_time_to_seconds
        return max(0.0, float(parse_time_to_seconds(text)))
    except Exception:
        return default


def ensure_legacy_defaults(config: Dict[str, Any]) -> Dict[str, Any]:
    """为旧配置补充新的运行时字段（不覆盖已有字段）"""
    result = copy.deepcopy(config)
    monitor = result.setdefault('monitor', {})
    if 'condition_mode' not in monitor:
        monitor['condition_mode'] = 'or'
    if 'continuous_mode' not in monitor:
        monitor['continuous_mode'] = to_bool(
            monitor.get('check_directory_continuous_mode'), False
        )
    if 'check_directory_source' not in monitor:
        monitor['check_directory_source'] = 'path'
    for key in ('webdav_url', 'webdav_username', 'webdav_password'):
        monitor.setdefault(key, '')
    for key in (
        'check_file_sample_interval',
        'check_directory_sample_interval',
        'check_directory_merge_enabled',
        'check_directory_merge_quiet',
        'check_directory_merge_max_wait',
        'check_directory_merge_min_interval',
        'check_directory_group_by_folder',
        'check_directory_fold_volumes',
        'check_directory_fold_min',
    ):
        monitor.setdefault(key, copy.deepcopy(DEFAULT_CONFIG['monitor'][key]))
    generic = result.setdefault('generic_webhook', {})
    generic.setdefault('style', 'custom')
    if generic.get('include_anime_quote') is None or generic.get('include_anime_quote') == '':
        generic['include_anime_quote'] = body_contains_anime_quote(generic.get('body'))
    generic.setdefault('max_items', 10)
    generic.setdefault('report_url', '')
    return result
