# TaskNya 多任务升级指南

## 升级内容

- 新增多任务控制台：支持任务 CRUD、草稿、版本冲突检测、配置热更新、独立监控线程与通知队列。
- 旧版 `configs/default.yaml` 首次启动时自动迁移为 `default` 任务（额外卡片迁移为 `default_2` 等），迁移只在首次执行，不会重复迁入。
- 任务配置、运行状态与历史记录保存到 `TASKNYA_DATA_DIR`（默认 `data/`，容器内为 `/app/data`）。
- 新任务的文件与目录二次确认等待默认均为 60 秒；显式配置为 `0` 时保持立即触发。

## 新界面入门

- 启动 `python webui.py` 后访问 `http://localhost:9870/`（Docker 默认映射 `9870:9870`）。`/` 为新版任务控制台，右上角仍可进入旧版控制台 `/legacy`。
- 点击“新建任务”，填写任务名称并选择起始模板（空白、单文件、日志、GPU、目录、WebDAV、HTTP、API 等）；创建后可在“监控配置”“通知与预览”“历史日志”页签中完成配置和排查。
- 编辑内容会自动保存为草稿，点击“保存并应用”后才会生效。运行中的任务修改检测项时会要求确认重建；名称、检查节奏和通知配置等热更新项通常无需重建。
- 每个任务可独立启动、停止和删除，并查看触发与通知投递历史；删除任务会同时删除其草稿和历史记录。

## 目录监控与数据源

- 本地目录使用 `check_directory_source: path`，在 `check_directory_path` 填写本地路径；`check_directory_recheck_delay` 为二次确认等待时间，新任务默认 60 秒，`0` 表示首次发现即触发。
- 定时全量校验项 `check_directory_full_verify_interval` 默认 300 秒，支持纯数字秒或时长字符串，设为 `0` 可关闭定时校验。它用于定期核对目录索引，兜底文件事件丢失、增量信息异常或仅有修改时间变化等情况，与二次确认延迟职责不同。
- 本地目录默认启用 `check_directory_watch: true`，会尝试使用可选依赖 `watchdog` 加速发现文件变化。未安装 `watchdog` 或系统不支持时会自动静默降级为常规扫描，不影响启动；文件事件仅作为扫描提示，仍需通过扫描、二次确认和定时全量校验确认真实变化。需要启用时执行 `pip install watchdog`。
- WebDAV 直连在“多文件感知”中将目录来源设为“WebDAV 直连”（`check_directory_source: webdav`），填写 `webdav_url`、可选 `webdav_username` 与 `webdav_password`，并将 `check_directory_path` 填为相对 WebDAV 根目录的路径，例如 `/projects/output`。
- WebDAV 直连只读，不会上传、修改或删除远程文件：读取使用 `PROPFIND`，服务器支持时优先使用 RFC 6578 `sync-collection`，不支持或 `sync-token` 失效时自动回退完整 `PROPFIND`。该模式不依赖本地挂载，也不启用本地 `watchdog`；已保存密码以 `***` 返回，编辑时留空表示保持原密码不变。

## 新任务消息样式

- 新版界面新建任务的通用 Webhook 默认使用 `generic_webhook.style: text`（简洁文本），适合 QQ 等通过 Webhook 中转的纯文本推送；也可切换为 `markdown`（结构化 Markdown）或 `custom`（自定义 JSON）。
- `text` 与 `markdown` 由 TaskNya 自动生成请求 Body 的 `content`，并保留原 JSON 中的其他字段（如 `umo`、`message_type`）；明细条数由 `generic_webhook.max_items` 控制，超出时合并为剩余条数提示，可选 `generic_webhook.report_url` 会作为报告链接输出。
- 渲染或预览 `text` / `markdown` 时，会从原 Body JSON 的 `content` 模板中提取静态 `http(s)` 链接（含中文标签与附带提取码），去除 emoji、忽略含 `${...}` 变量的行并按链接去重，按原顺序展示在末尾、名言之前；`custom` 保持原模板行为不变。
- 通用 Webhook 三种样式均支持 `generic_webhook.include_anime_quote`（界面“显示名言”开关）：`text` 在末尾追加一句，`markdown` 在末尾追加 `> ` 引用，`custom` 有 `${anime_quote}` 时在原位置替换、无占位符但含 `content` 且显式开启时追加在末尾。关闭时既不请求也不展示语录；旧配置未显式指定该字段时按原 `body` 是否包含 `${anime_quote}` 推断，包含占位符时切换样式会保持开启。合并后的单条通知只追加一次语录；预览使用本地示例，不联网。
- `custom` 继续按原 `body` 模板执行 `${...}` 变量替换。旧配置未显式设置 `style` 时按 `custom` 处理，以保持原有消息格式兼容。

