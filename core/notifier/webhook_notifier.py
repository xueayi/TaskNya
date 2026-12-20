# -*- coding: utf-8 -*-
"""
Webhook 通知模块

通过 HTTP Webhook 发送通知消息。
当前支持飞书格式，可扩展支持其他平台。
"""

import json
import logging
import time
from typing import Dict, Any, Optional

import requests

from core.notifier.base import BaseNotifier
from core.notifier.message_builder import MessageBuilder

logger = logging.getLogger(__name__)


def _parse_retry_count(value: Any, default: int = 0) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(count, 0), 5)


def _parse_response_payload(response: Any) -> Optional[Dict[str, Any]]:
    data = None
    try:
        data = response.json()
    except Exception:
        data = None
    if isinstance(data, dict):
        return data
    text = getattr(response, "text", None)
    if isinstance(text, str) and text.strip():
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, TypeError, ValueError):
            return None
    return None


class WebhookNotifier(BaseNotifier):
    """
    Webhook 通知器

    通过 HTTP POST 请求向 Webhook URL 发送通知。
    当前实现飞书消息格式，支持有限重试与响应错误检查。
    """

    def __init__(self, webhook_config: Dict[str, Any]):
        webhook_config = webhook_config if isinstance(webhook_config, dict) else {}
        self.config = webhook_config
        self._enabled = webhook_config.get("enabled", False)
        self.url = webhook_config.get("url", "")
        self.title = webhook_config.get("title", "任务完成通知")
        self.color = webhook_config.get("color", "green")
        self.footer = webhook_config.get("footer", "此消息由TaskNya发送")
        self.custom_text_enabled = webhook_config.get("custom_text_enabled", False)
        self.custom_text_mode = webhook_config.get("custom_text_mode", "template")
        self.custom_text = webhook_config.get("custom_text", "")
        self.retry_count = _parse_retry_count(webhook_config.get("retry_count", 0))
        try:
            self.timeout = float(webhook_config.get("timeout", 10))
            if self.timeout <= 0:
                self.timeout = 10
        except (TypeError, ValueError):
            self.timeout = 10
        self.message_builder = MessageBuilder(webhook_config)

    @property
    def enabled(self) -> bool:
        return bool(self._enabled) and bool(self.url)

    def render_content(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        """渲染消息正文（不发送网络请求）。"""
        return self._build_content(training_info, fetch_anime_quote=fetch_anime_quote)

    def send(self, training_info: Dict[str, Any]) -> bool:
        """发送通知。"""
        if not self.enabled:
            logger.info("Webhook通知已禁用或URL为空")
            return False

        content = self._build_content(training_info)
        message = self._build_feishu_message(content)
        return self._send_with_retry(message)

    def _build_content(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        if self.custom_text_enabled and self.custom_text:
            context = self.message_builder.build_context(training_info)
            if not fetch_anime_quote:
                context["anime_quote"] = ""
            custom = MessageBuilder.replace_variables(
                self.custom_text, context, fetch_anime_quote=fetch_anime_quote
            )
            if self.custom_text_mode == "template":
                return custom
            default_content = self.message_builder.build_message_content(training_info)
            return default_content + "\n\n" + custom
        return self.message_builder.build_message_content(training_info)

    def _build_feishu_message(self, content: str) -> Dict[str, Any]:
        """构建飞书消息格式。"""
        return {
            "msg_type": "interactive",
            "card": {
                "config": {
                    "wide_screen_mode": True
                },
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": self.title
                    },
                    "template": self.color
                },
                "elements": [
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": content
                        }
                    },
                    {
                        "tag": "hr"
                    },
                    {
                        "tag": "note",
                        "elements": [
                            {
                                "tag": "plain_text",
                                "content": self.footer
                            }
                        ]
                    }
                ]
            }
        }

    def _send_with_retry(self, message: Dict[str, Any]) -> bool:
        last_error = None
        for attempt in range(self.retry_count + 1):
            try:
                if self._do_send(message):
                    return True
                if attempt < self.retry_count:
                    wait_time = min(2 ** attempt, 5)
                    logger.info(f"飞书通知失败，{wait_time} 秒后重试 ({attempt + 1}/{self.retry_count})")
                    time.sleep(wait_time)
            except Exception as e:
                last_error = e
                if attempt < self.retry_count:
                    wait_time = min(2 ** attempt, 5)
                    logger.warning(f"飞书通知异常: {e}，{wait_time} 秒后重试 ({attempt + 1}/{self.retry_count})")
                    time.sleep(wait_time)
        if last_error:
            logger.error(f"发送通知失败: {last_error}")
        return False

    def _do_send(self, message: Dict[str, Any]) -> bool:
        try:
            response = requests.post(
                self.url,
                headers={"Content-Type": "application/json"},
                data=json.dumps(message, ensure_ascii=False),
                timeout=self.timeout,
            )

            if not (200 <= response.status_code < 300):
                text = getattr(response, "text", "")
                if not isinstance(text, str):
                    text = str(text)
                logger.error(f"发送通知失败: {response.status_code} - {text[:200]}")
                return False

            payload = _parse_response_payload(response)
            if isinstance(payload, dict):
                if payload.get("success") is False:
                    logger.error(f"飞书通知返回失败: {payload}")
                    return False
                for key in ("code", "StatusCode"):
                    if key in payload and payload.get(key) not in (0, "0", None):
                        logger.error(f"飞书通知返回错误: {payload}")
                        return False

            logger.info("成功发送通知到飞书")
            return True

        except requests.exceptions.Timeout:
            logger.error("发送通知超时")
            raise
        except Exception as e:
            logger.error(f"发送通知时发生异常: {str(e)}")
            raise
