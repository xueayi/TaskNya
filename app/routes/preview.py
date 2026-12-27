# -*- coding: utf-8 -*-
"""
通知预览 API 路由

提供 POST /api/tasks/preview，使用模拟文件事件渲染通知内容。
预览与正式通知共用同一套渲染逻辑，且不发起任何网络请求。
"""

import logging
from datetime import datetime
from typing import Dict, Any

from flask import Blueprint, jsonify, request

from core.notifier import (
    GenericWebhookNotifier,
    WebhookNotifier,
    WeComNotifier,
    EmailNotifier,
    MessageBuilder,
)
from core.notifier.message_builder import parse_bool_flag, parse_fold_min

logger = logging.getLogger(__name__)

preview_bp = Blueprint("preview", __name__, url_prefix="/api")


def build_preview_training_info(config: Dict[str, Any]) -> Dict[str, Any]:
    """构造模拟文件事件的任务信息，供预览与测试共用。"""
    config = config if isinstance(config, dict) else {}
    monitor_config = config.get("monitor")
    monitor_config = monitor_config if isinstance(monitor_config, dict) else {}
    project_name = monitor_config.get("project_name") or "示例项目"
    scan_path = monitor_config.get("check_directory_path") or "/path/to/project"
    group_by_folder = parse_bool_flag(
        monitor_config.get("check_directory_group_by_folder"), False
    )
    fold_volumes = parse_bool_flag(
        monitor_config.get("check_directory_fold_volumes"), False
    )
    fold_min = parse_fold_min(monitor_config.get("check_directory_fold_min"), 3)

    webhook_config = config.get("webhook")
    webhook_config = webhook_config if isinstance(webhook_config, dict) else {}
    builder = MessageBuilder(webhook_config)

    start_time = datetime(2026, 1, 1, 10, 0, 0)
    end_time = datetime(2026, 1, 1, 10, 5, 0)
    training_info = builder.build_training_info(
        start_time=start_time,
        end_time=end_time,
        project_name=project_name,
        method="目录变化检测",
        detail="",
        gpu_info=None,
    )
    training_info["hostname"] = "preview-host"

    added_files = [
        {
            "type": "added",
            "path": "output/model.pth",
            "name": "model.pth",
            "size": 134217728,
            "size_str": "128.0 MB",
            "mtime": "2026-01-01 10:04:30",
            "is_dir": False,
            "action": "备份模型",
        },
        {
            "type": "added",
            "path": "output/logs/train.log",
            "name": "train.log",
            "size": 2621440,
            "size_str": "2.5 MB",
            "mtime": "2026-01-01 10:04:45",
            "is_dir": False,
            "action": "",
        },
        {
            "type": "added",
            "path": "output/checkpoints",
            "name": "checkpoints",
            "size": 0,
            "size_str": "<目录>",
            "mtime": "2026-01-01 10:04:50",
            "is_dir": True,
            "action": "",
        },
    ]
    modified_files = [
        {
            "type": "modified",
            "path": "configs/train.yaml",
            "name": "train.yaml",
            "size": 1229,
            "size_str": "1.2 KB",
            "mtime": "2026-01-01 10:04:10",
            "is_dir": False,
            "action": "检查配置",
        }
    ]
    removed_files = [
        {
            "type": "removed",
            "path": "output/tmp/cache.bin",
            "name": "cache.bin",
            "size": 524288,
            "size_str": "512.0 KB",
            "mtime": "2026-01-01 10:03:55",
            "is_dir": False,
            "action": "",
        }
    ]

    if fold_volumes:
        volume_count = min(max(3, fold_min), 20)
        for index in range(1, volume_count + 1):
            volume_name = f"data.part{index:02d}.rar"
            added_files.append(
                {
                    "type": "added",
                    "path": f"output/volumes/{volume_name}",
                    "name": volume_name,
                    "size": 104857600,
                    "size_str": "100.0 MB",
                    "mtime": "2026-01-01 10:04:20",
                    "is_dir": False,
                    "action": "",
                }
            )

    added_count = len(added_files)
    modified_count = len(modified_files)
    removed_count = len(removed_files)

    training_info["report"] = {
        "timestamp": "2026-01-01 10:05:00",
        "scan_path": scan_path,
        "total_changes": added_count + modified_count + removed_count,
        "added_count": added_count,
        "removed_count": removed_count,
        "modified_count": modified_count,
        "added_files": added_files,
        "removed_files": removed_files,
        "modified_files": modified_files,
        "all_changes": added_files + modified_files + removed_files,
        "summary": f"新增 {added_count}, 修改 {modified_count}, 删除 {removed_count}",
        "actions": ["备份模型", "检查配置"],
        "group_by_folder": group_by_folder,
        "fold_volumes": fold_volumes,
        "fold_min": fold_min,
    }
    return training_info


def _resolve_channel_config(config: Dict[str, Any], channel: str) -> Dict[str, Any]:
    if channel == "generic_webhook":
        channel_config = config.get("generic_webhook")
        if isinstance(channel_config, dict) and channel_config:
            return channel_config
        generic_keys = {
            "style",
            "body",
            "include_anime_quote",
            "max_items",
            "report_url",
            "include_project_name",
            "include_start_time",
            "include_end_time",
            "include_duration",
            "include_method",
            "include_hostname",
            "include_gpu_info",
            "include_report_summary",
            "include_report_details",
            "include_report_actions",
        }
        if any(key in config for key in generic_keys):
            return config
        return {}
    channel_config = config.get(channel)
    if isinstance(channel_config, dict):
        return channel_config
    return {}


def render_preview(config: Dict[str, Any], channel: str = "generic_webhook") -> str:
    """使用指定渠道配置渲染预览正文，不发送网络请求。"""
    training_info = build_preview_training_info(config)
    channel = (channel or "generic_webhook").strip().lower()

    if channel in ("generic_webhook", "generic", "qq", "qq_bot"):
        notifier = GenericWebhookNotifier(_resolve_channel_config(config, "generic_webhook"))
        return notifier.render_content(training_info, fetch_anime_quote=False)
    if channel in ("webhook", "feishu"):
        notifier = WebhookNotifier(_resolve_channel_config(config, "webhook"))
        return notifier.render_content(training_info, fetch_anime_quote=False)
    if channel == "wecom":
        notifier = WeComNotifier(_resolve_channel_config(config, "wecom"))
        return notifier.render_content(training_info, fetch_anime_quote=False)
    if channel == "email":
        notifier = EmailNotifier(_resolve_channel_config(config, "email"))
        return notifier.render_content(training_info, fetch_anime_quote=False)
    raise ValueError(f"不支持的通知渠道: {channel}")


@preview_bp.route("/tasks/preview", methods=["POST"])
def preview_tasks():
    """
    渲染通知预览。

    Request Body:
        {"config": {完整配置}, "channel": "generic_webhook"（可选）}

    Returns:
        {"content": "渲染后的通知内容"}
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "请求体必须是 JSON 对象", "status": "error"}), 400

    config = payload.get("config")
    if config is None:
        config = {}
    if not isinstance(config, dict):
        return jsonify({"error": "config 必须是对象", "status": "error"}), 400

    channel = payload.get("channel") or request.args.get("channel") or "generic_webhook"
    try:
        content = render_preview(config, channel=channel)
    except ValueError as e:
        return jsonify({"error": str(e), "status": "error"}), 400
    except Exception as e:
        logger.error(f"渲染通知预览失败: {e}")
        return jsonify({"error": f"渲染通知预览失败: {e}", "status": "error"}), 500

    return jsonify({"content": content})


preview_task = preview_tasks
