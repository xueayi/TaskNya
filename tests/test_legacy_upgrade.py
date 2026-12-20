# -*- coding: utf-8 -*-
"""
旧版升级与整合回归测试

覆盖：配置字典构造、持续目录监控索引、CLI 端口与 API 生命周期、
WebSocket 独立队列、配置隐私与校验、旧版页面与路由整合、JSON 编辑类型保持。
"""

import copy
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.config import (
    ConfigManager,
    DEFAULT_CONFIG,
    MASK_VALUE,
    mask_config,
    restore_masked_config,
)
from core.monitor import MonitorManager
from app.websocket import WebSocketManager, WebSocketLogHandler


def _base_monitor_config(**overrides):
    config = copy.deepcopy(DEFAULT_CONFIG)
    config["monitor"].update({
        "project_name": "字典任务",
        "check_interval": 0.02,
        "logprint": 60,
        "timeout": None,
        "check_file_enabled": False,
        "check_log_enabled": False,
        "check_gpu_power_enabled": False,
        "check_directory_enabled": False,
        "check_http_enabled": False,
        "check_api_enabled": False,
    })
    config["webhook"]["enabled"] = False
    config["generic_webhook"]["enabled"] = False
    config["email"]["enabled"] = False
    config["wecom"]["enabled"] = False
    config["monitor"].update(overrides)
    return config


def _write_yaml(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, default_flow_style=False)


