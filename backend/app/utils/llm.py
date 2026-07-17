import json
import httpx
import sys
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app_setting import AppSetting


DEFAULT_THINKING_RULES: list[dict] = [
    {
        "name": "DeepSeek 官方 V4",
        "base_url_keywords": ["api.deepseek.com"],
        "model_keywords": ["deepseek", "v4"],
        "enable_payload": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
        "disable_payload": {"thinking": {"type": "disabled"}},
    },
    {
        "name": "SiliconFlow DeepSeek",
        "base_url_keywords": ["siliconflow"],
        "model_keywords": ["deepseek"],
        "model_any_keywords": ["v3.1", "v3_1", "v3.2", "v3_2", "v4"],
        "enable_payload": {"enable_thinking": True},
        "disable_payload": {"enable_thinking": False},
    },
    {
        "name": "SiliconFlow Qwen3",
        "base_url_keywords": ["siliconflow"],
        "model_keywords": ["qwen3"],
        "enable_payload": {"enable_thinking": True},
        "disable_payload": {"enable_thinking": False},
    },
    {
        "name": "SiliconFlow GLM-5.1",
        "base_url_keywords": ["siliconflow"],
        "model_any_keywords": ["glm-5.1", "glm5.1", "glm-5-1"],
        "enable_payload": {"enable_thinking": True},
        "disable_payload": {"enable_thinking": False},
    },
    {
        "name": "智谱 GLM-5.1",
        "base_url_keywords": [],
        "base_url_any_keywords": ["open.bigmodel.cn", "bigmodel.cn", "zhipu"],
        "model_any_keywords": ["glm-5.1", "glm5.1", "glm-5-1"],
        "enable_payload": {"thinking": {"type": "enabled"}},
        "disable_payload": {"thinking": {"type": "disabled"}},
    },
    {
        "name": "火山引擎 DeepSeek",
        "base_url_keywords": [],
        "base_url_any_keywords": ["volces.com", "volcengine"],
        "model_keywords": ["deepseek"],
        "model_any_keywords": ["v3.2", "v3_2", "v3-2", "deepseek-v3"],
        "enable_payload": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
        "disable_payload": {"thinking": {"type": "disabled"}, "reasoning_effort": "minimal"},
    },
]


def _matches_rule(rule: dict, model: str, base_url: str) -> bool:
    m = model.lower()
    u = base_url.lower()

    for kw in rule.get("base_url_keywords", []):
        if kw.lower() not in u:
            return False

    any_url = rule.get("base_url_any_keywords")
    if any_url and not any(kw.lower() in u for kw in any_url):
        return False

    for kw in rule.get("model_keywords", []):
        if kw.lower() not in m:
            return False

    any_model = rule.get("model_any_keywords")
    if any_model and not any(kw.lower() in m for kw in any_model):
        return False

    return True


def apply_thinking_params(
    payload: dict,
    model: str,
    base_url: str,
    enable_thinking: bool,
    rules: list[dict] | None = None,
) -> dict:
    if rules is None:
        rules = DEFAULT_THINKING_RULES

    for rule in rules:
        if _matches_rule(rule, model, base_url):
            extra = rule.get("enable_payload" if enable_thinking else "disable_payload") or {}
            payload.update(extra)
            break

    return payload


async def get_thinking_rules(db: AsyncSession) -> list[dict]:
    result = await db.execute(
        select(AppSetting).where(AppSetting.key == "thinking_rules")
    )
    setting = result.scalar_one_or_none()
    if setting and setting.value:
        try:
            rules = json.loads(setting.value)
            if isinstance(rules, list):
                return rules
        except (ValueError, TypeError):
            pass
    return DEFAULT_THINKING_RULES


async def get_app_settings(db: AsyncSession, keys: list[str]) -> dict[str, str]:
    result = await db.execute(select(AppSetting).where(AppSetting.key.in_(keys)))
    rows = result.scalars().all()
    return {row.key: row.value for row in rows}


async def get_chat_config(db: AsyncSession) -> dict:
    saved = await get_app_settings(
        db,
        ["chat_api_key", "chat_model", "chat_base_url"],
    )

    return {
        "api_key": saved.get("chat_api_key"),
        "model": saved.get("chat_model"),
        "base_url": saved.get("chat_base_url"),
    }


