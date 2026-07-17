"""Locate an anchor text within chapter content, avoiding taken spans.

Shared by book_preread (autonomous mark generation) and memory_server's
add_annotation (chat-triggered highlights): both translate an anchor string
into (start_offset, end_offset) without stepping on existing highlights.
"""


def locate_annotation(
    anchor: str,
    content: str,
    taken: list[tuple[int, int]],
) -> tuple[int, int] | None:
    """Find `anchor` in `content` avoiding overlap with already-taken spans."""
    if not anchor:
        return None
    start = 0
    while True:
        pos = content.find(anchor, start)
        if pos < 0:
            return None
        end = pos + len(anchor)
        if not any(pos < e and end > s for s, e in taken):
            return pos, end
        start = pos + 1
