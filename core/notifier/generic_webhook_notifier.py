# -*- coding: utf-8 -*-
"""
通用 Webhook 通知模块

支持多种 HTTP 方法和自定义模板的通用 Webhook 通知器。
支持 custom / text / markdown 三种内容风格，可配置重试机制和变量替换。
"""

import copy
import json
import logging
import re
import time
from typing import Dict, Any, Optional, List

import requests

from core.notifier.base import BaseNotifier
from core.notifier.message_builder import (
    build_notification_context,
    format_file_list,
    parse_max_items,
    render_task_content,
)
from core.utils.anime_quote import get_anime_quote

logger = logging.getLogger(__name__)


def _parse_retry_count(value: Any, default: int = 0) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(count, 0), 5)


class GenericWebhookNotifier(BaseNotifier):
    """
    通用 Webhook 通知器

    支持 POST/PUT/GET/DELETE/PATCH 请求，自定义 Headers 和 Body，
    以及变量替换和内置模板。

    配置项:
        - style: custom（默认，兼容旧 body 模板）/ text / markdown
        - max_items: 明细条数上限，默认 10
        - report_url: 报告链接，可写入正文与 ${report_url} 变量
        - body: 自定义 Body（字符串或字典）；text/markdown 风格下保留原 JSON 结构，仅替换 content
        - retry_count: 重试次数 (0-5)
        - timeout: 请求超时（秒）
    """

    ALLOWED_METHODS = ["POST", "PUT", "GET", "DELETE", "PATCH"]
    ALLOWED_STYLES = ["custom", "text", "markdown"]

    def __init__(self, config: Dict[str, Any]):
        config = config if isinstance(config, dict) else {}
        self.config = config
        self._enabled = config.get("enabled", False)
        self.url = config.get("url", "")
        self.method = str(config.get("method", "POST")).upper()
        self.headers = config.get("headers", {"Content-Type": "application/json"})
        self.body_template = config.get("body", "")
        self.retry_count = _parse_retry_count(config.get("retry_count", 0))
        try:
            self.timeout = float(config.get("timeout", 10))
            if self.timeout <= 0:
                self.timeout = 10
        except (TypeError, ValueError):
            self.timeout = 10

        self.style = str(config.get("style", "custom") or "custom").strip().lower()
        if self.style not in self.ALLOWED_STYLES:
            logger.warning(f"不支持的通用 Webhook 风格 '{self.style}'，已回退到 custom")
            self.style = "custom"
        self.max_items = parse_max_items(config.get("max_items", 10))
        self.report_url = config.get("report_url", "") or ""

        if self.method not in self.ALLOWED_METHODS:
            logger.warning(f"不支持的 HTTP 方法 '{self.method}'，已回退到 POST")
            self.method = "POST"

        if isinstance(self.headers, str):
            try:
                parsed_headers = json.loads(self.headers)
                self.headers = parsed_headers if isinstance(parsed_headers, dict) else {
                    "Content-Type": "application/json"
                }
            except json.JSONDecodeError:
                logger.warning("Headers 格式无效，使用默认值")
                self.headers = {"Content-Type": "application/json"}
        elif not isinstance(self.headers, dict):
            self.headers = {"Content-Type": "application/json"}

    @property
    def enabled(self) -> bool:
        return bool(self._enabled) and bool(self.url)

    def send(self, training_info: Dict[str, Any]) -> bool:
        """发送通知。"""
        if not self.enabled:
            logger.info("通用 Webhook 通知已禁用或 URL 为空")
            return False

        body = self.build_body(training_info)
        return self._send_with_retry(body)

    def build_body(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        """构建最终请求 Body（JSON 字符串）。"""
        context = self._build_context(training_info, fetch_anime_quote=fetch_anime_quote)
        return self._get_body(context, training_info=training_info)

    def render_content(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        """
        渲染通知正文内容，不发起任何网络请求（默认允许按模板读取一言）。
        预览接口调用时传入 fetch_anime_quote=False。
        """
        training_info = training_info if isinstance(training_info, dict) else {}
        if self.style in ("text", "markdown"):
            return render_task_content(training_info, self.config, style=self.style)

        context = self._build_context(training_info, fetch_anime_quote=fetch_anime_quote)
        body = self._build_custom_body(context)
        if isinstance(body, dict) and "content" in body:
            return str(body.get("content", ""))
        if isinstance(body, str):
            return body
        return json.dumps(body, ensure_ascii=False, indent=2)

    def build_content(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        """render_content 的兼容别名。"""
        return self.render_content(training_info, fetch_anime_quote=fetch_anime_quote)

    def render(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> str:
        """render_content 的兼容别名。"""
        return self.render_content(training_info, fetch_anime_quote=fetch_anime_quote)

    def preview_content(self, training_info: Dict[str, Any]) -> str:
        """渲染纯预览内容，不发起任何网络请求。"""
        return self.render_content(training_info, fetch_anime_quote=False)

    def _build_context(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> Dict[str, str]:
        """构建变量替换上下文。"""
        training_info = training_info if isinstance(training_info, dict) else {}
        self._last_training_info = training_info
        context = build_notification_context(training_info, self.config)

        body_str = self.body_template if isinstance(self.body_template, str) else str(self.body_template)
        if self.style == "custom" and "${anime_quote}" in body_str and fetch_anime_quote:
            context["anime_quote"] = get_anime_quote()
        else:
            context["anime_quote"] = ""

        return context

    def _format_file_list(
        self,
        files: List[Dict[str, Any]],
        max_items: Optional[int] = None,
        include_tag: bool = False,
    ) -> str:
        """格式化文件列表为字符串。"""
        return format_file_list(
            files,
            max_items=self.max_items if max_items is None else max_items,
            include_tag=include_tag,
            style="text",
        )

    def _build_custom_body(self, context: Dict[str, str]) -> Any:
        """根据旧版自定义 Body 模板构建请求对象。"""
        if self.body_template:
            if isinstance(self.body_template, str):
                try:
                    body_dict = json.loads(self.body_template)
                except json.JSONDecodeError:
                    body_dict = {"content": self.body_template}
            elif isinstance(self.body_template, dict):
                body_dict = copy.deepcopy(self.body_template)
            else:
                body_dict = {"content": str(self.body_template)}
        else:
            body_dict = {
                "content": "[TaskNya] 项目 ${project_name} 已完成，耗时 ${duration}"
            }

        return self._replace_variables_in_dict(body_dict, context)

    def _load_body_structure(self) -> Dict[str, Any]:
        """解析原始 Body JSON 对象结构，用于 text/markdown 风格保留原结构。"""
        if isinstance(self.body_template, dict):
            return copy.deepcopy(self.body_template)
        if isinstance(self.body_template, str) and self.body_template.strip():
            try:
                parsed = json.loads(self.body_template)
                if isinstance(parsed, dict):
                    return copy.deepcopy(parsed)
            except json.JSONDecodeError:
                pass
        return {}

    def _training_info_from_context(self, context: Dict[str, str]) -> Dict[str, Any]:
        """在仅拿到上下文字典时还原最小任务信息。"""
        return {
            "project_name": context.get("project_name", ""),
            "start_time": context.get("start_time", ""),
            "end_time": context.get("end_time", ""),
            "duration": context.get("duration", ""),
            "method": context.get("method", ""),
            "hostname": context.get("hostname", ""),
            "gpu_info": context.get("gpu_info", ""),
            "detail": context.get("detail", ""),
        }

    def _get_body(
        self,
        context: Dict[str, str],
        training_info: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        获取请求 Body。

        custom 风格：兼容旧自定义 JSON 与变量替换。
        text / markdown 风格：保留旧 JSON 结构（如 umo、message_type），
        仅替换其中的 content 字段，不直接连接 QQ。
        """
        if self.style in ("text", "markdown"):
            if isinstance(training_info, dict):
                info = training_info
            else:
                info = getattr(self, "_last_training_info", None)
                if not isinstance(info, dict):
                    info = self._training_info_from_context(context)
            rendered = render_task_content(info, self.config, style=self.style)
            body_dict = self._load_body_structure()
            body_dict["content"] = rendered
            return json.dumps(body_dict, ensure_ascii=False)

        body_dict = self._build_custom_body(context)
        return json.dumps(body_dict, ensure_ascii=False)

    def _replace_variables(self, template: str, context: Dict[str, str]) -> str:
        """替换模板中的变量。"""

        def replace(match):
            var_name = match.group(1)
            return str(context.get(var_name, match.group(0)))

        return re.sub(r"\$\{(\w+)\}", replace, template)

    def _replace_variables_in_dict(self, obj: Any, context: Dict[str, str]) -> Any:
        """递归替换字典/列表中的变量。"""
        if isinstance(obj, str):
            return self._replace_variables(obj, context)
        if isinstance(obj, dict):
            return {k: self._replace_variables_in_dict(v, context) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._replace_variables_in_dict(item, context) for item in obj]
        return obj

    @staticmethod
    def _parse_response_payload(response: Any) -> Optional[Dict[str, Any]]:
        """尽量解析响应 JSON 字典，兼容测试中的简化 mock 响应。"""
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

    @classmethod
    def _response_error(cls, response: Any) -> Optional[str]:
        """检查响应体中明确的错误标记。"""
        data = cls._parse_response_payload(response)
        if not data:
            return None
        if data.get("success") is False:
            return "success=false"
        if data.get("ok") is False:
            return "ok=false"
        status = data.get("status")
        if isinstance(status, str) and status.lower() in ("error", "fail", "failed"):
            return f"status={status}"
        for key in ("errcode", "code", "StatusCode", "retcode"):
            if key not in data:
                continue
            value = data.get(key)
            allowed = (0, "0", None)
            if key in ("code", "StatusCode"):
                allowed = (0, "0", 200, "200", None)
            if value not in allowed:
                return f"{key}={data.get(key)}"
        return None

    def _send_with_retry(self, body: str) -> bool:
        """带有限重试的请求发送。"""
        last_error = None

        for attempt in range(self.retry_count + 1):
            try:
                success = self._do_send(body)
                if success:
                    return True

                if attempt < self.retry_count:
                    wait_time = min(2 ** attempt, 5)
                    logger.info(f"请求失败，{wait_time} 秒后重试 ({attempt + 1}/{self.retry_count})")
                    time.sleep(wait_time)
            except Exception as e:
                last_error = e
                if attempt < self.retry_count:
                    wait_time = min(2 ** attempt, 5)
                    logger.warning(f"请求异常: {e}，{wait_time} 秒后重试 ({attempt + 1}/{self.retry_count})")
                    time.sleep(wait_time)

        if last_error:
            logger.error(f"通用 Webhook 发送失败: {last_error}")
        return False

    def _do_send(self, body: str) -> bool:
        """执行实际的 HTTP 请求。"""
        try:
            request_kwargs = {
                "url": self.url,
                "headers": self.headers,
                "timeout": self.timeout,
            }

            if self.method in ["POST", "PUT", "PATCH"]:
                request_kwargs["data"] = body.encode("utf-8")

            response = requests.request(self.method, **request_kwargs)

            if 200 <= response.status_code < 300:
                error = self._response_error(response)
                if error:
                    logger.warning(f"通用 Webhook 响应业务错误: {error}")
                    return False
                logger.info(f"通用 Webhook 发送成功 ({response.status_code})")
                return True

            text = getattr(response, "text", "")
            if not isinstance(text, str):
                text = str(text)
            logger.warning(f"通用 Webhook 响应异常: {response.status_code} - {text[:200]}")
            return False

        except requests.exceptions.Timeout:
            logger.error("通用 Webhook 请求超时")
            raise
        except requests.exceptions.ConnectionError as e:
            logger.error(f"通用 Webhook 连接错误: {e}")
            raise
        except requests.exceptions.SSLError as e:
            logger.error(f"通用 Webhook SSL 错误: {e}")
            raise
        except Exception as e:
            logger.error(f"通用 Webhook 发送异常: {e}")
            raise

    @classmethod
    def get_supported_variables(cls) -> List[str]:
        """获取支持的变量列表。"""
        return [
            "project_name",
            "start_time",
            "end_time",
            "duration",
            "method",
            "hostname",
            "gpu_info",
            "detail",
            "anime_quote",
            "report_summary",
            "report_total",
            "report_scan_path",
            "report_timestamp",
            "report_added_count",
            "report_removed_count",
            "report_modified_count",
            "report_change_list",
            "report_actions",
            "report_added_list",
            "report_removed_list",
            "report_modified_list",
            "report_url",
        ]
