# -*- coding: utf-8 -*-
"""
任务级通知测试接口测试

覆盖四渠道单次发送、掩码密钥还原与目的地址绑定、样式和预览数据、
状态不变以及敏感错误脱敏。所有外部发送均使用模拟。
"""

import copy
import email
import json
import logging
import os
import sys
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from app.routes.tasks import tasks_bp
from core.tasks import get_service, reset_service

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _config():
    return {
        'monitor': {
            'project_name': '预览项目',
            'check_directory_path': '/data/preview',
            'check_interval': 60,
            'timeout': None,
            'condition_mode': 'single',
            'continuous_mode': False,
            'check_file_enabled': False,
            'check_log_enabled': False,
            'check_gpu_power_enabled': False,
            'check_directory_enabled': False,
            'check_http_enabled': False,
            'check_api_enabled': False,
        },
        'webhook': {
            'enabled': False,
            'url': 'https://feishu.example/hook?token=feishu-secret-123',
            'title': '飞书标题',
            'retry_count': 2,
        },
        'generic_webhook': {
            'enabled': False,
            'url': 'https://generic.example/hook?token=generic-url-secret',
            'method': 'POST',
            'style': 'text',
            'max_items': 10,
            'retry_count': 2,
            'headers': {
                'Content-Type': 'application/json',
                'Authorization': 'Bearer header-secret-456',
            },
            'body': json.dumps({
                'content': '',
                'umo': 'bot:GroupMessage:1',
                'message_type': 'text',
            }, ensure_ascii=False),
        },
        'wecom': {
            'enabled': False,
            'url': 'https://qyapi.example/webhook/send?key=wecom-secret-789',
            'title': '企微标题',
            'retry_count': 2,
        },
        'email': {
            'enabled': False,
            'smtp_server': 'smtp.example.com',
            'smtp_port': 465,
            'smtp_user': 'sender@example.com',
            'smtp_password': 'email-secret-000',
            'sender': 'sender@example.com',
            'recipient': 'receiver@example.com',
            'use_ssl': True,
            'retry_count': 2,
        },
    }


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('TASKNYA_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('TASKNYA_CONFIG_DIR', str(tmp_path / 'configs'))
    reset_service()
    flask_app = Flask(__name__)
    flask_app.config['TESTING'] = True
    flask_app.register_blueprint(tasks_bp)
    with flask_app.test_client() as test_client:
        yield test_client
    reset_service()


def _create_task(client, config=None):
    response = client.post('/api/tasks', json={'name': '通知测试任务', 'config': config or _config()})
    assert response.status_code == 200
    return response.get_json()['id']


def _masked_form(client, task_id):
    response = client.get('/api/tasks/{}'.format(task_id))
    assert response.status_code == 200
    return copy.deepcopy(response.get_json()['task']['config'])


def _ok_response():
    response = MagicMock()
    response.status_code = 200
    response.text = '{"code": 0, "errcode": 0}'
    response.json.return_value = {'code': 0, 'errcode': 0}
    return response


class TestTaskTestNotificationChannels:
    def test_invalid_channel_and_missing_task(self, client):
        task_id = _create_task(client)
        invalid = client.post(
            '/api/tasks/{}/test-notification/unknown'.format(task_id),
            json={'config': _masked_form(client, task_id)},
        )
        assert invalid.status_code == 400
        assert invalid.get_json()['status'] == 'error'
        assert '无效的通知渠道' in invalid.get_json()['message']

        missing = client.post(
            '/api/tasks/not-found/test-notification/webhook',
            json={'config': {}},
        )
        assert missing.status_code == 404
        assert missing.get_json()['status'] == 'error'

        bad_config = client.post(
            '/api/tasks/{}/test-notification/webhook'.format(task_id),
            json={'config': 'invalid'},
        )
        assert bad_config.status_code == 400

    def test_webhook_masked_restore_and_single_send(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        assert form['webhook']['url'] == '***'
        form['monitor']['project_name'] = '表单项目'

        with patch('requests.post', return_value=_ok_response()) as post, \
                patch('requests.request') as generic_req:
            response = client.post(
                '/api/tasks/{}/test-notification/webhook'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        data = response.get_json()
        assert data['status'] == 'success'
        assert '成功' in data['message']
        post.assert_called_once()
        generic_req.assert_not_called()

        called_url = post.call_args.args[0]
        assert called_url == 'https://feishu.example/hook?token=feishu-secret-123'
        payload = json.loads(post.call_args.kwargs['data'])
        content = payload['card']['elements'][0]['text']['content']
        assert payload['card']['header']['title']['content'] == '飞书标题'
        assert '测试推送' in content
        assert '表单项目' in content
        assert 'preview-host' in content
        assert '测试推送' in payload['card']['elements'][0]['text']['content']

    def test_generic_webhook_text_uses_form_style_preview_and_restores_headers(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        assert form['generic_webhook']['url'] == '***'
        assert form['generic_webhook']['headers']['Authorization'] == '***'
        form['generic_webhook']['style'] = 'text'
        form['monitor']['project_name'] = '文本项目'

        with patch('core.notifier.generic_webhook_notifier.requests.request', return_value=_ok_response()) as req:
            response = client.post(
                '/api/tasks/{}/test-notification/generic_webhook'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        assert response.get_json()['status'] == 'success'
        req.assert_called_once()
        kwargs = req.call_args.kwargs
        assert kwargs['url'] == 'https://generic.example/hook?token=generic-url-secret'
        assert kwargs['headers']['Authorization'] == 'Bearer header-secret-456'
        body = json.loads(kwargs['data'].decode('utf-8'))
        assert body['umo'] == 'bot:GroupMessage:1'
        assert body['message_type'] == 'text'
        content = body['content']
        assert '测试推送' in content
        assert '文本项目' in content
        assert '变化统计' in content
        assert '新增 3 项' in content
        assert 'output/model.pth' in content
        assert '**' not in content

    def test_generic_webhook_markdown_style_honored(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        form['generic_webhook']['style'] = 'markdown'
        form['generic_webhook']['include_anime_quote'] = False

        with patch('core.notifier.generic_webhook_notifier.requests.request', return_value=_ok_response()) as req:
            response = client.post(
                '/api/tasks/{}/test-notification/generic_webhook'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        body = json.loads(req.call_args.kwargs['data'].decode('utf-8'))
        content = body['content']
        assert content.startswith('## ')
        assert '**变化统计**' in content
        assert '### 新增' in content
        assert '测试推送' in content

    def test_generic_webhook_custom_style_honored(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        form['generic_webhook']['style'] = 'custom'
        form['generic_webhook']['include_anime_quote'] = False
        form['generic_webhook']['body'] = json.dumps({
            'content': '自定义 ${project_name} | ${method} | ${detail} | ${report_change_list}',
            'token_field': '保留字段',
        }, ensure_ascii=False)

        with patch('core.notifier.generic_webhook_notifier.requests.request', return_value=_ok_response()) as req:
            response = client.post(
                '/api/tasks/{}/test-notification/generic_webhook'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        body = json.loads(req.call_args.kwargs['data'].decode('utf-8'))
        assert body['token_field'] == '保留字段'
        content = body['content']
        assert '自定义 ' in content
        assert '测试推送' in content
        assert '预览项目' in content
        assert '[修改] configs/train.yaml' in content

    def test_wecom_masked_restore_and_style(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        form['wecom']['msg_type'] = 'text'
        form['wecom']['custom_text_enabled'] = True
        form['wecom']['custom_text_mode'] = 'template'
        form['wecom']['custom_text'] = '自定义企微 ${project_name} ${method} ${report_change_list}'
        form['monitor']['project_name'] = '企微项目'

        with patch('core.notifier.wecom_notifier.requests.post', return_value=_ok_response()) as post:
            response = client.post(
                '/api/tasks/{}/test-notification/wecom'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        assert response.get_json()['status'] == 'success'
        post.assert_called_once()
        assert post.call_args.args[0] == 'https://qyapi.example/webhook/send?key=wecom-secret-789'
        payload = json.loads(post.call_args.kwargs['data'])
        assert payload['msgtype'] == 'text'
        content = payload['text']['content']
        assert '自定义企微' in content
        assert '测试推送' in content
        assert '企微项目' in content
        assert '[修改] configs/train.yaml' in content

    def test_email_masked_password_restore_and_preview(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        assert form['email']['smtp_password'] == '***'
        form['monitor']['project_name'] = '邮件项目'
        server = MagicMock()

        with patch('core.notifier.email_notifier.smtplib.SMTP_SSL', return_value=server) as smtp:
            response = client.post(
                '/api/tasks/{}/test-notification/email'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        assert response.get_json()['status'] == 'success'
        smtp.assert_called_once()
        server.login.assert_called_once_with('sender@example.com', 'email-secret-000')
        server.sendmail.assert_called_once()
        raw_message = server.sendmail.call_args.args[2]
        parsed = email.message_from_string(raw_message)
        decoded = parsed.get_payload(decode=True).decode('utf-8')
        assert '邮件项目' in decoded
        assert '测试推送' in decoded
        assert server.quit.called

    def test_missing_config_returns_400(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        form['webhook']['url'] = ''
        response = client.post(
            '/api/tasks/{}/test-notification/webhook'.format(task_id),
            json={'config': form},
        )
        assert response.status_code == 400
        assert response.get_json()['status'] == 'error'
        assert 'Webhook URL' in response.get_json()['message']

        form = _masked_form(client, task_id)
        form['email']['smtp_server'] = ''
        response = client.post(
            '/api/tasks/{}/test-notification/email'.format(task_id),
            json={'config': form},
        )
        assert response.status_code == 400
        assert 'SMTP 服务器' in response.get_json()['message']


class TestDestinationBindingAndSafety:
    def test_generic_webhook_changed_destination_drops_saved_credentials(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        form['generic_webhook']['url'] = 'https://other.example/hook'
        assert form['generic_webhook']['headers']['Authorization'] == '***'

        with patch('core.notifier.generic_webhook_notifier.requests.request', return_value=_ok_response()) as req:
            response = client.post(
                '/api/tasks/{}/test-notification/generic_webhook'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        kwargs = req.call_args.kwargs
        assert kwargs['url'] == 'https://other.example/hook'
        assert 'Authorization' not in kwargs['headers']
        assert 'header-secret-456' not in json.dumps(kwargs, default=str)
        assert kwargs['headers'].get('Authorization') != '***'

    def test_email_changed_smtp_server_drops_saved_password(self, client):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        form['email']['smtp_server'] = 'smtp.other.example.com'
        assert form['email']['smtp_password'] == '***'
        server = MagicMock()

        with patch('core.notifier.email_notifier.smtplib.SMTP_SSL', return_value=server):
            response = client.post(
                '/api/tasks/{}/test-notification/email'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        server.login.assert_not_called()
        sent = server.sendmail.call_args.args[2] if server.sendmail.called else ''
        assert 'email-secret-000' not in sent

    def test_test_notification_does_not_mutate_task_or_history(self, client):
        task_id = _create_task(client)
        before_task = client.get('/api/tasks/{}'.format(task_id)).get_json()
        before_history = client.get('/api/tasks/{}/history'.format(task_id)).get_json()
        before_raw = copy.deepcopy(get_service().get_raw_task(task_id))
        form = _masked_form(client, task_id)
        form['generic_webhook']['style'] = 'markdown'
        form['generic_webhook']['url'] = 'https://changed.example/hook'

        with patch('core.notifier.generic_webhook_notifier.requests.request', return_value=_ok_response()):
            response = client.post(
                '/api/tasks/{}/test-notification/generic_webhook'.format(task_id),
                json={'config': form},
            )

        assert response.status_code == 200
        after_task = client.get('/api/tasks/{}'.format(task_id)).get_json()
        after_history = client.get('/api/tasks/{}/history'.format(task_id)).get_json()
        after_raw = get_service().get_raw_task(task_id)
        assert after_task == before_task
        assert after_history == before_history
        assert after_raw == before_raw
        service = get_service()
        with service._lock:
            assert task_id not in service._runners
            assert service._tasks[task_id].status == 'stopped'

    def test_sensitive_errors_not_echoed_or_logged(self, client, caplog):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        form['generic_webhook']['url'] = 'https://generic.example/hook?token=generic-url-secret'
        form['generic_webhook']['headers']['Authorization'] = '***'

        leak = 'LEAKED-email-secret-000-generic-url-secret'
        with caplog.at_level(logging.DEBUG):
            with patch(
                'core.notifier.generic_webhook_notifier.requests.request',
                side_effect=RuntimeError(leak + ' https://generic.example/hook?token=generic-url-secret'),
            ) as req:
                response = client.post(
                    '/api/tasks/{}/test-notification/generic_webhook'.format(task_id),
                    json={'config': form},
                )

        req.assert_called_once()
        assert response.status_code == 500
        data = response.get_json()
        assert data['status'] == 'error'
        body_text = response.get_data(as_text=True)
        for secret in (leak, 'generic-url-secret', 'header-secret-456', 'email-secret-000'):
            assert secret not in body_text
            assert secret not in caplog.text
        assert 'success' not in data['message'].lower()

    def test_failed_send_single_attempt_and_sanitized_log(self, client, caplog):
        task_id = _create_task(client)
        form = _masked_form(client, task_id)
        response_mock = _ok_response()
        response_mock.status_code = 500
        response_mock.text = 'failure token=generic-url-secret'
        response_mock.json.return_value = {}

        with caplog.at_level(logging.DEBUG):
            with patch(
                'core.notifier.generic_webhook_notifier.requests.request',
                return_value=response_mock,
            ) as req:
                response = client.post(
                    '/api/tasks/{}/test-notification/generic_webhook'.format(task_id),
                    json={'config': form},
                )

        assert req.call_count == 1
        assert response.status_code == 500
        assert response.get_json()['status'] == 'error'
        assert 'generic-url-secret' not in response.get_data(as_text=True)
        assert 'generic-url-secret' not in caplog.text
        assert 'header-secret-456' not in caplog.text
