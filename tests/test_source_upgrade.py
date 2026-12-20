# -*- coding: utf-8 -*-
"""
文件源升级专项测试

覆盖目录/单文件监控的稳定确认、合并推送、SQLite 持久化、重启与断连恢复、
报告不自触发、原生 WebDAV（PROPFIND + sync-collection）及基准脚本。
"""

import base64
import json
import os
import subprocess
import sys
import threading
import time
from email.utils import formatdate
from urllib.parse import quote, unquote, urlparse
from xml.etree import ElementTree as ET

import pytest

from core.monitor.directory_monitor import DirectoryMonitor, FileInfo
from core.monitor.file_monitor import FileMonitor
from core.monitor.file_source import SourceError, parent_of
from core.monitor.source_index import SourceIndex, make_index_path


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "tasknya-data"
    monkeypatch.setenv("TASKNYA_DATA_DIR", str(path))
    return path


def make_dir_monitor(path, **overrides):
    config = {
        "check_directory_enabled": True,
        "check_directory_path": str(path),
        "check_directory_recheck_delay": 0,
        "check_directory_detect_added": True,
        "check_directory_detect_removed": True,
        "check_directory_detect_modified": True,
    }
    config.update(overrides)
    return DirectoryMonitor(config)


def wait_for(predicate, timeout=2.0, interval=0.01):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class _FakeWatchdogAccelerator:
    """无第三方依赖的本地事件加速器替身。"""

    events = set()

    def __init__(self, root):
        self.root = root
        self.stopped = False

    @property
    def available(self):
        return True

    @property
    def alive(self):
        return not self.stopped

    def drain_dirs(self):
        result = set(type(self).events)
        type(self).events.clear()
        return result

    def clear(self):
        type(self).events.clear()

    def stop(self):
        self.stopped = True


