# -*- coding: utf-8 -*-
"""
通知渲染升级、通用 Webhook 风格、预览接口与渠道错误处理测试。
"""

import json
import os
import re
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
import yaml
from flask import Flask

from core.notifier import (
    EmailNotifier,
    GenericWebhookNotifier,
    MessageBuilder,
    WeComNotifier,
    WebhookNotifier,
)
from core.notifier.message_builder import render_task_content
from app.routes.preview import preview_bp


EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]"
)


def _sample_report():
    return {
        "timestamp": "2026-01-01 10:05:00",
        "scan_path": "/data/project",
        "total_changes": 5,
        "added_count": 3,
        "modified_count": 1,
        "removed_count": 1,
        "added_files": [
            {"path": "output/model.pth", "size_str": "128.0 MB", "is_dir": False, "action": "备份"},
            {"path": "output/logs/train.log", "size_str": "2.5 MB", "is_dir": False},
            {"path": "output/checkpoints", "size_str": "<目录>", "is_dir": True},
        ],
        "modified_files": [
            {"path": "configs/train.yaml", "size_str": "1.2 KB", "is_dir": False, "action": "检查"}
        ],
        "removed_files": [
            {"path": "output/tmp/cache.bin", "size_str": "512.0 KB", "is_dir": False}
        ],
        "summary": "新增 3, 修改 1, 删除 1",
        "actions": ["备份", "检查"],
    }


def _sample_info(report=None, method="目录变化检测", detail="旧触发详情"):
    return {
        "project_name": "示例项目",
        "start_time": "2026-01-01 10:00:00",
        "end_time": "2026-01-01 10:05:00",
        "duration": "0:05:00",
        "hostname": "test-host",
        "method": method,
        "detail": detail,
        "gpu_info": "",
        "report": report,
    }


