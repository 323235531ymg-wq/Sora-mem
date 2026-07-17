"""上下文压缩用的轻量 token 估算。

不依赖分词器、不读 usage：用「字符数 ÷ 固定比例」近似 token，
只用于压缩触发判断与保留区切割（有 5% 缓冲，精度足够）。
CHAR_PER_TOKEN 偏保守（稳妥早压、不易超窗口），实测后再调。
"""

CHAR_PER_TOKEN = 1.2


def estimate_tokens(text: str | None) -> int:
    """把字符数除以固定比例，近似成 token 数。"""
    if not text:
        return 0
    return int(len(text) / CHAR_PER_TOKEN)
