# 攀岩馆岩点换批测项迁移复核

飞檐攀岩的跨店维护组，负责新岩点供应批换批后的抽检交接。 按门店记录的测项、实验室复查读数以及同期岩点分组。

- 整个连锁合并统计会掩盖门店内关联
- 旧跑表没有逐店方向一致性
- 新门店常直接沿用仅在局部门店成立的测项

验收负责人拿到跨店沿用、当地复核及反向关联调查的测项清单。

## 模型与模块

算法为 按门店分组的稳健关联与反向关联稽核。主要业务模块为门店验收记录、测项稳定性、跨店移交清单。相关性和迁移检查基于合成门店，不表达因果关系。

## 启动与接口

业务入口为 FastAPI JSON 与 CSV。`/api/openapi.json` 提供接口契约，`/api/spec` 提供本项目列名、参数范围和请求示例参数。

| 服务 | 作用 | 本机映射 |
|---|---|---|
| gateway | Nginx API 反向代理 | `127.0.0.1:18461` |
| backend | FastAPI 认证、台账、运行和审计 | `127.0.0.1:19461` |
| worker | 顺序处理分析任务并提交结果 | 容器网络 |
| db | MySQL 持久化 | `127.0.0.1:17961` |
| redis | 唤醒计算 worker | 容器网络 |

`Docker Compose` 中 API 和 worker 使用同一本地 Python 3.11 镜像。数据库负责保存任务，Redis 用于唤醒，worker 同时轮询待办。演示模式启动时初始化一次，也可手工运行 `docker compose exec -T backend python -m scripts.seed_demo`。修改 JWT 密钥可在 `.env` 设置 `JWT_SECRET`。数据库演示配置和绑定均面向本机；`SEED_DEMO=false` 时不会自动创建演示账号或台账。此版本每栈运行一个 worker。

| 账号 | 权限 |
|---|---|
| `analyst@demo.local` | 导入、查看原始台账、提交分析、查看结果 |
| `admin@demo.local` | 分析员权限，以及批准或退回结果、查审计 |
| `viewer@demo.local` | 看台账摘要、获批结果及正式导出 |

三个演示账号的口令均为 `Demo-2611!`。

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18461/api/health
```

可用下面的脚本验证三个登录，取原始 CSV 并重新导入。重复导入同名台账会返回 409。

```bash
#!/usr/bin/env bash
set -euo pipefail
base=http://127.0.0.1:18461/api
login() {
  curl -fsS "$base/auth/login" -H 'Content-Type: application/json'     --data "{\"email\":\"$1@demo.local\",\"password\":\"Demo-2611!\"}" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}
analyst=$(login analyst)
admin=$(login admin)
viewer=$(login viewer)
curl -fsS "$base/spec"
curl -fsS "$base/datasets/demo.csv" -H "Authorization: Bearer $analyst" -o /tmp/yangyang-hold-stability-demo.csv
python3 -c 'import json,sys; print(json.dumps({"name":"验收回导台账","csv":open(sys.argv[1],encoding="utf-8-sig").read()}))'   /tmp/yangyang-hold-stability-demo.csv | curl -fsS "$base/datasets" -H "Authorization: Bearer $analyst"   -H 'Content-Type: application/json' --data-binary @-
```

## 一班的验收流程

1. 08:20，分析员导入 `yangyang-hold-stability-demo.csv` 的演示副本，记录 `POST /api/datasets` 返回的 `id` 和校验值。
2. 08:25，核对 `GET /api/datasets/{id}?limit=3` 的读数和 `/api/spec` 的参数。
3. 08:30，调用 `POST /api/runs`，发送 `{"dataset_id": 2, "label": "交班试算", "settings": {}}`，替换为实际导入 ID。空设置使用项目默认参数。
4. 08:31，轮询 `GET /api/runs/{run_id}` 至 `completed` 或 `failed`，核对 `metrics`、`items`、`details`。
5. 08:40，负责人调用 `POST /api/runs/{run_id}/review`，发送 `{"decision":"approved","note":"已核对输入、计算和业务建议"}`。
6. 08:45，使用查阅账号下载 `GET /api/runs/{run_id}/export/items` 与 `/export/metrics`。写入请求和私有读取需要 `Authorization: Bearer <access_token>`。
7. 08:50，负责人在 `GET /api/audit` 核对导入、排队、执行、完成及复核状态。

状态和角色集中在 `backend/src/constants/workflow.py`，由 API schema、服务和数据表引用。项目模型在 `backend/src/domain`，依次包含数据契约、演示采样、行校验、拟合、评估和业务决策。项目首次在容器数据库运行时由 `backend/migrations/bootstrap.py` 建表，已存在的旧库启动时自动补齐更正工作流所需列，历史运行与复核不受影响。用 `docker compose down` 停止，演示验收完成后可用 `docker compose down -v --remove-orphans` 移除演示卷。

## 晚到检定记录的更正流程

实验室晚到的检定记录可能指出已签发测项使用了错误读数。更正只追加入账，原始台账与原签发运行始终保留可查：

1. 分析员对已导入台账调用 `POST /api/datasets/{id}/corrections`，提交 `record_id`、`field`（六个读数或盲评分 `panel_score_delta`）、`new_value` 和原因。编号、门店与分区不可更正。
2. 暂停范围按字段确定：改测项读数只暂停该测项；改盲评分则暂停所有用过该分数的测项。暂停写入该数据集下每个已批准且未失效的运行，正式导出（`/export/items`、`/export/metrics`）继续发布其余测项，并在 metrics 中附 `suspended_features` 清单。
3. 系统按更正后的台账自动排队“更正复算”（普通运行的子运行，携带更正版本签名），用相同设置重算店内方向、逐店留一稳定性与业务判定。
4. 方向、稳定性和判定都未变：复算自动恢复原批准（复核记录标记 `source=auto_restored`），原运行标记 `stale` 并从正式清单与导出中退场，但分析员和负责人仍可查看原签发依据。
5. 任一方向或判定变化：复算保持待复核，由负责人在 `POST /api/runs/{run_id}/review` 重新复核后才能导出。
6. 复算或人工复核与新更正并发时，按更正签名识别晚到结果：签名过期的复算落为 `stale`，不能恢复签发，系统自动按最新更正版本补排复算；worker 崩溃恢复时同样处理中断的旧复算。

`GET /api/datasets/{id}/corrections` 可按入账顺序查看全部更正条目，包括每次的原值、新值、暂停测项和版本签名；同一单元格允许连续更正，入账前会先重放到当前版本再核对。
