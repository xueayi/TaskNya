# -*- coding: utf-8 -*-
"""文件稳定性检测、采样间隔、目录智能合并与报告整理配置测试。"""

import copy
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from core.config import ConfigManager, DEFAULT_CONFIG
from core.task_config import ensure_legacy_defaults, normalize_config, parse_seconds
from core.task_models import TaskValidationError


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def test_default_config_sampling_fields():
    monitor = DEFAULT_CONFIG["monitor"]
    assert monitor["check_interval"] == 60
    assert monitor["check_file_recheck_delay"] == 60
    assert monitor["check_directory_recheck_delay"] == 60
    assert monitor["check_file_sample_interval"] == 30
    assert monitor["check_directory_sample_interval"] == 30
    assert monitor["check_directory_merge_enabled"] is False
    assert monitor["check_directory_merge_quiet"] == 150
    assert monitor["check_directory_merge_max_wait"] == 600
    assert monitor["check_directory_merge_min_interval"] == 600
    assert monitor["check_directory_group_by_folder"] is False
    assert monitor["check_directory_fold_volumes"] is False
    assert monitor["check_directory_fold_min"] == 3


def test_normalize_config_fills_sampling_defaults_for_new_and_old_tasks():
    new_task = normalize_config({"monitor": {"check_directory_enabled": True}})
    new_monitor = new_task["monitor"]
    assert new_monitor["check_directory_recheck_delay"] == 60
    assert new_monitor["check_directory_sample_interval"] == 30
    assert new_monitor["check_file_sample_interval"] == 30
    assert new_monitor["check_directory_merge_enabled"] is False
    assert new_monitor["check_directory_merge_quiet"] == 150
    assert new_monitor["check_directory_merge_max_wait"] == 600
    assert new_monitor["check_directory_merge_min_interval"] == 600
    assert new_monitor["check_directory_group_by_folder"] is False
    assert new_monitor["check_directory_fold_volumes"] is False
    assert new_monitor["check_directory_fold_min"] == 3

    legacy_base = {
        "monitor": {
            "project_name": "旧任务",
            "check_directory_enabled": True,
            "check_directory_recheck_delay": 20,
        }
    }
    upgraded = normalize_config(
        {"monitor": {"check_directory_enabled": True}},
        base_config=legacy_base,
    )
    upgraded_monitor = upgraded["monitor"]
    assert upgraded_monitor["check_directory_recheck_delay"] == 20
    assert upgraded_monitor["check_directory_sample_interval"] == 30
    assert upgraded_monitor["check_directory_merge_enabled"] is False
    assert upgraded_monitor["check_directory_fold_min"] == 3


def test_seconds_fields_support_float_values_and_time_strings():
    config = normalize_config(
        {
            "monitor": {
                "check_file_recheck_delay": 1.5,
                "check_file_sample_interval": "0.5s",
                "check_directory_recheck_delay": "2.25s",
                "check_directory_sample_interval": 1.25,
                "check_directory_merge_enabled": "true",
                "check_directory_merge_quiet": 120.5,
                "check_directory_merge_max_wait": "300.25s",
                "check_directory_merge_min_interval": "150.75",
                "check_directory_group_by_folder": "1",
                "check_directory_fold_volumes": "yes",
                "check_directory_fold_min": "4",
            }
        }
    )
    monitor = config["monitor"]
    assert monitor["check_file_recheck_delay"] == pytest.approx(1.5)
    assert monitor["check_file_sample_interval"] == pytest.approx(0.5)
    assert monitor["check_directory_recheck_delay"] == pytest.approx(2.25)
    assert monitor["check_directory_sample_interval"] == pytest.approx(1.25)
    assert monitor["check_directory_merge_enabled"] is True
    assert monitor["check_directory_merge_quiet"] == pytest.approx(120.5)
    assert monitor["check_directory_merge_max_wait"] == pytest.approx(300.25)
    assert monitor["check_directory_merge_min_interval"] == pytest.approx(150.75)
    assert monitor["check_directory_group_by_folder"] is True
    assert monitor["check_directory_fold_volumes"] is True
    assert monitor["check_directory_fold_min"] == 4

    assert parse_seconds("1.5s") == pytest.approx(1.5)
    assert parse_seconds("2.25") == pytest.approx(2.25)
    assert parse_seconds(0.25) == pytest.approx(0.25)


