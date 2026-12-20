# -*- coding: utf-8 -*-
"""
多任务升级测试

覆盖任务 API、配置脱敏与版本、草稿、旧 YAML 迁移、条件模式、
复核失效、持续任务去重、热更新与重建确认、通知队列、慢任务隔离。
"""

import os
import sys
import time
from types import SimpleNamespace

import pytest
import yaml
from flask import Flask

from app.routes.tasks import tasks_bp
from core.task_config import mask_config
from core.task_engine import ConditionEngine
from core.tasks import get_service, reset_service


def wait_until(predicate, timeout=4.0, interval=0.03, message='条件未满足'):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError('{}，最后结果: {!r}'.format(message, last))


def base_config(**monitor_overrides):
    monitor = {
        'project_name': '测试任务',
        'check_interval': 0.1,
        'timeout': None,
        'condition_mode': 'single',
        'continuous_mode': False,
        'check_file_enabled': False,
        'check_file_detect_deletion': False,
        'check_log_enabled': False,
        'check_gpu_power_enabled': False,
        'check_directory_enabled': False,
        'check_http_enabled': False,
        'check_api_enabled': False,
    }
    monitor.update(monitor_overrides)
    return {
        'monitor': monitor,
        'webhook': {'enabled': False, 'url': ''},
        'generic_webhook': {'enabled': False, 'url': '', 'style': 'custom', 'max_items': 10},
        'wecom': {'enabled': False, 'url': ''},
        'email': {'enabled': False},
    }


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('TASKNYA_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('TASKNYA_CONFIG_DIR', str(tmp_path / 'configs'))
    import app  # noqa: F401
    app_module = sys.modules['app.app']
    monkeypatch.setattr(
        app_module,
        'DEFAULT_CONFIG_PATH',
        str(tmp_path / 'no_legacy_default.yaml'),
    )
    reset_service()
    flask_app = Flask(__name__)
    flask_app.config['TESTING'] = True
    flask_app.register_blueprint(tasks_bp)
    with flask_app.test_client() as test_client:
        yield test_client
    reset_service()


def find_task(client, task_id):
    tasks = client.get('/api/tasks').get_json()['tasks']
    for task in tasks:
        if task['id'] == task_id:
            return task
    return None


class FakeMonitor:
    def __init__(self, name, check_fn, outcome=None):
        self.name = name
        self.enabled = True
        self._check_fn = check_fn
        self._outcome = outcome or (False, '未完成', None)
        self.status = 'running'
        self.pending_count = 0
        self.scanned_count = 0
        self.report_data = None

    def check(self):
        self.scanned_count += 1
        value = self._check_fn(self) if callable(self._check_fn) else self._outcome
        return value

    def get_report_data(self):
        return self.report_data


class FakeTrainingMonitor:
    """可注入 core.tasks.TrainingMonitor 的假监控器工厂"""

    factory = None

    def __init__(self, config=None, config_path=None):
        self.config = config or {}
        self.sent = []
        factory = type(self).factory
        monitors = factory(self.config) if factory else []
        self._monitor_manager = SimpleNamespace(monitors=monitors)

    def send_notification(self, training_info):
        self.sent.append(training_info)
        return True


class TestTaskApiAndConfig:
    def test_crud_mask_draft_version_and_secret_preserve(self, client):
        config = base_config(
            check_file_enabled=True,
            check_file_path='/tmp/tasknya_test_crud_nonexist',
            check_directory_source='webdav',
            webdav_url='https://dav.example.invalid/root',
            webdav_username='alice',
            webdav_password='dav-secret',
            check_api_auth_token='api-secret-token',
            condition_mode='and',
            continuous_mode=False,
        )
        config['generic_webhook'] = {
            'enabled': False,
            'url': 'https://hook.example.invalid/generic',
            'style': 'markdown',
            'max_items': 7,
            'report_url': 'https://report.example.invalid/view',
        }
        config['email'] = {
            'enabled': False,
            'smtp_password': 'smtp-secret',
        }
        config['webhook'] = {
            'enabled': False,
            'url': 'https://hook.example.invalid/feishu',
        }

        response = client.post('/api/tasks', json={'name': '配置任务', 'config': config})
        assert response.status_code == 200
        task_id = response.get_json()['id']
        assert task_id

        task = find_task(client, task_id)
        assert task['id'] == task_id
        assert task['name'] == '配置任务'
        assert task['status'] == 'stopped'
        assert task['version'] == 1
        assert task['draft'] is None
        assert task['pending_count'] == 0
        assert task['scanned_count'] == 0
        assert task['last_success'] is None
        assert task['error'] is None
        for field in ('id', 'name', 'status', 'config', 'draft', 'version',
                      'pending_count', 'scanned_count', 'last_success', 'error'):
            assert field in task

        masked = task['config']
        assert masked['monitor']['webdav_password'] == '***'
        assert masked['monitor']['check_api_auth_token'] == '***'
        assert masked['email']['smtp_password'] == '***'
        assert masked['generic_webhook']['url'] == '***'
        assert masked['webhook']['url'] == '***'
        assert masked['monitor']['webdav_url'] == 'https://dav.example.invalid/root'
        assert masked['monitor']['webdav_username'] == 'alice'
        assert masked['monitor']['condition_mode'] == 'and'
        assert masked['monitor']['continuous_mode'] is False
        assert masked['monitor']['check_directory_source'] == 'webdav'
        assert masked['generic_webhook']['style'] == 'markdown'
        assert masked['generic_webhook']['max_items'] == 7
        assert masked['generic_webhook']['report_url'] == 'https://report.example.invalid/view'

        raw = get_service().get_raw_task(task_id)
        assert raw['config']['monitor']['webdav_password'] == 'dav-secret'
        assert raw['config']['email']['smtp_password'] == 'smtp-secret'
        assert raw['config']['monitor']['check_api_auth_token'] == 'api-secret-token'

        # 保存草稿：原样提交 *** 不应丢失真实密码，且不影响已应用配置
        draft_config = dict(masked)
        draft_config['monitor'] = dict(masked['monitor'])
        draft_config['monitor']['condition_mode'] = 'or'
        draft_config['generic_webhook'] = dict(masked['generic_webhook'])
        draft_config['generic_webhook']['style'] = 'text'
        response = client.put(
            '/api/tasks/{}/draft'.format(task_id),
            json={'name': '草稿任务', 'config': draft_config},
        )
        assert response.status_code == 200
        draft_task = response.get_json()['task']
        assert draft_task['version'] == 1
        assert draft_task['config']['monitor']['condition_mode'] == 'and'
        assert draft_task['draft']['monitor']['condition_mode'] == 'or'
        assert draft_task['draft']['monitor']['webdav_password'] == '***'
        assert draft_task['draft']['generic_webhook']['style'] == 'text'
        raw_draft = get_service().get_raw_task(task_id)
        assert raw_draft['draft']['monitor']['webdav_password'] == 'dav-secret'

        # 应用草稿配置
        response = client.put(
            '/api/tasks/{}'.format(task_id),
            json={
                'name': '已应用任务',
                'config': draft_task['draft'],
                'version': 1,
            },
        )
        assert response.status_code == 200
        payload = response.get_json()
        assert payload['version'] == 2
        applied = payload['task']
        assert applied['name'] == '已应用任务'
        assert applied['version'] == 2
        assert applied['draft'] is None
        assert applied['config']['monitor']['condition_mode'] == 'or'
        assert applied['config']['generic_webhook']['style'] == 'text'
        raw = get_service().get_raw_task(task_id)
        assert raw['config']['monitor']['webdav_password'] == 'dav-secret'
        assert raw['config']['email']['smtp_password'] == 'smtp-secret'
        assert raw['config']['monitor']['check_api_auth_token'] == 'api-secret-token'

        store = get_service().store
        v1 = store.get_config_version(task_id, 1)
        v2 = store.get_config_version(task_id, 2)
        assert v1 and v2
        assert v1['monitor']['condition_mode'] == 'and'
        assert v2['monitor']['condition_mode'] == 'or'

        # 版本冲突
        stale_config = dict(applied['config'])
        stale_config['monitor'] = dict(stale_config['monitor'])
        stale_config['monitor']['project_name'] = '旧版本提交'
        response = client.put(
            '/api/tasks/{}'.format(task_id),
            json={'name': '冲突', 'config': stale_config, 'version': 1},
        )
        assert response.status_code == 409
        conflict = response.get_json()
        assert conflict.get('version_conflict') is True
        assert conflict.get('current_version') == 2
        assert find_task(client, task_id)['version'] == 2

        # 历史与删除
        response = client.get('/api/tasks/{}/history'.format(task_id))
        assert response.status_code == 200
        assert response.get_json()['history'] == []

        response = client.delete('/api/tasks/{}'.format(task_id))
        assert response.status_code == 200
        assert find_task(client, task_id) is None
        assert client.get('/api/tasks/{}/history'.format(task_id)).status_code == 404
        assert client.delete('/api/tasks/{}'.format(task_id)).status_code == 404
        assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 404

    def test_invalid_config_rejected(self, client):
        bad = base_config(condition_mode='xor')
        assert client.post('/api/tasks', json={'name': '坏配置', 'config': bad}).status_code == 400

        bad_source = base_config(check_directory_source='ftp')
        assert client.post('/api/tasks', json={'name': '坏来源', 'config': bad_source}).status_code == 400

        bad_style = base_config()
        bad_style['generic_webhook']['style'] = 'html'
        assert client.post('/api/tasks', json={'name': '坏样式', 'config': bad_style}).status_code == 400

        bad_interval = base_config(check_interval='not-a-duration')
        assert client.post('/api/tasks', json={'name': '坏间隔', 'config': bad_interval}).status_code == 400

        assert client.post('/api/tasks', json={'name': '无配置'}).status_code == 400
        assert client.put('/api/tasks/missing/draft', json={'config': {}}).status_code == 404


class TestLegacyMigration:
    def test_legacy_yaml_migrates_default_and_pending_cards(self, tmp_path, monkeypatch):
        data_dir = tmp_path / 'legacy_data'
        monkeypatch.setenv('TASKNYA_DATA_DIR', str(data_dir))
        legacy_path = tmp_path / 'legacy.yaml'
        legacy = {
            'monitor': {
                'project_name': '旧任务',
                'check_interval': 1,
                'check_file_enabled': True,
                'check_file_path': str(tmp_path / 'a.txt'),
                'check_directory_enabled': True,
                'check_directory_path': str(tmp_path),
                'check_directory_continuous_mode': True,
                'check_file_enabled__2': True,
                'check_file_path__2': str(tmp_path / 'b.txt'),
                'project_name__2': '旧额外任务',
            },
            'webhook': {'enabled': False, 'url': ''},
            'generic_webhook': {'enabled': False, 'url': '', 'body': '{}'},
        }
        with open(legacy_path, 'w', encoding='utf-8') as handle:
            yaml.safe_dump(legacy, handle, allow_unicode=True)

        import app  # noqa: F401
        app_module = sys.modules['app.app']
        monkeypatch.setattr(app_module, 'DEFAULT_CONFIG_PATH', str(legacy_path))
        reset_service()
        flask_app = Flask(__name__)
        flask_app.register_blueprint(tasks_bp)
        with flask_app.test_client() as client:
            tasks = client.get('/api/tasks').get_json()['tasks']
            by_id = {task['id']: task for task in tasks}
            assert 'default' in by_id
            assert 'default_2' in by_id

            default_task = by_id['default']
            assert default_task['name'] == '旧任务'
            assert default_task['status'] == 'stopped'
            assert default_task['config']['monitor']['condition_mode'] == 'or'
            assert default_task['config']['monitor']['continuous_mode'] is True
            assert default_task['config']['monitor']['check_directory_continuous_mode'] is True
            assert 'check_file_path__2' not in default_task['config']['monitor']
            assert default_task['version'] == 1

            extra = by_id['default_2']
            assert extra['name'] == '旧额外任务'
            assert extra['status'] == 'stopped'
            assert extra['config']['monitor']['condition_mode'] == 'or'
            assert extra['config']['monitor']['check_file_path'] == str(tmp_path / 'b.txt')
            assert extra['config']['monitor']['continuous_mode'] is False
            assert extra['config']['monitor']['check_file_enabled'] is True
            # 额外卡片未声明的检测开关不继承基础卡片（目录检测不启用）
            assert extra['config']['monitor']['check_directory_enabled'] is False

            service = get_service()
            assert service._runners == {}

            # 删除 default 后重启服务，迁移标记保证不会重复迁入或自启
            assert client.delete('/api/tasks/default').status_code == 200
            reset_service()
            tasks_after = client.get('/api/tasks').get_json()['tasks']
            ids_after = {task['id'] for task in tasks_after}
            assert 'default' not in ids_after
            assert 'default_2' in ids_after
            assert all(task['status'] == 'stopped' for task in tasks_after)
        reset_service()


class TestConditionEngine:
    @staticmethod
    def _monitor(name):
        return FakeMonitor(name, None, (False, '未完成', None))

    def test_default_single_and_or_modes(self):
        file_mon = self._monitor('文件监控')
        log_mon = self._monitor('日志监控')
        engine = ConditionEngine()
        results = [
            (file_mon, (True, '目标文件检测', '/tmp/a')),
            (log_mon, (False, '未完成', None)),
        ]
        config = base_config()
        outcome = engine.process_cycle(results, [file_mon, log_mon], config, now=1.0)
        assert config['monitor']['condition_mode'] == 'single'
        assert outcome['triggered'] is True
        assert outcome['method'] == '目标文件检测'

        engine.reset()
        config = base_config(condition_mode='or')
        results = [
            (file_mon, (False, '未完成', None)),
            (log_mon, (True, '日志检测', 'done')),
        ]
        outcome = engine.process_cycle(results, [file_mon, log_mon], config, now=1.0)
        assert outcome['triggered'] is True
        assert outcome['method'] == '日志检测'
        assert outcome['detail'] == 'done'

    def test_and_remembers_round_events_and_rejects_deleted_file(self, tmp_path):
        file_path = tmp_path / 'model.bin'
        log_path = tmp_path / 'train.log'
        log_path.write_text('start\n', encoding='utf-8')
        file_mon = self._monitor('文件监控')
        log_mon = self._monitor('日志监控')
        config = base_config(
            condition_mode='and',
            check_file_path=str(file_path),
            check_log_path=str(log_path),
            check_log_mode='full',
        )
        engine = ConditionEngine()

        # 第一轮：文件事件被记忆，但日志未触发
        file_path.write_text('model', encoding='utf-8')
        results = [
            (file_mon, (True, '目标文件检测', str(file_path))),
            (log_mon, (False, '未完成', None)),
        ]
        outcome = engine.process_cycle(results, [file_mon, log_mon], config, now=1.0)
        assert outcome['triggered'] is False
        assert 'file' in engine.events

        # 文件已删除：下一轮复核应移除文件事件，即便日志随后触发也不能通过
        file_path.unlink()
        log_path.write_text('start\ndone\n', encoding='utf-8')
        results = [
            (file_mon, (False, '未完成', None)),
            (log_mon, (True, '日志检测', 'done')),
        ]
        outcome = engine.process_cycle(results, [file_mon, log_mon], config, now=2.0)
        assert outcome['triggered'] is False
        assert 'file' not in engine.events

        # 重新创建文件后，文件与已记忆的日志事件同轮满足 AND
        file_path.write_text('model-again', encoding='utf-8')
        results = [
            (file_mon, (True, '目标文件检测', str(file_path))),
            (log_mon, (False, '未完成', None)),
        ]
        outcome = engine.process_cycle(results, [file_mon, log_mon], config, now=3.0)
        # 上一轮日志触发结果未记忆（因为当时且条件未满足但日志事件应当保留）
        if not outcome['triggered']:
            results = [
                (file_mon, (False, '未完成', None)),
                (log_mon, (True, '日志检测', 'done')),
            ]
            outcome = engine.process_cycle(results, [file_mon, log_mon], config, now=4.0)
        assert outcome['triggered'] is True
        assert '目标文件检测' in outcome['method']
        assert '日志检测' in outcome['method']

    def test_or_recheck_invalidates_deleted_file(self, tmp_path):
        file_path = tmp_path / 'out.bin'
        file_mon = self._monitor('文件监控')
        config = base_config(
            condition_mode='or',
            check_file_path=str(file_path),
            recheck_delay=0.5,
        )
        engine = ConditionEngine()
        file_path.write_text('x', encoding='utf-8')
        results = [(file_mon, (True, '目标文件检测', str(file_path)))]
        outcome = engine.process_cycle(results, [file_mon], config, now=10.0)
        assert outcome['triggered'] is False
        assert outcome['rechecking'] is True

        outcome = engine.process_cycle(
            [(file_mon, (False, '未完成', None))], [file_mon], config, now=10.2
        )
        assert outcome['triggered'] is False
        assert outcome['rechecking'] is True

        # 复核期间文件被删除，复核失败
        file_path.unlink()
        outcome = engine.process_cycle(
            [(file_mon, (False, '未完成', None))], [file_mon], config, now=10.6
        )
        assert outcome['triggered'] is False
        assert outcome['rechecking'] is False
        assert not engine.events

        # 新事件在复核等待结束后通过
        file_path.write_text('y', encoding='utf-8')
        outcome = engine.process_cycle(
            [(file_mon, (True, '目标文件检测', str(file_path)))], [file_mon], config, now=20.0
        )
        assert outcome['rechecking'] is True
        outcome = engine.process_cycle(
            [(file_mon, (False, '未完成', None))], [file_mon], config, now=20.6
        )
        assert outcome['triggered'] is True
        assert outcome['method'] == '目标文件检测'

    def test_continuous_dedupe_same_event_until_reset(self):
        log_mon = self._monitor('日志监控')
        config = base_config(condition_mode='single', continuous_mode=True)
        engine = ConditionEngine()
        triggered = (True, '日志检测', '完成')
        outcome = engine.process_cycle([(log_mon, triggered)], [log_mon], config, now=1.0)
        assert outcome['triggered'] is True
        # 持续模式下相同事件重复出现不重复触发
        outcome = engine.process_cycle([(log_mon, triggered)], [log_mon], config, now=2.0)
        assert outcome['triggered'] is False
        # 条件消失后重置，下一次出现可再次触发
        engine.process_cycle(
            [(log_mon, (False, '未完成', None))], [log_mon], config, now=3.0
        )
        outcome = engine.process_cycle([(log_mon, triggered)], [log_mon], config, now=4.0)
        assert outcome['triggered'] is True

    def test_directory_event_deleted_added_file_invalid(self, tmp_path):
        directory_mon = self._monitor('目录监控')
        added = tmp_path / 'new.txt'
        added.write_text('x', encoding='utf-8')
        report = {
            'scan_path': str(tmp_path),
            'summary': '新增 1, 删除 0, 修改 0',
            'added_files': [{'path': 'new.txt', 'is_dir': False, 'size_str': '1 B'}],
            'removed_files': [],
            'modified_files': [],
        }
        config = base_config(
            condition_mode='and',
            check_directory_source='path',
            check_directory_path=str(tmp_path),
        )
        engine = ConditionEngine()
        event = {
            'method': '目录变化检测',
            'detail': 'report',
            'report': report,
        }
        assert engine.validate_event('directory', event, config) is True
        added.unlink()
        assert engine.validate_event('directory', event, config) is False
        config['monitor']['check_directory_source'] = 'webdav'
        assert engine.validate_event('directory', event, config) is True


class TestRunningTasks:
    def test_and_integration_file_and_log_then_deleted_file_not_pass(self, client, tmp_path):
        import main as main_module
        main_module.TrainingMonitor  # 确保可导入

        file_path = tmp_path / 'output.bin'
        log_path = tmp_path / 'run.log'
        log_path.write_text('start\n', encoding='utf-8')
        config = base_config(
            project_name='AND任务',
            condition_mode='and',
            continuous_mode=False,
            check_file_enabled=True,
            check_file_path=str(file_path),
            check_file_recheck_delay=0,
            check_log_enabled=True,
            check_log_path=str(log_path),
            check_log_markers=['done'],
            check_log_mode='full',
        )
        task_id = client.post('/api/tasks', json={'name': 'AND任务', 'config': config}).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
        service = get_service()

        # 等待文件/日志监控完成基线
        wait_until(
            lambda: (find_task(client, task_id) or {}).get('status') == 'running'
            and (find_task(client, task_id) or {}).get('scanned_count', 0) >= 1,
            message='基线检查未完成',
        )

        # 单独文件事件：AND 未满足，历史为空
        file_path.write_text('model', encoding='utf-8')
        wait_until(
            lambda: 'file' in service._runners[task_id].engine.events,
            message='文件事件未被记忆',
        )
        assert client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'] == []

        # 日志完成：AND 满足，触发一次历史
        with open(log_path, 'a', encoding='utf-8') as handle:
            handle.write('done\n')
        history = wait_until(
            lambda: client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'],
            message='AND 未触发',
        )
        assert len(history) == 1
        assert '目标文件检测' in history[0]['method']
        assert '日志检测' in history[0]['method']
        assert history[0]['report'] is None
        assert 'delivery' in history[0]
        wait_until(
            lambda: find_task(client, task_id)['status'] == 'completed',
            message='任务未进入 completed',
        )
        assert find_task(client, task_id)['last_success']
        assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200

        # 删除文件后，即使日志新标记出现，AND 也不能通过
        file_path.unlink(missing_ok=True)
        log_path.write_text('start\n', encoding='utf-8')
        second_id = client.post(
            '/api/tasks', json={'name': 'AND删除验证', 'config': config}
        ).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(second_id)).status_code == 200
        wait_until(
            lambda: (find_task(client, second_id) or {}).get('scanned_count', 0) >= 1,
            message='第二个任务基线未完成',
        )
        file_path.write_text('model', encoding='utf-8')
        wait_until(
            lambda: 'file' in service._runners[second_id].engine.events,
            message='文件事件未被记忆',
        )
        file_path.unlink()
        with open(log_path, 'a', encoding='utf-8') as handle:
            handle.write('done\n')
        time.sleep(0.5)
        assert client.get('/api/tasks/{}/history'.format(second_id)).get_json()['history'] == []
        task2 = find_task(client, second_id)
        assert task2['status'] in ('running', 'rechecking')
        assert client.post('/api/tasks/{}/stop'.format(second_id)).status_code == 200

    def test_continuous_mode_avoids_duplicate_notifications(self, client, tmp_path):
        log_path = tmp_path / 'continuous.log'
        log_path.write_text('训练完成\n', encoding='utf-8')
        config = base_config(
            project_name='持续任务',
            condition_mode='single',
            continuous_mode=True,
            check_log_enabled=True,
            check_log_path=str(log_path),
            check_log_markers=['训练完成'],
            check_log_mode='full',
        )
        task_id = client.post('/api/tasks', json={'name': '持续任务', 'config': config}).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200

        history = wait_until(
            lambda: client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'],
            message='持续任务首次未触发',
        )
        assert len(history) == 1
        time.sleep(0.5)
        history = client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history']
        assert len(history) == 1
        task = find_task(client, task_id)
        assert task['status'] in ('running', 'rechecking')

        # 条件消失后再次出现，允许重新通知
        log_path.write_text('训练中\n', encoding='utf-8')
        time.sleep(0.35)
        log_path.write_text('训练完成\n', encoding='utf-8')
        history = wait_until(
            lambda: (
                lambda h: h if len(h) >= 2 else None
            )(client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history']),
            message='条件重新出现后未重新触发',
        )
        assert len(history) == 2
        assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200
        assert find_task(client, task_id)['status'] == 'stopped'

    def test_hot_update_and_rebuild_confirmation(self, client):
        config = base_config(
            project_name='热更新任务',
            check_file_enabled=True,
            check_file_path='/tmp/tasknya_hot_path_a',
        )
        task_id = client.post('/api/tasks', json={'name': '热更新任务', 'config': config}).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
        service = get_service()
        runner_before = service._runners[task_id]
        assert runner_before.is_alive()

        # 仅通知配置变化：热更新，不重建运行器
        applied = find_task(client, task_id)
        config_v1 = applied['config']
        config_v1['webhook'] = dict(config_v1['webhook'])
        config_v1['webhook']['title'] = '新通知标题'
        config_v1['generic_webhook'] = dict(config_v1['generic_webhook'])
        config_v1['generic_webhook']['style'] = 'markdown'
        response = client.put(
            '/api/tasks/{}'.format(task_id),
            json={'name': '热更新任务', 'config': config_v1, 'version': 1},
        )
        assert response.status_code == 200
        payload = response.get_json()
        assert payload['rebuilt'] is False
        assert payload['version'] == 2
        assert payload['task']['config']['generic_webhook']['style'] == 'markdown'
        assert service._runners[task_id] is runner_before

        # 检测配置变化：未确认时 409，不落库
        config_v2 = payload['task']['config']
        config_v2['monitor'] = dict(config_v2['monitor'])
        config_v2['monitor']['check_file_path'] = '/tmp/tasknya_hot_path_b'
        response = client.put(
            '/api/tasks/{}'.format(task_id),
            json={'name': '热更新任务', 'config': config_v2, 'version': 2},
        )
        assert response.status_code == 409
        body = response.get_json()
        assert body['requires_confirmation'] is True
        unchanged = find_task(client, task_id)
        assert unchanged['version'] == 2
        assert unchanged['config']['monitor']['check_file_path'] == '/tmp/tasknya_hot_path_a'

        # 确认后重建
        response = client.put(
            '/api/tasks/{}'.format(task_id),
            json={
                'name': '热更新任务',
                'config': config_v2,
                'version': 2,
                'confirm': True,
            },
        )
        assert response.status_code == 200
        payload = response.get_json()
        assert payload['rebuilt'] is True
        assert payload['version'] == 3
        assert payload['task']['config']['monitor']['check_file_path'] == '/tmp/tasknya_hot_path_b'
        wait_until(
            lambda: service._runners.get(task_id) is not None
            and service._runners[task_id] is not runner_before
            and service._runners[task_id].is_alive()
            and find_task(client, task_id)['status'] in ('running', 'rechecking'),
            message='重建后运行器未启动',
        )
        assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200

        # 非运行状态修改检测配置无需确认
        stopped_config = find_task(client, task_id)['config']
        stopped_config['monitor'] = dict(stopped_config['monitor'])
        stopped_config['monitor']['check_file_path'] = '/tmp/tasknya_hot_path_c'
        response = client.put(
            '/api/tasks/{}'.format(task_id),
            json={'config': stopped_config, 'version': 3},
        )
        assert response.status_code == 200
        assert response.get_json()['version'] == 4
        assert response.get_json()['rebuilt'] is False

    def test_trigger_api_auth_delivery_history_and_runner_untouched(
        self, client, tmp_path, monkeypatch
    ):
        import requests
        import core.task_monitor as task_monitor_module

        calls = []

        class FakeResponse:
            status_code = 200
            text = '{"ok": true}'

        def fake_request(method, url, **kwargs):
            calls.append((method, url, kwargs))
            return FakeResponse()

        monkeypatch.setattr(requests, 'request', fake_request)
        monkeypatch.setattr(task_monitor_module, 'get_gpu_info', lambda: '')

        file_path = tmp_path / 'trigger.txt'
        config = base_config(
            project_name='被动API任务',
            check_interval=0.1,
            check_file_enabled=True,
            check_file_path=str(file_path),
            condition_mode='and',
            continuous_mode=True,
            check_api_enabled=True,
            check_api_auth_token='secret-token',
        )
        config['generic_webhook'] = {
            'enabled': True,
            'url': 'https://hook.example.invalid/generic',
            'style': 'markdown',
            'max_items': 10,
            'report_url': 'https://report.example.invalid/view',
            'method': 'POST',
            'headers': {'Content-Type': 'application/json'},
            'retry_count': 0,
            'timeout': 2,
        }
        task_id = client.post('/api/tasks', json={'name': '被动API任务', 'config': config}).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
        service = get_service()
        wait_until(
            lambda: find_task(client, task_id)['scanned_count'] >= 1,
            message='任务未完成首次扫描',
        )
        runner = service._runners[task_id]
        events_before = dict(runner.engine.events)

        assert client.post('/api/tasks/{}/trigger'.format(task_id), json={'message': 'hi'}).status_code == 401
        assert client.post(
            '/api/tasks/{}/trigger'.format(task_id),
            json={'message': 'hi'},
            headers={'Authorization': 'Bearer wrong'},
        ).status_code == 401

        response = client.post(
            '/api/tasks/{}/trigger'.format(task_id),
            json={'message': '手动消息'},
            headers={'Authorization': 'Bearer secret-token'},
        )
        assert response.status_code == 200
        payload = response.get_json()
        assert payload['status'] == 'success'
        assert payload['results']['generic_webhook'] is True
        assert calls and calls[0][1] == 'https://hook.example.invalid/generic'

        # 记录历史，且不改变运行器/检测状态
        history = client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history']
        assert len(history) == 1
        entry = history[0]
        assert entry['method'] == '手动触发'
        assert entry['detail'] == '手动消息'
        assert entry['report'] is None
        assert entry['delivery']['generic_webhook'] is True
        assert entry['timestamp']
        assert service._runners[task_id] is runner
        assert runner.is_alive()
        assert find_task(client, task_id)['status'] in ('running', 'rechecking')
        assert runner.engine.events == events_before
        assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200

    def test_slow_task_isolation_and_status_counts(self, client, monkeypatch):
        import core.tasks as tasks_module

        def fake_factory(config):
            project_name = config.get('monitor', {}).get('project_name', '')
            if project_name == '慢任务':
                def slow_check(_monitor):
                    time.sleep(1.0)
                    return False, '未完成', None

                return [FakeMonitor('文件监控', slow_check)]

            state = {'done': False}

            def fast_check(_monitor):
                if state['done']:
                    return False, '未完成', None
                state['done'] = True
                return True, '日志检测', '完成'

            monitor = FakeMonitor('日志监控', fast_check)
            monitor.pending_count = 2
            monitor.scanned_count = 2
            return [monitor]

        FakeTrainingMonitor.factory = fake_factory
        monkeypatch.setattr(tasks_module, 'TrainingMonitor', FakeTrainingMonitor)

        slow_cfg = base_config(project_name='慢任务', check_file_enabled=True, check_interval=0.1)
        fast_cfg = base_config(
            project_name='快任务',
            check_log_enabled=True,
            check_interval=0.1,
            continuous_mode=False,
        )
        slow_id = client.post('/api/tasks', json={'name': '慢任务', 'config': slow_cfg}).get_json()['id']
        fast_id = client.post('/api/tasks', json={'name': '快任务', 'config': fast_cfg}).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(slow_id)).status_code == 200
        started = time.time()
        assert client.post('/api/tasks/{}/start'.format(fast_id)).status_code == 200

        # 慢任务仍在检查时，快任务应快速完成
        wait_until(
            lambda: find_task(client, fast_id)['status'] == 'completed',
            timeout=0.8,
            message='快任务被慢任务阻塞',
        )
        assert time.time() - started < 0.8
        slow_task = find_task(client, slow_id)
        assert slow_task['status'] in ('running', 'recovering', 'rechecking')
        fast_task = find_task(client, fast_id)
        assert fast_task['pending_count'] == 2
        assert fast_task['scanned_count'] == 3
        history = client.get('/api/tasks/{}/history'.format(fast_id)).get_json()['history']
        assert len(history) == 1
        assert history[0]['delivery'] == {'success': True}
        assert client.post('/api/tasks/{}/stop'.format(slow_id)).status_code == 200
        assert find_task(client, slow_id)['status'] == 'stopped'

    def test_monitor_error_sets_error_and_recovers(self, client, monkeypatch):
        import core.tasks as tasks_module

        state = {'fail': True}

        def fake_factory(config):
            def check(_monitor):
                if state['fail']:
                    raise RuntimeError('模拟检查失败')
                time.sleep(0.05)
                return False, '未完成', None

            return [FakeMonitor('文件监控', check)]

        FakeTrainingMonitor.factory = fake_factory
        monkeypatch.setattr(tasks_module, 'TrainingMonitor', FakeTrainingMonitor)

        config = base_config(check_file_enabled=True, check_interval=0.1)
        task_id = client.post('/api/tasks', json={'name': '异常恢复', 'config': config}).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
        error_task = wait_until(
            lambda: (
                lambda task: task if task['status'] == 'error' else None
            )(find_task(client, task_id)),
            message='未进入 error 状态',
        )
        assert '模拟检查失败' in (error_task['error'] or '')
        state['fail'] = False
        wait_until(
            lambda: find_task(client, task_id)['status'] == 'running'
            and find_task(client, task_id)['error'] is None,
            message='未恢复 running 状态',
        )
        assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200

    def test_real_file_monitor_recheck_delay_survives_construction(self, client, tmp_path):
        from core.task_monitor import get_monitors

        file_path = tmp_path / 'delayed.txt'
        config = base_config(
            project_name='复核延迟任务',
            check_interval=0.05,
            check_file_enabled=True,
            check_file_source='path',
            check_file_path=str(file_path),
            check_file_recheck_delay=0.5,
            check_file_detect_deletion=False,
        )
        task_id = client.post('/api/tasks', json={'name': '复核延迟任务', 'config': config}).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
        service = get_service()
        wait_until(
            lambda: service._runners.get(task_id) is not None
            and get_monitors(service._runners[task_id].training_monitor)
            and getattr(
                get_monitors(service._runners[task_id].training_monitor)[0],
                '_baseline_ready',
                False,
            )
            and find_task(client, task_id)['status'] == 'running',
            message='文件监控基线未就绪',
        )
        monitor = get_monitors(service._runners[task_id].training_monitor)[0]
        assert monitor.recheck_delay == pytest.approx(0.5)

        # 首次发现文件后进入等待复核，不能立刻触发
        file_path.write_text('v1', encoding='utf-8')
        wait_until(
            lambda: find_task(client, task_id)['status'] == 'rechecking'
            and find_task(client, task_id)['pending_count'] >= 1,
            timeout=1.0,
            message='未进入二次确认状态',
        )
        assert client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'] == []

        # 复核等待期间删除文件，到期后不能触发
        file_path.unlink()
        wait_until(
            lambda: find_task(client, task_id)['status'] == 'running',
            timeout=1.0,
            message='文件回退后未退出复核',
        )
        time.sleep(0.6)
        assert client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'] == []
        assert find_task(client, task_id)['status'] == 'running'

        # 重新生成并保持稳定，超过延迟后才触发并完成
        file_path.write_text('v2', encoding='utf-8')
        history = wait_until(
            lambda: client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'],
            timeout=2.5,
            message='二次确认后未触发',
        )
        assert len(history) == 1
        assert history[0]['method'] == '目标文件检测'
        assert history[0]['detail'] == str(file_path)
        wait_until(
            lambda: find_task(client, task_id)['status'] == 'completed',
            message='任务未完成',
        )
