# -*- coding: utf-8 -*-
"""
路由模块测试

测试新版页面、通知测试接口与已移除的旧版路由。
"""

import os
import sys
import pytest
import json
import tempfile
import shutil
from unittest.mock import MagicMock, patch

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def app_client(temp_dir, monkeypatch):
    """创建测试客户端"""
    from app.app import create_app
    
    # 设置临时配置目录
    monkeypatch.setenv('TASKNYA_CONFIG_DIR', temp_dir)
    monkeypatch.setenv('TASKNYA_DATA_DIR', os.path.join(temp_dir, 'data'))
    
    app = create_app()
    app.config['TESTING'] = True
    
    # 创建默认配置
    default_config = {
        'monitor': {
            'project_name': '测试项目',
            'check_interval': 5,
            'check_file_enabled': True,
            'check_file_path': '/tmp/test.txt'
        },
        'webhook': {
            'enabled': False
        }
    }
    
    import yaml
    config_path = os.path.join(temp_dir, 'default.yaml')
    os.makedirs(temp_dir, exist_ok=True)
    with open(config_path, 'w', encoding='utf-8') as f:
        yaml.dump(default_config, f, allow_unicode=True)
    
    with app.test_client() as client:
        yield client


class TestIndexRoute:
    """主页路由测试"""
    
    def test_index_page_loads(self, app_client):
        """测试主页加载"""
        response = app_client.get('/')
        
        assert response.status_code == 200
    
    def test_index_page_content(self, app_client):
        """测试主页内容"""
        response = app_client.get('/')
        
        html = response.data.decode('utf-8')
        # 应该包含 HTML 结构
        assert '<html' in html or '<!DOCTYPE' in html

    def test_legacy_page_removed(self, app_client):
        assert app_client.get('/legacy').status_code == 404

    def test_legacy_routes_removed(self, app_client):
        assert app_client.get('/api/config').status_code == 404
        assert app_client.get('/api/monitor/status').status_code == 404

    def test_trigger_endpoint_available_without_legacy_monitor(self, app_client):
        response = app_client.post('/api/trigger', json={'message': '手动测试'})

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['status'] == 'success'
        assert data['results'] == {}


class TestNotificationTestRoutes:
    """通知渠道测试 API：POST /api/test-notification 加渠道名路径参数"""

    def test_test_notification_invalid_channel(self, app_client):
        """无效渠道名应返回 400"""
        response = app_client.post(
            "/api/test-notification/not_a_channel",
            data=json.dumps({"config": {"monitor": {"project_name": "测试"}}}),
            content_type="application/json",
        )
        assert response.status_code == 400
        data = json.loads(response.data)
        assert data["status"] == "error"
        assert "无效的通知渠道" in data["message"]

    def test_test_notification_webhook_missing_url(self, app_client):
        """webhook 缺少 URL 时应返回 400 并提示 Webhook URL"""
        response = app_client.post(
            "/api/test-notification/webhook",
            data=json.dumps(
                {
                    "config": {
                        "webhook": {"url": ""},
                        "monitor": {"project_name": "测试"},
                    }
                }
            ),
            content_type="application/json",
        )
        assert response.status_code == 400
        data = json.loads(response.data)
        assert data["status"] == "error"
        assert "Webhook URL" in data["message"] or "缺少必要配置" in data["message"]

    def test_test_notification_email_missing_config(self, app_client):
        """email 缺少必要配置时应返回 400"""
        response = app_client.post(
            "/api/test-notification/email",
            data=json.dumps(
                {
                    "config": {
                        "email": {
                            "smtp_user": "user@example.com",
                            "recipient": "to@example.com",
                        },
                        "monitor": {"project_name": "测试"},
                    }
                }
            ),
            content_type="application/json",
        )
        assert response.status_code == 400
        data = json.loads(response.data)
        assert data["status"] == "error"
        assert "SMTP 服务器" in data["message"]

    def test_test_notification_webhook_success(self, app_client, mock_requests_post):
        """有效 webhook 配置且 requests.post 成功时应返回 200"""
        response = app_client.post(
            "/api/test-notification/webhook",
            data=json.dumps(
                {
                    "config": {
                        "webhook": {
                            "url": "https://example.com/feishu-hook",
                            "title": "测试",
                        },
                        "monitor": {"project_name": "测试"},
                    }
                }
            ),
            content_type="application/json",
        )
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "success"
        mock_requests_post.assert_called()

    def test_test_notification_generic_webhook_success(self, app_client):
        """有效 generic_webhook 配置时应返回 200（实现使用 requests.request）"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = "ok"
        with patch("requests.request", return_value=mock_response) as mock_req:
            response = app_client.post(
                "/api/test-notification/generic_webhook",
                data=json.dumps(
                    {
                        "config": {
                            "generic_webhook": {
                                "url": "https://example.com/generic-hook",
                                "method": "POST",
                            },
                            "monitor": {"project_name": "测试"},
                        }
                    }
                ),
                content_type="application/json",
            )
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "success"
        mock_req.assert_called()