class TestConciseRender:
    def test_text_style_structure_and_no_emoji(self):
        config = {"max_items": 10, "report_url": "https://example.com/report"}
        content = render_task_content(_sample_info(_sample_report()), config, style="text")

        assert "示例项目" in content
        assert "时间: 2026-01-01 10:05:00" in content
        assert "2026-01-01 10:00:00" not in content
        assert "开始:" not in content
        assert "结束:" not in content
        assert "耗时:" not in content
        assert "主机:" not in content
        assert "test-host" not in content
        assert "方式:" not in content
        assert content.count("变化统计") == 1
        assert content.count("新增 3 项") == 1
        assert content.count("修改 1 项") == 1
        assert content.count("删除 1 项") == 1
        assert "新增 (3)" not in content
        assert "修改 (1)" not in content
        assert "删除 (1)" not in content
        assert "等共" not in content
        assert "其余" not in content
        assert content.index("新增:") < content.index("output/model.pth") < content.index("修改:")
        assert content.index("修改:") < content.index("configs/train.yaml") < content.index("删除:")
        assert "output/model.pth [128.0 MB]" in content
        assert "configs/train.yaml [1.2 KB]" in content
        assert "output/checkpoints [目录]" in content
        assert "https://example.com/report" in content
        assert "建议操作: 备份, 检查" in content
        assert "详情: https://example.com/report" in content
        assert "**" not in content and "##" not in content
        assert "旧触发详情" not in content
        assert EMOJI_RE.search(content) is None

    def test_hide_empty_groups_and_stats(self):
        report = {
            "added_files": [{"path": "a.txt", "size_str": "1.0 KB", "is_dir": False}],
            "modified_files": [],
            "removed_files": [],
            "actions": [],
        }
        content = render_task_content(_sample_info(report), {}, style="text")
        assert content.count("新增 1 项") == 1
        assert "新增:" in content
        assert "a.txt" in content
        assert "修改 (" not in content
        assert "删除 (" not in content
        assert "修改:" not in content
        assert "删除:" not in content
        assert "修改 0" not in content
        assert "删除 0" not in content
        assert "建议操作" not in content
        assert "无变化" not in content

    def test_max_items_truncation_and_remainder(self):
        report = {
            "added_files": [
                {"path": f"file{i}.txt", "size_str": "1.0 KB", "is_dir": False}
                for i in range(1, 6)
            ],
            "modified_files": [],
            "removed_files": [],
        }
        content = render_task_content(
            _sample_info(report), {"max_items": 2}, style="text"
        )
        assert "file1.txt" in content
        assert "file2.txt" in content
        assert "file3.txt" not in content
        assert content.count("新增 5 项") == 1
        assert "另有 3 项变更" in content
        assert "等共" not in content
        assert "其余" not in content

    def test_multi_group_remainder_uses_single_total(self):
        content = render_task_content(
            _sample_info(_sample_report()), {"max_items": 2}, style="text"
        )
        assert "output/model.pth" in content
        assert "output/logs/train.log" in content
        assert "output/checkpoints" not in content
        assert "configs/train.yaml" in content
        assert "output/tmp/cache.bin" in content
        assert "另有 1 项变更" in content
        assert content.count("另有 1 项变更") == 1
        assert "等共" not in content
        assert "其余" not in content
        assert content.count("新增 3 项") == 1
        assert content.count("修改 1 项") == 1
        assert content.count("删除 1 项") == 1

    def test_markdown_style_and_escaping(self):
        info = _sample_info(_sample_report())
        info["project_name"] = "项目*_[x]"
        info["report"]["added_files"][0]["path"] = "dir/bad_[name]*.bin"
        content = render_task_content(
            info, {"report_url": "https://example.com/r"}, style="markdown"
        )
        assert content.startswith("## ")
        assert "**变化统计**" in content
        assert "### 新增" in content
        assert "### 新增 (" not in content
        assert "### 修改" in content
        assert "### 删除" in content
        assert "**变化统计**: 新增 3 项，修改 1 项，删除 1 项" in content
        assert "开始" not in content
        assert "结束" not in content
        assert "耗时" not in content
        assert "主机" not in content
        assert r"项目\*\_\[x\]" in content
        assert r"dir/bad\_\[name\]\*.bin" in content
        assert "https://example.com/r" in content
        assert EMOJI_RE.search(content) is None

    def test_directory_respects_explicit_field_options(self):
        config = {
            "include_project_name": False,
            "include_report_summary": False,
            "include_report_actions": False,
            "report_url": "https://example.com/r",
        }
        content = render_task_content(_sample_info(_sample_report()), config, style="text")
        assert "示例项目" not in content
        assert "变化统计" not in content
        assert "建议操作" not in content
        assert content.count("新增 (3):") == 1
        assert content.count("修改 (1):") == 1
        assert content.count("删除 (1):") == 1
        assert "详情: https://example.com/r" in content

    def test_directory_without_summary_or_details_falls_back(self):
        config = {
            "include_report_summary": False,
            "include_report_details": False,
            "include_report_actions": False,
        }
        info = _sample_info(_sample_report())
        info["project_name"] = ""
        content = render_task_content(info, config, style="text")
        assert content
        assert "变化统计" not in content
        assert "新增:" not in content
        assert "建议操作" not in content

    def test_non_directory_shows_trigger_detail_once(self):
        info = _sample_info(
            report=None, method="目标文件检测", detail="model.pth 已生成"
        )
        content = render_task_content(info, {}, style="text")
        assert "方式: 目标文件检测" in content
        assert "触发详情: model.pth 已生成" in content
        assert "开始: 2026-01-01 10:00:00" in content
        assert "结束: 2026-01-01 10:05:00" in content
        assert "耗时: 0:05:00" in content
        assert "主机: test-host" in content
        assert "变化统计" not in content

    def test_directory_report_does_not_duplicate_detail(self):
        info = _sample_info(_sample_report(), method="目录变化检测", detail="目录变化检测")
        content = render_task_content(info, {}, style="text")
        assert "触发详情" not in content
        assert "方式: 目录变化检测" not in content
        assert content.count("新增 3 项") == 1
        assert "新增 (3)" not in content

    def test_emoji_in_values_is_removed(self):
        info = _sample_info(
            report={
                "added_files": [
                    {"path": "file_🎉.txt", "size_str": "1 KB", "is_dir": False}
                ]
            }
        )
        info["project_name"] = "🎉 项目"
        content = render_task_content(info, {}, style="text")
        assert "🎉" not in content
        assert EMOJI_RE.search(content) is None


