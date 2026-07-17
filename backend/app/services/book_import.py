"""Book import: parse TXT / EPUB into chapters and store as Book + BookChapter rows."""
import os
import re
from dataclasses import dataclass

import ebooklib
from ebooklib import epub
from bs4 import BeautifulSoup

from app.database import AsyncSessionLocal
from app.models.book import Book, BookChapter


# 常见章节标题：第X章/回/节/卷/部/篇、Chapter N、序章/楔子/尾声/后记 等
_CN_NUM = r"[0-9零一二三四五六七八九十百千两]"
CHAPTER_RE = re.compile(
    rf"^[ \t　]*("
    rf"第\s*{_CN_NUM}+\s*[章回节卷部篇]"
    rf"|Chapter\s+\d+"
    rf"|CHAPTER\s+\d+"
    rf"|序章|序言|楔子|引子|前言|后记|尾声|终章|番外"
    rf")[^\n]*$",
    re.MULTILINE,
)


@dataclass
class ParsedChapter:
    title: str | None
    content: str


# strip parenthetical download-source tails from titles like
# "第三个警察 (弗兰.奥布莱恩) (z-library.sk, 1lib.sk, z-lib.sk)"
_SOURCE_HINT_RE = re.compile(
    r"(?:z-?lib|zlib|1lib|libgen|annas-archive|annas.archive|calibre|"
    r"epubw|epubee|epub\.pub|kepub|readfree|xbookcn|txtzz|zxcs|"
    r"txt80|dxsxs|shuyaya|txtnovel|com|org|net|sk)",
    re.IGNORECASE,
)


def clean_book_title(raw: str | None, author: str | None = None) -> str:
    """Strip parenthetical junk from imported titles like
    "第三个警察 (弗兰.奥布莱恩) (z-library.sk, 1lib.sk, z-lib.sk)".

    Rule: iteratively drop the trailing (…) or （…） block if it (a) contains a URL-like
    fragment or known ebook-source keyword, (b) is a comma-separated list (source dumps),
    or (c) matches the book's author field. Never touches parentheticals that look like
    real title content (subtitles, translation notes)."""
    if not raw:
        return ""
    s = raw.strip()
    author_norm = (author or "").strip().lower() if author else ""
    for _ in range(6):  # cap iterations, real titles have at most a few
        m = re.search(r"\s*[（(]([^（()）]*)[)）]\s*$", s)
        if not m:
            break
        inner = m.group(1).strip()
        if not inner:
            s = s[: m.start()].rstrip()
            continue
        looks_like_source = bool(_SOURCE_HINT_RE.search(inner)) or "," in inner or "，" in inner
        inner_norm = inner.lower()
        looks_like_author = bool(
            author_norm and (inner_norm == author_norm or inner_norm in author_norm or author_norm in inner_norm)
        )
        if not (looks_like_source or looks_like_author):
            break
        s = s[: m.start()].rstrip()
    return s or (raw.strip())


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


_EPUB_BLOCK_TAGS = (
    "p", "li", "blockquote", "pre", "dt", "dd", "tr",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "div", "section", "article", "aside",
)


def _extract_epub_text(soup: BeautifulSoup) -> str:
    """Extract EPUB text without turning inline tags into paragraph breaks."""
    for br in soup.find_all("br"):
        br.replace_with("\n")

    # Add separators at actual block boundaries. Container blocks that already
    # contain direct block children do not need another separator of their own.
    for block in soup.find_all(_EPUB_BLOCK_TAGS):
        if block.name in {"div", "section", "article", "aside"} and block.find(
            _EPUB_BLOCK_TAGS, recursive=False
        ) is not None:
            continue
        block.append("\n")

    return _clean(soup.get_text(""))


def parse_txt(raw: str) -> list[ParsedChapter]:
    text = _clean(raw)
    if not text:
        return []
    matches = list(CHAPTER_RE.finditer(text))
    if not matches:
        return [ParsedChapter(title=None, content=text)]

    chapters: list[ParsedChapter] = []
    preface = text[: matches[0].start()].strip()
    if preface:
        chapters.append(ParsedChapter(title=None, content=preface))

    for i, m in enumerate(matches):
        title = m.group(0).strip()
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[body_start:body_end].strip()
        chapters.append(ParsedChapter(title=title, content=body))
    return chapters


def _epub_doc_title(soup: BeautifulSoup) -> str | None:
    for tag in ("h1", "h2", "h3", "title"):
        el = soup.find(tag)
        if el and el.get_text(strip=True):
            return el.get_text(strip=True)
    return None


_FN_ORPHAN_RE = re.compile(r'^\s*(?:【FN:\d+】\s*)+$')


def _attach_orphan_markers(text: str) -> str:
    """独占一行的 【FN:N】 附加到前一非空行末尾（避免正文里 sup 独占段落）"""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if _FN_ORPHAN_RE.match(line):
            markers = line.strip()
            # 找前一个非空行
            for j in range(i - 1, -1, -1):
                if lines[j].strip():
                    lines[j] = lines[j].rstrip() + markers
                    lines[i] = ""
                    break
    # 去掉 attach 后留下的空行连续
    out = []
    prev_blank = False
    for line in lines:
        blank = not line.strip()
        if blank and prev_blank:
            continue
        out.append(line)
        prev_blank = blank
    return "\n".join(out).strip()


