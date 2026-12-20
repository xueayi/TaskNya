# -*- coding: utf-8 -*-
"""
多任务服务

提供任务 CRUD、配置版本与草稿、独立运行器调度、通知独立队列、
SQLite 历史记录以及旧 YAML 迁移。
"""

import copy
import logging
import os
import sys
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from core.task_config import (
    config_requires_rebuild,
    deep_merge,
    mask_config,
    normalize_config,
    restore_masked_config,
)
from core.task_migration import build_legacy_tasks, load_legacy_yaml
from core.task_models import (
    ACTIVE_STATUSES,
    STATUS_COMPLETED,
    STATUS_ERROR,
    STATUS_INITIALIZING,
    STATUS_RUNNING,
    STATUS_STOPPED,
    STATUS_STOPPING,
    TaskAuthError,
    TaskNotFoundError,
    TaskRebuildRequiredError,
    TaskRecord,
    TaskValidationError,
    TaskVersionConflictError,
)
from core.task_monitor import build_training_monitor
from core.task_notify import NotificationDispatcher, send_task_notification
from core.task_runner import TaskRunner, release_training_monitor
from core.task_store import TaskStore

logger = logging.getLogger(__name__)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 允许外部/测试替换 TrainingMonitor 类
TrainingMonitor = None

_service = None
_service_data_dir = None
_service_lock = threading.RLock()


def _now_str() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _resolve_data_dir() -> str:
    env_dir = os.environ.get('TASKNYA_DATA_DIR')
    if env_dir:
        return os.path.abspath(os.path.expanduser(env_dir))
    return os.path.abspath('data')


def _resolve_legacy_config_path() -> str:
    module = sys.modules.get('app.app')
    if module is not None and hasattr(module, 'DEFAULT_CONFIG_PATH'):
        return getattr(module, 'DEFAULT_CONFIG_PATH')
    package = sys.modules.get('app')
    flask_app = getattr(package, 'app', None) if package is not None else None
    if flask_app is not None and hasattr(flask_app, 'DEFAULT_CONFIG_PATH'):
        return getattr(flask_app, 'DEFAULT_CONFIG_PATH')
    config_dir = os.environ.get('TASKNYA_CONFIG_DIR') or os.path.join(PROJECT_ROOT, 'configs')
    return os.path.join(config_dir, 'default.yaml')


