# TaskNya 多任务升级指南

## 升级内容

- 新增多任务控制台：支持任务 CRUD、草稿、版本冲突检测、配置热更新、独立监控线程与通知队列。
- 移除旧版控制台：`/legacy` 页面、旧版页面专用静态资源、`/api/config/*`、`/api/monitor/*`、`/ws` 等旧控制台独占接口及依赖均已删除，不再提供新旧界面兼容切换。
- 旧版 `configs/default.yaml` 首次启动时自动迁移为 `default` 任务（额外卡片迁移为 `default_2` 等），迁移只在首次执行，不会重复迁入。
- 任务配置、运行状态与历史记录保存到 `TASKNYA_DATA_DIR`（默认 `data/`，容器内为 `/app/data`）。
- 新任务的文件与目录稳定性检测窗口默认均为 60 秒；显式配置为 `0` 时保持立即触发。

## 新界面入门

- 启动 `python webui.py` 后访问 `http://localhost:9870/`（Docker 默认映射 `9870:9870`）。`/` 为唯一任务控制台。
- 点击“新建任务”，填写任务名称并选择起始模板（空白、单文件、日志、GPU、目录、WebDAV、HTTP、API 等）；创建后可在“监控配置”“通知与预览”“历史日志”页签中完成配置和排查。
- 编辑内容会自动保存为草稿，点击“保存并应用”后才会生效。运行中的任务修改检测项时会要求确认重建；名称、检查节奏和通知配置等热更新项通常无需重建。
- 每个任务可独立启动、停止和删除，并查看触发与通知投递历史；删除任务会同时删除其草稿和历史记录。

## 目录监控与数据源

- 本地目录使用 `check_directory_source: path`，在 `check_directory_path` 填写本地路径；`check_directory_recheck_delay` 复用为文件稳定性检测的稳定时长，新任务默认 60 秒，`0` 表示首次发现即触发。
- 定时全量校验项 `check_directory_full_verify_interval` 默认 300 秒，支持纯数字秒或时长字符串，设为 `0` 可关闭定时校验。它用于定期核对目录索引，兜底文件事件丢失、增量信息异常或仅有修改时间变化等情况，与文件稳定性检测职责不同。
- 本地目录默认启用 `check_directory_watch: true`，会尝试使用可选依赖 `watchdog` 加速发现文件变化。未安装 `watchdog` 或系统不支持时会自动静默降级为常规扫描，不影响启动；文件事件仅作为扫描提示，仍需通过扫描、文件稳定性检测和定时全量校验确认真实变化。需要启用时执行 `pip install watchdog`。
- WebDAV 直连在“多文件感知”中将目录来源设为“WebDAV 直连”（`check_directory_source: webdav`），填写 `webdav_url`、可选 `webdav_username` 与 `webdav_password`，并将 `check_directory_path` 填为相对 WebDAV 根目录的路径，例如 `/projects/output`。
- WebDAV 直连只读，不会上传、修改或删除远程文件：读取使用 `PROPFIND`，服务器支持时优先使用 RFC 6578 `sync-collection`，不支持或 `sync-token` 失效时自动回退完整 `PROPFIND`。该模式不依赖本地挂载，也不启用本地 `watchdog`；已保存密码以 `***` 返回，编辑时留空表示保持原密码不变。

## 文件稳定性检测与目录智能合并

文件与目录监控统一使用“文件稳定性检测”：首次发现变化后先在稳定时长内持续观察，文件连续稳定不再变化才确认触发通知。相关字段均位于配置的 `monitor` 段，时长单位为秒，支持浮点数（例如 `0.5`、`1.5`），也兼容数字字符串与时长字符串；前端会在单文件感知卡片中显示稳定时长与采样间隔，在目录监控卡片中按需显示智能合并、分目录分组与分卷折叠控件。

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `check_interval` | 60 秒 | 任务巡检间隔；生产环境设为 120 秒，其他场景保持原值不变。 |
| `check_directory_recheck_delay` | 60 秒 | 目录监控的稳定时长（复用原字段）；`0` 表示不等稳定窗口直接触发，生产环境设为 120 秒。 |
| `check_directory_sample_interval` | 30 秒 | 目录稳定性检测的采样间隔；有效采样间隔不会超过稳定时长，稳定时长为 `0` 时不需要采样。 |
| `check_file_recheck_delay` | 60 秒 | 单文件监控的稳定时长，语义与目录字段一致。 |
| `check_file_sample_interval` | 30 秒 | 单文件稳定性检测的采样间隔，与目录字段同义。 |

