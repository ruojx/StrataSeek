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
  <a href="#一次检索三种用法">返回示例</a> ·
  <a href="#接入-python-应用">Python SDK</a> ·
  <a href="docs/architecture.md">技术架构</a> ·
  <a href="https://github.com/ruojx/StrataSeek/archive/refs/heads/main.zip">下载 ZIP</a> ·
  <a href="https://github.com/ruojx/StrataSeek/fork">Fork 项目</a>
</p>

为搜索页面和 AI 助手提供同一套检索 API。用 PostgreSQL 管理文本、向量和全文索引，用 Redis 处理限流和异步接入队列。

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

> 本机演示使用哈希向量和预置事实，关闭了旅行集合的相似度拒答阈值。评估语义检索请[切换真实模型](docs/guide.md#启用真实语义检索)。

## 一次检索，三种用法

以「星港观测站门票多少钱」为例。调用一次 `POST /v1/search`，搜索页面、问答助手和运营后台可以各取所需。

| 谁在用 | 读取哪些字段 | 样例中能看到什么 |
| --- | --- | --- |
| 搜索页面 | `text` + `citation` | 高亮[《门票与预约》](examples/travel-guide/observatory.md#门票与预约)的原文区间 `[25, 57)`，保留攻略写的 80 元 |
| 问答助手 | `context` + `facts` | 通过 `〔F1 门票价格〕` 找到核实值 60 元，同时读到闭馆和预约规则 |
| 运营后台 | `request_id` + `timings` | 用请求 ID 查日志，分开看召回、重排和上下文扩展各花了多久 |

<details>
<summary><strong>展开查看演示接口的 JSON 响应节选</strong></summary>

```json
{
  "query": "星港观测站门票多少钱",
  "abstain": { "should_abstain": false },
  "evidences": [
    {
      "text": "星港观测站成人门票为 80 元。每周一闭馆，周末需提前一天预约。",
      "context": "星港观测站成人门票为 〔F1 门票价格〕。每周一闭馆，周末需提前一天预约。",
      "citation": {
        "source_uri": "travel-guide/observatory.md",
        "heading_path": ["门票与预约"],
        "char_start": 25,
        "char_end": 57
      },
      "facts": [
        {
          "ref": "F1",
          "label": "门票价格",
          "value": "60",
          "written_values": ["80"],
          "status": "verified"
        }
      ]
    }
  ]
}
```

`verified` 表示匹配到有效期内的核实记录。记录过期会标为 `expired`，缺少匹配记录则标为 `unverified`。演示使用预置数据，实际使用需要[导入可信来源](docs/guide.md#为第三方文本增加事实核验)。

</details>

## 接入 Python 应用

先按[调用指南](docs/quickstart.md#发起第一次检索)签发演示密钥。把下面的代码保存到仓库根目录的 `demo.py`，在同一终端执行 `uv run --no-sync python demo.py`。

```python
import asyncio
import os

from sdk.strataseek_client import StrataSeekClient, render_for_prompt


async def main():
    async with StrataSeekClient(
        os.environ["STRATASEEK_URL"], os.environ["STRATASEEK_KEY"]
    ) as client:
        result = await client.search("travel-guide", "星港观测站门票多少钱", top_k=3)

    if result.should_abstain or not result.evidences:
        print("暂时没有足够的证据。")
        return

    print(render_for_prompt(result))
    print("来源", result.evidences[0].source_uri)


asyncio.run(main())
```

`render_for_prompt` 把上下文和核实记录整理成提示词。你可以接入自己的生成模型，也可以只用返回的证据。

接入已有项目时，可直接复制仅依赖 `httpx` 的 [strataseek_client.py](sdk/strataseek_client.py)，并将导入路径改为 `from strataseek_client import StrataSeekClient, render_for_prompt`。其他语言可直接调用 [HTTP 接口](docs/quickstart.md#发起第一次检索)，服务启动后可在 [OpenAPI](http://127.0.0.1:18000/docs) 调试。

## 技术架构

```mermaid
flowchart LR
    A["文档接入"] --> B[("PostgreSQL + pgvector")]
    Q["API / SDK"] --> C["鉴权与限流"]
    B --> D["向量 + 全文检索"]
    C --> D
    D --> E["排名融合与可选重排"]
    E --> F["引用、事实与拒答建议"]
```

<a id="设计思路与技术亮点"></a>
<a id="一次检索经过哪些步骤"></a>

| 工程问题 | StrataSeek 的处理方式 |
| --- | --- |
| 文档只改了一段，要全部重新向量化吗？ | [增量索引](strataseek/ingest/indexer.py)先跳过未变文件，再按稳定块 ID 复用已存在的向量。支持 Markdown、TXT 和 DOCX。 |
| 用户换个说法，或者只记得一个专有名词呢？ | [混合检索](strataseek/retrieval/pg/sql/hybrid_search.sql)用 pgvector 做语义匹配，jieba 配合 PostgreSQL 全文检索找关键词，再用加权 RRF 融合两路排名。 |
| 扩展上下文会带出内部资料吗？ | [API Key](strataseek/api/security.py) 决定可访问集合与权限标签。向量和全文两路都在 SQL 内过滤，回查父块、邻块及事实时再次检查权限。 |
| 引用很短，模型读不到前后条件怎么办？ | [上下文扩展](strataseek/context/expand.py)用子块定位原文，按父块去重，再按字符预算补入本节与相邻段落。 |
| 排名第一就足以回答吗？ | [拒答模块](strataseek/context/abstain.py)用重排前的召回信号给出建议。启用后，零命中或最高向量分低于阈值会触发建议拒答。 |
| 模型调用慢，怎样找到原因？ | [检索流水线](strataseek/pipeline.py)记录各阶段耗时。可选的[重排服务](strataseek/rerank/api.py)异常时保留融合顺序，调用方仍能拿到候选。 |

[深入了解架构与设计取舍 →](docs/architecture.md)

## 亲手验证

| 想验证什么 | 怎么试 | 预期结果 |
| --- | --- | --- |
| 混合检索 | 在[本机调试台](http://127.0.0.1:18000/web/)搜索「星港观测站门票多少钱」，点击一个结果 | 同一文本块在向量、全文与融合列表中联动高亮 |
| 集合权限 | 使用仅授权 `travel-guide` 的演示密钥，把 SDK 示例的集合改成 `corp-policy` | 服务返回 `403 forbidden`，SDK 抛出 `StrataSeekAuthError` |
| 引用定位 | 在未修改的演示库运行 `uv run --no-sync python -m strataseek.scripts.verify_citations` | 脚本逐块对照源文件，列出错位区间和版本不符的文档 |

[评测工具](docs/quickstart.md#评测与测试)可比较 Recall@k、MRR、误拒率、正确拒答率和 P95 延迟。仓库附带的[三题样例](examples/eval/travel-guide.csv)用于跑通流程。衡量真实效果时，请换用自己的标注集和语义向量，并校准拒答阈值。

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

## 参与开发

欢迎提交 [Issue](https://github.com/ruojx/StrataSeek/issues) 或 Pull Request。报告检索问题时，请附上脱敏后的最小文档、问题、预期证据与实际结果，避免上传密钥和内部资料。修改代码后，在本机演示环境运行 `uv run --no-sync pytest tests/ -q`。

[MIT License](LICENSE) · [测试用例](tests/) · [接口契约](strataseek/api/contracts.py)
