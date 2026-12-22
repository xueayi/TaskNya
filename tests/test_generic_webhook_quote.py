# -*- coding: utf-8 -*-
"""通用 Webhook「显示名言」开关回归测试。"""

import json
import os
from unittest.mock import patch

import pytest
from flask import Flask

from app.routes.preview import preview_bp
from core.config import ConfigManager, DEFAULT_CONFIG
from core.notifier import GenericWebhookNotifier
from core.task_config import ensure_legacy_defaults, normalize_config
from core.utils.anime_quote import SAMPLE_ANIME_QUOTE


QUOTE = "测试语录——《示例》"


def _info(report=None):
    return {
        "project_name": "示例项目",
        "start_time": "2026-01-01 10:00:00",
        "end_time": "2026-01-01 10:05:00",
        "duration": "0:05:00",
        "hostname": "test-host",
        "method": "目录变化检测" if report else "目标文件检测",
        "detail": "model.pth 已生成",
        "gpu_info": "",
        "report": report,
    }


def _report():
    return {
        "timestamp": "2026-01-01 10:05:00",
        "scan_path": "/data/project",
        "total_changes": 2,
        "added_count": 1,
        "modified_count": 1,
        "removed_count": 0,
        "added_files": [{"path": "output/model.pth", "size_str": "128.0 MB", "is_dir": False}],
        "modified_files": [{"path": "configs/train.yaml", "size_str": "1.2 KB", "is_dir": False}],
        "removed_files": [],
        "summary": "新增 1, 修改 1",
        "actions": ["备份"],
    }


class TestIncludeAnimeQuoteRendering:
    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_legacy_custom_with_placeholder_infers_on_and_keeps_position(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "custom",
                "body": '{"content": "前\\n${anime_quote}\\n后"}',
            }
        )
        assert notifier.include_anime_quote is True
        content = notifier.render_content(_info())
        assert content == f"前\n{QUOTE}\n后"
        mock_quote.assert_called_once()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_legacy_custom_without_placeholder_infers_off(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "custom",
                "body": '{"content": "只有正文"}',
            }
        )
        assert notifier.include_anime_quote is False
        assert notifier.render_content(_info()) == "只有正文"
        body = json.loads(notifier.build_body(_info()))
        assert body["content"] == "只有正文"
        mock_quote.assert_not_called()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_custom_explicit_off_removes_placeholder_without_fetch(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "custom",
                "include_anime_quote": False,
                "body": '{"content": "前\\n${anime_quote}\\n后"}',
            }
        )
        content = notifier.render_content(_info())
        assert "${anime_quote}" not in content
        assert QUOTE not in content
        assert content == "前\n\n后"
        mock_quote.assert_not_called()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_text_style_appends_single_quote_at_tail(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "text",
                "include_anime_quote": True,
                "body": '{"content": ""}',
            }
        )
        content = notifier.render_content(_info(_report()))
        assert content.endswith(QUOTE)
        assert content.count(QUOTE) == 1
        assert "变化统计" in content
        mock_quote.assert_called_once()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_text_style_placeholder_infers_on_across_style_switch(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "text",
                "body": '{"content": "${anime_quote}"}',
            }
        )
        assert notifier.include_anime_quote is True
        content = notifier.render_content(_info())
        assert content.endswith(QUOTE)
        assert content.count(QUOTE) == 1

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_markdown_style_appends_blockquote(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "markdown",
                "include_anime_quote": True,
                "body": '{"content": ""}',
            }
        )
        content = notifier.render_content(_info(_report()))
        assert content.endswith(f"> {QUOTE}")
        assert content.count(QUOTE) == 1
        assert "\n\n> " in content
        mock_quote.assert_called_once()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_builtin_styles_off_do_not_fetch_or_display(self, mock_quote):
        for style, expected_prefix in (("text", "项目: 示例项目"), ("markdown", "## 示例项目")):
            notifier = GenericWebhookNotifier(
                {
                    "enabled": True,
                    "url": "http://example.invalid/hook",
                    "style": style,
                    "include_anime_quote": False,
                    "body": '{"content": "${anime_quote}"}',
                }
            )
            content = notifier.render_content(_info())
            assert content.startswith(expected_prefix)
            assert QUOTE not in content
            assert "${anime_quote}" not in content
        mock_quote.assert_not_called()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_custom_without_placeholder_explicit_on_appends_to_content(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "custom",
                "include_anime_quote": True,
                "body": '{"content": "自定义正文", "message_type": "text"}',
            }
        )
        body = json.loads(notifier.build_body(_info()))
        assert body["content"] == f"自定义正文\n\n{QUOTE}"
        assert body["message_type"] == "text"
        assert body["content"].count(QUOTE) == 1
        assert notifier.render_content(_info()) == f"自定义正文\n\n{QUOTE}"
        assert mock_quote.call_count == 2

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_custom_on_without_content_does_not_fetch_or_append(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "custom",
                "include_anime_quote": True,
                "body": '{"title": "没有 content"}',
            }
        )
        body = json.loads(notifier.build_body(_info()))
        assert body == {"title": "没有 content"}
        mock_quote.assert_not_called()