class TestDirectoryConfirmedTime:
    def test_directory_time_prefers_confirmed_at_for_text_and_markdown(self):
        report = _sample_report()
        report["confirmed_at"] = "2026-12-27 22:26:40"
        report["timestamp"] = "2026-12-27 21:56:21"
        info = _sample_info(report)
        info["start_time"] = "2026-12-27 21:56:21"
        info["end_time"] = "2026-12-27 23:00:00"

        text = render_task_content(info, {}, style="text")
        assert "时间: 2026-12-27 22:26:40" in text
        assert "21:56:21" not in text
        assert "23:00:00" not in text

        markdown = render_task_content(info, {}, style="markdown")
        assert "**时间**: 2026-12-27 22:26:40" in markdown
        assert "21:56:21" not in markdown
        assert "23:00:00" not in markdown

    def test_directory_old_report_falls_back_to_end_time_then_report_time(self):
        report = _sample_report()
        report.pop("confirmed_at", None)
        report["timestamp"] = "2026-12-27 21:56:21"
        info = _sample_info(report)
        info["start_time"] = "2026-12-27 21:56:21"
        info["end_time"] = "2026-12-27 22:26:40"

        content = render_task_content(info, {}, style="text")
        assert "时间: 2026-12-27 22:26:40" in content
        assert "21:56:21" not in content

        info["end_time"] = ""
        report["timestamp"] = "2026-12-27 22:26:40"
        content = render_task_content(info, {}, style="text")
        assert "时间: 2026-12-27 22:26:40" in content
        assert "21:56:21" not in content

        report["timestamp"] = ""
        content = render_task_content(info, {}, style="text")
        assert "时间:" not in content
        assert "21:56:21" not in content

    @pytest.mark.parametrize("style, label", [("text", "时间: "), ("markdown", "**时间**: ")])
    def test_directory_time_switches_gate_confirmed_time(self, style, label):
        report = _sample_report()
        report["confirmed_at"] = "2026-12-27 22:26:40"
        report["timestamp"] = "2026-12-27 21:56:21"
        info = _sample_info(report)
        info["start_time"] = "2026-12-27 21:56:21"
        info["end_time"] = "2026-12-27 23:00:00"

        for include_start, include_end in ((True, False), (False, True), (True, True)):
            config = {
                "include_start_time": include_start,
                "include_end_time": include_end,
            }
            content = render_task_content(info, config, style=style)
            assert f"{label}2026-12-27 22:26:40" in content
            assert "21:56:21" not in content

        hidden = render_task_content(
            info,
            {"include_start_time": False, "include_end_time": False},
            style=style,
        )
        assert f"{label.strip()} " not in hidden
        assert "22:26:40" not in hidden
        assert "21:56:21" not in hidden

    def test_custom_placeholders_keep_original_time_semantics(self):
        report = _sample_report()
        report["confirmed_at"] = "2026-12-27 22:26:40"
        report["timestamp"] = "2026-12-27 21:56:21"
        info = _sample_info(report)
        info["start_time"] = "2026-12-27 21:56:21"
        info["end_time"] = "2026-12-27 23:00:00"
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "custom",
                "include_anime_quote": False,
                "body": (
                    '{"content": "${start_time}|${end_time}|'
                    '${report_timestamp}|${project_name}"}'
                ),
            }
        )
        content = notifier.render_content(info)
        assert content == (
            "2026-12-27 21:56:21|2026-12-27 23:00:00|"
            "2026-12-27 21:56:21|示例项目"
        )


class TestGenericWebhookStyles:
    def test_custom_body_backward_compatible_and_change_list_has_modified(self):
        body = json.dumps(
            {
                "content": (
                    "项目 ${project_name}\n${report_change_list}\n${report_url}\n${report_modified_count}"
                ),
                "umo": "bot:GroupMessage:123",
                "message_type": "text",
            },
            ensure_ascii=False,
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.com/hook",
                "body": body,
                "max_items": 10,
                "report_url": "https://example.com/report",
            }
        )
        content = notifier.render_content(_sample_info(_sample_report()))
        assert "示例项目" in content
        assert "[新增] output/model.pth" in content
        assert "[修改] configs/train.yaml" in content
        assert "[删除] output/tmp/cache.bin" in content
        assert "https://example.com/report" in content
        assert content.strip().endswith("1")

    def test_text_style_preserves_original_json_structure(self):
        original_body = json.dumps(
            {
                "content": "旧内容 ${project_name}",
                "umo": "bot:GroupMessage:123",
                "message_type": "text",
                "extra": "保留字段",
            },
            ensure_ascii=False,
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.com/hook",
                "style": "text",
                "body": original_body,
                "max_items": 2,
            }
        )
        body_json = json.loads(notifier.build_body(_sample_info(_sample_report())))
        assert body_json["umo"] == "bot:GroupMessage:123"
        assert body_json["message_type"] == "text"
        assert body_json["extra"] == "保留字段"
        assert "旧内容" not in body_json["content"]
        assert "示例项目" in body_json["content"]
        assert "另有 1 项变更" in body_json["content"]
        assert "等共" not in body_json["content"]
        assert "其余" not in body_json["content"]
        assert "**" not in body_json["content"]

    def test_markdown_style_preserves_original_json_structure(self):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.com/hook",
                "style": "markdown",
                "body": '{"content": "", "umo": "u", "message_type": "text"}',
                "report_url": "https://example.com/report",
            }
        )
        body_json = json.loads(notifier.build_body(_sample_info(_sample_report())))
        assert body_json["umo"] == "u"
        assert body_json["message_type"] == "text"
        assert body_json["content"].startswith("## 示例项目")
        assert "**变化统计**: 新增 3 项，修改 1 项，删除 1 项" in body_json["content"]
        assert "### 新增" in body_json["content"]
        assert "### 修改" in body_json["content"]
        assert "### 删除" in body_json["content"]
        assert "### 修改 (" not in body_json["content"]
        assert "开始" not in body_json["content"]
        assert "主机" not in body_json["content"]
        assert "https://example.com/report" in body_json["content"]

    def test_default_style_is_custom(self):
        notifier = GenericWebhookNotifier({"enabled": True, "url": "http://example.com"})
        assert notifier.style == "custom"
        body = json.loads(notifier.build_body(_sample_info(report=None)))
        assert "content" in body
        assert "示例项目" in body["content"]


