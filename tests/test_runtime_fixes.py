# -*- coding: utf-8 -*-
"""运行期验收修复的增量测试"""

import os
import sys
import time
from types import SimpleNamespace

import pytest
from flask import Flask

from app.routes.tasks import tasks_bp
from core.monitor.directory_monitor import DirectoryMonitor
from core.monitor.file_monitor import FileMonitor
from core.tasks import get_service, reset_service


def wait_until(predicate, timeout=3.0, interval=0.02, message='条件未满足'):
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
        'project_name': '验收任务',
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
    for task in client.get('/api/tasks').get_json()['tasks']:
        if task['id'] == task_id:
            return task
    return None


class FakeMonitor:
    def __init__(self, name, check_fn, status='running', has_close=False):
        self.name = name
        self.enabled = True
        self._check_fn = check_fn
        self.status = status
        self.pending_count = 0
        self.scanned_count = 0
        self.closed = False
        self._has_close = has_close

    def check(self):
        self.scanned_count += 1
        return self._check_fn(self)

    def close(self):
        self.closed = True


class FakeTrainingMonitor:
    factory = None
    sent = []

    def __init__(self, config=None, config_path=None):
        self.config = config or {}
        type(self).sent = []
        self.sent = type(self).sent
        factory = type(self).factory
        monitors = factory(self.config) if factory else []
        self._monitor_manager = SimpleNamespace(monitors=monitors)
        self.closed = False

    def send_notification(self, training_info):
        type(self).sent.append(training_info)
        return True

    def close(self):
        self.closed = True


def install_fake(monkeypatch, factory):
    import core.tasks as tasks_module
    FakeTrainingMonitor.factory = factory
    FakeTrainingMonitor.sent = []
    monkeypatch.setattr(tasks_module, 'TrainingMonitor', FakeTrainingMonitor)
    return FakeTrainingMonitor


def test_new_task_default_stability_delays_and_explicit_zero(client):
    default_id = client.post(
        '/api/tasks',
        json={'name': '默认稳定期', 'config': base_config()},
    ).get_json()['id']
    raw_default = get_service().get_raw_task(default_id)['config']['monitor']
    assert raw_default['check_file_recheck_delay'] == 60
    assert raw_default['check_directory_recheck_delay'] == 60

    zero_id = client.post(
        '/api/tasks',
        json={
            'name': '立即触发',
            'config': base_config(
                check_file_recheck_delay=0,
                check_directory_recheck_delay=0,
            ),
        },
    ).get_json()['id']
    raw_zero = get_service().get_raw_task(zero_id)['config']['monitor']
    assert raw_zero['check_file_recheck_delay'] == 0
    assert raw_zero['check_directory_recheck_delay'] == 0

    small_id = client.post(
        '/api/tasks',
        json={
            'name': '小数稳定期',
            'config': base_config(
                check_file_recheck_delay='0.25s',
                check_directory_recheck_delay=0.5,
            ),
        },
    ).get_json()['id']
    raw_small = get_service().get_raw_task(small_id)['config']['monitor']
    assert raw_small['check_file_recheck_delay'] == pytest.approx(0.25)
    assert raw_small['check_directory_recheck_delay'] == pytest.approx(0.5)


