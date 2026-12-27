# -*- coding: utf-8 -*-
"""
分卷折叠、目录分组展示与预览示例测试。
"""

import copy

from app.routes.preview import build_preview_training_info, render_preview
from core.notifier.generic_webhook_notifier import GenericWebhookNotifier
from core.notifier.message_builder import (
    build_notification_context,
    build_report_context,
    fold_volume_items,
    format_file_list,
    render_task_content,
)


MB = 1024 * 1024


def _file(path, size_mb=100, action=""):
    name = path.rsplit("/", 1)[-1]
    if size_mb is None:
        return {
            "path": path,
            "name": name,
            "is_dir": False,
            "action": action,
        }
    return {
        "path": path,
        "name": name,
        "size": int(size_mb * MB),
        "size_str": f"{float(size_mb):.1f} MB",
        "is_dir": False,
        "action": action,
    }


def _report(added, modified=None, removed=None, **switches):
    report = {
        "timestamp": "2026-01-01 10:05:00",
        "scan_path": "/data/project",
        "added_files": added,
        "modified_files": modified or [],
        "removed_files": removed or [],
        "actions": [],
    }
    report.update(switches)
    return report


def _info(report, project_name="示例项目"):
    return {
        "project_name": project_name,
        "start_time": "2026-01-01 10:00:00",
        "end_time": "2026-01-01 10:05:00",
        "duration": "0:05:00",
        "hostname": "test-host",
        "method": "目录变化检测",
        "detail": "",
        "report": report,
    }


def test_fold_volume_sequences_are_strict_and_conservative():
    files = [
        _file("vol/a.part01.rar", 100),
        _file("vol/a.part02.rar", 100),
        _file("vol/a.part03.rar", 100),
        _file("vol/b.7z.001", 10),
        _file("vol/b.7z.002", 10),
        _file("vol/b.7z.003", 10),
        _file("vol/c.zip.001", 5),
        _file("vol/c.zip.002", 5),
        _file("vol/c.zip.003", 5),
    ]
    folded = fold_volume_items(files, 3)
    assert len(folded) == 3
    assert [item["volume_count"] for item in folded] == [3, 3, 3]
    assert folded[0]["volume_start_number"] == "01"
    assert folded[0]["volume_end_number"] == "03"
    assert folded[0]["size_str"] == "300.0 MB"
    assert folded[1]["volume_start_number"] == "001"
    assert folded[2]["volume_end_name"] == "c.zip.003"

    # 普通编号、不同父目录、不同前缀、不同扩展名都不能误折叠。
    assert len(fold_volume_items([_file("img1.jpg"), _file("img2.jpg"), _file("img3.jpg")], 3)) == 3
    assert len(fold_volume_items([_file("f.001"), _file("f.002"), _file("f.003")], 3)) == 3
    assert len(fold_volume_items([_file("doc.part1.txt"), _file("doc.part2.txt"), _file("doc.part3.txt")], 3)) == 3
    separated = [
        _file("a/x.part01.rar"),
        _file("b/x.part02.rar"),
        _file("b/x.part03.rar"),
        _file("b/x.part04.rar"),
    ]
    folded_separated = fold_volume_items(separated, 3)
    assert len(folded_separated) == 2
    assert folded_separated[0]["path"] == "a/x.part01.rar"
    assert folded_separated[1]["volume_count"] == 3
    mixed = [
        _file("v/x.part01.rar"),
        _file("v/x.part02.7z"),
        _file("v/x.part03.zip"),
    ]
    assert len(fold_volume_items(mixed, 3)) == 3

    # 不连续序列只折叠真实连续的片段，不覆盖缺口。
    gap = [
        _file("v/x.7z.001"),
        _file("v/x.7z.002"),
        _file("v/x.7z.004"),
        _file("v/x.7z.005"),
        _file("v/x.7z.006"),
    ]
    folded_gap = fold_volume_items(gap, 3)
    assert len(folded_gap) == 3
    assert folded_gap[2]["volume_start_number"] == "004"
    assert folded_gap[2]["volume_end_number"] == "006"
    assert folded_gap[2]["volume_count"] == 3

    # 阈值以下不折叠；重复编号不猜测合并。
    assert len(fold_volume_items(files[:2], 3)) == 2
    duplicate = [
        _file("v/x.part1.rar"),
        _file("v/x.part01.rar"),
        _file("v/x.part2.rar"),
        _file("v/x.part3.rar"),
    ]
    assert len(fold_volume_items(duplicate, 2)) == 4


