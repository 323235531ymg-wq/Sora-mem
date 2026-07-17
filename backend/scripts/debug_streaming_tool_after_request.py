import asyncio
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.database import AsyncSessionLocal
from app.utils.llm import get_chat_config


async def main():
    async with AsyncSessionLocal() as db:
        config = await get_chat_config(db)

    messages = [
        {"role": "system", "content": "你是 Sora。请基于工具结果回答用户。"},
        {"role": "user", "content": "你还记得我对技术步骤有什么偏好吗？"},
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "我需要查询记忆后再回答。",
            "tool_calls": [
                {
                    "id": "call_memory_search_test",
                    "type": "function",
                    "function": {
                        "name": "memory_search",
                        "arguments": json.dumps({"query": "技术步骤偏好", "limit": 5}, ensure_ascii=False),
                    },
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_memory_search_test",
            "name": "memory_search",
            "content": json.dumps({
                "query": "技术步骤偏好",
                "project_id": None,
                "count": 1,
                "items": [
                    {
                        "id": "test",
                        "content": "用户希望技术步骤使用短命令块，方便复制粘贴。",
                        "scope": "daily",
                        "state": "active",
                        "category": "preference",
                    }
                ],
            }, ensure_ascii=False),
        },
    ]

    payload = {
        "model": config["model"],
        "messages": messages,
        "max_tokens": 800,
        "stream": False,
    }

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{config['base_url'].rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {config['api_key']}"},
            json=payload,
        )
        print("status", resp.status_code)
        print(resp.text[:2000])

asyncio.run(main())
