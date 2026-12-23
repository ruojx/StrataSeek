# StrataSeek · 分层证据检索平台

**给你的 AI 助手接入中文知识库，让每条证据都能定位到原文。** StrataSeek 负责检索、权限过滤和事实核验，你可以用自己的模型生成回答，也可以直接展示带来源的搜索结果。

[**快速体验**](#快速开始) · [**下载源码 ZIP**](https://github.com/ruojx/StrataSeek/archive/refs/heads/main.zip) · [**Fork 到自己的账号**](https://github.com/ruojx/StrataSeek/fork) · [技术设计](docs/architecture.md) · [MIT](LICENSE)

## 攻略写着 80 元，核实价是 60 元，模型该用哪个？

在[虚构的星港观测站示例](examples/travel-guide/observatory.md)中，同一次查询返回三种信息。前端可以高亮旧攻略，模型可以引用新价格，用户也能看出两者的差异。

| 返回字段 | 「星港观测站门票多少钱？」的检索结果 |
| --- | --- |
| `text` · 原文摘录 | 星港观测站成人门票为 **80 元**。 |
| `context` · 给模型 | 星港观测站成人门票为 **〔F1 门票价格〕**。每周一闭馆，周末需提前一天预约。 |
| `facts` · 核实记录 | **F1 → 60 元** · `verified` · 原文值 80 元 |

[查看样例数据](examples/facts.sql) · [了解事实如何与原文关联](docs/architecture.md#事实核验示例)

## 技术架构

```mermaid
flowchart LR
    A["文档解析与分块"] --> B[("PostgreSQL + pgvector")]
    Q["应用 / SDK"] --> C["FastAPI 鉴权与限流"]
    B --> D["向量 + 全文检索"]
    C --> D
    D --> E["排名融合与重排"]
    E --> F["证据、引用与拒答建议"]
```

<a id="设计思路与技术亮点"></a>
<a id="一次检索经过哪些步骤"></a>

- **少算重复内容**　文件没变就跳过，局部修改只为新增或变化的子块计算向量。
- **兼顾专名与语义**　用 PostgreSQL 同时做中文全文检索和向量检索，按排名融合两路结果。两路召回和上下文扩展都检查权限。
- **让引用准确、上下文完整**　用子块定位原文，按字符预算补入本节和相邻段落。可选重排服务异常时保留融合顺序。

[完整架构图与五个设计取舍](docs/architecture.md) · [检索主流程](strataseek/pipeline.py) · [混合检索 SQL](strataseek/retrieval/pg/sql/hybrid_search.sql)

## 快速开始

安装 Git、Docker Compose v2 和 [uv](https://docs.astral.sh/uv/)，启动 Docker 后，在 Windows PowerShell、macOS 或 Linux 终端运行以下三行。

```sh
git clone https://github.com/ruojx/StrataSeek.git
cd StrataSeek
uv run --locked --extra dev --extra parse python -m examples.start
```

打开 [本机调试台](http://127.0.0.1:18000/web/)，查看关键词、向量候选和融合排名。想看到上面的 F1 核实值，请运行 [SDK 检索示例](docs/quickstart.md#发起第一次检索)。

演示无需模型密钥，默认使用哈希向量和预置事实，适合验证流程。评估语义检索质量时请[切换真实模型](docs/guide.md#启用真实语义检索)。调试台仅供本机使用。

<a id="windows-powershell"></a>
<a id="发起第一次检索"></a>
<a id="评测与测试"></a>

## 按需接入

| 想做什么 | 从这里开始 |
| --- | --- |
| 在自己的电脑上跑起来 | [Windows PowerShell](docs/quickstart.md#windows-powershell) · [macOS / Linux](docs/quickstart.md#macos-和-linux) · [常见问题](docs/guide.md#windows-常见问题) |
| 给已有应用加检索 | [调用 API](docs/quickstart.md#发起第一次检索) · [单文件 Python SDK](sdk/strataseek_client.py) |
| 换成自己的知识库 | [接入文档](docs/guide.md#从一份文档开始) · [事实核验](docs/guide.md#为第三方文本增加事实核验) · [部署边界](docs/guide.md#运行与数据边界) |
| 比较检索效果 | [跑通评测和测试](docs/quickstart.md#评测与测试) · [分析查询日志](docs/8.9-query-logs.sql) |
