import asyncio
import httpx
from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models.app_setting import AppSetting

TARGET_EMBEDDING_DIM = 1024

_MODELS_WITHOUT_DIMENSIONS = {"bge-m3", "bge-large-zh-v1.5", "bge-large-zh", "bge-base-zh", "bge-small-zh"}


async def get_embedding_config() -> dict[str, str]:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(AppSetting).where(
                AppSetting.key.in_([
                    "embedding_api_key",
                    "embedding_model",
                    "embedding_base_url",
                ])
            )
        )
        rows = result.scalars().all()

    saved = {row.key: row.value for row in rows}
    return {
        "api_key": (saved.get("embedding_api_key") or "").strip(),
        "model": (saved.get("embedding_model") or "").strip(),
        "base_url": (saved.get("embedding_base_url") or "").strip(),
    }


def embedding_input_limit_chars(model: str) -> int:
    model_name = (model or "").lower()
    if "bge-m3" in model_name:
        return 6000
    if "bge-large-zh-v1.5" in model_name:
        return 350
    return 3000


def prepare_embedding_input(text: str, model: str) -> str:
    cleaned = (text or "").replace("\x00", " ").strip()
    limit = embedding_input_limit_chars(model)
    if len(cleaned) > limit:
        print(f"Embedding input truncated: model={model} chars={len(cleaned)} limit={limit}")
        cleaned = cleaned[:limit]
    return cleaned


def _supports_dimensions(model: str) -> bool:
    name = (model or "").lower()
    return not any(tag in name for tag in _MODELS_WITHOUT_DIMENSIONS)


async def get_embedding_and_model(text: str) -> tuple[list[float] | None, str]:
    """Return (embedding, model_name). model_name is the currently configured
    embedding model even when the embedding call fails, so callers can tag
    stored vectors and filter vector search by model."""
    config = await get_embedding_config()
    embedding = await _get_embedding_with_config(text, config)
    return embedding, config["model"]


async def get_embedding(text: str) -> list[float] | None:
    config = await get_embedding_config()
    return await _get_embedding_with_config(text, config)


async def _get_embedding_with_config(text: str, config: dict[str, str]) -> list[float] | None:
    if not config["api_key"] or not config["model"] or not config["base_url"]:
        print("Embedding unavailable: missing embedding_api_key/model/base_url")
        return None

    prepared = prepare_embedding_input(text, config["model"])
    if not prepared:
        return None

    url = f"{config['base_url'].rstrip('/')}/embeddings"
    payload = {"model": config["model"], "input": prepared}
    if _supports_dimensions(config["model"]):
        payload["dimensions"] = TARGET_EMBEDDING_DIM
    headers = {"Authorization": f"Bearer {config['api_key']}"}

    for attempt in range(1, 4):
        try:
            async with httpx.AsyncClient(timeout=45) as client:
                resp = await client.post(url, headers=headers, json=payload)

            if resp.status_code == 413:
                print(
                    "Embedding error: 413 Request Entity Too Large "
                    f"model={config['model']} chars={len(prepared)} body={resp.text[:300]}"
                )
                return None

            if resp.status_code == 429 or resp.status_code >= 500:
                print(
                    f"Embedding retryable error attempt={attempt}/3 "
                    f"status={resp.status_code} body={resp.text[:300]}"
                )
                if attempt < 3:
                    await asyncio.sleep(1)
                    continue

            resp.raise_for_status()
            data = resp.json()
            embedding = data["data"][0]["embedding"]
            if not isinstance(embedding, list) or not embedding:
                print(f"Embedding error: invalid response shape keys={list(data.keys())}")
                return None
            return embedding

        except (httpx.TimeoutException, httpx.TransportError) as e:
            print(f"Embedding retryable exception attempt={attempt}/3 {type(e).__name__}: {repr(e)}")
            if attempt < 3:
                await asyncio.sleep(1)
                continue
            return None
        except Exception as e:
            print(f"Embedding error attempt={attempt}/3 {type(e).__name__}: {repr(e)}")
            return None

    return None
