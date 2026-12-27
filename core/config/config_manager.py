# -*- coding: utf-8 -*-
"""
配置管理模块

提供配置文件的加载、保存、合并、验证以及敏感字段脱敏功能。
"""

import os
import yaml
import json
import logging
import math
from typing import Dict, Any
from copy import deepcopy

from core.config.defaults import DEFAULT_CONFIG
from core.utils.anime_quote import body_contains_anime_quote
from core.utils.time_parser import parse_time_to_seconds

logger = logging.getLogger(__name__)

MASK_VALUE = "***"

_TRUE_STRINGS = {"true", "1", "yes", "y", "on"}
_FALSE_STRINGS = {"false", "0", "no", "n", "off", ""}

_MONITOR_BOOL_FIELDS = {
    "check_file_enabled",
    "check_file_detect_deletion",
    "check_log_enabled",
    "check_gpu_power_enabled",
    "check_directory_enabled",
    "check_directory_include_folders",
    "check_directory_detect_added",
    "check_directory_detect_removed",
    "check_directory_detect_modified",
    "check_directory_continuous_mode",
    "check_directory_merge_enabled",
    "check_directory_group_by_folder",
    "check_directory_fold_volumes",
    "continuous_mode",
    "check_http_enabled",
    "check_api_enabled",
}

_WEBHOOK_BOOL_FIELDS = {"enabled", "custom_text_enabled"}
_WECOM_BOOL_FIELDS = {"enabled", "custom_text_enabled"}
_EMAIL_BOOL_FIELDS = {"enabled", "use_ssl", "custom_text_enabled"}

_SENSITIVE_KEY_NAMES = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "auth_token",
    "api_key",
    "apikey",
    "authorization",
}

_SENSITIVE_KEY_SUFFIXES = ("_password", "_passwd", "_secret", "_token", "_api_key", "_apikey")

_SENSITIVE_URL_PATHS = {
    ("webhook", "url"),
    ("wecom", "url"),
    ("generic_webhook", "url"),
}

_SENSITIVE_HEADER_KEYWORDS = (
    "authorization",
    "token",
    "secret",
    "password",
    "cookie",
    "api-key",
    "apikey",
    "x-api-key",
    "access-key",
)

_LEGACY_RECHECK_DELAY_DEFAULTS = (
    ("check_file_enabled", "check_file_recheck_delay", 0),
    ("check_directory_enabled", "check_directory_recheck_delay", 20),
)


def _apply_legacy_recheck_delay_defaults(user_config: Any) -> Any:
    """为缺少二次检查延迟字段的旧版磁盘配置补全旧默认值。"""
    if not isinstance(user_config, dict):
        return user_config
    monitor = user_config.get("monitor")
    if not isinstance(monitor, dict):
        return user_config
    for enabled_key, delay_key, legacy_default in _LEGACY_RECHECK_DELAY_DEFAULTS:
        if enabled_key in monitor and delay_key not in monitor:
            monitor[delay_key] = legacy_default
    return user_config


def _to_bool(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True
        if lowered in _FALSE_STRINGS:
            return False
    raise ValueError(f"无法解析布尔值: {value!r}")


def _to_int(value: Any, *, minimum: int = None, maximum: int = None) -> int:
    if isinstance(value, bool):
        raise ValueError(f"无法解析整数: {value!r}")
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"无法解析整数: {value!r}")
        parsed = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("无法解析空整数")
        try:
            parsed = int(float(text))
        except ValueError as exc:
            raise ValueError(f"无法解析整数: {value!r}") from exc
        if "." in text and not float(text).is_integer():
            raise ValueError(f"无法解析整数: {value!r}")
    elif isinstance(value, int):
        parsed = value
    else:
        raise ValueError(f"无法解析整数: {value!r}")
    if minimum is not None and parsed < minimum:
        raise ValueError(f"数值不能小于 {minimum}: {parsed}")
    if maximum is not None and parsed > maximum:
        raise ValueError(f"数值不能大于 {maximum}: {parsed}")
    return parsed


def _to_float(value: Any, *, minimum: float = None) -> float:
    if isinstance(value, bool):
        raise ValueError(f"无法解析数值: {value!r}")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"无法解析数值: {value!r}") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"数值无效: {value!r}")
    if minimum is not None and parsed < minimum:
        raise ValueError(f"数值不能小于 {minimum}: {parsed}")
    return parsed


