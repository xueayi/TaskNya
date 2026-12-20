# -*- coding: utf-8 -*-
"""
WebSocket 处理模块

管理 WebSocket 连接、消息广播和日志推送。
每个连接拥有独立消息队列，避免多个客户端争抢同一条消息。
"""

import json
import queue
import logging
import time
import threading
from datetime import datetime
from typing import Set, Any, Dict, Optional


class WebSocketLogHandler(logging.Handler):
    """
    日志处理器，将日志消息发送到队列

    用于在 WebSocket 中实时推送日志消息。
    """

    def __init__(self, message_queue: queue.Queue):
        """
        初始化日志处理器

        Args:
            message_queue: 消息队列
        """
        super().__init__()
        self.message_queue = message_queue

    def emit(self, record):
        """发送日志记录到队列"""
        try:
            log_entry = self.format(record)
            self.message_queue.put(log_entry)
        except Exception:
            self.handleError(record)


class _BroadcastQueue(queue.Queue):
    """
    兼容旧接口的广播队列。

    写入时同时保存到共享队列（兼容测试/旧代码）并扇出到每个连接队列。
    """

    def __init__(self, manager: "WebSocketManager", maxsize: int = 1000):
        super().__init__(maxsize=maxsize)
        self._manager = manager

    def put(self, item, block=True, timeout=None):
        try:
            super().put(item, block=False)
        except queue.Full:
            try:
                super().get_nowait()
            except queue.Empty:
                pass
            try:
                super().put(item, block=False)
            except queue.Full:
                pass
        self._manager._fanout(item)


class WebSocketManager:
    """
    WebSocket 连接管理器

    管理所有 WebSocket 客户端连接，提供消息广播功能。

    Attributes:
        clients (Set): 连接的客户端集合
        message_queue (Queue): 兼容旧接口的广播队列
    """

    def __init__(self, client_queue_size: int = 500):
        """初始化 WebSocket 管理器"""
        self.clients: Set[Any] = set()
        self._client_queues: Dict[Any, queue.Queue] = {}
        self._client_queue_size = client_queue_size
        self.message_queue = _BroadcastQueue(self)
        self._lock = threading.Lock()

    def add_client(self, ws, client_queue: Optional[queue.Queue] = None):
        """
        添加客户端

        Args:
            ws: WebSocket 连接对象
            client_queue: 该连接专属的消息队列
        """
        with self._lock:
            self.clients.add(ws)
            if client_queue is not None:
                self._client_queues[ws] = client_queue
            elif ws not in self._client_queues:
                self._client_queues[ws] = queue.Queue(maxsize=self._client_queue_size)

    def remove_client(self, ws):
        """
        移除客户端

        Args:
            ws: WebSocket 连接对象
        """
        with self._lock:
            self.clients.discard(ws)
            self._client_queues.pop(ws, None)

    def _fanout(self, item: Any):
        """向每个已连接客户端各自的队列投递一份消息"""
        with self._lock:
            client_queues = list(self._client_queues.values())

        for client_queue in client_queues:
            try:
                client_queue.put_nowait(item)
            except queue.Full:
                try:
                    client_queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    client_queue.put_nowait(item)
                except queue.Full:
                    pass

    def broadcast(self, message_type: str, data: Any):
        """
        广播消息给所有客户端

        Args:
            message_type: 消息类型
            data: 消息数据
        """
        message = json.dumps({
            'type': message_type,
            'data': data
        })

        dead_clients = set()

        with self._lock:
            clients = list(self.clients)
            for client in clients:
                try:
                    client.send(message)
                except Exception:
                    dead_clients.add(client)

            for client in dead_clients:
                self.clients.discard(client)
                self._client_queues.pop(client, None)

    def broadcast_status(self, status: str):
        """
        广播状态变更

        Args:
            status: 状态字符串
        """
        message = {
            'type': 'status',
            'data': {'status': status}
        }
        self.message_queue.put(message)

    @staticmethod
    def _is_connected(ws) -> bool:
        try:
            return bool(getattr(ws, 'connected', True))
        except Exception:
            return False

    def handle_connection(self, ws, get_monitor_status):
        """
        处理 WebSocket 连接

        Args:
            ws: WebSocket 连接对象
            get_monitor_status: 获取监控状态的回调函数
        """
        logger = logging.getLogger(__name__)

        if not self._is_connected(ws):
            logger.warning("WebSocket连接未成功建立")
            return

        client_queue: queue.Queue = queue.Queue(maxsize=self._client_queue_size)
        self.add_client(ws, client_queue)
        last_ping = datetime.now()
        connection_active = True

        try:
            # 发送初始状态
            status = get_monitor_status()
            try:
                ws.send(json.dumps({
                    'type': 'status',
                    'data': {'status': status}
                }))
            except Exception as e:
                logger.error(f"发送初始状态失败: {str(e)}")
                return

            while connection_active and self._is_connected(ws):
                try:
                    # 心跳检测
                    now = datetime.now()
                    if (now - last_ping).total_seconds() > 30:
                        try:
                            ws.send(json.dumps({'type': 'ping'}))
                            last_ping = now
                        except Exception as e:
                            logger.warning(f"WebSocket心跳检测失败: {str(e)}")
                            break

                    # 只消费当前连接自己的队列，避免多连接互相抢消息
                    messages_processed = 0
                    max_messages_per_batch = 20

                    while messages_processed < max_messages_per_batch:
                        try:
                            log_message = client_queue.get_nowait()
                        except queue.Empty:
                            break

                        if not self._is_connected(ws):
                            break

                        try:
                            if isinstance(log_message, dict) and log_message.get('type') == 'status':
                                ws.send(json.dumps(log_message))
                            elif isinstance(log_message, dict):
                                ws.send(json.dumps(log_message))
                            else:
                                ws.send(json.dumps({
                                    'type': 'log',
                                    'message': log_message
                                }))
                            messages_processed += 1
                        except Exception as e:
                            logger.error(f"发送消息失败: {str(e)}")
                            connection_active = False
                            break

                    time.sleep(0.05)

                except Exception as e:
                    logger.error(f"消息处理循环出错: {str(e)}")
                    if not self._is_connected(ws):
                        break

        except Exception as e:
            logger.error(f"WebSocket连接处理出错: {str(e)}")
        finally:
            self.remove_client(ws)
            if self._is_connected(ws):
                try:
                    ws.close()
                except Exception:
                    pass
            logger.info("WebSocket连接已清理完成")

    def get_log_handler(self) -> WebSocketLogHandler:
        """
        获取日志处理器

        Returns:
            配置好的日志处理器
        """
        handler = WebSocketLogHandler(self.message_queue)
        handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
        return handler
