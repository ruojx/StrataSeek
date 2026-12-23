# StrataSeek · 分层证据检索平台

**StrataSeek 为中文知识库和 AI 助手提供可追溯的检索证据。** 应用提交问题和目标知识库，平台在调用方的权限范围内检索，返回原文、上下文、引用位置、事实状态和拒答建议。上游应用可以接入自己的大模型，也可以直接把结果展示为带来源的搜索卡片。

[技术架构](#技术架构) · [设计思路](#设计思路与技术亮点) · [快速开始](#快速开始) · [Windows PowerShell](#windows-powershell) · [请求示例](#发起第一次检索) · [接入文档](docs/guide.md) · [评测与测试](#评测与测试) · [MIT](LICENSE)

## 为什么把证据单独做成服务

假设用户问「出差住宿超标还能报销吗？」。检索到写着住宿上限的那句话，只解决了 **找到相关内容** 这一步。系统还得确认提问者有权查看这份制度，找到下一段里的例外条款，并让用户能点回原文核对。

StrataSeek 把这些工作放在检索端，统一交付一组 `Evidence`。这样，搜索页面可以用 `text` 和 `citation` 高亮原文，问答助手可以用 `context` 和 `facts` 组织回答。两种应用共用同一套权限规则和证据来源。

<a id="一次检索经过哪些步骤"></a>

## 技术架构

平台用 **Python + FastAPI** 提供异步接口，**PostgreSQL + pgvector** 保存文档、向量、全文索引和事实记录，**Redis** 承担请求限流与可选的异步接入队列。默认 Docker Compose 启动这三个服务，批量导入和评测通过命令行运行。

```mermaid
flowchart TB
    subgraph ingest["离线接入"]
        A["Markdown / TXT / DOCX"] --> B["解析标题与段落 · 父子分块"]
        B --> C["稳定块 ID · 中文分词 · 向量化"]
    end
    C --> DB[("PostgreSQL + pgvector")]
    subgraph online["在线检索"]
        Q["业务应用 / Python SDK"] --> API["FastAPI 鉴权 · Redis 限流"]
        API --> P["并发准备查询向量和关键词"]
        P --> V["向量检索 · HNSW"]
        P --> T["全文检索 · GIN"]
        V --> R["加权 RRF 融合 · 可选重排"]
        T --> R
        R --> E["同节去重 · 上下文扩展 · 事实绑定"]
        E --> OUT["证据 · 引用 · 拒答建议 · 耗时"]
    end
    DB --> V
    DB --> T
    DB -.-> E
```

| 环节 | 负责的工作 | 源码入口 |
| --- | --- | --- |
| 文档接入 | 解析、增量索引、版本更新。异步上传通过 Redis Streams 交给独立 worker 处理 | [索引构建](strataseek/ingest/indexer.py) · [队列消费](strataseek/ingest/worker.py) |
| 查询与权限 | 校验 API Key、检查集合授权、限流，准备向量和全文查询 | [鉴权](strataseek/api/security.py) · [路由](strataseek/api/routes.py) · [检索器](strataseek/retrieval/pg/searcher.py) |
| 证据组装 | 合并两路候选、重排、扩展上下文、绑定事实并给出拒答信号 | [主流程](strataseek/pipeline.py) · [响应契约](strataseek/api/contracts.py) |
| 评测与排障 | 用标注集对照检索质量，用请求 ID 和分阶段耗时定位慢查询 | [评测指标](strataseek/eval/metrics.py) · [实验对照](strataseek/scripts/compare_eval.py) · [日志查询](docs/8.9-query-logs.sql) |

**为什么用同一个 PostgreSQL 做两路检索？** 向量索引与全文索引共用一行文本块。更新文档时可以在同一事务里维护两种索引，查询时复用同一套集合和权限字段，省去跨检索后端的双写与对账。代价是两路查询共享数据库资源，扩容前要分别看查询计划、索引大小和并发延迟。

## 设计思路与技术亮点

### 1. 一份文档只改了一段，需要重算多少向量？

[接入流程](strataseek/scripts/ingest_corpus.py)先比较文件的 SHA-256。文件没变，整份跳过。文件有变化，再根据集合、来源路径、标题路径和内容计算[稳定块 ID](strataseek/common/ids.py)，只为缺少向量的子块调用模型。数据库以 `(collection_id, chunk_id)` 为[复合主键](migrations/versions/0002_chunks_composite_pk.sql)，让新旧集合可以同时保存相同内容，便于更换向量模型时独立建索引。

### 2. 同时找准专有名词和不同说法

用户搜「住宿费能报多少」，原文可能只写了「差旅住宿标准」。向量检索负责找语义接近的内容，全文检索保留制度名称、地名和数字等精确线索。查询时，向量请求和线程池中的 jieba 分词并发执行。

[一条 SQL](strataseek/retrieval/pg/sql/hybrid_search.sql) 计算两路排名，再用加权倒数排名融合（RRF）合并。例如，同一段在向量路排第 2、全文路排第 5，默认融合分为 `0.5 / (60 + 2) + 0.5 / (60 + 5)`。这样无需直接比较余弦相似度和全文相关性分数。可选的[重排服务](strataseek/rerank/api.py)调用失败时，保留融合顺序。

### 3. 权限检查贯穿召回和上下文扩展

假设调用方只想看 5 条公开结果，而最相关的 5 条恰好都是内部文档。若先取前 5 条再过滤，用户就会看到空列表。StrataSeek 在向量和全文两路 SQL 中都加入集合、权限标签和元数据条件，再限制候选数量。回查[父块](strataseek/context/sql/fetch_parents.sql)、[相邻段落](strataseek/context/sql/fetch_neighbors.sql)和[事实记录](strataseek/facts/sql/fetch_mentions.sql)时也检查权限，避免扩展上下文时带出受限内容。

### 4. 引用要短，给模型的上下文要完整

检索用小块提高定位精度，引用保留原文字符区间。多个命中来自同一个父块时，只保留排名最高的一条。随后按剩余字符预算依次尝试「本节和相邻段落」「仅本节」「仅命中块」。这让模型有机会读到上下文中的适用条件，也避免同一段反复占用输入空间。详见[上下文选择策略](strataseek/context/expand.py)。

### 5. 排名第一的结果，能直接用来回答吗？

- **相关性**由召回、融合和重排决定。排名第一只代表它在这批候选中靠前。
- **时效性**由[事实层](strataseek/facts/contract.py)根据核实记录和日期判断。目前支持门票价格与开放时间，区分已核实、过期、未核实三种状态。
- **拒答建议**来自重排前的候选。启用集合拒答策略后，[拒答模块](strataseek/context/abstain.py)在没有命中或最高向量相似度低于集合阈值时建议拒答。只有全文分数时标记 `no_signal`，交给上游决定。
- **证据能否回答问题**可在离线评测中交给[可选裁判模型](strataseek/eval/judge.py)复核，结合 Recall@k、MRR、误拒率和 P95 延迟比较不同配置。

## 原文写着 80 元，核实价是 60 元，应该把哪个交给模型？

在随仓库提供的虚构案例中，用户问 **「星港观测站门票多少钱？」**。原始攻略里写着 80 元，另一份更新的记录给出 60 元。覆盖原文会破坏引用，直接交给模型又可能沿用旧价。StrataSeek 将这两种用途拆开。

| 返回字段 | 演示结果 | 上游用途 |
| --- | --- | --- |
| `text` | 星港观测站成人门票为 80 元。每周一闭馆，周末需提前一天预约。 | 原文高亮，保留历史内容 |
| `context` | 星港观测站成人门票为 〔F1 门票价格〕。每周一闭馆，周末需提前一天预约。 | 作为模型上下文，用编号关联数值 |
| `facts[0]` | F1 · 核实值 60 · 文中值 80 · `verified` | 按核验状态说明价格与时效 |
| `citation` | `travel-guide/observatory.md` · 门票与预约 · `[25, 57)` | 点回标题和字符区间 |

可以对照[原始文档](examples/travel-guide/observatory.md)、[演示事实](examples/facts.sql)和[事实绑定逻辑](strataseek/facts/attach.py)。演示数据完全虚构，核实记录由脚本预置。实际使用时，事实来自你导入的数据源。

## 快速开始

推荐使用 Python 3.13，仓库已锁定依赖。首次运行需要联网下载依赖和容器镜像。**默认演示无需模型密钥，也不会调用付费模型。**

### Windows PowerShell

1. 安装 [Git for Windows](https://git-scm.com/install/windows)、[Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。如果已有 WinGet，可以用 `winget install --id=astral-sh.uv -e` 安装 uv。
2. 启动 Docker Desktop，使用 Linux 容器。新开一个 **PowerShell** 窗口，依次执行下列命令。无需进入 WSL，也无需配置 Bash 或修改 PowerShell 执行策略。

```powershell
git --version
uv --version
docker compose version
docker info --format '{{.OSType}}'
```

最后一条应输出 `linux`。进入准备存放项目的目录，第一次运行时克隆仓库。

```powershell
git clone https://github.com/ruojx/StrataSeek.git
Set-Location .\StrataSeek
$env:PYTHONUTF8 = '1'
uv run --locked --extra dev --extra parse python -m examples.start
```

看到服务地址后，继续在当前 PowerShell 窗口中检查状态。

```powershell
docker compose ps
Invoke-RestMethod -Uri 'http://127.0.0.1:18000/healthz' | Select-Object status, checks
Start-Process 'http://127.0.0.1:18000/web/'
```

三个服务都应显示 `healthy`，健康接口返回 `ok`。可直接体验调试台，或继续[签发密钥并检索](#发起第一次检索)。遇到问题见 [Windows 排查指南](docs/guide.md#windows-常见问题)。

### macOS 和 Linux

安装 Git、Docker Compose v2、[uv](https://docs.astral.sh/uv/) 和 Bash 后，在终端执行。

```bash
git clone https://github.com/ruojx/StrataSeek.git
cd StrataSeek
bash examples/start.sh
```

### 启动后

两个入口共用[启动脚本](examples/start.py)。它会在缺少 `.env` 时生成随机数据库密码，启动 PostgreSQL 和 Redis，执行迁移，导入三份虚构文档并构建 API 容器。请保留生成的 `.env`，仅在本机演示环境运行此脚本。

| 入口 | 可以做什么 |
| --- | --- |
| [检索调试台](http://127.0.0.1:18000/web/) | 输入「星港观测站门票多少钱」，查看分词、两路召回和融合排名 |
| [OpenAPI](http://127.0.0.1:18000/docs) | 查看请求字段与端点 |
| [健康检查](http://127.0.0.1:18000/healthz) | 确认数据库、pgvector 和 Redis 在线 |

> 默认使用哈希向量 `fake` 和透传重排 `noop`。全文检索、数据库查询和权限控制真实执行。哈希向量没有语义含义，因此演示脚本关闭了旅行集合的余弦拒答阈值。请用真实模型和独立标注集评估检索质量。

## 发起第一次检索

每一步只执行对应系统的代码块。Windows 请在同一个 PowerShell 窗口中操作。

**1. 签发只能访问旅行攻略的密钥。** 在仓库根目录运行，保留当前终端。命令把密钥放入当前会话，不打印明文。每次执行都会新增一个调用身份记录。

**Windows PowerShell**

```powershell
$env:STRATASEEK_URL = 'http://127.0.0.1:18000'
$issued = uv run --no-sync python -m strataseek.scripts.create_api_key --caller demo --collections travel-guide --labels public
$key = $issued | Where-Object { $_ -match '^ss_[A-Za-z0-9_-]+$' } | Select-Object -First 1
if ($LASTEXITCODE -ne 0 -or -not $key) { throw '密钥签发失败，请检查数据库与演示集合。' }
$env:STRATASEEK_KEY = $key
$issued = $key = $null
```

**macOS / Linux**

```bash
export STRATASEEK_URL=http://127.0.0.1:18000
STRATASEEK_KEY="$(uv run --no-sync python -m strataseek.scripts.create_api_key \
  --caller demo --collections travel-guide --labels public | awk '/^ss_/ {print;exit}')"
export STRATASEEK_KEY
```

**2. 运行 Python 客户端。** [SDK](sdk/strataseek_client.py) 只依赖 `httpx`，负责携带密钥、重试临时错误、解析响应和组装提示词。

**Windows PowerShell**

```powershell
uv run --no-sync python .\sdk\example.py "星港观测站门票多少钱"
```

**macOS / Linux**

```bash
bash examples/ask.sh "星港观测站门票多少钱"
```

输出中应包含 `〔F1 门票价格〕`、核实值 `60` 和来源卡片。这里展示的是交给上游的证据，尚未调用生成模型。

**3. 查看原始 JSON。** 修改 `collection` 为 `corp-policy` 再请求一次，这把密钥会收到 `403 forbidden`。

**Windows PowerShell**

```powershell
$body = @{
    collection = 'travel-guide'
    query = '星港观测站门票多少钱'
    top_k = 5
} | ConvertTo-Json

$request = @{
    Uri = "$env:STRATASEEK_URL/v1/search"
    Method = 'Post'
    Headers = @{ Authorization = "Bearer $env:STRATASEEK_KEY" }
    ContentType = 'application/json; charset=utf-8'
    Body = [System.Text.Encoding]::UTF8.GetBytes($body)
}
$result = Invoke-RestMethod @request
$result | ConvertTo-Json -Depth 10
```

**macOS / Linux**

```bash
curl -sS "$STRATASEEK_URL/v1/search" \
  -H "Authorization: Bearer $STRATASEEK_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"collection":"travel-guide","query":"星港观测站门票多少钱","top_k":5}' \
  | uv run --no-sync python -m json.tool
```

| 端点 | 行为 |
| --- | --- |
| `GET /healthz` | 检查基础设施，不需要密钥 |
| `GET /v1/collections` | 列出当前密钥允许访问的活跃集合 |
| `POST /v1/search` | 返回 `request_id`、`query`、`abstain`、`evidences` 和 `timings` |

`top_k` 是上限。同节去重和字符预算可能减少最终条数。调用方应先检查 `abstain.should_abstain` 和证据是否为空，再决定如何回复。错误可用 `error.request_id` 对照服务日志。

## 评测与测试

先完成快速开始。以下命令在 Windows PowerShell、macOS 和 Linux 中通用。测试中的权限用例需要本地 PostgreSQL、Redis 和演示数据。

```bash
uv run --no-sync pytest tests/ -q
```

[三题样例](examples/eval/travel-guide.csv) 只用于走通评测流程。下面的导入会同步该集合的题库，移除 CSV 未列出的旧题，请仅在独立演示库运行。

```bash
uv run --no-sync python -m strataseek.scripts.import_eval_set --file examples/eval/travel-guide.csv --check
uv run --no-sync python -m strataseek.scripts.import_eval_set --file examples/eval/travel-guide.csv
uv run --no-sync python -m strataseek.scripts.run_eval --label demo
```

## 下一步

- [接入自己的文档，启用真实向量、重排和事实核验](docs/guide.md)
- [用 Python 接入其他应用](sdk/example.py) · [查看接口契约](strataseek/api/contracts.py) · [检查权限测试](tests/redlines/)
- 暂停本机演示用 `docker compose stop`，恢复用 `docker compose start`。保留本地 `.env` 和数据卷。

**部署边界**　默认配置面向本机开发，使用演示租户。调试台允许模拟标签，不能暴露到公网。查询日志默认记录问题文本，可用 `API_LOG_QUERIES=false` 关闭。正式部署前请阅读[运行与数据边界](docs/guide.md#运行与数据边界)。

## 许可证

[MIT](LICENSE) · 仓库仅附虚构文档与测试样例。自行获取的语料、模型和第三方依赖遵循各自的使用条款。
