# -*- coding: utf-8 -*-
"""
Web API 测试

测试 Flask 应用的主页与旧版接口移除情况。
"""

import os
import sys
import pytest
import json

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.app import app


@pytest.fixture
def client():
    """Flask 测试客户端"""
    app.config['TESTING'] = True
    with app.test_client() as client:
        yield client


class TestIndexPage:
    """主页测试"""
    
    def test_index_page(self, client):
        """测试主页访问"""
        response = client.get('/')
        
        assert response.status_code == 200
        # 检查返回的是 HTML
        assert b'<!DOCTYPE html>' in response.data or b'<html' in response.data
    
    def test_index_page_content(self, client):
        """测试主页内容"""
        response = client.get('/')
        
        # 检查页面包含关键元素
        html = response.data.decode('utf-8')
        assert 'TaskNya' in html or 'tasknya' in html.lower()
        assert '任务控制台' in html
        assert '旧版控制台' not in html
        assert '/legacy' not in html


class TestLegacyConsoleRemoved:
    """旧版控制台页面、静态资源与独占接口已移除"""

    def test_legacy_page_removed(self, client):
        assert client.get('/legacy').status_code == 404

    def test_legacy_config_and_monitor_routes_removed(self, client):
        assert client.get('/api/config').status_code == 404
        assert client.get('/api/configs').status_code == 404
        assert client.post('/api/config/apply', json={'config': {}}).status_code == 404
        assert client.get('/api/monitor/status').status_code == 404
        assert client.post('/api/monitor/start').status_code == 404
        assert client.post('/api/monitor/stop').status_code == 404
        assert client.get('/ws').status_code == 404

    def test_legacy_static_assets_removed(self, client):
        assert client.get('/static/js/main.js').status_code == 404
        assert client.get('/static/css/style.css').status_code == 404
        assert client.get('/static/css/themes.css').status_code == 404
        assert client.get('/static/js/theme.js').status_code == 404
