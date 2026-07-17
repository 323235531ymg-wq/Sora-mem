import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import {
  Upload, Trash2, ChevronLeft, ChevronRight, ArrowRight, X, Highlighter, Send,
  MoreHorizontal, Pin, FolderPlus, Check, Plus, ChevronDown, ChevronUp, Copy, Pencil,
  Search,
} from 'lucide-react'
import {
  listBooks, getBook, getChapter, updateBook, uploadBook, deleteBook,
  listAnnotations, createAnnotation, deleteAnnotation, listAnnotationComments, addAnnotationComment,
  triggerPreread, listBookCategories,
  type BookRecord, type ChapterMeta, type ChapterContent,
  type AnnotationRecord, type AnnotationCommentRecord,
  type ReaderContext,
  reportClientDiagnostic,
} from './api'


interface Para { text: string; start: number; end: number }
interface PageSpan { start: number; end: number }
interface ReaderSelection { start: number; end: number; text: string; left: number; top: number; below: boolean }

type NativeReaderBridge = {
  setSelectionActionsEnabled?: (enabled: boolean) => void
}

function getNativeReaderBridge(): NativeReaderBridge | null {
  if (typeof window === 'undefined') return null
  return (window as unknown as { SoraReader?: NativeReaderBridge }).SoraReader ?? null
}

interface ReaderPageProps {
  categoryFilter?: string | null // null / undefined / 'all' = all ; 'pinned' = Pinned ; else = tag name
  onCategoriesShouldRefresh?: () => void
  onBookCountChange?: (n: number) => void
  onModeChange?: (mode: 'shelf' | 'reading') => void
  onContextChange?: (ctx: ReaderContext | null) => void
  booksVersion?: string | null
  readerBackRef?: React.MutableRefObject<() => void>   // App backHandler 通过 ref 调 closeBook 回书架 (问题 7)
  readerAnnCloseRef?: React.MutableRefObject<() => void>   // App backHandler 通过 ref 关划线弹窗
}

// 模块级缓存：books 列表跨 ReaderPage 挂载保留，重进书架先显示缓存再静默刷新（对齐其他页面）
let booksCache: BookRecord[] | null = null

const TWO_COL_MIN_WIDTH = 1000  // viewport width at which we render two pages side by side

function buildParagraphs(content: string): Para[] {
  const out: Para[] = []
  let cursor = 0
  for (const text of content.split('\n')) {
    out.push({ text, start: cursor, end: cursor + text.length })
    cursor += text.length + 1
  }
  return out
}

// map a DOM (node, offset) inside the content to a character offset in chapter content
function pointToOffset(root: HTMLElement, node: Node, offset: number): number | null {
  let el: Node | null = node
  while (el && el !== root) {
    if (el instanceof HTMLElement && el.dataset.start !== undefined) break
    el = el.parentNode
  }
  if (!(el instanceof HTMLElement) || el.dataset.start === undefined) return null
  const base = parseInt(el.dataset.start, 10)
  let acc = 0
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
  let tn = walker.nextNode()
  while (tn) {
    if (tn === node) return base + acc + offset
    acc += (tn.textContent || '').length
    tn = walker.nextNode()
  }
  return base + acc
}

// display-side title cleanup — mirrors backend clean_book_title() so old imports render clean too
const SOURCE_KEYWORDS = /(z-?lib|zlib|1lib|libgen|annas[-.]?archive|calibre|epub[wj]?|epubee|epub\.pub|kepub|readfree|xbookcn|txtzz|zxcs|txt80|dxsxs|shuyaya|txtnovel|\.com|\.org|\.net|\.sk)/i
function displayTitle(raw: string, author?: string | null): string {
  let s = (raw || '').trim()
  const authorNorm = (author || '').trim().toLowerCase()
  for (let i = 0; i < 6; i++) {
    const m = /\s*[（(]([^（()）]*)[)）]\s*$/.exec(s)
    if (!m) break
    const inner = m[1].trim()
    if (!inner) { s = s.slice(0, m.index).trimEnd(); continue }
    const innerLower = inner.toLowerCase()
    const isSource = SOURCE_KEYWORDS.test(inner) || inner.includes(',') || inner.includes('，')
    const isAuthor = !!authorNorm && (innerLower === authorNorm || innerLower.includes(authorNorm) || authorNorm.includes(innerLower))
    if (!isSource && !isAuthor) break
    s = s.slice(0, m.index).trimEnd()
  }
  return s || (raw || '').trim()
}

// ── pagination (manual measurement, cuts between lines — never through characters) ──
function splitAt(el: HTMLElement, relStart: number, textLen: number, cTop: number, pageBottom: number): { rel: number; bottomY: number } {
  const textNode = el.firstChild
  if (!textNode || textLen <= relStart) {
    const r = el.getBoundingClientRect()
    return { rel: relStart, bottomY: r.bottom - cTop }
  }
  const range = document.createRange()
  let lo = relStart, hi = textLen, best = relStart
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    range.setStart(textNode, relStart)
    range.setEnd(textNode, Math.min(mid, textLen))
    const rb = range.getBoundingClientRect().bottom - cTop
    if (rb <= pageBottom) { best = mid; lo = mid + 1 }
    else hi = mid - 1
  }
  range.setStart(textNode, relStart)
  range.setEnd(textNode, Math.min(Math.max(best, relStart + 1), textLen))
  const bottomY = range.getBoundingClientRect().bottom - cTop
  return { rel: best, bottomY }
}

function paginate(measureEl: HTMLElement, paras: Para[], pageHeight: number): PageSpan[] {
  const pEls = Array.from(measureEl.querySelectorAll<HTMLElement>('p[data-start]'))
  if (pEls.length === 0 || paras.length === 0 || pageHeight <= 0) {
    return [{ start: 0, end: paras.length ? paras[paras.length - 1].end : 0 }]
  }
  const cTop = measureEl.getBoundingClientRect().top
  const pages: PageSpan[] = []
  let pageStart = paras[0].start
  let pageTopY = pEls[0].getBoundingClientRect().top - cTop
  const lastEnd = paras[paras.length - 1].end
  let guard = 0

  for (let i = 0; i < pEls.length && i < paras.length; i++) {
    const el = pEls[i]
    const para = paras[i]
    const textLen = (el.textContent || '').length
    let relStart = 0
    for (;;) {
      if (guard++ > 100000) return pages.length ? pages : [{ start: 0, end: lastEnd }]
      const bottom = el.getBoundingClientRect().bottom - cTop
      const pageBottom = pageTopY + pageHeight
      if (bottom <= pageBottom) break
      const cut = splitAt(el, relStart, textLen, cTop, pageBottom)
      if (cut.rel <= relStart) {
        const cutOffset = para.start + relStart
        if (pageStart < cutOffset) {
          pages.push({ start: pageStart, end: cutOffset })
          pageStart = cutOffset
        }
        pageTopY = relStart === 0 ? (el.getBoundingClientRect().top - cTop) : (cut.bottomY || pageTopY)
        continue
      }
      const cutOffset = para.start + cut.rel
      if (pageStart < cutOffset) {
        pages.push({ start: pageStart, end: cutOffset })
        pageStart = cutOffset
      }
      pageTopY = cut.bottomY
      if (cut.rel >= textLen) break
      relStart = cut.rel
    }
  }
  if (pageStart < lastEnd || pages.length === 0) {
    pages.push({ start: pageStart, end: lastEnd })
  }
  return pages
}

