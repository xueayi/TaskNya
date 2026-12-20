# TaskNya API 参考

[项目主页](../README.md) | [用户指南](user_guide.md) | [CLI 使用指南](cli_usage.md) | [开发手册](DEVELOPMENT.md)

> 版本: 1.2.0
> 更新日期: 2026-04-28

---

## 目录

- [Web REST API](#1-web-rest-api)
    - [任务控制台](#11-任务控制台)
    - [通知测试](#12-通知测试)
    - [手动触发通知](#13-手动触发通知)
- [CLI 被动触发 API](#2-cli-被动触发-api)
- [核心类接口 (Python)](#3-核心模块接口)

---

## 1. Web REST API

基础 URL: `http://<host>:9870/api`

### 1.1 任务控制台

任务控制台通过 `/api/tasks` 系列接口管理独立任务：

- `GET /api/tasks`：列出任务
- `POST /api/tasks`：创建任务
- `GET /api/tasks/<task_id>`：获取任务详情
- `PUT /api/tasks/<task_id>`：保存并应用任务配置
- `PUT /api/tasks/<task_id>/draft`：保存草稿
- `POST /api/tasks/<task_id>/start` / `stop`：启动或停止任务
- `POST /api/tasks/<task_id>/trigger`：触发指定任务的 API 通知
- `GET /api/tasks/<task_id>/history`：查询投递与触发历史
- `DELETE /api/tasks/<task_id>`：删除任务
- `POST /api/tasks/preview`：使用模拟文件事件渲染通知预览，不联网

旧版控制台独占接口 `/api/config/*`、`/api/monitor/*` 与 `/ws` 已移除。

---

### 1.2 通知测试

#### `POST /api/test-notification/<channel>`

使用请求体中的配置测试指定通知渠道，无需先启用渠道。

- `channel`: `webhook` / `generic_webhook` / `email` / `wecom`
- 请求体: `{"config": {...完整配置...}}`

响应示例：

```json
{"status": "success", "message": "飞书 Webhook测试发送成功"}
```

---

### 1.3 手动触发通知

#### `POST /api/trigger`

跳过检测流程，直接向所有已启用的通知渠道发送通知，适用于外部系统集成。

> CLI 模式使用相同路径 `/api/trigger`，请求体和认证方式完全相同。
> Web 服务模式下随服务自动可用；CLI 模式需在配置中启用 `check_api_enabled`。

**请求头（可选）:**

```
Authorization: Bearer <token>
```

> 仅当配置了 `monitor.check_api_auth_token` 时需要。

**请求体（可选）:**

```json
{
    "message": "自定义消息内容",
    "project_name": "项目名称"
}
```

- `message` — 触发详情，默认 `"Web UI 手动触发通知"`
- `project_name` — 覆盖配置中的项目名称

**响应示例:**

```json
{
    "status": "success",
    "message": "通知已触发",
    "results": {
        "webhook": true,
        "email": true,
        "wecom": true,
        "generic_webhook": true
    }
}
```

**curl 示例:**

```bash
# 触发通知
curl -X POST http://localhost:9870/api/trigger \
  -H "Content-Type: application/json" \
  -d '{"message": "手动测试"}'

# 带认证
curl -X POST http://localhost:9870/api/trigger \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your_token" \
  -d '{"message": "手动测试", "project_name": "MyProject"}'
```

## 2. CLI 被动触发 API

当配置中启用 `check_api_enabled` 后，CLI 模式（`main.py`）会在指定端口启动轻量 HTTP 服务，接收外部请求直接触发通知。

- **默认端口**: `9870`（配置项 `check_api_port`）
- **路径与 Web UI 完全一致**：`/api/trigger`、`/api/health`

### 3.1 触发通知

#### `POST /api/trigger`

请求格式与 [手动触发通知](#13-手动触发通知) 完全相同。

**响应:**

```json
{"status": "ok", "message": "通知已触发"}
```

**错误响应:**

| 状态码 | 含义 |
| :--- | :--- |
| 401 | Token 认证失败 |
| 404 | 路径不存在 |
| 500 | 回调执行异常 |

### 3.2 健康检查

#### `GET /api/health`

**响应:**

```json
{"status": "ok"}
```

**curl 示例:**

```bash
# 触发通知（CLI 和 Web UI 路径相同）
curl -X POST http://localhost:9870/api/trigger \
  -H "Content-Type: application/json" \
  -d '{"message": "训练完成"}'

# 健康检查
curl http://localhost:9870/api/health
```

---

## 3. 核心模块接口

如果你希望将 TaskNya 作为库集成到自己的脚本中，可以调用以下核心类。

### 3.1 `MonitorManager`

监控逻辑的聚合者，负责按需调用各监控器并返回检测结果。

```python
from core.monitor import MonitorManager

manager = MonitorManager(config['monitor'])
triggered, method, detail = manager.check()
```

内置监控器：

| 监控器 | 配置前缀 | 说明 |
| :--- | :--- | :--- |
| `FileMonitor` | `check_file_*` | 单文件存在/删除检测 |
| `LogMonitor` | `check_log_*` | 日志关键词检测（全量/增量） |
| `GpuMonitor` | `check_gpu_power_*` | GPU 功耗阈值检测 |
| `DirectoryMonitor` | `check_directory_*` | 目录文件变化检测 |
| `HttpMonitor` | `check_http_*` | HTTP 轮询检测 |

### 3.2 `ApiTriggerServer`

CLI 模式下的被动触发 HTTP 服务。

```python
from core.monitor.api_trigger import ApiTriggerServer

server = ApiTriggerServer(
    port=9870,
    auth_token="optional_token",
    trigger_callback=lambda body: print(body),
)
server.start()
# ... 后续逻辑 ...
server.stop()
```

### 3.3 `ConfigManager`

配置系统门面，支持加载、保存、合并与校验。

```python
from core.config import ConfigManager, DEFAULT_CONFIG

manager = ConfigManager(config_dir="./configs")
config = manager.load_config()
full_config = manager.merge_config(user_data, DEFAULT_CONFIG)
```

### 3.4 通知器

所有通知器继承相同接口，通过 `.send(training_info)` 发送通知。

```python
from core.notifier import WebhookNotifier, EmailNotifier, WeComNotifier, GenericWebhookNotifier

notifier = WebhookNotifier(config['webhook'])
if notifier.enabled:
    success = notifier.send(training_info)
```

| 通知器 | 配置节 | 说明 |
| :--- | :--- | :--- |
| `WebhookNotifier` | `webhook` | 飞书机器人（Interactive 卡片/Text） |
| `EmailNotifier` | `email` | SMTP 邮件通知 |
| `WeComNotifier` | `wecom` | 企业微信群机器人 |
| `GenericWebhookNotifier` | `generic_webhook` | 通用 HTTP Webhook |

---

## 4. 响应规范

所有 Web REST API 均返回标准 JSON 结构：

- **成功**: `{"status": "success", ...}`
- **失败**: `{"status": "error", "message": "Reason"}`

HTTP 状态码：

| 状态码 | 含义 |
| :--- | :--- |
| 200 | 操作成功 |
| 400 | 请求参数错误 |
| 401 | 认证失败 |
| 404 | 资源不存在 |
| 500 | 服务器内部错误 |

---

*更多底层细节请参考代码中的 Docstrings。*
