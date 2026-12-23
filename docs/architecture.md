# 技术架构与设计思路

[返回首页](../README.md) · [安装与调用](quickstart.md) · [技术架构](architecture.md) · [接入指南](guide.md)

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
| 文档接入 | 解析、增量索引、版本更新。异步上传通过 Redis Streams 交给独立 worker 处理 | [索引构建](../strataseek/ingest/indexer.py) · [队列消费](../strataseek/ingest/worker.py) |
| 查询与权限 | 校验 API Key、检查集合授权、限流，准备向量和全文查询 | [鉴权](../strataseek/api/security.py) · [路由](../strataseek/api/routes.py) · [检索器](../strataseek/retrieval/pg/searcher.py) |
| 证据组装 | 合并两路候选、重排、扩展上下文、绑定事实并给出拒答信号 | [主流程](../strataseek/pipeline.py) · [响应契约](../strataseek/api/contracts.py) |
| 评测与排障 | 用标注集对照检索质量，用请求 ID 和分阶段耗时定位慢查询 | [评测指标](../strataseek/eval/metrics.py) · [实验对照](../strataseek/scripts/compare_eval.py) · [日志查询](8.9-query-logs.sql) |

**为什么用同一个 PostgreSQL 做两路检索？** 向量索引与全文索引共用一行文本块。更新文档时可以在同一事务里维护两种索引，查询时复用同一套集合和权限字段，省去跨检索后端的双写与对账。代价是两路查询共享数据库资源，扩容前要分别看查询计划、索引大小和并发延迟。

## 设计思路与技术亮点

### 1. 一份文档只改了一段，需要重算多少向量？

[接入流程](../strataseek/scripts/ingest_corpus.py)先比较文件的 SHA-256。文件没变，整份跳过。文件有变化，再根据集合、来源路径、标题路径和内容计算[稳定块 ID](../strataseek/common/ids.py)，只为缺少向量的子块调用模型。数据库以 `(collection_id, chunk_id)` 为[复合主键](../migrations/versions/0002_chunks_composite_pk.sql)，让新旧集合可以同时保存相同内容，便于更换向量模型时独立建索引。

### 2. 同时找准专有名词和不同说法

用户搜「住宿费能报多少」，原文可能只写了「差旅住宿标准」。向量检索负责找语义接近的内容，全文检索保留制度名称、地名和数字等精确线索。查询时，向量请求和线程池中的 jieba 分词并发执行。

[一条 SQL](../strataseek/retrieval/pg/sql/hybrid_search.sql) 计算两路排名，再用加权倒数排名融合（RRF）合并。例如，同一段在向量路排第 2、全文路排第 5，默认融合分为 `0.5 / (60 + 2) + 0.5 / (60 + 5)`。这样无需直接比较余弦相似度和全文相关性分数。可选的[重排服务](../strataseek/rerank/api.py)调用失败时，保留融合顺序。

### 3. 权限检查贯穿召回和上下文扩展

假设调用方只想看 5 条公开结果，而最相关的 5 条恰好都是内部文档。若先取前 5 条再过滤，用户就会看到空列表。StrataSeek 在向量和全文两路 SQL 中都加入集合、权限标签和元数据条件，再限制候选数量。回查[父块](../strataseek/context/sql/fetch_parents.sql)、[相邻段落](../strataseek/context/sql/fetch_neighbors.sql)和[事实记录](../strataseek/facts/sql/fetch_mentions.sql)时也检查权限，避免扩展上下文时带出受限内容。

### 4. 引用要短，给模型的上下文要完整

检索用小块提高定位精度，引用保留原文字符区间。多个命中来自同一个父块时，只保留排名最高的一条。随后按剩余字符预算依次尝试「本节和相邻段落」「仅本节」「仅命中块」。这让模型有机会读到上下文中的适用条件，也避免同一段反复占用输入空间。详见[上下文选择策略](../strataseek/context/expand.py)。

### 5. 排名第一的结果，能直接用来回答吗？

- **相关性**由召回、融合和重排决定。排名第一只代表它在这批候选中靠前。
- **时效性**由[事实层](../strataseek/facts/contract.py)根据核实记录和日期判断。目前支持门票价格与开放时间，区分已核实、过期、未核实三种状态。
- **拒答建议**来自重排前的候选。启用集合拒答策略后，[拒答模块](../strataseek/context/abstain.py)在没有命中或最高向量相似度低于集合阈值时建议拒答。只有全文分数时标记 `no_signal`，交给上游决定。
- **证据能否回答问题**可在离线评测中交给[可选裁判模型](../strataseek/eval/judge.py)复核，结合 Recall@k、MRR、误拒率和 P95 延迟比较不同配置。

## 事实核验示例

在随仓库提供的虚构案例中，用户问 **「星港观测站门票多少钱？」**。原始攻略里写着 80 元，另一份更新的记录给出 60 元。覆盖原文会破坏引用，直接交给模型又可能沿用旧价。StrataSeek 将这两种用途拆开。

| 返回字段 | 演示结果 | 上游用途 |
| --- | --- | --- |
| `text` | 星港观测站成人门票为 80 元。每周一闭馆，周末需提前一天预约。 | 原文高亮，保留历史内容 |
| `context` | 星港观测站成人门票为 〔F1 门票价格〕。每周一闭馆，周末需提前一天预约。 | 作为模型上下文，用编号关联数值 |
| `facts[0]` | F1 · 核实值 60 · 文中值 80 · `verified` | 按核验状态说明价格与时效 |
| `citation` | `travel-guide/observatory.md` · 门票与预约 · `[25, 57)` | 点回标题和字符区间 |

可以对照[原始文档](../examples/travel-guide/observatory.md)、[演示事实](../examples/facts.sql)和[事实绑定逻辑](../strataseek/facts/attach.py)。演示数据完全虚构，核实记录由脚本预置。实际使用时，事实来自你导入的数据源。
