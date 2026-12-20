# TaskNya 多任务升级指南

## 升级内容

- 新增多任务控制台：支持任务 CRUD、草稿、版本冲突检测、配置热更新、独立监控线程与通知队列。
- 旧版 `configs/default.yaml` 首次启动时自动迁移为 `default` 任务（额外卡片迁移为 `default_2` 等），迁移只在首次执行，不会重复迁入。
- 任务配置、运行状态与历史记录保存到 `TASKNYA_DATA_DIR`（默认 `data/`，容器内为 `/app/data`）。
- 新任务的文件与目录二次确认等待默认均为 60 秒；显式配置为 `0` 时保持立即触发。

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

`docker-compose.yml` 将 `./data` 挂载到容器 `/app/data`，升级或重建容器后任务与历史不会丢失。如需沿用旧配置，可取消 `./configs:/app/configs` 挂载并确保宿主机存在 `configs/default.yaml`。

健康检查访问 `http://localhost:9870/`，仅在 HTTP 成功时返回 0；服务异常或返回 4xx/5xx 时返回非 0，容器会被标记为不健康。

## 升级与回滚建议

1. 升级前备份宿主机 `configs/default.yaml`、`data/` 与 `logs/`。
2. 停止旧进程后启动新版本，首次访问控制台确认默认任务已迁移且处于停止状态。
3. 先停止旧版监控，再在新控制台启动迁移后的 `default` 任务；确认结果后再启用其他任务。
4. 如需回滚，停止新服务并恢复备份的 `configs/default.yaml` 与旧版程序即可。
