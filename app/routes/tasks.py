# -*- coding: utf-8 -*-
"""
多任务 API 路由

蓝图自带完整 /api/tasks 前缀，由应用入口负责注册。
"""

import logging

from flask import Blueprint, jsonify, request

from core.task_config import to_bool
from core.task_models import (
    TaskAuthError,
    TaskNotFoundError,
    TaskRebuildRequiredError,
    TaskValidationError,
    TaskVersionConflictError,
)
from core.tasks import get_service

logger = logging.getLogger(__name__)

tasks_bp = Blueprint('tasks', __name__, url_prefix='/api/tasks')

# 供其他模块探测/复用任务服务
get_task_service = get_service


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@tasks_bp.route('', methods=['GET'], strict_slashes=False)
def list_tasks():
    service = get_service()
    return jsonify({'tasks': service.list_tasks()})


@tasks_bp.route('', methods=['POST'], strict_slashes=False)
def create_task():
    data = _json_body()
    try:
        task_id = get_service().create_task(
            data.get('name'), data.get('config')
        )
        return jsonify({'id': task_id, 'status': 'success'})
    except TaskValidationError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 400
    except Exception as exc:
        logger.error('创建任务失败: %s', exc)
        return jsonify({'status': 'error', 'message': str(exc)}), 500


@tasks_bp.route('/<task_id>', methods=['GET'], strict_slashes=False)
def get_task(task_id):
    task = get_service().get_task(task_id)
    if task is None:
        return jsonify({'status': 'error', 'message': '任务不存在'}), 404
    return jsonify({'task': task})


@tasks_bp.route('/<task_id>', methods=['PUT'], strict_slashes=False)
def apply_task(task_id):
    data = _json_body()
    service = get_service()
    try:
        result = service.apply_config(
            task_id=task_id,
            name=data.get('name'),
            config=data.get('config'),
            version=data.get('version'),
            confirm=to_bool(data.get('confirm', False), False),
        )
        payload = {
            'status': 'success',
            'id': task_id,
            'version': result.get('version'),
            'rebuilt': result.get('rebuilt', False),
            'task': result.get('task'),
        }
        if result.get('error'):
            payload['message'] = result['error']
            payload['error'] = result['error']
        return jsonify(payload)
    except TaskNotFoundError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 404
    except TaskValidationError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 400
    except TaskVersionConflictError as exc:
        return jsonify({
            'status': 'error',
            'message': str(exc),
            'requires_confirmation': False,
            'version_conflict': True,
            'current_version': exc.current_version,
        }), 409
    except TaskRebuildRequiredError as exc:
        return jsonify({
            'status': 'error',
            'message': str(exc),
            'requires_confirmation': True,
        }), 409
    except Exception as exc:
        logger.error('应用任务配置失败: %s', exc)
        return jsonify({'status': 'error', 'message': str(exc)}), 500


@tasks_bp.route('/<task_id>/draft', methods=['PUT'], strict_slashes=False)
def save_task_draft(task_id):
    data = _json_body()
    service = get_service()
    try:
        task = service.save_draft(
            task_id=task_id,
            name=data.get('name'),
            config=data.get('config'),
        )
        return jsonify({
            'status': 'success',
            'id': task_id,
            'task': task,
            'draft': task.get('draft'),
        })
    except TaskNotFoundError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 404
    except TaskValidationError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 400
    except Exception as exc:
        logger.error('保存任务草稿失败: %s', exc)
        return jsonify({'status': 'error', 'message': str(exc)}), 500


@tasks_bp.route('/<task_id>/start', methods=['POST'], strict_slashes=False)
def start_task(task_id):
    service = get_service()
    try:
        task = service.start_task(task_id)
        return jsonify({
            'status': 'success',
            'id': task_id,
            'task': task,
            'task_status': task.get('status'),
            'message': '任务已启动',
        })
    except TaskNotFoundError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 404
    except TaskValidationError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 400
    except Exception as exc:
        logger.error('启动任务失败: %s', exc)
        task = service.get_task(task_id)
        return jsonify({
            'status': 'error',
            'message': str(exc),
            'task': task,
        }), 500


@tasks_bp.route('/<task_id>/stop', methods=['POST'], strict_slashes=False)
def stop_task(task_id):
    service = get_service()
    try:
        task = service.stop_task(task_id)
        return jsonify({
            'status': 'success',
            'id': task_id,
            'task': task,
            'task_status': task.get('status'),
            'message': '任务已停止',
        })
    except TaskNotFoundError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 404
    except Exception as exc:
        logger.error('停止任务失败: %s', exc)
        return jsonify({'status': 'error', 'message': str(exc)}), 500


@tasks_bp.route('/<task_id>/trigger', methods=['POST'], strict_slashes=False)
def trigger_task(task_id):
    data = _json_body()
    service = get_service()
    try:
        result = service.trigger_task(
            task_id=task_id,
            payload=data,
            headers=request.headers,
        )
        return jsonify(result)
    except TaskNotFoundError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 404
    except TaskAuthError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 401
    except Exception as exc:
        logger.error('触发任务通知失败: %s', exc)
        return jsonify({'status': 'error', 'message': str(exc)}), 500


@tasks_bp.route('/<task_id>', methods=['DELETE'], strict_slashes=False)
def delete_task(task_id):
    service = get_service()
    try:
        deleted = service.delete_task(task_id)
        if not deleted:
            return jsonify({'status': 'error', 'message': '任务不存在'}), 404
        return jsonify({'status': 'success', 'message': '任务已删除'})
    except Exception as exc:
        logger.error('删除任务失败: %s', exc)
        return jsonify({'status': 'error', 'message': str(exc)}), 500


@tasks_bp.route('/<task_id>/history', methods=['GET'], strict_slashes=False)
def get_task_history(task_id):
    service = get_service()
    try:
        history = service.get_history(task_id)
        return jsonify({'history': history})
    except TaskNotFoundError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 404
    except Exception as exc:
        logger.error('获取任务历史失败: %s', exc)
        return jsonify({'status': 'error', 'message': str(exc)}), 500