def _wait_until(predicate, timeout=3.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def test_training_monitor_accepts_config_dict_without_mutating_defaults(temp_dir):
    from main import TrainingMonitor

    raw = {
        "monitor": {
            "project_name": "直接构造任务",
            "check_interval": 2,
            "check_file_enabled": False,
            "condition_mode": "and",
            "continuous_mode": True,
            "check_directory_source": "webdav",
            "webdav_url": "https://dav.example/root",
            "webdav_username": "alice",
            "webdav_password": "secret",
        },
        "webhook": {"enabled": False},
        "generic_webhook": {
            "enabled": False,
            "style": "markdown",
            "max_items": 6,
            "report_url": "https://report.example/r",
        },
    }
    snapshot = copy.deepcopy(raw)
    defaults_snapshot = copy.deepcopy(DEFAULT_CONFIG)

    monitor = TrainingMonitor(config=raw)

    assert monitor.config["monitor"]["project_name"] == "直接构造任务"
    assert monitor.config["monitor"]["condition_mode"] == "and"
    assert monitor.config["monitor"]["continuous_mode"] is True
    assert monitor.config["monitor"]["check_directory_continuous_mode"] is True
    assert monitor.config["monitor"]["check_directory_source"] == "webdav"
    assert monitor.config["monitor"]["webdav_password"] == "secret"
    assert monitor.config["generic_webhook"]["style"] == "markdown"
    assert monitor.config["generic_webhook"]["max_items"] == 6
    assert monitor.config["generic_webhook"]["report_url"] == "https://report.example/r"
    assert raw == snapshot
    assert DEFAULT_CONFIG == defaults_snapshot

    # 位置参数传字典也可构造
    monitor_pos = TrainingMonitor(raw)
    assert monitor_pos.config["monitor"]["project_name"] == "直接构造任务"

    # config_path 旧用法保持兼容
    config_path = Path(temp_dir) / "legacy.yaml"
    _write_yaml(config_path, {
        "monitor": {"project_name": "路径任务", "check_interval": 1},
        "webhook": {"enabled": False},
    })
    monitor_path = TrainingMonitor(config_path=str(config_path))
    assert monitor_path.config["monitor"]["project_name"] == "路径任务"

    # 无效配置应明确拒绝
    with pytest.raises(ValueError):
        TrainingMonitor(config={"monitor": {"condition_mode": "xor"}})


def test_continuous_directory_trigger_keeps_index_and_continues():
    from main import TrainingMonitor

    class FakeDirectoryMonitor:
        continuous_mode = True

        def __init__(self):
            self.reset_calls = 0

        def reset(self):
            self.reset_calls += 1

        def get_report_data(self):
            return {"summary": "新增 1", "added_files": [{"path": "a.txt"}]}

    class FakeMonitorManager:
        def __init__(self):
            self.calls = 0
            self.dir_monitor = FakeDirectoryMonitor()

        def check(self):
            self.calls += 1
            if self.calls <= 2:
                return True, "目录变化检测", "change-{}".format(self.calls)
            return False, "未完成任务", None

        def get_monitor(self, name):
            return self.dir_monitor if name == "目录监控" else None

    monitor = TrainingMonitor(config=_base_monitor_config(continuous_mode=True))
    fake_manager = FakeMonitorManager()
    monitor._monitor_manager = fake_manager
    notifications = []
    monitor.send_notification = lambda info: notifications.append(info)
    stop_event = threading.Event()
    monitor.should_stop = stop_event.is_set

    thread = threading.Thread(target=monitor.start_monitoring, daemon=True)
    thread.start()
    assert _wait_until(lambda: len(notifications) >= 2, timeout=3.0)
    stop_event.set()
    thread.join(timeout=3.0)

    assert not thread.is_alive()
    assert len(notifications) >= 2
    assert fake_manager.dir_monitor.reset_calls == 0
    assert notifications[0]["method"] == "目录变化检测"
    assert notifications[0]["report"]["summary"] == "新增 1"
    assert notifications[1]["detail"] == "change-2"


def test_cli_port_override_and_api_server_lifecycle():
    import main as main_module
    from main import TrainingMonitor

    captured = {}

    class FakeTrainingMonitor:
        def __init__(self, config_path=None, config=None):
            self.config = copy.deepcopy(DEFAULT_CONFIG)
            self.config["monitor"]["check_api_enabled"] = False

        def start_monitoring(self):
            captured["config"] = copy.deepcopy(self.config)

    original_cls = main_module.TrainingMonitor
    original_argv = sys.argv
    try:
        main_module.TrainingMonitor = FakeTrainingMonitor
        sys.argv = ["main.py", "--config", "dummy.yaml", "--port", "43210"]
        main_module.main()
    finally:
        main_module.TrainingMonitor = original_cls
        sys.argv = original_argv

    assert captured["config"]["monitor"]["check_api_port"] == 43210
    assert captured["config"]["monitor"]["check_api_enabled"] is True

    # 使用假服务验证 API 触发服务生命周期与端口传递（沙箱可能禁止真实监听）
    lifecycle = {}

    class FakeHTTPServer:
        def server_close(self):
            lifecycle["server_close"] = True

    class FakeThread:
        def join(self, timeout=None):
            lifecycle["thread_join"] = True

    class FakeApiTriggerServer:
        def __init__(self, port, auth_token="", trigger_callback=None):
            lifecycle["port"] = port
            lifecycle["token"] = auth_token
            self._server = FakeHTTPServer()
            self._thread = FakeThread()

        def start(self):
            lifecycle["started"] = True

        def stop(self):
            lifecycle["stopped"] = True

    import core.monitor.api_trigger as api_module

    original_server = api_module.ApiTriggerServer
    api_module.ApiTriggerServer = FakeApiTriggerServer
    port = 43211
    config = _base_monitor_config(
        check_api_enabled=True,
        check_api_port=port,
        check_api_auth_token="token-abc",
    )
    monitor = TrainingMonitor(config=config)
    stop_event = threading.Event()
    monitor.should_stop = stop_event.is_set
    thread = threading.Thread(target=monitor.start_monitoring, daemon=True)
    try:
        thread.start()
        assert _wait_until(lambda: lifecycle.get("started") is True, timeout=2.0)
        stop_event.set()
        thread.join(timeout=3.0)
    finally:
        api_module.ApiTriggerServer = original_server

    assert not thread.is_alive()
    assert lifecycle["port"] == port
    assert lifecycle["token"] == "token-abc"
    assert lifecycle["stopped"] is True
    assert lifecycle["server_close"] is True
    assert lifecycle["thread_join"] is True


def test_websocket_fanout_uses_independent_connection_queues():
    class FakeWebSocket:
        def __init__(self):
            self.connected = True
            self.sent = []
            self._lock = threading.Lock()

        def send(self, message):
            with self._lock:
                self.sent.append(message)

        def close(self):
            self.connected = False

    manager = WebSocketManager()
    ws1 = FakeWebSocket()
    ws2 = FakeWebSocket()
    threads = [
        threading.Thread(
            target=manager.handle_connection,
            args=(ws, lambda: "stopped"),
            daemon=True,
        )
        for ws in (ws1, ws2)
    ]
    for thread in threads:
        thread.start()

    try:
        assert _wait_until(lambda: len(manager.clients) == 2, timeout=2.0)
        assert _wait_until(
            lambda: len(ws1.sent) >= 1 and len(ws2.sent) >= 1, timeout=2.0
        )

        handler = manager.get_log_handler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="独立队列日志A",
            args=(),
            exc_info=None,
        )
        handler.emit(record)
        manager.broadcast_status("running")

        def both_got_messages():
            for ws in (ws1, ws2):
                parsed = [json.loads(item) for item in ws.sent]
                has_log = any(
                    item.get("type") == "log" and "独立队列日志A" in item.get("message", "")
                    for item in parsed
                )
                has_status = any(
                    item.get("type") == "status"
                    and item.get("data", {}).get("status") == "running"
                    for item in parsed
                )
                if not (has_log and has_status):
                    return False
            return True

        assert _wait_until(both_got_messages, timeout=2.0), "两个连接应各自收到完整消息"
    finally:
        ws1.connected = False
        ws2.connected = False
        for thread in threads:
            thread.join(timeout=2.0)

    # 独立处理器仍保持原有构造方式
    queue_obj = WebSocketLogHandler(manager.message_queue)
    assert queue_obj.message_queue is manager.message_queue


