# -*- coding: utf-8 -*-
import copy

import yaml

from core.config.config_manager import ConfigManager
from core.config.defaults import DEFAULT_CONFIG
from core.task_migration import build_legacy_tasks
from core.task_models import STATUS_COMPLETED, STATUS_RUNNING
from core.task_runner import TaskRunner
from core.task_config import normalize_config


def _load_raw_yaml(tmp_path, raw_monitor):
    config_path = tmp_path / "legacy.yaml"
    with open(config_path, "w", encoding="utf-8") as f:
        yaml.safe_dump({"monitor": raw_monitor}, f, allow_unicode=True)
    return ConfigManager(str(tmp_path)).load_config(str(config_path))


def test_legacy_file_yaml_uses_old_zero_delay(tmp_path):
    config = _load_raw_yaml(tmp_path, {"check_file_enabled": True})
    assert config["monitor"]["check_file_recheck_delay"] == 0
    assert config["monitor"]["check_directory_recheck_delay"] == 60


def test_legacy_directory_yaml_uses_old_twenty_second_delay(tmp_path):
    config = _load_raw_yaml(tmp_path, {"check_directory_enabled": True})
    assert config["monitor"]["check_directory_recheck_delay"] == 20
    assert config["monitor"]["check_file_recheck_delay"] == 60


def test_legacy_both_enabled(tmp_path):
    config = _load_raw_yaml(
        tmp_path,
        {"check_file_enabled": True, "check_directory_enabled": True},
    )
    assert config["monitor"]["check_file_recheck_delay"] == 0
    assert config["monitor"]["check_directory_recheck_delay"] == 20


def test_explicit_delays_are_preserved(tmp_path):
    config = _load_raw_yaml(
        tmp_path,
        {
            "check_file_enabled": True,
            "check_file_recheck_delay": 15,
            "check_directory_enabled": True,
            "check_directory_recheck_delay": 0,
        },
    )
    assert config["monitor"]["check_file_recheck_delay"] == 15
    assert config["monitor"]["check_directory_recheck_delay"] == 0


def test_default_config_and_new_task_keep_sixty_seconds():
    assert DEFAULT_CONFIG["monitor"]["check_file_recheck_delay"] == 60
    assert DEFAULT_CONFIG["monitor"]["check_directory_recheck_delay"] == 60

    new_file = normalize_config({"monitor": {"check_file_enabled": True}})
    assert new_file["monitor"]["check_file_recheck_delay"] == 60

    new_directory = normalize_config({"monitor": {"check_directory_enabled": True}})
    assert new_directory["monitor"]["check_directory_recheck_delay"] == 60


def _migrated_monitor(raw_monitor):
    tasks = build_legacy_tasks({"monitor": raw_monitor})
    assert len(tasks) == 1
    return tasks[0].config["monitor"]


def test_migrated_yaml_uses_old_delays_when_missing():
    file_only = _migrated_monitor({"check_file_enabled": True})
    assert file_only["check_file_recheck_delay"] == 0
    assert file_only["check_directory_recheck_delay"] == 60

    directory_only = _migrated_monitor({"check_directory_enabled": True})
    assert directory_only["check_file_recheck_delay"] == 60
    assert directory_only["check_directory_recheck_delay"] == 20

    both = _migrated_monitor(
        {"check_file_enabled": True, "check_directory_enabled": True}
    )
    assert both["check_file_recheck_delay"] == 0
    assert both["check_directory_recheck_delay"] == 20


def test_migrated_yaml_preserves_explicit_delays():
    monitor = _migrated_monitor(
        {
            "check_file_enabled": True,
            "check_file_recheck_delay": 15,
            "check_directory_enabled": True,
            "check_directory_recheck_delay": 0,
        }
    )
    assert monitor["check_file_recheck_delay"] == 15
    assert monitor["check_directory_recheck_delay"] == 0


def test_migrated_extra_card_uses_old_delays_when_missing():
    tasks = build_legacy_tasks(
        {
            "monitor": {
                "check_file_enabled": True,
                "check_file_enabled__2": True,
                "check_directory_enabled__2": True,
                "check_directory_continuous_mode__2": True,
            }
        }
    )
    assert len(tasks) == 2
    extra = tasks[1].config["monitor"]
    assert extra["check_file_recheck_delay"] == 0
    assert extra["check_directory_recheck_delay"] == 20


class _StubService:
    def __init__(self, config):
        self.config = config
        self.updates = []
        self.triggers = []

    def get_runner_config(self, task_id, generation):
        return self.config

    def is_generation_active(self, task_id, generation):
        return True

    def get_task_name(self, task_id):
        return "混合任务"

    def record_detection_trigger(self, *args):
        self.triggers.append(args)
        return len(self.triggers)

    def enqueue_notification(self, **kwargs):
        pass

    def update_runtime(self, task_id, generation, **fields):
        self.updates.append(fields)


class _FileMonitor:
    name = "文件监控"


class _DirectoryMonitor:
    name = "目录监控"


def _run_trigger(config, monitor):
    service = _StubService(config)
    runner = TaskRunner(service, "default", 1, None, config, "混合任务")
    file_monitor = _FileMonitor()
    directory_monitor = _DirectoryMonitor()
    result = runner._process_cycle_results(
        [(monitor, (True, monitor.name + "检测", "detail"))],
        [file_monitor, directory_monitor],
        [file_monitor, directory_monitor],
        config,
        False,
    )
    return service, result


def test_migrated_mixed_monitors_only_continue_on_directory_trigger():
    task = build_legacy_tasks(
        {
            "monitor": {
                "check_file_enabled": True,
                "check_directory_enabled": True,
            }
        }
    )[0]
    config = copy.deepcopy(task.config)
    config["monitor"]["check_file_recheck_delay"] = 0
    config["monitor"]["check_directory_recheck_delay"] = 0
    assert config["monitor"]["continuous_mode"] is True

    file_service, file_result = _run_trigger(config, _FileMonitor())
    assert file_result == (False, True)
    assert file_service.updates[-1]["status"] == STATUS_COMPLETED

    directory_service, directory_result = _run_trigger(config, _DirectoryMonitor())
    assert directory_result == (False, False)
    assert directory_service.updates[-1]["status"] == STATUS_RUNNING


def test_new_task_continuous_mode_still_continues_on_file_trigger():
    config = normalize_config(
        {
            "monitor": {
                "check_file_enabled": True,
                "check_file_recheck_delay": 0,
                "continuous_mode": True,
            }
        }
    )
    service, result = _run_trigger(config, _FileMonitor())
    assert result == (False, False)
    assert service.updates[-1]["status"] == STATUS_RUNNING
