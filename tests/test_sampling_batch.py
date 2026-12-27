# -*- coding: utf-8 -*-
"""稳定性采样、任务内合并与独立唤醒调度专项测试。"""

import os
import time
from datetime import datetime
from email.utils import formatdate
from types import SimpleNamespace
from urllib.parse import quote, unquote, urlparse

import pytest

import core.monitor.directory_monitor as directory_monitor_module
import core.monitor.file_monitor as file_monitor_module
from core.monitor.directory_merge import DirectoryMergeBuffer
from core.monitor.directory_monitor import DirectoryMonitor
from core.monitor.file_monitor import FileMonitor
from core.monitor.file_source import (
    ScanResult,
    SourceEntry,
    SourceError,
    StatInfo,
    parent_of,
)
from core.task_engine import ConditionEngine
from core.task_runner import TaskRunner


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "tasknya-data"
    monkeypatch.setenv("TASKNYA_DATA_DIR", str(path))
    return path


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(time, "time", fake)
    return fake


def make_dir_monitor(path, **overrides):
    config = {
        "check_directory_enabled": True,
        "check_directory_path": str(path),
        "check_directory_watch": False,
        "check_directory_recheck_delay": 0,
        "check_directory_detect_added": True,
        "check_directory_detect_removed": True,
        "check_directory_detect_modified": True,
        "check_directory_merge_enabled": False,
    }
    config.update(overrides)
    return DirectoryMonitor(config)


# ----------------------------------------------------------------------
# 采样间隔与单文件稳定窗口
# ----------------------------------------------------------------------
def test_sample_interval_defaults_and_window_clamp(tmp_path, data_dir):
    target = tmp_path / "watch"
    target.mkdir()

    default_dir = make_dir_monitor(target, check_directory_recheck_delay=60)
    try:
        assert default_dir.sample_interval == 30.0
        assert default_dir.effective_sample_interval == 30.0
    finally:
        default_dir.close()

    longer = make_dir_monitor(
        target,
        check_directory_recheck_delay=12,
        check_directory_sample_interval=30,
    )
    try:
        assert longer.effective_sample_interval == 12.0
    finally:
        longer.close()

    zero_window = make_dir_monitor(
        target,
        check_directory_recheck_delay=0,
        check_directory_sample_interval=30,
    )
    try:
        assert zero_window.effective_sample_interval == 0.0
    finally:
        zero_window.close()

    default_file = FileMonitor(
        {"check_file_enabled": True, "check_file_path": str(tmp_path / "a")}
    )
    try:
        assert default_file.sample_interval == 30.0
        assert (
            FileMonitor(
                {
                    "check_file_enabled": True,
                    "check_file_path": str(tmp_path / "a"),
                    "check_file_recheck_delay": 10,
                    "check_file_sample_interval": 30,
                }
            ).effective_sample_interval
            == 10.0
        )
    finally:
        default_file.close()


def test_file_monitor_etag_change_resets_window_and_sampling_schedule(
    tmp_path, data_dir, clock, monkeypatch
):
    state = {"current": StatInfo(exists=False)}

    def fake_stat(path):
        return state["current"]

    monkeypatch.setattr(file_monitor_module, "stat_local_path", fake_stat)
    monitor = FileMonitor(
        {
            "check_file_enabled": True,
            "check_file_path": str(tmp_path / "model.bin"),
            "check_file_detect_deletion": True,
            "check_file_recheck_delay": 60,
            "check_file_sample_interval": 30,
            "task_id": "file-etag",
        }
    )
    try:
        assert monitor.check() == (False, "初始化中", None)
        clock.advance(1)
        state["current"] = StatInfo(
            exists=True, size=10, mtime=5.0, mtime_ns=5_000_000_000, etag='"e1"'
        )
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "等待二次确认"
        assert monitor.pending_count == 1
        assert monitor.next_due_time() == pytest.approx(clock.now + 30)

        clock.advance(30)
        state["current"] = StatInfo(
            exists=True, size=10, mtime=5.0, mtime_ns=5_000_000_000, etag='"e2"'
        )
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(clock.now + 30)
        assert monitor.next_due_time() > clock.now

        clock.advance(30)
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(clock.now + 30)

        clock.advance(30)
        triggered, method, detail = monitor.sample()
        assert (triggered, method, detail) == (
            True,
            "目标文件检测",
            str(tmp_path / "model.bin"),
        )
        assert monitor.pending_count == 0
        assert monitor.next_due_time() is None
    finally:
        monitor.close()


def test_file_monitor_disappear_cancel_and_error_recovery_is_silent(
    tmp_path, data_dir, clock, monkeypatch
):
    state = {"current": StatInfo(exists=False), "error": None}

    def fake_stat(path):
        if state["error"] is not None:
            raise SourceError(state["error"])
        return state["current"]

    monkeypatch.setattr(file_monitor_module, "stat_local_path", fake_stat)
    monitor = FileMonitor(
        {
            "check_file_enabled": True,
            "check_file_path": str(tmp_path / "result.bin"),
            "check_file_detect_deletion": True,
            "check_file_recheck_delay": 60,
            "check_file_sample_interval": 30,
            "task_id": "file-recover",
        }
    )
    try:
        monitor.check()
        clock.advance(1)
        state["current"] = StatInfo(exists=True, size=1, mtime=1.0, mtime_ns=1)
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1

        clock.advance(10)
        state["current"] = StatInfo(exists=False)
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 0
        assert monitor._initial_exists is False
        assert monitor.status == "running"
        assert monitor.next_due_time() is None

        clock.advance(10)
        state["current"] = StatInfo(exists=True, size=1, mtime=1.0, mtime_ns=1)
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        clock.advance(60)
        assert monitor.sample()[0] is True
        assert monitor._initial_exists is True

        clock.advance(10)
        state["current"] = StatInfo(exists=False)
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 1
        clock.advance(10)
        state["error"] = "permission denied"
        triggered, method, _ = monitor.sample()
        assert triggered is False
        assert method == "扫描失败"
        assert monitor.status == "error"
        assert monitor._initial_exists is True
        assert monitor.pending_count == 0

        state["error"] = None
        clock.advance(10)
        assert monitor.check() == (False, "恢复中", None)
        assert monitor.status == "recovering"
        assert monitor._initial_exists is False
        assert monitor.check() == (False, "未完成", None)
        assert monitor.status == "running"
    finally:
        monitor.close()


# ----------------------------------------------------------------------
# 目录定向采样
# ----------------------------------------------------------------------
def test_directory_sampling_only_checks_pending_paths(
    tmp_path, data_dir, clock, monkeypatch
):
    target = tmp_path / "watch"
    target.mkdir()
    for index in range(4):
        (target / ("base_%d.txt" % index)).write_text("base", encoding="utf-8")
    monitor = make_dir_monitor(
        target,
        task_id="dir-targeted",
        check_directory_recheck_delay=60,
        check_directory_sample_interval=30,
    )
    try:
        assert monitor.check() == (False, "初始化中", None)
        (target / "pending.txt").write_text("p", encoding="utf-8")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1

        (target / "unrelated.txt").write_text("u", encoding="utf-8")

        def forbidden_scan(*args, **kwargs):
            raise AssertionError("采样不应触发全树扫描")

        monkeypatch.setattr(monitor._runtime_source, "scan", forbidden_scan)
        clock.advance(30)
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 1
        assert "unrelated.txt" not in monitor._index.all_entries()

        clock.advance(30)
        triggered, method, report = monitor.sample()
        assert triggered is True
        assert method == "目录变化检测"
        data = monitor.get_report_data()
        assert [item["path"] for item in data["added_files"]] == ["pending.txt"]
        assert "pending.txt" in report
        assert "unrelated.txt" not in report
    finally:
        monitor.close()


