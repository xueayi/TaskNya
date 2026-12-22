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
    escape_markdown,
    format_file_list,
    parse_max_items,
    render_task_content,
    strip_emoji,
)
from core.utils.anime_quote import (
    SAMPLE_ANIME_QUOTE,
    body_contains_anime_quote,
    get_anime_quote,
)

logger = logging.getLogger(__name__)

_URL_STOP_CHARS = set(" \t\r\n<>\"'`，。；、（）【】》")
_SEPARATOR_LINE_RE = re.compile(r"^[\s\-=_*~—–·.]+$")
_SECTION_HEADER_RE = re.compile(r"^[\[【][^\]】]*[\]】]$")
_EXTRACTION_CODE_MARKERS = ("提取码", "提取碼")


def _parse_retry_count(value: Any, default: int = 0) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(count, 0), 5)


def _parse_bool_flag(value: Any, default: bool = False) -> bool:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "y", "on"):
            return True
        if lowered in ("false", "0", "no", "n", "off"):
            return False
    return bool(value)


class GenericWebhookNotifier(BaseNotifier):
    """
    通用 Webhook 通知器

    支持 POST/PUT/GET/DELETE/PATCH 请求，自定义 Headers 和 Body，
    以及变量替换和内置模板。

    配置项:
        - style: custom（默认，兼容旧 body 模板）/ text / markdown
        - include_anime_quote: 是否显示语录；缺省时按原 body 是否含 ${anime_quote} 推断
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
        raw_include_quote = config.get("include_anime_quote")
        if raw_include_quote is None or (isinstance(raw_include_quote, str) and raw_include_quote.strip() == ""):
            self.include_anime_quote = self._body_has_quote_placeholder()
        else:
            self.include_anime_quote = _parse_bool_flag(raw_include_quote)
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
        渲染通知正文内容，不发起任何网络请求。
        预览接口调用时传入 fetch_anime_quote=False，将使用本地示例语录。
        """
        training_info = training_info if isinstance(training_info, dict) else {}
        if self.style in ("text", "markdown"):
            context = self._build_context(training_info, fetch_anime_quote=fetch_anime_quote)
            return self._render_builtin_content(training_info, context.get("anime_quote", ""))

        context = self._build_context(training_info, fetch_anime_quote=fetch_anime_quote)
        body = self._build_custom_body(context)
        body = self._append_quote_to_custom_body(body, context.get("anime_quote", ""))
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
        """渲染纯预览内容，不发起任何网络请求并使用本地示例语录。"""
        return self.render_content(training_info, fetch_anime_quote=False)

    def _build_context(self, training_info: Dict[str, Any], fetch_anime_quote: bool = True) -> Dict[str, str]:
        """构建变量替换上下文。"""
        training_info = training_info if isinstance(training_info, dict) else {}
        self._last_training_info = training_info
        context = build_notification_context(training_info, self.config)

        needs_quote = False
        if self.include_anime_quote:
            if self.style in ("text", "markdown"):
                needs_quote = True
            elif self._body_has_quote_placeholder() or self._custom_body_has_content():
                needs_quote = True

        if needs_quote:
            context["anime_quote"] = get_anime_quote() if fetch_anime_quote else SAMPLE_ANIME_QUOTE
        else:
            context["anime_quote"] = ""

        return context

    def _body_has_quote_placeholder(self) -> bool:
        return body_contains_anime_quote(self.body_template)

    def _custom_body_has_content(self) -> bool:
        """判断自定义 Body 是否包含字符串 content 字段（无 Body 时使用内置默认 content）。"""
        if not self.body_template:
            return True
        if isinstance(self.body_template, dict):
            return isinstance(self.body_template.get("content"), str)
        if isinstance(self.body_template, str):
            try:
                parsed = json.loads(self.body_template)
            except json.JSONDecodeError:
                return True
            if isinstance(parsed, dict):
                return isinstance(parsed.get("content"), str)
        return False

    @staticmethod
    def _append_quote_to_text(content: str, quote: str) -> str:
        content = "" if content is None else str(content)
        quote_text = str(quote or "").strip()
        if not quote_text:
            return content
        return f"{content}\n\n{quote_text}" if content else quote_text

    @staticmethod
    def _format_markdown_quote(quote: str) -> str:
        quote_text = str(quote or "").strip()
        if not quote_text:
            return ""
        lines = [line.strip() for line in quote_text.splitlines() if line.strip()]
        return "\n".join(f"> {line}" for line in lines)

    def _get_body_content_template(self) -> str:
        """从原 Body JSON 对象读取未替换变量的 content 模板。"""
        template = self.body_template
        if isinstance(template, str):
            try:
                template = json.loads(template)
            except (json.JSONDecodeError, TypeError):
                return ""
        if not isinstance(template, dict):
            return ""
        content = template.get("content")
        return content if isinstance(content, str) else ""

    @staticmethod
    def _clean_static_text(value: str) -> str:
        cleaned = strip_emoji(value or "")
        cleaned = cleaned.replace("\u200b", "").replace("\ufeff", "")
        return re.sub(r"[ \t\u3000]+", " ", cleaned).strip()

    @staticmethod
    def _normalize_static_url(raw: str) -> str:
        url = (raw or "").strip()
        while True:
            previous = url
            while url and url[-1] in ".,;:!?，。；：！？":
                url = url[:-1]
            for opening, closing in (("(", ")"), ("[", "]"), ("{", "}")):
                while url.endswith(closing) and url.count(closing) > url.count(opening):
                    url = url[:-1]
            if url == previous:
                break
        return url

    @classmethod
    def _is_http_url_start(cls, line: str, index: int) -> bool:
        lowered = (line or "")[index:index + 8].lower()
        return lowered.startswith("http://") or lowered.startswith("https://")

    @classmethod
    def _parse_bare_url_at(cls, line: str, start: int) -> Optional[Any]:
        if not cls._is_http_url_start(line, start):
            return None
        end = start
        while end < len(line) and line[end] not in _URL_STOP_CHARS:
            end += 1
        url = cls._normalize_static_url(line[start:end])
        if not url:
            return None
        return end, url

    @classmethod
    def _parse_markdown_link_at(cls, line: str, start: int) -> Optional[Any]:
        if start >= len(line) or line[start] != "[":
            return None
        close_bracket = start + 1
        bracket_depth = 1
        while close_bracket < len(line):
            char = line[close_bracket]
            if char == "\\" and close_bracket + 1 < len(line):
                close_bracket += 2
                continue
            if char == "[":
                bracket_depth += 1
            elif char == "]":
                bracket_depth -= 1
                if bracket_depth == 0:
                    break
            close_bracket += 1
        if (
            close_bracket >= len(line)
            or close_bracket + 1 >= len(line)
            or line[close_bracket + 1] != "("
        ):
            return None

        label = line[start + 1:close_bracket].replace("\\[", "[").replace("\\]", "]")
        url_start = close_bracket + 2
        if not cls._is_http_url_start(line, url_start):
            return None

        depth = 1
        index = url_start
        while index < len(line):
            char = line[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
            elif char in _URL_STOP_CHARS:
                return None
            index += 1
        if index >= len(line):
            return None
        url = cls._normalize_static_url(line[url_start:index])
        if not url:
            return None
        return index + 1, url, label

    @classmethod
    def _parse_autolink_at(cls, line: str, start: int) -> Optional[Any]:
        if start >= len(line) or line[start] != "<":
            return None
        if not cls._is_http_url_start(line, start + 1):
            return None
        index = start + 1
        while index < len(line):
            char = line[index]
            if char == ">":
                url = cls._normalize_static_url(line[start + 1:index])
                if not url:
                    return None
                return index + 1, url
            if char in _URL_STOP_CHARS:
                return None
            index += 1
        return None

    @classmethod
    def _scan_static_links(cls, line: str) -> List[Any]:
        """扫描一行中的显式 Markdown 链接、自动链接与裸 http(s) URL。"""
        links = []
        index = 0
        while index < len(line):
            char = line[index]
            if char == "[":
                parsed = cls._parse_markdown_link_at(line, index)
                if parsed:
                    end, url, label = parsed
                    links.append((index, end, url, label, True))
                    index = end
                    continue
            elif char == "<":
                parsed = cls._parse_autolink_at(line, index)
                if parsed:
                    end, url = parsed
                    links.append((index, end, url, "", False))
                    index = end
                    continue
            if cls._is_http_url_start(line, index):
                parsed = cls._parse_bare_url_at(line, index)
                if parsed:
                    end, url = parsed
                    links.append((index, end, url, "", False))
                    index = end
                    continue
            index += 1
        return links

    @staticmethod
    def _contains_extraction_code(line: str) -> bool:
        return any(marker in (line or "") for marker in _EXTRACTION_CODE_MARKERS)

    @classmethod
    def _extract_code_suffix(cls, suffix: str) -> str:
        for marker in _EXTRACTION_CODE_MARKERS:
            index = suffix.find(marker)
            if index != -1:
                code = suffix[index:].strip(" \t|｜-—")
                for opening, closing in (("（", "）"), ("(", ")"), ("[", "]"), ("【", "】")):
                    while code.endswith(closing) and code.count(closing) > code.count(opening):
                        code = code[:-1].rstrip()
                return code
        return ""

    @classmethod
    def _is_static_label_line(cls, line: str) -> bool:
        if not line or len(line) > 80:
            return False
        lowered = line.lower()
        if "${" in line or "http://" in lowered or "https://" in lowered:
            return False
        if "](" in line or "javascript:" in lowered or "vbscript:" in lowered:
            return False
        if cls._contains_extraction_code(line):
            return False
        if _SEPARATOR_LINE_RE.match(line) or _SECTION_HEADER_RE.match(line):
            return False
        return bool(re.search(r"[A-Za-z0-9\u4e00-\u9fff]", line))

    def _extract_static_link_block(self, existing_content: str = "", style: Optional[str] = None) -> str:
        """提取原 content 模板中的静态 http(s) 链接块，保留标签与提取码。"""
        template = self._get_body_content_template()
        if not template or not re.search(r"https?://", template, re.IGNORECASE):
            return ""
        if "\n" not in template and "\\n" in template:
            template = (
                template.replace("\\r\\n", "\n")
                .replace("\\n", "\n")
                .replace("\\r", "\n")
            )

        is_markdown = (style if style is not None else self.style).lower() == "markdown"
        cleaned_lines = [self._clean_static_text(line) for line in template.splitlines()]
        existing_urls = set()
        for line in (existing_content or "").splitlines():
            for _, _, url, _, _ in self._scan_static_links(line):
                existing_urls.add(url)

        seen_urls = set()
        used_indexes = set()
        output_lines: List[str] = []
        for index, line in enumerate(cleaned_lines):
            if index in used_indexes or not line or "${" in line:
                continue
            links = self._scan_static_links(line)
            if not links:
                continue
            for match_index, (start, end, url, explicit_label, is_explicit) in enumerate(links):
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                if url in existing_urls or "${" in url:
                    continue

                label = ""
                if is_explicit:
                    candidate = self._clean_static_text(explicit_label)
                    if candidate and "${" not in candidate:
                        label = candidate
                elif match_index == 0:
                    prefix = self._clean_static_text(line[:start].strip(" \t|｜:：-—"))
                    if prefix and self._is_static_label_line(prefix):
                        label = prefix
                    if not label:
                        previous_index = index - 1
                        if previous_index >= 0 and previous_index not in used_indexes:
                            previous = cleaned_lines[previous_index]
                            if self._is_static_label_line(previous):
                                label = previous
                                used_indexes.add(previous_index)

                if is_markdown:
                    if label:
                        output_lines.append(f"[{escape_markdown(label)}]({url})")
                    elif is_explicit:
                        output_lines.append(f"[{escape_markdown(url)}]({url})")
                    else:
                        output_lines.append(f"<{url}>")
                else:
                    if label:
                        output_lines.append(label)
                    output_lines.append(url)

                code = self._extract_code_suffix(line[end:])
                if code:
                    output_lines.append(code)
                else:
                    next_index = index + 1
                    if (
                        next_index < len(cleaned_lines)
                        and next_index not in used_indexes
                        and "${" not in cleaned_lines[next_index]
                        and self._contains_extraction_code(cleaned_lines[next_index])
                    ):
                        output_lines.append(cleaned_lines[next_index])
                        used_indexes.add(next_index)
            used_indexes.add(index)
        return "\n".join(output_lines)

    def _render_builtin_content(self, training_info: Dict[str, Any], quote: str) -> str:
        content = render_task_content(training_info, self.config, style=self.style)
        link_block = self._extract_static_link_block(content, style=self.style)
        if link_block:
            content = f"{content}\n\n{link_block}" if content else link_block
        if not self.include_anime_quote:
            return content
        if self.style == "markdown":
            quote_block = self._format_markdown_quote(quote)
            if not quote_block:
                return content
            return f"{content}\n\n{quote_block}" if content else quote_block
        return self._append_quote_to_text(content, quote)

    def _append_quote_to_custom_body(self, body: Any, quote: str) -> Any:
        if not self.include_anime_quote or self._body_has_quote_placeholder():
            return body
        if isinstance(body, dict) and isinstance(body.get("content"), str):
            updated = dict(body)
            updated["content"] = self._append_quote_to_text(body["content"], quote)
            return updated
        return body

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
            rendered = self._render_builtin_content(info, context.get("anime_quote", ""))
            body_dict = self._load_body_structure()
            body_dict["content"] = rendered
            return json.dumps(body_dict, ensure_ascii=False)

        body_dict = self._build_custom_body(context)
        body_dict = self._append_quote_to_custom_body(body_dict, context.get("anime_quote", ""))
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
