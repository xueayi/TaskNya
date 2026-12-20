# -*- coding: utf-8 -*-
"""
TaskNya 监控程序主入口

提供命令行接口和向后兼容的 TrainingMonitor 类。
"""

import os
import sys
import time
import argparse
import logging
from copy import deepcopy
from datetime import datetime

# 确保能够导入 core 模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.config import ConfigManager, DEFAULT_CONFIG
from core.monitor import MonitorManager
from core.notifier import WebhookNotifier, GenericWebhookNotifier, EmailNotifier, WeComNotifier, MessageBuilder
from core.utils import get_gpu_info, setup_logger
from core.utils.logger import get_default_log_path

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(get_default_log_path('monitor.log'), encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class TrainingMonitor:
    """
    任务监控器
    
    用于监控深度学习训练等长时间运行的任务，
    支持文件检测、日志检测、GPU功耗检测等多种触发条件。
    
    这是一个向后兼容的门面类，内部使用重构后的模块化组件。
    
    Attributes:
        config (dict): 配置字典
        start_time (datetime): 监控开始时间
        should_stop (callable): 停止检查回调函数
    
    Example:
        >>> monitor = TrainingMonitor(config_path='config.yaml')
        >>> monitor.start_monitoring()
    """
    
    def __init__(self, config_path: str = None, config: dict = None):
        """
        初始化任务监控器
        
        Args:
            config_path (str, optional): 配置文件路径。
                如果不提供，将使用默认配置。
            config (dict, optional): 完整配置字典。直接传入时不再读取配置文件。
        """
        if isinstance(config_path, dict) and config is None:
            config = config_path
            config_path = None

        # 加载配置
        self._config_manager = ConfigManager()
        if config is not None:
            if not isinstance(config, dict):
                raise ValueError("config 必须是字典")
            merged_config = self._config_manager.merge_config(deepcopy(config), DEFAULT_CONFIG)
            if not self._config_manager.validate_config(merged_config):
                raise ValueError("配置数据无效")
            self.config = merged_config
        else:
            self.config = self._config_manager.load_config(config_path)
        
        # 初始化组件
        self._monitor_manager = MonitorManager(self.config)
        self._notifier = WebhookNotifier(self.config.get('webhook', {}))
        self._generic_notifier = GenericWebhookNotifier(self.config.get('generic_webhook', {}))
        self._email_notifier = EmailNotifier(self.config.get('email', {}))
        self._wecom_notifier = WeComNotifier(self.config.get('wecom', {}))
        self._message_builder = MessageBuilder(self.config.get('webhook', {}))
        
        # 状态
        self.start_time = datetime.now()
        self.should_stop = lambda: False  # 默认的停止检查函数
        
        # 为向后兼容保留的属性
        self.low_power_count = 0
        self.last_log_position = 0
    
    def _load_config(self, config_path: str) -> dict:
        """
        加载配置文件（向后兼容方法）
        
        Args:
            config_path: 配置文件路径
            
        Returns:
            配置字典
        """
        return self._config_manager.load_config(config_path)
    
    def is_training_complete(self):
        """
        检查任务是否完成
        
        Returns:
            tuple: (是否完成, 触发方式, 详情)
        """
        return self._monitor_manager.check()
    
    def _check_gpu_power_below_threshold(self, threshold: float, gpu_ids) -> bool:
        """
        检查GPU功耗是否低于阈值（向后兼容方法）
        
        Args:
            threshold: 功耗阈值
            gpu_ids: GPU ID
            
        Returns:
            是否低于阈值
        """
        gpu_monitor = self._monitor_manager.get_monitor("GPU功耗监控")
        if gpu_monitor:
            return gpu_monitor._check_power_below_threshold()
        return False
    
    def send_notification(self, training_info: dict) -> bool:
        """
        发送通知
        
        Args:
            training_info: 任务信息
            
        Returns:
            是否发送成功
        """
        success = True
        
        # 发送飞书通知
        if self._notifier.enabled:
            if not self._notifier.send(training_info):
                success = False
        
        # 发送通用 Webhook 通知
        if self._generic_notifier.enabled:
            if not self._generic_notifier.send(training_info):
                success = False
        
        # 发送邮件通知
        if self._email_notifier.enabled:
            if not self._email_notifier.send(training_info):
                success = False
        
        # 发送企业微信通知
        if self._wecom_notifier.enabled:
            if not self._wecom_notifier.send(training_info):
                success = False
        
        return success
    
    def get_gpu_info(self) -> str:
        """
        获取GPU信息
        
        Returns:
            GPU信息字符串
        """
        return get_gpu_info()
    
    def start_monitoring(self):
        """
        开始监控任务进程
        
        这是主监控循环，会阻塞直到任务完成、超时或被停止。
        """
        project_name = self.config['monitor']['project_name']
        check_interval = self.config['monitor']['check_interval']
        logprint = self.config['monitor']['logprint']
        timeout = self.config['monitor']['timeout']
        
        logger.info(f"开始监控任务进程: {project_name}")
        
        api_server = None
        if self.config['monitor'].get('check_api_enabled', False):
            from core.monitor.api_trigger import ApiTriggerServer
            
            api_port = self.config['monitor'].get('check_api_port', 9870)
            api_token = self.config['monitor'].get('check_api_auth_token', '')
            
            def on_trigger(payload):
                """API 触发回调"""
                end_time = datetime.now()
                info = self._message_builder.build_training_info(
                    start_time=self.start_time,
                    end_time=end_time,
                    project_name=payload.get(
                        'project_name', self.config['monitor']['project_name']
                    ),
                    method="API触发",
                    detail=payload.get('message', 'API 被动触发通知'),
                    gpu_info=None,
                )
                self.send_notification(info)

            api_server = ApiTriggerServer(api_port, api_token, on_trigger)
            api_server.start()

        elapsed_time = 0
        try:
            while not self.should_stop():
                flag, method, detail = self.is_training_complete()

                if flag:
                    end_time = datetime.now()

                    # 准备任务信息
                    training_info = self._message_builder.build_training_info(
                        start_time=self.start_time,
                        end_time=end_time,
                        project_name=project_name,
                        method=method,
                        detail=detail,
                        gpu_info=self.get_gpu_info() if self._should_include_gpu_info(method) else None
                    )

                    # 如果是目录监控触发，尝试获取详细报告数据
                    if method == "目录变化检测":
                        dir_monitor = self._monitor_manager.get_monitor("目录监控")
                        if dir_monitor and hasattr(dir_monitor, 'get_report_data'):
                            training_info['report'] = dir_monitor.get_report_data()

                    logger.info(f"任务已完成！总耗时: {training_info['duration']}")
                    self.send_notification(training_info)

                    # 持续模式保留当前目录索引，只重置计时并继续检测
                    if method == "目录变化检测":
                        dir_monitor = self._monitor_manager.get_monitor("目录监控")
                        continuous_enabled = bool(
                            self.config['monitor'].get('continuous_mode', False)
                            or getattr(dir_monitor, 'continuous_mode', False)
                        )
                        if dir_monitor and continuous_enabled:
                            logger.info("持续监控模式：保留目录索引，继续检测")
                            self.start_time = datetime.now()
                            elapsed_time = 0
                            continue

                    break

                # 响应式等待，以便能够快速响应停止信号
                # 将等待分解为最多 1 秒的小间隔，并兼容亚秒级测试间隔
                try:
                    interval_seconds = max(0.01, float(check_interval))
                except (TypeError, ValueError):
                    interval_seconds = 1.0
                wait_remaining = interval_seconds
                while wait_remaining > 0 and not self.should_stop():
                    step = min(1.0, wait_remaining)
                    time.sleep(step)
                    wait_remaining -= step

                elapsed_time += interval_seconds

                # 超时检查
                if timeout is not None and isinstance(timeout, (int, float)) and elapsed_time >= timeout:
                    logger.warning(f"监控超时，已等待 {elapsed_time} 秒")
                    break

                # 定期输出状态
                if logprint and elapsed_time % logprint < 1e-9:
                    logger.info(f"监控仍在进行中，已等待 {elapsed_time} 秒")
                    self._log_monitor_status()
        finally:
            if api_server is not None:
                api_server.stop()
                server = getattr(api_server, '_server', None)
                if server is not None:
                    try:
                        server.server_close()
                    except Exception:
                        pass
                thread = getattr(api_server, '_thread', None)
                if thread is not None:
                    thread.join(timeout=2.0)
    
    def _should_include_gpu_info(self, method: str) -> bool:
        """
        判断是否需要包含GPU信息
        
        Args:
            method: 触发方式
            
        Returns:
            是否包含GPU信息
        """
        return (method == "GPU功耗检测" or 
                self.config['monitor'].get('check_gpu_power_enabled', False) or
                self.config['webhook'].get('include_gpu_info', True) or
                self.config['generic_webhook'].get('enabled', False))
    
    def _log_monitor_status(self):
        """输出当前监控状态到日志"""
        if self.config['monitor'].get('check_log_enabled', False):
            log_mode = self.config['monitor'].get('check_log_mode', 'full')
            mode_str = "全量检测" if log_mode == 'full' else "增量检测"
            logger.info(f"日志检测模式: {mode_str}")


def main():
    """命令行入口函数"""
    parser = argparse.ArgumentParser(
        description="TaskNya - 任务监控和通知系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py                    # 使用默认配置
  python main.py --config my.yaml   # 使用自定义配置
        """
    )
    parser.add_argument(
        "--config", 
        help="配置文件路径（YAML格式）",
        default=None
    )
    parser.add_argument(
        "--trigger",
        action="store_true",
        help="跳过监控，直接向所有已启用渠道发送一次通知",
    )
    parser.add_argument(
        "--test-channel",
        type=str,
        default=None,
        choices=["webhook", "generic_webhook", "email", "wecom", "all"],
        help="测试指定通知渠道（无视是否启用），可选: webhook, generic_webhook, email, wecom, all",
    )
    parser.add_argument(
        "--message",
        type=str,
        default=None,
        help="手动触发时附带的自定义消息",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="覆盖配置中的 API 触发端口（启用 API 被动触发）",
    )
    
    args = parser.parse_args()

    if args.port is not None and not (1 <= args.port <= 65535):
        parser.error("--port 必须在 1 到 65535 之间")
    
    if args.test_channel:
        monitor = TrainingMonitor(config_path=args.config)
        now = datetime.now()
        training_info = monitor._message_builder.build_training_info(
            start_time=now,
            end_time=now,
            project_name=monitor.config['monitor']['project_name'],
            method="测试发送",
            detail=args.message or "CLI 测试通知渠道",
            gpu_info=None
        )
        
        channel = args.test_channel
        notifiers = {}
        if channel in ("webhook", "all"):
            cfg = dict(monitor.config.get('webhook', {}))
            cfg['enabled'] = True
            notifiers['飞书 Webhook'] = WebhookNotifier(cfg)
        if channel in ("generic_webhook", "all"):
            cfg = dict(monitor.config.get('generic_webhook', {}))
            cfg['enabled'] = True
            notifiers['通用 Webhook'] = GenericWebhookNotifier(cfg)
        if channel in ("email", "all"):
            cfg = dict(monitor.config.get('email', {}))
            cfg['enabled'] = True
            notifiers['邮件'] = EmailNotifier(cfg)
        if channel in ("wecom", "all"):
            cfg = dict(monitor.config.get('wecom', {}))
            cfg['enabled'] = True
            notifiers['企业微信'] = WeComNotifier(cfg)
        
        for name, notifier in notifiers.items():
            logger.info(f"正在测试 [{name}] ...")
            if notifier.send(training_info):
                logger.info(f"[{name}] 发送成功")
            else:
                logger.warning(f"[{name}] 发送失败")
        return
    
    if args.trigger:
        monitor = TrainingMonitor(config_path=args.config)
        now = datetime.now()
        training_info = monitor._message_builder.build_training_info(
            start_time=now,
            end_time=now,
            project_name=monitor.config['monitor']['project_name'],
            method="手动触发",
            detail=args.message or "CLI 手动触发通知",
            gpu_info=None
        )
        logger.info("手动触发通知...")
        success = monitor.send_notification(training_info)
        if success:
            logger.info("通知发送成功")
        else:
            logger.warning("部分或全部通知发送失败")
        return
    
    monitor = TrainingMonitor(config_path=args.config)
    if args.port is not None:
        monitor.config['monitor']['check_api_port'] = args.port
        monitor.config['monitor']['check_api_enabled'] = True
    monitor.start_monitoring()


if __name__ == "__main__":
    main()