def test_directory_window_resets_on_metadata_change_and_disappear_cancels(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="dir-reset",
        check_directory_recheck_delay=60,
        check_directory_sample_interval=30,
    )
    try:
        assert monitor.check() == (False, "初始化中", None)
        clock.advance(1)
        growing = target / "growing.bin"
        growing.write_bytes(b"1")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        assert monitor.next_due_time() == pytest.approx(clock.now + 30)

        clock.advance(30)
        with open(growing, "ab") as handle:
            handle.write(b"333")
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 1
        assert monitor.next_due_time() == pytest.approx(clock.now + 30)

        clock.advance(30)
        assert monitor.sample()[0] is False
        clock.advance(30)
        triggered, _, _ = monitor.sample()
        assert triggered is True
        data = monitor.get_report_data()
        assert data["added_files"][0]["path"] == "growing.bin"
        assert data["added_files"][0]["size"] == 4

        clock.advance(10)
        transient = target / "transient.txt"
        transient.write_text("x", encoding="utf-8")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1
        clock.advance(10)
        transient.unlink()
        clock.advance(1)
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 0
        assert monitor.status == "running"
        assert monitor.next_due_time() is None
    finally:
        monitor.close()


def test_directory_mtime_change_with_same_size_resets_window(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="dir-mtime-reset",
        check_directory_recheck_delay=2,
        check_directory_sample_interval=1,
    )
    try:
        assert monitor.check() == (False, "初始化中", None)
        clock.advance(1)  # 1001
        growing = target / "same-size.bin"
        growing.write_bytes(b"abc")
        assert monitor.check()[0] is False
        assert monitor.next_due_time() == pytest.approx(1002.0)

        clock.advance(1)  # 1002
        os.utime(
            growing,
            ns=(1_600_000_000_100_000_000, 1_600_000_000_100_000_000),
        )
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1003.0)

        clock.advance(1)  # 1003 原窗口已到，但新窗口未满
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1004.0)

        clock.advance(1)  # 1004 新窗口稳定
        triggered, _, _ = monitor.sample()
        assert triggered is True
        assert monitor.get_report_data()["added_files"][0]["size"] == 3
    finally:
        monitor.close()


# ----------------------------------------------------------------------
# WebDAV 定向采样与请求合并
# ----------------------------------------------------------------------
class _FakeResponse:
    def __init__(self, status_code, content=b""):
        self.status_code = status_code
        self.content = content
        self.text = content.decode("utf-8", errors="replace")


class _FakeDav:
    def __init__(self, root_name="root"):
        self.url = "http://fake-dav.local/dav"
        self.root_name = root_name.strip("/")
        self.base_path = "/dav/%s" % self.root_name
        self.tree = {
            "": {
                "is_dir": True,
                "size": 0,
                "mtime": 1700000000.0,
                "etag": '"root"',
            }
        }
        self.requests = []
        self.fail_status = None
        self.partial_rels = set()

    def add(self, rel, content=b"", is_dir=False, mtime=None):
        rel = rel.strip("/")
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
        if is_dir:
            self.tree[rel] = {
                "is_dir": True,
                "size": 0,
                "mtime": mtime or (1700000100.0 + len(self.tree)),
                "etag": '"%s"' % rel,
            }
        else:
            self.tree[rel] = {
                "is_dir": False,
                "size": len(content),
                "mtime": mtime or (1700000200.0 + len(self.tree)),
                "etag": '"%s-%d"' % (rel, len(self.tree)),
            }

    def set_etag(self, rel, etag):
        self.tree[rel.strip("/")]["etag"] = etag

    def remove(self, rel):
        rel = rel.strip("/")
        for path in list(self.tree):
            if path == rel or path.startswith(rel + "/"):
                if path:
                    del self.tree[path]

    def _rel_from_url(self, url):
        path = unquote(urlparse(url).path).rstrip("/") or "/"
        base = self.base_path.rstrip("/")
        if path in (base, "/"):
            return ""
        if path.startswith(base + "/"):
            return path[len(base) + 1 :]
        return None

    def _href(self, rel):
        suffix = self.base_path + ("/" + rel if rel else "/")
        if rel and self.tree.get(rel, {}).get("is_dir"):
            suffix += "/"
        return quote(suffix, safe="/")

    def _multistatus(self, items, partial_rels=None):
        partial_rels = partial_rels or set()
        parts = [
            '<?xml version="1.0" encoding="utf-8"?>',
            '<D:multistatus xmlns:D="DAV:">',
        ]
        for rel, meta in items:
            if rel in partial_rels:
                parts.append(
                    "<D:response><D:href>%s</D:href><D:propstat><D:prop/>"
                    "<D:status>HTTP/1.1 507 Insufficient Storage</D:status>"
                    "</D:propstat></D:response>"
                    % self._href(rel)
                )
                continue
            props = [
                "<D:getlastmodified>%s</D:getlastmodified>"
                % formatdate(meta["mtime"], usegmt=True),
                "<D:getcontentlength>%s</D:getcontentlength>" % meta["size"],
                "<D:getetag>%s</D:getetag>" % meta["etag"],
            ]
            if meta["is_dir"]:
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

    def handle_request(self, method, url, data=None, headers=None):
        headers = headers or {}
        rel = self._rel_from_url(url)
        self.requests.append(
            {
                "method": method,
                "url": url,
                "rel": rel,
                "depth": headers.get("Depth"),
            }
        )
        if self.fail_status:
            return _FakeResponse(self.fail_status)
        if method == "REPORT":
            return _FakeResponse(501)
        if method != "PROPFIND":
            return _FakeResponse(405)
        if rel is None or rel not in self.tree:
            return _FakeResponse(404)
        depth = headers.get("Depth", "infinity")
        items = [(rel, self.tree[rel])]
        if depth != "0":
            for child_rel, child_meta in self.tree.items():
                if child_rel != rel and parent_of(child_rel) == rel:
                    items.append((child_rel, child_meta))
        partial_rels = set()
        if depth == "0":
            if rel in self.partial_rels:
                partial_rels.add(rel)
        else:
            partial_rels = {
                child_rel
                for child_rel, _meta in items
                if child_rel in self.partial_rels
            }
        return _FakeResponse(
            207,
            self._multistatus(items, partial_rels=partial_rels).encode("utf-8"),
        )