class TaskService:
    """多任务服务"""

    def __init__(self,
                 data_dir: str,
                 legacy_config_path: Optional[str] = None,
                 legacy_migrate: bool = True):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        if legacy_config_path is None:
            legacy_config_path = _resolve_legacy_config_path()
        self.legacy_config_path = legacy_config_path
        self.store = TaskStore(self.data_dir)
        self.dispatcher = NotificationDispatcher()
        self._lock = threading.RLock()
        self._tasks: Dict[str, TaskRecord] = {}
        self._runners: Dict[str, TaskRunner] = {}
        self._generations: Dict[str, int] = {}
        self._closed = False
        self._load_tasks()
        if legacy_migrate:
            self._migrate_legacy()

    # ------------------------------------------------------------------
    # 初始化与迁移
    # ------------------------------------------------------------------
    def _load_tasks(self):
        with self._lock:
            for record in self.store.load_tasks():
                if record.status in ACTIVE_STATUSES:
                    record.status = STATUS_STOPPED
                    record.pending_count = 0
                    self.store.update_task(record)
                self._tasks[record.id] = record
                self._generations[record.id] = 0

    def _migrate_legacy(self):
        try:
            if self.store.get_meta('legacy_migrated') == '1':
                return
            data = load_legacy_yaml(self.legacy_config_path)
            if data is None:
                return
            records = build_legacy_tasks(data)
            if not records:
                return
            created = 0
            with self._lock:
                for record in records:
                    if record.id in self._tasks:
                        continue
                    if self.store.get_task(record.id) is not None:
                        continue
                    record.created_at = _now_str()
                    record.updated_at = record.created_at
                    record.status = STATUS_STOPPED
                    self.store.insert_task(record)
                    self._tasks[record.id] = record
                    self._generations.setdefault(record.id, 0)
                    created += 1
                self.store.set_meta('legacy_migrated', '1')
            logger.info('旧配置迁移完成，共创建 %s 个任务', created)
        except Exception as exc:
            logger.warning('旧配置迁移失败: %s', exc)

    # ------------------------------------------------------------------
    # 序列化辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _mask_task(record: TaskRecord) -> Dict[str, Any]:
        return {
            'id': record.id,
            'name': record.name,
            'status': record.status,
            'config': mask_config(record.config),
            'draft': mask_config(record.draft) if record.draft is not None else None,
            'version': int(record.version),
            'pending_count': int(record.pending_count or 0),
            'scanned_count': int(record.scanned_count or 0),
            'last_success': record.last_success,
            'error': record.error,
        }

    def _get_record_locked(self, task_id: str) -> TaskRecord:
        record = self._tasks.get(task_id)
        if record is None:
            raise TaskNotFoundError('任务不存在: {}'.format(task_id))
        return record

    def _is_active_locked(self, task_id: str) -> bool:
        runner = self._runners.get(task_id)
        return runner is not None and runner.is_alive()

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._mask_task(record) for record in self._tasks.values()]

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return None
            return self._mask_task(record)

    def get_task_name(self, task_id: str) -> Optional[str]:
        with self._lock:
            record = self._tasks.get(task_id)
            return record.name if record is not None else None

    def get_raw_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        """返回未脱敏的任务记录（供内部或其他模块使用）"""
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return None
            return copy.deepcopy({
                'id': record.id,
                'name': record.name,
                'status': record.status,
                'config': record.config,
                'draft': record.draft,
                'version': record.version,
                'pending_count': record.pending_count,
                'scanned_count': record.scanned_count,
                'last_success': record.last_success,
                'error': record.error,
            })

    def has_active_tasks(self) -> bool:
        """是否存在活动中的任务（供旧版监控冲突检测）"""
        with self._lock:
            for task_id, record in self._tasks.items():
                runner = self._runners.get(task_id)
                if runner is not None and runner.is_alive():
                    return True
                if record.status in (STATUS_INITIALIZING, STATUS_RUNNING, 'rechecking', 'recovering', STATUS_STOPPING):
                    return True
        return False

    def has_running_tasks(self) -> bool:
        return self.has_active_tasks()

    def any_running(self) -> bool:
        return self.has_active_tasks()

    def get_history(self, task_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            self._get_record_locked(task_id)
        return self.store.list_history(task_id)

    # ------------------------------------------------------------------
    # 创建、草稿与应用配置
    # ------------------------------------------------------------------
    def create_task(self, name: Any, config: Any) -> str:
        normalized = normalize_config(config)
        task_name = str(name).strip() if isinstance(name, str) else ''
        if not task_name:
            task_name = str(normalized.get('monitor', {}).get('project_name') or '').strip()
        if not task_name:
            task_name = '未命名任务'

        with self._lock:
            task_id = uuid.uuid4().hex[:12]
            while task_id in self._tasks:
                task_id = uuid.uuid4().hex[:12]
            now = _now_str()
            record = TaskRecord(
                id=task_id,
                name=task_name,
                config=normalized,
                draft=None,
                version=1,
                status=STATUS_STOPPED,
                pending_count=0,
                scanned_count=0,
                last_success=None,
                error=None,
                created_at=now,
                updated_at=now,
            )
            self.store.insert_task(record)
            self._tasks[task_id] = record
            self._generations[task_id] = 0
        return task_id

    def save_draft(self, task_id: str, name: Any = None, config: Any = None) -> Dict[str, Any]:
        if not isinstance(config, dict):
            raise TaskValidationError('config 必须是对象')
        with self._lock:
            record = self._get_record_locked(task_id)
            base_for_merge = record.draft if isinstance(record.draft, dict) else record.config
            merged = deep_merge(base_for_merge, config)
            old_for_restore = deep_merge(record.config, record.draft or {})
            restored = restore_masked_config(merged, old_for_restore)
            normalized = normalize_config(restored, base_config=record.config)
            record.draft = normalized
            self.store.update_task(record)
            return self._mask_task(record)

    def apply_config(self,
                     task_id: str,
                     name: Any = None,
                     config: Any = None,
                     version: Any = None,
                     confirm: bool = False) -> Dict[str, Any]:
        with self._lock:
            record = self._get_record_locked(task_id)
            if version is not None:
                try:
                    provided_version = int(version)
                except (TypeError, ValueError):
                    raise TaskValidationError('version 必须是整数')
                if provided_version != int(record.version):
                    raise TaskVersionConflictError(
                        '配置版本冲突，请刷新后重试',
                        int(record.version),
                    )
            if config is None:
                if record.draft is not None:
                    config = record.draft
                else:
                    raise TaskValidationError('config 不能为空')
            if not isinstance(config, dict):
                raise TaskValidationError('config 必须是对象')

            old_for_restore = deep_merge(record.config, record.draft or {})
            merged = deep_merge(record.config, config)
            restored = restore_masked_config(merged, old_for_restore)
            new_config = normalize_config(restored, base_config=record.config)

            requires_rebuild = config_requires_rebuild(record.config, new_config)
            active = self._is_active_locked(task_id)
            if active and requires_rebuild and not confirm:
                raise TaskRebuildRequiredError(
                    '配置变更需要重建运行中的监控任务，请确认后重试'
                )

            new_name = record.name
            if isinstance(name, str) and name.strip():
                new_name = name.strip()

            rebuild = active and requires_rebuild
            old_snapshot = {
                'name': record.name,
                'config': copy.deepcopy(record.config),
                'draft': copy.deepcopy(record.draft),
                'version': int(record.version),
                'status': record.status,
                'pending_count': int(record.pending_count or 0),
                'scanned_count': int(record.scanned_count or 0),
                'last_success': record.last_success,
                'error': record.error,
            }

        prebuilt_monitor = None
        if rebuild:
            runtime_config = copy.deepcopy(new_config)
            runtime_config.setdefault('monitor', {})['task_id'] = task_id
            try:
                prebuilt_monitor = build_training_monitor(runtime_config)
            except Exception as exc:
                launch_error = str(exc)
                logger.error('重建任务 %s 失败，配置已回滚: %s', task_id, exc)
                with self._lock:
                    record = self._tasks.get(task_id)
                    if record is None:
                        raise TaskNotFoundError('任务不存在: {}'.format(task_id))
                    record.error = launch_error
                    self.store.update_task(record)
                    return {
                        'task': self._mask_task(record),
                        'rebuilt': False,
                        'version': int(record.version),
                        'error': launch_error,
                    }

        provider = None
        new_version = None
        with self._lock:
            record = self._get_record_locked(task_id)
            record.name = new_name
            record.config = new_config
            record.version = int(record.version) + 1
            new_version = int(record.version)
            record.draft = None
            record.updated_at = _now_str()
            if rebuild:
                self._generations[task_id] = self._generations.get(task_id, 0) + 1
                provider = self._runners.pop(task_id, None)
                record.status = STATUS_INITIALIZING
            else:
                record.error = None
            self.store.update_task(record)
            self.store.save_config_version(record)

        if provider is not None:
            provider.stop(timeout=5.0)

        launch_error = None
        if rebuild:
            monitor_for_launch = prebuilt_monitor
            prebuilt_monitor = None
            try:
                launched = self._launch_runner(
                    task_id, prebuilt_monitor=monitor_for_launch
                )
                if not launched:
                    raise RuntimeError('任务启动被中断')
            except Exception as exc:
                launch_error = str(exc)
                logger.error('重建任务 %s 失败: %s', task_id, exc)
                if monitor_for_launch is not None:
                    try:
                        release_training_monitor(monitor_for_launch)
                    except Exception:
                        pass
                bad_runner = None
                with self._lock:
                    record = self._tasks.get(task_id)
                    if record is not None:
                        record.name = old_snapshot['name']
                        record.config = old_snapshot['config']
                        record.draft = old_snapshot['draft']
                        record.version = old_snapshot['version']
                        record.status = old_snapshot['status']
                        record.pending_count = old_snapshot['pending_count']
                        record.scanned_count = old_snapshot['scanned_count']
                        record.last_success = old_snapshot['last_success']
                        record.updated_at = _now_str()
                        self._generations[task_id] = self._generations.get(task_id, 0) + 1
                        bad_runner = self._runners.pop(task_id, None)
                        self.store.update_task(record)
                        if new_version is not None:
                            self.store.delete_config_version(task_id, new_version)
                if bad_runner is not None:
                    try:
                        bad_runner.stop(timeout=2.0)
                    except Exception:
                        pass
                if active:
                    try:
                        self._launch_runner(task_id)
                    except Exception as exc2:
                        logger.error('回滚旧配置后重启任务 %s 失败: %s', task_id, exc2)
                        with self._lock:
                            record = self._tasks.get(task_id)
                            if record is not None:
                                record.status = STATUS_ERROR
                                record.error = launch_error
                                self.store.update_task(record)

        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                raise TaskNotFoundError('任务不存在: {}'.format(task_id))
            result = {
                'task': self._mask_task(record),
                'rebuilt': bool(rebuild and not launch_error),
                'version': int(record.version),
            }
            if launch_error:
                result['error'] = launch_error
            return result

    # ------------------------------------------------------------------
    # 运行控制
    # ------------------------------------------------------------------
    def _launch_runner(self, task_id: str, prebuilt_monitor: Any = None) -> bool:
        with self._lock:
            record = self._get_record_locked(task_id)
            generation = self._generations.get(task_id, 0) + 1
            self._generations[task_id] = generation
            record.status = STATUS_INITIALIZING
            record.pending_count = 0
            record.scanned_count = 0
            record.error = None
            self.store.update_task(record)
            config_snapshot = copy.deepcopy(record.config)
            task_name = record.name

        runtime_config = copy.deepcopy(config_snapshot)
        runtime_config.setdefault('monitor', {})['task_id'] = task_id
        training_monitor = prebuilt_monitor
        runner = None
        try:
            if training_monitor is None:
                training_monitor = build_training_monitor(runtime_config)
            runner = TaskRunner(
                service=self,
                task_id=task_id,
                generation=generation,
                training_monitor=training_monitor,
                config=config_snapshot,
                task_name=task_name,
            )
            with self._lock:
                record = self._tasks.get(task_id)
                if record is None or self._generations.get(task_id) != generation:
                    release_training_monitor(training_monitor)
                    return False
                self._runners[task_id] = runner
                record.status = STATUS_INITIALIZING
                record.error = None
                self.store.update_task(record)
            runner.start()
            return True
        except Exception as exc:
            try:
                release_training_monitor(training_monitor)
            except Exception:
                pass
            with self._lock:
                record = self._tasks.get(task_id)
                if record is not None and self._generations.get(task_id) == generation:
                    record.status = STATUS_ERROR
                    record.error = str(exc)
                    self.store.update_task(record)
                existing = self._runners.get(task_id)
                if existing is not None and existing is runner:
                    self._runners.pop(task_id, None)
            raise

    def start_task(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            record = self._get_record_locked(task_id)
            checker = self._runners.get(task_id)
            if checker is not None and checker.is_alive():
                return self._mask_task(record)
            if self._closed:
                raise TaskValidationError('任务服务已关闭')
        self._launch_runner(task_id)
        with self._lock:
            return self._mask_task(self._get_record_locked(task_id))

    def stop_task(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            record = self._get_record_locked(task_id)
            runner = self._runners.pop(task_id, None)
            self._generations[task_id] = self._generations.get(task_id, 0) + 1
            record.status = STATUS_STOPPING
            self.store.update_task(record)

        if runner is not None:
            runner.stop(timeout=5.0)

        with self._lock:
            record = self._get_record_locked(task_id)
            record.status = STATUS_STOPPED
            record.error = None
            self.store.update_task(record)
            return self._mask_task(record)

    def delete_task(self, task_id: str) -> bool:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return False
            runner = self._runners.pop(task_id, None)
            self._generations[task_id] = self._generations.get(task_id, 0) + 1
            self._tasks.pop(task_id, None)
            self.store.delete_task(task_id)

        if runner is not None:
            runner.stop(timeout=5.0)
        return True

    # ------------------------------------------------------------------
    # 触发通知
    # ------------------------------------------------------------------
    def trigger_task(self,
                     task_id: str,
                     payload: Any = None,
                     headers: Any = None) -> Dict[str, Any]:
        body = payload if isinstance(payload, dict) else {}
        condition_method = str(body.get('method') or 'API触发')
        condition_detail = str(
            body.get('message') or body.get('detail') or 'API触发'
        )
        runner = None
        with self._lock:
            record = self._get_record_locked(task_id)
            monitor_cfg = record.config.get('monitor', {})
            auth_token = monitor_cfg.get('check_api_auth_token', '') or ''
            if auth_token:
                auth_header = ''
                if hasattr(headers, 'get'):
                    auth_header = headers.get('Authorization', '') or ''
                if auth_header != 'Bearer {}'.format(auth_token):
                    raise TaskAuthError('认证失败')
            config_snapshot = copy.deepcopy(record.config)
            task_name = record.name
            now = datetime.now()
            timestamp = now.strftime('%Y-%m-%d %H:%M:%S')
            method = str(body.get('method') or '手动触发')
            detail = body.get('message') or body.get('detail') or '手动触发通知'
            detail = str(detail)
            project_name = body.get('project_name') or monitor_cfg.get('project_name') or task_name
            runner = self._runners.get(task_id)

        api_event_recorded = False
        if runner is not None and runner.is_alive():
            try:
                api_event_recorded = runner.note_api_event(
                    condition_method, condition_detail
                )
            except Exception as exc:
                logger.debug('注入 API 条件事件失败: %s', exc)

        if api_event_recorded:
            return {
                'status': 'success',
                'message': 'API 条件事件已记录',
                'results': {},
                'delivery': {},
                'history_id': None,
            }

        with self._lock:
            record = self._get_record_locked(task_id)
            history_id = self.store.add_history(
                task_id, timestamp, method, detail, None, {}
            )
            record.last_success = timestamp
            self.store.update_task(record)

        future = self._submit_notification(
            task_id=task_id,
            config=config_snapshot,
            start_time=now,
            end_time=now,
            method=method,
            detail=detail,
            report=None,
            project_name=str(project_name),
            history_id=history_id,
        )
        delivery: Dict[str, Any]
        try:
            delivery = future.result(timeout=60)
        except Exception as exc:
            logger.error('等待通知发送结果超时或异常: %s', exc)
            delivery = {'pending': True}
        return {
            'status': 'success',
            'message': '通知已触发',
            'results': delivery,
            'delivery': delivery,
            'history_id': history_id,
        }

    def _submit_notification(self,
                             config: Dict[str, Any],
                             start_time: datetime,
                             end_time: datetime,
                             method: str,
                             detail: str,
                             report: Any,
                             project_name: Optional[str],
                             history_id: Optional[int],
                             task_id: Optional[str] = None):
        config_snapshot = copy.deepcopy(config if isinstance(config, dict) else {})
        if task_id:
            config_snapshot.setdefault('monitor', {})['task_id'] = task_id

        def job():
            try:
                delivery = send_task_notification(
                    config=config_snapshot,
                    start_time=start_time,
                    end_time=end_time,
                    method=method,
                    detail=detail,
                    report=report,
                    project_name=project_name,
                )
            except Exception as exc:
                logger.exception('任务通知发送异常: %s', exc)
                delivery = {'error': str(exc)}
            if history_id is not None:
                try:
                    self.store.update_history_delivery(history_id, delivery)
                except Exception as exc:
                    logger.debug('更新通知结果失败: %s', exc)
            return delivery

        return self.dispatcher.submit(job)

    def enqueue_notification(self,
                             config: Dict[str, Any],
                             start_time: datetime,
                             end_time: datetime,
                             method: str,
                             detail: str,
                             report: Any,
                             project_name: Optional[str],
                             history_id: Optional[int],
                             task_id: Optional[str] = None):
        try:
            self._submit_notification(
                task_id=task_id,
                config=config,
                start_time=start_time,
                end_time=end_time,
                method=method,
                detail=detail,
                report=report,
                project_name=project_name,
                history_id=history_id,
            )
        except Exception as exc:
            logger.error('提交通知队列失败: %s', exc)

    # ------------------------------------------------------------------
    # 运行器回调
    # ------------------------------------------------------------------
    def get_runner_config(self, task_id: str, generation: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._closed or self._generations.get(task_id) != generation:
                return None
            record = self._tasks.get(task_id)
            if record is None:
                return None
            return copy.deepcopy(record.config)

    def is_generation_active(self, task_id: str, generation: int) -> bool:
        with self._lock:
            return (not self._closed
                    and task_id in self._tasks
                    and self._generations.get(task_id) == generation)

    def record_detection_trigger(self,
                                 task_id: str,
                                 generation: int,
                                 timestamp: str,
                                 method: str,
                                 detail: str,
                                 report: Any) -> Optional[int]:
        with self._lock:
            if self._generations.get(task_id) != generation:
                return None
            record = self._tasks.get(task_id)
            if record is None:
                return None
            history_id = self.store.add_history(
                task_id, timestamp, method, detail, report, {}
            )
            record.last_success = timestamp
            self.store.update_task(record)
            return history_id

    def update_runtime(self, task_id: str, generation: int, **fields):
        allowed = ('status', 'pending_count', 'scanned_count', 'last_success', 'error')
        with self._lock:
            if self._closed or self._generations.get(task_id) != generation:
                return
            record = self._tasks.get(task_id)
            if record is None:
                return
            changed = False
            for key in allowed:
                if key not in fields:
                    continue
                value = fields[key]
                if getattr(record, key) != value:
                    setattr(record, key, value)
                    changed = True
            if changed:
                self.store.update_task(record)

    def runner_finished(self, task_id: str, generation: int):
        with self._lock:
            if self._generations.get(task_id) == generation:
                self._runners.pop(task_id, None)

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def shutdown(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            runners = list(self._runners.values())
            self._runners.clear()
            for task_id in list(self._generations.keys()):
                self._generations[task_id] = self._generations.get(task_id, 0) + 1
        for runner in runners:
            try:
                runner.stop(timeout=2.0)
            except Exception:
                pass
        self.dispatcher.shutdown(wait=False)


def get_service(data_dir: Optional[str] = None,
                legacy_config_path: Optional[str] = None) -> TaskService:
    """
    获取全局任务服务实例。

    默认数据目录读取环境变量 TASKNYA_DATA_DIR，未设置时使用 data。
    """
    global _service, _service_data_dir
    target_dir = os.path.abspath(data_dir) if data_dir else _resolve_data_dir()
    explicit_legacy = (
        os.path.abspath(legacy_config_path) if legacy_config_path else legacy_config_path
    )

    with _service_lock:
        if _service is not None:
            same_dir = _service_data_dir == target_dir
            same_legacy = (
                explicit_legacy is None
                or _service.legacy_config_path == explicit_legacy
            )
            if same_dir and same_legacy:
                return _service
            try:
                _service.shutdown()
            except Exception:
                pass
            _service = None
            _service_data_dir = None

        _service = TaskService(target_dir, legacy_config_path=explicit_legacy)
        _service_data_dir = target_dir
        return _service


def reset_service():
    """关闭并清理全局任务服务（主要供测试使用）"""
    global _service, _service_data_dir
    with _service_lock:
        if _service is not None:
            try:
                _service.shutdown()
            except Exception:
                pass
        _service = None
        _service_data_dir = None
