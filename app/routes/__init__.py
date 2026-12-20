# Routes Package
"""Flask 路由模块"""

from app.routes.config_routes import config_bp
from app.routes.monitor_routes import monitor_bp, trigger_bp

__all__ = ['config_bp', 'monitor_bp', 'trigger_bp']

try:
    from app.routes.tasks import tasks_bp
    __all__.append('tasks_bp')
except ImportError:
    tasks_bp = None

try:
    from app.routes.preview import preview_bp
    __all__.append('preview_bp')
except ImportError:
    preview_bp = None