- 稳定时长与采样间隔均支持浮点秒；采样间隔需大于 `0`，稳定时长可为 `0`。
- 智能合并在短时间内多次稳定性检测通过时合并为一条通知，整批真实文件明细以及新增、修改、删除计数都会完整保留，不会删减或虚构数据。相关字段如下：

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `check_directory_merge_enabled` | `false` | 是否启用智能合并；生产环境显式设为 `true`。 |
| `check_directory_merge_quiet` | 150 秒 | 静默时长：最后一次变化后持续无新变化达到该时长才合并推送。 |
| `check_directory_merge_max_wait` | 600 秒 | 最长等待：从首次待推送变化起最多等待的时长，到期立即合并推送。 |
| `check_directory_merge_min_interval` | 600 秒 | 推送最小间隔：相邻两次合并推送至少间隔的时长。 |

- 智能合并的秒字段同样支持浮点；校验关系为 `check_directory_merge_min_interval <= check_directory_merge_max_wait`、`check_directory_merge_quiet <= check_directory_merge_max_wait`、`check_directory_merge_max_wait > 0`。
- 报告整理字段只影响展示方式，整批真实明细与计数保留：
  - `check_directory_group_by_folder`（默认 `false`）：按文件所在目录分组展示明细；生产环境显式设为 `true`。
  - `check_directory_fold_volumes`（默认 `false`）：按卷折叠文件明细；生产环境显式设为 `true`。
  - `check_directory_fold_min`（默认 `3`）：分卷折叠最低数量，必须为不小于 `2` 的整数；仅当该卷文件数量达到阈值时折叠。
- 报告 `report` 字典会携带 `group_by_folder`、`fold_volumes`、`fold_min` 三个键，值直接读取当前任务的 `monitor` 配置，通知渲染据此决定是否分组、折叠及折叠阈值；既有通知模板、链接、名言、样式与 Webhook 路由保持不变。

## 新任务消息样式

- 新版界面新建任务的通用 Webhook 默认使用 `generic_webhook.style: text`（简洁文本），适合 QQ 等通过 Webhook 中转的纯文本推送；也可切换为 `markdown`（结构化 Markdown）或 `custom`（自定义 JSON）。
- `text` 与 `markdown` 由 TaskNya 自动生成请求 Body 的 `content`，并保留原 JSON 中的其他字段（如 `umo`、`message_type`）；明细条数由 `generic_webhook.max_items` 控制，超出时合并为剩余条数提示，可选 `generic_webhook.report_url` 会作为报告链接输出。
- 渲染或预览 `text` / `markdown` 时，会从原 Body JSON 的 `content` 模板中提取静态 `http(s)` 链接，支持 `[标签](https://...)`、`<https://...>` 自动链接及旧式“上一行标签 + 下一行裸 URL”；标签会去除 emoji，含 `${...}` 变量的动态 URL 不提取，并按链接去重、按原顺序展示在末尾、名言之前。`text` 保持简洁文本语义（标签与地址分行），`markdown` 输出单行 `[标签](URL)`（无标签时为 `<URL>`）并保留提取码等后缀，便于官方 Bot 点击；`custom` 保持原模板行为不变。
- 通用 Webhook 三种样式均支持 `generic_webhook.include_anime_quote`（界面“显示名言”开关）：`text` 在末尾追加一句，`markdown` 在末尾追加 `> ` 引用，`custom` 有 `${anime_quote}` 时在原位置替换、无占位符但含 `content` 且显式开启时追加在末尾。关闭时既不请求也不展示语录；旧配置未显式指定该字段时按原 `body` 是否包含 `${anime_quote}` 推断，包含占位符时切换样式会保持开启。合并后的单条通知只追加一次语录；预览使用本地示例，不联网。
- `custom` 继续按原 `body` 模板执行 `${...}` 变量替换。旧配置未显式设置 `style` 时按 `custom` 处理，以保持原有消息格式兼容。