def test_sampling_config_save_and_load_roundtrip(tmp_path):
    manager = ConfigManager(config_dir=str(tmp_path))
    config = normalize_config(
        {
            "monitor": {
                "check_directory_enabled": True,
                "check_directory_recheck_delay": 12.5,
                "check_directory_sample_interval": 3.5,
                "check_directory_merge_enabled": True,
                "check_directory_merge_quiet": 10.5,
                "check_directory_merge_max_wait": 30.25,
                "check_directory_merge_min_interval": 20.5,
                "check_directory_group_by_folder": True,
                "check_directory_fold_volumes": True,
                "check_directory_fold_min": 5,
            }
        }
    )
    assert manager.save_config(config, "sampling.yaml") is True
    loaded = manager.load_config(str(tmp_path / "sampling.yaml"))["monitor"]
    assert loaded["check_directory_recheck_delay"] == pytest.approx(12.5)
    assert loaded["check_directory_sample_interval"] == pytest.approx(3.5)
    assert loaded["check_directory_merge_quiet"] == pytest.approx(10.5)
    assert loaded["check_directory_merge_max_wait"] == pytest.approx(30.25)
    assert loaded["check_directory_merge_min_interval"] == pytest.approx(20.5)
    assert loaded["check_directory_fold_min"] == 5


@pytest.mark.parametrize(
    "monitor, expected",
    [
        ({"check_directory_merge_max_wait": 0}, "大于 0"),
        ({"check_directory_merge_max_wait": -1}, "不能为负数"),
        (
            {
                "check_directory_merge_quiet": 601,
                "check_directory_merge_max_wait": 600,
            },
            "check_directory_merge_quiet 不能大于 check_directory_merge_max_wait",
        ),
        (
            {
                "check_directory_merge_min_interval": 601,
                "check_directory_merge_max_wait": 600,
            },
            "check_directory_merge_min_interval 不能大于 check_directory_merge_max_wait",
        ),
        ({"check_directory_fold_min": 1}, "不能小于 2"),
        ({"check_directory_fold_min": 2.5}, "无法解析整数"),
        ({"check_directory_fold_min": "abc"}, "无法解析整数"),
        ({"check_directory_sample_interval": 0}, "大于 0"),
        ({"check_file_sample_interval": -0.5}, "不能为负数"),
    ],
)
def test_invalid_sampling_config_is_rejected(monitor, expected):
    payload = {"monitor": monitor}
    assert ConfigManager.validate_config(copy.deepcopy(payload)) is False
    with pytest.raises(TaskValidationError) as exc_info:
        normalize_config(payload)
    assert expected in str(exc_info.value)


def test_merge_relationship_boundaries_are_accepted():
    config = normalize_config(
        {
            "monitor": {
                "check_directory_recheck_delay": 0,
                "check_directory_sample_interval": 999,
                "check_directory_merge_enabled": True,
                "check_directory_merge_quiet": 600,
                "check_directory_merge_max_wait": 600,
                "check_directory_merge_min_interval": 600,
                "check_directory_fold_min": 2,
            }
        }
    )
    monitor = config["monitor"]
    assert monitor["check_directory_recheck_delay"] == 0
    assert monitor["check_directory_merge_quiet"] == pytest.approx(600)
    assert monitor["check_directory_merge_max_wait"] == pytest.approx(600)
    assert monitor["check_directory_merge_min_interval"] == pytest.approx(600)
    assert monitor["check_directory_fold_min"] == 2