@pytest.fixture
def fake_dav(monkeypatch):
    import requests

    server = _FakeDav()

    def fake_request(
        session_self, method, url, data=None, headers=None, timeout=None, **kwargs
    ):
        return server.handle_request(method, url, data=data, headers=headers)

    monkeypatch.setattr(requests.Session, "request", fake_request)
    return server


def _dav_config(server, **overrides):
    config = {
        "check_directory_enabled": True,
        "check_directory_source": "webdav",
        "webdav_url": server.url,
        "check_directory_path": server.root_name,
        "check_directory_recheck_delay": 60,
        "check_directory_sample_interval": 30,
        "check_directory_detect_added": True,
        "check_directory_detect_removed": True,
        "check_directory_detect_modified": True,
        "check_directory_merge_enabled": False,
    }
    config.update(overrides)
    return config


def test_webdav_sampling_groups_parents_and_uses_expected_depth(
    fake_dav, data_dir, clock
):
    fake_dav.add("sub/a.txt", b"a")
    fake_dav.add("sub/b.txt", b"b")
    fake_dav.add("sub/c.txt", b"c")
    fake_dav.add("other/d.txt", b"d")
    monitor = DirectoryMonitor(
        _dav_config(fake_dav, task_id="dav-sample-depth")
    )
    try:
        assert monitor.check() == (False, "初始化中", None)
        fake_dav.add("sub/x1.txt", b"1")
        fake_dav.add("sub/x2.txt", b"2")
        fake_dav.add("sub/x3.txt", b"3")
        fake_dav.add("other/y1.txt", b"y")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 4

        fake_dav.requests.clear()
        clock.advance(30)
        assert monitor.sample()[0] is False
        propfinds = [req for req in fake_dav.requests if req["method"] == "PROPFIND"]
        assert len(propfinds) == 2
        by_depth = {req["depth"]: req for req in propfinds}
        assert set(by_depth) == {"0", "1"}
        assert by_depth["1"]["rel"] == "sub"
        assert by_depth["0"]["rel"] == "other/y1.txt"

        clock.advance(30)
        triggered, _, _ = monitor.sample()
        assert triggered is True
        paths = {
            item["path"] for item in monitor.get_report_data()["added_files"]
        }
        assert paths == {
            "sub/x1.txt",
            "sub/x2.txt",
            "sub/x3.txt",
            "other/y1.txt",
        }
    finally:
        monitor.close()


def test_webdav_sampling_single_file_depth0_and_same_parent_depth1(
    fake_dav, data_dir, clock
):
    fake_dav.add("p/a.txt", b"a")
    fake_dav.add("p/b.txt", b"b")
    monitor = DirectoryMonitor(_dav_config(fake_dav, task_id="dav-same-parent"))
    try:
        monitor.check()
        fake_dav.add("p/c.txt", b"c")
        fake_dav.add("p/d.txt", b"d")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 2

        fake_dav.requests.clear()
        clock.advance(30)
        assert monitor.sample()[0] is False
        propfinds = [req for req in fake_dav.requests if req["method"] == "PROPFIND"]
        assert len(propfinds) == 1
        assert propfinds[0]["depth"] == "1"
        assert propfinds[0]["rel"] == "p"
    finally:
        monitor.close()

    single = DirectoryMonitor(
        _dav_config(fake_dav, task_id="dav-single-file")
    )
    try:
        single.check()
        fake_dav.add("only/new.txt", b"n")
        assert single.check()[0] is False
        fake_dav.requests.clear()
        clock.advance(30)
        assert single.sample()[0] is False
        propfinds = [
            req for req in fake_dav.requests if req["method"] == "PROPFIND"
        ]
        assert len(propfinds) == 1
        assert propfinds[0]["depth"] == "0"
        assert propfinds[0]["rel"] == "only/new.txt"
    finally:
        single.close()


def test_webdav_etag_change_resets_only_that_item_window(
    fake_dav, data_dir, clock
):
    fake_dav.add("sub/a.txt", b"a", mtime=1700000300.0)
    fake_dav.add("sub/b.txt", b"b", mtime=1700000310.0)
    monitor = DirectoryMonitor(
        _dav_config(
            fake_dav,
            task_id="dav-etag-reset",
            check_directory_recheck_delay=60,
            check_directory_sample_interval=30,
        )
    )
    try:
        monitor.check()
        fake_dav.add("sub/new_a.txt", b"aa", mtime=1700000400.0)
        fake_dav.add("sub/new_b.txt", b"bb", mtime=1700000410.0)
        assert monitor.check()[0] is False
        assert monitor.pending_count == 2

        clock.advance(30)
        assert monitor.sample()[0] is False
        fake_dav.set_etag("sub/new_a.txt", '"changed-only-etag"')
        clock.advance(30)
        triggered, _, _ = monitor.sample()
        assert triggered is True
        data = monitor.get_report_data()
        assert [item["path"] for item in data["added_files"]] == ["sub/new_b.txt"]
        assert monitor.pending_count == 1
        assert monitor.status == "rechecking"

        clock.advance(30)
        assert monitor.sample()[0] is False
        clock.advance(30)
        triggered, _, _ = monitor.sample()
        assert triggered is True
        data = monitor.get_report_data()
        assert [item["path"] for item in data["added_files"]] == ["sub/new_a.txt"]
    finally:
        monitor.close()


def test_webdav_sampling_error_is_not_deletion_and_recovers_silently(
    fake_dav, data_dir, clock
):
    fake_dav.add("a.txt", b"a")
    monitor = DirectoryMonitor(
        _dav_config(
            fake_dav,
            task_id="dav-sample-error",
            check_directory_recheck_delay=60,
            check_directory_sample_interval=30,
        )
    )
    try:
        monitor.check()
        fake_dav.add("b.txt", b"b")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1

        fake_dav.fail_status = 503
        triggered, method, _ = monitor.sample()
        assert triggered is False
        assert method == "连接失败"
        assert monitor.status == "error"
        assert monitor.pending_count == 0
        assert set(monitor._index.all_entries()) == {"a.txt"}
        assert monitor.get_report_data() is None

        fake_dav.fail_status = None
        assert monitor.check() == (False, "恢复中", None)
        assert monitor.status == "recovering"
        assert set(monitor._index.all_entries()) == {"a.txt", "b.txt"}
        assert monitor.check() == (False, "未完成", None)
        assert monitor.status == "running"
    finally:
        monitor.close()


def test_webdav_partial_sampling_response_is_error_not_deletion(
    fake_dav, data_dir, clock
):
    fake_dav.add("p/a.txt", b"a")
    fake_dav.add("p/b.txt", b"b")
    monitor = DirectoryMonitor(
        _dav_config(fake_dav, task_id="dav-partial-error")
    )
    try:
        assert monitor.check() == (False, "初始化中", None)
        fake_dav.add("p/c.txt", b"c")
        fake_dav.add("p/d.txt", b"d")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 2

        fake_dav.partial_rels.add("p/c.txt")
        clock.advance(30)
        triggered, method, _ = monitor.sample()
        assert triggered is False
        assert method == "连接失败"
        assert monitor.status == "error"
        assert monitor.pending_count == 0
        assert set(monitor._index.all_entries()) == {"p/a.txt", "p/b.txt"}
        assert monitor.get_report_data() is None

        fake_dav.partial_rels.clear()
        assert monitor.check() == (False, "恢复中", None)
        assert monitor.status == "recovering"
        assert set(monitor._index.all_entries()) == {
            "p/a.txt",
            "p/b.txt",
            "p/c.txt",
            "p/d.txt",
        }
        assert monitor.check() == (False, "未完成", None)
        assert monitor.status == "running"
    finally:
        monitor.close()