async def get_memory_config(db: AsyncSession) -> dict:
    saved = await get_app_settings(
        db,
        ["memory_api_key", "memory_model", "memory_base_url"],
    )

    return {
        "api_key": (saved.get("memory_api_key") or "").strip(),
        "model": (saved.get("memory_model") or "").strip(),
        "base_url": (saved.get("memory_base_url") or "").strip(),
    }


def memory_completion_extra_payload(config: dict, rules: list[dict] | None = None) -> dict:
    extra: dict = {}
    return apply_thinking_params(
        extra,
        config.get("model") or "",
        config.get("base_url") or "",
        enable_thinking=False,
        rules=rules,
    )


async def completion_with_config(
    config: dict,
    messages: list[dict],
    max_tokens: int = 1000,
    temperature: float | None = None,
    extra_payload: dict | None = None,
    audit_kind: str = "completion",
) -> str:
    if not config["api_key"] or not config["model"] or not config["base_url"]:
        raise ValueError("Missing model API config")

    payload = {
        "model": config["model"],
        "messages": messages,
        "max_tokens": max_tokens,
    }
    if extra_payload:
        payload.update(extra_payload)
    if temperature is not None:
        payload["temperature"] = temperature

    print(
        f"[llm_audit] kind={audit_kind} model={config.get('model')} "
        f"base_url={config.get('base_url')} max_tokens={max_tokens} "
        f"messages={len(messages)} extra_keys={sorted((extra_payload or {}).keys())}"
    )

    async with httpx.AsyncClient(timeout=180) as client:
        try:
            resp = await client.post(
                f"{config['base_url'].rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {config['api_key']}"},
                json=payload,
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            if not extra_payload or exc.response.status_code not in (400, 422):
                raise

            fallback_payload = {
                "model": config["model"],
                "messages": messages,
                "max_tokens": max_tokens,
            }
            if temperature is not None:
                fallback_payload["temperature"] = temperature

            print(
                "Model extra payload rejected; retrying without extra payload: "
                f"status={exc.response.status_code} model={config.get('model')} "
                f"base_url={config.get('base_url')}"
            )
            print(
                f"[llm_audit] kind={audit_kind}_fallback model={config.get('model')} "
                f"base_url={config.get('base_url')} max_tokens={max_tokens} messages={len(messages)}"
            )
            resp = await client.post(
                f"{config['base_url'].rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {config['api_key']}"},
                json=fallback_payload,
            )
            resp.raise_for_status()

    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        return ""

    message = choices[0].get("message", {}) or {}
    content = (message.get("content") or "").strip()
    if not content and message.get("reasoning_content"):
        print(
            "Model returned reasoning_content but empty content: "
            f"model={config.get('model')} base_url={config.get('base_url')} "
            f"finish_reason={choices[0].get('finish_reason')}"
        )
    return content


async def chat_completion(
    db: AsyncSession,
    messages: list[dict],
    max_tokens: int = 1000,
    temperature: float | None = None,
) -> str:
    config = await get_chat_config(db)
    try:
        return await completion_with_config(config, messages, max_tokens, temperature, audit_kind="chat_completion")
    except ValueError as e:
        if str(e) == "Missing model API config":
            raise ValueError("Missing chat API config") from e
        raise


async def memory_completion(
    db: AsyncSession,
    messages: list[dict],
    max_tokens: int = 1000,
    temperature: float | None = None,
) -> str:
    caller = sys._getframe(1)
    print(
        f"[llm_audit] kind=memory_completion_callsite "
        f"file={caller.f_code.co_filename} line={caller.f_lineno} "
        f"function={caller.f_code.co_name} max_tokens={max_tokens}"
    )
    config = await get_memory_config(db)
    rules = await get_thinking_rules(db)
    try:
        return await completion_with_config(
            config,
            messages,
            max_tokens,
            temperature,
            extra_payload=memory_completion_extra_payload(config, rules=rules),
            audit_kind="memory_completion",
        )
    except ValueError as e:
        if str(e) == "Missing model API config":
            raise ValueError("Missing memory API config") from e
        raise
