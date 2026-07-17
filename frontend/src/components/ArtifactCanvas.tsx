import { memo, useEffect, useMemo, useRef, useState, type MouseEvent, type ChangeEvent, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { X, Download, Copy, Check, Eye, Pencil, Save, FolderPlus, ChevronLeft } from 'lucide-react'
import { downloadGeneratedFile, saveDownloadedFile, saveArtifactVersion, syncArtifactToProject, type ArtifactRecord } from '../api'
import { enhanceRenderedMessageHtml } from '../messageHtml'

interface ArtifactCanvasProps {
  artifactId?: string | null
  filename: string
  downloadUrl?: string | null
  inProject?: boolean
  onClose: () => void
  onVersionSaved?: (rec: ArtifactRecord) => void
  onBackToList?: () => void
}

function extOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i + 1).toLowerCase() : ''
}

// iframe 单层滚动（2026-07-05 阶段3-2 已修复；4a 保持不变）
const IFRAME_HEIGHT_REPORTER = `<script>(function(){function r(){try{var d=document.documentElement,b=document.body;var h=Math.max(d?d.scrollHeight:0,b?b.scrollHeight:0,d?d.offsetHeight:0,b?b.offsetHeight:0);parent.postMessage({t:'sora-artifact-h',h:h},'*')}catch(e){}}try{var ro=new ResizeObserver(r);if(document.documentElement)ro.observe(document.documentElement);if(document.body)ro.observe(document.body)}catch(e){}window.addEventListener('load',r);setTimeout(r,60);setTimeout(r,300);setTimeout(r,1200)})();</script>`

function injectHeightReporter(html: string): string {
  if (!html) return html
  if (/<\/body>/i.test(html)) return html.replace(/<\/body>/i, IFRAME_HEIGHT_REPORTER + '</body>')
  return html + IFRAME_HEIGHT_REPORTER
}

// HTML 预览走隔离子域沙箱：iframe 指向 sandbox 子域的中转页，主站把 HTML 用
// postMessage 送进去渲染。这样 iframe 可开 allow-same-origin（脚本/pushState/
// localStorage 全能用、点击跳转不再白屏），但「同源」是这个空子域，碰不到主站登录态。
const ARTIFACT_SANDBOX_ORIGIN = (import.meta.env.VITE_ARTIFACT_SANDBOX_ORIGIN as string | undefined) || ''
const ARTIFACT_RENDERER_URL = ARTIFACT_SANDBOX_ORIGIN + '/renderer.html'

async function saveArtifact(downloadUrl: string, filename: string) {
  try {
    await saveDownloadedFile(downloadUrl, filename)
  } catch {
    alert('Download failed, please try again')
  }
}

async function handleProseClick(e: MouseEvent<HTMLDivElement>) {
  const btn = (e.target as HTMLElement).closest('[data-code-copy]') as HTMLElement | null
  if (!btn) return
  const code = btn.closest('.prose-code-block')?.querySelector('code')?.textContent || ''
  if (code) {
    try { await navigator.clipboard.writeText(code) } catch { /* clipboard unavailable */ }
  }
}

const IFRAME_MIN_HEIGHT = 400