## 历史配置沿用

- 保留原 `TASKNYA_DATA_DIR`（默认 `data/`，容器内为 `/app/data`）即可沿用已迁移的任务、草稿、配置版本和历史记录；升级时不要删除其中的 `tasks.db`。
- 旧版 `configs/default.yaml` 不会被迁移修改，可继续保留用于备份或回滚。首次启动时它会迁入 `default`，带 `__N` 后缀的额外卡片迁为 `default_N`；迁移完成后任务均为停止状态，且写入迁移标记后不会再次导入，后续修改该 YAML 或删除已迁移任务都不会自动重建。
- 其他历史配置文件（如 `configs/xxx.yaml`）不会自动导入任务列表，也不能再通过已移除的 `/legacy` 页面加载；请在任务控制台新建任务并手工沿用其检测与通知设置。若尚未执行首次迁移，也可先将待沿用配置放到 `configs/default.yaml`，再使用新的数据目录启动。

## 旧版控制台移除与保留能力

- `/legacy` 页面入口、`index.html`、旧版 `main.js`、`style.css`、`themes.css`、`theme.js` 以及旧版 WebSocket 推送已移除，访问这些地址会返回 404。
- 旧控制台独占的 `/api/config/*`、`/api/monitor/*` 路由已移除，不再提供旧配置的页面保存、应用或旧监控线程控制。
- 非旧控制台能力继续保留：任务 API（`/api/tasks/*`）、任务通知预览（`/api/tasks/preview`）、通知渠道测试（`/api/test-notification/<channel>`）、对外触发接口（`/api/trigger`）与 CLI（`main.py`）均可继续使用。
- `default` 任务迁移后由任务控制台独立管理；任务之间可并行运行，不再存在旧版监控与 `default` 任务的启动冲突。

## Docker 部署

镜像构建会忽略本地 `data/`、`logs/`、`.venv/`、`.env` 及本地配置，仅保留 `configs/templates/` 与示例配置模板。

```bash
docker compose up -d --build
```

`docker-compose.yml` 将 `./data` 挂载到容器 `/app/data`，升级或重建容器后任务与历史不会丢失。如需沿用旧配置，可启用 `docker-compose.yml` 中注释掉的 `./configs:/app/configs` 挂载并确保宿主机存在 `configs/default.yaml`。

健康检查访问 `http://localhost:9870/`，仅在 HTTP 成功时返回 0；服务异常或返回 4xx/5xx 时返回非 0，容器会被标记为不健康。

## 迁移与测试注意事项

- 迁移保留旧版默认的 OR 条件与目录持续规则；旧配置启用检测但未写稳定性检测窗口时，单文件按 0 秒、目录按 20 秒补齐，新任务仍为 60 秒；新增的采样间隔、智能合并与报告整理字段会在读取旧配置时补齐默认值，不覆盖已有配置。额外 `__N` 卡片只启用自身声明的检测开关，不继承基础卡片未声明的检测项。
- 手动验证迁移应使用临时 `TASKNYA_DATA_DIR`、`TASKNYA_CONFIG_DIR` 和临时 YAML，不要通过清空正式数据库重复触发迁移；升级前仍需备份 `configs/`、`data/`、`logs/`。
- 测试命令：`/tmp/tn-accept/env/bin/python -m pytest`。测试应在隔离环境执行，不连接生产服务、不使用真实密钥、不发送真实通知；WebDAV 与通知投递使用模拟，系统未安装 `watchdog` 时相关真实监听用例会跳过，降级逻辑仍由测试覆盖。

## 升级与回滚建议

1. 升级前备份宿主机 `configs/default.yaml`、`data/` 与 `logs/`。
2. 停止旧进程后启动新版本，首次访问控制台确认默认任务已迁移且处于停止状态。
3. 检查迁移后的 `default` 任务配置与通知渠道，确认无误后再启动任务并启用其他任务。
4. 如需回滚，停止新服务并恢复备份的 `configs/default.yaml`、`data/` 与旧版程序即可。