def test_mask_sensitive_fields_including_webdav_and_headers(client):
    config = base_config(
        check_directory_source='webdav',
        webdav_url='https://dav.example.invalid/root',
        webdav_username='alice',
        webdav_password='dav-secret',
        check_api_auth_token='api-secret',
        check_http_enabled=True,
        check_http_headers={
            'Authorization': 'Bearer http-secret',
            'X-Custom-Key': 'custom-secret',
            'Content-Type': 'application/json',
        },
    )
    config['generic_webhook'] = {
        'enabled': False,
        'url': 'https://hook.example.invalid/a',
        'headers': {
            'Authorization': 'Bearer hook-secret',
            'X-API-Key': 'key-secret',
            'Content-Type': 'application/json',
        },
        'style': 'custom',
        'max_items': 10,
    }
    task_id = client.post(
        '/api/tasks',
        json={'name': '脱敏任务', 'config': config},
    ).get_json()['id']

    masked = find_task(client, task_id)['config']
    assert masked['monitor']['webdav_password'] == '***'
    assert masked['monitor']['check_api_auth_token'] == '***'
    assert masked['monitor']['check_http_headers']['Authorization'] == '***'
    assert masked['monitor']['check_http_headers']['X-Custom-Key'] == '***'
    assert masked['monitor']['check_http_headers']['Content-Type'] == 'application/json'
    assert masked['generic_webhook']['headers']['Authorization'] == '***'
    assert masked['generic_webhook']['headers']['X-API-Key'] == '***'
    assert masked['generic_webhook']['headers']['Content-Type'] == 'application/json'

    raw = get_service().get_raw_task(task_id)['config']
    assert raw['monitor']['webdav_password'] == 'dav-secret'
    assert raw['monitor']['check_http_headers']['X-Custom-Key'] == 'custom-secret'
    assert raw['generic_webhook']['headers']['X-API-Key'] == 'key-secret'

    draft_response = client.put(
        '/api/tasks/{}/draft'.format(task_id),
        json={'config': masked},
    )
    assert draft_response.status_code == 200
    raw_after = get_service().get_raw_task(task_id)
    assert raw_after['draft']['monitor']['webdav_password'] == 'dav-secret'
    assert raw_after['draft']['monitor']['check_http_headers']['X-Custom-Key'] == 'custom-secret'
    assert raw_after['draft']['generic_webhook']['headers']['Authorization'] == 'Bearer hook-secret'


def test_engine_recheck_not_blocked_by_poll_interval_and_skips_http(client, monkeypatch):
    http_calls = {'count': 0}
    gpu_state = {'first': True}

    def factory(config):
        def gpu_check(_monitor):
            if gpu_state['first']:
                gpu_state['first'] = False
                return True, 'GPU功耗检测', '完成'
            return False, '未完成', None

        def http_check(_monitor):
            http_calls['count'] += 1
            return False, '未完成', None

        return [
            FakeMonitor('GPU功耗监控', gpu_check),
            FakeMonitor('HTTP监控', http_check),
        ]

    install_fake(monkeypatch, factory)
    config = base_config(
        project_name='复核独立轮询',
        check_interval=300,
        recheck_delay=0.25,
        check_gpu_power_enabled=True,
        check_http_enabled=True,
    )
    task_id = client.post(
        '/api/tasks', json={'name': '复核独立轮询', 'config': config}
    ).get_json()['id']
    started = time.time()
    assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200

    history = wait_until(
        lambda: client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'],
        timeout=1.5,
        message='复核到期后未及时触发',
    )
    assert len(history) == 1
    assert time.time() - started < 1.5
    assert http_calls['count'] == 1


def test_file_recheck_wakes_before_poll_interval_without_http(client, tmp_path, monkeypatch):
    file_path = tmp_path / 'model.bin'
    http_calls = {'count': 0}

    def factory(config):
        def http_check(_monitor):
            http_calls['count'] += 1
            return False, '未完成', None

        return [
            FileMonitor(config['monitor']),
            FakeMonitor('HTTP监控', http_check),
        ]

    install_fake(monkeypatch, factory)
    config = base_config(
        project_name='单文件稳定期',
        check_interval=0.05,
        check_file_enabled=True,
        check_file_path=str(file_path),
        check_file_recheck_delay=0.5,
        check_file_detect_deletion=False,
        check_http_enabled=True,
    )
    task_id = client.post(
        '/api/tasks', json={'name': '单文件稳定期', 'config': config}
    ).get_json()['id']
    assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
    service = get_service()
    wait_until(
        lambda: find_task(client, task_id)['status'] == 'running'
        and service._runners.get(task_id) is not None
        and getattr(
            service._runners[task_id].training_monitor._monitor_manager.monitors[0],
            '_baseline_ready',
            False,
        ),
        message='文件监控基线未完成',
    )
    file_path.write_text('ready', encoding='utf-8')
    wait_until(
        lambda: find_task(client, task_id)['status'] == 'rechecking',
        message='文件监控未进入复核状态',
    )

    task = find_task(client, task_id)
    hot_config = task['config']
    hot_config['monitor'] = dict(hot_config['monitor'])
    hot_config['monitor']['check_interval'] = 300
    response = client.put(
        '/api/tasks/{}'.format(task_id),
        json={'config': hot_config, 'version': task['version']},
    )
    assert response.status_code == 200
    assert response.get_json()['rebuilt'] is False
    time.sleep(0.1)
    http_before = http_calls['count']

    history = wait_until(
        lambda: client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'],
        timeout=1.5,
        message='文件复核未按稳定期触发',
    )
    assert len(history) == 1
    assert http_calls['count'] == http_before
    assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200