# ----------------------------------------------------------------------
# 合并缓冲与目录合并行为
# ----------------------------------------------------------------------
def test_merge_buffer_clock_rules_without_events():
    buffer = DirectoryMergeBuffer(quiet=10, max_wait=30, min_interval=50)
    assert buffer.ready_at(has_pending=False) is None
    buffer.add(("added", "a"), "a", ("sig",), None, 100.0)
    assert buffer.ready_at(has_pending=False) == 110.0
    assert buffer.ready_at(has_pending=True) == 130.0
    buffer.add(("added", "b"), "b", ("sig",), None, 105.0)
    assert buffer.ready_at(has_pending=False) == 115.0
    assert buffer.ready_at(has_pending=True) == 130.0
    buffer.mark_flushed(200.0)
    buffer.clear()
    buffer.add(("added", "c"), "c", ("sig",), None, 205.0)
    assert buffer.ready_at(has_pending=False) == 250.0
    buffer.mark_flushed(250.0)
    assert buffer.ready_at(has_pending=False) == 300.0


def test_merge_buffer_bulk_add_discard_is_linear_and_bounds_stay_exact():
    buffer = DirectoryMergeBuffer(quiet=10, max_wait=30, min_interval=50)
    count = 20000
    started = time.perf_counter()
    for index in range(count):
        buffer.add(
            ("added", "file_%d.txt" % index),
            None,
            ("sig",),
            None,
            1000.0 + index,
        )
    assert buffer.first_stable_at == 1000.0
    assert buffer.last_stable_at == 1000.0 + count - 1
    buffer.discard(("added", "file_0.txt"))
    buffer.discard(("added", "file_%d.txt" % (count - 1)))
    assert buffer.first_stable_at == 1001.0
    assert buffer.last_stable_at == 1000.0 + count - 2
    for index in range(count):
        buffer.discard(("added", "file_%d.txt" % index))
    elapsed = time.perf_counter() - started
    assert len(buffer) == 0
    assert buffer.first_stable_at is None
    assert buffer.last_stable_at is None
    assert buffer.ready_at(has_pending=False) is None
    assert elapsed < 2.0, "批量加入/删除耗时不应随规模平方增长"


def test_directory_merge_quiet_from_last_stable_and_max_wait(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="merge-quiet",
        check_directory_recheck_delay=10,
        check_directory_sample_interval=5,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=20,
        check_directory_merge_max_wait=30,
        check_directory_merge_min_interval=0,
    )
    try:
        assert monitor.check() == (False, "初始化中", None)
        clock.advance(1)
        (target / "a.txt").write_text("a", encoding="utf-8")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 1

        clock.advance(10)
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 1
        assert monitor.status == "rechecking"
        assert monitor.next_due_time() == pytest.approx(clock.now + 20)

        clock.advance(4)
        (target / "b.txt").write_text("b", encoding="utf-8")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 2

        clock.advance(10)
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1000.0 + 11 + 30)

        clock.advance(15)
        assert monitor.sample()[0] is False
        clock.advance(1)
        triggered, method, report = monitor.sample()
        assert triggered is True
        assert method == "目录变化检测"
        data = monitor.get_report_data()
        assert data["total_changes"] == 2
        assert data["added_count"] == 2
        assert {item["path"] for item in data["added_files"]} == {"a.txt", "b.txt"}
        assert "a.txt" in report and "b.txt" in report
        assert monitor.pending_count == 0
    finally:
        monitor.close()


def test_regular_poll_during_merge_wait_does_not_reset_quiet(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="merge-poll-stable",
        check_directory_recheck_delay=2,
        check_directory_sample_interval=1,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=50,
        check_directory_merge_min_interval=0,
    )
    try:
        monitor.check()
        clock.advance(1)  # 1001
        (target / "a.txt").write_text("a", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(2)  # 1003 a 稳定进入合并
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1013.0)

        clock.advance(2)  # 1005 常规轮询看到同一稳定项，不应重置 quiet
        triggered, method, _ = monitor.check()
        assert triggered is False
        assert method == "等待合并"
        assert monitor.next_due_time() == pytest.approx(1013.0)

        clock.advance(8)  # 1013 quiet 到期
        triggered, _, _ = monitor.sample()
        assert triggered is True
        assert [item["path"] for item in monitor.get_report_data()["added_files"]] == [
            "a.txt"
        ]
    finally:
        monitor.close()


def test_directory_merge_waits_for_unstable_items_and_sends_only_stable_at_cap(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="merge-cap",
        check_directory_recheck_delay=5,
        check_directory_sample_interval=1,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=25,
        check_directory_merge_min_interval=0,
    )
    try:
        monitor.check()

        clock.advance(1)  # 1001
        (target / "a.txt").write_text("a", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(5)  # 1006 a 稳定
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1016.0)

        clock.advance(4)  # 1010
        (target / "b.txt").write_text("b", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(5)  # 1015 b 稳定
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1025.0)

        clock.advance(5)  # 1020
        (target / "c.txt").write_text("c", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(5)  # 1025 c 稳定
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1031.0)

        clock.advance(5)  # 1030 新文件 d 尚未稳定
        (target / "d.txt").write_text("d", encoding="utf-8")
        assert monitor.check()[0] is False
        assert monitor.pending_count == 4

        clock.advance(1)  # 1031，达到 a 启动的 max_wait，d 尚差 4 秒
        triggered, _, _ = monitor.sample()
        assert triggered is True
        data = monitor.get_report_data()
        assert {item["path"] for item in data["added_files"]} == {
            "a.txt",
            "b.txt",
            "c.txt",
        }
        assert "d.txt" not in {
            item["path"] for item in data["all_changes"]
        }
        assert monitor.pending_count == 1
        assert monitor.status == "rechecking"

        clock.advance(4)  # 1035: d 稳定
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 1
        assert monitor.next_due_time() == pytest.approx(1045.0)

        clock.advance(9)  # 1044 尚未到期
        assert monitor.sample()[0] is False
        clock.advance(1)  # 1045 quiet
        triggered, _, _ = monitor.sample()
        assert triggered is True
        data = monitor.get_report_data()
        assert [item["path"] for item in data["added_files"]] == ["d.txt"]
    finally:
        monitor.close()


