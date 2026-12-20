# -*- coding: utf-8 -*-
"""
多任务 API 路由

蓝图自带完整 /api/tasks 前缀，由应用入口负责注册。
"""

import copy
import contextvars
import json
import logging
import re

from flask import Blueprint, jsonify, request

from core.notifier import (
    EmailNotifier,
    GenericWebhookNotifier,
    WebhookNotifier,
    WeComNotifier,
)
from core.task_config import (
    deep_merge,
    is_sensitive_key,
    restore_masked_config,
    to_bool,
)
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

_TEST_CHANNELS = ('webhook', 'generic_webhook', 'email', 'wecom')
_TEST_CHANNEL_NAMES = {
    'webhook': '飞书 Webhook',
    'generic_webhook': '通用 Webhook',
    'email': '邮件',
    'wecom': '企业微信',
}
_TEST_CHANNEL_NOTIFIERS = {
    'webhook': WebhookNotifier,
    'generic_webhook': GenericWebhookNotifier,
    'email': EmailNotifier,
    'wecom': WeComNotifier,
}
_MASK_VALUE = '***'
_TEST_PUSH_LABEL = '【测试推送】'
_TEST_LOG_REDACTION = contextvars.ContextVar('tasknya_test_notification_log_redaction', default=None)


class _TestNotificationLogFilter(logging.Filter):
    """测试推送期间隐藏错误详情并脱敏日志中的配置值。"""

    def filter(self, record):
        redactor = _TEST_LOG_REDACTION.get()
        if redactor is None:
            return True
        if record.levelno >= logging.WARNING:
            record.msg = '测试推送通知发送失败（错误详情已隐藏）'
            record.args = ()
            return True
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        record.msg = redactor(message)
        record.args = ()
        return True


_TEST_NOTIFICATION_LOG_FILTER = _TestNotificationLogFilter()
for _logger_name in (
    'core.notifier.webhook_notifier',
    'core.notifier.generic_webhook_notifier',
    'core.notifier.email_notifier',
    'core.notifier.wecom_notifier',
    'core.notifier.message_builder',
    'app.routes.tasks',
    'app.routes.preview',
):
    logging.getLogger(_logger_name).addFilter(_TEST_NOTIFICATION_LOG_FILTER)


def _has_text(value):
    return isinstance(value, str) and bool(value.strip())


def _text_lower(value):
    return str(value or '').strip().lower()