def test_render_fold_group_and_markdown_escaping():
    report = _report(
        [
            _file("output/volumes/my_data.part01.rar", 100),
            _file("output/volumes/my_data.part02.rar", 100),
            _file("output/volumes/my_data.part03.rar", 100),
            _file("output/logs/train_[x].log", 2),
            _file("configs/train.yaml", 1),
        ],
        fold_volumes=True,
        group_by_folder=True,
        fold_min=3,
    )

    text = render_task_content(_info(report), {"max_items": 10}, style="text")
    assert "新增 5 项" in text
    assert "新增:" in text
    assert "output/volumes:" in text
    assert "output/logs:" in text
    assert "configs:" in text
    assert (
        "output/volumes/my_data.part01.rar ~ my_data.part03.rar "
        "[3 个分卷, 总大小 300.0 MB]"
    ) in text
    assert "my_data.part02.rar" not in text
    assert "完整" not in text and "全套" not in text

    markdown = render_task_content(_info(report), {"max_items": 10}, style="markdown")
    assert "### 新增" in markdown
    assert "**output/volumes**" in markdown
    assert "**output/logs**" in markdown
    assert r"train\_\[x\].log" in markdown
    assert (
        "output/volumes/my_data.part01.rar ~ my_data.part03.rar "
        "[3 个分卷, 总大小 300.0 MB]"
    ) in markdown

    # 关闭分卷折叠时仍按原样展示全部条目。
    unfurled = render_task_content(
        _info(
            _report(
                [
                    _file("output/volumes/my_data.part01.rar", 100),
                    _file("output/volumes/my_data.part02.rar", 100),
                    _file("output/volumes/my_data.part03.rar", 100),
                ],
                fold_volumes=False,
                group_by_folder=False,
            )
        ),
        {"max_items": 10},
        style="text",
    )
    assert unfurled.count("my_data.part0") == 3
    assert "个分卷" not in unfurled
    assert "output/volumes:" not in unfurled


def test_render_reads_fold_min_and_preserves_real_statistics_and_report():
    added = [
        _file("v/x.part01.rar", 10),
        _file("v/x.part02.rar", 10),
        _file("v/x.part03.rar", 10),
    ]
    report = _report(added, fold_volumes=True, group_by_folder=False, fold_min=4)
    original = copy.deepcopy(report)
    content = render_task_content(_info(report), {"max_items": 10}, style="text")
    assert "新增 3 项" in content
    assert "个分卷" not in content
    assert report == original

    report["fold_min"] = "3"
    content = render_task_content(_info(report), {"max_items": 10}, style="text")
    assert "新增 3 项" in content
    assert "v/x.part01.rar ~ x.part03.rar [3 个分卷, 总大小 30.0 MB]" in content
    assert len(report["added_files"]) == 3
    assert report["added_files"] == original["added_files"]


def test_fold_then_truncate_uses_real_file_counts():
    # 折叠后展示项为 [普通, 3 卷组, 普通]；截断为 1 项时剩余应按 4 个真实文件计。
    added = [
        _file("a.bin", 1),
        _file("v/x.7z.001", 10),
        _file("v/x.7z.002", 10),
        _file("v/x.7z.003", 10),
        _file("z.bin", 1),
    ]
    report = _report(added, fold_volumes=True, group_by_folder=False, fold_min=3)
    content = render_task_content(_info(report), {"max_items": 1}, style="text")
    assert "新增 5 项" in content
    assert "a.bin" in content
    assert "x.7z.001" not in content
    assert "另有 4 项变更" in content

    content = render_task_content(_info(report), {"max_items": 2}, style="text")
    assert "v/x.7z.001 ~ x.7z.003 [3 个分卷, 总大小 30.0 MB]" in content
    assert "另有 1 项变更" in content
    assert "z.bin" not in content

    context = build_report_context(report, max_items=2)
    assert "等共 5 项" in context["report_added_list"]
    assert "其余 1 项未显示" in context["report_added_list"]
    assert "3 个分卷" in context["report_added_list"]


def test_custom_webhook_report_variables_use_switches_without_rewriting_template():
    report = _report(
        [
            _file("v/x.part01.rar", 100),
            _file("v/x.part02.rar", 100),
            _file("v/x.part03.rar", 100),
            _file("docs/readme.txt", 1),
        ],
        fold_volumes=True,
        group_by_folder=True,
        fold_min=3,
    )
    body = (
        '{"content": "开头 ${project_name}\\n${report_added_list}\\n'
        '${report_change_list}\\n固定链接 https://example.com/a"}'
    )
    notifier = GenericWebhookNotifier(
        {
            "enabled": True,
            "url": "http://example.invalid/hook",
            "style": "custom",
            "body": body,
            "include_anime_quote": False,
            "max_items": 10,
        }
    )
    content = notifier.render_content(_info(report), fetch_anime_quote=False)
    assert "开头 示例项目" in content
    assert "v:" in content
    assert "docs:" in content
    assert "v/x.part01.rar ~ x.part03.rar [3 个分卷, 总大小 300.0 MB]" in content
    assert "[新增] v/x.part01.rar ~ x.part03.rar [3 个分卷, 总大小 300.0 MB]" in content
    assert "固定链接 https://example.com/a" in content

    context = build_notification_context(_info(report), {"max_items": 10})
    assert context["report_added_count"] == "4"
    assert "3 个分卷" in context["report_added_list"]
    assert context["report_total"] == "4"