def test_directory_merge_waits_for_pending_even_after_quiet(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="merge-wait-pending",
        check_directory_recheck_delay=5,
        check_directory_sample_interval=2,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=50,
        check_directory_merge_min_interval=0,
    )
    try:
        monitor.check()
        clock.advance(1)  # 1001
        (target / "a.txt").write_text("a", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(5)  # 1006 a 稳定
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1006.0 + 10)

        clock.advance(7)  # 1013 添加尚未稳定的 b
        (target / "b.txt").write_text("b", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(3)  # 1016 quiet 已过，但 b 仍待确认
        assert monitor.sample()[0] is False
        clock.advance(1)  # 1017
        assert monitor.sample()[0] is False
        clock.advance(1)  # 1018 b 稳定
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1018.0 + 10)
        clock.advance(9)  # 1027 未到 quiet
        assert monitor.sample()[0] is False
        clock.advance(1)  # 1028
        triggered, _, _ = monitor.sample()
        assert triggered is True
        data = monitor.get_report_data()
        assert {item["path"] for item in data["added_files"]} == {"a.txt", "b.txt"}
    finally:
        monitor.close()


def test_directory_merge_min_interval_independent_wakeup_and_task_isolation(
    tmp_path, data_dir, clock
):
    target_one = tmp_path / "watch-one"
    target_one.mkdir()
    target_two = tmp_path / "watch-two"
    target_two.mkdir()
    common = dict(
        check_directory_recheck_delay=2,
        check_directory_sample_interval=1,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=5,
        check_directory_merge_max_wait=10,
        check_directory_merge_min_interval=30,
    )
    first = make_dir_monitor(target_one, task_id="merge-min-one", **common)
    second = make_dir_monitor(target_two, task_id="merge-min-two", **common)
    try:
        first.check()
        second.check()
        clock.advance(1)  # 1001
        (target_one / "a.txt").write_text("a", encoding="utf-8")
        assert first.check()[0] is False
        clock.advance(2)  # 1003 a 稳定
        assert first.sample()[0] is False
        clock.advance(5)  # 1008 quiet 到期，首次推送
        triggered, _, _ = first.sample()
        assert triggered is True
        assert first.next_due_time() is None

        clock.advance(1)  # 1009
        (target_one / "b.txt").write_text("b", encoding="utf-8")
        assert first.check()[0] is False
        clock.advance(2)  # 1011 b 稳定
        assert first.sample()[0] is False
        # quiet 1016、max_wait 1021 都被 min_interval 1008+30=1038 压住
        assert first.next_due_time() == pytest.approx(1038.0)

        # 第二个任务隔离开关：同一时刻可自行按 quiet 推送
        (target_two / "x.txt").write_text("x", encoding="utf-8")
        assert second.check()[0] is False
        clock.advance(2)  # 1013 x 稳定
        assert second.sample()[0] is False
        clock.advance(5)  # 1018 quiet 到期
        triggered, _, _ = second.sample()
        assert triggered is True
        data = second.get_report_data()
        assert [item["path"] for item in data["added_files"]] == ["x.txt"]
        assert first.pending_count == 1

        clock.advance(19)  # 1037 仍未到 min_interval
        assert first.sample()[0] is False
        assert first.pending_count == 1
        clock.advance(1)  # 1038 无其他事件也按时唤醒
        triggered, _, _ = first.sample()
        assert triggered is True
        data = first.get_report_data()
        assert [item["path"] for item in data["added_files"]] == ["b.txt"]
        assert first.pending_count == 0

        # 去重：推送后常规轮询与采样不再重复触发
        clock.advance(5)
        assert first.check()[0] is False
        assert first.sample()[0] is False
    finally:
        first.close()
        second.close()