class TestIncludeAnimeQuoteConfig:
    def test_merge_and_validate_infer_from_legacy_body(self):
        with_placeholder = ConfigManager.merge_config(
            {"generic_webhook": {"style": "text", "body": '{"content": "${anime_quote}"}'}},
            DEFAULT_CONFIG,
        )
        assert with_placeholder["generic_webhook"]["include_anime_quote"] is True

        without_placeholder = ConfigManager.merge_config(
            {"generic_webhook": {"style": "custom", "body": '{"content": "正文"}'}},
            DEFAULT_CONFIG,
        )
        assert without_placeholder["generic_webhook"]["include_anime_quote"] is False

        explicit_off = ConfigManager.merge_config(
            {
                "generic_webhook": {
                    "include_anime_quote": False,
                    "body": '{"content": "${anime_quote}"}',
                }
            },
            DEFAULT_CONFIG,
        )
        assert explicit_off["generic_webhook"]["include_anime_quote"] is False

    @pytest.mark.parametrize("raw, expected", [("false", False), ("true", True), (0, False), (1, True)])
    def test_validate_config_coerces_boolean(self, raw, expected):
        config = {
            "generic_webhook": {
                "style": "text",
                "include_anime_quote": raw,
                "body": '{"content": "正文"}',
            }
        }
        assert ConfigManager.validate_config(config) is True
        assert config["generic_webhook"]["include_anime_quote"] is expected

    def test_validate_config_rejects_invalid_boolean(self):
        config = {"generic_webhook": {"include_anime_quote": "maybe", "body": "{}"}}
        assert ConfigManager.validate_config(config) is False

    def test_validate_config_infers_missing_field(self):
        config = {"generic_webhook": {"style": "text", "body": '{"content": "${anime_quote}"}'}}
        assert ConfigManager.validate_config(config) is True
        assert config["generic_webhook"]["include_anime_quote"] is True

    def test_normalize_task_config_infers_and_preserves_explicit(self):
        config = normalize_config(
            {"generic_webhook": {"style": "text", "body": '{"content": "${anime_quote}"}'}}
        )
        assert config["generic_webhook"]["include_anime_quote"] is True

        config = normalize_config(
            {"generic_webhook": {"style": "custom", "body": '{"content": "正文"}'}}
        )
        assert config["generic_webhook"]["include_anime_quote"] is False

        config = normalize_config(
            {
                "generic_webhook": {
                    "style": "text",
                    "include_anime_quote": False,
                    "body": '{"content": "${anime_quote}"}',
                }
            }
        )
        assert config["generic_webhook"]["include_anime_quote"] is False

    def test_normalize_existing_task_infers_from_base_body(self):
        old_task = {
            "monitor": {"project_name": "旧任务"},
            "generic_webhook": {"style": "text", "body": '{"content": "${anime_quote}"}'},
        }
        config = normalize_config({"generic_webhook": {"style": "markdown"}}, base_config=old_task)
        assert config["generic_webhook"]["include_anime_quote"] is True

    def test_ensure_legacy_defaults_infers_missing_field(self):
        legacy = {
            "generic_webhook": {
                "style": "custom",
                "body": '{"content": "${anime_quote}"}',
            }
        }
        result = ensure_legacy_defaults(legacy)
        assert result["generic_webhook"]["include_anime_quote"] is True