def _parse_duration(value: Any, *, allow_none: bool = False, positive: bool = False,
                    allow_zero: bool = False) -> Any:
    if allow_none and (
        value is None or (isinstance(value, str) and value.strip().lower() in ("", "none", "null"))
    ):
        return None
    if isinstance(value, bool):
        raise ValueError(f"无法解析时间值: {value!r}")

    numeric = None
    if isinstance(value, (int, float)):
        numeric = float(value)
    elif isinstance(value, str):
        text = value.strip().lower()
        candidate = text[:-1].strip() if text.endswith("s") else text
        if candidate:
            try:
                numeric = float(candidate)
            except ValueError:
                numeric = None

    if numeric is not None:
        if not math.isfinite(numeric):
            raise ValueError(f"时间值无效: {value!r}")
        if numeric < 0:
            raise ValueError(f"时间间隔不能为负数: {value!r}")
        if allow_none and numeric == 0:
            return None
        if positive and numeric <= 0:
            raise ValueError(f"时间间隔必须大于 0: {value!r}")
        return int(numeric) if numeric.is_integer() else numeric

    parsed = parse_time_to_seconds(value)
    if allow_none and parsed == 0:
        return None
    if positive and parsed <= 0:
        raise ValueError(f"时间间隔必须大于 0: {value!r}")
    if parsed < 0:
        raise ValueError(f"时间间隔不能为负数: {value!r}")
    return parsed


def normalize_monitor_sampling_fields(monitor: Dict[str, Any]) -> None:
    """规范化并校验文件稳定性检测、采样间隔与智能合并字段。"""
    if not isinstance(monitor, dict):
        raise ValueError("monitor 必须是对象")

    for field in (
        "check_directory_recheck_delay",
        "check_file_recheck_delay",
        "check_directory_merge_quiet",
        "check_directory_merge_min_interval",
    ):
        if field in monitor:
            monitor[field] = _parse_duration(monitor[field], allow_zero=True)

    for field in (
        "check_directory_sample_interval",
        "check_file_sample_interval",
        "check_directory_merge_max_wait",
    ):
        if field in monitor:
            monitor[field] = _parse_duration(monitor[field], positive=True)

    if "check_directory_fold_min" in monitor:
        monitor["check_directory_fold_min"] = _to_int(
            monitor["check_directory_fold_min"], minimum=2
        )

    merge_fields = (
        "check_directory_merge_quiet",
        "check_directory_merge_max_wait",
        "check_directory_merge_min_interval",
    )
    if not any(field in monitor for field in merge_fields):
        return

    defaults = DEFAULT_CONFIG.get("monitor", {})
    max_wait = monitor.get(
        "check_directory_merge_max_wait",
        defaults.get("check_directory_merge_max_wait"),
    )
    if max_wait is None or max_wait <= 0:
        raise ValueError("check_directory_merge_max_wait 必须大于 0")
    for child_field in (
        "check_directory_merge_quiet",
        "check_directory_merge_min_interval",
    ):
        child = monitor.get(child_field, defaults.get(child_field))
        if child is not None and child > max_wait:
            raise ValueError(
                f"{child_field} 不能大于 check_directory_merge_max_wait"
            )


def _parse_json_object(value: Any, field_name: str) -> Dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{field_name} 不是有效的 JSON 对象") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"{field_name} 必须是 JSON 对象")
        return parsed
    raise ValueError(f"{field_name} 必须是对象")


def _normalize_string_list(value: Any, field_name: str) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return [text]
        if not isinstance(parsed, list):
            return [text]
        value = parsed
    if not isinstance(value, list):
        raise ValueError(f"{field_name} 必须是列表")
    return [str(item) for item in value if item is not None]


def is_masked_value(value: Any) -> bool:
    """判断值是否为脱敏占位符"""
    return isinstance(value, str) and value == MASK_VALUE


def _is_sensitive_key(key: str) -> bool:
    lowered = str(key).lower()
    return lowered in _SENSITIVE_KEY_NAMES or lowered.endswith(_SENSITIVE_KEY_SUFFIXES)


def _is_sensitive_header(key: str) -> bool:
    lowered = str(key).lower()
    return any(keyword in lowered for keyword in _SENSITIVE_HEADER_KEYWORDS)


def _is_empty_secret(value: Any) -> bool:
    return value is None or value == ""