def test_directory_recheck_wakes_before_poll_interval_without_http(
    client, tmp_path, monkeypatch
):
    watch_dir = tmp_path / 'watch'
    watch_dir.mkdir()
    http_calls = {'count': 0}

    def factory(config):
        def http_check(_monitor):
            http_calls['count'] += 1
            return False, '未完成', None

        return [
            DirectoryMonitor(config['monitor']),
            FakeMonitor('HTTP监控', http_check),
        ]

    install_fake(monkeypatch, factory)
    config = base_config(
        project_name='目录稳定期',
        check_interval=0.05,
        check_directory_enabled=True,
        check_directory_path=str(watch_dir),
        check_directory_recheck_delay=0.5,
        check_directory_detect_added=True,
        check_directory_detect_removed=True,
        check_directory_detect_modified=True,
        check_http_enabled=True,
    )
    task_id = client.post(
        '/api/tasks', json={'name': '目录稳定期', 'config': config}
    ).get_json()['id']
    assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
    service = get_service()
    wait_until(
        lambda: find_task(client, task_id)['status'] == 'running'
        and service._runners.get(task_id) is not None
        and getattr(
            service._runners[task_id].training_monitor._monitor_manager.monitors[0],
            '_baseline_ready',
            False,
        ),
        message='目录监控基线未完成',
    )
    (watch_dir / 'new.txt').write_text('x', encoding='utf-8')
    wait_until(
        lambda: find_task(client, task_id)['status'] == 'rechecking',
        message='目录监控未进入复核状态',
    )
    task = find_task(client, task_id)
    hot_config = task['config']
    hot_config['monitor'] = dict(hot_config['monitor'])
    hot_config['monitor']['check_interval'] = 300
    response = client.put(
        '/api/tasks/{}'.format(task_id),
        json={'config': hot_config, 'version': task['version']},
    )
    assert response.status_code == 200
    assert response.get_json()['rebuilt'] is False
    time.sleep(0.1)
    http_before = http_calls['count']

    history = wait_until(
        lambda: client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'],
        timeout=1.5,
        message='目录复核未按稳定期触发',
    )
    assert len(history) == 1
    assert http_calls['count'] == http_before
    assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200


def test_startup_does_not_report_running_before_baseline(client, monkeypatch):
    def factory(config):
        def check(monitor):
            time.sleep(0.25)
            monitor.status = 'running'
            return False, '初始化完成', None

        return [FakeMonitor('目录监控', check, status='initializing')]

    install_fake(monkeypatch, factory)
    config = base_config(project_name='建档前状态', check_directory_enabled=True)
    task_id = client.post(
        '/api/tasks', json={'name': '建档前状态', 'config': config}
    ).get_json()['id']
    response = client.post('/api/tasks/{}/start'.format(task_id))
    assert response.status_code == 200
    assert find_task(client, task_id)['status'] == 'initializing'
    wait_until(
        lambda: find_task(client, task_id)['status'] == 'running',
        message='建档后未进入 running',
    )
    assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200