def _normalize_port(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return '465'
    return str(value).strip()


def _saved_task_baseline(raw_task):
    """表单对应的已保存基线：优先草稿，其次已应用配置。"""
    saved = raw_task.get('config') if isinstance(raw_task, dict) else {}
    saved = saved if isinstance(saved, dict) else {}
    draft = raw_task.get('draft') if isinstance(raw_task, dict) else None
    if isinstance(draft, dict):
        if isinstance(draft.get('config'), dict) and not isinstance(draft.get('monitor'), dict):
            draft = draft.get('config')
        if isinstance(draft, dict):
            return deep_merge(saved, draft)
    return copy.deepcopy(saved)


def _destinations_match(channel, submitted, saved):
    """判断表单中的发送目的地是否与该任务已保存配置一致。"""
    if not isinstance(submitted, dict) or not isinstance(saved, dict):
        return False
    if channel in ('webhook', 'wecom', 'generic_webhook'):
        saved_url = saved.get('url')
        if not _has_text(saved_url):
            return False
        new_url = submitted.get('url')
        if new_url == _MASK_VALUE:
            return True
        return _has_text(new_url) and new_url.strip() == saved_url.strip()
    if channel == 'email':
        saved_server = _text_lower(saved.get('smtp_server'))
        if not saved_server or _text_lower(submitted.get('smtp_server')) != saved_server:
            return False
        if _normalize_port(submitted.get('smtp_port')) != _normalize_port(saved.get('smtp_port')):
            return False
        if _text_lower(submitted.get('smtp_user')) != _text_lower(saved.get('smtp_user')):
            return False
        return True
    return False


def _clear_masked_values(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if item == _MASK_VALUE:
                continue
            result[key] = _clear_masked_values(item)
        return result
    if isinstance(value, list):
        return [
            _clear_masked_values(item)
            for item in value
            if item != _MASK_VALUE
        ]
    if value == _MASK_VALUE:
        return ''
    return copy.deepcopy(value)


def _drop_unresolved_sensitive_masks(value, in_headers=False):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            key_text = str(key)
            headers_here = in_headers or key_text.lower().endswith('headers')
            if item == _MASK_VALUE and (
                headers_here
                or is_sensitive_key(key_text)
                or key_text.lower() == 'url'
            ):
                if key_text.lower() == 'url':
                    result[key] = ''
                continue
            result[key] = _drop_unresolved_sensitive_masks(item, headers_here)
        return result
    if isinstance(value, list):
        return [_drop_unresolved_sensitive_masks(item, in_headers) for item in value]
    return value


def _resolve_test_channel_config(channel, form_config, saved_config):
    submitted = form_config.get(channel) if isinstance(form_config, dict) else None
    saved = saved_config.get(channel) if isinstance(saved_config, dict) else None
    saved = saved if isinstance(saved, dict) else {}
    if not isinstance(submitted, dict) or not submitted:
        channel_config = copy.deepcopy(saved)
    else:
        channel_config = copy.deepcopy(submitted)
        if saved and _destinations_match(channel, channel_config, saved):
            channel_config = restore_masked_config(channel_config, saved)
        else:
            channel_config = _clear_masked_values(channel_config)
    channel_config = _drop_unresolved_sensitive_masks(channel_config)
    if not isinstance(channel_config, dict):
        channel_config = {}
    channel_config['enabled'] = True
    channel_config['retry_count'] = 0
    return channel_config


def _missing_test_channel_config(channel, channel_config):
    missing = []
    if channel in ('webhook', 'generic_webhook', 'wecom'):
        if not _has_text(channel_config.get('url')):
            missing.append('Webhook URL')
    elif channel == 'email':
        if not _has_text(channel_config.get('smtp_server')):
            missing.append('SMTP 服务器')
        if not _has_text(channel_config.get('smtp_user')):
            missing.append('SMTP 用户名')
        if not _has_text(channel_config.get('recipient')):
            missing.append('收件人')
    return missing


def _collect_log_secrets(*configs):
    secrets = set()

    def collect(value):
        if isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, str):
            stripped = value.strip()
            if len(stripped) >= 3:
                secrets.add(stripped)
                secrets.add(value)

    for config in configs:
        collect(config)
    return sorted(secrets, key=len, reverse=True)


def _build_log_redactor(secrets):
    def redact(message):
        text = str(message)
        for secret in secrets:
            if secret:
                text = text.replace(secret, _MASK_VALUE)
        text = re.sub(r'https?://[^\s\'"<>]+', '[已隐藏地址]', text)
        text = re.sub(
            r'(?i)(authorization|token|secret|password|passwd|api[_-]?key|key)\s*[:=]\s*[^\s,;]+',
            r'\1=' + _MASK_VALUE,
            text,
        )
        return text

    return redact


class _RedactTestNotificationLogs:
    def __init__(self, secrets):
        self.redactor = _build_log_redactor(secrets)
        self.token = None
        self.handlers = []

    def __enter__(self):
        self.token = _TEST_LOG_REDACTION.set(self.redactor)
        for handler in list(logging.getLogger().handlers):
            if _TEST_NOTIFICATION_LOG_FILTER not in handler.filters:
                handler.addFilter(_TEST_NOTIFICATION_LOG_FILTER)
                self.handlers.append(handler)
        return self

    def __exit__(self, exc_type, exc, tb):
        for handler in self.handlers:
            try:
                handler.removeFilter(_TEST_NOTIFICATION_LOG_FILTER)
            except Exception:
                pass
        if self.token is not None:
            _TEST_LOG_REDACTION.reset(self.token)
        return False


def _build_test_training_info(form_config, saved_config):
    from app.routes.preview import build_preview_training_info

    preview_config = deep_merge(saved_config, form_config) if form_config else copy.deepcopy(saved_config)
    training_info = build_preview_training_info(preview_config)
    project_name = str(training_info.get('project_name') or '示例项目')
    if '测试推送' not in project_name:
        training_info['project_name'] = '【测试推送】' + project_name
    training_info['method'] = '测试推送'
    training_info['detail'] = '测试推送：使用当前表单配置与预览数据发送，非真实任务触发'
    report = training_info.get('report')
    if isinstance(report, dict):
        summary = str(report.get('summary') or '').strip()
        if '测试推送' not in summary:
            report['summary'] = (
                '测试推送（预览数据）：' + summary
                if summary else '测试推送（预览数据）'
            )
    return training_info


def _ensure_test_push_marker(channel, notifier):
    """确保各种样式最终发送的正文都明确标注测试推送。"""
    if channel == 'webhook':
        original = notifier._build_content

        def build_content(training_info, fetch_anime_quote=True):
            content = original(training_info, fetch_anime_quote=fetch_anime_quote)
            if '测试推送' in str(content):
                return content
            return (_TEST_PUSH_LABEL + '\n' + str(content)) if content else _TEST_PUSH_LABEL

        notifier._build_content = build_content
    elif channel == 'wecom':
        original = notifier._build_content

        def build_content(training_info, fetch_anime_quote=True):
            content = original(training_info, fetch_anime_quote=fetch_anime_quote)
            if '测试推送' in str(content):
                return content
            return (_TEST_PUSH_LABEL + '\n' + str(content)) if content else _TEST_PUSH_LABEL

        notifier._build_content = build_content
    elif channel == 'email':
        original = notifier._build_email_content

        def build_email_content(training_info, fetch_anime_quote=True):
            content = original(training_info, fetch_anime_quote=fetch_anime_quote)
            if '测试推送' in str(content):
                return content
            marker_html = '<p>【测试推送】使用当前表单配置与预览数据发送，非真实任务触发</p>'
            lowered = str(content).lower()
            index = lowered.rfind('</body>')
            if index >= 0:
                return str(content)[:index] + marker_html + str(content)[index:]
            return marker_html + str(content)

        notifier._build_email_content = build_email_content
    elif channel == 'generic_webhook':
        original = notifier.build_body

        def build_body(training_info, fetch_anime_quote=True):
            raw_body = original(training_info, fetch_anime_quote=fetch_anime_quote)
            try:
                payload = json.loads(raw_body)
            except (TypeError, ValueError):
                return raw_body
            if isinstance(payload, dict) and isinstance(payload.get('content'), str):
                content = payload.get('content')
                if '测试推送' not in content:
                    payload['content'] = (
                        _TEST_PUSH_LABEL + '\n' + content
                        if content else _TEST_PUSH_LABEL
                    )
            return json.dumps(payload, ensure_ascii=False)

        notifier.build_body = build_body
    return notifier


def _send_task_test_notification(raw_task, form_config, channel):
    saved_config = raw_task.get('config') if isinstance(raw_task, dict) else {}
    saved_config = saved_config if isinstance(saved_config, dict) else {}
    baseline = _saved_task_baseline(raw_task)
    saved_channel = saved_config.get(channel) if isinstance(saved_config.get(channel), dict) else {}
    saved_draft_channel = {}
    draft = raw_task.get('draft') if isinstance(raw_task, dict) else None
    if isinstance(draft, dict) and isinstance(draft.get('config'), dict) and not isinstance(draft.get('monitor'), dict):
        draft = draft.get('config')
    if isinstance(draft, dict) and isinstance(draft.get(channel), dict):
        saved_draft_channel = draft.get(channel)

    channel_config = _resolve_test_channel_config(channel, form_config, baseline)
    display_name = _TEST_CHANNEL_NAMES[channel]
    missing = _missing_test_channel_config(channel, channel_config)
    if missing:
        return {
            'status': 'error',
            'message': '{}测试失败: 缺少必要配置: {}'.format(display_name, ', '.join(missing)),
        }, 400

    training_info = _build_test_training_info(form_config, baseline)
    secrets = _collect_log_secrets(
        channel_config,
        saved_channel,
        saved_draft_channel,
        form_config.get(channel) if isinstance(form_config, dict) else None,
    )

    with _RedactTestNotificationLogs(secrets):
        try:
            notifier = _TEST_CHANNEL_NOTIFIERS[channel](channel_config)
            if not notifier.enabled:
                return {
                    'status': 'error',
                    'message': '{}测试失败: 配置不完整'.format(display_name),
                }, 400
            notifier = _ensure_test_push_marker(channel, notifier)
            success = bool(notifier.send(training_info))
        except Exception:
            logger.error('任务 %s 通知渠道 %s 测试推送异常', raw_task.get('id') if isinstance(raw_task, dict) else '', channel)
            return {
                'status': 'error',
                'message': '{}测试推送异常，请检查配置或日志'.format(display_name),
            }, 500

    if success:
        return {
            'status': 'success',
            'message': '{}测试推送发送成功'.format(display_name),
        }, 200
    return {
        'status': 'error',
        'message': '{}测试推送发送失败，请检查配置或日志'.format(display_name),
    }, 500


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


@tasks_bp.route('/<task_id>/test-notification/<channel>', methods=['POST'], strict_slashes=False)
def test_task_notification(task_id, channel):
    """使用任务已保存密钥与当前表单配置发送单渠道测试推送。"""
    channel = (channel or '').strip().lower()
    if channel not in _TEST_CHANNELS:
        return jsonify({
            'status': 'error',
            'message': '无效的通知渠道: {}，可选: {}'.format(
                channel, ', '.join(_TEST_CHANNELS)
            ),
        }), 400

    raw_task = get_service().get_raw_task(task_id)
    if raw_task is None:
        return jsonify({'status': 'error', 'message': '任务不存在'}), 404

    body = _json_body()
    form_config = body.get('config', {})
    if form_config is None:
        form_config = {}
    if not isinstance(form_config, dict):
        return jsonify({'status': 'error', 'message': 'config 必须是对象'}), 400

    try:
        payload, status_code = _send_task_test_notification(raw_task, form_config, channel)
        return jsonify(payload), status_code
    except Exception:
        logger.error('任务 %s 通知渠道 %s 测试推送处理异常', task_id, channel)
        return jsonify({
            'status': 'error',
            'message': '{}测试推送异常，请检查配置或日志'.format(
                _TEST_CHANNEL_NAMES.get(channel, '通知渠道')
            ),
        }), 500
