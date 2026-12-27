# -*- coding: utf-8 -*-
"""采样相关配置解析辅助。"""

from typing import Any


def parse_bool(value: Any, default: bool = False) -> bool:
    """宽松布尔解析，兼容 YAML 字符串与数字。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "y", "on", "enabled"):
        return True
    if text in ("false", "0", "no", "n", "off", "disabled", ""):
        return False
    return default


def effective_sample_interval(recheck_delay: float, sample_interval: float) -> float:
    """采样间隔不超过稳定窗口；窗口为 0 时无需采样。"""
    window = max(0.0, float(recheck_delay or 0.0))
    if window <= 0:
        return 0.0
    sample = float(sample_interval or 0.0)
    if sample <= 0:
        return window
    return min(sample, window)
