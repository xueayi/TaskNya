# -*- coding: utf-8 -*-
"""
企业微信 Webhook 通知模块

通过企业微信群机器人 Webhook 发送通知。
支持 text 和 markdown 两种消息格式，包含有限重试与响应错误检查。
"""

import json
import logging
import re
import time
from typing import Dict, Any, Optional

import requests

from core.notifier.base import BaseNotifier
from core.notifier.message_builder import MessageBuilder, render_task_content
from core.utils.anime_quote import get_anime_quote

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


class WeComNotifier(BaseNotifier):
    """
    企业微信 Webhook 通知器

    通过 HTTP POST 向企业微信群机器人 Webhook URL 发送通知。
    支持 text（纯文本）和 markdown 消息格式。
    """

    def __init__(self, wecom_config: Dict[str, Any]):
        wecom_config = wecom_config if isinstance(wecom_config, dict) else {}
        self.config = wecom_config
        self._enabled = wecom_config.get("enabled", False)
        self.url = wecom_config.get("url", "")
        self.title = wecom_config.get("title", "任务完成通知")
        self.footer = wecom_config.get("footer", "此消息由 TaskNya 发送")
        self.msg_type = str(wecom_config.get("msg_type", "markdown") or "markdown").lower()
        if self.msg_type not in ("text", "markdown"):
            self.msg_type = "markdown"
        self.custom_text_enabled = wecom_config.get("custom_text_enabled", False)
        self.custom_text_mode = wecom_config.get("custom_text_mode", "template")
        self.custom_text = wecom_config.get("custom_text", "")
        self.retry_count = _parse_retry_count(wecom_config.get("retry_count", 0))
        try:
            self.timeout = float(wecom_config.get("timeout", 10))
            if self.timeout <= 0:
                self.timeout = 10
        except (TypeError, ValueError):
            self.timeout = 10
        self.message_builder = MessageBuilder(wecom_config)

    @property
    def enabled(self) -> bool:
        return bool(self._enabled) and bool(self.url)

    def render_content(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        """渲染企业微信消息正文（不发送网络请求）。"""
        return self._build_content(training_info, fetch_anime_quote=fetch_anime_quote)

    def send(self, training_info: Dict[str, Any]) -> bool:
        """发送通知。"""
        if not self.enabled:
            logger.info("企业微信通知已禁用或 URL 为空")
            return False

        content = self._build_content(training_info)
        message = self._build_wecom_message(content)
        return self._send_with_retry(message)

    def _default_content(self, training_info: Dict[str, Any]) -> str:
        if self.msg_type == "text":
            return render_task_content(training_info, self.config, style="text")
        return self.message_builder.build_message_content(training_info)

    def _build_content(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        if self.custom_text_enabled and self.custom_text:
            context = self._build_context(training_info, fetch_anime_quote=fetch_anime_quote)
            custom = self._replace_variables(self.custom_text, context)
            if self.custom_text_mode == "template":
                content = custom
            else:
                content = self._default_content(training_info) + "\n\n" + custom
        else:
            content = self._default_content(training_info)

        if self.msg_type == "markdown":
            if self.title:
                content = f"## {self.title}\n\n{content}"
            if self.footer:
                content = f"{content}\n\n---\n> {self.footer}"
        else:
            if self.title:
                content = f"【{self.title}】\n\n{content}"
            if self.footer:
                content = f"{content}\n\n{self.footer}"

        return content

    def _build_wecom_message(self, content: str) -> Dict[str, Any]:
        if self.msg_type == "text":
            return {
                "msgtype": "text",
                "text": {
                    "content": content
                }
            }
        return {
            "msgtype": "markdown",
            "markdown": {
                "content": content
            }
        }

    def _build_context(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> Dict[str, str]:
        context = self.message_builder.build_context(training_info)
        if self.custom_text and "${anime_quote}" in self.custom_text:
            context["anime_quote"] = get_anime_quote() if fetch_anime_quote else ""
        else:
            context["anime_quote"] = ""
        return context

    @staticmethod
    def _replace_variables(template: str, context: Dict[str, str]) -> str:
        def replace(match):
            var_name = match.group(1)
            return str(context.get(var_name, match.group(0)))

        return re.sub(r"\$\{(\w+)\}", replace, template)

    def _send_with_retry(self, message: Dict[str, Any]) -> bool:
        last_error = None
        for attempt in range(self.retry_count + 1):
            try:
                if self._do_send(message):
                    return True
                if attempt < self.retry_count:
                    wait_time = min(2 ** attempt, 5)
                    logger.info(f"企业微信通知失败，{wait_time} 秒后重试 ({attempt + 1}/{self.retry_count})")
                    time.sleep(wait_time)
            except Exception as e:
                last_error = e
                if attempt < self.retry_count:
                    wait_time = min(2 ** attempt, 5)
                    logger.warning(f"企业微信通知异常: {e}，{wait_time} 秒后重试 ({attempt + 1}/{self.retry_count})")
                    time.sleep(wait_time)
        if last_error:
            logger.error(f"企业微信通知发送异常: {str(last_error)}")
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
                logger.error(f"企业微信请求失败: {response.status_code} - {text[:200]}")
                return False

            payload = _parse_response_payload(response)
            if not isinstance(payload, dict):
                logger.error("企业微信返回内容无法解析")
                return False

            errcode = payload.get("errcode", 0)
            if errcode in (0, "0", None):
                logger.info("成功发送通知到企业微信")
                return True

            logger.error(f"企业微信返回错误: {payload}")
            return False

        except requests.exceptions.Timeout:
            logger.error("企业微信通知发送超时")
            raise
        except Exception as e:
            logger.error(f"企业微信通知发送异常: {str(e)}")
            raise
