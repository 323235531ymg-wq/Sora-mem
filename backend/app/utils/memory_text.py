def looks_like_memory_metadata_output(text: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    lowered = cleaned.lower()
    metadata_tokens = ("created_at=", "updated_at=", "category=", "mood_score=", "id=")
    token_count = sum(1 for token in metadata_tokens if token in lowered)
    if token_count >= 2:
        return True
    return lowered.startswith(metadata_tokens)


def count_cjk_chars(text: str) -> int:
    return sum(1 for ch in (text or "") if "\u4e00" <= ch <= "\u9fff")


def is_valid_consolidated_memory_text(text: str, user_display_name: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    if looks_like_memory_metadata_output(cleaned):
        return False
    if cleaned in {"```json", "```", "{", "}", "[", "]"}:
        return False
    if cleaned.startswith(("```", "{", "}", "[", "]", '"主题"', "主题:", "主题：")):
        return False
    if count_cjk_chars(cleaned) < 20:
        return False
    return True


def normalize_consolidated_memory_text(
    text: str,
    user_display_name: str,
    assistant_display_name: str,
    force_prefix: bool = False,
) -> str:
    cleaned = (text or "").strip()
    cleaned = cleaned.lstrip("-*•0123456789.、)） \t")
    if force_prefix and cleaned and not cleaned.startswith(user_display_name):
        cleaned = user_display_name + cleaned.lstrip("，。:：；; ")
    return cleaned
