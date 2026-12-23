"""上游接入示例：知行旅行助手怎么用 StrataSeek。

用法：
    export STRATASEEK_URL=http://127.0.0.1:18000
    # 设置 STRATASEEK_KEY 为签发的调用密钥
    uv run python sdk/example.py "星港观测站门票多少钱"
"""

import asyncio
import os
import sys

from strataseek_client import StrataSeekAuthError, StrataSeekClient, StrataSeekError, render_for_prompt


async def main(question: str) -> None:
    if not os.getenv("STRATASEEK_URL") or not os.getenv("STRATASEEK_KEY"):
        raise SystemExit("请先设置 STRATASEEK_URL 和 STRATASEEK_KEY")
    async with StrataSeekClient(os.environ["STRATASEEK_URL"], os.environ["STRATASEEK_KEY"]) as client:
        try:
            result = await client.search("travel-guide", question, top_k=5)
        except StrataSeekAuthError as e:
            raise SystemExit(f"鉴权失败，检查 key 和集合权限：{e}") from None
        except StrataSeekError as e:
            raise SystemExit(f"检索暂时不可用，用降级话术回复用户：{e}") from None

    # 这一段放进上游自己的提示词，再调用上游自己的大模型。生成答案不属于平台
    print(render_for_prompt(result))

    if result.should_abstain or not result.evidences:
        return

    # 原文高亮：text 没有被遮蔽，区间能直接对回原文
    print("\n来源卡片：")
    for i, e in enumerate(result.evidences, 1):
        date = f"核实于 {e.verified_at}" if e.verified_at else "含未核实信息" if e.facts else ""
        print(f"  [{i}] {' > '.join(e.heading_path)}  [{e.char_start}, {e.char_end}]  {date}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "星港观测站门票多少钱"))
