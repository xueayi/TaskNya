# -*- coding: utf-8 -*-
"""
邮件通知模块

通过 SMTP 发送通知邮件。
"""

import html
import logging
import smtplib
import ssl
import time
from email.mime.text import MIMEText
from email.header import Header
from typing import Dict, Any

from core.notifier.base import BaseNotifier
from core.notifier.message_builder import MessageBuilder, strip_emoji

logger = logging.getLogger(__name__)


def _parse_retry_count(value: Any, default: int = 0) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(count, 0), 5)


class EmailNotifier(BaseNotifier):
    """
    邮件通知器

    使用 SMTP 发送任务完成通知邮件。
    """

    def __init__(self, email_config: Dict[str, Any]):
        email_config = email_config if isinstance(email_config, dict) else {}
        self.config = email_config
        self._enabled = email_config.get("enabled", False)
        self.server = email_config.get("smtp_server", "")
        try:
            self.port = int(email_config.get("smtp_port", 465))
        except (TypeError, ValueError):
            self.port = 465
        self.user = email_config.get("smtp_user", "")
        self.password = email_config.get("smtp_password", "")
        self.sender = email_config.get("sender", self.user)
        self.recipient = email_config.get("recipient", "")
        self.use_ssl = email_config.get("use_ssl", True)
        self.title = strip_emoji(email_config.get("title", "TaskNya 任务完成通知"))
        self.footer = email_config.get("footer", "此邮件由 TaskNya 自动发送")
        self.custom_text_enabled = email_config.get("custom_text_enabled", False)
        self.custom_text_mode = email_config.get("custom_text_mode", "template")
        self.custom_text = email_config.get("custom_text", "")
        self.retry_count = _parse_retry_count(email_config.get("retry_count", 0))
        self.message_builder = MessageBuilder(email_config)

    @property
    def enabled(self) -> bool:
        return (
            bool(self._enabled)
            and bool(self.server)
            and bool(self.user)
            and bool(self.recipient)
        )

    def render_content(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        """渲染邮件 HTML 正文（不发送网络请求）。"""
        return self._build_email_content(training_info, fetch_anime_quote=fetch_anime_quote)

    def _build_email_content(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        if self.custom_text_enabled and self.custom_text:
            context = self.message_builder.build_context(training_info)
            if not fetch_anime_quote:
                context["anime_quote"] = ""
            custom = MessageBuilder.replace_variables(
                self.custom_text, context, fetch_anime_quote=fetch_anime_quote
            )
            if self.custom_text_mode == "template":
                escaped = html.escape(custom, quote=True)
                return f"<html><body><pre>{escaped}</pre></body></html>"
            default_html = self.message_builder.build_html_content(training_info)
            insert_point = default_html.rfind('</div>\n        <div class="footer">')
            escaped = html.escape(custom, quote=True)
            if insert_point > 0:
                custom_section = (
                    f'<div class="info-item"><span class="info-label">附加信息:</span>'
                    f"<br><pre>{escaped}</pre></div>"
                )
                return default_html[:insert_point] + custom_section + default_html[insert_point:]
            return default_html + f"<pre>{escaped}</pre>"
        return self.message_builder.build_html_content(training_info)

    def send(self, training_info: Dict[str, Any]) -> bool:
        """发送邮件通知。"""
        if not self.enabled:
            logger.info("邮件通知已禁用或配置不完整")
            return False

        html_content = self._build_email_content(training_info)

        recipients = [
            r.strip()
            for r in str(self.recipient).replace(";", ",").split(",")
            if r.strip()
        ]
        if not recipients:
            logger.warning("没有有效的邮件收件人地址")
            return False

        msg = MIMEText(html_content, "html", "utf-8")
        msg["From"] = self.sender
        msg["To"] = ", ".join(recipients)
        msg["Subject"] = Header(self.title, "utf-8")

        return self._send_with_retry(msg, recipients)

    def _send_with_retry(self, msg: MIMEText, recipients) -> bool:
        last_error = None
        for attempt in range(self.retry_count + 1):
            try:
                if self._do_send(msg, recipients):
                    return True
                if attempt < self.retry_count:
                    wait_time = min(2 ** attempt, 5)
                    logger.info(f"邮件发送失败，{wait_time} 秒后重试 ({attempt + 1}/{self.retry_count})")
                    time.sleep(wait_time)
            except Exception as e:
                last_error = e
                if attempt < self.retry_count:
                    wait_time = min(2 ** attempt, 5)
                    logger.warning(f"邮件发送异常: {e}，{wait_time} 秒后重试 ({attempt + 1}/{self.retry_count})")
                    time.sleep(wait_time)
        if last_error:
            logger.error(f"发送邮件时发生异常: {str(last_error)}")
        return False

    def _do_send(self, msg: MIMEText, recipients) -> bool:
        try:
            context = ssl.create_default_context()

            if self.use_ssl:
                logger.debug(f"正在通过 SSL 连接到 {self.server}:{self.port}...")
                server = smtplib.SMTP_SSL(self.server, self.port, context=context, timeout=30)
            else:
                logger.debug(f"正在连接到 {self.server}:{self.port}...")
                server = smtplib.SMTP(self.server, self.port, timeout=30)

            try:
                server.ehlo()

                if not self.use_ssl:
                    if server.has_extn("STARTTLS"):
                        logger.debug("正在发送 STARTTLS...")
                        server.starttls(context=context)
                        server.ehlo()

                if self.user and self.password:
                    logger.debug(f"正在登录 SMTP 用户: {self.user}...")
                    server.login(self.user, self.password)

                server.sendmail(self.sender, recipients, msg.as_string())
                logger.info(f"成功发送通知邮件到 {', '.join(recipients)}")
                return True

            finally:
                try:
                    server.quit()
                except Exception:
                    pass

        except smtplib.SMTPException as e:
            logger.error(f"SMTP 错误: {str(e)}")
            return False
        except Exception as e:
            logger.error(f"发送邮件时发生异常: {str(e)}")
            return False
