# StrataSeek · 分层证据检索平台

**为中文知识库提供带原文定位、权限过滤和事实核验的检索 API。** 用户提问后，StrataSeek 返回可引用的原文、适合模型阅读的上下文、结构化事实和拒答建议。上游应用负责生成最终答案。

[快速开始](#快速开始) · [Windows PowerShell](#windows-powershell) · [请求示例](#发起第一次检索) · [架构](#一次检索经过哪些步骤) · [接入自己的文档](docs/guide.md) · [评测与测试](#评测与测试) · [MIT](LICENSE)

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

## 一次检索经过哪些步骤

```mermaid
flowchart TB
    A["Markdown · TXT · DOCX"] --> B["解析与父子分块"]
    B --> C[("PostgreSQL · pgvector")]
    Q["应用 / Python SDK"] --> D["FastAPI · Key 鉴权 · Redis 限流"]
    D --> V["向量近邻 + 权限过滤"]
    D --> T["中文分词 + 全文检索 + 权限过滤"]
    C --> V
    C --> T
    V --> R["加权 RRF 融合"]
    T --> R
    R --> E["可选重排 · 同节去重 · 上下文扩展"]
    E --> F["事实绑定 · 引用 · 拒答建议"]
    F --> G["返回证据与分阶段耗时"]
```

| 设计 | 关键实现 |
| --- | --- |
| 文档更新 | [接入脚本](strataseek/scripts/ingest_corpus.py) 先按文件 SHA-256 跳过未变化文档，再按[稳定块 ID](strataseek/common/ids.py)复用向量。 |
| 混合检索 | [同一条 SQL](strataseek/retrieval/pg/sql/hybrid_search.sql) 在两路候选中分别应用集合、ACL 和 JSONB 过滤，按排名融合，避免直接相加不同量纲的分数。 |
| 精确引用 | [检索流水线](strataseek/pipeline.py) 用子块定位，按父块去重，[扩展上下文](strataseek/context/expand.py)时控制字符预算。 |
| 事实与拒答 | [事实层](strataseek/facts/contract.py) 支持门票、开放时间的已核实、过期和未核实状态。[拒答模块](strataseek/context/abstain.py)独立判断召回信号。 |
| 评测与排障 | [评测模块](strataseek/eval/) 支持 Recall@k、MRR、误拒率、正确拒答率和可选裁判。用[日志查询](docs/8.9-query-logs.sql)定位慢请求。 |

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
