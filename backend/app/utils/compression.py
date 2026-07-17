"""窗口内上下文压缩：配置解析 + 三层防线（token 口径）。

三层防线（高→低）：模型窗口(堤顶) > 字符墙(危险水位) > 触发线(警戒水位)。
- 字符墙 = L - buffer（历史硬上限；压缩关闭/失效时硬截兜底，保证加注入层后不溢出）
- 触发线 = 字符墙 - margin（到此触发智能压缩，必须低于字符墙，让压缩先动手）
项目级配置覆盖全局；阈值在库里存 k 值字符串，这里 ×1000 还原成 token。
"""
from app.utils.token_estimate import CHAR_PER_TOKEN

DEFAULT_THRESHOLD_K = 128
BUFFER_RATIO = 0.05
BUFFER_MIN_TOKENS = 8000
MARGIN_RATIO = 0.05
MARGIN_MIN_TOKENS = 4000
RETAIN_RATIO = 0.2          # 保留区（最近原文）占 L 比例
SUMMARY_BUDGET_RATIO = 0.2  # 摘要总量软上限，超了重压最老段


def _parse_threshold_k(value):
    try:
        k = int(str(value).strip())
    except (ValueError, TypeError, AttributeError):
        return None
    return k if k > 0 else None


def _truthy(value):
    return str(value).strip().lower() == "true"


def resolve_compression(saved_settings: dict, project_meta: dict | None = None, max_l_tokens: int | None = None) -> dict:
    """解析当前对话的压缩配置与三层防线。项目级覆盖全局。"""
    project_meta = project_meta or {}

    enabled_raw = project_meta.get("compression_enabled")
    if enabled_raw is None:
        enabled_raw = (saved_settings or {}).get("compression_enabled")
    enabled = _truthy(enabled_raw)

    threshold_k = _parse_threshold_k(project_meta.get("compression_threshold"))
    if threshold_k is None:
        threshold_k = _parse_threshold_k((saved_settings or {}).get("compression_threshold"))
    if threshold_k is None:
        threshold_k = DEFAULT_THRESHOLD_K
    l_tokens = threshold_k * 1000
    if max_l_tokens and max_l_tokens > 0:
        l_tokens = min(l_tokens, max_l_tokens)

    buffer_tokens = max(int(l_tokens * BUFFER_RATIO), min(BUFFER_MIN_TOKENS, int(l_tokens * 0.15)))
    wall_tokens = max(l_tokens - buffer_tokens, 1)
    margin_tokens = max(int(l_tokens * MARGIN_RATIO), min(MARGIN_MIN_TOKENS, int(l_tokens * 0.08)))
    trigger_tokens = max(wall_tokens - margin_tokens, 1)

    return {
        "enabled": enabled,
        "l_tokens": l_tokens,
        "wall_tokens": wall_tokens,
        "trigger_tokens": trigger_tokens,
        "wall_chars": int(wall_tokens * CHAR_PER_TOKEN),
        "tool_wall_chars": int(wall_tokens * CHAR_PER_TOKEN * 0.5),
        "retain_tokens": int(l_tokens * RETAIN_RATIO),
        "summary_budget_tokens": int(l_tokens * SUMMARY_BUDGET_RATIO),
    }