def test_generic_webhook_text_and_markdown_use_report_switches():
    report = _report(
        [
            _file("vol/a_data.part01.rar", 100),
            _file("vol/a_data.part02.rar", 100),
            _file("vol/a_data.part03.rar", 100),
            _file("other/b.bin", 1),
        ],
        fold_volumes=True,
        group_by_folder=True,
        fold_min=3,
    )
    info = _info(report)

    text_notifier = GenericWebhookNotifier(
        {
            "enabled": True,
            "url": "http://example.invalid/hook",
            "style": "text",
            "include_anime_quote": False,
            "max_items": 10,
        }
    )
    text = text_notifier.render_content(info, fetch_anime_quote=False)
    assert "vol:" in text
    assert "other:" in text
    assert "a_data.part01.rar ~ a_data.part03.rar [3 个分卷, 总大小 300.0 MB]" in text
    assert "**" not in text

    md_notifier = GenericWebhookNotifier(
        {
            "enabled": True,
            "url": "http://example.invalid/hook",
            "style": "markdown",
            "include_anime_quote": False,
            "max_items": 10,
        }
    )
    markdown = md_notifier.render_content(info, fetch_anime_quote=False)
    assert "**vol**" in markdown
    assert "a_data.part01.rar ~ a_data.part03.rar [3 个分卷, 总大小 300.0 MB]" in markdown
    assert "### 新增" in markdown


def test_preview_reports_switches_and_includes_volume_sample():
    default_info = build_preview_training_info({"monitor": {}})
    default_report = default_info["report"]
    assert default_report["group_by_folder"] is False
    assert default_report["fold_volumes"] is False
    assert default_report["fold_min"] == 3
    assert default_report["added_count"] == 3
    assert not any("part" in item["name"] for item in default_report["added_files"])

    config = {
        "monitor": {
            "project_name": "预览项目",
            "check_directory_fold_volumes": True,
            "check_directory_group_by_folder": True,
            "check_directory_fold_min": 3,
        },
        "generic_webhook": {
            "style": "markdown",
            "include_anime_quote": False,
            "max_items": 10,
        },
    }
    info = build_preview_training_info(config)
    report = info["report"]
    assert report["fold_volumes"] is True
    assert report["group_by_folder"] is True
    assert report["fold_min"] == 3
    assert report["added_count"] == 6
    assert report["summary"] == "新增 6, 修改 1, 删除 1"
    volume_names = [
        item["name"] for item in report["added_files"] if item["name"].endswith(".rar")
    ]
    assert volume_names == [
        "data.part01.rar",
        "data.part02.rar",
        "data.part03.rar",
    ]

    content = render_preview(config, "generic_webhook")
    assert "**output/volumes**" in content
    assert (
        "output/volumes/data.part01.rar ~ data.part03.rar "
        "[3 个分卷, 总大小 300.0 MB]"
    ) in content
    assert "新增 6 项" in content

    config["monitor"]["check_directory_fold_min"] = 5
    info = build_preview_training_info(config)
    report = info["report"]
    assert report["fold_min"] == 5
    assert report["added_count"] == 8
    content = render_preview(config, "generic_webhook")
    assert (
        "output/volumes/data.part01.rar ~ data.part05.rar "
        "[5 个分卷, 总大小 500.0 MB]"
    ) in content


def test_format_file_list_grouping_and_zero_max_items_keep_real_totals():
    files = [
        _file("b/x.7z.001", 1),
        _file("b/x.7z.002", 1),
        _file("b/x.7z.003", 1),
        _file("a/y.txt", 1),
    ]
    content = format_file_list(
        files,
        max_items=2,
        fold_volumes=True,
        fold_min=3,
        group_by_folder=True,
    )
    assert content.startswith("b:")
    assert "1. b/x.7z.001 ~ x.7z.003 [3 个分卷, 总大小 3.0 MB]" in content
    assert "a:" in content
    assert "其余 0 项未显示" not in content
    assert "2. a/y.txt [1.0 MB]" in content

    zero = format_file_list(files, max_items=0, fold_volumes=True, fold_min=3)
    assert "等共 4 项（其余 4 项未显示）" in zero
