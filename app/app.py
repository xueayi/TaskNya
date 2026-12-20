# -*- coding: utf-8 -*-
"""
TaskNya Flask Web 应用

提供任务控制台 Web 界面与 API 接口。
"""

import os
import sys
import logging
import importlib

from flask import Flask, render_template

# 确保能导入项目模块（必须在导入本地模块之前）
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.config import ConfigManager

# 新任务服务数据目录默认值（供在导入阶段读取环境变量的模块使用）
os.environ.setdefault('TASKNYA_DATA_DIR', 'data')

# 路径配置
_PROJECT_CONFIG_DIR = os.path.join(PROJECT_ROOT, 'configs')
CONFIG_DIR = os.environ.get('TASKNYA_CONFIG_DIR') or _PROJECT_CONFIG_DIR
DEFAULT_CONFIG_PATH = os.path.join(CONFIG_DIR, 'default.yaml')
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
    from app.routes import trigger_bp

    global CONFIG_DIR, DEFAULT_CONFIG_PATH

    app = Flask(__name__)
    _setup_logging()

    config_dir = os.environ.get('TASKNYA_CONFIG_DIR') or _PROJECT_CONFIG_DIR
    config_manager = ConfigManager(config_dir=config_dir)
    CONFIG_DIR = config_dir
    DEFAULT_CONFIG_PATH = config_manager.default_config_path
    os.environ.setdefault('TASKNYA_DATA_DIR', 'data')

    app.register_blueprint(trigger_bp)
    _register_optional_blueprints(app)

    app_version = _read_version()

    @app.route('/')
    def index():
        """主页路由：任务控制台"""
        return render_template('tasks.html', version=app_version)

    app.config_manager = config_manager
    app.extensions['config_manager'] = config_manager
    app.config['TASKNYA_CONFIG_DIR'] = config_dir
    app.config['TASKNYA_DATA_DIR'] = os.environ.get('TASKNYA_DATA_DIR', 'data')

    return app


def _setup_logging():
    """
    配置日志系统
    """
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)

    logger.handlers.clear()

    log_format = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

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