export default function ReaderPage({ categoryFilter, onCategoriesShouldRefresh, onBookCountChange, onModeChange, onContextChange, booksVersion, readerBackRef, readerAnnCloseRef }: ReaderPageProps) {
  const [mode, setMode] = useState<'shelf' | 'reading'>('shelf')
  const [books, setBooks] = useState<BookRecord[]>(() => booksCache ?? [])
  const [loading, setLoading] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [shelfSearchQuery, setShelfSearchQuery] = useState('')
  const [error, setError] = useState<string | null>(null)

  const [book, setBook] = useState<BookRecord | null>(null)
  const [chapters, setChapters] = useState<ChapterMeta[]>([])
  const [chapter, setChapter] = useState<ChapterContent | null>(null)
  const [annotations, setAnnotations] = useState<AnnotationRecord[]>([])
  const [page, setPage] = useState(0)
  const [pages, setPages] = useState<PageSpan[]>([])
  const [flipDir, setFlipDir] = useState<'next' | 'prev'>('next')

  const [pendingSel, setPendingSel] = useState<ReaderSelection | null>(null)
  const [activeAnn, setActiveAnn] = useState<AnnotationRecord | null>(null)
  const [openFn, setOpenFn] = useState<{ num: string; x: number; y: number } | null>(null)
  const [immersion, setImmersion] = useState(true)   // 沉浸模式：进 reading 默认隐藏各 UI，点中央 toggle
  const [thread, setThread] = useState<AnnotationCommentRecord[]>([])
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)

  const [menuOpenId, setMenuOpenId] = useState<string | null>(null)
  const [menuPos, setMenuPos] = useState<{ top: number; left: number; above?: boolean } | null>(null)
  const [categoryPickerFor, setCategoryPickerFor] = useState<BookRecord | null>(null)
  const [categoryDraft, setCategoryDraft] = useState('')
  const [deleteConfirmBook, setDeleteConfirmBook] = useState<BookRecord | null>(null)
  const [editBookTarget, setEditBookTarget] = useState<BookRecord | null>(null)
  const [editTitleDraft, setEditTitleDraft] = useState('')
  const [editAuthorDraft, setEditAuthorDraft] = useState('')
  const [deleteAnnConfirm, setDeleteAnnConfirm] = useState(false)
  const [twoCol, setTwoCol] = useState(() => typeof window !== 'undefined' && window.innerWidth >= TWO_COL_MIN_WIDTH)
  const [tocOpenSidebar, setTocOpenSidebar] = useState(true)
  const [hlListOpen, setHlListOpen] = useState(false)
  const [sidebarSlot, setSidebarSlot] = useState<HTMLElement | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const viewportRef = useRef<HTMLDivElement | null>(null)
  const contentRef = useRef<HTMLDivElement | null>(null)
  const measureRef = useRef<HTMLDivElement | null>(null)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const pendingLastPage = useRef(false)

  const refreshShelf = useCallback(async (options: { silent?: boolean } = {}) => {
    const silent = options.silent === true
    if (!silent) setLoading(true)
    setError(null)
    try {
      const rows = await listBooks()
      booksCache = rows
      setBooks(rows)
    } catch (e) { if (!silent) setError((e as Error).message) }
    finally { if (!silent) setLoading(false) }
  }, [])

  // 首次 mount：有 cache 就静默刷新，无 cache 才 show loading
  useEffect(() => {
    const hasCache = booksCache !== null && booksCache.length > 0
    const timer = window.setTimeout(() => { void refreshShelf({ silent: hasCache }) }, 0)
    return () => window.clearTimeout(timer)
  }, [refreshShelf])

  // sync/versions 里 books 变化时静默刷新（跟 memory/diary 页一致）
  const lastBooksVersionRef = useRef<string | null>(null)
  useEffect(() => {
    if (!booksVersion) return
    if (lastBooksVersionRef.current === null) {
      lastBooksVersionRef.current = booksVersion
      return
    }
    if (booksVersion !== lastBooksVersionRef.current) {
      lastBooksVersionRef.current = booksVersion
      void refreshShelf({ silent: true })
    }
  }, [booksVersion, refreshShelf])
  useEffect(() => { onBookCountChange?.(books.length) }, [books.length, onBookCountChange])
  useEffect(() => { onModeChange?.(mode) }, [mode, onModeChange])

  // 沉浸模式 body class：仅在 reading mode + immersion=true 时隐藏 UI
  useEffect(() => {
    if (typeof document === 'undefined') return
    const shouldHide = mode === 'reading' && immersion
    if (shouldHide) document.body.classList.add('reader-ui-hidden')
    else document.body.classList.remove('reader-ui-hidden')
    return () => { document.body.classList.remove('reader-ui-hidden') }
  }, [mode, immersion])

  // 划线弹窗打开时给 body 加 class，CSS 里让沉浸模式下陪读开关也显示
  useEffect(() => {
    if (typeof document === 'undefined') return
    if (activeAnn) document.body.classList.add('reader-ann-open')
    else document.body.classList.remove('reader-ann-open')
    return () => { document.body.classList.remove('reader-ann-open') }
  }, [activeAnn])

  // C3 Step 2: 陪读上下文推送。book/chapter/page/pages/activeAnn/twoCol 任一变化时
  // 构造 ReaderContext 并通过 onContextChange 传出（App.tsx 存 ref，三条流按需读）。
  useEffect(() => {
    if (!onContextChange) return
    if (!book || !chapter || pages.length === 0) {
      onContextChange(null)
      return
    }
    const first = pages[page]
    if (!first) {
      onContextChange(null)
      return
    }
    const second = twoCol ? pages[page + 1] : null
    onContextChange({
      book_id: book.book_id,
      chapter: chapter.index,
      visible_start: first.start,
      visible_end: second ? second.end : first.end,
      focused_annotation_id: activeAnn?.annotation_id ?? null,
    })
  }, [book, chapter, page, pages, activeAnn, twoCol, onContextChange])

  // C3 fixes B: detect two-column threshold from viewport's actual width,
  // so that the co-reading drawer (which shrinks .main) triggers a re-layout.
  useEffect(() => {
    const el = viewportRef.current
    if (!el) return
    const check = (w: number) => setTwoCol(w >= TWO_COL_MIN_WIDTH)
    check(el.getBoundingClientRect().width)
    const ro = new ResizeObserver(([entry]) => {
      if (entry) check(entry.contentRect.width)
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [mode])

  // continuously locate the reading-sidebar portal slot — sidebar collapse/reopen recreates the DOM node
  useEffect(() => {
    if (mode !== 'reading') {
      const frame = window.requestAnimationFrame(() => setSidebarSlot(null))
      return () => window.cancelAnimationFrame(frame)
    }
    const check = () => {
      const el = document.getElementById('reader-reading-sidebar-slot')
      setSidebarSlot((cur) => cur === el ? cur : el)
    }
    const frame = window.requestAnimationFrame(check)
    const mo = new MutationObserver(check)
    mo.observe(document.body, { childList: true, subtree: true })
    return () => {
      window.cancelAnimationFrame(frame)
      mo.disconnect()
    }
  }, [mode])

  const prereadTimersRef = useRef<number[]>([])
  const pendingOffsetRef = useRef(0)
  const loadChapter = useCallback(async (bookId: string, index: number, goLast = false, goOffset = 0) => {
    pendingLastPage.current = goLast
    pendingOffsetRef.current = goOffset
    setPendingSel(null); setActiveAnn(null)
    const [ch, anns] = await Promise.all([getChapter(bookId, index), listAnnotations(bookId, index)])
    setChapter(ch); setAnnotations(anns); setPage(0); setPages([])
    // sync local book state so the offset-save effect sees the new current_chapter immediately
    setBook((b) => b ? { ...b, current_chapter: index, last_offset: goOffset > 0 ? b.last_offset : 0 } : b)
    if (goOffset > 0) {
      void updateBook(bookId, { current_chapter: index }).catch(() => {})
    } else {
      void updateBook(bookId, { current_chapter: index, last_offset: 0 }).catch(() => {})
    }
    void triggerPreread(bookId, index)
    prereadTimersRef.current.forEach((id) => window.clearTimeout(id))
    prereadTimersRef.current = []
    const scheduleRefresh = (delayMs: number) => window.setTimeout(async () => {
      try {
        const fresh = await listAnnotations(bookId, index)
        setAnnotations((prev) => (fresh.length > prev.length ? fresh : prev))
      } catch { /* ignore */ }
    }, delayMs)
    prereadTimersRef.current.push(scheduleRefresh(6000), scheduleRefresh(15000), scheduleRefresh(30000))
  }, [])

  useEffect(() => () => {
    prereadTimersRef.current.forEach((id) => window.clearTimeout(id))
  }, [])

  useEffect(() => {
    if (!book || !chapter) return
    const bookId = book.book_id
    const chapterIndex = chapter.index
    const handler = () => {
      void listAnnotations(bookId, chapterIndex)
        .then((fresh) => setAnnotations((prev) => (fresh.length > prev.length ? fresh : prev)))
        .catch(() => {})
    }
    window.addEventListener('sora-annotation-added', handler)
    return () => window.removeEventListener('sora-annotation-added', handler)
  }, [book, chapter])

  const openBook = useCallback(async (b: BookRecord) => {
    setError(null)
    try {
      const detail = await getBook(b.book_id)
      setBook(detail.book); setChapters(detail.chapters); setMode('reading')
      await loadChapter(b.book_id, detail.book.current_chapter || 0, false, detail.book.last_offset || 0)
    } catch (e) { setError((e as Error).message) }
  }, [loadChapter])

  const closeBook = useCallback(() => {
    setMode('shelf'); setBook(null); setChapter(null); setAnnotations([]); setActiveAnn(null)
    void refreshShelf()
  }, [refreshShelf])

  // 问题 7: App backHandler 通过 ref 调 closeBook 回书架
  useEffect(() => {
    if (!readerBackRef) return
    readerBackRef.current = () => { if (mode === 'reading') closeBook() }
    return () => { if (readerBackRef) readerBackRef.current = () => {} }
  }, [readerBackRef, mode, closeBook])

  // App backHandler 通过 ref 关划线弹窗
  useEffect(() => {
    if (!readerAnnCloseRef) return
    readerAnnCloseRef.current = () => setActiveAnn(null)
    return () => { if (readerAnnCloseRef) readerAnnCloseRef.current = () => {} }
  }, [readerAnnCloseRef])

  const measure = useCallback(() => {
    const vp = viewportRef.current, mel = measureRef.current
    if (!vp || !mel || !chapter) return
    const w = vp.clientWidth, h = vp.clientHeight
    if (w <= 0 || h <= 0) return
    // measure by single-column width; two-column layout renders TWO of these side by side
    const colGap = 40
    const colWidth = twoCol ? Math.floor((w - colGap) / 2) : w
    mel.style.width = `${colWidth}px`
    const cs = getComputedStyle(mel)
    const padV = (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0)
    const paras = buildParagraphs(chapter.content)
    const pgs = paginate(mel, paras, h - padV)
    setPages(pgs)
    setPage((p) => {
      if (pendingLastPage.current) { pendingLastPage.current = false; return Math.max(0, pgs.length - 1) }
      if (pendingOffsetRef.current > 0) {
        const off = pendingOffsetRef.current
        pendingOffsetRef.current = 0
        const idx = pgs.findIndex((s) => s.start <= off && off < s.end)
        return idx >= 0 ? idx : 0
      }
      return Math.min(p, pgs.length - 1)
    })
  }, [chapter, twoCol])

  // re-paginate when the viewport itself resizes (sidebar collapse changes it even without a window resize)
  useEffect(() => {
    const vp = viewportRef.current
    if (!vp) return
    const ro = new ResizeObserver(() => measure())
    ro.observe(vp)
    return () => ro.disconnect()
  }, [measure])

  useLayoutEffect(() => { measure() }, [chapter, twoCol, measure])
  // v7: debounced save of chapter-internal char offset so re-opening resumes at exact page
  // C3 Step 3: 同时上报 max_progress（前端算好 float 0-1，后端 max() 保护只增不减）
  useEffect(() => {
    if (!book || !chapter || pages.length === 0) return
    if (chapter.index !== (book.current_chapter || 0)) return
    const offset = pages[page]?.start ?? 0
    // 全书总字符 & 当前章节之前累积字符 —— 从 chapters 数组算
    const totalChars = chapters.reduce((sum, c) => sum + (c.char_count || 0), 0)
    const charsBefore = chapters.slice(0, chapter.index).reduce((sum, c) => sum + (c.char_count || 0), 0)
    // 当前可见范围末尾（双栏取右页 end；单栏取本页 end）
    const visibleEnd = twoCol ? (pages[page + 1]?.end ?? pages[page]?.end ?? 0) : (pages[page]?.end ?? 0)
    const currentReadChars = charsBefore + visibleEnd
    const progress = totalChars > 0 ? Math.min(1, currentReadChars / totalChars) : 0
    const id = window.setTimeout(() => {
      void updateBook(book.book_id, { last_offset: offset, max_progress: progress }).catch(() => {})
    }, 500)
    return () => window.clearTimeout(id)
  }, [page, pages, book, chapter, chapters, twoCol])
  useEffect(() => {
    const onResize = () => measure()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [measure])

  const pageCount = Math.max(1, pages.length)

  const step = twoCol ? 2 : 1
  // 翻页 400ms 内在 body 加 class 全局禁 user-select，防止 touchend 后合成 mouseup 在同位置误选下一页文字
  const suppressSelectionDuringFlip = useCallback(() => {
    if (typeof document === 'undefined') return
    document.body.classList.add('reader-suppress-select')
    window.setTimeout(() => {
      document.body.classList.remove('reader-suppress-select')
    }, 400)
  }, [])

  const flipNext = useCallback(() => {
    if (!book || !chapter) return
    if (pages.length === 0) return  // 跨章加载中 pages 未 measure 完成时不响应，防止连翻两次动画重叠
    setPendingSel(null); setFlipDir('next')
    suppressSelectionDuringFlip()
    if (page + step < pageCount) { setPage(page + step); return }
    if (chapter.has_next) void loadChapter(book.book_id, chapter.index + 1)
  }, [book, chapter, page, pages.length, pageCount, step, loadChapter, suppressSelectionDuringFlip])

  const flipPrev = useCallback(() => {
    if (!book || !chapter) return
    if (pages.length === 0) return
    setPendingSel(null); setFlipDir('prev')
    suppressSelectionDuringFlip()
    if (page > 0) { setPage(Math.max(0, page - step)); return }
    if (chapter.has_prev) void loadChapter(book.book_id, chapter.index - 1, true)
  }, [book, chapter, page, pages.length, step, loadChapter, suppressSelectionDuringFlip])

  // 手机端触摸滑动翻页：水平位移 >40 且大于垂直，800ms 内 = 有效 swipe
  const touchStartRef = useRef<{ x: number; y: number; time: number } | null>(null)
  const onStageTouchStart = useCallback((e: React.TouchEvent) => {
    if (activeAnn || pendingSel) return
    const t = e.touches[0]
    touchStartRef.current = { x: t.clientX, y: t.clientY, time: Date.now() }
  }, [activeAnn, pendingSel])
  const onStageTouchEnd = useCallback((e: React.TouchEvent) => {
    const start = touchStartRef.current
    touchStartRef.current = null
    if (!start) return
    if (activeAnn || pendingSel) return
    const sel = window.getSelection()
    if (sel && sel.toString().length > 0) return
    const t = e.changedTouches[0]
    const dx = t.clientX - start.x
    const dy = t.clientY - start.y
    const elapsed = Date.now() - start.time
    // Tap 判定 (位移<40 且 <300ms)：左边 30% 上一页，右边 30% 下一页，中间 30-70% toggle 沉浸 UI
    if (Math.abs(dx) < 40 && Math.abs(dy) < 40 && elapsed < 300) {
      const stage = stageRef.current
      if (!stage) return
      const rect = stage.getBoundingClientRect()
      const relX = (t.clientX - rect.left) / rect.width
      if (relX < 0.3) flipPrev()
      else if (relX > 0.7) flipNext()
      else { suppressSelectionDuringFlip(); setImmersion((v) => !v) }   // 中央 tap toggle UI，同时短暂禁 selection
      window.getSelection()?.removeAllRanges()  // 清除 tap 意外触发的 selection
      return
    }
    // Swipe 判定
    if (elapsed > 800) return
    if (Math.abs(dy) > Math.abs(dx)) return
    if (Math.abs(dx) < 40) return
    if (dx < 0) flipNext()
    else flipPrev()
    window.getSelection()?.removeAllRanges()
  }, [activeAnn, pendingSel, flipNext, flipPrev, suppressSelectionDuringFlip])

  // 桌面 click 中央区翻页（不再 toggle 沉浸——桌面不用沉浸模式）
  const onStageClick = useCallback((e: React.MouseEvent) => {
    if (activeAnn || pendingSel) return
    // 触屏走 tap 分支，桌面走这里
    if (typeof window !== 'undefined' && 'ontouchstart' in window && window.matchMedia('(pointer: coarse)').matches) return
    const sel = window.getSelection()
    if (sel && sel.toString().length > 0) return
    const stage = stageRef.current
    if (!stage) return
    const rect = stage.getBoundingClientRect()
    const relX = (e.clientX - rect.left) / rect.width
    if (relX < 0.3) flipPrev()
    else if (relX > 0.7) flipNext()
    // 中央区桌面不响应（沉浸模式仅手机）
  }, [activeAnn, pendingSel, flipNext, flipPrev])

  useEffect(() => {
    if (mode !== 'reading') return
    const onKey = (e: KeyboardEvent) => {
      if (activeAnn || pendingSel) return
      if (e.key === 'ArrowRight') flipNext()
      else if (e.key === 'ArrowLeft') flipPrev()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [mode, activeAnn, pendingSel, flipNext, flipPrev])

  const captureCurrentSelection = useCallback((): ReaderSelection | null => {
    const sel = window.getSelection()
    const stage = stageRef.current
    if (!sel || sel.isCollapsed || !contentRef.current || !stage || sel.rangeCount === 0) return null
    const range = sel.getRangeAt(0)
    if (!contentRef.current.contains(range.commonAncestorContainer)) return null
    const text = sel.toString().trim()
    const start = pointToOffset(contentRef.current, range.startContainer, range.startOffset)
    const end = pointToOffset(contentRef.current, range.endContainer, range.endOffset)
    if (start == null || end == null || !text) return null
    const rect = range.getBoundingClientRect()
    const sr = stage.getBoundingClientRect()
    const topAbove = rect.top - sr.top
    const below = topAbove < 44
    return {
      start: Math.min(start, end), end: Math.max(start, end), text,
      left: rect.left - sr.left + rect.width / 2,
      top: below ? rect.bottom - sr.top + 8 : rect.top - sr.top - 8,
      below,
    }
  }, [])

  const onMouseUp = useCallback(() => {
    // APK 共读使用 Android 原生 selection toolbar；不要再显示一层网页气泡。
    if (getNativeReaderBridge()?.setSelectionActionsEnabled) return
    const captured = captureCurrentSelection()
    if (!captured) { setPendingSel(null); return }
    setActiveAnn(null)
    setPendingSel(captured)
  }, [captureCurrentSelection])

  // [手机端划线 20260715] selectionchange 兜底
  // 手机端手指抬起不派发 mouseup，靠 selectionchange debounce 250ms 触发划线气泡
  useEffect(() => {
    if (mode !== 'reading') return
    const isTouch = typeof window !== 'undefined'
      && 'ontouchstart' in window
      && window.matchMedia('(pointer: coarse)').matches
    if (!isTouch) return
    // APK 由 Android 原生 selection toolbar 提供 Highlight；保留选区和拖动手柄。
    if (getNativeReaderBridge()?.setSelectionActionsEnabled) return
    let timer: number | null = null
    const onSelChange = () => {
      if (timer !== null) window.clearTimeout(timer)
      timer = window.setTimeout(() => {
        const sel = window.getSelection()
        if (!sel || sel.isCollapsed) return
        if (sel.rangeCount === 0) return
        const range = sel.getRangeAt(0)
        if (contentRef.current?.contains(range.commonAncestorContainer)) {
          onMouseUp()
        }
      }, 250)
    }
    document.addEventListener('selectionchange', onSelChange)
    return () => {
      document.removeEventListener('selectionchange', onSelChange)
      if (timer !== null) window.clearTimeout(timer)
    }
  }, [mode, onMouseUp])

  // APK 内进 reading 时给系统 selection toolbar 增加 Highlight 操作。
  // Web 侧无 bridge 时（PWA / 浏览器）无副作用
  useEffect(() => {
    if (mode !== 'reading') return
    const bridge = getNativeReaderBridge()
    bridge?.setSelectionActionsEnabled?.(true)
    return () => { bridge?.setSelectionActionsEnabled?.(false) }
  }, [mode])

  // onDocMouseDownClearSel: clear stale bubble when clicking outside stage/wrapper
  useEffect(() => {
    if (!pendingSel) return
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node | null
      if (!t) return
      const wrap = document.querySelector('.reader-hl-btns')
      if (wrap && wrap.contains(t)) return
      setPendingSel(null)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [pendingSel])

  const openBubbleFor = useCallback((ann: AnnotationRecord) => {
    void reportClientDiagnostic({
      event: 'reader_annotation_open_request',
      meta: {
        annotation_id: ann.annotation_id,
        source: ann.source,
        native_reader_bridge: Boolean(getNativeReaderBridge()),
        viewport_width: window.innerWidth,
        viewport_height: window.innerHeight,
        theme: document.documentElement.getAttribute('data-theme') || 'default',
      },
    })
    setActiveAnn(ann); setDraft(''); setDeleteAnnConfirm(false)
    // 问题 3: 关闭弹窗再打开时保留 sending 中的 optimistic message，避免它被 setThread([]) 清掉
    // 只保留跟新 ann 匹配的 pending optimistic，其他清空
    setThread((prev) => prev.filter((c) =>
      c.comment_id.startsWith('pending-') && c.annotation_id === ann.annotation_id
    ))
    void listAnnotationComments(ann.annotation_id).then((r) =>
      setThread((prev) => {
        const pending = prev.filter((c) => c.comment_id.startsWith('pending-'))
        return [...r.items, ...pending]
      })
    ).catch(() => {})
  }, [])

  // White-screen diagnostics: distinguish a React/render failure from a native
  // WebView compositor failure after the annotation modal has committed.
  useEffect(() => {
    if (!activeAnn) return
    const annotationId = activeAnn.annotation_id
    const frame = window.requestAnimationFrame(() => {
      const modal = document.querySelector<HTMLElement>('.reader-bubble-modal')
      const rect = modal?.getBoundingClientRect()
      void reportClientDiagnostic({
        event: 'reader_annotation_modal_committed',
        meta: {
          annotation_id: annotationId,
          modal_present: Boolean(modal),
          modal_width: rect ? Math.round(rect.width) : 0,
          modal_height: rect ? Math.round(rect.height) : 0,
          body_classes: document.body.className,
          visibility_state: document.visibilityState,
        },
      })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [activeAnn])

  // Footnote 弹窗：点击 sup 打开/关闭，点空白关闭，再次点同一 sup 关闭
  const handleFnClick = useCallback((num: string, ev: React.MouseEvent) => {
    ev.stopPropagation()
    const rect = (ev.currentTarget as HTMLElement).getBoundingClientRect()
    setOpenFn((prev) => {
      if (prev?.num === num) return null  // toggle
      return { num, x: rect.left + rect.width / 2, y: rect.top }
    })
  }, [])

  useEffect(() => {
    if (!openFn) return
    const close = () => setOpenFn(null)
    document.addEventListener('mousedown', close)
    document.addEventListener('touchstart', close, { passive: true })
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('touchstart', close)
    }
  }, [openFn])

  const createHighlightFromSelection = useCallback(async (selection: ReaderSelection) => {
    if (!book || !chapter) return
    // if the selection overlaps an existing highlight, open that one instead of creating a duplicate
    const overlap = annotations.find((a) =>
      a.chapter_index === chapter.index &&
      a.start_offset != null && a.end_offset != null &&
      a.start_offset < selection.end && a.end_offset > selection.start
    )
    if (overlap) {
      setPendingSel(null)
      window.getSelection()?.removeAllRanges()
      openBubbleFor(overlap)
      return
    }
    try {
      const ann = await createAnnotation({
        book_id: book.book_id, chapter_index: chapter.index,
        anchor_text: selection.text, start_offset: selection.start, end_offset: selection.end,
      })
      setAnnotations((prev) => [...prev, ann])
      setPendingSel(null)
      window.getSelection()?.removeAllRanges()
      openBubbleFor(ann)
    } catch (e) { setError((e as Error).message) }
  }, [book, chapter, annotations, openBubbleFor])

  const createHighlight = useCallback(async () => {
    if (!pendingSel) return
    await createHighlightFromSelection(pendingSel)
  }, [pendingSel, createHighlightFromSelection])

  // Android 系统选择条点击 Highlight 时，读取“调整完成后的最终选区”并直接保存。
  useEffect(() => {
    if (mode !== 'reading') return
    const onNativeHighlight = () => {
      const selection = captureCurrentSelection()
      if (!selection) return
      void createHighlightFromSelection(selection)
      window.getSelection()?.removeAllRanges()
    }
    window.addEventListener('sora-reader-highlight-request', onNativeHighlight)
    return () => window.removeEventListener('sora-reader-highlight-request', onNativeHighlight)
  }, [mode, captureCurrentSelection, createHighlightFromSelection])

  const sendComment = useCallback(async () => {
    if (!activeAnn || !draft.trim() || sending) return
    const text = draft.trim()
    const pendingId = `pending-${Date.now()}`
    const optimistic: AnnotationCommentRecord = {
      comment_id: pendingId,
      annotation_id: activeAnn.annotation_id,
      role: 'user',
      author: null,
      content: text,
      created_at: new Date().toISOString(),
    }
    setThread((prev) => [...prev, optimistic])
    setSending(true); setDraft('')
    try {
      const r = await addAnnotationComment(activeAnn.annotation_id, text)
      setThread((prev) => [...prev.filter((c) => c.comment_id !== pendingId), ...r.items])
      setAnnotations((prev) => prev.map((a) => a.annotation_id === activeAnn.annotation_id
        ? { ...a, comment_count: a.comment_count + r.items.length } : a))
    } catch (e) {
      setThread((prev) => prev.filter((c) => c.comment_id !== pendingId))
      setError((e as Error).message)
    }
    finally { setSending(false) }
  }, [activeAnn, draft, sending])

  const removeActiveAnnotation = useCallback(async () => {
    if (!activeAnn) return
    try {
      await deleteAnnotation(activeAnn.annotation_id)
      setAnnotations((prev) => prev.filter((a) => a.annotation_id !== activeAnn.annotation_id))
      setActiveAnn(null)
      setDeleteAnnConfirm(false)
    } catch (e) { setError((e as Error).message) }
  }, [activeAnn])

  const onUpload = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]; if (!file) return
    setUploading(true); setError(null)
    try { await uploadBook(file); await refreshShelf() }
    catch (err) { setError((err as Error).message) }
    finally { setUploading(false); if (fileInputRef.current) fileInputRef.current.value = '' }
  }, [refreshShelf])

  const onDeleteBook = useCallback(async (bookId: string) => {
    try {
      await deleteBook(bookId)
      setDeleteConfirmBook(null)
      await refreshShelf()
      onCategoriesShouldRefresh?.()
    } catch (err) { setError((err as Error).message) }
  }, [refreshShelf, onCategoriesShouldRefresh])

  const saveEditBook = useCallback(async () => {
    if (!editBookTarget) return
    const title = editTitleDraft.trim(); if (!title) return
    const author = editAuthorDraft.trim()
    try {
      const updated = await updateBook(editBookTarget.book_id, { title, author })
      setBooks((prev) => prev.map((b) => b.book_id === updated.book_id ? updated : b))
      setEditBookTarget(null)
    } catch (err) { console.error(err) }
  }, [editBookTarget, editTitleDraft, editAuthorDraft])
  const togglePin = useCallback(async (b: BookRecord) => {
    try {
      const updated = await updateBook(b.book_id, { pinned: !b.pinned })
      setBooks((prev) => prev.map((x) => x.book_id === updated.book_id ? updated : x))
    } catch (err) { setError((err as Error).message) }
  }, [])

  const toggleCategory = useCallback(async (b: BookRecord, cat: string) => {
    const has = (b.tags || []).includes(cat)
    const nextTags = has ? (b.tags || []).filter((t) => t !== cat) : [...(b.tags || []), cat]
    try {
      const updated = await updateBook(b.book_id, { tags: nextTags })
      setBooks((prev) => prev.map((x) => x.book_id === updated.book_id ? updated : x))
      setCategoryPickerFor((prev) => prev && prev.book_id === updated.book_id ? updated : prev)
      onCategoriesShouldRefresh?.()
    } catch (err) { setError((err as Error).message) }
  }, [onCategoriesShouldRefresh])

  const addNewCategoryToBook = useCallback(async (b: BookRecord) => {
    const name = categoryDraft.trim()
    if (!name) return
    await toggleCategory(b, name)
    setCategoryDraft('')
  }, [categoryDraft, toggleCategory])

  useEffect(() => {
    if (!menuOpenId && !categoryPickerFor) return
    const onDown = (e: MouseEvent) => {
      const t = e.target as HTMLElement
      if (t.closest('.reader-card-menu') || t.closest('.reader-card-menu-btn') || t.closest('.reader-cat-picker')) return
      setMenuOpenId(null); setMenuPos(null)
    }
    window.addEventListener('mousedown', onDown)
    return () => window.removeEventListener('mousedown', onDown)
  }, [menuOpenId, categoryPickerFor])

  const visibleBooks = useMemo(() => {
    let list = books
    if (categoryFilter === 'pinned') list = list.filter((b) => b.pinned)
    else if (categoryFilter && categoryFilter !== 'all') list = list.filter((b) => (b.tags || []).includes(categoryFilter))
    const q = shelfSearchQuery.trim().toLowerCase()
    if (q) {
      list = list.filter((b) => {
        if ((b.title || '').toLowerCase().includes(q)) return true
        if ((b.author || '').toLowerCase().includes(q)) return true
        if ((b.tags || []).some((t) => (t || '').toLowerCase().includes(q))) return true
        return false
      })
    }
    return [...list].sort((a, b) => {
      const p = Number(!!b.pinned) - Number(!!a.pinned)
      if (p !== 0) return p
      const at = a.updated_at ? Date.parse(a.updated_at) : 0
      const bt = b.updated_at ? Date.parse(b.updated_at) : 0
      return bt - at
    })
  }, [books, categoryFilter, shelfSearchQuery])

  // ── Shelf ──
  if (mode === 'shelf') {
    return (
      <section className="reader-view" aria-label="Reader">
        <input ref={fileInputRef} type="file" accept=".txt,.epub" hidden onChange={onUpload} />
        <div className="reader-shelf-scroll">
        <header className="reader-page-head">
          <div className="page-title-lockup reader-title-lockup">
            <h1>Reader</h1>
            <p>Read together with Sora · {books.length} {books.length === 1 ? 'book' : 'books'}</p>
          </div>
        </header>
        <div className="reader-toolbar">
          <label className="memory-search reader-search">
            <span className="memory-search-ghost" aria-hidden="true">
              <Search size={15} />
              <span>Search books, authors, tags</span>
            </span>
            <input
              type="search"
              value={shelfSearchQuery}
              onChange={(event) => setShelfSearchQuery(event.target.value)}
              placeholder=" "
              aria-label="Search books"
            />
          </label>
        </div>
        {error && <div className="reader-error">{error}</div>}
        {loading ? <div className="reader-empty">Loading…</div>
          : books.length === 0 ? <div className="reader-empty">Your shelf is empty. Import a TXT or EPUB to start reading with Sora.</div>
          : visibleBooks.length === 0 ? <div className="reader-empty">No books in this category yet.</div>
          : (
            <>
            {(() => {
              const recent = visibleBooks.find((b) => (b.current_chapter || 0) > 0)
              if (!recent) return null
              const cleanTitle = displayTitle(recent.title, recent.author)
              const pct = Math.round((recent.max_progress || 0) * 100)
              const note = (recent.latest_ai_note || '').trim()
              return (
                <button type="button" className="reader-recent-card console-card" onClick={() => void openBook(recent)}>
                  <div className={`reader-recent-cover ${recent.pinned ? 'pinned' : ''}`}>
                    <div className="reader-recent-cover-inner"><span>{cleanTitle}</span></div>
                  </div>
                  <div className="reader-recent-main">
                    <span>{recent.author || 'Unknown author'}</span>
                    <small>{recent.total_chapters} chapters</small>
                    <small>{recent.annotation_count} highlights</small>
                    <small>{pct}%</small>
                  </div>
                  {note && (
                    <div className="console-guide reader-recent-guide">
                      <span>Sora says</span>
                      <p>{note}</p>
                    </div>
                  )}
                </button>
              )
            })()}
            <div className="reader-shelf-grid">
              {visibleBooks.map((b) => {
                const cleanTitle = displayTitle(b.title, b.author)
                const progressPct = Math.round((b.max_progress || 0) * 100)
                return (
                  <div key={b.book_id} className={`reader-book-card ${b.pinned ? 'pinned' : ''}`}>
                    <button className="reader-book-cover" type="button" onClick={() => void openBook(b)} aria-label={`Open ${cleanTitle}`}>
                      <div className="reader-book-cover-inner">
                        <div className="reader-book-title">{cleanTitle}</div>
                        <div className="reader-book-author">{b.author || 'Unknown author'}</div>
                      </div>
                      {b.pinned && <span className="reader-book-pin"><Pin size={11} /></span>}
                    </button>
                    <div className="reader-book-footer">
                      <span className="reader-book-stats">{b.total_chapters} ch · {b.annotation_count} hl · {progressPct}%</span>
                      <button
                        className="reader-card-menu-btn" type="button"
                        aria-label="More"
                        onClick={(e) => {
                          e.stopPropagation()
                          if (menuOpenId === b.book_id) { setMenuOpenId(null); setMenuPos(null); return }
                          const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
                          // menu is 150px wide (set by .app-shell .thread-menu); place under button, right-aligned
                          // 菜单始终附着按钮：右对齐溢出就改左对齐；下方放不下就翻上方 (用 CSS translateY 按实际高度贴)
                          const menuW = 150
                          const menuH = 200
                          const margin = 8
                          const vh = window.innerHeight
                          let left = r.right - menuW    // 默认右对齐按钮
                          if (left < margin) left = r.left   // 左溢出改左对齐 (紧贴按钮左沿)
                          let top = r.bottom + 6         // 默认按钮下方
                          let above = false
                          if (top + menuH > vh - margin) {
                            top = r.top - 6              // above: top 存按钮顶-6，CSS translateY(-100%) 让菜单实际高度自动贴按钮
                            above = true
                          }
                          setMenuPos({ top, left, above })
                          setMenuOpenId(b.book_id)
                        }}
                      >
                        <MoreHorizontal size={15} />
                      </button>
                    </div>
                  </div>
                )
              })}
            </div>
            </>
          )}
        </div>
        <button
          className="moment-compose-fab reader-fab"
          type="button"
          disabled={uploading}
          onClick={() => fileInputRef.current?.click()}
          title={uploading ? 'Importing…' : 'Import book'}
          aria-label={uploading ? 'Importing…' : 'Import book'}
        >
          {uploading ? <span className="reader-fab-dot" /> : <Upload size={18} />}
        </button>
        {menuOpenId && menuPos && (() => {
          const b = books.find((x) => x.book_id === menuOpenId)
          if (!b) return null
          return (
            <div
              className="thread-menu reader-card-menu"
              onMouseDown={(e) => e.stopPropagation()}
              style={{ ['--thread-menu-top' as string]: `${menuPos.top}px`, ['--thread-menu-left' as string]: `${menuPos.left}px`, transform: menuPos.above ? 'translateY(-100%)' : undefined }}
            >
              <button type="button" onClick={() => { setMenuOpenId(null); setMenuPos(null); void togglePin(b) }}>
                <Pin size={13} /> {b.pinned ? 'Unpin' : 'Pin'}
              </button>
              <button type="button" onClick={() => { setMenuOpenId(null); setMenuPos(null); setCategoryPickerFor(b) }}>
                <FolderPlus size={13} /> Move to category
              </button>
              <button type="button" onClick={() => { setMenuOpenId(null); setMenuPos(null); setEditTitleDraft(b.title || ''); setEditAuthorDraft(b.author || ''); setEditBookTarget(b) }}>
                <Pencil size={13} /> Edit title & author
              </button>
              <button type="button" className="danger" onClick={() => { setMenuOpenId(null); setMenuPos(null); setDeleteConfirmBook(b) }}>
                <Trash2 size={13} /> Delete
              </button>
            </div>
          )
        })()}
        {editBookTarget && (
          <div className="modal-layer">
            <div className="modal-backdrop" onMouseDown={() => setEditBookTarget(null)} />
            <div className="modal-card compact reader-book-edit" onMouseDown={(e) => e.stopPropagation()}>
              <div className="reader-book-edit-head">
                <span>Edit book</span>
                <button className="reader-icon-btn" type="button" onClick={() => setEditBookTarget(null)} aria-label="Close"><X size={15} /></button>
              </div>
              <div className="reader-book-edit-body">
                <div className="reader-book-edit-field">
                  <label>Title</label>
                  <input autoFocus value={editTitleDraft} onChange={(e) => setEditTitleDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void saveEditBook(); else if (e.key === 'Escape') setEditBookTarget(null) }} />
                </div>
                <div className="reader-book-edit-field">
                  <label>Author</label>
                  <input value={editAuthorDraft} onChange={(e) => setEditAuthorDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void saveEditBook(); else if (e.key === 'Escape') setEditBookTarget(null) }} />
                </div>
              </div>
              <div className="reader-book-edit-actions">
                <button type="button" onClick={() => setEditBookTarget(null)}>Cancel</button>
                <button type="button" className="primary-button" disabled={!editTitleDraft.trim()} onClick={() => void saveEditBook()}>Save</button>
              </div>
            </div>
          </div>
        )}
        {deleteConfirmBook && (
          <div className="moment-modal-backdrop" onMouseDown={() => setDeleteConfirmBook(null)}>
            <div className="moment-delete-modal" onMouseDown={(e) => e.stopPropagation()}>
              <strong>Delete "{displayTitle(deleteConfirmBook.title, deleteConfirmBook.author)}"?</strong>
              <span>All highlights and conversations attached to this book will be removed.</span>
              <div>
                <button type="button" onClick={() => setDeleteConfirmBook(null)}>Cancel</button>
                <button type="button" className="danger" onClick={() => void onDeleteBook(deleteConfirmBook.book_id)}>Delete</button>
              </div>
            </div>
          </div>
        )}
        {categoryPickerFor && (
          <div className="modal-layer">
            <div className="modal-backdrop" onMouseDown={() => setCategoryPickerFor(null)} />
            <div className="modal-card compact reader-cat-picker" onMouseDown={(e) => e.stopPropagation()}>
              <div className="reader-cat-picker-head">
                <span>Move "{displayTitle(categoryPickerFor.title, categoryPickerFor.author)}" to…</span>
                <button className="reader-icon-btn" type="button" onClick={() => setCategoryPickerFor(null)}><X size={15} /></button>
              </div>
              <CategoryChecklist
                book={categoryPickerFor}
                allBooks={books}
                onToggle={(cat) => void toggleCategory(categoryPickerFor, cat)}
              />
              <div className="reader-cat-picker-new">
                <input
                  placeholder="New category…"
                  value={categoryDraft}
                  onChange={(e) => setCategoryDraft(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && categoryPickerFor) void addNewCategoryToBook(categoryPickerFor) }}
                />
                <button type="button" disabled={!categoryDraft.trim()} onClick={() => categoryPickerFor && void addNewCategoryToBook(categoryPickerFor)}>
                  <Plus size={13} /> Add
                </button>
              </div>
            </div>
          </div>
        )}
      </section>
    )
  }

  // ── Reading ──
  const content = chapter?.content ?? ''
  const paragraphs = chapter ? buildParagraphs(content) : []
  const anchored = annotations.filter((a) => a.start_offset != null && a.end_offset != null)

  const renderPageAt = (idx: number, keySuffix = '') => {
    const span = pages[idx]
    if (!span) return <div className="reader-page reader-page-empty" key={`empty${keySuffix}`} />
    const pp: Para[] = []
    for (const p of paragraphs) {
      const inPage = p.start < span.end && p.end > span.start
      const emptyInPage = p.start === p.end && p.start >= span.start && p.start <= span.end
      if (!inPage && !emptyInPage) continue
      const s = Math.max(p.start, span.start)
      const e = Math.min(p.end, span.end)
      pp.push({ text: content.slice(s, e), start: s, end: e })
    }
    return (
      <div
        className="reader-page"
        ref={idx === page ? contentRef : undefined}
        onMouseUp={idx === page ? onMouseUp : undefined}
        key={`${chapter?.index ?? 0}-${idx}${keySuffix}`}
        data-dir={flipDir}
      >
        {pp.map((para, i) => {
          if (chapter?.title && para.text.trim() === chapter.title.trim()) {
            return <h2 key={i} data-start={para.start} className="reader-chapter-title">{para.text}</h2>
          }
          return (
            <p key={i} data-start={para.start} className={para.text.trim() ? undefined : 'reader-blank'}>
              {renderParagraph(para, anchored, (ann) => openBubbleFor(ann), book?.footnotes, handleFnClick)}
            </p>
          )
        })}
      </div>
    )
  }

  const readerSidebar = sidebarSlot ? createPortal((
    <div className="reader-reading-sidebar">
      <button className="reader-reading-sidebar-back" type="button" onClick={closeBook} aria-label="Back to bookshelf">
        <span>Bookshelf</span>
      </button>
      <div className="reader-reading-sidebar-section">
        <button className="reader-reading-sidebar-head" type="button" onClick={() => setTocOpenSidebar((v) => !v)}>
          <span>Contents</span>
          <span className="reader-reading-sidebar-count">{chapters.length}</span>
          {tocOpenSidebar ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
        </button>
        {tocOpenSidebar && (
          <div className="reader-reading-sidebar-list">
            {chapters.map((c) => (
              <button
                key={c.index} type="button"
                className={chapter?.index === c.index ? 'active' : ''}
                onClick={() => { if (book) void loadChapter(book.book_id, c.index) }}
              >
                {c.title || `Chapter ${c.index + 1}`}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="reader-reading-sidebar-section">
        <button className="reader-reading-sidebar-head" type="button" onClick={() => setHlListOpen((v) => !v)}>
          <span>Highlights</span>
          <span className="reader-reading-sidebar-count">{anchored.length}</span>
          {hlListOpen ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
        </button>
        {hlListOpen && (
          <div className="reader-reading-sidebar-list">
            {anchored.length === 0 ? (
              <span className="reader-reading-sidebar-empty">No highlights yet</span>
            ) : (
              anchored
                .slice()
                .sort((a, b) => a.chapter_index - b.chapter_index || (a.start_offset ?? 0) - (b.start_offset ?? 0))
                .map((a) => {
                  const chTitle = chapters.find((c) => c.index === a.chapter_index)?.title || `Chapter ${a.chapter_index + 1}`
                  return (
                    <button
                      key={a.annotation_id} type="button"
                      className="reader-reading-hl-item"
                      onClick={() => {
                        if (!book) return
                        if (a.chapter_index !== chapter?.index) {
                          void loadChapter(book.book_id, a.chapter_index).then(() => openBubbleFor(a))
                        } else {
                          openBubbleFor(a)
                        }
                      }}
                    >
                      <span className="reader-reading-hl-ch">{chTitle}</span>
                      <span className="reader-reading-hl-text">「{a.anchor_text}」</span>
                    </button>
                  )
                })
            )}
          </div>
        )}
      </div>
    </div>
  ), sidebarSlot) : null

  return (
    <section className={`reader-view reader-reading ${twoCol ? 'two-col' : ''}`} aria-label="Reader">
      {readerSidebar}
      <header className="reader-topbar-slim">
        <span className="reader-topbar-slim-title">
          {book ? displayTitle(book.title, book.author) : ''} · {chapter?.title || `Chapter ${(chapter?.index ?? 0) + 1}`}
        </span>
        <button className="reader-icon-btn" type="button" onClick={closeBook} title="Back to shelf" aria-label="Back to shelf">
          <ArrowRight size={18} />
        </button>
      </header>

      {error && <div className="reader-error">{error}</div>}

      <div className="reader-stage" ref={stageRef} onTouchStart={onStageTouchStart} onTouchEnd={onStageTouchEnd} onClick={onStageClick}>
        <div className="reader-page-viewport" ref={viewportRef}>
          {renderPageAt(page)}
          {twoCol && renderPageAt(page + 1, 'r')}
          <div className="reader-measure" ref={measureRef} aria-hidden="true">
            {paragraphs.map((para, i) => (
              <p key={i} data-start={para.start} className={para.text.trim() ? undefined : 'reader-blank'}>
                {para.text || ' '}
              </p>
            ))}
          </div>
        </div>

        {pendingSel && (
          <div className="reader-hl-btns"
            style={{ left: pendingSel.left, top: pendingSel.top, transform: pendingSel.below ? 'translate(-50%, 0)' : 'translate(-50%, -100%)' }}
            onMouseDown={(e) => e.preventDefault()}
          >
            <button className="reader-hl-btn copy" type="button"
              onClick={() => { void navigator.clipboard.writeText(pendingSel.text); setPendingSel(null) }}
            >
              <Copy size={14} /> Copy
            </button>
            <button className="reader-hl-btn" type="button"
              onClick={() => void createHighlight()}
            >
              <Highlighter size={14} /> Highlight
            </button>
          </div>
        )}
      </div>

      <div className="reader-page-indicator-floating" aria-hidden="true">
        {twoCol && page + 1 < pageCount
          ? <>{page + 1}–{Math.min(page + 2, pageCount)} / {pageCount}</>
          : <>{page + 1} / {pageCount}</>}
      </div>
      <footer className="reader-bottombar">
        <button className="reader-icon-btn" type="button" onClick={flipPrev} aria-label="Previous page"><ChevronLeft size={16} /></button>
        <span className="reader-page-indicator">
          {twoCol && page + 1 < pageCount
            ? <>{page + 1}–{Math.min(page + 2, pageCount)} / {pageCount}</>
            : <>{page + 1} / {pageCount}</>}
        </span>
        <button className="reader-icon-btn" type="button" onClick={flipNext} aria-label="Next page"><ChevronRight size={16} /></button>
      </footer>

      {activeAnn && (() => {
        // Prepend the annotation's own note as the first chat message: whoever created the
        // highlight (user or AI) authored this opener. Renders with the same bubble/no-bubble
        // style as everything else so the thread reads as one continuous conversation.
        const noteMsg: AnnotationCommentRecord | null = activeAnn.note ? {
          comment_id: `note-${activeAnn.annotation_id}`,
          annotation_id: activeAnn.annotation_id,
          role: activeAnn.source === 'user' ? 'user' : 'assistant',
          author: activeAnn.source === 'user' ? null : 'Sora',
          content: activeAnn.note,
          created_at: activeAnn.created_at ?? null,
        } : null
        const allMessages = noteMsg ? [noteMsg, ...thread] : thread
        return (
          <div className="modal-layer reader-modal-layer" onMouseDown={() => setActiveAnn(null)}>
            <div className="modal-backdrop" />
            <div className="modal-card reader-bubble-modal" onMouseDown={(e) => e.stopPropagation()}>
              <div className="reader-bubble-modal-head">
                <span>Highlight</span>
                <button className="reader-icon-btn" type="button" onClick={() => setActiveAnn(null)} aria-label="Close"><X size={16} /></button>
              </div>
              <div className="reader-bubble-quote">
                <div className="reader-bubble-quote-anchor">「{activeAnn.anchor_text}」</div>
              </div>
              <div className="reader-bubble-thread">
                {allMessages.map((c) => (
                  <div key={c.comment_id} className={c.role === 'user' ? 'chat-message chat-message-user' : 'chat-message chat-message-assistant'}>
                    {c.role === 'user'
                      ? <div className="chat-user-bubble">{c.content}</div>
                      : <div className="prose-sora">{c.content}</div>}
                  </div>
                ))}
                {sending && (
                  <div className="chat-message chat-message-assistant">
                    <div className="typing-indicator"><span /><span /><span /></div>
                  </div>
                )}
              </div>
              <div className="reader-bubble-input">
                <button className="reader-icon-btn reader-bubble-del-icon" type="button" onClick={() => setDeleteAnnConfirm(true)} aria-label="Delete highlight" title="Delete highlight">
                  <Trash2 size={15} />
                </button>
                <input className="settings-input" value={draft} placeholder="Chat with Sora about this…" disabled={sending}
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') void sendComment() }} />
                <button className="primary-button" type="button" disabled={sending || !draft.trim()} onClick={() => void sendComment()}><Send size={14} /></button>
              </div>
            </div>
          </div>
        )
      })()}

      {openFn && book?.footnotes && book.footnotes[openFn.num] && (() => {
        // 位置边缘检测：popover 宽 240，半宽 120，左右各留 8px 保险；超边缘往中心 clamp
        const halfW = 120
        const margin = 8
        const vw = typeof window !== 'undefined' ? window.innerWidth : 375
        const clampedX = Math.max(halfW + margin, Math.min(openFn.x, vw - halfW - margin))
        return (
          <div
            className="reader-fn-popover"
            style={{ left: `${clampedX}px`, top: `${openFn.y - 12}px`, transform: 'translate(-50%, -100%)' }}
            onMouseDown={(e) => e.stopPropagation()}
            onTouchStart={(e) => e.stopPropagation()}
          >
            <div className="reader-fn-popover-body">{book.footnotes[openFn.num].text}</div>
          </div>
        )
      })()}
      {deleteAnnConfirm && (
        <div className="moment-modal-backdrop reader-ann-delete-backdrop" onMouseDown={() => setDeleteAnnConfirm(false)}>
          <div className="moment-delete-modal" onMouseDown={(e) => e.stopPropagation()}>
            <strong>Delete this highlight?</strong>
            <span>The conversation attached to it will be removed too.</span>
            <div>
              <button type="button" onClick={() => setDeleteAnnConfirm(false)}>Cancel</button>
              <button type="button" className="danger" onClick={() => void removeActiveAnnotation()}>Delete</button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}

function CategoryChecklist({
  book, allBooks, onToggle,
}: { book: BookRecord; allBooks: BookRecord[]; onToggle: (cat: string) => void }) {
  // v3-cat-inline-fetch: pull fresh server categories every time this dialog opens
  const [serverNames, setServerNames] = useState<string[]>([])
  useEffect(() => { void (async () => {
    try { const cats = await listBookCategories(); setServerNames(cats.map((c) => c.name)) }
    catch { /* ignore */ }
  })() }, [])
  const known = useMemo(() => {
    const s = new Set<string>()
    for (const b of allBooks) for (const t of (b.tags || [])) if (t) s.add(t)
    for (const t of (book.tags || [])) if (t) s.add(t)
    for (const n of serverNames) if (n) s.add(n)
    return Array.from(s).sort()
  }, [allBooks, book, serverNames])
  if (known.length === 0) {
    return <div className="reader-cat-picker-empty">No categories yet. Add one below.</div>
  }
  return (
    <div className="reader-cat-picker-list">
      {known.map((cat) => {
        const on = (book.tags || []).includes(cat)
        return (
          <button key={cat} type="button" className={on ? 'on' : ''} onClick={() => onToggle(cat)}>
            <span className="reader-cat-picker-mark">{on && <Check size={13} />}</span>
            <span>{cat}</span>
          </button>
        )
      })}
    </div>
  )
}

type FootnotesMap = Record<string, { visible: string; text: string }>

// Marker: 【FN:N】 → sup 元素。若段落无 footnote 且无 marker，返回原文本节省 render 开销。
function splitByFootnotes(text: string, footnotes: FootnotesMap | undefined, onFnClick: (num: string, ev: React.MouseEvent) => void, keyPrefix: string): React.ReactNode[] {
  if (!text) return []
  if (!footnotes || Object.keys(footnotes).length === 0 || !text.includes('【FN:')) return [text]
  const parts: React.ReactNode[] = []
  const re = /【FN:(\d+)】/g
  let last = 0
  let m: RegExpExecArray | null
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push(text.slice(last, m.index))
    const num = m[1]
    const fn = footnotes[num]
    parts.push(
      '\u2060',   // WORD JOINER 前 —— 阻止在 sup 前强制换行
      <sup
        key={`${keyPrefix}-fn-${m.index}`}
        className="reader-footnote-sup"
        onClick={(ev) => onFnClick(num, ev)}
        onTouchStart={(ev) => ev.stopPropagation()}
        onTouchEnd={(ev) => ev.stopPropagation()}
      >
        {fn?.visible ?? `[${num}]`}
      </sup>,
      '\u2060',   // WORD JOINER 后
    )
    last = m.index + m[0].length
  }
  if (last < text.length) parts.push(text.slice(last))
  return parts
}

function renderParagraph(para: Para, anns: AnnotationRecord[], onMark: (ann: AnnotationRecord, e: React.MouseEvent) => void, footnotes: FootnotesMap | undefined, onFnClick: (num: string, ev: React.MouseEvent) => void) {
  const overlaps = anns
    .filter((a) => (a.end_offset as number) > para.start && (a.start_offset as number) < para.end)
    .sort((a, b) => (a.start_offset as number) - (b.start_offset as number))
  if (!para.text) return ' '
  if (overlaps.length === 0) return splitByFootnotes(para.text, footnotes, onFnClick, `p${para.start}`)
  const nodes: React.ReactNode[] = []
  let cur = para.start
  overlaps.forEach((a, idx) => {
    const s = Math.max(a.start_offset as number, para.start)
    const e = Math.min(a.end_offset as number, para.end)
    if (s < cur) return
    if (s > cur) nodes.push(...splitByFootnotes(para.text.slice(cur - para.start, s - para.start), footnotes, onFnClick, `p${para.start}-pre${idx}`))
    nodes.push(
      <mark
        key={`${a.annotation_id}-${idx}`}
        className="reader-hl"
        onTouchStart={(ev) => ev.stopPropagation()}
        onTouchEnd={(ev) => ev.stopPropagation()}
        onClick={(ev) => {
          ev.stopPropagation()
          onMark(a, ev)
        }}
      >
        {splitByFootnotes(para.text.slice(s - para.start, e - para.start), footnotes, onFnClick, `p${para.start}-hl${idx}`)}
      </mark>,
    )
    cur = e
  })
  if (cur < para.end) nodes.push(...splitByFootnotes(para.text.slice(cur - para.start), footnotes, onFnClick, `p${para.start}-tail`))
  return nodes
}
