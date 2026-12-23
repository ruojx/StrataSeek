<p align="center">
  <img src="docs/assets/strataseek.svg" width="100%" alt="StrataSeek · Hybrid Retrieval">
</p>

<p align="center"><strong>中文 RAG 检索引擎 · 让 AI 找到原文，也看得出数据是否过期。</strong></p>

<p align="center">
  <a href="pyproject.toml"><img src="docs/assets/python.svg" height="28" alt="Python 3.13"></a>
  <a href="strataseek/api/app.py"><img src="docs/assets/fastapi.svg" height="28" alt="FastAPI"></a>
  <a href="strataseek/retrieval/pg/sql/hybrid_search.sql"><img src="docs/assets/pgvector.svg" height="28" alt="pgvector"></a>
  <a href="strataseek/ingest/queue.py"><img src="docs/assets/redis.svg" height="28" alt="Redis"></a>
  <a href="compose.yaml"><img src="docs/assets/docker.svg" height="28" alt="Docker"></a>
  <a href="LICENSE"><img src="docs/assets/mit.svg" height="28" alt="MIT"></a>
</p>

<p align="center">
  <a href="docs/quickstart.md"><strong>快速上手</strong></a> ·
  <a href="docs/architecture.md">技术架构</a> ·
  <a href="https://github.com/ruojx/StrataSeek/archive/refs/heads/main.zip">下载 ZIP</a> ·
  <a href="https://github.com/ruojx/StrataSeek/fork">Fork 项目</a>
</p>

> **星港观测站门票多少钱？**　[虚构示例](docs/architecture.md#事实核验示例)<br>
> [原文](examples/travel-guide/observatory.md)写着 **80 元**，[核实记录](examples/facts.sql)是 **60 元**。一次检索同时返回原文位置和核实值，前端能高亮出处，模型能用新价。

## 快速开始

安装 Git、Docker Compose v2 和 [uv](https://docs.astral.sh/uv/)，启动 Docker。Windows PowerShell、macOS 和 Linux 通用，**无需模型密钥**。

```sh
git clone https://github.com/ruojx/StrataSeek.git
cd StrataSeek
uv run --locked --extra dev --extra parse python -m examples.start
```

打开[本机调试台](http://127.0.0.1:18000/web/)查看召回排名，或用 [Python SDK](docs/quickstart.md#发起第一次检索)复现票价示例。

> 本机演示使用哈希向量和预置事实。评估语义检索请[切换真实模型](docs/guide.md#启用真实语义检索)。

## 技术架构

StrataSeek 将文档切分、混合检索、权限过滤和事实核验封装成一个 API。你可以直接展示搜索结果，也可以把证据交给自己的大模型生成回答。

```mermaid
flowchart LR
    A["文档解析与分块"] --> B[("PostgreSQL + pgvector")]
    Q["应用 / SDK"] --> C["FastAPI 鉴权与限流"]
    B --> D["向量 + 全文检索"]
    C --> D
    D --> E["融合排名 · 组装证据"]
```

<a id="设计思路与技术亮点"></a>
<a id="一次检索经过哪些步骤"></a>

- **少算重复内容**　文件没变就跳过，局部修改只为新增或变化的子块计算向量。
- **兼顾专名与语义**　用 PostgreSQL 同时做中文全文检索和向量检索，按排名融合两路结果。两路召回和上下文扩展都检查权限。
- **让引用准确、上下文完整**　用子块定位原文，按字符预算补入本节和相邻段落。可选重排服务异常时保留融合顺序。

[完整架构图与五个设计取舍](docs/architecture.md) · [检索主流程](strataseek/pipeline.py) · [混合检索 SQL](strataseek/retrieval/pg/sql/hybrid_search.sql)

<a id="windows-powershell"></a>
<a id="发起第一次检索"></a>
<a id="评测与测试"></a>

## 开发者指南

| 想做什么 | 从这里开始 |
| --- | --- |
| 在自己的电脑上跑起来 | [Windows PowerShell](docs/quickstart.md#windows-powershell) · [macOS / Linux](docs/quickstart.md#macos-和-linux) · [常见问题](docs/guide.md#windows-常见问题) |
| 给已有应用加检索 | [调用 API](docs/quickstart.md#发起第一次检索) · [单文件 Python SDK](sdk/strataseek_client.py) |
| 换成自己的知识库 | [接入文档](docs/guide.md#从一份文档开始) · [事实核验](docs/guide.md#为第三方文本增加事实核验) · [部署边界](docs/guide.md#运行与数据边界) |
| 比较检索效果 | [跑通评测和测试](docs/quickstart.md#评测与测试) · [分析查询日志](docs/8.9-query-logs.sql) |