def test_directory_merge_drops_deleted_and_changed_again_added_files(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="merge-revalidate",
        check_directory_recheck_delay=2,
        check_directory_sample_interval=1,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=20,
        check_directory_merge_min_interval=0,
    )
    try:
        monitor.check()
        clock.advance(1)  # 1001
        deleted = target / "deleted.txt"
        deleted.write_text("a", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(2)  # 1003 稳定进入合并
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 1

        clock.advance(1)  # 1004 等待期间删除
        deleted.unlink()
        clock.advance(1)  # 1005
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 0
        assert monitor.next_due_time() is None

        clock.advance(1)  # 1006
        changed = target / "changed.txt"
        changed.write_text("v1", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(2)  # 1008 稳定进入合并
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 1

        clock.advance(1)  # 1009 等待期间再次变化
        changed.write_text("v1-longer", encoding="utf-8")
        clock.advance(1)  # 1010
        assert monitor.sample()[0] is False
        assert monitor.pending_count == 1
        assert monitor.next_due_time() == pytest.approx(1011.0)

        clock.advance(1)  # 1011 新窗口未满
        assert monitor.sample()[0] is False
        clock.advance(1)  # 1012 新窗口稳定
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(1022.0)

        clock.advance(10)  # 1022 推送
        triggered, _, report = monitor.sample()
        assert triggered is True
        data = monitor.get_report_data()
        assert data["total_changes"] == 1
        assert data["added_count"] == 1
        assert [item["path"] for item in data["added_files"]] == ["changed.txt"]
        assert data["added_files"][0]["size"] == len("v1-longer")
        assert "deleted.txt" not in report
        assert "v1" not in report
    finally:
        monitor.close()


def test_merge_report_keeps_full_details_counts_and_display_fields(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="merge-report-raw",
        check_directory_recheck_delay=0,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=0,
        check_directory_merge_max_wait=100,
        check_directory_merge_min_interval=0,
        check_directory_group_by_folder=True,
        check_directory_fold_volumes=True,
        check_directory_fold_min=4,
    )
    try:
        monitor.check()
        paths = [
            ("season1/ep01.mkv", b"1" * 10),
            ("season1/ep02.mkv", b"2" * 20),
            ("season1/ep03.mkv", b"3" * 30),
            ("season1/extra/note.txt", b"4" * 40),
            ("season2/ep01.mkv", b"5" * 50),
        ]
        for rel, content in paths:
            file_path = target / rel
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(content)
        triggered, method, report = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        data = monitor.get_report_data()
        assert data["group_by_folder"] is True
        assert data["fold_volumes"] is True
        assert data["fold_min"] == 4
        assert data["total_changes"] == 5
        assert data["added_count"] == 5
        assert len(data["added_files"]) == 5
        assert len(data["all_changes"]) == 5
        assert {item["path"] for item in data["added_files"]} == {
            rel for rel, _ in paths
        }
        for rel, _ in paths:
            assert rel in report
    finally:
        monitor.close()

    default_target = tmp_path / "watch-default"
    default_target.mkdir()
    default_monitor = make_dir_monitor(
        default_target,
        task_id="report-display-default",
        check_directory_recheck_delay=0,
    )
    try:
        default_monitor.check()
        (default_target / "a.txt").write_text("a", encoding="utf-8")
        assert default_monitor.check()[0] is True
        data = default_monitor.get_report_data()
        assert data["group_by_folder"] is False
        assert data["fold_volumes"] is False
        assert data["fold_min"] == 3
    finally:
        default_monitor.close()


def test_delta_scan_keeps_uninvolved_pending_and_merge_state(
    tmp_path, data_dir, clock
):
    pending_target = tmp_path / "watch-pending"
    pending_target.mkdir()
    pending_monitor = make_dir_monitor(
        pending_target,
        task_id="delta-scope-pending",
        check_directory_recheck_delay=60,
        check_directory_sample_interval=30,
    )
    merge_target = tmp_path / "watch-merge"
    merge_target.mkdir()
    merge_monitor = make_dir_monitor(
        merge_target,
        task_id="delta-scope-merge",
        check_directory_recheck_delay=0,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=100,
        check_directory_merge_min_interval=0,
    )
    try:
        pending_monitor.check()
        (pending_target / "pending.txt").write_text("p", encoding="utf-8")
        assert pending_monitor.check()[0] is False
        assert ("added", "pending.txt") in pending_monitor._pending

        unrelated = SourceEntry(
            "nested/unrelated.txt", 3, clock.now, None, False, None, "nested"
        )
        result = ScanResult(
            entries={"nested/unrelated.txt": unrelated},
            is_delta=True,
            complete=True,
            method="test",
        )
        triggered, _, _ = pending_monitor._process_scan_result(result, clock.now)
        assert triggered is False
        assert ("added", "pending.txt") in pending_monitor._pending
        assert pending_monitor.pending_count == 2

        merge_monitor.check()
        (merge_target / "merged.txt").write_text("m", encoding="utf-8")
        assert merge_monitor.check()[0] is False
        assert merge_monitor._merge_buffer.contains(("added", "merged.txt"))
        original_stable = merge_monitor._merge_buffer.get(
            ("added", "merged.txt")
        ).stable_at
        clock.advance(1)
        unrelated_merge = SourceEntry(
            "nested/other.txt", 5, clock.now, None, False, None, "nested"
        )
        result = ScanResult(
            entries={"nested/other.txt": unrelated_merge},
            is_delta=True,
            complete=True,
            method="test",
        )
        triggered, _, _ = merge_monitor._process_scan_result(result, clock.now)
        assert triggered is False
        preserved = merge_monitor._merge_buffer.get(("added", "merged.txt"))
        assert preserved is not None
        assert preserved.stable_at == original_stable
        assert merge_monitor.pending_count == 2
    finally:
        pending_monitor.close()
        merge_monitor.close()


def test_delta_parent_removal_drops_pending_and_merge_state_under_prefix(
    tmp_path, data_dir, clock
):
    pending_target = tmp_path / "watch-parent-pending"
    (pending_target / "sub").mkdir(parents=True)
    pending_monitor = make_dir_monitor(
        pending_target,
        task_id="delta-parent-pending",
        check_directory_recheck_delay=60,
        check_directory_sample_interval=30,
    )
    merge_target = tmp_path / "watch-parent-merge"
    (merge_target / "sub").mkdir(parents=True)
    merge_monitor = make_dir_monitor(
        merge_target,
        task_id="delta-parent-merge",
        check_directory_recheck_delay=0,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=100,
        check_directory_merge_min_interval=0,
    )
    try:
        pending_monitor.check()
        (pending_target / "sub" / "pending.txt").write_text("p", encoding="utf-8")
        assert pending_monitor.check()[0] is False
        assert ("added", "sub/pending.txt") in pending_monitor._pending
        result = ScanResult(
            removed_paths={"sub"},
            is_delta=True,
            complete=True,
            method="test",
        )
        pending_monitor._process_scan_result(result, clock.now)
        assert ("added", "sub/pending.txt") not in pending_monitor._pending
        assert pending_monitor.pending_count == 0

        merge_monitor.check()
        (merge_target / "sub" / "merged.txt").write_text("m", encoding="utf-8")
        assert merge_monitor.check()[0] is False
        assert merge_monitor._merge_buffer.contains(("added", "sub/merged.txt"))
        merge_monitor._process_scan_result(result, clock.now)
        assert not merge_monitor._merge_buffer.contains(("added", "sub/merged.txt"))
        assert merge_monitor.pending_count == 0
    finally:
        pending_monitor.close()
        merge_monitor.close()


def test_merge_due_during_regular_scan_revalidates_unobserved_items(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch-due-vanished"
    target.mkdir()
    (target / "other.txt").write_text("a", encoding="utf-8")
    monitor = make_dir_monitor(
        target,
        task_id="merge-due-vanished",
        check_directory_recheck_delay=0,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=100,
        check_directory_merge_min_interval=0,
        check_directory_detect_modified=False,
    )
    keep_target = tmp_path / "watch-due-keep"
    keep_target.mkdir()
    (keep_target / "other.txt").write_text("a", encoding="utf-8")
    keep_monitor = make_dir_monitor(
        keep_target,
        task_id="merge-due-keep",
        check_directory_recheck_delay=0,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=100,
        check_directory_merge_min_interval=0,
        check_directory_detect_modified=False,
    )
    try:
        monitor.check()
        keep_monitor.check()
        clock.advance(1)
        ghost = target / "ghost.txt"
        ghost.write_text("g", encoding="utf-8")
        assert monitor.check()[0] is False
        assert monitor._merge_buffer.contains(("added", "ghost.txt"))
        keep = keep_target / "keep.txt"
        keep.write_text("k", encoding="utf-8")
        assert keep_monitor.check()[0] is False
        assert keep_monitor._merge_buffer.contains(("added", "keep.txt"))

        clock.advance(10)
        ghost.unlink()
        (target / "other.txt").write_text("changed", encoding="utf-8")
        (keep_target / "other.txt").write_text("changed", encoding="utf-8")
        other_entry = monitor._state_to_entry(
            "other.txt",
            monitor._runtime_source.stat_entries(["other.txt"])["other.txt"],
        )
        result = ScanResult(
            entries={"other.txt": other_entry},
            is_delta=True,
            complete=True,
            method="test",
        )
        triggered, _, report = monitor._process_scan_result(result, clock.now)
        assert triggered is False
        assert report is None
        assert not monitor._merge_buffer.contains(("added", "ghost.txt"))
        assert monitor.pending_count == 0

        keep_other_entry = keep_monitor._state_to_entry(
            "other.txt",
            keep_monitor._runtime_source.stat_entries(["other.txt"])["other.txt"],
        )
        keep_result = ScanResult(
            entries={"other.txt": keep_other_entry},
            is_delta=True,
            complete=True,
            method="test",
        )
        triggered, method, report = keep_monitor._process_scan_result(
            keep_result, clock.now
        )
        assert triggered is True
        assert method == "目录变化检测"
        assert [item["path"] for item in keep_monitor.get_report_data()["added_files"]] == [
            "keep.txt"
        ]
        assert "keep.txt" in report
    finally:
        monitor.close()
        keep_monitor.close()


def test_merged_report_preserved_in_and_condition_engine(
    tmp_path, data_dir, clock
):
    target = tmp_path / "watch"
    target.mkdir()
    directory = make_dir_monitor(
        target,
        task_id="merge-and",
        check_directory_recheck_delay=0,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=0,
        check_directory_merge_min_interval=0,
        check_directory_group_by_folder=True,
        check_directory_fold_volumes=True,
        check_directory_fold_min=5,
    )
    marker = tmp_path / "done.flag"
    marker.write_text("done", encoding="utf-8")

    class _FileProbe:
        name = "文件监控"
        enabled = True
        status = "running"
        pending_count = 0
        scanned_count = 0

        def check(self):
            return True, "目标文件检测", str(marker)

    file_monitor = _FileProbe()
    config = {
        "monitor": {
            "condition_mode": "and",
            "check_directory_path": str(target),
            "check_file_path": str(marker),
            "recheck_delay": 0,
        }
    }
    engine = ConditionEngine()
    try:
        directory.check()
        (target / "a.txt").write_text("a", encoding="utf-8")
        (target / "sub").mkdir()
        (target / "sub" / "b.txt").write_text("b", encoding="utf-8")
        dir_outcome = directory.check()
        assert dir_outcome[0] is True
        report_text = dir_outcome[2]
        first = engine.process_cycle(
            [
                (directory, dir_outcome),
                (file_monitor, (False, "未完成", None)),
            ],
            [directory, file_monitor],
            config,
            clock.now,
        )
        assert first["triggered"] is False
        assert first["rechecking"] is False

        second = engine.process_cycle(
            [
                (directory, (False, "未完成", None)),
                (file_monitor, (True, "目标文件检测", str(marker))),
            ],
            [directory, file_monitor],
            config,
            clock.now + 1,
        )
        assert second["triggered"] is True
        report = second["report"]
        assert report["group_by_folder"] is True
        assert report["fold_volumes"] is True
        assert report["fold_min"] == 5
        assert report["added_count"] == 2
        assert len(report["added_files"]) == 2
        assert report["total_changes"] == 2
        assert "a.txt" in report_text and "sub/b.txt" in report_text
    finally:
        directory.close()


# ----------------------------------------------------------------------
# TaskRunner 独立唤醒与等待不忙循环
# ----------------------------------------------------------------------
class _FakeStopEvent:
    def __init__(self, clock, end_at):
        self.clock = clock
        self.end_at = float(end_at)
        self.flag = False
        self.waits = []

    def wait(self, timeout):
        self.waits.append(float(timeout))
        if timeout and timeout > 0:
            self.clock.advance(timeout)
        if self.clock.now >= self.end_at - 1e-9:
            self.flag = True
        return self.flag

    def set(self):
        self.flag = True

    def is_set(self):
        return self.flag


class _FakeService:
    def __init__(self, config):
        self.config = config
        self.runtime_updates = []
        self.triggered = []
        self.notifications = []
        self.finished = False

    def get_runner_config(self, task_id, generation):
        import copy

        return copy.deepcopy(self.config)

    def is_generation_active(self, task_id, generation):
        return True

    def update_runtime(self, task_id, generation, **fields):
        self.runtime_updates.append(fields)

    def get_task_name(self, task_id):
        return "测试任务"

    def record_detection_trigger(
        self, task_id, generation, timestamp, method, detail, report
    ):
        self.triggered.append(
            {
                "timestamp": timestamp,
                "method": method,
                "detail": detail,
                "report": report,
            }
        )
        return len(self.triggered)

    def enqueue_notification(self, **kwargs):
        self.notifications.append(kwargs)

    def runner_finished(self, task_id, generation):
        self.finished = True


class _ScheduledMonitor:
    name = "目录监控"
    enabled = True
    status = "running"
    pending_count = 0
    scanned_count = 0

    def __init__(self, clock, window=120.0, sample=30.0, report_data=None):
        self.clock = clock
        self.window = float(window)
        self.sample_interval = float(sample)
        self.pending_start = None
        self.next_sample = None
        self.full_calls = []
        self.sample_calls = []
        self.report_data = report_data

    def next_due_time(self):
        return self.next_sample if self.pending_start is not None else None

    def check(self):
        self.full_calls.append(self.clock.now)
        return self._observe()

    def sample(self):
        self.sample_calls.append(self.clock.now)
        return self._observe()

    def _observe(self):
        now = self.clock.now
        if self.pending_start is None:
            self.pending_start = now
            self.next_sample = now + self.sample_interval
            self.pending_count = 1
            self.status = "rechecking"
            return False, "等待二次确认", None
        if now >= self.pending_start + self.window - 1e-9:
            self.pending_start = None
            self.next_sample = None
            self.pending_count = 0
            self.status = "running"
            return True, "目录变化检测", "merged-report"
        self.next_sample = min(
            now + self.sample_interval, self.pending_start + self.window
        )
        self.pending_count = 1
        self.status = "rechecking"
        return False, "等待二次确认", None

    def get_report_data(self):
        return self.report_data


class _HttpProbe:
    name = "HTTP监控"
    enabled = True
    status = "running"
    pending_count = 0
    scanned_count = 0

    def __init__(self, clock):
        self.clock = clock
        self.full_calls = []

    def check(self):
        self.full_calls.append(self.clock.now)
        return False, "未完成", None


def _run_fake_runner(monkeypatch, clock, config, monitors, stop_event):
    monkeypatch.setattr(time, "monotonic", clock)
    fake_training = SimpleNamespace(
        _monitor_manager=SimpleNamespace(monitors=monitors)
    )
    service = _FakeService(config)
    runner = TaskRunner(
        service=service,
        task_id="runner-task",
        generation=1,
        training_monitor=fake_training,
        config=config,
        task_name="测试任务",
    )
    runner.stop_event = stop_event
    runner._run()
    return service


def test_task_runner_independent_sampling_and_no_busy_loop(monkeypatch, clock):
    report_data = {
        "total_changes": 2,
        "added_count": 2,
        "removed_count": 0,
        "modified_count": 0,
        "added_files": [
            {"path": "a.txt", "size": 1},
            {"path": "b.txt", "size": 2},
        ],
        "removed_files": [],
        "modified_files": [],
        "all_changes": [
            {"type": "added", "path": "a.txt", "size": 1},
            {"type": "added", "path": "b.txt", "size": 2},
        ],
        "group_by_folder": True,
        "fold_volumes": True,
        "fold_min": 3,
    }
    scheduled = _ScheduledMonitor(clock, report_data=report_data)
    http = _HttpProbe(clock)
    config = {
        "monitor": {
            "project_name": "测试任务",
            "check_interval": 120,
            "timeout": None,
            "condition_mode": "single",
            "continuous_mode": False,
        },
        "webhook": {"enabled": False},
    }
    stop_event = _FakeStopEvent(clock, end_at=clock.now + 130)
    service = _run_fake_runner(
        monkeypatch, clock, config, [scheduled, http], stop_event
    )

    assert scheduled.full_calls == [1000.0, 1120.0]
    assert scheduled.sample_calls == [1030.0, 1060.0, 1090.0]
    assert http.full_calls == [1000.0, 1120.0]
    assert len(service.triggered) == 1
    stored_report = service.triggered[0]["report"]
    assert stored_report["added_files"] == report_data["added_files"]
    assert stored_report["total_changes"] == 2
    assert stored_report["group_by_folder"] is True
    assert stored_report["fold_volumes"] is True
    assert stored_report["fold_min"] == 3
    assert service.notifications

    # 120 秒内只按 0.5 秒探测热配置，不再以 0.05 秒频率忙循环
    assert stop_event.waits
    assert min(stop_event.waits) >= 0.4
    assert max(stop_event.waits) <= 0.5 + 1e-9
    assert len(stop_event.waits) <= 260


def test_task_runner_wakes_for_merge_deadline_without_other_events(
    monkeypatch, clock
):
    class _MergeWakeMonitor:
        name = "目录监控"
        enabled = True
        status = "running"
        pending_count = 0
        scanned_count = 0

        def __init__(self, fake_clock):
            self.clock = fake_clock
            self.full_calls = []
            self.sample_calls = []
            self.scheduled_at = None

        def next_due_time(self):
            return self.scheduled_at

        def check(self):
            self.full_calls.append(self.clock.now)
            self.pending_count = 1
            self.status = "rechecking"
            self.scheduled_at = self.clock.now + 600.0
            return False, "等待合并", None

        def sample(self):
            self.sample_calls.append(self.clock.now)
            self.scheduled_at = None
            self.pending_count = 0
            self.status = "running"
            return True, "目录变化检测", "merged"

    monitor = _MergeWakeMonitor(clock)
    config = {
        "monitor": {
            "project_name": "等待合并",
            "check_interval": 1000,
            "timeout": None,
            "condition_mode": "single",
            "continuous_mode": False,
        },
        "webhook": {"enabled": False},
    }
    stop_event = _FakeStopEvent(clock, end_at=clock.now + 700)
    service = _run_fake_runner(monkeypatch, clock, config, [monitor], stop_event)
    assert monitor.full_calls == [1000.0]
    assert monitor.sample_calls == [1600.0]
    assert len(service.triggered) == 1


def test_directory_confirmed_at_uses_last_sent_file_in_merge_batch(
    tmp_path, data_dir, clock
):
    from core.notifier import GenericWebhookNotifier
    from core.task_monitor import build_training_info

    clock.now = datetime(2026, 12, 27, 22, 26, 25).timestamp()
    target = tmp_path / "watch-confirmed"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="confirmed-merge-batch",
        check_directory_recheck_delay=5,
        check_directory_sample_interval=1,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=10,
        check_directory_merge_min_interval=0,
    )
    try:
        monitor.check()
        clock.advance(1)  # 22:26:26
        (target / "a.txt").write_text("a", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(5)  # 22:26:31 a 稳定
        assert monitor.sample()[0] is False
        assert monitor.next_due_time() == pytest.approx(clock.now + 10)

        clock.advance(4)  # 22:26:35
        (target / "b.txt").write_text("b", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(5)  # 22:26:40 b 稳定
        assert monitor.sample()[0] is False

        clock.advance(1)  # 22:26:41
        (target / "c.txt").write_text("c", encoding="utf-8")
        # 达到 a 启动的 max_wait，c 尚未稳定
        triggered, method, report_text = monitor.check()
        assert triggered is True
        assert method == "目录变化检测"
        data = monitor.get_report_data()
        assert data["confirmed_at"] == "2026-12-27 22:26:40"
        assert {item["path"] for item in data["all_changes"]} == {"a.txt", "b.txt"}
        assert "c.txt" not in {item["path"] for item in data["all_changes"]}
        assert monitor.pending_count == 1

        outcome = ConditionEngine().process_cycle(
            [(monitor, (True, "目录变化检测", report_text))],
            [monitor],
            {"monitor": {"condition_mode": "single"}},
            clock.now,
        )
        assert outcome["report"]["confirmed_at"] == "2026-12-27 22:26:40"
        webhook_config = {
            "style": "text",
            "include_anime_quote": False,
        }
        info = build_training_info(
            {"monitor": {"project_name": "合并项目"}, "generic_webhook": webhook_config},
            datetime(2026, 12, 27, 21, 56, 21),
            datetime(2026, 12, 27, 23, 0, 0),
            "目录变化检测",
            report=outcome["report"],
            include_gpu=False,
        )
        content = GenericWebhookNotifier(webhook_config).render_content(
            info, fetch_anime_quote=False
        )
        assert "时间: 2026-12-27 22:26:40" in content
        assert "21:56:21" not in content
        assert "23:00:00" not in content

        clock.advance(5)  # 22:26:46 c 稳定
        assert monitor.sample()[0] is False
        clock.advance(10)  # 22:26:56
        assert monitor.sample()[0] is True
        assert monitor.get_report_data()["confirmed_at"] == "2026-12-27 22:26:46"
    finally:
        monitor.close()


def test_slow_scan_uses_actual_completion_time_without_changing_schedule(
    tmp_path, data_dir, clock, monkeypatch
):
    clock.now = datetime(2026, 12, 27, 22, 26, 40).timestamp()
    target = tmp_path / "watch-slow-merge"
    target.mkdir()
    monitor = make_dir_monitor(
        target,
        task_id="slow-scan-merge",
        check_directory_recheck_delay=5,
        check_directory_sample_interval=1,
        check_directory_merge_enabled=True,
        check_directory_merge_quiet=10,
        check_directory_merge_max_wait=100,
        check_directory_merge_min_interval=0,
    )
    try:
        monitor.check()
        clock.advance(1)  # 22:26:41
        (target / "a.txt").write_text("a", encoding="utf-8")
        assert monitor.check()[0] is False
        clock.advance(5)  # 22:26:46，采样开始
        pre_sample = clock.now

        original_sample_states = monitor._sample_states

        def slow_sample_states(paths):
            states = original_sample_states(paths)
            clock.advance(7)
            return states

        monkeypatch.setattr(monitor, "_sample_states", slow_sample_states)
        assert monitor.sample()[0] is False
        item = monitor._merge_buffer.get(("added", "a.txt"))
        assert item is not None
        assert item.stable_at == pytest.approx(pre_sample)
        assert item.confirmed_at == pytest.approx(pre_sample + 7)
        assert monitor.next_due_time() == pytest.approx(pre_sample + 10)

        clock.advance(3)  # 回到按扫描前时间计算的 quiet 到期点
        assert clock.now == pytest.approx(pre_sample + 10)
        assert monitor.sample()[0] is True
        assert monitor.get_report_data()["confirmed_at"] == "2026-12-27 22:26:53"
    finally:
        monitor.close()

    clock.now = datetime(2026, 12, 27, 22, 26, 40).timestamp()
    single_target = tmp_path / "watch-slow-single"
    single_target.mkdir()
    single = make_dir_monitor(
        single_target,
        task_id="slow-scan-single",
        check_directory_recheck_delay=5,
        check_directory_sample_interval=1,
        check_directory_merge_enabled=False,
    )
    try:
        single.check()
        clock.advance(1)
        (single_target / "x.txt").write_text("x", encoding="utf-8")
        assert single.check()[0] is False
        clock.advance(5)

        original_single_sample = single._sample_states

        def slow_single_sample(paths):
            states = original_single_sample(paths)
            clock.advance(7)
            return states

        monkeypatch.setattr(single, "_sample_states", slow_single_sample)
        triggered, _, _ = single.sample()
        assert triggered is True
        assert single.get_report_data()["confirmed_at"] == "2026-12-27 22:26:53"
    finally:
        single.close()