class TestStaticContentLinks:
    @staticmethod
    def _body_with_links():
        content = (
            "原模板正文\n"
            "资源甲 🎬\n"
            "https://example.com/a\n"
            "提取码：ab12\n"
            "资源乙\n"
            "https://example.com/b?x=1&y=2\n"
            "重复资源\n"
            "https://example.com/a\n"
            "动态链接\n"
            "https://example.com/${project_name}\n"
            "按行动态\n"
            "${report_url}\n"
            "https://example.com/static-after-var\n"
            "${anime_quote}"
        )
        return json.dumps({"content": content, "message_type": "text"}, ensure_ascii=False)

    @staticmethod
    def _expected_link_block(with_static_after_var=True):
        lines = [
            "资源甲",
            "https://example.com/a",
            "提取码：ab12",
            "资源乙",
            "https://example.com/b?x=1&y=2",
        ]
        if with_static_after_var:
            lines.append("https://example.com/static-after-var")
        return "\n".join(lines)

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_text_style_extracts_static_links_before_quote(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "text",
                "include_anime_quote": True,
                "body": self._body_with_links(),
            }
        )
        content = notifier.render_content(_info(_report()))
        link_block = self._expected_link_block()
        assert link_block in content
        assert content.endswith(f"{link_block}\n\n{QUOTE}")
        assert content.count("https://example.com/a") == 1
        assert "🎬" not in content
        assert "${project_name}" not in content
        assert "${report_url}" not in content
        assert "https://example.com/${project_name}" not in content
        assert content.index("https://example.com/a") < content.index("https://example.com/b?x=1&y=2")
        assert content.index("https://example.com/b?x=1&y=2") < content.index(QUOTE)

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_markdown_style_extracts_links_before_blockquote(self, mock_quote):
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "markdown",
                "include_anime_quote": True,
                "body": self._body_with_links(),
            }
        )
        content = notifier.render_content(_info(_report()))
        link_block = "\n".join(
            [
                "[资源甲](https://example.com/a)",
                "提取码：ab12",
                "[资源乙](https://example.com/b?x=1&y=2)",
                "<https://example.com/static-after-var>",
            ]
        )
        assert f"{link_block}\n\n> {QUOTE}" in content
        assert content.endswith(f"> {QUOTE}")
        assert content.count("https://example.com/a") == 1
        assert "🎬" not in content
        assert content.count("https://example.com/static-after-var") == 1

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_markdown_style_preserves_explicit_links_code_dedupe_and_order(self, mock_quote):
        body_content = (
            "[资源甲 🎬](https://example.com/a?x=1&y=2) 提取码：ab12\n"
            "[资源乙](https://example.com/b)\n"
            "[资源甲重复](https://example.com/a?x=1&y=2)\n"
            "[点击](javascript:alert(1))\n"
            "${anime_quote}"
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "markdown",
                "include_anime_quote": True,
                "body": json.dumps({"content": body_content}, ensure_ascii=False),
            }
        )
        content = notifier.render_content(_info())
        assert "[资源甲](https://example.com/a?x=1&y=2)" in content
        assert "提取码：ab12" in content
        assert "[资源乙](https://example.com/b)" in content
        assert "[资源甲](\n" not in content
        assert content.count("https://example.com/a?x=1&y=2") == 1
        assert "🎬" not in content
        assert "javascript:" not in content
        assert content.index("[资源甲](https://example.com/a?x=1&y=2)") < content.index("提取码：ab12")
        assert content.index("提取码：ab12") < content.index("[资源乙](https://example.com/b)")
        assert content.index("[资源乙](https://example.com/b)") < content.index(QUOTE)

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_markdown_style_supports_autolinks_and_balanced_parentheses(self, mock_quote):
        body_content = (
            "<https://example.com/auto?x=1&y=2>\n"
            "[维基](https://example.com/wiki/Foo_(bar))\n"
            "资源丙 🎬\n"
            "<https://example.com/c>\n"
            "资源丁\n"
            "https://example.com/wiki/Baz_(qux)?a=1&b=2\n"
            "${anime_quote}"
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "markdown",
                "include_anime_quote": True,
                "body": json.dumps({"content": body_content}, ensure_ascii=False),
            }
        )
        content = notifier.render_content(_info())
        assert "<https://example.com/auto?x=1&y=2>" in content
        assert "[维基](https://example.com/wiki/Foo_(bar))" in content
        assert "[资源丙](https://example.com/c)" in content
        assert "[资源丁](https://example.com/wiki/Baz_(qux)?a=1&b=2)" in content
        assert "🎬" not in content

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_markdown_style_converts_legacy_label_and_bare_url_to_single_line_link(self, mock_quote):
        body_content = (
            "资源甲 🎬\nhttps://example.com/a\n提取码：ab12\n"
            "资源乙\nhttps://example.com/b（提取码：cd34）\n${anime_quote}"
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "markdown",
                "include_anime_quote": True,
                "body": json.dumps({"content": body_content}, ensure_ascii=False),
            }
        )
        content = notifier.render_content(_info())
        assert "[资源甲](https://example.com/a)\n提取码：ab12" in content
        assert "[资源乙](https://example.com/b)\n提取码：cd34" in content
        assert "资源甲\nhttps://example.com/a" not in content
        assert "🎬" not in content

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_markdown_style_does_not_extract_dynamic_urls(self, mock_quote):
        body_content = (
            "动态\nhttps://example.com/${project_name}\n"
            "[动态](https://example.com/${report_id})\n"
            "<https://example.com/${anime_quote}>\n"
            "静态\nhttps://example.com/static\n"
            "${anime_quote}"
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "markdown",
                "include_anime_quote": True,
                "body": json.dumps({"content": body_content}, ensure_ascii=False),
            }
        )
        content = notifier.render_content(_info())
        assert "${" not in content
        assert "https://example.com/${" not in content
        assert "[静态](https://example.com/static)" in content

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_markdown_style_skips_links_already_in_summary(self, mock_quote):
        body_content = "资源\nhttps://example.com/report\n提取码：r1\n${anime_quote}"
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "markdown",
                "include_anime_quote": True,
                "report_url": "https://example.com/report",
                "body": json.dumps({"content": body_content}, ensure_ascii=False),
            }
        )
        content = notifier.render_content(_info(_report()))
        assert content.count("https://example.com/report") == 1
        assert "提取码：r1" not in content

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_markdown_style_never_creates_script_links(self, mock_quote):
        body_content = (
            "[点击](javascript:alert(1))\n"
            "<javascript:alert(1)>\n"
            "[坏](data:text/html,<script>alert(1)</script>)\n"
            "[好](https://example.com/safe)\n"
            "${anime_quote}"
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "markdown",
                "include_anime_quote": True,
                "body": json.dumps({"content": body_content}, ensure_ascii=False),
            }
        )
        content = notifier.render_content(_info())
        assert "[好](https://example.com/safe)" in content
        assert "javascript:" not in content
        assert "data:" not in content

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_text_style_explicit_markdown_link_stays_plain_text(self, mock_quote):
        body_content = "[资源甲 🎬](https://example.com/a?x=1&y=2) 提取码：ab12\n${anime_quote}"
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "text",
                "include_anime_quote": True,
                "body": json.dumps({"content": body_content}, ensure_ascii=False),
            }
        )
        content = notifier.render_content(_info())
        assert "资源甲\nhttps://example.com/a?x=1&y=2\n提取码：ab12" in content
        assert "[资源甲]" not in content
        assert "🎬" not in content

    def test_custom_style_does_not_rewrite_markdown_links(self):
        body = json.dumps(
            {"content": "[资源](https://example.com/a)\n<https://example.com/b>\n${project_name}"},
            ensure_ascii=False,
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "custom",
                "body": body,
            }
        )
        assert notifier.render_content(_info()) == (
            "[资源](https://example.com/a)\n<https://example.com/b>\n示例项目"
        )

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_text_style_keeps_links_without_quote_and_skips_existing_report_url(self, mock_quote):
        body_content = (
            "资源\n"
            "https://example.com/report\n"
            "提取码：r1\n"
            "${anime_quote}"
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "text",
                "include_anime_quote": False,
                "report_url": "https://example.com/report",
                "body": json.dumps({"content": body_content}, ensure_ascii=False),
            }
        )
        content = notifier.render_content(_info(_report()))
        assert content.count("https://example.com/report") == 1
        assert "提取码：r1" not in content
        assert QUOTE not in content
        mock_quote.assert_not_called()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote", return_value=QUOTE)
    def test_build_body_keeps_original_json_and_decodes_escaped_content(self, mock_quote):
        body = (
            '{"content": "资源\\nhttps:\\/\\/example.com/a\\n提取码：z9\\n${anime_quote}",'
            ' "umo": "bot:GroupMessage:1", "message_type": "text"}'
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "text",
                "include_anime_quote": True,
                "body": body,
            }
        )
        payload = json.loads(notifier.build_body(_info()))
        assert payload["umo"] == "bot:GroupMessage:1"
        assert payload["message_type"] == "text"
        assert "资源\nhttps://example.com/a\n提取码：z9" in payload["content"]
        assert payload["content"].endswith(QUOTE)
        assert notifier.body_template == body

    def test_custom_style_unchanged(self):
        body = json.dumps(
            {
                "content": (
                    "开头 🎬\n资源甲\nhttps://example.com/a\n提取码：ab12\n"
                    "重复\nhttps://example.com/a\n结尾"
                ),
                "message_type": "text",
            },
            ensure_ascii=False,
        )
        notifier = GenericWebhookNotifier(
            {
                "enabled": True,
                "url": "http://example.invalid/hook",
                "style": "custom",
                "body": body,
            }
        )
        content = notifier.render_content(_info())
        assert content.count("https://example.com/a") == 2
        assert content.startswith("开头 🎬")
        assert content.endswith("结尾")

    def test_config_roundtrip_and_preview_keep_original_links(self):
        body = self._body_with_links()
        config = {
            "generic_webhook": {
                "style": "text",
                "include_anime_quote": True,
                "body": body,
            }
        }
        assert ConfigManager.validate_config(config) is True
        assert config["generic_webhook"]["body"] == body
        normalized = normalize_config(config)
        assert normalized["generic_webhook"]["body"] == body
        assert normalized["generic_webhook"]["style"] == "text"

        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(preview_bp)
        with app.test_client() as client:
            response = client.post("/api/tasks/preview", json={"config": normalized})
        assert response.status_code == 200
        content = response.get_json()["content"]
        assert self._expected_link_block() in content
        assert content.endswith(f"{self._expected_link_block()}\n\n{SAMPLE_ANIME_QUOTE}")
        assert content.count("https://example.com/a") == 1

    def test_ui_preserves_body_and_describes_link_retention(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        tasks_form = open(os.path.join(root, "app", "static", "js", "tasks-form.js"), encoding="utf-8").read()
        assert "原 content 中的静态 http(s) 链接" in tasks_form
        assert "[标签](https://" in tasks_form
        assert "&lt;https://" in tasks_form
        assert "文档: [查看说明](https://example.com/docs)" not in tasks_form
        assert "data-json-field=\"generic_webhook.body\"" in tasks_form
        assert "U.setPath(config, path, raw);" in tasks_form
        assert "panel.hidden = panel.dataset.stylePanel !== style;" in tasks_form


class TestIncludeAnimeQuotePreview:
    @pytest.fixture
    def client(self):
        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(preview_bp)
        with app.test_client() as client:
            yield client

    @pytest.mark.parametrize("style", ["text", "markdown"])
    @patch("core.notifier.generic_webhook_notifier.get_anime_quote")
    @patch("core.notifier.message_builder.get_anime_quote")
    @patch("requests.request")
    def test_builtin_preview_uses_local_sample_without_network(
        self, mock_request, mock_builder_quote, mock_notifier_quote, style, client
    ):
        config = {
            "generic_webhook": {
                "style": style,
                "include_anime_quote": True,
                "body": '{"content": ""}',
            }
        }
        response = client.post("/api/tasks/preview", json={"config": config})
        assert response.status_code == 200
        content = response.get_json()["content"]
        if style == "markdown":
            assert content.endswith(f"> {SAMPLE_ANIME_QUOTE}")
        else:
            assert content.endswith(SAMPLE_ANIME_QUOTE)
        assert content.count(SAMPLE_ANIME_QUOTE) == 1
        mock_request.assert_not_called()
        mock_builder_quote.assert_not_called()
        mock_notifier_quote.assert_not_called()

    @patch("core.notifier.generic_webhook_notifier.get_anime_quote")
    @patch("requests.request")
    def test_custom_preview_uses_local_sample_and_respects_toggle(
        self, mock_request, mock_quote, client
    ):
        config = {
            "generic_webhook": {
                "style": "custom",
                "body": '{"content": "前\\n${anime_quote}\\n后"}',
            }
        }
        response = client.post("/api/tasks/preview", json={"config": config})
        assert response.status_code == 200
        assert response.get_json()["content"] == f"前\n{SAMPLE_ANIME_QUOTE}\n后"
        mock_request.assert_not_called()
        mock_quote.assert_not_called()

        config["generic_webhook"]["include_anime_quote"] = False
        response = client.post("/api/tasks/preview", json={"config": config})
        assert response.status_code == 200
        content = response.get_json()["content"]
        assert SAMPLE_ANIME_QUOTE not in content
        assert "${anime_quote}" not in content
        mock_request.assert_not_called()
        mock_quote.assert_not_called()


def test_ui_contains_include_anime_quote_control_and_default():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tasks_form = open(os.path.join(root, "app", "static", "js", "tasks-form.js"), encoding="utf-8").read()
    tasks_html = open(os.path.join(root, "app", "templates", "tasks.html"), encoding="utf-8").read()
    assert "generic_webhook.include_anime_quote" in tasks_form
    assert "include_anime_quote: true" in tasks_form
    assert "显示名言" in tasks_form
    assert tasks_html
