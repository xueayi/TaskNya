# -*- coding: utf-8 -*-
"""
TaskNya Flask Web 应用

提供 Web 界面和 API 接口，并集成旧版控制台与新任务服务。
"""

import os
import sys
import threading
import logging
import importlib
from importlib.util import spec_from_file_location, module_from_spec

from flask import Flask, jsonify, render_template, request
from flask_sock import Sock

# 确保能导入项目模块（必须在导入本地模块之前）
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.config import ConfigManager, mask_config

# 新任务服务数据目录默认值（供在导入阶段读取环境变量的模块使用）
os.environ.setdefault('TASKNYA_DATA_DIR', 'data')

# 路径配置
_PROJECT_CONFIG_DIR = os.path.join(PROJECT_ROOT, 'configs')
CONFIG_DIR = os.environ.get('TASKNYA_CONFIG_DIR') or _PROJECT_CONFIG_DIR
DEFAULT_CONFIG_PATH = os.path.join(CONFIG_DIR, 'default.yaml')
MAIN_SCRIPT_PATH = os.path.join(PROJECT_ROOT, 'main.py')
LOG_DIR = os.path.join(PROJECT_ROOT, 'logs')
VERSION_FILE = os.path.join(PROJECT_ROOT, 'VERSION')


def _read_version() -> str:
    try:
        with open(VERSION_FILE, 'r', encoding='utf-8') as f:
            return f.read().strip()
    except FileNotFoundError:
        return 'dev'


# 确保必要目录存在
os.makedirs(CONFIG_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)


class MonitorState:
    """
    旧版监控状态管理器

    管理旧版监控线程的生命周期和状态。
    """

    def __init__(self, ws_manager, config_path: str = None):
        """
        初始化监控状态管理器

        Args:
            ws_manager: WebSocket 管理器实例
            config_path: 旧版默认配置文件路径
        """
        self.thread = None
        self.stop_event = threading.Event()
        self.ws_manager = ws_manager
        self.config_path = config_path or DEFAULT_CONFIG_PATH
        self._lock = threading.Lock()
        self.conflict_checker = None

    def is_running(self) -> bool:
        """检查监控是否正在运行"""
        with self._lock:
            return self.thread is not None and self.thread.is_alive()

    def set_conflict_checker(self, checker):
        """设置新任务服务运行状态检查器"""
        self.conflict_checker = checker

    def get_conflict_message(self):
        """如果新任务服务中的 default 任务正在运行则返回冲突提示"""
        if not self.conflict_checker:
            return None
        try:
            if self.conflict_checker():
                return '新任务服务中的 default 任务正在运行，请先停止该任务后再启动旧版监控'
        except Exception as e:
            logging.getLogger(__name__).debug(f"检查新任务状态失败: {e}")
        return None

    def start(self):
        """启动监控"""
        with self._lock:
            if self.thread and self.thread.is_alive():
                return False

            self.stop_event.clear()
            self.thread = threading.Thread(target=self._run_monitor)
            self.thread.daemon = True
            self.thread.start()

            self.ws_manager.broadcast_status('running')
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        """
        停止监控

        Args:
            timeout: 等待超时时间

        Returns:
            是否成功停止
        """
        with self._lock:
            if not self.thread or not self.thread.is_alive():
                return True

            self.stop_event.set()

        self.thread.join(timeout=timeout)

        with self._lock:
            if self.thread.is_alive():
                return False

            self.thread = None
            self.ws_manager.broadcast_status('stopped')
            return True

    def _run_monitor(self):
        """运行旧版监控程序"""
        logger = logging.getLogger(__name__)

        try:
            spec = spec_from_file_location("monitor_main", MAIN_SCRIPT_PATH)
            module = module_from_spec(spec)
            sys.modules["monitor_main"] = module
            spec.loader.exec_module(module)

            monitor = module.TrainingMonitor(config_path=self.config_path)
            monitor.should_stop = lambda: self.stop_event.is_set()

            logger.info("开始监控任务...")
            monitor.start_monitoring()

        except Exception as e:
            logger.error(f"监控程序出错: {str(e)}")
        finally:
            self.stop_event.clear()
            self.ws_manager.broadcast_status('stopped')


def _has_active_default_task(app) -> bool:
    """仅探测新任务服务中的 default 任务是否处于活动状态"""
    candidates = []
    for key in ('task_service', 'tasks_service', 'task_manager', 'tasks_manager'):
        value = app.extensions.get(key)
        if value is not None:
            candidates.append(value)
        value = getattr(app, key, None)
        if value is not None:
            candidates.append(value)

    try:
        tasks_module = importlib.import_module('app.routes.tasks')
        for attr in ('task_service', 'tasks_service', 'task_manager', 'get_task_service', 'get_task_manager'):
            value = getattr(tasks_module, attr, None)
            if value is None:
                continue
            if callable(value):
                try:
                    value = value()
                except Exception:
                    continue
            if value is not None:
                candidates.append(value)
    except ImportError:
        pass
    except Exception:
        pass

    try:
        tasks_core = importlib.import_module('core.tasks')
        service = getattr(tasks_core, '_service', None)
        if service is not None:
            candidates.append(service)
    except Exception:
        pass

    active_statuses = {'initializing', 'running', 'rechecking', 'recovering', 'stopping'}
    for candidate in candidates:
        try:
            task = None
            get_raw = getattr(candidate, 'get_raw_task', None)
            if callable(get_raw):
                task = get_raw('default')
            if task is None:
                get_task = getattr(candidate, 'get_task', None)
                if callable(get_task):
                    task = get_task('default')
            if task is None:
                tasks = getattr(candidate, 'tasks', None)
                if isinstance(tasks, dict):
                    task = tasks.get('default')
            if task is not None:
                status = task.get('status') if isinstance(task, dict) else getattr(task, 'status', None)
                if status in active_statuses:
                    return True

            runners = getattr(candidate, '_runners', None)
            if isinstance(runners, dict):
                runner = runners.get('default')
                if runner is not None and getattr(runner, 'is_alive', lambda: False)():
                    return True
        except Exception:
            continue
    return False


