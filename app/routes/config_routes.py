# -*- coding: utf-8 -*-
"""
配置管理 API 路由

提供旧版配置的获取、保存、加载、应用等接口。
敏感字段在返回时脱敏，提交占位符时保留原值。
"""

import os
import logging
from datetime import datetime
from flask import Blueprint, request, jsonify, current_app

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
from core.config import ConfigManager, mask_config, restore_masked_config

logger = logging.getLogger(__name__)

config_bp = Blueprint('config', __name__, url_prefix='/api')

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
CONFIG_DIR = os.path.join(PROJECT_ROOT, 'configs')


def _get_config_manager() -> ConfigManager:
    """优先使用当前 Flask 应用注入的配置管理器"""
    try:
        manager = current_app.extensions.get('config_manager') or getattr(current_app, 'config_manager', None)
        if manager is not None:
            return manager
    except RuntimeError:
        pass
    env_dir = os.environ.get('TASKNYA_CONFIG_DIR') or CONFIG_DIR
    return ConfigManager(config_dir=env_dir)


def _safe_filename(filename: str) -> str:
    if not filename:
        return ''
    if os.path.basename(filename) != filename:
        return ''
    return filename


def _resolve_source_config(manager: ConfigManager, source):
    """解析可选来源配置（已加载的配置文件/模板），用于恢复脱敏字段"""
    if not isinstance(source, str) or not source.strip():
        return None
    source = source.strip()
    if source.startswith('templates/'):
        filename = _safe_filename(source[len('templates/'):])
        if not filename or not filename.lower().endswith(('.yaml', '.yml')):
            return None
        path = os.path.join(manager.config_dir, 'templates', filename)
    else:
        filename = _safe_filename(source)
        if not filename or not filename.lower().endswith(('.yaml', '.yml')):
            return None
        path = os.path.join(manager.config_dir, filename)
    if not os.path.exists(path):
        return None
    return manager.load_config(path)


def _prepare_merged_config(config_data, manager: ConfigManager, source=None):
    """恢复脱敏值、校验并合并默认/当前配置"""
    if not isinstance(config_data, dict):
        return None, '配置必须是对象'

    base_config = _resolve_source_config(manager, source)
    if base_config is None:
        base_config = manager.load_config()
    restored = restore_masked_config(config_data, base_config)

    if not ConfigManager.validate_config(restored):
        return None, '配置数据类型无效'

    merged = ConfigManager.merge_config(restored, base_config)
    if not ConfigManager.validate_config(merged):
        return None, '配置数据类型无效'
    return merged, None


@config_bp.route('/config', methods=['GET'])
def get_config():
    """获取当前默认配置（敏感字段脱敏）"""
    manager = _get_config_manager()
    config = manager.load_config()
    return jsonify(mask_config(config))


@config_bp.route('/configs', methods=['GET'])
def list_configs():
    """列出所有保存的配置文件"""
    return jsonify(_get_config_manager().list_configs())


@config_bp.route('/templates', methods=['GET'])
def list_templates():
    """列出 configs/templates/ 下的预设模板文件"""
    return jsonify(_get_config_manager().list_templates())