def _mask_tree(value: Any, path=()) -> Any:
    if isinstance(value, dict):
        result = {}
        parent_is_headers = bool(path) and str(path[-1]).lower().endswith("headers")
        for key, item in value.items():
            key_str = str(key)
            if isinstance(item, dict):
                result[key] = _mask_tree(item, path + (key_str,))
            elif isinstance(item, list):
                result[key] = [_mask_tree(entry, path + (key_str,)) for entry in item]
            else:
                sensitive = (
                    _is_sensitive_key(key_str)
                    or path + (key_str,) in _SENSITIVE_URL_PATHS
                    or (parent_is_headers and _is_sensitive_header(key_str))
                )
                if sensitive and not _is_empty_secret(item):
                    result[key] = MASK_VALUE
                else:
                    result[key] = item
        return result
    if isinstance(value, list):
        return [_mask_tree(entry, path) for entry in value]
    return value


def mask_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """返回配置副本，将密码、Token、含凭据 URL 等敏感值替换为 ***"""
    if not isinstance(config, dict):
        return config
    return _mask_tree(config)


def _restore_tree(new_value: Any, old_value: Any) -> Any:
    if is_masked_value(new_value):
        if old_value is not None and not is_masked_value(old_value):
            return deepcopy(old_value)
        return new_value
    if isinstance(new_value, dict):
        old_dict = old_value if isinstance(old_value, dict) else {}
        result = {}
        for key, item in new_value.items():
            if key in old_dict:
                result[key] = _restore_tree(item, old_dict[key])
            else:
                result[key] = _restore_tree(item, None)
        return result
    if isinstance(new_value, list):
        old_list = old_value if isinstance(old_value, list) else []
        return [
            _restore_tree(item, old_list[idx] if idx < len(old_list) else None)
            for idx, item in enumerate(new_value)
        ]
    return new_value


def restore_masked_config(new_config: Dict[str, Any], existing_config: Dict[str, Any]) -> Dict[str, Any]:
    """将提交配置中的 *** 占位符恢复为已有配置中的真实值"""
    if not isinstance(new_config, dict):
        return new_config
    return _restore_tree(deepcopy(new_config), existing_config if isinstance(existing_config, dict) else {})


