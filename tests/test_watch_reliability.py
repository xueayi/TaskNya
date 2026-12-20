# -*- coding: utf-8 -*-
"""
本地目录监控可靠性专项测试

覆盖 watchdog 路径别名、事件仅作提示、无事件目录签名扫描、删除最后一文件、
默认报告路径隔离与首轮扫描重复 stat 优化。
"""

import os
import shutil
import sys
import tempfile
import threading
import time

import pytest

import core.monitor.file_source as file_source_module
from core.monitor.directory_monitor import DirectoryMonitor
from core.monitor.file_source import LocalFileSource, _LocalWatchAccelerator


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "tasknya-data"
    monkeypatch.setenv("TASKNYA_DATA_DIR", str(path))
    return path


def make_monitor(path, **overrides):
    config = {
        "check_directory_enabled": True,
        "check_directory_path": str(path),
        "check_directory_recheck_delay": 0,
        "check_directory_detect_added": True,
        "check_directory_detect_removed": True,
        "check_directory_detect_modified": False,
    }
    config.update(overrides)
    return DirectoryMonitor(config)


def wait_for(predicate, timeout=5.0, interval=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class _ControllableWatchdog:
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


def test_watch_alias_path_maps_real_events(tmp_path):
    real_root = tmp_path / "real"
    real_root.mkdir()
    alias_root = tmp_path / "alias"
    alias_root.symlink_to(real_root, target_is_directory=True)

    accelerator = object.__new__(_LocalWatchAccelerator)
    accelerator.root = os.path.abspath(str(alias_root))
    accelerator._real_root = os.path.realpath(accelerator.root)

    assert accelerator._to_rel_dir(str(real_root / "a.txt"), False) == ""
    assert (
        accelerator._to_rel_dir(str(real_root / "sub" / "b.txt"), False) == "sub"
    )
    assert (
        accelerator._to_rel_dir(str(alias_root / "sub" / "c.txt"), False) == "sub"
    )
    assert accelerator._to_rel_dir(str(real_root), True) == ""
    assert accelerator._to_rel_dir(str(tmp_path / "other" / "x.txt"), False) is None
    outside = tmp_path / "outside"
    outside.mkdir()
    (real_root / "link").symlink_to(outside, target_is_directory=True)
    assert (
        accelerator._to_rel_dir(str(real_root / "link" / "inner.txt"), False)
        == "link"
    )


def test_watch_active_without_events_still_scans_directory_signatures(
    tmp_path, data_dir, monkeypatch
):
    _ControllableWatchdog.events = set()
    monkeypatch.setattr(
        file_source_module, "_LocalWatchAccelerator", _ControllableWatchdog
    )
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_monitor(target, task_id="watch-no-events")
    try:
        assert monitor.check() == (False, "初始化中", None)
        assert monitor._runtime_source.watch_active is True

        (target / "a.txt").write_text("a", encoding="utf-8")
        (target / "sub").mkdir()
        (target / "sub" / "b.txt").write_text("b", encoding="utf-8")
        (target / "sub" / "c.txt").write_text("c", encoding="utf-8")

        triggered, method, _ = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        added = {
            item["path"]
            for item in monitor.get_report_data()["added_files"]
        }
        assert added == {"a.txt", "sub/b.txt", "sub/c.txt"}
    finally:
        monitor.close()


def test_watch_hint_scans_when_directory_signature_is_stale(
    tmp_path, data_dir, monkeypatch
):
    _ControllableWatchdog.events = set()
    monkeypatch.setattr(
        file_source_module, "_LocalWatchAccelerator", _ControllableWatchdog
    )
    target = tmp_path / "watch"
    target.mkdir()
    (target / "existing.txt").write_text("old", encoding="utf-8")
    monitor = make_monitor(target, task_id="watch-stale-signature")
    try:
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
        (target / "network.txt").write_text("new", encoding="utf-8")
        _ControllableWatchdog.events.add("")

        triggered, _, _ = monitor.check()
        assert triggered is True
        assert monitor.get_report_data()["added_files"][0]["path"] == "network.txt"
    finally:
        monitor.close()


@pytest.mark.parametrize("detect_modified", [False, True])
def test_deleting_last_file_in_ordinary_directory_reports_removal(
    tmp_path, data_dir, detect_modified
):
    target = tmp_path / "watch"
    target.mkdir()
    only_file = target / "last.txt"
    only_file.write_text("last", encoding="utf-8")
    monitor = make_monitor(
        target,
        task_id="delete-last-file-%s" % detect_modified,
        check_directory_detect_modified=detect_modified,
        check_directory_watch=False,
    )
    try:
        monitor.check()
        assert set(monitor._index.all_entries()) == {"last.txt"}

        only_file.unlink()
        triggered, method, _ = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        assert monitor.last_error is None
        assert monitor.status == "running"
        assert monitor.get_report_data()["removed_files"][0]["path"] == "last.txt"
        assert monitor._index.all_entries() == {}
    finally:
        monitor.close()


def test_default_report_uses_data_dir_and_explicit_path_still_supported(
    tmp_path, data_dir
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_monitor(target, task_id="task-report-123")
    try:
        monitor.check()
        (target / "result.txt").write_text("done", encoding="utf-8")
        assert monitor.check()[0] is True

        report_file = data_dir / "reports" / "task-report-123.txt"
        assert report_file.exists()
        assert "result.txt" in report_file.read_text(encoding="utf-8")
        assert not (target / "tasknya_monitor_report.txt").exists()
        assert "tasknya_monitor_report.txt" not in monitor._index.all_entries()
        for _ in range(2):
            assert monitor.check()[0] is False
    finally:
        monitor.close()

    explicit = tmp_path / "explicit" / "custom.txt"
    custom = make_monitor(
        target,
        task_id="task-report-custom",
        check_directory_report_path=str(explicit),
    )
    try:
        custom.check()
        (target / "second.txt").write_text("ok", encoding="utf-8")
        assert custom.check()[0] is True
        assert explicit.exists()
        assert not (data_dir / "reports" / "task-report-custom.txt").exists()
    finally:
        custom.close()


@pytest.mark.parametrize("max_workers", [1, 2])
def test_full_scan_stats_each_entry_once(tmp_path, data_dir, monkeypatch, max_workers):
    root = tmp_path / "tree"
    (root / "sub1").mkdir(parents=True)
    (root / "sub2" / "nested").mkdir(parents=True)
    files = [
        root / "a.txt",
        root / "b.txt",
        root / "sub1" / "c.txt",
        root / "sub2" / "d.txt",
        root / "sub2" / "nested" / "e.txt",
    ]
    for path in files:
        path.write_text("x", encoding="utf-8")
    directories = [
        root,
        root / "sub1",
        root / "sub2",
        root / "sub2" / "nested",
    ]

    counts = {}
    lock = threading.Lock()
    real_stat = file_source_module.os.stat
    real_scandir = file_source_module.os.scandir

    def record(path):
        key = os.path.realpath(os.path.abspath(str(path)))
        with lock:
            counts[key] = counts.get(key, 0) + 1

    def counting_stat(path, *args, **kwargs):
        record(path)
        return real_stat(path, *args, **kwargs)

    class _CountingEntry:
        def __init__(self, entry):
            self._entry = entry

        @property
        def name(self):
            return self._entry.name

        @property
        def path(self):
            return self._entry.path

        def stat(self, *args, **kwargs):
            record(self._entry.path)
            return self._entry.stat(*args, **kwargs)

        def is_symlink(self):
            return self._entry.is_symlink()

        def is_dir(self, *args, **kwargs):
            return self._entry.is_dir(*args, **kwargs)

    class _Wrapper:
        def __init__(self, iterator):
            self._iterator = iterator

        def __enter__(self):
            self._inner = self._iterator.__enter__()
            return self

        def __exit__(self, *exc):
            return self._iterator.__exit__(*exc)

        def __iter__(self):
            for entry in self._inner:
                yield _CountingEntry(entry)

    def counting_scandir(path):
        iterator = real_scandir(path)
        if os.path.realpath(os.path.abspath(str(path))).startswith(
            os.path.realpath(str(root))
        ):
            return _Wrapper(iterator)
        return iterator

    monkeypatch.setattr(file_source_module.os, "stat", counting_stat)
    monkeypatch.setattr(file_source_module.os, "scandir", counting_scandir)

    source = LocalFileSource(
        str(root), watch=False, max_workers=max_workers, batch_size=2
    )
    try:
        result = source._scan_full()
        assert result.complete is True
        assert len(result.entries) == len(files)
        for path in files + directories:
            key = os.path.realpath(os.path.abspath(str(path)))
            assert counts.get(key) == 1, (path, counts.get(key))
    finally:
        source.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="仅验证本机 macOS watchdog")
def test_real_watchdog_alias_and_disabled_fallback(tmp_path, data_dir):
    pytest.importorskip("watchdog")
    created_root = tempfile.mkdtemp(prefix="tasknya-watch-")
    real_root = os.path.realpath(created_root)
    alias_root = created_root
    if alias_root == real_root and real_root.startswith("/private/var/"):
        candidate = "/var/" + real_root[len("/private/var/") :]
        if os.path.isdir(candidate):
            alias_root = candidate
    if alias_root == real_root:
        link = tmp_path / "watch-alias"
        link.symlink_to(real_root, target_is_directory=True)
        alias_root = str(link)
    assert alias_root != real_root
    try:
        source = LocalFileSource(alias_root, watch=True, max_workers=1)
        try:
            assert source.watch_active is True
            time.sleep(0.3)
            for index in range(3):
                with open(
                    os.path.join(alias_root, "event_%d.txt" % index),
                    "w",
                    encoding="utf-8",
                ) as handle:
                    handle.write("v%d" % index)
            seen = set()

            def got_event():
                nonlocal seen
                seen.update(source.consume_watch_dirs())
                return "" in seen

            assert wait_for(got_event, timeout=5.0) is True
        finally:
            source.close()

        monitor = make_monitor(
            alias_root,
            task_id="watch-alias-enabled",
            check_directory_watch=True,
        )
        try:
            assert monitor.check() == (False, "初始化中", None)
            assert monitor._runtime_source.watch_active is True
            for index in range(3):
                with open(
                    os.path.join(alias_root, "enabled_%d.txt" % index),
                    "w",
                    encoding="utf-8",
                ) as handle:
                    handle.write("new%d" % index)

            def enabled_detected():
                triggered, method, _ = monitor.check()
                return triggered and method == "目录变化检测"

            assert wait_for(enabled_detected, timeout=5.0, interval=0.1) is True
            added = {
                item["path"]
                for item in monitor.get_report_data()["added_files"]
            }
            assert {"enabled_0.txt", "enabled_1.txt", "enabled_2.txt"} <= added

            assert monitor._runtime_source._watcher is not None
            monitor._runtime_source._watcher.stop()
            assert monitor._runtime_source.watch_active is False
            for index in range(2):
                with open(
                    os.path.join(alias_root, "disabled_%d.txt" % index),
                    "w",
                    encoding="utf-8",
                ) as handle:
                    handle.write("off%d" % index)

            def disabled_detected():
                triggered, method, _ = monitor.check()
                return triggered and method == "目录变化检测"

            assert wait_for(disabled_detected, timeout=5.0, interval=0.1) is True
            added = {
                item["path"]
                for item in monitor.get_report_data()["added_files"]
            }
            assert {"disabled_0.txt", "disabled_1.txt"} <= added
        finally:
            monitor.close()
    finally:
        shutil.rmtree(real_root, ignore_errors=True)
