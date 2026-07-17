from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import Optional
from pathlib import Path
import httpx
import re
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import get_db
from app.models.app_setting import AppSetting
from app.services.generated_files import cleanup_generated_files
from app.services.external_tools import ToolUserError, create_generated_file
from app.utils.llm import apply_thinking_params, get_thinking_rules

router = APIRouter(prefix="/tools", tags=["tools"])

GENERATED_FILES_DIR = Path("/root/sora/generated_files")
ALLOWED_CREATE_FILE_EXTENSIONS = {".txt", ".md", ".markdown", ".json", ".csv", ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".log", ".yaml", ".yml"}
ALLOWED_DOWNLOAD_FILE_EXTENSIONS = ALLOWED_CREATE_FILE_EXTENSIONS | {".zip"}
MAX_CREATE_FILE_CHARS = 300_000

async def get_app_setting(db: AsyncSession, key: str, default: str = "") -> str:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    return setting.value if setting else default




def apply_thinking_payload_for_provider(
    payload: dict,
    model: str,
    base_url: str,
    enable_thinking: bool,
    rules: list[dict] | None = None,
) -> dict:
    return apply_thinking_params(payload, model, base_url, enable_thinking, rules=rules)


class CreateFileRequest(BaseModel):
    filename: str
    content: str
    overwrite: bool = False
    save_to_project: bool = False
    project_id: Optional[str] = None
    conversation_id: Optional[str] = None
    is_pinned: bool = False


class WebSearchRequest(BaseModel):
    query: str
    api_key: Optional[str] = None
    max_results: Optional[int] = None
    search_depth: str = "basic"


class VisionDescribeRequest(BaseModel):
    image: str
    api_key: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    prompt: Optional[str] = None


def safe_basename(filename: str) -> str:
    raw = (filename or "").strip().replace("\\", "/")
    name = raw.split("/")[-1]

    if not name or name in {".", ".."}:
        raise HTTPException(status_code=400, detail="filename is empty")

    if ".." in name:
        raise HTTPException(status_code=400, detail="filename cannot contain '..'")

    if not re.match(r"^[A-Za-z0-9._ -]{1,160}$", name):
        raise HTTPException(status_code=400, detail="filename contains unsupported characters")

    return name


def safe_generated_filename(filename: str) -> str:
    name = safe_basename(filename)
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_CREATE_FILE_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported file extension: {suffix or 'none'}")

    return name


def safe_download_filename(filename: str) -> str:
    name = safe_basename(filename)
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_DOWNLOAD_FILE_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported file extension: {suffix or 'none'}")
    return name


@router.post("/create_file")
async def create_file(body: CreateFileRequest, db: AsyncSession = Depends(get_db)):
    try:
        return await create_generated_file(
            db=db,
            filename=body.filename,
            content=body.content,
            overwrite=body.overwrite,
            save_to_project=body.save_to_project,
            project_id=body.project_id,
            conversation_id=body.conversation_id,
            is_pinned=body.is_pinned,
        )
    except ToolUserError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("/web_search")
async def web_search(body: WebSearchRequest, db: AsyncSession = Depends(get_db)):
    if not body.query.strip():
        raise HTTPException(status_code=400, detail="query is empty")

    api_key = body.api_key or await get_app_setting(db, "tavily_api_key", "")
    if not api_key:
        raise HTTPException(status_code=400, detail="Missing Tavily API key")

    saved_limit = await get_app_setting(db, "web_search_result_limit", "10")
    try:
        default_max_results = int(saved_limit)
    except ValueError:
        default_max_results = 10

    requested_max_results = body.max_results if body.max_results is not None else default_max_results
    max_results = max(1, min(requested_max_results, 20))
    search_depth = body.search_depth if body.search_depth in {"basic", "advanced"} else "basic"

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": body.query,
                    "search_depth": search_depth,
                    "max_results": max_results,
                    "include_answer": True,
                    "include_raw_content": False,
                },
            )
            resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Tavily API returned {e.response.status_code}: {e.response.text[:500]}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Tavily request failed: {str(e)}")

    data = resp.json()
    results = []
    for item in data.get("results", []):
        results.append({
            "title": item.get("title"),
            "url": item.get("url"),
            "content": item.get("content"),
            "score": item.get("score"),
        })

    return {
        "query": body.query,
        "answer": data.get("answer"),
        "results": results,
    }


@router.post("/vision_describe")
async def vision_describe(body: VisionDescribeRequest, db: AsyncSession = Depends(get_db)):
    if not body.image.strip():
        raise HTTPException(status_code=400, detail="image is empty")

    vision_api_key = body.api_key or await get_app_setting(db, "vision_api_key", "")
    vision_model = body.model or await get_app_setting(db, "vision_model", "Qwen/Qwen2.5-VL-32B-Instruct")
    vision_base_url = body.base_url or await get_app_setting(db, "vision_base_url", "https://api.siliconflow.cn/v1")

    if not vision_api_key:
        raise HTTPException(status_code=400, detail="Missing vision model API key")

    # base_url 由客户端传入，校验其主机为公网地址，防 SSRF（复用 web_fetch 的校验）
    from app.services.memory_tool_loop import _validate_public_http_url
    _, _vision_url_error = _validate_public_http_url(vision_base_url)
    if _vision_url_error:
        raise HTTPException(status_code=400, detail="vision_base_url is not allowed")

    image_url = body.image.strip()
    if not image_url.startswith("data:") and not image_url.startswith("http://") and not image_url.startswith("https://"):
        image_url = "data:image/jpeg;base64," + image_url

    prompt = body.prompt or "请用中文详细描述这张图片的内容，包括主体、环境、文字、界面元素、可能表达的含义。描述要客观，不要编造看不到的内容。"

    rules = await get_thinking_rules(db)
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{vision_base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {vision_api_key}"},
                json=apply_thinking_payload_for_provider(
                    {
                        "model": vision_model,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": image_url},
                                    },
                                    {
                                        "type": "text",
                                        "text": prompt,
                                    },
                                ],
                            }
                        ],
                        "max_tokens": 1000,
                    },
                    vision_model,
                    vision_base_url,
                    enable_thinking=False,
                    rules=rules,
                ),
            )
            resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Vision API returned {e.response.status_code}: {e.response.text[:500]}",
        )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Vision request failed: {str(e)}")

    try:
        data = resp.json()
        description = data["choices"][0]["message"]["content"]
    except Exception:
        raise HTTPException(status_code=502, detail=f"Vision API returned unexpected payload: {resp.text[:500]}")

    return {
        "description": description,
        "model": vision_model,
    }


@router.get("/download/{filename}")
async def download_file(filename: str):
    from fastapi.responses import FileResponse
    from app.services.artifacts import ARTIFACT_FILES_DIR
    cleanup_generated_files()
    safe_name = safe_download_filename(filename)
    # artifact 版本文件与普通生成文件共用此下载端点，但存放目录不同
    # （artifact 在 ARTIFACT_FILES_DIR，不参与 7 天 mtime 清理）；两个目录依次找。
    file_path = None
    for base_dir in (GENERATED_FILES_DIR, ARTIFACT_FILES_DIR):
        candidate = (base_dir / safe_name).resolve()
        if base_dir.resolve() not in candidate.parents and candidate != base_dir.resolve():
            raise HTTPException(status_code=400, detail="Invalid file path")
        if candidate.exists():
            file_path = candidate
            break
    if file_path is None:
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path=str(file_path), filename=safe_name, media_type="application/octet-stream")