class TestChannelErrorsAndRetries:
    @patch("core.notifier.generic_webhook_notifier.time.sleep")
    @patch("core.notifier.generic_webhook_notifier.requests.request")
    def test_generic_business_error_and_finite_retry(self, mock_request, mock_sleep):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"status": "failed"}
        response.text = '{"status": "failed"}'
        mock_request.return_value = response

        notifier = GenericWebhookNotifier(
            {"enabled": True, "url": "http://example.com", "retry_count": 2}
        )
        assert notifier.send(_sample_info()) is False
        assert mock_request.call_count == 3
        assert mock_sleep.call_count == 2

    @patch("core.notifier.generic_webhook_notifier.requests.request")
    def test_generic_code_200_is_success(self, mock_request):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"code": 200, "msg": "ok"}
        response.text = '{"code": 200, "msg": "ok"}'
        mock_request.return_value = response
        notifier = GenericWebhookNotifier({"enabled": True, "url": "http://example.com"})
        assert notifier.send(_sample_info()) is True

    @patch("core.notifier.webhook_notifier.time.sleep")
    @patch("core.notifier.webhook_notifier.requests.post")
    def test_feishu_error_code_and_retry(self, mock_post, mock_sleep):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"code": 19001, "msg": "bad request"}
        response.text = '{"code": 19001}'
        mock_post.return_value = response

        notifier = WebhookNotifier(
            {"enabled": True, "url": "http://example.com", "retry_count": 2}
        )
        assert notifier.send(_sample_info()) is False
        assert mock_post.call_count == 3

    @patch("core.notifier.webhook_notifier.requests.post")
    def test_feishu_success(self, mock_post):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"code": 0, "msg": "success"}
        response.text = '{"code": 0}'
        mock_post.return_value = response
        notifier = WebhookNotifier({"enabled": True, "url": "http://example.com"})
        assert notifier.send(_sample_info()) is True

    @patch("core.notifier.wecom_notifier.time.sleep")
    @patch("core.notifier.wecom_notifier.requests.post")
    def test_wecom_error_code_and_retry(self, mock_post, mock_sleep):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"errcode": 93000, "errmsg": "invalid"}
        response.text = '{"errcode": 93000}'
        mock_post.return_value = response

        notifier = WeComNotifier(
            {"enabled": True, "url": "http://example.com", "retry_count": 2}
        )
        assert notifier.send(_sample_info()) is False
        assert mock_post.call_count == 3

    def test_email_html_escapes_dynamic_content(self):
        builder = MessageBuilder({})
        info = _sample_info(report=None)
        info["project_name"] = '<script>alert("x")</script>🎉'
        info["detail"] = "<img src=x onerror=1>"
        html = builder.build_html_content(info)
        assert "<script>" not in html
        assert "&lt;script&gt;" in html
        assert "<img" not in html
        assert "🎉" not in html

    def test_email_custom_text_escapes_html(self):
        notifier = EmailNotifier(
            {
                "enabled": True,
                "smtp_server": "smtp.example.com",
                "smtp_user": "a@example.com",
                "recipient": "b@example.com",
                "custom_text_enabled": True,
                "custom_text_mode": "template",
                "custom_text": "<b>${project_name}</b>",
            }
        )
        content = notifier.render_content(_sample_info(report=None), fetch_anime_quote=False)
        assert "&lt;b&gt;" in content
        assert "<b>" not in content

    def test_wecom_custom_text_supports_report_variables(self):
        notifier = WeComNotifier(
            {
                "enabled": True,
                "url": "http://example.com",
                "msg_type": "text",
                "title": "",
                "footer": "",
                "custom_text_enabled": True,
                "custom_text_mode": "template",
                "custom_text": "${report_change_list}",
            }
        )
        content = notifier.render_content(_sample_info(_sample_report()), fetch_anime_quote=False)
        assert "[新增]" in content
        assert "[修改] configs/train.yaml" in content