def test_stop_task_releases_runner_and_monitor_resources(client, monkeypatch):
    holder = {}

    def factory(config):
        monitor = FakeMonitor('日志监控', lambda _m: (False, '未完成', None), has_close=True)
        holder['monitor'] = monitor
        return [monitor]

    install_fake(monkeypatch, factory)
    config = base_config(project_name='释放资源', check_log_enabled=True)
    task_id = client.post(
        '/api/tasks', json={'name': '释放资源', 'config': config}
    ).get_json()['id']
    assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
    service = get_service()
    runner = wait_until(
        lambda: service._runners.get(task_id),
        message='运行器未创建',
    )
    wait_until(lambda: runner.is_alive(), message='运行器未启动')
    monitor = runner.training_monitor._monitor_manager.monitors[0]
    assert not monitor.closed

    response = client.post('/api/tasks/{}/stop'.format(task_id))
    assert response.status_code == 200
    assert monitor.closed
    assert runner.training_monitor.closed
    assert not runner.is_alive()
    assert task_id not in service._runners


def test_apply_config_rebuild_failure_rolls_back(client, monkeypatch):
    def factory(config):
        path = config.get('monitor', {}).get('check_file_path', '')
        if path.endswith('bad-path'):
            raise RuntimeError('rebuild boom')
        return [FakeMonitor('文件监控', lambda _m: (False, '未完成', None))]

    install_fake(monkeypatch, factory)
    config = base_config(
        project_name='回滚任务',
        check_file_enabled=True,
        check_file_path='/tmp/good-path',
    )
    task_id = client.post(
        '/api/tasks', json={'name': '回滚任务', 'config': config}
    ).get_json()['id']
    assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
    service = get_service()
    runner_before = wait_until(
        lambda: service._runners.get(task_id),
        message='运行器未创建',
    )
    wait_until(lambda: runner_before.is_alive(), message='运行器未启动')
    before = find_task(client, task_id)

    bad_config = before['config']
    bad_config['monitor'] = dict(bad_config['monitor'])
    bad_config['monitor']['check_file_path'] = '/tmp/bad-path'
    response = client.put(
        '/api/tasks/{}'.format(task_id),
        json={
            'name': '回滚任务',
            'config': bad_config,
            'version': before['version'],
            'confirm': True,
        },
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['rebuilt'] is False
    assert payload['version'] == before['version']
    assert 'rebuild boom' in (payload.get('error') or payload.get('message') or '')
    after = find_task(client, task_id)
    assert after['version'] == before['version']
    assert after['config']['monitor']['check_file_path'] == '/tmp/good-path'
    assert service._runners[task_id] is runner_before
    assert runner_before.is_alive()

    good_config = after['config']
    good_config['monitor'] = dict(good_config['monitor'])
    good_config['monitor']['check_file_path'] = '/tmp/next-path'
    response = client.put(
        '/api/tasks/{}'.format(task_id),
        json={
            'name': '回滚任务',
            'config': good_config,
            'version': after['version'],
            'confirm': True,
        },
    )
    assert response.status_code == 200
    assert response.get_json()['rebuilt'] is True
    wait_until(
        lambda: service._runners.get(task_id) is not None
        and service._runners[task_id] is not runner_before
        and service._runners[task_id].is_alive(),
        message='重建后运行器未启动',
    )
    assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200


def test_hot_update_interval_and_notification_without_restart(client, monkeypatch):
    fake_cls = install_fake(
        monkeypatch,
        lambda config: [FakeMonitor('文件监控', lambda _m: (False, '未完成', None))],
    )
    config = base_config(
        project_name='旧名称',
        check_interval=300,
        check_file_enabled=True,
    )
    task_id = client.post(
        '/api/tasks', json={'name': '热更新', 'config': config}
    ).get_json()['id']
    assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
    service = get_service()
    runner = wait_until(lambda: service._runners.get(task_id), message='运行器未创建')
    wait_until(
        lambda: find_task(client, task_id)['scanned_count'] >= 1,
        message='首次检查未完成',
    )

    task = find_task(client, task_id)
    hot_config = task['config']
    hot_config['monitor'] = dict(hot_config['monitor'])
    hot_config['monitor']['check_interval'] = 0.05
    hot_config['monitor']['project_name'] = '新名称'
    response = client.put(
        '/api/tasks/{}'.format(task_id),
        json={'config': hot_config, 'version': task['version']},
    )
    assert response.status_code == 200
    assert response.get_json()['rebuilt'] is False
    assert service._runners[task_id] is runner
    wait_until(
        lambda: find_task(client, task_id)['scanned_count'] >= 2,
        timeout=1.2,
        message='间隔热更新未生效',
    )

    trigger = client.post(
        '/api/tasks/{}/trigger'.format(task_id),
        json={'message': '热更新通知'},
    )
    assert trigger.status_code == 200
    assert trigger.get_json()['status'] == 'success'
    wait_until(lambda: fake_cls.sent, message='通知未发送')
    assert fake_cls.sent[-1]['project_name'] == '新名称'
    assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200


def test_apply_config_rolls_back_when_rebuilt_runner_fails_to_start(client, monkeypatch):
    import core.tasks as tasks_module

    install_fake(
        monkeypatch,
        lambda config: [FakeMonitor('文件监控', lambda _m: (False, '未完成', None))],
    )
    original_start = tasks_module.TaskRunner.start
    attempts = {'count': 0}

    def flaky_start(runner):
        attempts['count'] += 1
        if attempts['count'] == 2:
            raise RuntimeError('thread start boom')
        return original_start(runner)

    monkeypatch.setattr(tasks_module.TaskRunner, 'start', flaky_start)
    config = base_config(
        project_name='启动失败回滚',
        check_file_enabled=True,
        check_file_path='/tmp/old-path',
    )
    task_id = client.post(
        '/api/tasks', json={'name': '启动失败回滚', 'config': config}
    ).get_json()['id']
    assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
    service = get_service()
    runner_before = wait_until(lambda: service._runners.get(task_id), message='运行器未创建')
    wait_until(lambda: runner_before.is_alive(), message='运行器未启动')
    before = find_task(client, task_id)

    new_config = before['config']
    new_config['monitor'] = dict(new_config['monitor'])
    new_config['monitor']['check_file_path'] = '/tmp/new-path'
    response = client.put(
        '/api/tasks/{}'.format(task_id),
        json={
            'name': '启动失败回滚',
            'config': new_config,
            'version': before['version'],
            'confirm': True,
        },
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['rebuilt'] is False
    assert payload['version'] == before['version']
    assert 'thread start boom' in (payload.get('error') or '')
    after = find_task(client, task_id)
    assert after['version'] == before['version']
    assert after['config']['monitor']['check_file_path'] == '/tmp/old-path'
    assert service._runners.get(task_id) is not None
    assert service._runners[task_id].is_alive()
    assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200


def test_api_event_as_and_condition_waits_for_other_conditions(client, tmp_path, monkeypatch):
    import core.tasks as tasks_module

    file_path = tmp_path / 'and.txt'
    sent_calls = []

    def factory(config):
        def file_check(_monitor):
            if file_path.exists():
                return True, '目标文件检测', str(file_path)
            return False, '未完成', None

        return [FakeMonitor('文件监控', file_check)]

    fake_cls = install_fake(monkeypatch, factory)
    original_send = tasks_module.send_task_notification

    def counting_send(*args, **kwargs):
        sent_calls.append((args, kwargs))
        return original_send(*args, **kwargs)

    monkeypatch.setattr(tasks_module, 'send_task_notification', counting_send)
    config = base_config(
        project_name='API且条件',
        check_interval=0.05,
        condition_mode='and',
        continuous_mode=True,
        check_file_enabled=True,
        check_file_path=str(file_path),
        check_file_recheck_delay=0,
        check_api_enabled=True,
        check_api_auth_token='secret-token',
    )
    task_id = client.post(
        '/api/tasks', json={'name': 'API且条件', 'config': config}
    ).get_json()['id']
    assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
    service = get_service()
    wait_until(
        lambda: find_task(client, task_id)['scanned_count'] >= 1,
        message='首次检查未完成',
    )

    # 旧手动触发认证校验保留
    assert client.post('/api/tasks/{}/trigger'.format(task_id), json={}).status_code == 401

    # API 先到只记录条件事件，不写历史也不发送通知
    response = client.post(
        '/api/tasks/{}/trigger'.format(task_id),
        json={'message': '外部消息'},
        headers={'Authorization': 'Bearer secret-token'},
    )
    assert response.status_code == 200
    assert response.get_json()['status'] == 'success'
    assert response.get_json()['history_id'] is None
    wait_until(
        lambda: 'api' in service._runners[task_id].engine.external_events,
        message='API 事件未记录',
    )
    time.sleep(0.25)
    assert client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history'] == []
    assert sent_calls == []
    assert fake_cls.sent == []

    # 其余条件满足后 AND 才成立，且仅触发一次
    file_path.write_text('done', encoding='utf-8')
    history = wait_until(
        lambda: (
            lambda items: items if any(
                '目标文件检测' in (item.get('method') or '')
                and 'API' in (item.get('method') or '')
                for item in items
            ) else None
        )(client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history']),
        timeout=2.0,
        message='API 与文件 AND 条件未触发',
    )
    wait_until(lambda: len(sent_calls) == 1, message='通知未发送')
    time.sleep(0.25)
    history = client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history']
    assert len(history) == 1
    assert not any(item.get('method') == '手动触发' for item in history)
    combined = [item for item in history if 'API' in (item.get('method') or '')]
    assert len(combined) == 1
    assert '目标文件检测' in combined[0]['method']
    assert '外部消息' in (combined[0].get('detail') or '')
    assert len(sent_calls) == 1
    assert len(fake_cls.sent) == 1
    assert service._runners[task_id].is_alive()
    assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200


def test_manual_trigger_still_sends_for_non_combined_task(client, monkeypatch):
    fake_cls = install_fake(
        monkeypatch,
        lambda config: (
            [FakeMonitor('文件监控', lambda _m: (False, '未完成', None))]
            if config.get('monitor', {}).get('check_file_enabled')
            else []
        ),
    )
    scenarios = [
        ('or', True),
        ('and', False),
    ]
    service = get_service()
    for index, (mode, file_enabled) in enumerate(scenarios):
        name = '普通手动触发{}'.format(index)
        config = base_config(
            project_name=name,
            check_interval=0.05,
            condition_mode=mode,
            continuous_mode=False,
            check_file_enabled=file_enabled,
            check_file_path='/tmp/tasknya_manual_nonexistent',
            check_api_enabled=True,
        )
        task_id = client.post(
            '/api/tasks', json={'name': name, 'config': config}
        ).get_json()['id']
        assert client.post('/api/tasks/{}/start'.format(task_id)).status_code == 200
        wait_until(
            lambda: (
                service._runners.get(task_id) is not None
                and service._runners[task_id].is_alive()
                and find_task(client, task_id)['status'] in ('running', 'rechecking')
                and (not file_enabled or find_task(client, task_id)['scanned_count'] >= 1)
            ),
            message='首次检查未完成',
        )

        response = client.post(
            '/api/tasks/{}/trigger'.format(task_id),
            json={'message': '手动消息'},
        )
        assert response.status_code == 200
        assert response.get_json()['status'] == 'success'
        history = client.get('/api/tasks/{}/history'.format(task_id)).get_json()['history']
        assert len(history) == 1
        assert history[0]['method'] == '手动触发'
        assert history[0]['detail'] == '手动消息'
        assert len(fake_cls.sent) == 1
        assert 'api' not in service._runners[task_id].engine.external_events
        assert service._runners[task_id].is_alive()
        assert client.post('/api/tasks/{}/stop'.format(task_id)).status_code == 200


def test_task_error_is_visible_when_start_fails(client, monkeypatch):
    def factory(config):
        raise RuntimeError('monitor init boom')

    install_fake(monkeypatch, factory)
    config = base_config(project_name='错误显示', check_file_enabled=True)
    task_id = client.post(
        '/api/tasks', json={'name': '错误显示', 'config': config}
    ).get_json()['id']
    response = client.post('/api/tasks/{}/start'.format(task_id))
    assert response.status_code == 500
    task = find_task(client, task_id)
    assert task['status'] == 'error'
    assert 'monitor init boom' in (task['error'] or '')
    detail = client.get('/api/tasks/{}'.format(task_id)).get_json()['task']
    assert detail['status'] == 'error'
    assert 'monitor init boom' in (detail['error'] or '')
