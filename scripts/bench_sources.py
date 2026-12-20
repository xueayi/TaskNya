#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文件源可复现基准

对比旧式全量 os.walk+stat / 全量 WebDAV PROPFIND 与升级后的本地增量轮询、
无缓存首次建档、SQLite 重启复用、变化发现及 WebDAV sync-collection。
所有 WebDAV 请求均在进程内模拟，不访问外部网络。
"""

import argparse
import json
import math
import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from email.utils import formatdate
from urllib.parse import quote, unquote, urlparse

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.monitor.directory_monitor import DirectoryMonitor  # noqa: E402
from core.monitor.file_source import WebDAVFileSource  # noqa: E402


def _median_ms(func, iterations):
    values = []
    for _ in range(max(1, iterations)):
        start = time.perf_counter()
        func()
        values.append((time.perf_counter() - start) * 1000.0)
    return statistics.median(values)


def _naive_local_scan(root):
    """旧实现等价路径：每次全量遍历并 stat 每个文件。"""
    result = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            st = os.stat(path)
            result[os.path.relpath(path, root)] = (st.st_size, st.st_mtime_ns)
    return result


def _create_tree(root, files, files_per_dir):
    dirs = max(1, int(math.ceil(float(files) / max(1, files_per_dir))))
    counts = [files // dirs + (1 if index < files % dirs else 0) for index in range(dirs)]
    created = 0
    dir_paths = []
    for dir_index, count in enumerate(counts):
        dir_path = os.path.join(root, "d%03d" % dir_index)
        os.makedirs(dir_path)
        dir_paths.append(dir_path)
        for file_index in range(count):
            with open(os.path.join(dir_path, "f%04d.txt" % file_index), "wb") as handle:
                handle.write(b"x" * 16)
            created += 1
    return created, dirs, dir_paths


def run_local_benchmark(files, files_per_dir, iterations):
    work_dir = tempfile.mkdtemp(prefix="tasknya-bench-")
    root = os.path.join(work_dir, "watch")
    data_dir = os.path.join(work_dir, "data")
    os.makedirs(root)
    old_data_env = os.environ.get("TASKNYA_DATA_DIR")
    os.environ["TASKNYA_DATA_DIR"] = data_dir
    monitor = None
    try:
        created, dir_count, _dir_paths = _create_tree(root, files, files_per_dir)
        base_config = {
            "check_directory_enabled": True,
            "check_directory_path": root,
            "check_directory_recheck_delay": 0,
            "check_directory_detect_added": True,
            "check_directory_detect_removed": True,
            "check_directory_detect_modified": False,
            "check_directory_watch": False,
        }

        naive_ms = _median_ms(lambda: _naive_local_scan(root), iterations)

        cold_values = []
        cold_iters = max(1, min(iterations, 3))
        for index in range(cold_iters):
            config = dict(base_config)
            config["task_id"] = "bench-cold-%d-%d" % (os.getpid(), index)
            cold_monitor = DirectoryMonitor(config)
            start = time.perf_counter()
            triggered, _method, _detail = cold_monitor.check()
            cold_values.append((time.perf_counter() - start) * 1000.0)
            assert triggered is False
            cold_monitor.close()
        cold_first_ms = statistics.median(cold_values)

        base_config["task_id"] = "bench-main-%d" % os.getpid()
        monitor = DirectoryMonitor(base_config)
        monitor.check()

        restart_values = []
        for _ in range(cold_iters):
            monitor.close()
            monitor = DirectoryMonitor(base_config)
            start = time.perf_counter()
            triggered, _method, _detail = monitor.check()
            restart_values.append((time.perf_counter() - start) * 1000.0)
            assert triggered is False
        cold_restart_ms = statistics.median(restart_values)

        def poll_once():
            triggered, _method, _detail = monitor.check()
            assert triggered is False

        poll_ms = _median_ms(poll_once, iterations)

        discovery_values = []
        for index in range(max(1, iterations)):
            monitor.reset()
            monitor.check()
            monitor.recheck_delay = 60.0
            target_dir = os.path.join(root, "d%03d" % (index % dir_count))
            target_file = os.path.join(target_dir, "discovered_%d.txt" % index)
            with open(target_file, "wb") as handle:
                handle.write(b"new")
            start = time.perf_counter()
            triggered, _method, _detail = monitor.check()
            discovery_values.append((time.perf_counter() - start) * 1000.0)
            assert triggered is False
            assert monitor.pending_count == 1
            os.remove(target_file)
        discovery_ms = statistics.median(discovery_values)

        def metric(optimized_ms):
            return {
                "naive_ms": round(naive_ms, 4),
                "optimized_ms": round(optimized_ms, 4),
                "speedup": round(naive_ms / optimized_ms, 2) if optimized_ms > 0 else 0.0,
                "files_per_second": round(files / (optimized_ms / 1000.0), 1)
                if optimized_ms > 0
                else 0.0,
            }

        return {
            "files": created,
            "dirs": dir_count,
            "iterations": iterations,
            "local": {
                "files": created,
                "dirs": dir_count,
                "iterations": iterations,
                "naive_full_ms": round(naive_ms, 4),
                "cold_first": metric(cold_first_ms),
                "restart": metric(cold_restart_ms),
                "poll": metric(poll_ms),
                "discovery": metric(discovery_ms),
                "scanned_count": monitor.scanned_count,
            },
        }
    finally:
        if monitor is not None:
            monitor.close()
        if old_data_env is None:
            os.environ.pop("TASKNYA_DATA_DIR", None)
        else:
            os.environ["TASKNYA_DATA_DIR"] = old_data_env
        shutil.rmtree(work_dir, ignore_errors=True)


class _FakeResponse:
    def __init__(self, status_code, content=b""):
        self.status_code = status_code
        self.content = content
        self.text = content.decode("utf-8", errors="replace")


class _VirtualWebDAV:
    def __init__(self, dirs, files_per_dir, latency_ms):
        self.prefix = "/dav"
        self.latency = max(0.0, float(latency_ms) / 1000.0)
        self.lock = threading.Lock()
        self.requests = 0
        self.tree = {"": self._meta(True, 0, 1700000000.0, "root")}
        for dir_index in range(dirs):
            dir_rel = "d%03d" % dir_index
            self.tree[dir_rel] = self._meta(True, 0, 1700000000.0 + dir_index, dir_rel)
            for file_index in range(files_per_dir):
                rel = "%s/f%03d.bin" % (dir_rel, file_index)
                self.tree[rel] = self._meta(
                    False, 64, 1700001000.0 + dir_index + file_index * 0.01, rel
                )
        self.rev = 1
        self.changed = None

    @staticmethod
    def _meta(is_dir, size, mtime, etag):
        return {
            "is_dir": is_dir,
            "size": size,
            "mtime": mtime,
            "etag": '"%s"' % etag,
        }

    def touch_one(self, rel):
        with self.lock:
            meta = self.tree[rel]
            self.rev += 1
            self.changed = (
                rel,
                self._meta(
                    False,
                    meta["size"] + 1,
                    meta["mtime"] + 5.0,
                    "%s-%d" % (rel, self.rev),
                ),
            )

    def href(self, rel):
        suffix = self.prefix + ("/" + rel if rel else "/")
        if rel and self.tree.get(rel, {}).get("is_dir"):
            suffix += "/"
        return quote(suffix, safe="/")

    def response_xml(self, items):
        parts = ['<?xml version="1.0" encoding="utf-8"?>', '<D:multistatus xmlns:D="DAV:">']
        for rel, meta in items:
            props = [
                "<D:getlastmodified>%s</D:getlastmodified>"
                % formatdate(meta["mtime"], usegmt=True),
                "<D:getcontentlength>%s</D:getcontentlength>" % meta["size"],
                "<D:getetag>%s</D:getetag>" % meta["etag"],
                "<D:resourcetype><D:collection/></D:resourcetype>"
                if meta["is_dir"]
                else "<D:resourcetype/>",
            ]
            parts.append(
                "<D:response><D:href>%s</D:href><D:propstat><D:prop>%s</D:prop>"
                "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
                % (self.href(rel), "".join(props))
            )
        parts.append("</D:multistatus>")
        return "".join(parts)

    def handle(self, method, url, headers, body):
        with self.lock:
            self.requests += 1
        if self.latency:
            time.sleep(self.latency)
        path = unquote(urlparse(url).path).rstrip("/") or "/"
        if path == self.prefix:
            rel = ""
        elif path.startswith(self.prefix + "/"):
            rel = path[len(self.prefix) + 1 :]
        else:
            return _FakeResponse(404)
        if method == "PROPFIND":
            if rel not in self.tree:
                return _FakeResponse(404)
            items = [(rel, self.tree[rel])]
            if headers.get("Depth") != "0":
                for child_rel, meta in self.tree.items():
                    if child_rel == rel:
                        continue
                    parent = child_rel.rsplit("/", 1)[0] if "/" in child_rel else ""
                    if parent == rel:
                        items.append((child_rel, meta))
            return _FakeResponse(207, self.response_xml(items).encode("utf-8"))
        if method == "REPORT":
            token = ""
            for element in _iter_sync_token(body):
                token = element
            if token:
                with self.lock:
                    changed = self.changed
                    rev = self.rev
                items = [(changed[0], changed[1])] if changed else []
            else:
                with self.lock:
                    items = list(self.tree.items())
                    rev = self.rev
            xml = self.response_xml(items).replace(
                "</D:multistatus>",
                "<D:sync-token>t%d</D:sync-token></D:multistatus>" % rev,
            )
            return _FakeResponse(207, xml.encode("utf-8"))
        return _FakeResponse(405)


def _iter_sync_token(body):
    start_tag = "<d:sync-token>"
    end_tag = "</d:sync-token>"
    start = body.find(start_tag)
    if start < 0:
        return []
    end = body.find(end_tag, start)
    if end < 0:
        return []
    text = body[start + len(start_tag) : end].strip()
    return [text] if text else []


@contextmanager
def _fake_webdav_transport(virtual):
    import requests

    original = requests.Session.request

    def fake_request(session_self, method, url, data=None, headers=None, timeout=None, **kwargs):
        body = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else (data or "")
        return virtual.handle(method, url, headers or {}, body)

    requests.Session.request = fake_request
    try:
        yield
    finally:
        requests.Session.request = original


class _MetaIndex:
    def __init__(self):
        self.token = None

    def meta_get(self, key, default=None):
        if key == "webdav_sync_token":
            return self.token if self.token is not None else default
        return default

    def meta_set(self, key, value):
        if key == "webdav_sync_token":
            self.token = value

    def meta_delete(self, key):
        if key == "webdav_sync_token":
            self.token = None


def run_webdav_benchmark(dirs, files_per_dir, latency_ms, workers, iterations):
    virtual = _VirtualWebDAV(dirs, files_per_dir, latency_ms)
    token_index = _MetaIndex()
    run_iters = max(1, min(iterations, 3))
    url = "http://bench.local/dav"
    with _fake_webdav_transport(virtual):
        sync_source = WebDAVFileSource(
            base_url=url,
            root_path="",
            max_workers=workers,
            batch_size=workers * 2,
        )
        start = time.perf_counter()
        initial = sync_source.scan(token_index)
        sync_initial_ms = (time.perf_counter() - start) * 1000.0
        token_index.token = initial.sync_token
        virtual.touch_one("d000/f000.bin")

        def sync_delta_once():
            result = sync_source.scan(token_index)
            assert result.is_delta is True
            token_index.token = result.sync_token
            virtual.touch_one("d000/f000.bin")

        sync_delta_ms = _median_ms(sync_delta_once, run_iters)
        sync_source.close()

        bounded = WebDAVFileSource(
            base_url=url,
            root_path="",
            max_workers=workers,
            batch_size=workers * 2,
        )
        bounded._sync_available = False

        def bounded_full_once():
            result = bounded.scan(token_index, force_full=True)
            assert result.complete is True

        bounded_ms = _median_ms(bounded_full_once, 1)
        bounded.close()

        naive = WebDAVFileSource(base_url=url, root_path="", max_workers=1, batch_size=1)
        naive._sync_available = False
        virtual.requests = 0

        def naive_full_once():
            result = naive.scan(token_index, force_full=True)
            assert result.complete is True

        naive_ms = _median_ms(naive_full_once, 1)
        naive_requests = virtual.requests
        naive.close()

    return {
        "dirs": dirs,
        "files": dirs * files_per_dir,
        "latency_ms": latency_ms,
        "workers": workers,
        "naive_full": {
            "ms": round(naive_ms, 4),
            "requests": naive_requests,
        },
        "sync_initial": {
            "ms": round(sync_initial_ms, 4),
            "requests": 1,
        },
        "sync_delta": {
            "ms": round(sync_delta_ms, 4),
            "requests": 1,
        },
        "propfind_bounded": {
            "ms": round(bounded_ms, 4),
            "requests": 1 + dirs,
        },
        "sync_speedup": round(naive_ms / sync_delta_ms, 2) if sync_delta_ms > 0 else 0.0,
        "bounded_propfind_speedup": round(naive_ms / bounded_ms, 2) if bounded_ms > 0 else 0.0,
    }


def build_parser():
    parser = argparse.ArgumentParser(description="TaskNya 文件源可复现基准")
    parser.add_argument("--files", type=int, default=20000, help="本地基准文件总数")
    parser.add_argument("--files-per-dir", type=int, default=200, help="每个目录文件数")
    parser.add_argument("--iterations", type=int, default=5, help="每项测量迭代次数")
    parser.add_argument("--webdav-dirs", type=int, default=128, help="模拟 WebDAV 目录数")
    parser.add_argument(
        "--webdav-files-per-dir", type=int, default=2, help="模拟 WebDAV 每目录文件数"
    )
    parser.add_argument(
        "--webdav-latency-ms", type=float, default=2.0, help="模拟 WebDAV 单请求延迟"
    )
    parser.add_argument("--webdav-workers", type=int, default=8, help="有限并发数")
    parser.add_argument("--skip-webdav", action="store_true", help="跳过 WebDAV 模拟基准")
    parser.add_argument("--json", action="store_true", help="仅输出 JSON")
    parser.add_argument(
        "--assert-speedup",
        type=float,
        default=0.0,
        help="最低目标加速比（检查 cold_first/restart/poll/discovery/webdav sync）",
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    files = max(1, int(args.files))
    files_per_dir = max(1, int(args.files_per_dir))
    iterations = max(1, int(args.iterations))

    result = run_local_benchmark(files, files_per_dir, iterations)
    result["target_speedup"] = float(args.assert_speedup)
    if not args.skip_webdav:
        result["webdav"] = run_webdav_benchmark(
            max(1, int(args.webdav_dirs)),
            max(1, int(args.webdav_files_per_dir)),
            max(0.0, float(args.webdav_latency_ms)),
            max(1, int(args.webdav_workers)),
            iterations,
        )

    speedups = {
        "poll": result["local"]["poll"]["speedup"],
        "restart": result["local"]["restart"]["speedup"],
        "cold_first": result["local"]["cold_first"]["speedup"],
        "discovery": result["local"]["discovery"]["speedup"],
    }
    if "webdav" in result:
        speedups["webdav_sync"] = result["webdav"]["sync_speedup"]
    checked = ["cold_first", "restart", "poll", "discovery"]
    if "webdav" in result:
        checked.append("webdav_sync")
    min_checked = min(speedups[key] for key in checked)
    result["speedups"] = speedups
    result["min_target_metric_speedup"] = round(min_checked, 2)
    result["met_target"] = bool(
        args.assert_speedup <= 0 or min_checked >= args.assert_speedup
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        local = result["local"]
        print("TaskNya file source benchmark")
        print(
            "local: files=%d dirs=%d naive_full=%.3fms"
            % (local["files"], local["dirs"], local["naive_full_ms"])
        )
        print(
            "  cold_first: %.3fms (x%.2f)"
            % (local["cold_first"]["optimized_ms"], local["cold_first"]["speedup"])
        )
        print(
            "  restart: %.3fms (x%.2f)"
            % (local["restart"]["optimized_ms"], local["restart"]["speedup"])
        )
        print(
            "  poll: %.3fms (x%.2f, %.0f files/s)"
            % (
                local["poll"]["optimized_ms"],
                local["poll"]["speedup"],
                local["poll"]["files_per_second"],
            )
        )
        print(
            "  discovery: %.3fms (x%.2f, %.0f files/s)"
            % (
                local["discovery"]["optimized_ms"],
                local["discovery"]["speedup"],
                local["discovery"]["files_per_second"],
            )
        )
        if "webdav" in result:
            dav = result["webdav"]
            print(
                "webdav: dirs=%d files=%d latency=%.2fms naive=%.3fms sync_delta=%.3fms"
                % (
                    dav["dirs"],
                    dav["files"],
                    dav["latency_ms"],
                    dav["naive_full"]["ms"],
                    dav["sync_delta"]["ms"],
                )
            )
            print(
                "  sync_speedup=x%.2f bounded_propfind=%.3fms (x%.2f)"
                % (
                    dav["sync_speedup"],
                    dav["propfind_bounded"]["ms"],
                    dav["bounded_propfind_speedup"],
                )
            )
        print(
            "target=%s min_metric_speedup=%.2f met_target=%s"
            % (args.assert_speedup, min_checked, result["met_target"])
        )

    if args.assert_speedup > 0 and not result["met_target"]:
        print(
            "speedup target %.2f not met; min metric speedup %.2f"
            % (args.assert_speedup, min_checked),
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