class TestDirectorySourceBasics:
    def test_default_recheck_delay_and_zero(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        default_monitor = DirectoryMonitor(
            {"check_directory_enabled": True, "check_directory_path": str(target)}
        )
        assert default_monitor.recheck_delay == 60.0
        assert default_monitor.full_verify_interval == 300.0
        zero_monitor = make_dir_monitor(target, check_directory_recheck_delay=0)
        assert zero_monitor.recheck_delay == 0.0
        parsed = make_dir_monitor(target, check_directory_recheck_delay="0.25s")
        assert parsed.recheck_delay == pytest.approx(0.25)

    def test_generic_config_and_public_status(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        (target / "a.txt").write_text("a", encoding="utf-8")
        monitor = make_dir_monitor(
            target,
            task_id="task-status",
            check_directory_recheck_delay=0.2,
        )
        assert monitor.status == "initializing"
        assert monitor.pending_count == 0
        assert monitor.scanned_count == 0

        triggered, method, detail = monitor.check()
        assert (triggered, method, detail) == (False, "初始化中", None)
        assert monitor.status == "running"
        assert monitor.scanned_count == 1
        assert monitor.pending_count == 0

        (target / "b.txt").write_text("b", encoding="utf-8")
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "等待二次确认"
        assert monitor.status == "rechecking"
        assert monitor.pending_count == 1
        time.sleep(0.22)
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert "b.txt" in report
        assert monitor.status == "running"
        assert monitor.pending_count == 0
        assert monitor.scanned_count == 2

    def test_merged_report_and_stability_by_size_mtime(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        monitor = make_dir_monitor(target, check_directory_recheck_delay=0.12)
        monitor.check()

        (target / "a.bin").write_bytes(b"1")
        (target / "b.bin").write_bytes(b"22")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 2

        time.sleep(0.07)
        assert monitor.check()[0] is False
        assert monitor.pending_count == 2

        time.sleep(0.06)
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        data = monitor.get_report_data()
        assert data["added_count"] == 2
        assert data["total_changes"] == 2
        assert {item["path"] for item in data["added_files"]} == {"a.bin", "b.bin"}
        assert "a.bin" in report and "b.bin" in report

    def test_modified_before_stability_resets_item(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        monitor = make_dir_monitor(target, check_directory_recheck_delay=0.12)
        monitor.check()

        (target / "growing.bin").write_bytes(b"1")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        time.sleep(0.07)
        with open(target / "growing.bin", "ab") as handle:
            handle.write(b"333")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        time.sleep(0.07)
        assert monitor.check()[0] is False
        time.sleep(0.06)
        triggered, _, _ = monitor.check()
        assert triggered is True
        data = monitor.get_report_data()
        assert data["added_count"] == 1
        assert data["added_files"][0]["path"] == "growing.bin"
        assert data["added_files"][0]["size"] == 4

    def test_per_item_confirmation_and_revert(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        monitor = make_dir_monitor(target, check_directory_recheck_delay=0.15)
        monitor.check()

        (target / "first.txt").write_text("1", encoding="utf-8")
        monitor.check()
        time.sleep(0.08)
        (target / "second.txt").write_text("2", encoding="utf-8")
        monitor.check()
        assert monitor.pending_count == 2

        time.sleep(0.09)
        triggered, _, _ = monitor.check()
        assert triggered is True
        assert monitor.get_report_data()["added_count"] == 1
        assert monitor.get_report_data()["all_changes"][0]["path"] == "first.txt"
        assert monitor.pending_count == 1
        assert monitor.status == "rechecking"

        time.sleep(0.08)
        triggered, _, _ = monitor.check()
        assert triggered is True
        assert monitor.get_report_data()["all_changes"][0]["path"] == "second.txt"
        assert monitor.pending_count == 0

        (target / "temp.txt").write_text("x", encoding="utf-8")
        monitor.check()
        (target / "temp.txt").unlink()
        assert monitor.check()[0] is False
        assert monitor.pending_count == 0
        assert monitor.status == "running"

    def test_report_does_not_self_trigger_default_and_custom(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        monitor = make_dir_monitor(target)
        monitor.check()
        (target / "result.txt").write_text("done", encoding="utf-8")
        assert monitor.check()[0] is True
        report_file = data_dir / "reports" / "default.txt"
        assert monitor._report_file_path() == str(report_file)
        assert report_file.exists()
        assert report_file.parent == data_dir / "reports"
        assert "result.txt" in report_file.read_text(encoding="utf-8")
        assert not (target / "tasknya_monitor_report.txt").exists()
        assert "tasknya_monitor_report.txt" not in monitor._index.all_entries()
        assert set(monitor._index.all_entries()) == {"result.txt"}
        assert [path.name for path in target.iterdir()] == ["result.txt"]

        for _ in range(3):
            triggered, _, _ = monitor.check()
            assert triggered is False
            assert monitor.get_report_data()["total_changes"] == 1

        custom = target / "reports" / "custom.txt"
        custom.parent.mkdir()
        custom_monitor = make_dir_monitor(
            target,
            check_directory_report_path=str(custom),
            task_id="custom-report",
        )
        assert custom_monitor._report_file_path() == str(custom)
        custom_monitor.check()
        (target / "done2.txt").write_text("ok", encoding="utf-8")
        assert custom_monitor.check()[0] is True
        assert custom.exists()
        assert "done2.txt" in custom.read_text(encoding="utf-8")
        for _ in range(2):
            assert custom_monitor.check()[0] is False

    def test_report_missing_parent_dir_does_not_self_trigger(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        report_file = target / "reports" / "custom.txt"
        monitor = make_dir_monitor(
            target,
            check_directory_include_folders=True,
            check_directory_report_path=str(report_file),
            task_id="custom-report-dir",
        )
        monitor.check()
        (target / "done.txt").write_text("ok", encoding="utf-8")
        assert monitor.check()[0] is True
        assert report_file.exists()
        assert "reports" not in monitor._index.all_entries()
        assert "reports" not in monitor._index.all_dirs()
        assert monitor.check()[0] is False

    def test_watch_acceleration_rechecks_pending_without_new_events(
        self, tmp_path, data_dir, monkeypatch
    ):
        import core.monitor.file_source as file_source_module

        _FakeWatchdogAccelerator.events = set()
        monkeypatch.setattr(
            file_source_module,
            "_LocalWatchAccelerator",
            _FakeWatchdogAccelerator,
        )
        target = tmp_path / "watch"
        target.mkdir()
        monitor = make_dir_monitor(
            target,
            check_directory_recheck_delay=0.12,
            check_directory_detect_modified=False,
        )
        monitor.check()
        assert monitor._runtime_source.watch_active is True

        (target / "watched.txt").write_text("v1", encoding="utf-8")
        _FakeWatchdogAccelerator.events.add("")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1

        time.sleep(0.07)
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        assert monitor.status == "rechecking"

        time.sleep(0.07)
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert "watched.txt" in report
        assert monitor.pending_count == 0

        (target / "reverted.txt").write_text("tmp", encoding="utf-8")
        _FakeWatchdogAccelerator.events.add("")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        (target / "reverted.txt").unlink()
        assert monitor.check()[0] is False
        assert monitor.pending_count == 0
        assert monitor.status == "running"

    def test_periodic_full_verify_catches_modified_file_with_watch(
        self, tmp_path, data_dir, monkeypatch
    ):
        import core.monitor.file_source as file_source_module

        _FakeWatchdogAccelerator.events = set()
        monkeypatch.setattr(
            file_source_module,
            "_LocalWatchAccelerator",
            _FakeWatchdogAccelerator,
        )
        target = tmp_path / "watch"
        target.mkdir()
        file_path = target / "data.bin"
        file_path.write_bytes(b"a")
        monitor = make_dir_monitor(
            target,
            check_directory_recheck_delay=0,
            check_directory_full_verify_interval=0.06,
        )
        monitor.check()
        assert monitor._runtime_source.watch_active is True

        before = os.stat(file_path)
        file_path.write_bytes(b"updated")
        os.utime(
            file_path,
            ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000),
        )
        assert monitor.check()[0] is False

        time.sleep(0.07)
        triggered, method, _ = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert monitor.get_report_data()["modified_files"][0]["path"] == "data.bin"

    def test_exclude_keywords_and_folders(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        (target / "keep").mkdir(parents=True)
        (target / "skip_tmp").mkdir()
        (target / "keep" / "a.txt").write_text("a", encoding="utf-8")
        (target / "skip_tmp" / "b.txt").write_text("b", encoding="utf-8")
        monitor = make_dir_monitor(
            target,
            check_directory_exclude_keywords=["skip_tmp"],
            check_directory_include_folders=True,
        )
        monitor.check()
        files = set(monitor._last_snapshot.files.keys())
        assert "keep" in files
        assert "keep/a.txt" in files
        assert not any("skip_tmp" in path for path in files)

    def test_missing_path_then_initial_baseline(self, tmp_path, data_dir):
        target = tmp_path / "later"
        monitor = make_dir_monitor(target)
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "路径不存在"
        assert monitor.status == "error"
        target.mkdir()
        (target / "a.txt").write_text("a", encoding="utf-8")
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "初始化中"
        assert monitor.status == "running"
        assert monitor.scanned_count == 1

    def test_additions_only_poll_audits_without_full_and_reuses_metadata(
        self, tmp_path, data_dir, monkeypatch
    ):
        target = tmp_path / "watch"
        (target / "sub").mkdir(parents=True)
        known = target / "sub" / "known.txt"
        known.write_text("known", encoding="utf-8")
        monitor = make_dir_monitor(
            target,
            task_id="audit-reuse",
            check_directory_detect_modified=False,
            check_directory_watch=False,
            check_directory_full_verify_interval=300,
        )
        source = None
        monitor.check()
        source = monitor._runtime_source
        full_calls = []
        original_full = source._scan_full

        def counting_full(*args, **kwargs):
            full_calls.append(1)
            return original_full(*args, **kwargs)

        source._scan_full = counting_full
        scan_calls = []
        original_scan = source.scan

        def recording_scan(*args, **kwargs):
            scan_calls.append(dict(kwargs))
            return original_scan(*args, **kwargs)

        source.scan = recording_scan

        import os as os_module
        import core.monitor.file_source as file_source_module

        real_scandir = os_module.scandir
        known_abs = str(known)

        class _StrictEntry:
            def __init__(self, entry):
                self._entry = entry

            @property
            def name(self):
                return self._entry.name

            @property
            def path(self):
                return self._entry.path

            def is_dir(self, *args, **kwargs):
                if os.path.abspath(self._entry.path) == known_abs:
                    raise AssertionError("known file must not be probed")
                return self._entry.is_dir(*args, **kwargs)

            def stat(self, *args, **kwargs):
                if os.path.abspath(self._entry.path) == known_abs:
                    raise AssertionError("known file must not be stat-ed")
                return self._entry.stat(*args, **kwargs)

        def strict_scandir(path):
            iterator = real_scandir(path)
            if not os.path.abspath(str(path)).startswith(str(target)):
                return iterator

            class _Wrapper:
                def __enter__(self):
                    self._inner = iterator.__enter__()
                    return self

                def __exit__(self, *exc):
                    return iterator.__exit__(*exc)

                def __iter__(self):
                    for entry in self._inner:
                        yield _StrictEntry(entry)

            return _Wrapper()

        monkeypatch.setattr(file_source_module.os, "scandir", strict_scandir)

        monitor._last_full_verify = time.time() - 301
        assert monitor.check()[0] is False
        assert scan_calls[-1]["audit_dirs"] is True
        assert scan_calls[-1]["force_full"] is False
        assert full_calls == []
        assert monitor._audit_interval == pytest.approx(600.0)

        (target / "sub" / "new.txt").write_text("new", encoding="utf-8")
        monitor._last_full_verify = time.time() - 601
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert "sub/new.txt" in report
        assert monitor._audit_interval == pytest.approx(300.0)
        assert full_calls == []

    def test_periodic_audit_finds_change_even_when_dir_signature_unchanged(
        self, tmp_path, data_dir, monkeypatch
    ):
        target = tmp_path / "watch"
        (target / "sub").mkdir(parents=True)
        (target / "sub" / "a.txt").write_text("a", encoding="utf-8")
        monitor = make_dir_monitor(
            target,
            task_id="audit-change",
            check_directory_detect_modified=False,
            check_directory_watch=False,
            check_directory_full_verify_interval=0.05,
        )
        monitor.check()
        source = monitor._runtime_source
        frozen = dict(monitor._index.all_dirs())

        def frozen_stats(rels):
            results = []
            for rel in rels:
                record = frozen.get(rel)
                if record is None:
                    results.append((rel, None, "missing"))
                else:
                    results.append((rel, record, None))
            return results

        source._stat_dirs_batch = frozen_stats
        (target / "sub" / "b.txt").write_text("b", encoding="utf-8")
        assert monitor.check()[0] is False
        time.sleep(0.06)
        triggered, _, report = monitor.check()
        assert triggered is True
        assert "sub/b.txt" in report

    def test_empty_mountpoint_is_not_reported_as_deletion(
        self, tmp_path, data_dir, monkeypatch
    ):
        import core.monitor.file_source as file_source_module

        target = tmp_path / "watch"
        target.mkdir()
        (target / "a.txt").write_text("a", encoding="utf-8")
        (target / "b.txt").write_text("b", encoding="utf-8")
        monitor = make_dir_monitor(target, task_id="empty-mount")
        monitor.check()
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt"}

        original_scandir = file_source_module.os.scandir
        disconnected = {"active": True}
        scandir_calls = []

        def unreadable_scandir(path):
            if disconnected["active"] and os.path.abspath(str(path)) == str(target):
                scandir_calls.append(os.path.abspath(str(path)))
                raise OSError(5, "Input/output error")
            return original_scandir(path)

        monkeypatch.setattr(
            file_source_module.os, "scandir", unreadable_scandir
        )
        monitor._last_full_verify = (
            time.time() - monitor.full_verify_interval - 1
        )
        triggered, method, _ = monitor.check()
        assert scandir_calls == [os.path.abspath(str(target))]
        assert triggered is False
        assert method == "扫描失败"
        assert monitor.status == "error"
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt"}
        assert monitor.pending_count == 0
        assert monitor.get_report_data() is None

        disconnected["active"] = False
        assert monitor.check() == (False, "恢复中", None)
        assert monitor.status == "recovering"
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt"}
        assert monitor.pending_count == 0
        assert monitor.get_report_data() is None

        assert monitor.check() == (False, "未完成", None)
        assert monitor.status == "running"
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt"}
        assert monitor.get_report_data() is None

        (target / "c.txt").write_text("c", encoding="utf-8")
        assert monitor.check()[0] is True
        data = monitor.get_report_data()
        assert data["added_files"][0]["path"] == "c.txt"
        assert data["removed_count"] == 0
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt", "c.txt"}

    def test_normal_deletion_of_last_file_is_reported(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        (target / "a.txt").write_text("a", encoding="utf-8")
        (target / "b.txt").write_text("b", encoding="utf-8")
        monitor = make_dir_monitor(target, task_id="normal-last-delete")
        assert monitor.check() == (False, "初始化中", None)
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt"}

        (target / "a.txt").unlink()
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert monitor.get_report_data()["removed_files"][0]["path"] == "a.txt"
        assert monitor.get_report_data()["removed_count"] == 1
        assert set(monitor._index.all_entries()) == {"b.txt"}
        assert "a.txt" in report

        (target / "b.txt").unlink()
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert monitor.get_report_data()["removed_files"][0]["path"] == "b.txt"
        assert monitor.get_report_data()["removed_count"] == 1
        assert monitor._index.all_entries() == {}
        assert "b.txt" in report

    def test_empty_directory_initial_baseline_is_allowed(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        monitor = make_dir_monitor(target, task_id="empty-baseline")
        assert monitor.check() == (False, "初始化中", None)
        assert monitor.status == "running"
        assert monitor._index.all_entries() == {}

    def test_root_replaced_by_empty_mountpoint_is_not_deletion(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        (target / "a.txt").write_text("a", encoding="utf-8")
        monitor = make_dir_monitor(target, task_id="replaced-root")
        monitor.check()
        backup = tmp_path / "watch-backup"
        target.rename(backup)
        target.mkdir()
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "扫描失败"
        assert set(monitor._index.all_entries()) == {"a.txt"}
        assert monitor.get_report_data() is None


class TestPersistenceAndRecovery:
    def test_sqlite_restart_is_silent_and_task_isolated(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        (target / "a.txt").write_text("a", encoding="utf-8")
        (target / "b.txt").write_text("b", encoding="utf-8")

        monitor = make_dir_monitor(target, task_id="task-one")
        monitor.check()
        assert monitor.index_path.startswith(str(data_dir))
        assert os.path.exists(monitor.index_path)
        other = make_dir_monitor(target, task_id="task-two")
        assert other.index_path != monitor.index_path

        (target / "c.txt").write_text("c", encoding="utf-8")
        assert monitor.check()[0] is True
        monitor.close()

        (target / "a.txt").unlink()
        (target / "d.txt").write_text("d", encoding="utf-8")

        restarted = make_dir_monitor(target, task_id="task-one")
        triggered, method, detail = restarted.check()
        assert (triggered, method, detail) == (False, "初始化中", None)
        assert restarted.status == "running"
        assert restarted.pending_count == 0
        indexed = set(restarted._index.all_entries().keys())
        assert "a.txt" not in indexed
        assert {"b.txt", "c.txt", "d.txt"} <= indexed
        assert restarted.scanned_count == 3

        (target / "e.txt").write_text("e", encoding="utf-8")
        triggered, method, report = restarted.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert restarted.get_report_data()["added_count"] == 1
        assert "e.txt" in report

    def test_error_does_not_delete_and_recovery_is_silent(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        (target / "a.txt").write_text("a", encoding="utf-8")
        (target / "b.txt").write_text("b", encoding="utf-8")
        monitor = make_dir_monitor(target, task_id="recover-task")
        monitor.check()

        (target / "new.txt").write_text("new", encoding="utf-8")
        monitor.check()  # recheck_delay=0 triggers
        assert monitor.get_report_data()["added_count"] == 1
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt", "new.txt"}

        target.rename(tmp_path / "moved-away")
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "路径不存在"
        assert monitor.status == "error"
        assert monitor.pending_count == 0
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt", "new.txt"}
        assert monitor.get_report_data()["removed_count"] == 0

        restored = tmp_path / "watch"
        restored.mkdir()
        (restored / "a.txt").write_text("a", encoding="utf-8")
        (restored / "changed.txt").write_text("changed", encoding="utf-8")

        triggered, method, detail = monitor.check()
        assert (triggered, method, detail) == (False, "恢复中", None)
        assert monitor.status == "recovering"
        assert monitor.pending_count == 0
        assert set(monitor._index.all_entries()) == {"a.txt", "changed.txt"}
        assert monitor.get_report_data()["removed_count"] == 0

        (restored / "after.txt").write_text("ok", encoding="utf-8")
        triggered, _, _ = monitor.check()
        assert triggered is True
        assert monitor.status == "running"
        assert monitor.get_report_data()["added_files"][0]["path"] == "after.txt"

    def test_incomplete_scan_never_reports_removals(self, tmp_path, data_dir):
        target = tmp_path / "watch"
        target.mkdir()
        (target / "a.txt").write_text("a", encoding="utf-8")
        monitor = make_dir_monitor(target)
        monitor.check()
        original_scan = monitor._runtime_source.scan

        def broken_scan(*args, **kwargs):
            from core.monitor.file_source import ScanResult

            return ScanResult(
                complete=False,
                error="permission denied",
                removed_paths={"a.txt"},
                is_delta=True,
            )

        monitor._runtime_source.scan = broken_scan
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "扫描失败"
        assert monitor.status == "error"
        assert "a.txt" in monitor._index.all_entries()

        monitor._runtime_source.scan = original_scan
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "恢复中"
        assert monitor.status == "recovering"
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "未完成"
        assert monitor.status == "running"

    def test_index_task_isolation_direct(self, tmp_path, data_dir):
        first = SourceIndex("alpha", str(data_dir))
        second = SourceIndex("alpha", str(data_dir))
        third = SourceIndex("beta", str(data_dir))
        assert first.path == second.path
        assert first.path != third.path
        assert make_index_path("beta", str(data_dir)) == third.path


class TestFileMonitorUpgrade:
    def test_unmounted_empty_mountpoint_is_not_deletion(
        self, tmp_path, data_dir, monkeypatch
    ):
        import core.monitor.file_source as file_source_module

        mount_dir = tmp_path / "dav-mount"
        mount_dir.mkdir()
        target = mount_dir / "result.bin"
        target.write_bytes(b"ok")
        monitor = FileMonitor(
            {
                "check_file_enabled": True,
                "check_file_path": str(target),
                "check_file_detect_deletion": True,
                "check_file_recheck_delay": 0,
                "task_id": "file-unmounted",
            }
        )
        assert monitor.check() == (False, "初始化中", None)
        assert monitor._initial_exists is True

        original_ismount = os.path.ismount
        monkeypatch.setattr(
            file_source_module.os.path,
            "ismount",
            lambda path: os.path.abspath(str(path)) == str(mount_dir)
            or original_ismount(path),
        )
        target.unlink()
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "扫描失败"
        assert monitor.status == "error"
        assert monitor._initial_exists is True

    def test_stability_and_recovery(self, tmp_path, data_dir):
        target = tmp_path / "result.bin"
        monitor = FileMonitor(
            {
                "check_file_enabled": True,
                "check_file_path": str(target),
                "check_file_detect_deletion": True,
                "check_file_recheck_delay": 0.12,
                "task_id": "file-task",
            }
        )
        assert monitor.status == "initializing"
        assert monitor.check() == (False, "初始化中", None)
        assert monitor.status == "running"
        assert monitor.scanned_count == 1

        target.write_bytes(b"1")
        assert monitor.check()[0] is False
        assert monitor.status == "rechecking"
        assert monitor.pending_count == 1
        time.sleep(0.06)
        target.write_bytes(b"12345")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        time.sleep(0.07)
        assert monitor.check()[0] is False
        time.sleep(0.07)
        triggered, method, detail = monitor.check()
        assert (triggered, method, detail) == (True, "目标文件检测", str(target))
        assert monitor.status == "running"
        assert monitor.pending_count == 0

        target.unlink()
        assert monitor.check()[0] is False
        time.sleep(0.13)
        triggered, method, _ = monitor.check()
        assert triggered is True
        assert method == "文件删除检测"

        target.write_bytes(b"again")
        assert monitor.check()[0] is False
        time.sleep(0.13)
        assert monitor.check()[0] is True

    def test_local_permission_error_not_treated_as_deleted(
        self, tmp_path, data_dir, monkeypatch
    ):
        target = tmp_path / "result.bin"
        target.write_bytes(b"data")
        monitor = FileMonitor(
            {
                "check_file_enabled": True,
                "check_file_path": str(target),
                "check_file_detect_deletion": True,
            }
        )
        monitor.check()

        import core.monitor.file_monitor as file_monitor_module

        original = file_monitor_module.stat_local_path

        def denied(path):
            raise SourceError("permission denied")

        monkeypatch.setattr(file_monitor_module, "stat_local_path", denied)
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "扫描失败"
        assert monitor.status == "error"
        assert monitor._initial_exists is True

        monkeypatch.setattr(file_monitor_module, "stat_local_path", original)
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "恢复中"
        assert monitor.status == "recovering"
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "未完成"
        assert monitor.status == "running"

    def test_restart_is_silent_baseline(self, tmp_path, data_dir):
        target = tmp_path / "result.bin"
        target.write_bytes(b"existing")
        config = {
            "check_file_enabled": True,
            "check_file_path": str(target),
            "check_file_detect_deletion": True,
            "check_file_recheck_delay": 0,
            "task_id": "file-restart",
        }
        monitor = FileMonitor(config)
        assert monitor.check() == (False, "初始化中", None)
        monitor.close()

        target.unlink()
        restarted = FileMonitor(config)
        assert restarted.check() == (False, "初始化中", None)
        assert restarted.status == "running"
        assert restarted.pending_count == 0
        assert restarted._initial_exists is False

        target.write_bytes(b"new")
        triggered, method, _ = restarted.check()
        assert triggered is True
        assert method == "目标文件检测"


class _WebDAVState:
    def __init__(self, prefix="/dav/watched"):
        self.prefix = prefix.rstrip("/")
        self.url = "http://fake-dav.local/dav"
        self.lock = threading.RLock()
        self.rev = 1
        self.tree = {"": {"is_dir": True, "size": 0, "mtime": 1700000000.0, "etag": '"root"'}}
        self.changes = []
        self.sync_supported = True
        self.report_status = None
        self.fail_status = None
        self.username = "davuser"
        self.password = "davpass"
        self.requests = []
        self.active = 0
        self.max_active = 0
        self.latency = 0.0

    def _touch(self, rel):
        self.rev += 1
        meta = self.tree.get(rel)
        self.changes.append((self.rev, rel, dict(meta) if meta is not None else None))
        return self.rev

    def add(self, rel, content=b"", is_dir=False, mtime=None):
        with self.lock:
            rel = rel.strip("/")
            if is_dir:
                self.tree[rel] = {
                    "is_dir": True,
                    "size": 0,
                    "mtime": mtime or (1700000100.0 + len(self.tree)),
                    "etag": '"%s"' % rel,
                }
            else:
                parts = rel.split("/")
                for index in range(1, len(parts)):
                    parent = "/".join(parts[:index])
                    if parent not in self.tree:
                        self.tree[parent] = {
                            "is_dir": True,
                            "size": 0,
                            "mtime": 1700000001.0,
                            "etag": '"%s"' % parent,
                        }
                self.tree[rel] = {
                    "is_dir": False,
                    "size": len(content),
                    "mtime": mtime or (1700000200.0 + self.rev),
                    "etag": '"%s-%s"' % (rel, self.rev),
                }
            self._touch(rel)

    def modify(self, rel, content):
        with self.lock:
            meta = dict(self.tree[rel])
            meta["size"] = len(content)
            meta["mtime"] = meta["mtime"] + 10.5
            meta["etag"] = '"%s-%s"' % (rel, self.rev + 1)
            self.tree[rel] = meta
            self._touch(rel)

    def remove(self, rel):
        with self.lock:
            rel = rel.strip("/")
            to_remove = [
                path
                for path in self.tree
                if path == rel or path.startswith(rel + "/")
            ]
            for path in sorted(to_remove, reverse=True):
                if path == "":
                    continue
                del self.tree[path]
                self._touch(path)

    def _rel_from_url(self, url):
        path = unquote(urlparse(url).path).rstrip("/") or "/"
        if path == self.prefix:
            return ""
        if path.startswith(self.prefix + "/"):
            return path[len(self.prefix) + 1 :]
        return None

    def _href(self, rel):
        suffix = self.prefix + ("/" + rel if rel else "/")
        if rel and self.tree.get(rel, {}).get("is_dir"):
            suffix += "/"
        return quote(suffix, safe="/")

    def _multistatus(self, items):
        parts = ['<?xml version="1.0" encoding="utf-8"?>', '<D:multistatus xmlns:D="DAV:">']
        for rel, meta in items:
            if meta is None:
                parts.append(
                    "<D:response><D:href>%s</D:href>"
                    "<D:status>HTTP/1.1 404 Not Found</D:status></D:response>"
                    % self._href(rel)
                )
                continue
            current = dict(meta)
            if rel == "":
                current["is_dir"] = True
            props = [
                "<D:getlastmodified>%s</D:getlastmodified>"
                % formatdate(current["mtime"], usegmt=True),
                "<D:getcontentlength>%s</D:getcontentlength>" % current["size"],
                "<D:getetag>%s</D:getetag>" % current["etag"],
            ]
            if current["is_dir"]:
                props.append("<D:resourcetype><D:collection/></D:resourcetype>")
            else:
                props.append("<D:resourcetype/>")
            parts.append(
                "<D:response><D:href>%s</D:href><D:propstat><D:prop>%s</D:prop>"
                "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
                % (self._href(rel), "".join(props))
            )
        parts.append("</D:multistatus>")
        return "".join(parts)

    def handle_request(self, method, url, data=None, headers=None, auth=None):
        headers = headers or {}
        if data is None:
            body = ""
        elif isinstance(data, bytes):
            body = data.decode("utf-8", errors="replace")
        else:
            body = str(data)
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.latency:
                time.sleep(self.latency)
            with self.lock:
                self.requests.append(
                    {
                        "method": method,
                        "url": url,
                        "path": urlparse(url).path,
                        "depth": headers.get("Depth"),
                        "body": body,
                        "auth": auth,
                    }
                )
            if self.username is not None and tuple(auth or ()) != (
                self.username,
                self.password,
            ):
                return _FakeResponse(401)
            if self.fail_status:
                return _FakeResponse(self.fail_status)
            if method not in ("PROPFIND", "REPORT"):
                return _FakeResponse(405)
            if method == "PROPFIND":
                rel = self._rel_from_url(url)
                if rel is None:
                    return _FakeResponse(404)
                with self.lock:
                    if rel not in self.tree:
                        return _FakeResponse(404)
                    depth = headers.get("Depth", "infinity")
                    items = [(rel, dict(self.tree[rel]))]
                    if depth != "0":
                        for child_rel, child_meta in self.tree.items():
                            if child_rel == rel:
                                continue
                            if parent_of(child_rel) == rel:
                                items.append((child_rel, dict(child_meta)))
                    xml = self._multistatus(items)
                return _FakeResponse(207, xml.encode("utf-8"))

            if self.report_status:
                return _FakeResponse(self.report_status)
            if not self.sync_supported:
                return _FakeResponse(501)
            if self.sync_supported == "invalid-token":
                return _FakeResponse(
                    403, b"<d:error xmlns:d='DAV:'><d:valid-sync-token/></d:error>"
                )
            token = ""
            try:
                root = ET.fromstring(body.encode("utf-8"))
                for element in root.iter():
                    if element.tag.endswith("sync-token") and element.text:
                        token = element.text.strip()
            except ET.ParseError:
                return _FakeResponse(400)
            with self.lock:
                if token:
                    try:
                        since = int(token.lstrip("t"))
                    except ValueError:
                        return _FakeResponse(
                            403,
                            b"<d:error xmlns:d='DAV:'><d:valid-sync-token/></d:error>",
                        )
                    seen = {}
                    for rev, rel, meta in self.changes:
                        if rev > since:
                            seen[rel] = meta
                    items = list(seen.items())
                else:
                    items = list(self.tree.items())
                xml = self._multistatus(items).replace(
                    "</D:multistatus>",
                    "<D:sync-token>t%s</D:sync-token></D:multistatus>" % self.rev,
                )
            return _FakeResponse(207, xml.encode("utf-8"))
        finally:
            with self.lock:
                self.active -= 1


class _FakeResponse:
    def __init__(self, status_code, content=b""):
        self.status_code = status_code
        self.content = content
        self.text = content.decode("utf-8", errors="replace")


@pytest.fixture
def webdav_server(monkeypatch):
    import requests

    state = _WebDAVState()

    def fake_request(session_self, method, url, data=None, headers=None, timeout=None, **kwargs):
        return state.handle_request(
            method, url, data=data, headers=headers, auth=getattr(session_self, "auth", None)
        )

    monkeypatch.setattr(requests.Session, "request", fake_request)
    yield state


class TestWebDAVSource:
    def _config(self, state, **overrides):
        config = {
            "check_directory_enabled": True,
            "check_directory_source": "webdav",
            "webdav_url": state.url,
            "webdav_username": state.username,
            "webdav_password": state.password,
            "check_directory_path": "watched",
            "check_directory_recheck_delay": 0,
            "check_directory_detect_added": True,
            "check_directory_detect_removed": True,
            "check_directory_detect_modified": True,
        }
        config.update(overrides)
        return config

    def test_sync_collection_add_modify_remove(self, webdav_server, data_dir):
        state = webdav_server
        state.add("a.txt", b"aaaa", mtime=1700000300.0)
        state.add("sub/b.txt", b"bbbbbbb", mtime=1700000310.0)
        monitor = DirectoryMonitor(self._config(state, task_id="dav-sync"))
        triggered, method, _ = monitor.check()
        assert (triggered, method) == (False, "初始化中")
        assert monitor.status == "running"
        assert monitor.scanned_count == 2
        assert state.requests[-1]["method"] == "REPORT"
        assert all(req["method"] == "REPORT" for req in state.requests)
        assert state.requests[-1]["path"].startswith("/dav/watched")
        token = monitor._index.meta_get("webdav_sync_token")
        assert token and token.startswith("t")

        state.add("sub/c.txt", b"cc", mtime=1700000320.0)
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert "sub/c.txt" in report
        assert state.requests[-1]["method"] == "REPORT"
        assert "t%s" % max(1, state.rev - 1) in state.requests[-1]["body"]

        state.modify("a.txt", b"aaaa-updated")
        triggered, _, _ = monitor.check()
        assert triggered is True
        assert monitor.get_report_data()["modified_files"][0]["path"] == "a.txt"

        state.remove("sub/b.txt")
        triggered, _, _ = monitor.check()
        assert triggered is True
        assert monitor.get_report_data()["removed_files"][0]["path"] == "sub/b.txt"
        assert monitor._index.get_entry("sub/b.txt") is None
        assert monitor._index.meta_get("webdav_sync_token") == "t%s" % state.rev

    def test_sync_pending_holds_token_and_retries(self, webdav_server, data_dir):
        state = webdav_server
        state.add("a.txt", b"a")
        monitor = DirectoryMonitor(
            self._config(state, check_directory_recheck_delay=0.12, task_id="dav-pending")
        )
        monitor.check()
        initial_token = monitor._index.meta_get("webdav_sync_token")

        state.add("b.txt", b"b")
        assert monitor.check()[0] is False
        assert monitor.status == "rechecking"
        assert monitor.pending_count == 1
        assert monitor._index.meta_get("webdav_sync_token") == initial_token
        first_pending_reqs = len(state.requests)

        time.sleep(0.06)
        state.modify("b.txt", b"bbbb")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        assert monitor._index.meta_get("webdav_sync_token") == initial_token
        assert len(state.requests) == first_pending_reqs + 1

        time.sleep(0.07)
        assert monitor.check()[0] is False
        time.sleep(0.07)
        triggered, _, _ = monitor.check()
        assert triggered is True
        data = monitor.get_report_data()
        assert data["added_count"] == 1
        assert data["added_files"][0]["path"] == "b.txt"
        assert data["added_files"][0]["size"] == 4
        assert monitor.status == "running"
        assert monitor._index.meta_get("webdav_sync_token") == "t%s" % state.rev

    def test_propfind_fallback_and_bounded_concurrency(self, webdav_server, data_dir):
        state = webdav_server
        state.sync_supported = False
        state.latency = 0.01
        for dir_index in range(6):
            for file_index in range(2):
                state.add(
                    "dir%02d/file%02d.txt" % (dir_index, file_index),
                    b"x" * (file_index + 1),
                )
        monitor = DirectoryMonitor(
            self._config(
                state,
                task_id="dav-propfind",
                check_directory_max_workers=3,
                check_directory_batch_size=3,
            )
        )
        triggered, method, _ = monitor.check()
        assert (triggered, method) == (False, "初始化中")
        assert monitor.scanned_count == 12
        assert state.requests[0]["method"] == "REPORT"
        assert any(req["method"] == "PROPFIND" for req in state.requests)
        assert all(req["method"] == "PROPFIND" for req in state.requests[1:])
        assert 1 < state.max_active <= 3

        state.add("dir05/new.txt", b"new")
        triggered, _, report = monitor.check()
        assert triggered is True
        assert "dir05/new.txt" in report
        assert monitor._index.meta_get("webdav_sync_token") is None

    def test_sync_collection_415_falls_back_to_propfind_and_stops_reporting(
        self, webdav_server, data_dir
    ):
        state = webdav_server
        state.add("a.txt", b"a")
        state.add("sub/b.txt", b"bb")
        state.report_status = 415
        monitor = DirectoryMonitor(self._config(state, task_id="dav-415"))

        triggered, method, _ = monitor.check()
        assert (triggered, method) == (False, "初始化中")
        assert monitor.status == "running"
        assert monitor.scanned_count == 2
        assert set(monitor._index.all_entries()) == {"a.txt", "sub/b.txt"}
        assert monitor._index.meta_get("webdav_sync_token") is None
        assert state.requests[0]["method"] == "REPORT"
        assert all(req["method"] == "PROPFIND" for req in state.requests[1:])
        assert sum(req["method"] == "REPORT" for req in state.requests) == 1

        state.add("sub/c.txt", b"ccc")
        triggered, _, report = monitor.check()
        assert triggered is True
        assert "sub/c.txt" in report
        assert sum(req["method"] == "REPORT" for req in state.requests) == 1

    def test_sync_collection_415_with_existing_token_clears_token_and_stops_reporting(
        self, webdav_server, data_dir
    ):
        state = webdav_server
        state.add("a.txt", b"a")
        monitor = DirectoryMonitor(self._config(state, task_id="dav-415-token"))
        monitor.check()
        old_token = monitor._index.meta_get("webdav_sync_token")
        assert old_token and old_token.startswith("t")

        state.report_status = 415
        state.add("b.txt", b"b")
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert "b.txt" in report
        assert monitor._index.meta_get("webdav_sync_token") is None
        assert state.requests[-1]["method"] == "PROPFIND"
        report_requests = [req for req in state.requests if req["method"] == "REPORT"]
        assert len(report_requests) == 2
        assert old_token in report_requests[-1]["body"]

        state.add("c.txt", b"c")
        triggered, _, report = monitor.check()
        assert triggered is True
        assert "c.txt" in report
        assert sum(req["method"] == "REPORT" for req in state.requests) == 2
        assert monitor._index.meta_get("webdav_sync_token") is None

    def test_sync_collection_auth_failure_does_not_fall_back(
        self, webdav_server, data_dir
    ):
        state = webdav_server
        state.add("a.txt", b"a")
        state.report_status = 401
        monitor = DirectoryMonitor(self._config(state, task_id="dav-401"))

        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "连接失败"
        assert monitor.status == "error"
        assert monitor._index.entry_count() == 0
        assert state.requests
        assert all(req["method"] == "REPORT" for req in state.requests)

        state.report_status = None
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "初始化中"
        assert monitor.status == "running"
        assert set(monitor._index.all_entries()) == {"a.txt"}

    def test_webdav_error_does_not_delete_and_recovers_silently(
        self, webdav_server, data_dir
    ):
        state = webdav_server
        state.add("a.txt", b"a")
        state.add("b.txt", b"b")
        monitor = DirectoryMonitor(self._config(state, task_id="dav-error"))
        monitor.check()
        before = set(monitor._index.all_entries())
        assert before == {"a.txt", "b.txt"}

        state.fail_status = 503
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "连接失败"
        assert monitor.status == "error"
        assert monitor.pending_count == 0
        assert set(monitor._index.all_entries()) == before

        state.add("c.txt", b"c")
        state.remove("a.txt")
        state.fail_status = None
        triggered, method, detail = monitor.check()
        assert (triggered, method, detail) == (False, "恢复中", None)
        assert monitor.status == "recovering"
        assert set(monitor._index.all_entries()) == {"b.txt", "c.txt"}
        assert monitor.get_report_data() is None

        state.add("d.txt", b"d")
        triggered, _, _ = monitor.check()
        assert triggered is True
        assert monitor.status == "running"
        assert monitor.get_report_data()["added_files"][0]["path"] == "d.txt"

    def test_sync_token_invalid_falls_back_to_propfind(self, webdav_server, data_dir):
        state = webdav_server
        state.add("a.txt", b"a")
        monitor = DirectoryMonitor(self._config(state, task_id="dav-token"))
        monitor.check()
        assert monitor._index.meta_get("webdav_sync_token") is not None

        state.sync_supported = "invalid-token"
        state.add("b.txt", b"b")
        triggered, _, report = monitor.check()
        assert triggered is True
        assert "b.txt" in report
        assert any(req["method"] == "PROPFIND" for req in state.requests)

    def test_sync_file_replaced_by_directory_is_not_left_stale(
        self, webdav_server, data_dir
    ):
        state = webdav_server
        state.add("node", b"file", mtime=1700000400.0)
        monitor = DirectoryMonitor(
            self._config(
                state,
                task_id="dav-type-change",
                check_directory_include_folders=False,
            )
        )
        monitor.check()
        assert set(monitor._index.all_entries()) == {"node"}

        state.remove("node")
        state.add("node", is_dir=True)
        state.add("node/child.txt", b"child", mtime=1700000410.0)
        triggered, method, _ = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        data = monitor.get_report_data()
        assert [item["path"] for item in data["removed_files"]] == ["node"]
        assert [item["path"] for item in data["added_files"]] == ["node/child.txt"]
        assert monitor._index.get_entry("node") is None
        assert monitor._index.get_entry("node/child.txt") is not None

    def test_file_monitor_webdav(self, webdav_server, data_dir):
        state = webdav_server
        config = {
            "check_file_enabled": True,
            "check_file_source": "webdav",
            "webdav_url": state.url,
            "webdav_username": state.username,
            "webdav_password": state.password,
            "check_file_path": "watched/model.bin",
            "check_file_detect_deletion": True,
            "check_file_recheck_delay": 0,
            "task_id": "dav-file",
        }
        monitor = FileMonitor(config)
        assert monitor.check() == (False, "初始化中", None)
        assert monitor.status == "running"

        state.add("model.bin", b"model")
        triggered, method, detail = monitor.check()
        assert triggered is True
        assert method == "目标文件检测"
        assert detail == "watched/model.bin"

        state.fail_status = 500
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "连接失败"
        assert monitor.status == "error"
        assert monitor._initial_exists is True

        state.fail_status = None
        triggered, method, _ = monitor.check()
        assert (triggered, method) == (False, "恢复中")
        assert monitor.status == "recovering"

        state.remove("model.bin")
        triggered, method, _ = monitor.check()
        assert triggered is True
        assert method == "文件删除检测"
        assert monitor.status == "running"


class TestBenchmarkScript:
    def test_benchmark_script_is_reproducible(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        script = os.path.join(root, "scripts", "bench_sources.py")
        result = subprocess.run(
            [
                sys.executable,
                script,
                "--files",
                "400",
                "--files-per-dir",
                "40",
                "--iterations",
                "2",
                "--json",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["files"] == 400
        assert payload["local"]["poll"]["optimized_ms"] > 0
        assert payload["local"]["poll"]["speedup"] >= 1
        assert payload["local"]["cold_first"]["optimized_ms"] > 0
        assert payload["local"]["restart"]["optimized_ms"] > 0
        assert "cold_start" not in payload["local"]
        assert payload["speedups"]["cold_first"] == payload["local"]["cold_first"]["speedup"]
        assert payload["min_target_metric_speedup"] == round(
            min(payload["speedups"].values()), 2
        )

    def test_benchmark_met_target_includes_cold_first(self, monkeypatch, capsys):
        import scripts.bench_sources as bench

        def metric(ms, speedup):
            return {
                "naive_ms": 100.0,
                "optimized_ms": ms,
                "speedup": speedup,
                "files_per_second": 1000.0,
            }

        def fake_run(files, files_per_dir, iterations):
            return {
                "files": 400,
                "dirs": 2,
                "iterations": 1,
                "local": {
                    "files": 400,
                    "dirs": 2,
                    "iterations": 1,
                    "naive_full_ms": 100.0,
                    "cold_first": metric(50.0, 2.0),
                    "restart": metric(1.0, 100.0),
                    "poll": metric(1.0, 100.0),
                    "discovery": metric(1.0, 100.0),
                    "scanned_count": 400,
                },
            }

        monkeypatch.setattr(bench, "run_local_benchmark", fake_run)
        assert bench.main(["--files", "400", "--skip-webdav", "--assert-speedup", "1.5", "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["met_target"] is True
        assert payload["min_target_metric_speedup"] == 2.0

        assert bench.main(["--files", "400", "--skip-webdav", "--assert-speedup", "3", "--json"]) == 2
        payload = json.loads(capsys.readouterr().out)
        assert payload["met_target"] is False
        assert payload["min_target_metric_speedup"] == 2.0


def test_file_info_size_str_does_not_mutate():
    info = FileInfo(path="a", name="a", size=2048, mtime=0, is_dir=False)
    assert info.size_str == "2.0 KB"
    assert info.size == 2048
    assert info.size_str == "2.0 KB"
