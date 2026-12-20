# -*- coding: utf-8 -*-
"""
多任务模型与异常定义
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Optional


STATUS_STOPPED = 'stopped'
STATUS_INITIALIZING = 'initializing'
STATUS_RUNNING = 'running'
STATUS_RECHECKING = 'rechecking'
STATUS_ERROR = 'error'
STATUS_RECOVERING = 'recovering'
STATUS_STOPPING = 'stopping'
STATUS_COMPLETED = 'completed'

ALL_STATUSES = (
    STATUS_STOPPED,
    STATUS_INITIALIZING,
    STATUS_RUNNING,
    STATUS_RECHECKING,
    STATUS_ERROR,
    STATUS_RECOVERING,
    STATUS_STOPPING,
    STATUS_COMPLETED,
)

ACTIVE_STATUSES = {
    STATUS_INITIALIZING,
    STATUS_RUNNING,
    STATUS_RECHECKING,
    STATUS_ERROR,
    STATUS_RECOVERING,
    STATUS_STOPPING,
}


@dataclass
class TaskRecord:
    """任务持久化记录"""
    id: str
    name: str
    config: Dict[str, Any] = field(default_factory=dict)
    draft: Optional[Dict[str, Any]] = None
    version: int = 1
    status: str = STATUS_STOPPED
    pending_count: int = 0
    scanned_count: int = 0
    last_success: Optional[str] = None
    error: Optional[str] = None
    created_at: str = ''
    updated_at: str = ''


class TaskError(Exception):
    """任务基础异常"""


class TaskNotFoundError(TaskError):
    """任务不存在"""


class TaskValidationError(TaskError):
    """配置或参数校验失败"""


class TaskVersionConflictError(TaskError):
    """配置版本冲突"""

    def __init__(self, message: str, current_version: int):
        super().__init__(message)
        self.current_version = current_version


class TaskRebuildRequiredError(TaskError):
    """运行中的任务需要确认重建"""


class TaskAuthError(TaskError):
    """任务被动触发认证失败"""