class ConfigManager:
    """
    配置管理器

    负责配置文件的加载、保存、合并、验证和脱敏。

    Attributes:
        config_dir (str): 配置文件目录路径
        default_config_path (str): 默认配置文件路径
    """

    def __init__(self, config_dir: str = None):
        """
        初始化配置管理器

        Args:
            config_dir: 配置文件目录，默认为项目根目录下的 configs/
        """
        if config_dir is None:
            env_dir = os.environ.get("TASKNYA_CONFIG_DIR")
            if env_dir:
                config_dir = env_dir
            else:
                project_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
                config_dir = os.path.join(project_root, 'configs')

        self.config_dir = config_dir
        self.default_config_path = os.path.join(config_dir, 'default.yaml')

        os.makedirs(config_dir, exist_ok=True)

    def load_config(self, config_path: str = None) -> Dict[str, Any]:
        """
        加载配置文件并与默认配置合并。

        Args:
            config_path: 配置文件路径，默认为 default.yaml

        Returns:
            配置字典，如果加载失败则返回默认配置
        """
        if config_path is None:
            config_path = self.default_config_path

        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                user_config = yaml.safe_load(f)
                logger.info(f"成功加载配置文件: {config_path}")

                user_config = _apply_legacy_recheck_delay_defaults(user_config)
                merged = self.merge_config(user_config, DEFAULT_CONFIG)
                if not self.validate_config(merged):
                    logger.error(f"配置文件校验失败，使用默认配置: {config_path}")
                    return deepcopy(DEFAULT_CONFIG)
                return merged

        except FileNotFoundError:
            logger.warning(f"配置文件不存在: {config_path}，使用默认配置")
            return deepcopy(DEFAULT_CONFIG)
        except yaml.YAMLError as e:
            logger.error(f"配置文件格式错误: {str(e)}")
            return deepcopy(DEFAULT_CONFIG)
        except Exception as e:
            logger.error(f"加载配置文件失败: {str(e)}")
            return deepcopy(DEFAULT_CONFIG)

    def save_config(self, config: Dict[str, Any], filename: str = None) -> bool:
        """
        保存配置到文件

        Args:
            config: 配置字典
            filename: 文件名（不含路径），默认为 default.yaml

        Returns:
            保存是否成功
        """
        if filename is None:
            filename = 'default.yaml'

        safe_filename = os.path.basename(filename)
        if not safe_filename or safe_filename != filename:
            logger.error(f"无效的配置文件名: {filename}")
            return False

        file_path = os.path.join(self.config_dir, safe_filename)
        tmp_path = f"{file_path}.tmp"

        try:
            os.makedirs(self.config_dir, exist_ok=True)
            with open(tmp_path, 'w', encoding='utf-8') as f:
                yaml.safe_dump(config, f, allow_unicode=True, default_flow_style=False)
            os.replace(tmp_path, file_path)
            logger.info(f"配置已保存到: {file_path}")
            return True
        except Exception as e:
            logger.error(f"保存配置失败: {str(e)}")
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            return False

    @staticmethod
    def merge_config(user_config: Dict[str, Any],
                     default_config: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        合并用户配置与默认配置

        用户配置会覆盖默认配置中的对应值，
        但默认配置中存在而用户配置中不存在的值会被保留。
        """
        if default_config is None:
            default_config = DEFAULT_CONFIG

        result = deepcopy(default_config) if isinstance(default_config, dict) else {}

        if not isinstance(user_config, dict):
            return result

        for section, section_value in user_config.items():
            if isinstance(result.get(section), dict) and isinstance(section_value, dict):
                merged_section = result[section]
                for key, value in section_value.items():
                    if value is None and isinstance(merged_section.get(key), (list, dict)):
                        continue
                    merged_section[key] = deepcopy(value)
            elif section_value is None and isinstance(result.get(section), (list, dict)):
                continue
            else:
                result[section] = deepcopy(section_value)

        # 保持新旧持续模式字段一致
        monitor = result.get("monitor")
        if isinstance(monitor, dict):
            user_monitor = user_config.get("monitor") if isinstance(user_config.get("monitor"), dict) else {}
            has_new = "continuous_mode" in user_monitor
            has_old = "check_directory_continuous_mode" in user_monitor
            if has_new and not has_old:
                try:
                    monitor["check_directory_continuous_mode"] = _to_bool(monitor["continuous_mode"])
                except (ValueError, TypeError):
                    pass
            elif has_old and not has_new:
                try:
                    monitor["continuous_mode"] = _to_bool(monitor["check_directory_continuous_mode"])
                except (ValueError, TypeError):
                    pass
            elif not has_new and not has_old:
                if "continuous_mode" not in monitor and "check_directory_continuous_mode" in monitor:
                    monitor["continuous_mode"] = monitor["check_directory_continuous_mode"]
                elif "check_directory_continuous_mode" not in monitor and "continuous_mode" in monitor:
                    monitor["check_directory_continuous_mode"] = monitor["continuous_mode"]

        generic = result.get("generic_webhook")
        if isinstance(generic, dict):
            user_generic = (
                user_config.get("generic_webhook")
                if isinstance(user_config.get("generic_webhook"), dict)
                else {}
            )
            explicit_include = user_generic.get("include_anime_quote")
            has_explicit = (
                "include_anime_quote" in user_generic
                and explicit_include is not None
                and explicit_include != ""
            )
            if not has_explicit:
                if "body" in user_generic and user_generic.get("body") is not None:
                    source_body = user_generic.get("body")
                    generic["include_anime_quote"] = body_contains_anime_quote(source_body)
                elif generic.get("include_anime_quote") is None or generic.get("include_anime_quote") == "":
                    generic["include_anime_quote"] = body_contains_anime_quote(generic.get("body"))

        return result

    @staticmethod
    def validate_config(config: Dict[str, Any]) -> bool:
        """
        验证并规范化配置数据的类型。

        成功时会就地更新 config（保持对象身份），失败时返回 False。
        """
        if not isinstance(config, dict):
            logger.error("配置验证失败: 配置必须是字典")
            return False

        try:
            normalized = deepcopy(config)

            for section in ("monitor", "webhook", "generic_webhook", "wecom", "email"):
                if section in normalized:
                    if normalized[section] is None:
                        normalized[section] = {}
                    elif not isinstance(normalized[section], dict):
                        raise ValueError(f"{section} 必须是对象")

            monitor = normalized.get("monitor", {})
            if not isinstance(monitor, dict):
                raise ValueError("monitor 必须是对象")

            if "check_interval" in monitor:
                monitor["check_interval"] = _parse_duration(monitor["check_interval"], positive=True)
            if "logprint" in monitor:
                monitor["logprint"] = _parse_duration(monitor["logprint"], allow_zero=True)

            if "timeout" in monitor:
                monitor["timeout"] = _parse_duration(monitor["timeout"], allow_none=True)

            normalize_monitor_sampling_fields(monitor)

            if "check_gpu_power_threshold" in monitor:
                monitor["check_gpu_power_threshold"] = _to_float(monitor["check_gpu_power_threshold"], minimum=0)

            if "check_gpu_power_consecutive_checks" in monitor:
                monitor["check_gpu_power_consecutive_checks"] = _to_int(
                    monitor["check_gpu_power_consecutive_checks"], minimum=1
                )

            if "check_http_expected_status" in monitor:
                monitor["check_http_expected_status"] = _to_int(
                    monitor["check_http_expected_status"], minimum=100, maximum=599
                )

            if "check_http_timeout" in monitor:
                monitor["check_http_timeout"] = _to_float(monitor["check_http_timeout"], minimum=0.001)

            if "check_api_port" in monitor:
                monitor["check_api_port"] = _to_int(monitor["check_api_port"], minimum=1, maximum=65535)

            for field in list(monitor.keys()):
                if field in _MONITOR_BOOL_FIELDS or (field.startswith("check_") and field.endswith("_enabled")):
                    monitor[field] = _to_bool(monitor[field])

            has_new_continuous = "continuous_mode" in monitor
            has_old_continuous = "check_directory_continuous_mode" in monitor
            if has_new_continuous and not has_old_continuous:
                monitor["check_directory_continuous_mode"] = monitor["continuous_mode"]
            elif has_old_continuous and not has_new_continuous:
                monitor["continuous_mode"] = monitor["check_directory_continuous_mode"]
            elif has_new_continuous and has_old_continuous:
                monitor["check_directory_continuous_mode"] = monitor["continuous_mode"]

            if "condition_mode" in monitor:
                mode = str(monitor["condition_mode"]).strip().lower()
                if mode not in ("single", "or", "and"):
                    raise ValueError(f"无效的条件模式: {monitor['condition_mode']!r}")
                monitor["condition_mode"] = mode

            if "check_directory_source" in monitor:
                source = str(monitor["check_directory_source"]).strip().lower()
                if source not in ("path", "webdav"):
                    raise ValueError(f"无效的目录来源: {monitor['check_directory_source']!r}")
                monitor["check_directory_source"] = source

            if "check_log_mode" in monitor:
                log_mode = str(monitor["check_log_mode"]).strip().lower()
                if log_mode not in ("full", "incremental"):
                    raise ValueError(f"无效的日志检测模式: {monitor['check_log_mode']!r}")
                monitor["check_log_mode"] = log_mode

            if "check_gpu_power_trigger_mode" in monitor:
                trigger_mode = str(monitor["check_gpu_power_trigger_mode"]).strip().lower()
                if trigger_mode not in ("below", "above"):
                    raise ValueError(f"无效的GPU触发模式: {monitor['check_gpu_power_trigger_mode']!r}")
                monitor["check_gpu_power_trigger_mode"] = trigger_mode

            if "check_http_method" in monitor:
                method = str(monitor["check_http_method"]).strip().upper()
                if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                    raise ValueError(f"无效的 HTTP 方法: {monitor['check_http_method']!r}")
                monitor["check_http_method"] = method

            for field in ("check_log_markers", "check_directory_exclude_keywords", "check_http_expected_keywords"):
                if field in monitor:
                    monitor[field] = _normalize_string_list(monitor[field], field)

            if "check_directory_action_keywords" in monitor:
                action_keywords = monitor["check_directory_action_keywords"]
                if action_keywords is None:
                    monitor["check_directory_action_keywords"] = {}
                elif not isinstance(action_keywords, dict):
                    raise ValueError("check_directory_action_keywords 必须是对象")

            if "check_http_headers" in monitor:
                monitor["check_http_headers"] = _parse_json_object(
                    monitor["check_http_headers"], "check_http_headers"
                )

            for field in (
                "project_name",
                "check_file_path",
                "check_log_path",
                "check_directory_path",
                "webdav_url",
                "webdav_username",
                "webdav_password",
                "check_api_auth_token",
                "check_http_url",
                "check_http_body",
                "check_gpu_power_gpu_ids",
            ):
                if field in monitor and monitor[field] is not None and not isinstance(monitor[field], str):
                    monitor[field] = str(monitor[field])

            webhook = normalized.get("webhook", {})
            if webhook:
                for field in list(webhook.keys()):
                    if field in _WEBHOOK_BOOL_FIELDS or (field.startswith("include_") and not field.endswith("_title")):
                        webhook[field] = _to_bool(webhook[field])

            generic = normalized.get("generic_webhook", {})
            if generic:
                if "enabled" in generic:
                    generic["enabled"] = _to_bool(generic["enabled"])
                if "method" in generic:
                    method = str(generic["method"]).strip().upper()
                    if method not in ("POST", "PUT", "GET", "DELETE", "PATCH"):
                        raise ValueError(f"无效的通用 Webhook 方法: {generic['method']!r}")
                    generic["method"] = method
                if "style" in generic:
                    style = str(generic["style"]).strip().lower()
                    if style not in ("custom", "text", "markdown"):
                        raise ValueError(f"无效的通用 Webhook 样式: {generic['style']!r}")
                    generic["style"] = style
                if "include_anime_quote" in generic:
                    raw_include = generic["include_anime_quote"]
                    if raw_include is None or (isinstance(raw_include, str) and raw_include.strip() == ""):
                        generic["include_anime_quote"] = body_contains_anime_quote(generic.get("body"))
                    else:
                        generic["include_anime_quote"] = _to_bool(raw_include)
                elif generic:
                    generic["include_anime_quote"] = body_contains_anime_quote(generic.get("body"))
                if "max_items" in generic:
                    generic["max_items"] = _to_int(generic["max_items"], minimum=1)
                if "retry_count" in generic:
                    generic["retry_count"] = _to_int(generic["retry_count"], minimum=0, maximum=5)
                if "timeout" in generic:
                    generic["timeout"] = _to_float(generic["timeout"], minimum=0.001)
                if "headers" in generic:
                    generic["headers"] = _parse_json_object(generic["headers"], "generic_webhook.headers")
                for field in ("url", "report_url"):
                    if field in generic and generic[field] is not None and not isinstance(generic[field], str):
                        generic[field] = str(generic[field])
                if "body" in generic and generic["body"] is not None and not isinstance(generic["body"], (str, dict, list)):
                    raise ValueError("generic_webhook.body 必须是字符串或 JSON 对象")

            wecom = normalized.get("wecom", {})
            if wecom:
                for field in list(wecom.keys()):
                    if field in _WECOM_BOOL_FIELDS or (field.startswith("include_") and not field.endswith("_title")):
                        wecom[field] = _to_bool(wecom[field])
                if "msg_type" in wecom:
                    msg_type = str(wecom["msg_type"]).strip().lower()
                    if msg_type not in ("markdown", "text"):
                        raise ValueError(f"无效的企业微信消息类型: {wecom['msg_type']!r}")
                    wecom["msg_type"] = msg_type

            email = normalized.get("email", {})
            if email:
                for field in list(email.keys()):
                    if field in _EMAIL_BOOL_FIELDS or (field.startswith("include_") and not field.endswith("_title")):
                        email[field] = _to_bool(email[field])
                if "smtp_port" in email:
                    email["smtp_port"] = _to_int(email["smtp_port"], minimum=1, maximum=65535)

            config.clear()
            config.update(normalized)
            return True

        except (ValueError, TypeError, KeyError, AttributeError) as e:
            logger.error(f"配置验证失败: {str(e)}")
            return False

    def list_configs(self) -> list:
        """
        列出所有已保存的配置文件

        Returns:
            配置文件名列表
        """
        configs = []
        if os.path.exists(self.config_dir):
            for filename in os.listdir(self.config_dir):
                if filename.endswith('.yaml') or filename.endswith('.yml'):
                    configs.append(filename)
        return configs

    def list_templates(self) -> list:
        """
        列出 configs/templates/ 目录下的预设模板文件

        Returns:
            模板文件名列表（相对于 templates/ 子目录）
        """
        templates = []
        templates_dir = os.path.join(self.config_dir, 'templates')
        if os.path.exists(templates_dir):
            for filename in sorted(os.listdir(templates_dir)):
                if filename.endswith('.yaml') or filename.endswith('.yml'):
                    templates.append(filename)
        return templates
