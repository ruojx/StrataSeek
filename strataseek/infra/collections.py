"""同一租户、同一短名下的集合切换。"""
from uuid import UUID

import asyncpg


async def switch_collection(conn: asyncpg.Connection, old_id: UUID, new_id: UUID) -> None:
    """新集合完成构建和验证后调用。任一步未命中，整个切换回滚。"""
    async with conn.transaction():
        old = await conn.fetchrow(
            """UPDATE collections SET status = 'retired'
               WHERE id = $1 AND status = 'active'
               RETURNING tenant_id, slug""",
            old_id,
        )
        if old is None:
            raise ValueError("旧集合不存在或已不再是 active 状态")

        activated = await conn.fetchval(
            """UPDATE collections SET status = 'active'
               WHERE id = $1 AND status = 'building'
                 AND tenant_id = $2 AND slug = $3
               RETURNING id""",
            new_id, old["tenant_id"], old["slug"],
        )
        if activated is None:
            raise ValueError("新集合必须属于同一租户、使用同一短名且处于 building 状态")
