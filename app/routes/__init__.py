# Routes Package
"""Flask 路由模块"""

from app.routes.monitor_routes import trigger_bp

__all__ = ['trigger_bp']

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
