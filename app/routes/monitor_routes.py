# -*- coding: utf-8 -*-
"""
通知触发 API 路由

提供通知渠道测试与手动触发接口。
"""

import os
import logging
from datetime import datetime

from flask import Blueprint, jsonify, request, current_app

from core.config import ConfigManager, restore_masked_config
from core.notifier import (
    WebhookNotifier,
    GenericWebhookNotifier,
    EmailNotifier,
    WeComNotifier,
    MessageBuilder,
)

logger = logging.getLogger(__name__)

# 创建蓝图
trigger_bp = Blueprint('trigger', __name__, url_prefix='/api')

# 路径配置
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
CONFIG_DIR = os.path.join(PROJECT_ROOT, 'configs')


def _get_config_manager() -> ConfigManager:
    """优先使用当前 Flask 应用注入的配置管理器"""
    try:
        manager = current_app.extensions.get('config_manager') or getattr(current_app, 'config_manager', None)
        if manager is not None:
            return manager
    except RuntimeError:
        pass
    env_dir = os.environ.get('TASKNYA_CONFIG_DIR') or CONFIG_DIR
    return ConfigManager(config_dir=env_dir)


@trigger_bp.route('/test-notification/<channel>', methods=['POST'])
def test_notification(channel):
    """
    测试指定通知渠道（无视 enabled 状态，使用请求体中的配置）

    URL 参数:
        channel: webhook | generic_webhook | email | wecom

    Body JSON:
        { "config": { ... 完整表单配置 ... } }
    """
    valid_channels = {'webhook', 'generic_webhook', 'email', 'wecom'}
    if channel not in valid_channels:
        return jsonify({
            'status': 'error',
            'message': f'无效的通知渠道: {channel}，可选: {", ".join(valid_channels)}'
        }), 400

    body = request.get_json(silent=True) or {}
    form_config = body.get('config', {})
    if not isinstance(form_config, dict):
        form_config = {}

    manager = _get_config_manager()
    saved_config = manager.load_config()

    channel_config = dict(form_config.get(channel, {}))
    saved_channel = saved_config.get(channel, {})
    if not channel_config:
        channel_config = dict(saved_channel)
    else:
        # 保留脱敏占位符对应的真实值
        channel_config = restore_masked_config(channel_config, saved_channel)

    # webhook 的通用展示配置来自 webhook 段，提交脱敏值时恢复真实值
    saved_webhook = saved_config.get('webhook', {})
    form_webhook = form_config.get('webhook', {})
    if not isinstance(form_webhook, dict):
        form_webhook = {}
    webhook_config = (
        restore_masked_config(form_webhook, saved_webhook)
        if form_webhook else saved_webhook
    )

    channel_config['enabled'] = True

    now = datetime.now()
    msg_builder = MessageBuilder(webhook_config if channel != 'generic_webhook' else channel_config)
    project_name = form_config.get('monitor', {}).get('project_name', '测试项目')
    training_info = msg_builder.build_training_info(
        start_time=now,
        end_time=now,
        project_name=project_name,
        method="测试发送",
        detail="通知渠道测试消息",
        gpu_info=None,
    )

    channel_names = {
        'webhook': '飞书 Webhook',
        'generic_webhook': '通用 Webhook',
        'email': '邮件',
        'wecom': '企业微信',
    }

    try:
        notifier_classes = {
            'webhook': WebhookNotifier,
            'generic_webhook': GenericWebhookNotifier,
            'email': EmailNotifier,
            'wecom': WeComNotifier,
        }

        notifier = notifier_classes[channel](channel_config)

        if not notifier.enabled:
            missing = []
            if channel == 'webhook' and not channel_config.get('url'):
                missing.append('Webhook URL')
            elif channel == 'generic_webhook' and not channel_config.get('url'):
                missing.append('Webhook URL')
            elif channel == 'email':
                if not channel_config.get('smtp_server'):
                    missing.append('SMTP 服务器')
                if not channel_config.get('smtp_user'):
                    missing.append('SMTP 用户名')
                if not channel_config.get('recipient'):
                    missing.append('收件人')
            elif channel == 'wecom' and not channel_config.get('url'):
                missing.append('Webhook URL')

            hint = f'缺少必要配置: {", ".join(missing)}' if missing else '配置不完整'
            return jsonify({
                'status': 'error',
                'message': f'{channel_names[channel]}测试失败: {hint}'
            }), 400

        success = notifier.send(training_info)

        if success:
            return jsonify({
                'status': 'success',
                'message': f'{channel_names[channel]}测试发送成功'
            })
        else:
            return jsonify({
                'status': 'error',
                'message': f'{channel_names[channel]}测试发送失败，请检查日志'
            }), 500

    except Exception as e:
        logger.error(f"测试通知发送异常: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': f'{channel_names[channel]}测试异常: {str(e)}'
        }), 500


@trigger_bp.route('/trigger', methods=['POST'])
def trigger_notification():
    """
    手动触发通知

    接受 JSON body（可选）:
    {
        "message": "自定义消息",
        "project_name": "项目名"
    }
    """
    body = request.get_json(silent=True) or {}

    config_manager = _get_config_manager()
    config = config_manager.load_config()

    auth_token = config.get('monitor', {}).get('check_api_auth_token', '')
    if auth_token:
        auth_header = request.headers.get('Authorization', '')
        if auth_header != f'Bearer {auth_token}':
            return jsonify({'status': 'error', 'message': '认证失败'}), 401

    try:
        now = datetime.now()
        project_name = body.get('project_name', config['monitor']['project_name'])
        message = body.get('message', 'Web UI 手动触发通知')

        msg_builder = MessageBuilder(config.get('webhook', {}))
        training_info = msg_builder.build_training_info(
            start_time=now,
            end_time=now,
            project_name=project_name,
            method="手动触发",
            detail=message,
            gpu_info=None,
        )

        results = {}

        webhook = WebhookNotifier(config.get('webhook', {}))
        if webhook.enabled:
            results['webhook'] = webhook.send(training_info)

        generic = GenericWebhookNotifier(config.get('generic_webhook', {}))
        if generic.enabled:
            results['generic_webhook'] = generic.send(training_info)

        email = EmailNotifier(config.get('email', {}))
        if email.enabled:
            results['email'] = email.send(training_info)

        wecom = WeComNotifier(config.get('wecom', {}))
        if wecom.enabled:
            results['wecom'] = wecom.send(training_info)

        return jsonify({
            'status': 'success',
            'message': '通知已触发',
            'results': results,
        })
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500