def test_legacy_yaml_defaults_and_ensure_legacy_defaults(tmp_path):
    legacy_yaml = tmp_path / "legacy.yaml"
    legacy_yaml.write_text(
        yaml.safe_dump(
            {
                "monitor": {
                    "check_directory_enabled": True,
                    "project_name": "旧目录任务",
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    loaded = ConfigManager(config_dir=str(tmp_path)).load_config(str(legacy_yaml))
    monitor = loaded["monitor"]
    assert monitor["check_directory_recheck_delay"] == 20
    assert monitor["check_directory_sample_interval"] == 30
    assert monitor["check_file_sample_interval"] == 30
    assert monitor["check_directory_merge_enabled"] is False
    assert monitor["check_directory_merge_quiet"] == 150
    assert monitor["check_directory_merge_max_wait"] == 600
    assert monitor["check_directory_merge_min_interval"] == 600
    assert monitor["check_directory_group_by_folder"] is False
    assert monitor["check_directory_fold_volumes"] is False
    assert monitor["check_directory_fold_min"] == 3

    custom = {
        "monitor": {
            "check_directory_merge_enabled": True,
            "check_directory_merge_quiet": 45.5,
            "check_directory_fold_volumes": True,
            "check_directory_fold_min": 7,
        }
    }
    ensured = ensure_legacy_defaults(custom)["monitor"]
    assert ensured["check_directory_merge_enabled"] is True
    assert ensured["check_directory_merge_quiet"] == pytest.approx(45.5)
    assert ensured["check_directory_fold_volumes"] is True
    assert ensured["check_directory_fold_min"] == 7
    assert ensured["check_directory_sample_interval"] == 30
    assert ensured["check_directory_merge_max_wait"] == 600


def test_user_facing_copy_uses_stability_detection_terms():
    form_js = (ROOT / "app/static/js/tasks-form.js").read_text(encoding="utf-8")
    tasks_js = (ROOT / "app/static/js/tasks.js").read_text(encoding="utf-8")
    utils_js = (ROOT / "app/static/js/tasks-utils.js").read_text(encoding="utf-8")
    docs = (ROOT / "docs/task-upgrade.md").read_text(encoding="utf-8")

    for stale in ("二次确认", "二次检查"):
        assert stale not in form_js
        assert stale not in tasks_js
        assert stale not in utils_js
    assert "复核" not in tasks_js
    assert "文件稳定性检测" in form_js
    assert "文件稳定性检测" in tasks_js
    assert "稳定性检测" in utils_js

    for term in (
        "文件稳定性检测",
        "稳定时长",
        "采样间隔",
        "静默时长",
        "最长等待",
        "推送最小间隔",
        "分目录分组",
        "分卷折叠最低数量",
    ):
        assert term in docs
    for field in (
        "check_directory_sample_interval",
        "check_file_sample_interval",
        "check_directory_merge_enabled",
        "check_directory_merge_quiet",
        "check_directory_merge_max_wait",
        "check_directory_merge_min_interval",
        "check_directory_group_by_folder",
        "check_directory_fold_volumes",
        "check_directory_fold_min",
    ):
        assert field in docs
        assert field in form_js


def test_frontend_render_validation_and_conditional_controls():
    if not NODE:
        pytest.skip("需要 Node.js 执行前端交互测试")
    script = r"""
const fs = require('fs');
const vm = require('vm');
const root = process.argv[2];
const context = { window: null, console, document: {}, navigator: {} };
context.window = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync(root + '/app/static/js/tasks-utils.js', 'utf8'), context);
vm.runInContext(fs.readFileSync(root + '/app/static/js/tasks-form.js', 'utf8'), context);
const F = context.TaskNyaForm;

const config = F.createDefaultConfig('测试任务');
const expectedDefaults = {
  check_file_recheck_delay: 60,
  check_file_sample_interval: 30,
  check_directory_recheck_delay: 60,
  check_directory_sample_interval: 30,
  check_directory_merge_enabled: false,
  check_directory_merge_quiet: 150,
  check_directory_merge_max_wait: 600,
  check_directory_merge_min_interval: 600,
  check_directory_group_by_folder: false,
  check_directory_fold_volumes: false,
  check_directory_fold_min: 3
};
for (const key of Object.keys(expectedDefaults)) {
  if (config.monitor[key] !== expectedDefaults[key]) {
    throw new Error('bad default for ' + key + ': ' + config.monitor[key]);
  }
}

const container = { innerHTML: '' };
F.renderConfig(container, config, {
  openCards: { 'monitor-body-file': true, 'monitor-body-directory': true }
});
const html = container.innerHTML;
const requiredLabels = [
  '文件稳定性检测', '稳定时长', '采样间隔', '智能合并', '静默时长',
  '最长等待', '推送最小间隔', '分目录分组', '分卷折叠', '分卷折叠最低数量'
];
for (const label of requiredLabels) {
  if (!html.includes(label)) throw new Error('missing UI label: ' + label);
}
const requiredControls = [
  'monitor.check_file_recheck_delay',
  'monitor.check_file_sample_interval',
  'monitor.check_directory_recheck_delay',
  'monitor.check_directory_sample_interval',
  'monitor.check_directory_merge_enabled',
  'monitor.check_directory_merge_quiet',
  'monitor.check_directory_merge_max_wait',
  'monitor.check_directory_merge_min_interval',
  'monitor.check_directory_group_by_folder',
  'monitor.check_directory_fold_volumes',
  'monitor.check_directory_fold_min'
];
for (const path of requiredControls) {
  if (!html.includes('data-config="' + path + '"')) {
    throw new Error('missing control: ' + path);
  }
}
if (!html.includes('data-show-when-window="monitor.check_file_recheck_delay"') ||
    !html.includes('data-show-when-window="monitor.check_directory_recheck_delay"') ||
    !html.includes('data-show-when-checked="monitor.check_directory_merge_enabled"') ||
    !html.includes('data-show-when-checked="monitor.check_directory_fold_volumes"')) {
  throw new Error('missing conditional control markers');
}
for (const stale of ['二次确认', '二次检查']) {
  if (html.includes(stale)) throw new Error('stale copy: ' + stale);
}

function makeControl(path, value, options) {
  const opts = options || {};
  return {
    id: 'id-' + path.replace(/[^a-zA-Z0-9]/g, '-'),
    type: opts.type || 'number',
    value: String(value),
    checked: !!opts.checked,
    dataset: { config: path, type: opts.type === 'checkbox' ? undefined : 'number' }
  };
}
const controls = {};
function add(path, value, options) {
  controls[path] = makeControl(path, value, options);
  return controls[path];
}
add('monitor.check_file_recheck_delay', 0);
add('monitor.check_file_sample_interval', 30);
add('monitor.check_directory_recheck_delay', 60);
add('monitor.check_directory_sample_interval', 30);
add('monitor.check_directory_merge_enabled', false, { type: 'checkbox', checked: false });
add('monitor.check_directory_merge_quiet', 150);
add('monitor.check_directory_merge_max_wait', 600);
add('monitor.check_directory_merge_min_interval', 600);
add('monitor.check_directory_group_by_folder', false, { type: 'checkbox', checked: false });
add('monitor.check_directory_fold_volumes', false, { type: 'checkbox', checked: false });
add('monitor.check_directory_fold_min', 3);

const blocks = {
  fileWindow: {
    dataset: { showWhenWindow: 'monitor.check_file_recheck_delay' },
    hidden: false,
    querySelector: () => null
  },
  dirWindow: {
    dataset: { showWhenWindow: 'monitor.check_directory_recheck_delay' },
    hidden: false,
    querySelector: () => null
  },
  merge: {
    dataset: { showWhenChecked: 'monitor.check_directory_merge_enabled' },
    hidden: false,
    querySelector: () => null
  },
  fold: {
    dataset: { showWhenChecked: 'monitor.check_directory_fold_volumes' },
    hidden: false,
    querySelector: () => null
  }
};

const formRoot = {
  querySelector(selector) {
    if (selector === '#taskNameInput') return { value: '测试任务' };
    const match = selector.match(/^\[data-config="([^"]+)"\](:checked)?$/);
    if (!match) return null;
    const control = controls[match[1]] || null;
    if (match[2] && control && !control.checked) return null;
    return control;
  },
  querySelectorAll(selector) {
    if (selector === '[data-config]') return Object.values(controls);
    if (selector === '[data-show-when-window]') return [blocks.fileWindow, blocks.dirWindow];
    if (selector === '[data-show-when-checked]') return [blocks.merge, blocks.fold];
    return [];
  }
};

function readIssues() {
  return F.read(formRoot, F.createDefaultConfig('测试任务'), {}).issues.map(item => item.message);
}
function assertIssue(fragment) {
  const messages = readIssues();
  if (!messages.some(message => message.includes(fragment))) {
    throw new Error('missing issue ' + fragment + ', got: ' + JSON.stringify(messages));
  }
}

let result = F.read(formRoot, F.createDefaultConfig('测试任务'), {});
if (!result.valid) throw new Error('default config invalid: ' + JSON.stringify(result.issues));

controls['monitor.check_directory_merge_quiet'].value = '700';
assertIssue('静默时长不能大于最长等待');
controls['monitor.check_directory_merge_quiet'].value = '150';

controls['monitor.check_directory_merge_min_interval'].value = '700';
assertIssue('推送最小间隔不能大于最长等待');
controls['monitor.check_directory_merge_min_interval'].value = '600';

controls['monitor.check_directory_merge_max_wait'].value = '0';
assertIssue('最长等待需大于 0');
controls['monitor.check_directory_merge_max_wait'].value = '600';

controls['monitor.check_directory_fold_min'].value = '1.5';
assertIssue('分卷折叠最低数量需为整数');
controls['monitor.check_directory_fold_min'].value = '3';

controls['monitor.check_directory_sample_interval'].value = '0';
assertIssue('采样间隔需大于 0');
controls['monitor.check_directory_sample_interval'].value = '30';

F.syncLive(formRoot);
if (!blocks.fileWindow.hidden) throw new Error('file sample interval should hide when window is 0');
if (blocks.dirWindow.hidden) throw new Error('directory sample interval should show when window > 0');
if (!blocks.merge.hidden) throw new Error('merge options should hide when merge is disabled');
if (!blocks.fold.hidden) throw new Error('fold minimum should hide when fold is disabled');

controls['monitor.check_file_recheck_delay'].value = '10';
controls['monitor.check_directory_merge_enabled'].checked = true;
controls['monitor.check_directory_fold_volumes'].checked = true;
F.syncUI(formRoot);
if (blocks.fileWindow.hidden || blocks.merge.hidden || blocks.fold.hidden) {
  throw new Error('applicable controls should be visible after enabling');
}

controls['monitor.check_directory_merge_enabled'].checked = false;
blocks.merge.querySelector = selector => selector.includes('has-error') ? {} : null;
F.syncLive(formRoot);
if (blocks.merge.hidden) throw new Error('invalid hidden field should be revealed for correction');
console.log('sampling frontend ok');
"""
    result = subprocess.run(
        [NODE, "-", str(ROOT)],
        input=script,
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "sampling frontend ok" in result.stdout