const ArtifactCanvas = memo(function ArtifactCanvas({ artifactId, filename, downloadUrl, inProject, onClose, onVersionSaved, onBackToList }: ArtifactCanvasProps) {
  const [state, setState] = useState<{ loading: boolean; text: string; error: boolean }>({ loading: true, text: '', error: false })
  const [viewMode, setViewMode] = useState<'preview' | 'edit'>('preview')
  const [copied, setCopied] = useState(false)
  const [iframeHeight, setIframeHeight] = useState<number>(IFRAME_MIN_HEIGHT)
  const [iframeKey, setIframeKey] = useState(0)
  const [editingText, setEditingText] = useState<string>('')
  const [saving, setSaving] = useState(false)
  const [syncFlash, setSyncFlash] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const iframeRef = useRef<HTMLIFrameElement | null>(null)
  const ext = extOf(filename)
  const hasPreview = ext === 'html' || ext === 'htm' || ext === 'md' || ext === 'markdown'
  const isHtml = ext === 'html' || ext === 'htm'
  const canEdit = Boolean(artifactId)
  const dirty = viewMode === 'edit' && editingText !== state.text

  useEffect(() => {
    let cancelled = false
    setState({ loading: true, text: '', error: false })
    setViewMode('preview')
    setIframeHeight(IFRAME_MIN_HEIGHT)
    setEditingText('')
    if (!downloadUrl) {
      setState({ loading: false, text: '', error: true })
      return
    }
    downloadGeneratedFile(downloadUrl)
      .then((blob) => blob.text())
      .then((text) => { if (!cancelled) setState({ loading: false, text, error: false }) })
      .catch(() => { if (!cancelled) setState({ loading: false, text: '', error: true }) })
    return () => { cancelled = true }
  }, [downloadUrl])

  useEffect(() => {
    // 切到 edit 时同步 editingText 为最新已保存内容；切走 edit 时不动（下次进 edit 会 reset）
    if (viewMode === 'edit') setEditingText(state.text)
  }, [viewMode, state.text])

  // 要送进沙箱渲染的 HTML（已注入高度上报脚本）
  const iframeHtml = useMemo(() => (isHtml && viewMode === 'preview' ? injectHeightReporter(state.text) : ''), [isHtml, viewMode, state.text])
  const iframeHtmlRef = useRef('')
  useEffect(() => { iframeHtmlRef.current = iframeHtml }, [iframeHtml])
  // 内容变化时重挂 iframe（沙箱中转页 document.write 后监听器已失效，只能整页重载重发）
  useEffect(() => { setIframeHeight(IFRAME_MIN_HEIGHT); setIframeKey((k) => k + 1) }, [iframeHtml])

  useEffect(() => {
    function onMessage(e: MessageEvent) {
      if (e.source !== iframeRef.current?.contentWindow) return
      const data = e.data as { t?: string; h?: number } | null
      if (!data) return
      if (data.t === 'sora-ready') {
        // 沙箱中转页就绪 → 把当前 HTML 发过去渲染
        iframeRef.current?.contentWindow?.postMessage({ t: 'sora-render', html: iframeHtmlRef.current }, ARTIFACT_SANDBOX_ORIGIN)
        return
      }
      if (data.t === 'sora-artifact-h') {
        const h = Number(data.h)
        if (Number.isFinite(h) && h > 0) setIframeHeight(Math.max(IFRAME_MIN_HEIGHT, Math.ceil(h)))
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [])

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(state.text)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      /* clipboard unavailable */
    }
  }

  const handleEditorKeyDown = (e: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== 'Tab') return
    e.preventDefault()
    const el = e.currentTarget
    const start = el.selectionStart
    const end = el.selectionEnd
    const next = editingText.slice(0, start) + '  ' + editingText.slice(end)
    setEditingText(next)
    requestAnimationFrame(() => {
      el.selectionStart = el.selectionEnd = start + 2
    })
  }

  const handleSave = async () => {
    if (!artifactId || !dirty || saving) return
    setSaving(true)
    try {
      const rec = await saveArtifactVersion(artifactId, editingText)
      setState({ loading: false, text: editingText, error: false })
      onVersionSaved?.(rec)
    } catch {
      alert('Save failed, please try again')
    } finally {
      setSaving(false)
    }
  }

  const handleSyncToProject = async () => {
    if (!artifactId || syncing) return
    setSyncing(true)
    try {
      await syncArtifactToProject(artifactId)
      setSyncFlash(true)
      setTimeout(() => setSyncFlash(false), 1500)
    } catch {
      alert('Sync to project failed, please try again')
    } finally {
      setSyncing(false)
    }
  }

  const renderBody = () => {
    if (state.loading) return <div className="artifact-canvas-status">Loading...</div>
    if (state.error) return <div className="artifact-canvas-status">Failed to load file.</div>
    if (viewMode === 'edit') {
      return (
        <textarea
          className="artifact-canvas-editor"
          value={editingText}
          onChange={(e: ChangeEvent<HTMLTextAreaElement>) => setEditingText(e.target.value)}
          onKeyDown={handleEditorKeyDown}
          spellCheck={false}
          autoCorrect="off"
          autoCapitalize="off"
        />
      )
    }
    if (isHtml) {
      return (
        <iframe
          key={iframeKey}
          ref={iframeRef}
          className="artifact-canvas-frame"
          title={filename}
          sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-forms allow-modals"
          src={ARTIFACT_RENDERER_URL}
          style={{ height: `${iframeHeight}px` }}
        />
      )
    }
    if (ext === 'md' || ext === 'markdown') {
      const rendered = DOMPurify.sanitize(enhanceRenderedMessageHtml(marked.parse(state.text || '') as string))
      return (
        <div className="chat-message-assistant artifact-canvas-prose">
          <div className="prose-sora" onClick={handleProseClick} dangerouslySetInnerHTML={{ __html: rendered }} />
        </div>
      )
    }
    return <pre className="artifact-canvas-code"><code>{state.text}</code></pre>
  }

  return (
    <div className="artifact-canvas">
      <div className="artifact-canvas-head">
        {onBackToList && (
          <button
            type="button"
            className="artifact-canvas-back"
            onClick={onBackToList}
            aria-label="Back to list"
          ><ChevronLeft size={16} /></button>
        )}
        <span className="artifact-canvas-title">
          {dirty && <span className="artifact-canvas-dirty-dot" aria-label="Unsaved changes">●</span>}
          {filename}
        </span>
        {hasPreview && (
          <div className="artifact-canvas-tabs">
            <button type="button" className={viewMode === 'preview' ? 'active' : ''} onClick={() => setViewMode('preview')} aria-label="Preview"><Eye size={15} /></button>
            {canEdit && (
              <button type="button" className={viewMode === 'edit' ? 'active' : ''} onClick={() => setViewMode('edit')} aria-label="Edit"><Pencil size={14} /></button>
            )}
          </div>
        )}
        {!hasPreview && canEdit && (
          <div className="artifact-canvas-tabs">
            <button type="button" className={viewMode === 'preview' ? 'active' : ''} onClick={() => setViewMode('preview')} aria-label="View"><Eye size={15} /></button>
            <button type="button" className={viewMode === 'edit' ? 'active' : ''} onClick={() => setViewMode('edit')} aria-label="Edit"><Pencil size={14} /></button>
          </div>
        )}
        <div className="artifact-canvas-actions">
          {viewMode === 'edit' && canEdit && (
            <button
              type="button"
              className={`artifact-canvas-save${dirty ? ' dirty' : ''}`}
              onClick={handleSave}
              disabled={!dirty || saving}
              aria-label="Save version"
            ><Save size={15} /></button>
          )}
          {inProject && canEdit && (
            <button
              type="button"
              className={`artifact-canvas-sync${syncFlash ? ' synced' : ''}`}
              onClick={handleSyncToProject}
              disabled={syncing}
              aria-label="Sync to project files"
            >{syncFlash ? <Check size={16} /> : <FolderPlus size={16} />}</button>
          )}
          <button type="button" className={copied ? 'copied' : ''} onClick={handleCopy} aria-label="Copy content">{copied ? <Check size={16} /> : <Copy size={16} />}</button>
          {downloadUrl && (
            <button type="button" onClick={() => saveArtifact(downloadUrl, filename)} aria-label="Download"><Download size={16} /></button>
          )}
          <button type="button" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
      </div>
      <div className="artifact-canvas-body">
        {renderBody()}
      </div>
    </div>
  )
})

export default ArtifactCanvas
