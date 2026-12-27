# -*- coding: utf-8 -*-
"""
消息构建器模块

根据配置和任务信息构建通知消息，支持 Markdown、HTML 以及
通用 Webhook 使用的简洁文本 / 官方 Bot Markdown。
"""

import html
import os
import re
from typing import Dict, Any, Optional, List
from datetime import datetime

from core.utils.anime_quote import get_anime_quote


_DEFAULT_MAX_ITEMS = 10
_DEFAULT_FOLD_MIN = 3

# 常见 emoji / 图形符号范围，通知正文统一禁止输出
_EMOJI_PATTERN = re.compile(
    "["
    "\U0001F000-\U0001FAFF"
    "\U0001F1E6-\U0001F1FF"
    "\u2300-\u23FF"
    "\u2600-\u27BF"
    "\u2B00-\u2BFF"
    "\uFE0F\u200D\u20E3"
    "]+"
)

_MARKDOWN_SPECIAL_RE = re.compile(r"([\\`*\[\]#|<>~])")
_MARKDOWN_UNDERSCORE_RE = re.compile(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])")

_ARCHIVE_EXTS = (
    "tar.gz",
    "tar.bz2",
    "tar.xz",
    "7z",
    "zip",
    "rar",
    "tar",
    "gz",
    "bz2",
    "xz",
    "tgz",
    "tbz2",
    "txz",
    "zst",
    "iso",
)
_ARCHIVE_EXT_PATTERN = "|".join(re.escape(ext) for ext in _ARCHIVE_EXTS)

_PART_VOLUME_RE = re.compile(
    r"^(?P<prefix>.*)\.part(?P<num>\d+)\.(?P<ext>"
    + _ARCHIVE_EXT_PATTERN
    + r")$",
    re.IGNORECASE,
)
_ARCHIVE_VOLUME_RE = re.compile(
    r"^(?P<prefix>.*?)\.(?P<ext>"
    + _ARCHIVE_EXT_PATTERN
    + r")\.(?P<num>\d+)$",
    re.IGNORECASE,
)
_SIZE_TEXT_RE = re.compile(
    r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(B|KB|MB|GB|TB)\s*$", re.IGNORECASE
)
_SIZE_UNIT_BYTES = {
    "B": 1,
    "KB": 1024,
    "MB": 1024 ** 2,
    "GB": 1024 ** 3,
    "TB": 1024 ** 4,
}


def strip_emoji(value: Any) -> str:
    """移除字符串中的 emoji 与常见图形符号。"""
    if value is None:
        return ""
    return _EMOJI_PATTERN.sub("", str(value))


def sanitize_inline(value: Any, keep_newlines: bool = False) -> str:
    """清理动态内容中的 emoji、控制字符与多余空白。"""
    text = strip_emoji(value)
    if keep_newlines:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = []
        for line in text.split("\n"):
            line = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", line)
            line = re.sub(r"[ \t]+", " ", line).strip()
            if line:
                lines.append(line)
        return "\n".join(lines)
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    return re.sub(r"[ ]{2,}", " ", text).strip()


def escape_markdown(value: Any) -> str:
    """转义 Markdown 特殊字符，保留文件名中常见的点号、连字符与括号。"""
    text = sanitize_inline(value)
    text = _MARKDOWN_SPECIAL_RE.sub(r"\\\1", text)
    return _MARKDOWN_UNDERSCORE_RE.sub(r"\\_", text)


def parse_max_items(value: Any, default: int = _DEFAULT_MAX_ITEMS) -> int:
    """解析明细条数上限，非法值回退为默认值。"""
    if value is None or value == "":
        return default
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    if num < 0:
        return default
    return min(num, 1000)


def parse_bool_flag(value: Any, default: bool = False) -> bool:
    """解析开关值，兼容布尔值、数字与常见字符串。"""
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


def parse_fold_min(value: Any, default: int = _DEFAULT_FOLD_MIN) -> int:
    """解析分卷折叠阈值，至少需要两个连续分卷。"""
    if value is None or value == "":
        return default
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    if num < 1:
        return default
    return max(num, 2)


def format_size_bytes(size: Any) -> str:
    """将字节数格式化为可读大小。"""
    try:
        num = float(size)
    except (TypeError, ValueError):
        return ""
    if num < 0:
        return ""
    for unit in ["B", "KB", "MB", "GB"]:
        if num < 1024:
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


def format_file_size(info: Dict[str, Any]) -> str:
    """提取文件大小展示文本，目录不展示字节大小。"""
    if info.get("is_dir"):
        return "目录"
    size_str = info.get("size_str")
    if size_str not in (None, ""):
        return sanitize_inline(size_str)
    if info.get("size") not in (None, ""):
        return format_size_bytes(info.get("size"))
    return ""


def _tag_text(tag: Any) -> str:
    tag = sanitize_inline(tag)
    if not tag:
        return ""
    if tag.startswith("[") and tag.endswith("]"):
        return tag
    return f"[{tag}]"


def _normalized_path(value: Any) -> str:
    path = sanitize_inline(value).replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def _parent_dir(path: Any) -> str:
    normalized = _normalized_path(path)
    if "/" not in normalized:
        return ""
    parent, _ = normalized.rsplit("/", 1)
    return parent or ("/" if normalized.startswith("/") else "")