# 兼容旧内部名称：语义已收窄为仅检查 default 任务
_has_active_new_tasks = _has_active_default_task


def _register_optional_blueprints(app):
    """注册新任务服务与预览蓝图（蓝图自带完整路径，不再追加前缀）"""
    logger = logging.getLogger(__name__)
    for module_name, blueprint_name in (
        ('app.routes.tasks', 'tasks_bp'),
        ('app.routes.preview', 'preview_bp'),
    ):
        try:
            module = importlib.import_module(module_name)
            blueprint = getattr(module, blueprint_name)
        except (ImportError, AttributeError) as e:
            logger.warning(f"未注册蓝图 {module_name}.{blueprint_name}: {e}")
            continue
        app.register_blueprint(blueprint)


def create_app():
    """
    创建并配置 Flask 应用

    Returns:
        配置好的 Flask 应用实例
    """
    from app.routes import config_bp, monitor_bp, trigger_bp
    from app.routes.monitor_routes import init_monitor_state
    from app.websocket import WebSocketManager

    global CONFIG_DIR, DEFAULT_CONFIG_PATH

    app = Flask(__name__)
    sock = Sock(app)

    ws_manager = WebSocketManager()
    _setup_logging(ws_manager)

    config_dir = os.environ.get('TASKNYA_CONFIG_DIR') or _PROJECT_CONFIG_DIR
    config_manager = ConfigManager(config_dir=config_dir)
    CONFIG_DIR = config_dir
    DEFAULT_CONFIG_PATH = config_manager.default_config_path
    os.environ.setdefault('TASKNYA_DATA_DIR', 'data')

    monitor_state = MonitorState(ws_manager, config_path=config_manager.default_config_path)
    monitor_state.set_conflict_checker(lambda: _has_active_default_task(app))
    init_monitor_state(monitor_state)

    app.register_blueprint(config_bp)
    app.register_blueprint(monitor_bp)
    app.register_blueprint(trigger_bp)
    _register_optional_blueprints(app)

    app_version = _read_version()

    def _legacy_context():
        config = config_manager.load_config()
        status = 'running' if monitor_state.is_running() else 'stopped'
        return {
            'config': mask_config(config),
            'initial_status': status,
            'version': app_version,
        }

    @app.route('/')
    def index():
        """主页路由：优先使用新任务界面"""
        context = _legacy_context()
        tasks_template = os.path.join(PROJECT_ROOT, 'app', 'templates', 'tasks.html')
        if os.path.exists(tasks_template):
            return render_template('tasks.html', **context)
        return render_template('index.html', **context)

    @app.route('/legacy')
    def legacy_index():
        """旧版控制台页面"""
        return render_template('index.html', **_legacy_context())

    @app.before_request
    def _guard_legacy_default_conflict():
        """仅阻止同一 default 任务并发启动，不停止任何运行中的任务"""
        path = request.path.rstrip('/')
        if request.method == 'POST' and path == '/api/tasks/default/start':
            if monitor_state.is_running():
                return jsonify({
                    'status': 'error',
                    'message': '旧版监控正在运行 default 任务，请先停止旧版监控后再启动该任务',
                    'conflict': True,
                }), 409
        return None

    @sock.route('/ws')
    def handle_websocket(ws):
        """处理 WebSocket 连接"""
        ws_manager.handle_connection(
            ws,
            lambda: 'running' if monitor_state.is_running() else 'stopped'
        )

    app.ws_manager = ws_manager
    app.monitor_state = monitor_state
    app.config_manager = config_manager
    app.extensions['config_manager'] = config_manager
    app.extensions['monitor_state'] = monitor_state
    app.config['TASKNYA_CONFIG_DIR'] = config_dir
    app.config['TASKNYA_DATA_DIR'] = os.environ.get('TASKNYA_DATA_DIR', 'data')

    return app


def _setup_logging(ws_manager):
    """
    配置日志系统

    Args:
        ws_manager: WebSocket 管理器
    """
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)

    logger.handlers.clear()

    log_format = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    ws_handler = ws_manager.get_log_handler()
    logger.addHandler(ws_handler)

    os.makedirs(LOG_DIR, exist_ok=True)
    log_file = os.path.join(LOG_DIR, 'webui.log')
    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    file_handler.setFormatter(log_format)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(log_format)
    logger.addHandler(console_handler)


# 创建应用实例
app = create_app()


if __name__ == '__main__':
    app.run(debug=True, port=9870)