@config_bp.route('/template/load/<filename>', methods=['GET'])
def load_template(filename):
    """加载指定的预设模板文件（不覆盖 default.yaml）"""
    manager = _get_config_manager()
    try:
        safe_filename = _safe_filename(filename)
        if not safe_filename or not safe_filename.lower().endswith(('.yaml', '.yml')):
            return jsonify({
                'status': 'error',
                'message': '无效的模板文件名'
            }), 400

        template_path = os.path.join(manager.config_dir, 'templates', safe_filename)
        if not os.path.exists(template_path):
            return jsonify({
                'status': 'error',
                'message': '模板文件不存在'
            }), 404

        config = manager.load_config(template_path)
        if config:
            logger.info(f"已加载模板: {safe_filename}")
            return jsonify({
                'status': 'success',
                'config': mask_config(config)
            })
        return jsonify({
            'status': 'error',
            'message': '无法加载模板文件'
        }), 404

    except Exception as e:
        logger.error(f"加载模板失败: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500


@config_bp.route('/config/save', methods=['POST'])
def save_config():
    """
    保存配置到新文件

    Request Body:
        name: 配置名称
        config: 配置字典
    """
    manager = _get_config_manager()
    try:
        data = request.get_json(silent=True) or {}
        config_name = str(data.get('name', '') or '').strip()
        config_data = data.get('config', {})

        if not config_name:
            return jsonify({
                'status': 'error',
                'message': '配置名称不能为空'
            }), 400

        merged_config, error = _prepare_merged_config(config_data, manager, data.get('source'))
        if error:
            return jsonify({
                'status': 'error',
                'message': error
            }), 400

        safe_name = "".join(c for c in config_name if c.isalnum() or c in (' ', '-', '_')).strip()
        if not safe_name:
            return jsonify({
                'status': 'error',
                'message': '配置名称包含无效字符'
            }), 400

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"{safe_name}_{timestamp}.yaml"

        # 仅保存命名副本，不覆盖 default.yaml；应用配置由 /api/config/apply 负责
        if manager.save_config(merged_config, filename):
            return jsonify({
                'status': 'success',
                'message': '配置已保存',
                'filename': filename
            })
        return jsonify({
            'status': 'error',
            'message': '保存配置失败'
        }), 500

    except Exception as e:
        logger.error(f"保存配置失败: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500


@config_bp.route('/config/load/<filename>', methods=['GET'])
def load_saved_config(filename):
    """加载指定配置文件（不覆盖 default.yaml）"""
    manager = _get_config_manager()
    try:
        safe_filename = _safe_filename(filename)
        if not safe_filename or not safe_filename.lower().endswith(('.yaml', '.yml')):
            return jsonify({
                'status': 'error',
                'message': '无效的配置文件名'
            }), 400

        config_path = os.path.join(manager.config_dir, safe_filename)
        if not os.path.exists(config_path):
            return jsonify({
                'status': 'error',
                'message': '配置文件不存在'
            }), 404

        config = manager.load_config(config_path)
        if config:
            logger.info(f"已加载配置: {safe_filename}")
            return jsonify({
                'status': 'success',
                'config': mask_config(config)
            })
        return jsonify({
            'status': 'error',
            'message': '无法加载配置文件'
        }), 404

    except Exception as e:
        logger.error(f"加载配置失败: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500


@config_bp.route('/config/apply', methods=['POST'])
def apply_config():
    """应用配置（更新默认配置文件）"""
    manager = _get_config_manager()
    try:
        data = request.get_json(silent=True) or {}
        config_data = data.get('config', {})

        merged_config, error = _prepare_merged_config(config_data, manager, data.get('source'))
        if error:
            return jsonify({
                'status': 'error',
                'message': error
            }), 400

        if manager.save_config(merged_config, 'default.yaml'):
            logger.info("已应用新配置")
            return jsonify({
                'status': 'success',
                'message': '配置已应用'
            })
        return jsonify({
            'status': 'error',
            'message': '应用配置失败'
        }), 500

    except Exception as e:
        logger.error(f"应用配置失败: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500


@config_bp.route('/config/delete/<filename>', methods=['DELETE'])
def delete_config(filename):
    """删除指定配置文件"""
    manager = _get_config_manager()
    try:
        if filename == 'default.yaml':
            return jsonify({
                'status': 'error',
                'message': '不能删除默认配置文件'
            }), 400

        safe_filename = _safe_filename(filename)
        if not safe_filename or not safe_filename.lower().endswith(('.yaml', '.yml')):
            return jsonify({
                'status': 'error',
                'message': '无效的配置文件名'
            }), 400

        config_path = os.path.join(manager.config_dir, safe_filename)
        if not os.path.exists(config_path):
            return jsonify({
                'status': 'error',
                'message': '配置文件不存在'
            }), 404

        os.remove(config_path)
        logger.info(f"已删除配置文件: {safe_filename}")
        return jsonify({
            'status': 'success',
            'message': '配置已删除'
        })

    except Exception as e:
        logger.error(f"删除配置失败: {str(e)}")
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500