## 历史配置沿用

- 保留原 `TASKNYA_DATA_DIR`（默认 `data/`，容器内为 `/app/data`）即可沿用已迁移的任务、草稿、配置版本和历史记录；升级时不要删除其中的 `tasks.db`。
- 旧版 `configs/default.yaml` 不会被迁移修改，仍可供旧版控制台和回滚使用。首次启动时它会迁入 `default`，带 `__N` 后缀的额外卡片迁为 `default_N`；迁移完成后任务均为停止状态，且写入迁移标记后不会再次导入，后续修改该 YAML 或删除已迁移任务都不会自动重建。
- 其他历史配置文件（如 `configs/xxx.yaml`）不会自动导入任务列表；可在 `/legacy` 中加载查看，再在新界面新建任务手工沿用其检测与通知设置。若尚未执行首次迁移，也可先将待沿用配置放到 `configs/default.yaml`，再使用新的数据目录启动。

## 旧版监控与 default 任务

- 旧版监控对应新端的 `default` 任务，两者不能同时启动。
- 旧版监控运行时启动新端 `default` 任务会返回冲突提示，不会自动停止旧版监控。
- 新端 `default` 任务活动时启动旧版监控同样会被阻止并提示原因。
- 草稿保存、配置编辑、其他新任务均不影响正在运行的旧版监控；`default` 之外的新任务也可以与旧版监控并行运行。
- 原有旧接口（`/api/monitor/*`、`/api/config/*`、`/api/trigger` 等）继续保留，旧配置页面入口为 `/legacy`。

## Docker 部署

镜像构建会忽略本地 `data/`、`logs/`、`.venv/`、`.env` 及本地配置，仅保留 `configs/templates/` 与示例配置模板。

```bash
docker compose up -d --build
```

`docker-compose.yml` 将 `./data` 挂载到容器 `/app/data`，升级或重建容器后任务与历史不会丢失。如需沿用旧配置，可启用 `docker-compose.yml` 中注释掉的 `./configs:/app/configs` 挂载并确保宿主机存在 `configs/default.yaml`。

健康检查访问 `http://localhost:9870/`，仅在 HTTP 成功时返回 0；服务异常或返回 4xx/5xx 时返回非 0，容器会被标记为不健康。

## 迁移与测试注意事项

- 迁移保留旧版默认的 OR 条件与目录持续规则；旧配置启用检测但未写二次确认延迟时，单文件按 0 秒、目录按 20 秒补齐，新任务仍为 60 秒。额外 `__N` 卡片只启用自身声明的检测开关，不继承基础卡片未声明的检测项。
- 手动验证迁移应使用临时 `TASKNYA_DATA_DIR`、`TASKNYA_CONFIG_DIR` 和临时 YAML，不要通过清空正式数据库重复触发迁移；升级前仍需备份 `configs/`、`data/`、`logs/`。
- 测试命令：`/tmp/tn-accept/env/bin/python -m pytest`。测试应在隔离环境执行，不连接生产服务、不使用真实密钥、不发送真实通知；WebDAV 与通知投递使用模拟，系统未安装 `watchdog` 时相关真实监听用例会跳过，降级逻辑仍由测试覆盖。

## 升级与回滚建议

1. 升级前备份宿主机 `configs/default.yaml`、`data/` 与 `logs/`。
2. 停止旧进程后启动新版本，首次访问控制台确认默认任务已迁移且处于停止状态。
3. 先停止旧版监控，再在新控制台启动迁移后的 `default` 任务；确认结果后再启用其他任务。
4. 如需回滚，停止新服务并恢复备份的 `configs/default.yaml` 与旧版程序即可。