class TestPreviewRoute:
    @pytest.fixture
    def client(self):
        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(preview_bp)
        with app.test_client() as client:
            yield client

    def _config(self, style="text"):
        return {
            "monitor": {
                "project_name": "预览项目",
                "check_directory_path": "/data/preview",
            },
            "generic_webhook": {
                "enabled": True,
                "url": "http://example.com/hook",
                "style": style,
                "max_items": 10,
                "report_url": "https://example.com/report",
                "body": '{"content": "", "umo": "u", "message_type": "text"}',
            },
        }

    @patch("core.notifier.message_builder.get_anime_quote")
    @patch("requests.request")
    @patch("requests.post")
    def test_preview_text_no_network(self, mock_post, mock_request, mock_quote, client):
        response = client.post("/api/tasks/preview", json={"config": self._config("text")})
        assert response.status_code == 200
        data = response.get_json()
        assert "content" in data
        content = data["content"]
        assert "预览项目" in content
        assert "变化统计" in content
        assert content.count("新增 3 项") == 1
        assert content.count("修改 1 项") == 1
        assert content.count("删除 1 项") == 1
        assert "新增 (3)" not in content
        assert "开始:" not in content
        assert "结束:" not in content
        assert "耗时:" not in content
        assert "主机:" not in content
        assert "https://example.com/report" in content
        assert EMOJI_RE.search(content) is None
        mock_post.assert_not_called()
        mock_request.assert_not_called()
        mock_quote.assert_not_called()

    @patch("core.notifier.message_builder.get_anime_quote")
    @patch("requests.request")
    @patch("requests.post")
    def test_preview_markdown_no_network(self, mock_post, mock_request, mock_quote, client):
        response = client.post("/api/tasks/preview", json={"config": self._config("markdown")})
        assert response.status_code == 200
        content = response.get_json()["content"]
        assert content.startswith("## 预览项目")
        assert "**变化统计**" in content
        assert "### 新增" in content
        assert "### 新增 (" not in content
        assert "### 修改" in content
        assert "### 删除" in content
        mock_post.assert_not_called()
        mock_request.assert_not_called()
        mock_quote.assert_not_called()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote")
    @patch("requests.request")
    def test_preview_custom_body_anime_quote_no_network(self, mock_request, mock_quote, client):
        config = {
            "monitor": {"project_name": "自定义项目"},
            "generic_webhook": {
                "body": '{"content": "项目 ${project_name}\\n${report_change_list}\\n${anime_quote}"}',
                "max_items": 10,
            },
        }
        response = client.post("/api/tasks/preview", json={"config": config})
        assert response.status_code == 200
        content = response.get_json()["content"]
        assert "自定义项目" in content
        assert "[修改]" in content
        mock_request.assert_not_called()
        mock_quote.assert_not_called()

    def test_preview_invalid_config(self, client):
        response = client.post("/api/tasks/preview", json={"config": "invalid"})
        assert response.status_code == 400

    def test_preview_shared_renderer_matches_generic(self, client):
        config = self._config("text")
        response = client.post("/api/tasks/preview", json={"config": config})
        preview_content = response.get_json()["content"]
        notifier = GenericWebhookNotifier(config["generic_webhook"])
        from app.routes.preview import build_preview_training_info

        direct_content = notifier.render_content(
            build_preview_training_info(config), fetch_anime_quote=False
        )
        assert preview_content == direct_content


class TestQQTemplates:
    def test_all_qq_templates_use_text_style_and_valid_json_body(self):
        templates_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "configs",
            "templates",
        )
        files = sorted(f for f in os.listdir(templates_dir) if f.startswith("qq") and f.endswith(".yaml"))
        assert files
        for filename in files:
            with open(os.path.join(templates_dir, filename), "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            gw = data["generic_webhook"]
            assert gw["style"] == "text", filename
            assert gw["max_items"] == 10, filename
            body = json.loads(gw["body"])
            assert "content" in body and "umo" in body and "message_type" in body