def parse_epub(path: str) -> tuple[dict, list[ParsedChapter], dict[str, dict]]:
    """返回 (meta, chapters, footnotes)。footnotes = { "1": {visible, text}, ... }
    正文里 sup/a href#anchor 被替换成 marker 【FN:N】，前端识别后渲染为可点击上标。"""
    book = epub.read_epub(path)

    def _meta(ns, name):
        data = book.get_metadata(ns, name)
        return data[0][0].strip() if data and data[0] and data[0][0] else None

    meta = {"title": _meta("DC", "title"), "author": _meta("DC", "creator")}

    id_to_item = {item.get_id(): item for item in book.get_items()}

    # 文件名 → doc_id 映射，用于跨文档 href="notes.xhtml#anchor" 解析
    filename_to_doc_id: dict[str, str] = {}
    for iid, itm in id_to_item.items():
        if itm.get_type() == ebooklib.ITEM_DOCUMENT:
            fname = itm.file_name or ""
            if fname:
                filename_to_doc_id[fname] = iid
                filename_to_doc_id[os.path.basename(fname)] = iid

    # 第 1 遍: 收集所有 spine 文档里 id 属性 → 文本，作为 footnote 目标候选
    global_anchors: dict[tuple[str, str], str] = {}
    for idref, _ in book.spine:
        item = id_to_item.get(idref)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        try:
            soup = BeautifulSoup(item.get_content(), "lxml")
        except Exception:
            continue
        for bad in soup(["script", "style"]):
            bad.decompose()
        for el in soup.find_all(id=True):
            anchor_id = (el.get("id") or "").strip()
            if not anchor_id:
                continue
            txt = _clean(el.get_text("\n"))
            # 短锚点（如 <a id="note1">[1]</a>）真正的注释内容在父块级元素里
            if len(txt) <= 5:
                parent = el.find_parent(["li", "aside", "div", "p", "section"])
                if parent is not None:
                    parent_txt = _clean(parent.get_text("\n"))
                    if len(parent_txt) > len(txt):
                        txt = parent_txt
            # footnote 通常几十~几百字；剔除过短过长的
            if 1 <= len(txt) <= 5000:
                global_anchors[(item.get_id(), anchor_id)] = txt

    # 第 2 遍: 逐 doc 替换 sup/a href#anchor → marker，同时收集实际用到的 footnotes
    chapters: list[ParsedChapter] = []
    footnotes: dict[str, dict] = {}
    footnote_key_to_num: dict[tuple[str, str], int] = {}
    fn_counter = 0

    for idref, _ in book.spine:
        item = id_to_item.get(idref)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        try:
            soup = BeautifulSoup(item.get_content(), "lxml")
        except Exception:
            continue
        for bad in soup(["script", "style"]):
            bad.decompose()

        for el in list(soup.find_all(["sup", "a"])):
            href = (el.get("href") or "").strip()
            if not href or "#" not in href:
                continue
            if href.startswith("#"):
                target_doc_id = item.get_id()
                anchor_id = href[1:].strip()
            else:
                parts = href.split("#", 1)
                target_file = parts[0].strip()
                anchor_id = parts[1].strip() if len(parts) > 1 else ""
                target_doc_id = (
                    filename_to_doc_id.get(target_file)
                    or filename_to_doc_id.get(os.path.basename(target_file))
                )
            if not anchor_id or not target_doc_id:
                continue
            key = (target_doc_id, anchor_id)
            if key not in global_anchors:
                continue
            if key not in footnote_key_to_num:
                fn_counter += 1
                footnote_key_to_num[key] = fn_counter
                visible = _clean(el.get_text()).strip() or f"[{fn_counter}]"
                footnotes[str(fn_counter)] = {
                    "visible": visible,
                    "text": global_anchors[key],
                }
            fn_num = footnote_key_to_num[key]
            el.replace_with(f"【FN:{fn_num}】")

        title = _epub_doc_title(soup)
        text = _extract_epub_text(soup)
        text = _attach_orphan_markers(text)
        if len(text) < 20:  # 跳过封面/版权等极短文档
            continue
        chapters.append(ParsedChapter(title=title, content=text))
    return meta, chapters, footnotes


async def import_book(
    path: str,
    title: str | None = None,
    author: str | None = None,
    tags: list[str] | None = None,
) -> dict:
    fmt = os.path.splitext(path)[1].lower().lstrip(".")
    if fmt not in ("txt", "epub"):
        raise ValueError(f"unsupported format: {fmt!r} (only txt / epub)")

    epub_meta: dict = {}
    footnotes: dict[str, dict] = {}
    if fmt == "txt":
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
        parsed = parse_txt(raw)
    else:
        epub_meta, parsed, footnotes = parse_epub(path)

    if not parsed:
        raise ValueError("no chapters parsed (empty or unrecognized file)")

    raw_title = title or epub_meta.get("title") or os.path.splitext(os.path.basename(path))[0]
    final_author = author or epub_meta.get("author")
    final_title = clean_book_title(raw_title, final_author)

    async with AsyncSessionLocal() as db:
        book = Book(
            title=final_title,
            author=final_author,
            format=fmt,
            source_filename=os.path.basename(path),
            total_chapters=len(parsed),
            current_chapter=0,
            tags=tags or [],
            meta={"imported_by": "import_book", "footnotes": footnotes},
        )
        db.add(book)
        await db.flush()

        for idx, ch in enumerate(parsed):
            db.add(BookChapter(
                book_id=book.id,
                chapter_index=idx,
                title=ch.title,
                content=ch.content,
                char_count=len(ch.content),
            ))
        await db.commit()

        return {
            "book_id": str(book.id),
            "title": final_title,
            "author": final_author,
            "format": fmt,
            "chapters": len(parsed),
            "total_chars": sum(len(c.content) for c in parsed),
        }
