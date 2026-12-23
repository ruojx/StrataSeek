# 接入指南

[回到首页](../README.md) · [配置模板](../.env.example) · [接口定义](../strataseek/api/contracts.py)

## 从一份文档开始

在本地演示环境中，将一份允许公开的 Markdown、TXT 或 DOCX 文件放进 `corpus/travel-guide/`。例如，新增一份标题为「预约须知」的 Markdown，二级标题写「取消预约」，正文说明截止时间。

```bash
uv run --no-sync python -m strataseek.scripts.ingest_corpus
uv run --no-sync python -m strataseek.scripts.try_pipeline '如何取消预约' travel-guide
uv run --no-sync python -m strataseek.scripts.verify_citations
```

- 预设集合和权限见 [COLLECTIONS](../strataseek/scripts/ingest_corpus.py)。默认的 `travel-guide` 接受 `public`，不要把敏感文档放进去。两个额外目录用于测试组织权限。
- 修改正文后重新导入。文件内容相同会跳过，已接入文档的新版本生效后会清理旧版本的失效块。只从磁盘移走文件不会自动撤回索引。
- 真实资料存入 `corpus/`，这个目录已被 Git 忽略。`examples/` 会随代码公开。

## 启用真实语义检索

使用**独立的新数据库和对应的新索引**。建议在新目录克隆一份，以不同的 Compose 项目名称管理数据卷。先在原目录运行 `docker compose stop` 让出端口，然后在新目录执行下列步骤。不要把演示库的哈希向量与真实模型向量混用，也不要在真实库执行演示脚本。

1. 运行 `uv sync --locked --extra dev --extra parse`，将 `.env.example` 复制为 `.env`，生成独立的 `POSTGRES_PASSWORD`。可用 `openssl rand -hex 24` 生成。
2. 设置 `EMBED_BACKEND=api`、`LLM_BASE_URL`、`LLM_API_KEY`、`MODEL_EMBED`，保持 `EMBED_DIM=1024`。默认 URL 指向百炼北京地域的 OpenAI 兼容接口。可选 `RERANK_BACKEND=api`，确认 `RERANK_URL` 和模型可用。未设置独立重排密钥时复用主密钥。
3. 准备有权处理的文档，再运行以下命令。向量化、重排、抽取与裁判可能向服务商发送文本并产生费用。请先核对数据范围和供应商条款。

```bash
docker compose -p strataseek-live up -d --wait postgres redis
uv run --no-sync alembic upgrade head
uv run --no-sync python -m strataseek.scripts.ingest_corpus
docker compose -p strataseek-live up -d --build --wait api
```

重新按首页步骤签发此库的密钥。多次维护该实例时沿用 `-p strataseek-live`。更换向量模型要重新建立索引。用自己语料中的正反例改写[阈值标定脚本](../strataseek/scripts/calibrate_abstain.py)，先查看分数分布，再决定是否使用 `--write`。

## 为第三方文本增加事实核验

事实层默认关闭。需要时，在目标库为选定的活跃集合启用 `facts_enabled`，先小批尝试。这里的 `verified` 表示匹配到了仍在有效期内的核实记录，数据可信度由导入者负责。

```bash
uv run --no-sync python -m strataseek.scripts.extract_facts --collection travel-guide --limit 2 --dry-run
```

`--dry-run` 不写库，仍可能调用模型。确认结果后去掉该选项，按需调整批量。抽取的正文数值与位置进入 `fact_mentions`。核实值独立存放在 `facts`。

准备 `official/travel-guide.csv`，文件名对应集合短名。表头如下。

```csv
entity,aliases,attribute,qualifier,value,verified_at,source_url
```

属性支持 `ticket_price` 和 `open_hours`。核实日期使用 YYYY-MM-DD，默认有效期 90 天。用 [导入脚本](../strataseek/scripts/import_official_facts.py) 前先备份，导入会整体替换该集合的核实值。

## 运行与数据边界

- 演示端口只绑定本机。API 为 18000，PostgreSQL 为 15433，Redis 为 16380。容器内通过服务名访问 `postgres:5432`、`redis:6379`。
- 默认 Compose 启动 API、数据库和 Redis。演示通过 CLI 同步接入。异步上传另需启动 `uv run --no-sync python -m strataseek.ingest.worker`，且 API 和 worker 要能访问同一份 `corpus/`。建议开发时在宿主机另一个终端用 `uv run --no-sync uvicorn strataseek.api.app:app --host 127.0.0.1 --port 8100`，向 8100 上传。默认 API 容器没有挂载本机语料目录。
- 生产模式设置 `APP_ENV=production` 并重建 API 容器，关闭本地调试与上传路由。对外使用前还需配置 TLS、网络隔离、调用方权限、监控、数据备份和日志保留策略。示例为单一演示租户，不能据此假设已具备完整多租户隔离。
- 服务端通过 `Authorization: Bearer …` 鉴权。401 检查密钥，403 核对集合，429 等待限流窗口，504 用请求 ID 定位超时。用 `uv run --no-sync python -m strataseek.scripts.create_api_key --list` 查看调用方，`--revoke <key_id>` 停用指定密钥。
- [查询日志](8.9-query-logs.sql) 含问题文本，导出用于评测前应脱敏。维护时注意数据库连接上限，默认 2 个 API worker，每个进程连接池最多 20 个连接。