def _legacy_config_paths(tmp_path):
    config_dir = tmp_path / "configs"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


PRIVATE_DEFAULT_CONFIG = {
    "monitor": {
        "project_name": "原始任务",
        "check_interval": 5,
        "check_api_auth_token": "api-secret-token",
        "webdav_url": "https://dav.example/root",
        "webdav_username": "alice",
        "webdav_password": "dav-secret-pass",
        "check_directory_source": "webdav",
        "condition_mode": "or",
        "continuous_mode": True,
        "check_directory_continuous_mode": True,
    },
    "webhook": {
        "enabled": False,
        "url": "https://hook.example/feishu-secret",
    },
    "generic_webhook": {
        "enabled": False,
        "url": "https://generic.example/hook-secret",
        "style": "markdown",
        "max_items": 7,
        "report_url": "https://report.example/r",
        "headers": {
            "Authorization": "Bearer header-secret",
            "Content-Type": "application/json",
        },
    },
    "wecom": {
        "enabled": False,
        "url": "https://wecom.example/key-secret",
    },
    "email": {
        "enabled": False,
        "smtp_password": "mail-secret-pass",
    },
}


def _create_temp_app(tmp_path, monkeypatch, default_config=None):
    config_dir = _legacy_config_paths(tmp_path)
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    if default_config is not None:
        _write_yaml(config_dir / "default.yaml", default_config)
    monkeypatch.setenv("TASKNYA_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("TASKNYA_DATA_DIR", str(data_dir))
    from app.app import create_app

    application = create_app()
    application.config["TESTING"] = True
    return application, config_dir, data_dir


def test_config_routes_mask_secrets_validate_and_do_not_clobber_default(tmp_path, monkeypatch):
    application, config_dir, _ = _create_temp_app(
        tmp_path, monkeypatch, PRIVATE_DEFAULT_CONFIG
    )
    default_path = config_dir / "default.yaml"
    raw_before = default_path.read_bytes()

    with application.test_client() as client:
        resp = client.get("/api/config")
        assert resp.status_code == 200
        masked = resp.get_json()
        assert masked["monitor"]["project_name"] == "原始任务"
        assert masked["monitor"]["check_api_auth_token"] == MASK_VALUE
        assert masked["monitor"]["webdav_password"] == MASK_VALUE
        assert masked["monitor"]["webdav_username"] == "alice"
        assert masked["monitor"]["check_directory_source"] == "webdav"
        assert masked["monitor"]["condition_mode"] == "or"
        assert masked["monitor"]["continuous_mode"] is True
        assert masked["webhook"]["url"] == MASK_VALUE
        assert masked["wecom"]["url"] == MASK_VALUE
        assert masked["generic_webhook"]["url"] == MASK_VALUE
        assert masked["generic_webhook"]["headers"]["Authorization"] == MASK_VALUE
        assert masked["generic_webhook"]["headers"]["Content-Type"] == "application/json"
        assert masked["generic_webhook"]["style"] == "markdown"
        assert masked["generic_webhook"]["max_items"] == 7
        assert masked["email"]["smtp_password"] == MASK_VALUE
        for secret in (
            "api-secret-token",
            "dav-secret-pass",
            "feishu-secret",
            "hook-secret",
            "header-secret",
            "mail-secret-pass",
            "key-secret",
        ):
            assert secret not in json.dumps(masked, ensure_ascii=False)
        assert default_path.read_bytes() == raw_before

        legacy_html = client.get("/legacy").get_data(as_text=True)
        assert "TaskNya" in legacy_html
        assert "api-secret-token" not in legacy_html
        assert "dav-secret-pass" not in legacy_html
        assert "mail-secret-pass" not in legacy_html
        assert "feishu-secret" not in legacy_html

        # 应用脱敏配置：占位符应恢复原值，其他修改生效
        to_apply = copy.deepcopy(masked)
        to_apply["monitor"]["project_name"] = "已应用任务"
        to_apply["monitor"]["condition_mode"] = "and"
        resp = client.post("/api/config/apply", json={"config": to_apply})
        assert resp.status_code == 200
        saved_default = yaml.safe_load(default_path.read_text(encoding="utf-8"))
        assert saved_default["monitor"]["project_name"] == "已应用任务"
        assert saved_default["monitor"]["condition_mode"] == "and"
        assert saved_default["monitor"]["check_api_auth_token"] == "api-secret-token"
        assert saved_default["monitor"]["webdav_password"] == "dav-secret-pass"
        assert saved_default["webhook"]["url"] == "https://hook.example/feishu-secret"
        assert (
            saved_default["generic_webhook"]["headers"]["Authorization"]
            == "Bearer header-secret"
        )
        assert saved_default["email"]["smtp_password"] == "mail-secret-pass"
        assert saved_default["wecom"]["url"] == "https://wecom.example/key-secret"

        # 保存命名配置不应修改 default.yaml
        default_after_apply = default_path.read_bytes()
        copy_config = copy.deepcopy(to_apply)
        copy_config["monitor"]["project_name"] = "保存副本"
        resp = client.post(
            "/api/config/save",
            json={"name": "legacy_copy", "config": copy_config},
        )
        assert resp.status_code == 200
        filename = resp.get_json()["filename"]
        assert default_path.read_bytes() == default_after_apply
        saved_file = yaml.safe_load((config_dir / filename).read_text(encoding="utf-8"))
        assert saved_file["monitor"]["project_name"] == "保存副本"
        assert saved_file["monitor"]["check_api_auth_token"] == "api-secret-token"
        assert saved_file["webhook"]["url"] == "https://hook.example/feishu-secret"

        # 新密钥保存在命名配置中，加载时脱敏且不覆盖默认配置
        new_secret_config = copy.deepcopy(copy_config)
        new_secret_config["webhook"]["url"] = "https://hook.example/new-secret"
        new_secret_config["email"]["smtp_password"] = "new-mail-secret"
        resp = client.post(
            "/api/config/save",
            json={"name": "new_secret", "config": new_secret_config},
        )
        assert resp.status_code == 200
        new_filename = resp.get_json()["filename"]
        assert default_path.read_bytes() == default_after_apply

        resp = client.get("/api/config/load/{}".format(new_filename))
        assert resp.status_code == 200
        loaded = resp.get_json()["config"]
        assert loaded["webhook"]["url"] == MASK_VALUE
        assert loaded["email"]["smtp_password"] == MASK_VALUE
        assert "new-secret" not in json.dumps(loaded, ensure_ascii=False)
        assert default_path.read_bytes() == default_after_apply

        # 带来源提交时恢复该来源配置中的新密钥
        resp = client.post(
            "/api/config/apply",
            json={"config": loaded, "source": new_filename},
        )
        assert resp.status_code == 200
        applied = yaml.safe_load(default_path.read_text(encoding="utf-8"))
        assert applied["webhook"]["url"] == "https://hook.example/new-secret"
        assert applied["email"]["smtp_password"] == "new-mail-secret"

        # 模板加载脱敏且不修改 default.yaml
        _write_yaml(
            config_dir / "templates" / "tpl.yaml",
            {
                "monitor": {
                    "project_name": "模板任务",
                    "check_api_auth_token": "tpl-secret",
                },
                "webhook": {"url": "https://template.example/secret"},
            },
        )
        default_now = default_path.read_bytes()
        resp = client.get("/api/template/load/tpl.yaml")
        assert resp.status_code == 200
        tpl = resp.get_json()["config"]
        assert tpl["monitor"]["project_name"] == "模板任务"
        assert tpl["monitor"]["check_api_auth_token"] == MASK_VALUE
        assert tpl["webhook"]["url"] == MASK_VALUE
        assert "tpl-secret" not in json.dumps(tpl, ensure_ascii=False)
        assert default_path.read_bytes() == default_now

        # 路径穿越被拒绝
        assert client.get("/api/template/load/../default.yaml").status_code in (400, 404)
        assert client.get("/api/config/load/../default.yaml").status_code in (400, 404)

        # 非法配置拒绝且不修改默认配置
        invalid_configs = [
            {"monitor": {"condition_mode": "xor"}},
            {"monitor": {"check_directory_source": "s3"}},
            {"monitor": {"check_file_enabled": "maybe"}},
            {"monitor": {"check_interval": "not-a-number"}},
            {"monitor": {"check_interval": 0}},
            {"monitor": {"timeout": -5}},
            {"monitor": {"check_api_port": 70000}},
            {"generic_webhook": {"style": "html"}},
            {"generic_webhook": {"max_items": 0}},
            {"generic_webhook": {"retry_count": 9}},
            {"email": {"smtp_port": 70000}},
        ]
        before_invalid = default_path.read_bytes()
        for bad_config in invalid_configs:
            resp = client.post("/api/config/apply", json={"config": bad_config})
            assert resp.status_code == 400, bad_config
        assert default_path.read_bytes() == before_invalid


def test_config_merge_validation_normalization():
    assert mask_config({"monitor": {"webdav_password": "x"}})["monitor"]["webdav_password"] == MASK_VALUE
    masked = mask_config({"monitor": {"webdav_password": ""}})
    assert masked["monitor"]["webdav_password"] == ""

    restored = restore_masked_config(
        {"monitor": {"webdav_password": MASK_VALUE, "condition_mode": "and"}},
        {"monitor": {"webdav_password": "real", "condition_mode": "or"}},
    )
    assert restored["monitor"]["webdav_password"] == "real"
    assert restored["monitor"]["condition_mode"] == "and"

    merged_old = ConfigManager.merge_config(
        {"monitor": {"check_directory_continuous_mode": False}},
        DEFAULT_CONFIG,
    )
    assert merged_old["monitor"]["continuous_mode"] is False

    merged_new = ConfigManager.merge_config(
        {"monitor": {"continuous_mode": True}},
        DEFAULT_CONFIG,
    )
    assert merged_new["monitor"]["check_directory_continuous_mode"] is True

    merged_none = ConfigManager.merge_config(
        {
            "monitor": {
                "check_log_markers": None,
                "check_directory_action_keywords": None,
                "check_directory_exclude_keywords": None,
            }
        },
        DEFAULT_CONFIG,
    )
    assert merged_none["monitor"]["check_log_markers"] == DEFAULT_CONFIG["monitor"]["check_log_markers"]
    assert merged_none["monitor"]["check_directory_action_keywords"] == DEFAULT_CONFIG["monitor"]["check_directory_action_keywords"]
    assert merged_none["monitor"]["check_directory_exclude_keywords"] == DEFAULT_CONFIG["monitor"]["check_directory_exclude_keywords"]

    config = {
        "monitor": {
            "check_interval": "1h30m",
            "logprint": "30s",
            "timeout": "None",
            "check_file_enabled": "false",
            "check_log_enabled": "yes",
            "check_gpu_power_threshold": "42.5",
            "check_gpu_power_consecutive_checks": "2",
            "condition_mode": " AND ",
            "check_directory_source": "WebDAV",
            "check_log_markers": "完成",
            "check_http_headers": '{"X-Test": "1"}',
            "check_directory_action_keywords": None,
        },
        "generic_webhook": {
            "enabled": "false",
            "style": "TEXT",
            "max_items": "8",
            "retry_count": "3",
            "timeout": "5",
            "headers": '{"Content-Type": "application/json"}',
        },
        "email": {"enabled": "0", "smtp_port": "465", "use_ssl": "true"},
    }
    assert ConfigManager.validate_config(config) is True
    assert config["monitor"]["check_interval"] == 5400
    assert config["monitor"]["logprint"] == 30
    assert config["monitor"]["timeout"] is None
    assert config["monitor"]["check_file_enabled"] is False
    assert config["monitor"]["check_log_enabled"] is True
    assert config["monitor"]["check_gpu_power_threshold"] == 42.5
    assert config["monitor"]["check_gpu_power_consecutive_checks"] == 2
    assert config["monitor"]["condition_mode"] == "and"
    assert config["monitor"]["check_directory_source"] == "webdav"
    assert config["monitor"]["check_log_markers"] == ["完成"]
    assert config["monitor"]["check_http_headers"] == {"X-Test": "1"}
    assert config["monitor"]["check_directory_action_keywords"] == {}
    assert config["generic_webhook"]["enabled"] is False
    assert config["generic_webhook"]["style"] == "text"
    assert config["generic_webhook"]["max_items"] == 8
    assert config["generic_webhook"]["retry_count"] == 3
    assert config["generic_webhook"]["timeout"] == 5.0
    assert config["email"]["enabled"] is False
    assert config["email"]["use_ssl"] is True

    # 亚秒级间隔可用于快速测试
    fast = {
        "monitor": {
            "check_interval": 0.05,
            "timeout": 0.2,
            "check_file_recheck_delay": "0.5s",
        }
    }
    assert ConfigManager.validate_config(fast) is True
    assert fast["monitor"]["check_interval"] == 0.05
    assert fast["monitor"]["timeout"] == 0.2
    assert fast["monitor"]["check_file_recheck_delay"] == 0.5

    bad = {"monitor": {"condition_mode": "xor"}}
    bad_snapshot = copy.deepcopy(bad)
    assert ConfigManager.validate_config(bad) is False
    assert bad == bad_snapshot


def test_app_registers_tasks_preview_and_legacy_routes(tmp_path, monkeypatch):
    application, _, _ = _create_temp_app(tmp_path, monkeypatch, PRIVATE_DEFAULT_CONFIG)
    rules = {rule.rule: rule for rule in application.url_map.iter_rules()}
    assert "/api/tasks" in rules
    assert "/api/tasks/<task_id>" in rules
    assert "/api/tasks/<task_id>/draft" in rules
    assert "/api/tasks/<task_id>/start" in rules
    assert "/api/tasks/<task_id>/stop" in rules
    assert "/api/tasks/<task_id>/trigger" in rules
    assert "/api/tasks/<task_id>/history" in rules
    assert "/api/tasks/preview" in rules
    assert "tasks" in application.blueprints
    assert "preview" in application.blueprints
    assert "config" in application.blueprints
    assert "monitor" in application.blueprints
    assert "trigger" in application.blueprints

    with application.test_client() as client:
        home = client.get("/")
        assert home.status_code == 200
        home_html = home.get_data(as_text=True)
        assert "TaskNya" in home_html
        if (Path(__file__).resolve().parent.parent / "app" / "templates" / "tasks.html").exists():
            assert "任务控制台" in home_html
        legacy = client.get("/legacy")
        assert legacy.status_code == 200
        assert "配置管理" in legacy.get_data(as_text=True)

        # 新任务服务活动时拒绝启动旧版默认监控
        application.monitor_state.set_conflict_checker(lambda: True)
        resp = client.post("/api/monitor/start")
        assert resp.status_code == 409
        assert "新任务服务" in resp.get_json()["message"]
        assert application.monitor_state.is_running() is False


def test_js_assets_support_wss_and_json_type_preservation(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parent.parent
    main_js = (root / "app" / "static" / "js" / "main.js").read_text(encoding="utf-8")
    assert "wss://" in main_js
    assert "window.location.protocol === 'https:'" in main_js
    index_html = (root / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    assert "json-field-row" in index_html
    assert "parseJsonFieldValue" in index_html
    assert "dataset.valueType" in index_html

    node = shutil.which("node")
    if not node:
        pytest.skip("未安装 node，跳过 JS 类型回归")

    application, _, _ = _create_temp_app(tmp_path, monkeypatch, PRIVATE_DEFAULT_CONFIG)
    with application.test_client() as client:
        html = client.get("/legacy").get_data(as_text=True)
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) >= 1

    stub = r"""
const __rows = [
  {dataset:{valueType:'string'}, querySelectorAll:()=>[{value:'project_name'},{value:'任务 A'}]},
  {dataset:{valueType:'number'}, querySelectorAll:()=>[{value:'max_items'},{value:'10'}]},
  {dataset:{valueType:'boolean'}, querySelectorAll:()=>[{value:'ok'},{value:'true'}]},
  {dataset:{valueType:'null'}, querySelectorAll:()=>[{value:'none'},{value:'null'}]},
  {dataset:{valueType:'json'}, querySelectorAll:()=>[{value:'nested'},{value:'{"a":1}'}]}
];
globalThis.document = {
  addEventListener: ()=>{},
  getElementById: ()=>null,
  querySelector: ()=>null,
  querySelectorAll: (sel)=> sel.includes('jsonFieldRows') ? __rows : []
};
"""
    harness = r"""
const parsed = JSON.parse(buildJsonFromFields());
console.log(JSON.stringify(parsed));
"""
    result = subprocess.run(
        [node, "-e", stub + "\n" + scripts[0] + "\n" + harness],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    parsed = json.loads(result.stdout.strip().splitlines()[-1])
    assert parsed == {
        "project_name": "任务 A",
        "max_items": 10,
        "ok": True,
        "none": None,
        "nested": {"a": 1},
    }
    assert isinstance(parsed["max_items"], int)
    assert isinstance(parsed["ok"], bool)
    assert isinstance(parsed["nested"], dict)
