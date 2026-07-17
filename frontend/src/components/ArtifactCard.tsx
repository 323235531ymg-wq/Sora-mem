import { memo, type ComponentType } from 'react'
import { Download, FileText, Globe, Code, Code2, Braces, Palette, File as FileIcon } from 'lucide-react'
import { saveDownloadedFile } from '../api'

interface ArtifactCardProps {
  artifactId?: string | null
  filename: string
  extension?: string
  version?: number
  wordCount?: number
  lineCount?: number
  downloadUrl?: string | null
  updatedAt?: string | null
  onOpen?: () => void
}

const CODE_EXTS = new Set([
  'py', 'js', 'ts', 'jsx', 'tsx', 'rb', 'go', 'rs', 'java',
  'c', 'cpp', 'cc', 'h', 'hpp', 'cs', 'kt', 'swift', 'php',
  'sh', 'bash', 'zsh', 'sql', 'lua', 'r', 'scala', 'dart',
])

function pickIcon(ext: string): ComponentType<{ size?: number; className?: string }> {
  const e = (ext || '').toLowerCase()
  if (e === 'html' || e === 'htm') return Globe
  if (e === 'md' || e === 'markdown') return FileText
  if (e === 'py') return Code
  if (e === 'js' || e === 'ts' || e === 'jsx' || e === 'tsx') return Code2
  if (e === 'json' || e === 'yaml' || e === 'yml' || e === 'toml') return Braces
  if (e === 'css' || e === 'scss' || e === 'less') return Palette
  if (CODE_EXTS.has(e)) return Code
  if (e === 'txt' || e === '') return FileText
  return FileIcon
}

function typeLabel(ext: string): string {
  if (!ext) return 'TXT'
  const e = ext.toUpperCase()
  if (e === 'MARKDOWN') return 'MD'
  return e
}

function isCodeLike(ext: string): boolean {
  const e = (ext || '').toLowerCase()
  return CODE_EXTS.has(e)
}

// 与会话栏 formatConversationTimestamp 同款：当日显示 HH:MM、同年 MM-DD HH:MM、跨年 YYYY-MM-DD HH:MM（24 小时制）
function formatArtifactTime(iso?: string | null): string {
  if (!iso) return ''
  const t = Date.parse(iso)
  if (!Number.isFinite(t) || t <= 0) return ''
  const date = new Date(t)
  const now = new Date()
  const sameYear = date.getFullYear() === now.getFullYear()
  const sameDay = sameYear && date.getMonth() === now.getMonth() && date.getDate() === now.getDate()
  const timeText = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false }).format(date)
  if (sameDay) return timeText
  const md = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit' }).format(date).replace(/\//g, '-')
  if (sameYear) return `${md} ${timeText}`
  const ymd = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(date).replace(/\//g, '-')
  return `${ymd} ${timeText}`
}

function formatCount(n?: number): string {
  const v = Math.max(0, Math.floor(n ?? 0))
  if (v < 1000) return String(v)
  if (v < 10000) return `${(v / 1000).toFixed(1)}k`
  return `${Math.round(v / 1000)}k`
}

async function downloadArtifact(downloadUrl: string, filename: string) {
  try {
    await saveDownloadedFile(downloadUrl, filename)
  } catch {
    alert('Download failed, please try again')
  }
}

const ArtifactCard = memo(function ArtifactCard({
  filename,
  extension = '',
  version = 1,
  wordCount,
  lineCount,
  downloadUrl,
  updatedAt,
  onOpen,
}: ArtifactCardProps) {
  const Icon = pickIcon(extension)
  const showVersionBadge = (version ?? 1) > 1
  const showLines = isCodeLike(extension)
  const meta = showLines
    ? `${formatCount(lineCount)} lines`
    : `${formatCount(wordCount)} words`
  const timeText = formatArtifactTime(updatedAt)

  return (
    <div
      className="artifact-card"
      role="button"
      tabIndex={0}
      onClick={() => onOpen?.()}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen?.() } }}
    >
      <div className="artifact-card-icon-box">
        <Icon size={22} className="artifact-card-icon" />
      </div>
      <div className="artifact-card-body">
        <div className="artifact-card-name-row">
          <span className="artifact-card-name" title={filename}>{filename}</span>
          <span className="artifact-card-type-badge">{typeLabel(extension)}</span>
          {showVersionBadge && (
            <span className="artifact-card-version-badge">v{version}</span>
          )}
        </div>
        <div className="artifact-card-meta-row">
          <span className="artifact-card-meta">{meta}</span>
          {timeText && <span className="artifact-card-meta-sep">·</span>}
          {timeText && <span className="artifact-card-meta">{timeText}</span>}
        </div>
      </div>
      {downloadUrl && (
        <button
          type="button"
          className="artifact-card-action"
          onClick={(e) => { e.stopPropagation(); downloadArtifact(downloadUrl, filename) }}
          aria-label="Download file"
        >
          <Download size={15} />
        </button>
      )}
    </div>
  )
})

export default ArtifactCard