def _parse_volume_info(info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """识别同一父目录、前缀和类型的分卷文件。"""
    if info.get("is_dir"):
        return None
    path = _normalized_path(info.get("path") or info.get("name") or "")
    if not path:
        return None
    if "/" in path:
        parent, name = path.rsplit("/", 1)
    else:
        parent, name = "", path

    match = _PART_VOLUME_RE.match(name)
    style = "part"
    if not match:
        match = _ARCHIVE_VOLUME_RE.match(name)
        style = "archive"
    if not match:
        return None

    number_text = match.group("num")
    return {
        "parent": parent,
        "name": name,
        "prefix": match.group("prefix"),
        "style": style,
        "ext": match.group("ext").lower(),
        "num": int(number_text),
        "num_text": number_text,
    }


def _item_size_bytes(info: Dict[str, Any]) -> Optional[float]:
    if info.get("is_dir"):
        return None
    raw_size = info.get("size")
    if raw_size not in (None, ""):
        try:
            size = float(raw_size)
            if size >= 0:
                return size
        except (TypeError, ValueError):
            pass
    match = _SIZE_TEXT_RE.match(str(info.get("size_str") or ""))
    if match:
        return float(match.group(1)) * _SIZE_UNIT_BYTES[match.group(2).upper()]
    return None


def _entry_real_count(entry: Dict[str, Any]) -> int:
    if entry.get("_folded_volumes"):
        try:
            return max(int(entry.get("volume_count") or 0), 1)
        except (TypeError, ValueError):
            return 1
    return 1


def _entry_parent(entry: Dict[str, Any]) -> str:
    if entry.get("_folded_volumes"):
        return sanitize_inline(entry.get("volume_parent", ""))
    return _parent_dir(entry.get("path") or entry.get("name") or "")


def _build_folded_entry(
    items: List[Dict[str, Any]],
    metas: List[Dict[str, Any]],
) -> Dict[str, Any]:
    first_info = items[0]
    last_info = items[-1]
    first_meta = metas[0]
    last_meta = metas[-1]

    sizes = [_item_size_bytes(item) for item in items]
    total_size = sum(sizes) if all(size is not None for size in sizes) else None
    if isinstance(total_size, float) and total_size.is_integer():
        total_size = int(total_size)
    volume_paths = [
        sanitize_inline(info.get("path") or info.get("name") or "") or meta["name"]
        for info, meta in zip(items, metas)
    ]

    entry = {
        "type": first_info.get("type"),
        "path": volume_paths[0],
        "name": first_meta["name"],
        "size": total_size if total_size is not None else 0,
        "size_str": format_size_bytes(total_size) if total_size is not None else "",
        "mtime": last_info.get("mtime") or first_info.get("mtime") or "",
        "is_dir": False,
        "action": first_info.get("action") or "",
        "_folded_volumes": True,
        "volume_count": len(items),
        "volume_start_number": first_meta["num_text"],
        "volume_end_number": last_meta["num_text"],
        "volume_start_name": first_meta["name"],
        "volume_end_name": last_meta["name"],
        "volume_start_path": volume_paths[0],
        "volume_parent": first_meta["parent"],
        "volume_paths": volume_paths,
    }
    if "tag" in first_info:
        entry["tag"] = first_info.get("tag")
    return entry


def fold_volume_items(
    files: List[Dict[str, Any]],
    fold_min: int = _DEFAULT_FOLD_MIN,
) -> List[Dict[str, Any]]:
    """
    折叠连续分卷序列，不修改原始明细。

    仅在相同父目录、前缀、类型与标签下，且分卷号连续时折叠；
    不完整或存在重复编号的序列保持原样，避免误折叠普通编号文件。
    """
    raw_files = files if isinstance(files, list) else []
    min_count = parse_fold_min(fold_min)
    copies = []
    for raw_info in raw_files:
        info = dict(raw_info) if isinstance(raw_info, dict) else {"path": str(raw_info)}
        copies.append(info)

    groups: Dict[tuple, List[Any]] = {}
    group_order: List[tuple] = []
    for index, info in enumerate(copies):
        meta = _parse_volume_info(info)
        if not meta:
            continue
        tag_key = sanitize_inline(info.get("tag") or "")
        key = (
            meta["parent"],
            meta["prefix"],
            meta["style"],
            meta["ext"],
            tag_key,
        )
        if key not in groups:
            groups[key] = []
            group_order.append(key)
        groups[key].append((index, meta))

    replacements: Dict[int, Dict[str, Any]] = {}
    removed_indices = set()
    for key in group_order:
        members = groups[key]
        numbers = [member[1]["num"] for member in members]
        if len(numbers) != len(set(numbers)):
            continue
        members_sorted = sorted(members, key=lambda member: member[1]["num"])
        runs: List[List[Any]] = []
        current: List[Any] = []
        for member in members_sorted:
            if not current:
                current = [member]
            elif member[1]["num"] == current[-1][1]["num"] + 1:
                current.append(member)
            else:
                runs.append(current)
                current = [member]
        if current:
            runs.append(current)

        for run in runs:
            if len(run) < min_count:
                continue
            run_sorted = sorted(run, key=lambda member: member[1]["num"])
            items = [copies[member[0]] for member in run_sorted]
            metas = [member[1] for member in run_sorted]
            first_pos = min(member[0] for member in run_sorted)
            replacements[first_pos] = _build_folded_entry(items, metas)
            for member in run_sorted:
                removed_indices.add(member[0])

    result: List[Dict[str, Any]] = []
    for index, info in enumerate(copies):
        if index in replacements:
            result.append(replacements[index])
        elif index not in removed_indices:
            result.append(info)
    return result


def prepare_file_display(
    files: List[Dict[str, Any]],
    fold_volumes: bool = False,
    fold_min: int = _DEFAULT_FOLD_MIN,
) -> List[Dict[str, Any]]:
    """按开关准备明细展示项，折叠时保留原始文件明细不变。"""
    if fold_volumes:
        return fold_volume_items(files, fold_min)
    raw_files = files if isinstance(files, list) else []
    return [
        dict(raw_info) if isinstance(raw_info, dict) else {"path": str(raw_info)}
        for raw_info in raw_files
    ]


def _format_plain_entry(
    info: Dict[str, Any],
    index: int,
    include_tag: bool,
    is_markdown: bool,
) -> str:
    path = info.get("path") or info.get("name") or ""
    tag = _tag_text(info.get("tag")) if include_tag or info.get("tag") else ""
    tag_part = f"{tag} " if tag else ""
    path_text = sanitize_inline(path) or "(未命名)"
    if is_markdown:
        path_text = escape_markdown(path_text)
    size_text = format_file_size(info)
    size_part = ""
    if size_text:
        size_part = f" [{escape_markdown(size_text) if is_markdown else size_text}]"
    return f"{index}. {tag_part}{path_text}{size_part}"


def _format_folded_entry(
    entry: Dict[str, Any],
    index: int,
    include_tag: bool,
    is_markdown: bool,
) -> str:
    tag = _tag_text(entry.get("tag")) if include_tag or entry.get("tag") else ""
    tag_part = f"{tag} " if tag else ""
    start_text = sanitize_inline(entry.get("volume_start_path") or "") or "(未命名)"
    end_text = sanitize_inline(entry.get("volume_end_name") or "") or start_text
    if is_markdown:
        start_text = escape_markdown(start_text)
        end_text = escape_markdown(end_text)
    title = f"{start_text} ~ {end_text}"
    count = _entry_real_count(entry)
    size_text = sanitize_inline(entry.get("size_str") or "")
    if size_text:
        total_text = (
            escape_markdown(size_text) if is_markdown else size_text
        )
        detail = f"{count} 个分卷, 总大小 {total_text}"
    else:
        detail = f"{count} 个分卷, 总大小未知"
    return f"{index}. {tag_part}{title} [{detail}]"


def render_file_entries(
    entries: List[Dict[str, Any]],
    include_tag: bool = False,
    style: str = "text",
    group_by_folder: bool = False,
) -> str:
    """渲染已截断的展示项，可按父目录分组并保持原有顺序。"""
    if not entries:
        return ""
    is_md = (style or "text").lower() == "markdown"

    def _line(entry: Dict[str, Any], index: int) -> str:
        if entry.get("_folded_volumes"):
            return _format_folded_entry(entry, index, include_tag, is_md)
        return _format_plain_entry(entry, index, include_tag, is_md)

    if not group_by_folder:
        return "\n".join(
            _line(entry, index) for index, entry in enumerate(entries, start=1)
        )

    groups: List[tuple] = []
    group_index: Dict[str, int] = {}
    for entry in entries:
        folder = _entry_parent(entry)
        if folder not in group_index:
            group_index[folder] = len(groups)
            groups.append((folder, []))
        groups[group_index[folder]][1].append(entry)

    blocks: List[str] = []
    index = 1
    for folder, folder_entries in groups:
        label = folder or "根目录"
        heading = (
            f"**{escape_markdown(label)}**"
            if is_md
            else f"{sanitize_inline(label)}:"
        )
        lines = [heading]
        for entry in folder_entries:
            lines.append(_line(entry, index))
            index += 1
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def format_file_list(
    files: List[Dict[str, Any]],
    max_items: int = _DEFAULT_MAX_ITEMS,
    include_tag: bool = False,
    style: str = "text",
    fold_volumes: bool = False,
    fold_min: int = _DEFAULT_FOLD_MIN,
    group_by_folder: bool = False,
) -> str:
    """
    格式化文件列表。

    兼容旧版 ``[大小]`` 样式，目录显示为 ``[目录]``；
    支持分卷折叠与父目录分组；折叠后再按展示项截断，
    剩余项数按真实文件计算。
    """
    if not files:
        return "无"

    limit = parse_max_items(max_items)
    entries = prepare_file_display(files, fold_volumes, fold_min)
    shown = entries[:limit]
    total = sum(_entry_real_count(entry) for entry in entries)
    hidden = sum(_entry_real_count(entry) for entry in entries[limit:])

    lines: List[str] = []
    text = render_file_entries(
        shown,
        include_tag=include_tag,
        style=style,
        group_by_folder=group_by_folder,
    )
    if text:
        lines.append(text)
    if hidden > 0:
        lines.append(f"... 等共 {total} 项（其余 {hidden} 项未显示）")
    return "\n".join(lines)


def report_counts(report: Dict[str, Any]) -> Dict[str, int]:
    """统计新增 / 修改 / 删除数量，优先以明细列表长度为准。"""
    report = report if isinstance(report, dict) else {}

    def _count(files_key: str, count_key: str) -> int:
        files = report.get(files_key)
        if isinstance(files, list):
            return len(files)
        try:
            return max(int(report.get(count_key) or 0), 0)
        except (TypeError, ValueError):
            return 0

    return {
        "added": _count("added_files", "added_count"),
        "modified": _count("modified_files", "modified_count"),
        "removed": _count("removed_files", "removed_count"),
    }


def format_report_summary(report: Dict[str, Any]) -> str:
    """生成一次分类统计文本，隐藏数量为 0 的分类。"""
    counts = report_counts(report)
    parts = []
    if counts["added"] > 0:
        parts.append(f"新增 {counts['added']} 项")
    if counts["modified"] > 0:
        parts.append(f"修改 {counts['modified']} 项")
    if counts["removed"] > 0:
        parts.append(f"删除 {counts['removed']} 项")
    return "，".join(parts) if parts else "无变化"


def build_report_context(
    report: Dict[str, Any],
    max_items: int = _DEFAULT_MAX_ITEMS,
    report_url: str = "",
) -> Dict[str, str]:
    """构建报告相关模板变量。"""
    report = report if isinstance(report, dict) else {}
    limit = parse_max_items(max_items)
    fold_volumes = parse_bool_flag(report.get("fold_volumes"), False)
    group_by_folder = parse_bool_flag(report.get("group_by_folder"), False)
    fold_min = parse_fold_min(report.get("fold_min"), _DEFAULT_FOLD_MIN)

    added = report.get("added_files")
    added = added if isinstance(added, list) else []
    modified = report.get("modified_files")
    modified = modified if isinstance(modified, list) else []
    removed = report.get("removed_files")
    removed = removed if isinstance(removed, list) else []

    counts = report_counts(report)
    total_changes = report.get("total_changes")
    if total_changes is None:
        total_changes = counts["added"] + counts["modified"] + counts["removed"]

    actions = report.get("actions") or []
    if isinstance(actions, str):
        actions = [actions]
    actions_text = ", ".join(sanitize_inline(a) for a in actions if sanitize_inline(a))

    summary = report.get("summary") or format_report_summary(report)

    changes: List[Dict[str, Any]] = []
    for item in added:
        copied = dict(item) if isinstance(item, dict) else {"path": str(item)}
        copied["tag"] = "[新增]"
        changes.append(copied)
    for item in modified:
        copied = dict(item) if isinstance(item, dict) else {"path": str(item)}
        copied["tag"] = "[修改]"
        changes.append(copied)
    for item in removed:
        copied = dict(item) if isinstance(item, dict) else {"path": str(item)}
        copied["tag"] = "[删除]"
        changes.append(copied)

    return {
        "report_summary": summary,
        "report_total": str(total_changes),
        "report_scan_path": sanitize_inline(report.get("scan_path", "")),
        "report_timestamp": sanitize_inline(report.get("timestamp", "")),
        "report_added_count": str(counts["added"]),
        "report_removed_count": str(counts["removed"]),
        "report_modified_count": str(counts["modified"]),
        "report_actions": actions_text,
        "report_added_list": format_file_list(
            added,
            limit,
            fold_volumes=fold_volumes,
            fold_min=fold_min,
            group_by_folder=group_by_folder,
        ),
        "report_removed_list": format_file_list(
            removed,
            limit,
            fold_volumes=fold_volumes,
            fold_min=fold_min,
            group_by_folder=group_by_folder,
        ),
        "report_modified_list": format_file_list(
            modified,
            limit,
            fold_volumes=fold_volumes,
            fold_min=fold_min,
            group_by_folder=group_by_folder,
        ),
        "report_change_list": format_file_list(
            changes,
            limit,
            include_tag=True,
            fold_volumes=fold_volumes,
            fold_min=fold_min,
            group_by_folder=group_by_folder,
        ),
        "report_url": sanitize_inline(report_url or report.get("report_url", "")),
    }


def build_notification_context(
    training_info: Dict[str, Any],
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """构建所有通知渠道共用的变量替换上下文。"""
    training_info = training_info if isinstance(training_info, dict) else {}
    config = config if isinstance(config, dict) else {}
    max_items = parse_max_items(config.get("max_items", _DEFAULT_MAX_ITEMS))

    context = {
        "project_name": training_info.get("project_name", ""),
        "start_time": training_info.get("start_time", ""),
        "end_time": training_info.get("end_time", ""),
        "duration": training_info.get("duration", ""),
        "method": training_info.get("method", ""),
        "hostname": training_info.get("hostname", ""),
        "gpu_info": training_info.get("gpu_info", ""),
        "detail": training_info.get("detail", ""),
    }

    report = training_info.get("report")
    report_url = config.get("report_url") or training_info.get("report_url") or ""
    if isinstance(report, dict) and report:
        report_context = build_report_context(report, max_items, report_url)
        context.update(report_context)
        if report.get("summary"):
            context["detail"] = report["summary"]
    else:
        for key in [
            "report_summary",
            "report_total",
            "report_scan_path",
            "report_timestamp",
            "report_added_count",
            "report_removed_count",
            "report_modified_count",
            "report_actions",
        ]:
            context[key] = "无"
        for key in [
            "report_added_list",
            "report_removed_list",
            "report_modified_list",
            "report_change_list",
        ]:
            context[key] = ""
        context["report_url"] = sanitize_inline(report_url)

    return context


def _label_text(label: Any, is_markdown: bool) -> str:
    return escape_markdown(label) if is_markdown else sanitize_inline(label)


def _value_text(value: Any, is_markdown: bool, keep_newlines: bool = False) -> str:
    text = sanitize_inline(value, keep_newlines=keep_newlines)
    if not is_markdown:
        return text
    if keep_newlines:
        return "\n".join(escape_markdown(line) for line in text.split("\n") if line)
    return escape_markdown(text)


def _kv_raw(label: Any, value_text: str, is_markdown: bool) -> str:
    label_text = _label_text(label, is_markdown)
    if is_markdown:
        return f"**{label_text}**: {value_text}"
    return f"{label_text}: {value_text}"


def _kv(label: Any, value: Any, is_markdown: bool) -> str:
    return _kv_raw(label, _value_text(value, is_markdown), is_markdown)


def _directory_time_text(
    training_info: Dict[str, Any],
    report: Dict[str, Any],
    include_start_time: bool,
    include_end_time: bool,
) -> str:
    """目录消息只保留一个时间：优先开始时间，其次结束时间与报告时间。"""
    if not (include_start_time or include_end_time):
        return ""
    candidates = []
    if include_start_time:
        candidates.append(training_info.get("start_time"))
    if include_end_time:
        candidates.append(training_info.get("end_time"))
    candidates.append(report.get("timestamp"))
    for candidate in candidates:
        if sanitize_inline(candidate):
            return candidate
    return ""


def _render_directory_content(
    training_info: Dict[str, Any],
    config: Dict[str, Any],
    report: Dict[str, Any],
    is_markdown: bool,
) -> str:
    """渲染精简的内置目录通知，统计数字不重复，明细按类型分组。"""
    has_report = bool(report)
    max_items = parse_max_items(config.get("max_items", _DEFAULT_MAX_ITEMS))

    include_project_name = config.get("include_project_name", True)
    include_start_time = config.get("include_start_time", True)
    include_end_time = config.get("include_end_time", True)
    include_gpu_info = config.get("include_gpu_info", False)
    include_report_summary = config.get("include_report_summary", True)
    include_report_details = config.get("include_report_details", True)
    include_report_actions = config.get("include_report_actions", True)

    header_lines: List[str] = []
    project_name = sanitize_inline(training_info.get("project_name", ""))
    if include_project_name and project_name:
        if is_markdown:
            header_lines.append(f"## {escape_markdown(project_name)}")
        else:
            header_lines.append(
                f"{_label_text(config.get('include_project_name_title', '项目'), False)}: {project_name}"
            )

    time_value = _directory_time_text(
        training_info, report, include_start_time, include_end_time
    )
    if time_value:
        header_lines.append(_kv("时间", time_value, is_markdown))

    if include_gpu_info and sanitize_inline(training_info.get("gpu_info", ""), keep_newlines=True):
        gpu_value = _value_text(training_info.get("gpu_info"), is_markdown, keep_newlines=True)
        header_lines.append(
            _kv_raw(config.get("include_gpu_info_title", "GPU"), f"\n{gpu_value}", is_markdown)
        )

    sections: List[str] = []
    footer_lines: List[str] = []

    if has_report:
        if include_report_summary:
            header_lines.append(_kv("变化统计", format_report_summary(report), is_markdown))

        hidden_total = 0
        if include_report_details:
            fold_volumes = parse_bool_flag(report.get("fold_volumes"), False)
            group_by_folder = parse_bool_flag(report.get("group_by_folder"), False)
            fold_min = parse_fold_min(report.get("fold_min"), _DEFAULT_FOLD_MIN)
            groups = [
                ("added_files", "新增"),
                ("modified_files", "修改"),
                ("removed_files", "删除"),
            ]
            for files_key, label in groups:
                files = report.get(files_key)
                files = files if isinstance(files, list) else []
                if not files:
                    continue

                entries = prepare_file_display(files, fold_volumes, fold_min)
                shown = entries[:max_items]
                hidden_total += sum(
                    _entry_real_count(entry) for entry in entries[max_items:]
                )
                if not shown:
                    continue

                show_count = not include_report_summary
                if is_markdown:
                    heading = f"### {label} ({len(files)})" if show_count else f"### {label}"
                else:
                    heading = f"{label} ({len(files)}):" if show_count else f"{label}:"

                list_text = render_file_entries(
                    shown,
                    style="markdown" if is_markdown else "text",
                    group_by_folder=group_by_folder,
                )
                separator = "\n\n" if group_by_folder else "\n"
                sections.append(f"{heading}{separator}{list_text}")

        if hidden_total > 0:
            footer_lines.append(f"另有 {hidden_total} 项变更")

        if include_report_actions:
            actions = report.get("actions") or []
            if isinstance(actions, str):
                actions = [actions]
            action_values = []
            for action in actions:
                cleaned = _value_text(action, is_markdown)
                if cleaned:
                    action_values.append(cleaned)
            if action_values:
                footer_lines.append(_kv_raw("建议操作", ", ".join(action_values), is_markdown))

    report_url = sanitize_inline(
        config.get("report_url")
        or training_info.get("report_url")
        or report.get("report_url")
        or ""
    )
    if report_url:
        footer_lines.append(_kv_raw("详情", report_url, is_markdown))

    if not header_lines and not sections and not footer_lines:
        fallback_name = project_name or "任务已完成"
        header_lines = [escape_markdown(fallback_name) if is_markdown else fallback_name]

    blocks: List[str] = []
    if header_lines:
        blocks.append("\n".join(header_lines))
    blocks.extend(sections)
    if footer_lines:
        blocks.append("\n".join(footer_lines))

    content = "\n\n".join(block for block in blocks if block)
    content = strip_emoji(content).strip()
    content = re.sub(r"\n{3,}", "\n\n", content)
    return content


def render_task_content(
    training_info: Dict[str, Any],
    config: Optional[Dict[str, Any]] = None,
    style: str = "text",
) -> str:
    """
    渲染简洁文本或官方 Bot Markdown 通知内容。

    - 目录事件精简为项目名、一次时间、一次分类统计与分组明细
    - 新增 / 修改 / 删除分组展示明细（文件名与大小），隐藏空项
    - 明细超出 max_items 时以「另有 N 项变更」提示，不再重复总数
    - 非目录事件保留触发方式、触发详情、耗时与主机等原始字段
    - 不输出 emoji，动态内容按目标格式转义
    """
    training_info = training_info if isinstance(training_info, dict) else {}
    config = config if isinstance(config, dict) else {}
    is_markdown = (style or "text").lower() == "markdown"
    max_items = parse_max_items(config.get("max_items", _DEFAULT_MAX_ITEMS))

    report = training_info.get("report")
    has_report = isinstance(report, dict) and bool(report)
    if not has_report:
        report = {}

    method_text = sanitize_inline(training_info.get("method", ""))
    is_directory_event = has_report or method_text == "目录变化检测"
    if is_directory_event:
        return _render_directory_content(training_info, config, report, is_markdown)

    include_project_name = config.get("include_project_name", True)
    include_start_time = config.get("include_start_time", True)
    include_end_time = config.get("include_end_time", True)
    include_duration = config.get("include_duration", True)
    include_method = config.get("include_method", True)
    include_hostname = config.get("include_hostname", True)
    include_gpu_info = config.get("include_gpu_info", False)
    include_report_summary = config.get("include_report_summary", True)
    include_report_details = config.get("include_report_details", True)
    include_report_actions = config.get("include_report_actions", True)

    top_lines: List[str] = []
    project_name = sanitize_inline(training_info.get("project_name", ""))
    if include_project_name and project_name:
        if is_markdown:
            top_lines.append(f"## {escape_markdown(project_name)}")
        else:
            top_lines.append(
                f"{_label_text(config.get('include_project_name_title', '项目'), False)}: {project_name}"
            )

    if include_start_time and sanitize_inline(training_info.get("start_time", "")):
        top_lines.append(
            _kv(config.get("include_start_time_title", "开始"), training_info.get("start_time"), is_markdown)
        )
    if include_end_time and sanitize_inline(training_info.get("end_time", "")):
        top_lines.append(
            _kv(config.get("include_end_time_title", "结束"), training_info.get("end_time"), is_markdown)
        )
    if include_duration and sanitize_inline(training_info.get("duration", "")):
        top_lines.append(
            _kv(config.get("include_duration_title", "耗时"), training_info.get("duration"), is_markdown)
        )

    if include_method and method_text:
        top_lines.append(
            _kv(config.get("include_method_title", "方式"), training_info.get("method"), is_markdown)
        )
    detail_raw = training_info.get("detail", "")
    detail_text = sanitize_inline(detail_raw)
    if not detail_text:
        extra = training_info.get("target_file") or training_info.get("keyword") or ""
        detail_text = sanitize_inline(extra)
    if detail_text and detail_text != method_text:
        top_lines.append(_kv("触发详情", detail_text, is_markdown))

    if include_hostname and sanitize_inline(training_info.get("hostname", "")):
        top_lines.append(
            _kv(config.get("include_hostname_title", "主机"), training_info.get("hostname"), is_markdown)
        )

    if include_gpu_info and sanitize_inline(training_info.get("gpu_info", ""), keep_newlines=True):
        gpu_value = _value_text(training_info.get("gpu_info"), is_markdown, keep_newlines=True)
        top_lines.append(
            _kv_raw(config.get("include_gpu_info_title", "GPU"), f"\n{gpu_value}", is_markdown)
        )

    stats_lines: List[str] = []
    sections: List[str] = []
    footer_lines: List[str] = []

    if has_report:
        if include_report_summary:
            stats_lines.append(_kv("变化统计", format_report_summary(report), is_markdown))

        if include_report_details:
            groups = [
                ("added_files", "新增"),
                ("modified_files", "修改"),
                ("removed_files", "删除"),
            ]
            for files_key, label in groups:
                files = report.get(files_key)
                if not isinstance(files, list) or not files:
                    continue
                group_lines = []
                if is_markdown:
                    group_lines.append(f"### {label} ({len(files)})")
                else:
                    group_lines.append(f"{label} ({len(files)}):")
                group_lines.append(
                    format_file_list(files, max_items=max_items, style="markdown" if is_markdown else "text")
                )
                sections.append("\n".join(group_lines))

        if include_report_actions:
            actions = report.get("actions") or []
            if isinstance(actions, str):
                actions = [actions]
            action_values = []
            for action in actions:
                cleaned = _value_text(action, is_markdown)
                if cleaned:
                    action_values.append(cleaned)
            if action_values:
                footer_lines.append(_kv_raw("建议操作", ", ".join(action_values), is_markdown))

    report_url = sanitize_inline(
        config.get("report_url")
        or training_info.get("report_url")
        or report.get("report_url")
        or ""
    )
    if report_url:
        footer_lines.append(_kv_raw("报告", report_url, is_markdown))

    header_lines = top_lines + stats_lines
    if not header_lines and not sections and not footer_lines:
        fallback_name = project_name or "任务已完成"
        header_lines = [escape_markdown(fallback_name) if is_markdown else fallback_name]

    blocks: List[str] = []
    if header_lines:
        blocks.append("\n".join(header_lines))
    blocks.extend(sections)
    if footer_lines:
        blocks.append("\n".join(footer_lines))

    content = "\n\n".join(block for block in blocks if block)
    content = strip_emoji(content).strip()
    content = re.sub(r"\n{3,}", "\n\n", content)
    return content


class MessageBuilder:
    """
    消息构建器

    根据 webhook 配置和任务信息构建通知消息内容。
    """

    def __init__(self, webhook_config: Dict[str, Any]):
        self.config = webhook_config if isinstance(webhook_config, dict) else {}

    @property
    def max_items(self) -> int:
        return parse_max_items(self.config.get("max_items", _DEFAULT_MAX_ITEMS))

    def build_training_info(
        self,
        start_time: datetime,
        end_time: datetime,
        project_name: str,
        method: str,
        detail: Optional[str] = None,
        gpu_info: Optional[str] = None,
    ) -> Dict[str, Any]:
        """构建任务信息字典。"""
        duration = end_time - start_time

        if hasattr(os, "uname"):
            hostname = os.uname().nodename
        else:
            hostname = os.environ.get("COMPUTERNAME", "Unknown")

        training_info = {
            "start_time": start_time.strftime("%Y-%m-%d %H:%M:%S"),
            "end_time": end_time.strftime("%Y-%m-%d %H:%M:%S"),
            "duration": str(duration).split(".")[0],
            "project_name": project_name,
            "hostname": hostname,
            "method": method,
            "detail": detail or "",
            "project_name_title": self.config.get("include_project_name_title", "训练项目"),
            "start_time_title": self.config.get("include_start_time_title", "训练开始"),
            "end_time_title": self.config.get("include_end_time_title", "训练结束时间"),
            "method_title": self.config.get("include_method_title", "系统判断依据"),
            "duration_title": self.config.get("include_duration_title", "总耗时"),
            "hostname_title": self.config.get("include_hostname_title", "主机名"),
            "gpu_info_title": self.config.get("include_gpu_info_title", "GPU信息"),
        }

        if method == "日志检测" and detail:
            training_info["keyword"] = detail
            training_info["keyword_title"] = "触发关键词"

        if method == "目标文件检测" and detail:
            training_info["target_file"] = detail
            training_info["target_file_title"] = "检测到的文件"

        if gpu_info:
            training_info["gpu_info"] = gpu_info

        return training_info

    def _format_report_summary(self, report: Dict[str, Any]) -> str:
        return format_report_summary(report)

    def _format_file_list_markdown(self, files: List[Dict[str, Any]], max_items: Optional[int] = None) -> str:
        return format_file_list(
            files,
            max_items=self.max_items if max_items is None else max_items,
            style="markdown",
        )

    def build_message_content(self, training_info: Dict[str, Any]) -> str:
        """构建兼容旧渠道的 Markdown 消息内容。"""
        training_info = training_info if isinstance(training_info, dict) else {}
        content_items = []

        def _title(key: str, default: str) -> str:
            return sanitize_inline(training_info.get(key, default))

        if self.config.get("include_project_name", True) and sanitize_inline(training_info.get("project_name", "")):
            content_items.append(
                _kv_raw(_title("project_name_title", "训练项目"), _value_text(training_info.get("project_name"), True), True)
            )

        if self.config.get("include_start_time", True) and sanitize_inline(training_info.get("start_time", "")):
            content_items.append(
                _kv(_title("start_time_title", "训练开始"), training_info.get("start_time"), True)
            )

        if self.config.get("include_end_time", True) and sanitize_inline(training_info.get("end_time", "")):
            content_items.append(
                _kv(_title("end_time_title", "训练结束时间"), training_info.get("end_time"), True)
            )

        if self.config.get("include_method", True) and sanitize_inline(training_info.get("method", "")):
            content_items.append(
                _kv(_title("method_title", "系统判断依据"), training_info.get("method"), True)
            )

        if training_info.get("keyword"):
            content_items.append(
                _kv(training_info.get("keyword_title", "触发关键词"), training_info.get("keyword"), True)
            )

        if training_info.get("target_file"):
            content_items.append(
                _kv(training_info.get("target_file_title", "检测到的文件"), training_info.get("target_file"), True)
            )

        report = training_info.get("report")
        if isinstance(report, dict) and report:
            if self.config.get("include_report_summary", True):
                content_items.append(_kv("变化统计", format_report_summary(report), True))

            if self.config.get("include_report_details", True):
                for files_key, label in [
                    ("added_files", "新增文件"),
                    ("modified_files", "修改文件"),
                    ("removed_files", "删除文件"),
                ]:
                    files = report.get(files_key)
                    if isinstance(files, list) and files:
                        content_items.append(
                            f"\n**{label}**:\n{self._format_file_list_markdown(files)}"
                        )

            if self.config.get("include_report_actions", True) and report.get("actions"):
                actions = report.get("actions") or []
                if isinstance(actions, str):
                    actions = [actions]
                actions_text = ", ".join(_value_text(a, True) for a in actions if sanitize_inline(a))
                if actions_text:
                    content_items.append(_kv_raw("建议操作", actions_text, True))

        report_url = sanitize_inline(self.config.get("report_url") or training_info.get("report_url") or "")
        if report_url:
            content_items.append(_kv_raw("报告", report_url, True))

        if self.config.get("include_duration", True) and sanitize_inline(training_info.get("duration", "")):
            content_items.append(
                _kv(_title("duration_title", "总耗时"), training_info.get("duration"), True)
            )

        if self.config.get("include_hostname", True) and sanitize_inline(training_info.get("hostname", "")):
            content_items.append(
                _kv(_title("hostname_title", "主机名"), training_info.get("hostname"), True)
            )

        if self.config.get("include_gpu_info", True) and sanitize_inline(training_info.get("gpu_info", ""), keep_newlines=True):
            gpu_value = _value_text(training_info.get("gpu_info"), True, keep_newlines=True)
            content_items.append(_kv_raw(_title("gpu_info_title", "GPU信息"), f"\n{gpu_value}", True))

        if not content_items:
            content_items.append(
                _kv_raw("任务项目", _value_text(training_info.get("project_name", ""), True), True)
            )
            content_items.append(_kv("总耗时", training_info.get("duration", ""), True))

        content = "**任务已完成！**\n\n" + "\n".join(content_items)
        return strip_emoji(content).strip()

    def build_html_content(self, training_info: Dict[str, Any]) -> str:
        """构建 HTML 格式的消息内容（用于邮件），所有动态内容均做 HTML 转义。"""
        training_info = training_info if isinstance(training_info, dict) else {}

        def esc(value: Any) -> str:
            return html.escape(sanitize_inline(value), quote=True)

        def esc_multiline(value: Any) -> str:
            return "<br>".join(
                html.escape(line, quote=True)
                for line in sanitize_inline(value, keep_newlines=True).split("\n")
            )

        html_parts = ["""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body { font-family: Arial, 'Microsoft YaHei', sans-serif; line-height: 1.6; color: #333; }
        .container { max-width: 600px; margin: 0 auto; padding: 20px; }
        .header { background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 20px; border-radius: 8px 8px 0 0; }
        .header h1 { margin: 0; font-size: 24px; }
        .content { background: #f9f9f9; padding: 20px; border-radius: 0 0 8px 8px; }
        .info-item { margin: 10px 0; padding: 10px; background: white; border-left: 4px solid #667eea; }
        .info-label { font-weight: bold; color: #667eea; }
        .file-list { background: white; padding: 15px; margin: 10px 0; border-radius: 4px; }
        .file-item { padding: 5px 0; border-bottom: 1px solid #eee; }
        .file-item:last-child { border-bottom: none; }
        .badge { display: inline-block; padding: 2px 8px; border-radius: 3px; font-size: 12px; margin-right: 5px; }
        .badge-add { background: #d4edda; color: #155724; }
        .badge-remove { background: #f8d7da; color: #721c24; }
        .badge-modify { background: #fff3cd; color: #856404; }
        .summary { background: #e7f3ff; padding: 15px; border-radius: 4px; margin: 10px 0; }
        .footer { text-align: center; color: #999; font-size: 12px; margin-top: 20px; }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>任务完成通知</h1>
        </div>
        <div class="content">
"""]

        def add_info(label: Any, value_html: str) -> None:
            html_parts.append(
                f'\n            <div class="info-item">\n'
                f'                <span class="info-label">{esc(label)}:</span> {value_html}\n'
                f"            </div>\n"
            )

        if self.config.get("include_project_name", True) and sanitize_inline(training_info.get("project_name", "")):
            add_info(
                training_info.get("project_name_title", "项目"),
                esc(training_info.get("project_name")),
            )

        if self.config.get("include_start_time", True) and sanitize_inline(training_info.get("start_time", "")):
            add_info(training_info.get("start_time_title", "开始"), esc(training_info.get("start_time")))

        if self.config.get("include_end_time", True) and sanitize_inline(training_info.get("end_time", "")):
            add_info(training_info.get("end_time_title", "结束"), esc(training_info.get("end_time")))

        if self.config.get("include_method", True) and sanitize_inline(training_info.get("method", "")):
            add_info(training_info.get("method_title", "方式"), esc(training_info.get("method")))

        if training_info.get("keyword"):
            add_info(training_info.get("keyword_title", "触发关键词"), esc(training_info.get("keyword")))

        if training_info.get("target_file"):
            add_info(training_info.get("target_file_title", "检测到的文件"), esc(training_info.get("target_file")))

        report = training_info.get("report")
        if isinstance(report, dict) and report:
            if self.config.get("include_report_summary", True):
                html_parts.append(
                    f'\n            <div class="summary">\n'
                    f"                <strong>变化统计:</strong> {esc(format_report_summary(report))}\n"
                    f"            </div>\n"
                )

            if self.config.get("include_report_details", True):
                groups = [
                    ("added_files", "新增文件", "新增", "badge-add"),
                    ("modified_files", "修改文件", "修改", "badge-modify"),
                    ("removed_files", "删除文件", "删除", "badge-remove"),
                ]
                for files_key, title, badge, badge_cls in groups:
                    files = report.get(files_key)
                    if not isinstance(files, list) or not files:
                        continue
                    html_parts.append(f'<div class="file-list"><strong>{title}:</strong>')
                    for item in files[: self.max_items]:
                        info = item if isinstance(item, dict) else {"path": str(item)}
                        size_text = format_file_size(info)
                        path_html = esc(info.get("path") or info.get("name") or "")
                        size_part = f" ({esc(size_text)})" if size_text else ""
                        action = sanitize_inline(info.get("action", ""))
                        action_part = f" - {esc(action)}" if action else ""
                        html_parts.append(
                            f'<div class="file-item"><span class="badge {badge_cls}">{badge}</span>'
                            f"{path_html}{size_part}{action_part}</div>"
                        )
                    if len(files) > self.max_items:
                        remaining = len(files) - self.max_items
                        html_parts.append(
                            f'<div class="file-item">... 等共 {len(files)} 项（其余 {remaining} 项未显示）</div>'
                        )
                    html_parts.append("</div>")

            if self.config.get("include_report_actions", True) and report.get("actions"):
                actions = report.get("actions") or []
                if isinstance(actions, str):
                    actions = [actions]
                actions_text = ", ".join(sanitize_inline(a) for a in actions if sanitize_inline(a))
                if actions_text:
                    add_info("建议操作", esc(actions_text))

        report_url = sanitize_inline(self.config.get("report_url") or training_info.get("report_url") or "")
        if report_url:
            add_info("报告", esc(report_url))

        if self.config.get("include_duration", True) and sanitize_inline(training_info.get("duration", "")):
            add_info(training_info.get("duration_title", "耗时"), esc(training_info.get("duration")))

        if self.config.get("include_hostname", True) and sanitize_inline(training_info.get("hostname", "")):
            add_info(training_info.get("hostname_title", "主机"), esc(training_info.get("hostname")))

        if self.config.get("include_gpu_info", True) and sanitize_inline(training_info.get("gpu_info", ""), keep_newlines=True):
            add_info(training_info.get("gpu_info_title", "GPU"), esc_multiline(training_info.get("gpu_info")))

        html_parts.append("""
        </div>
        <div class="footer">
            <p>此邮件由 TaskNya 自动发送</p>
        </div>
    </div>
</body>
</html>
""")

        return strip_emoji("".join(html_parts))

    def build_text_content(self, training_info: Dict[str, Any]) -> str:
        return render_task_content(training_info, self.config, style="text")

    def build_markdown_content(self, training_info: Dict[str, Any]) -> str:
        return render_task_content(training_info, self.config, style="markdown")

    def build_concise_content(self, training_info: Dict[str, Any], style: str = "text") -> str:
        return render_task_content(training_info, self.config, style=style)

    def render_content(self, training_info: Dict[str, Any], style: str = "text") -> str:
        """按指定风格渲染通知正文的兼容入口。"""
        return render_task_content(training_info, self.config, style=style)

    def build_context(self, training_info: Dict[str, Any]) -> Dict[str, str]:
        """构建变量替换上下文。"""
        return build_notification_context(training_info, self.config)

    @staticmethod
    def replace_variables(template: str, context: Dict[str, str], fetch_anime_quote: bool = True) -> str:
        """替换模板中的 ${var} 变量，自动检测并填充 anime_quote。"""
        if "${anime_quote}" in template:
            if fetch_anime_quote:
                context.setdefault("anime_quote", get_anime_quote())
            else:
                context.setdefault("anime_quote", "")
        else:
            context.setdefault("anime_quote", "")

        def replace(match):
            var_name = match.group(1)
            return str(context.get(var_name, match.group(0)))

        return re.sub(r"\$\{(\w+)\}", replace, template)
