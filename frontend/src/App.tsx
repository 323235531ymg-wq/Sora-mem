import { memo, useEffect, useMemo, useRef, useState, useLayoutEffect, useCallback } from 'react'
import morphdom from 'morphdom'
import { createPortal } from 'react-dom'
import {
  Archive,
  BookOpen,
  Brain,
  CalendarDays,
  ChevronDown,
  ChevronRight,
  Check,
  Code2,
  Copy,
  RotateCcw,
  Cpu,
  Database,
  FileText,
  FileUp,
  FolderKanban,
  Feather,
  Palette,
  Paperclip,
  ImagePlus,
  Pin,
  Plus,
  Search,
  Send,
  Square,
  SquarePen,
  MoreHorizontal,
  Settings,
  User,
  X,
  Zap,
  Lock,
  Lightbulb,
  MessageCircle,
  MessageSquare,
  Sparkles,
  Gauge,
  Unlock,
  Trash2,
  FileSearch,
  Timer,
  PanelRightClose,
  PanelRightOpen,
} from 'lucide-react'
import { bindDraftAttachments, consolidateMemoryRecords, createConversation, createMemoryRecord, createProject, deleteConversationRecord, deleteDraftAttachment, deleteMemoryRecord, deleteProjectFileRecord, deleteProjectRecord, getAllConversations, getApiConfig, getSyncVersions, getWebSocketTicket, getDiaryEntries, startDiaryGenerationTask, getDiaryGenerationTask, deleteDiaryRecord, getDraftAttachments, getMemories, getAppSettings, getDataSummary, getConversationAttachments, getConversationMessages, getConversationMessageSegment, getProjectFiles, getProjects, cancelConversationStream, saveDownloadedFile, editUserMessageStream, exportAllData, regenerateAssistantStream, resumeChoice, sendChatMessageStream, updateApiConfig, updateAppSetting, uploadBackgroundImage, resolveAssetUrl, updateConversation, updateMemoryRecord, updateProject, uploadDraftAttachment, uploadProjectFile, uploadConversationAttachment, deleteConversationAttachment, getMoments, getMomentRecord, createMomentRecord, updateMomentRecord, deleteMomentRecord, replyToMoment, uploadMomentImage, type MomentImageRecord, type MomentRecord, type ApiConfig, type ConversationAttachmentRecord, type DataSummary, type DiaryRecord, type DiaryGenerationTaskRecord, type MessageRecord, type ProjectFileRecord, type ProjectRecord, type MemoryRecord, getThinkingRules, updateThinkingRules, type ThinkingRule, API_BASE_URL, type ReaderContext} from './api'

const isActiveMemoryRecord = (memory: { category?: string | null; source?: string | null }) =>
  (memory.category || '') !== 'consolidated' && (memory.source || '') !== 'consolidation'

import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { enhanceRenderedMessageHtml } from './messageHtml'
import ToolCard from './components/ToolCard'
import ArtifactCard from './components/ArtifactCard'
import ChoiceCard from './components/ChoiceCard'
import { listConversationArtifacts, type ArtifactRecord } from './api'
import ArtifactCanvas from './components/ArtifactCanvas'
import ConsolePage from './components/ConsolePage'
import LifeOverviewPage from './components/LifeOverviewPage'
import ReaderPage from './ReaderPage'
import { listBookCategories, createBookCategory, deleteBookCategory, type BookCategory } from './api'
import './App.css'


type ModalKind = 'settings' | 'calendar' | null
type ProjectId = string
type ScopeId = ProjectId | 'daily'
type MainView = 'chat' | 'reader' | 'life' | 'memory'
type LifeSubview = 'overview' | 'moments' | 'calendar' | 'console'
type EffectiveView = 'chat' | 'reader' | 'memory' | LifeSubview

type InlineChoiceItem = {
  tool_call_id?: string | null
  question: string
  options: string[]
  multi: boolean
  answer?: string | null
}

type InlinePendingChoice = {
  raw: Record<string, unknown>
  status: 'pending' | 'resuming' | 'answered'
  choices: InlineChoiceItem[]
}

const readInlinePendingChoice = (message: MessageRecord): InlinePendingChoice | null => {
  const rawValue = ((message.meta || {}) as Record<string, unknown>).pending_choice
  if (!rawValue || typeof rawValue !== 'object' || Array.isArray(rawValue)) return null
  const raw = rawValue as Record<string, unknown>
  const statusValue = String(raw.status || '')
  if (statusValue !== 'pending' && statusValue !== 'resuming' && statusValue !== 'answered') return null
  const rawChoices = Array.isArray(raw.choices) ? raw.choices : []
  const choices: InlineChoiceItem[] = rawChoices.flatMap((value) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return []
    const item = value as Record<string, unknown>
    const question = String(item.question || '').trim()
    const options = Array.isArray(item.options)
      ? item.options.filter((option): option is string => typeof option === 'string' && Boolean(option.trim()))
      : []
    if (!question || options.length < 2) return []
    return [{
      tool_call_id: typeof item.tool_call_id === 'string' ? item.tool_call_id : null,
      question,
      options,
      multi: Boolean(item.multi),
      answer: typeof item.answer === 'string' ? item.answer : null,
    }]
  })
  if (choices.length === 0) return null
  return { raw, status: statusValue, choices }
}

const buildInlineChoiceRecordMarkdown = (choices: InlineChoiceItem[], answers: string[]) => {
  const body = choices.map((choice, index) => {
    const separator = index > 0 ? '---\n' : ''
    return `${separator}Q: ${choice.question}\nA: ${answers[index] || ''}`
  }).join('\n')
  const runs = body.match(/`+/g) || []
  const longestRun = runs.reduce((max, run) => Math.max(max, run.length), 0)
  const fence = '`'.repeat(Math.max(3, longestRun + 1))
  return `\n\n${fence}choice\n${body}\n${fence}\n\n`
}

const themeColorForKey = (themeKey: string) => {
  const isMobile = typeof window !== 'undefined' && window.innerWidth <= 840
  const defaultColor = isMobile ? '#fbfaf7' : '#fdfdfc'
  const colors: Record<string, string> = {
    dark: '#1C1B1A',
    work: '#f8f9fa',
    custom: '#edf0f2',
    default: defaultColor,
  }
  return colors[themeKey || 'default'] || colors.default
}

const syncNativeThemeChrome = async (themeKey: string) => {
  try {
    const { Capacitor } = await import('@capacitor/core')
    if (!Capacitor.isNativePlatform()) return
    const { StatusBar, Style } = await import('@capacitor/status-bar')
    await StatusBar.setBackgroundColor({ color: themeColorForKey(themeKey) })
    await StatusBar.setStyle({ style: themeKey === 'dark' ? Style.Dark : Style.Light })
  } catch {
    // Web, desktop browser, or unavailable native bridge.
  }
}

const updateMobileThemeColor = (themeKey: string) => {
  const color = themeColorForKey(themeKey)
  let meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')

  if (!meta) {
    meta = document.createElement('meta')
    meta.name = 'theme-color'
    document.head.appendChild(meta)
  }

  meta.content = color
  void syncNativeThemeChrome(themeKey)
}

// 系统深浅色的「权威值」缓存。
// Capacitor(安卓 WebView)里 matchMedia('prefers-color-scheme') 并不可靠，
// 真正可信的是原生侧按 UI_MODE_NIGHT 派发的 sora-native-color-scheme-change 事件。
// 这里在模块级持续监听并缓存原生值，任何路径解析 Auto 时都优先用它、matchMedia 仅作最后兜底，
// 从根上治好「打开设置莫名跳夜间」(旧代码 applyAppearanceTheme('Auto') 直接查了不可靠的 matchMedia)
// 和「日落系统自动切、App 不跟随」(兜底路径落到不可靠的 matchMedia)。
let cachedNativeSystemDark: boolean | null = null
if (typeof window !== 'undefined') {
  window.addEventListener('sora-native-color-scheme-change', (event) => {
    if (!(event instanceof CustomEvent)) return
    const dark = (event.detail as { dark?: unknown } | null)?.dark
    if (typeof dark === 'boolean') cachedNativeSystemDark = dark
  })
}

const systemPrefersDarkNow = (): boolean => {
  if (typeof cachedNativeSystemDark === 'boolean') return cachedNativeSystemDark
  return typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: dark)').matches
}

const resolveAppearanceTheme = (theme: string, systemPrefersDark?: boolean) => {
  const map: Record<string, string> = { 'Dark calm': 'dark', 'Work mode': 'work', 'Custom': 'custom' }
  if (theme === 'Auto') {
    // Auto = 跟随系统深浅色设置。优先用调用方传入的值，否则用原生权威缓存(matchMedia 兜底)。
    const prefersDark = typeof systemPrefersDark === 'boolean'
      ? systemPrefersDark
      : systemPrefersDarkNow()
    return prefersDark ? 'dark' : ''
  }
  return map[theme] || ''
}

const applyAppearanceTheme = (theme: string, systemPrefersDark?: boolean) => {
  const resolved = resolveAppearanceTheme(theme, systemPrefersDark)
  document.documentElement.setAttribute('data-theme', resolved)
  updateMobileThemeColor(resolved)
  try {
    localStorage.setItem('sora-theme-cache', resolved)
    localStorage.setItem('sora-theme-mode', theme)
  } catch { /* ignore */ }
  return resolved
}


const isMobileAppearanceTarget = () =>
  typeof window !== 'undefined' &&
  window.matchMedia('(max-width: 840px) and (pointer: coarse)').matches

const getDeviceAppearanceTheme = (settings: Record<string, string>) => {
  const fallback = settings.appearance_theme || 'Serif light'
  return isMobileAppearanceTarget()
    ? settings.appearance_theme_mobile || fallback
    : settings.appearance_theme_desktop || fallback
}

const saveDeviceAppearanceTheme = (theme: string) => {
  const key = isMobileAppearanceTarget() ? 'appearance_theme_mobile' : 'appearance_theme_desktop'
  updateAppSetting(key, theme).catch(() => {})
}


type Project = {
  id: ProjectId
  name: string
  description: string
  system_prompt?: string | null
  meta?: Record<string, unknown> | null
  created_at?: string | null
}

const isProjectPinned = (project: { meta?: Record<string, unknown> | null }) =>
  Boolean(project.meta && (project.meta as Record<string, unknown>).pinned)

const getProjectCreatedTime = (project: { created_at?: string | null }) => {
  const value = project.created_at ? Date.parse(project.created_at) : 0
  return Number.isFinite(value) ? value : 0
}

const sortProjectsForSidebar = <T extends { meta?: Record<string, unknown> | null; created_at?: string | null }>(items: T[]) =>
  [...items].sort((a, b) => {
    const pinnedDelta = Number(isProjectPinned(b)) - Number(isProjectPinned(a))
    if (pinnedDelta !== 0) return pinnedDelta
    return getProjectCreatedTime(b) - getProjectCreatedTime(a)
  })

type Conversation = {
  id: string
  projectId: ProjectId | null
  title: string
  lastMessage: string
  createdAt?: string | null
  updatedAt?: string | null
  archived?: boolean
  pinned?: boolean
}

const formatConversationTimestamp = (conversation: Pick<Conversation, 'createdAt' | 'updatedAt'>) => {
  const rawValue = conversation.updatedAt || conversation.createdAt
  const timestamp = rawValue ? Date.parse(rawValue) : 0
  if (!Number.isFinite(timestamp) || timestamp <= 0) return 'No activity yet'

  const date = new Date(timestamp)
  const now = new Date()
  const sameYear = date.getFullYear() === now.getFullYear()
  const sameDay =
    sameYear &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()

  const timeText = new Intl.DateTimeFormat('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)

  if (sameDay) return timeText

  const dateText = new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
  }).format(date).replace(/\//g, '-')

  if (sameYear) return `${dateText} ${timeText}`

  const yearText = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(date).replace(/\//g, '-')

  return `${yearText} ${timeText}`
}


type ChatModelPreset = {
  id: string
  name: string
  provider: string
  model: string
  base_url: string
  api_key?: string
  title_model?: string
  enable_thinking?: boolean
  max_tokens?: number
  context_window?: number
  temperature?: number
}

type ModelOption = {
  id: string
  name: string
  description: string
  preset?: ChatModelPreset
}

function createPresetId() {
  return `preset-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`
}

function parseChatPresets(config?: ApiConfig | null): ChatModelPreset[] {
  if (!config) return []

  try {
    const parsed = config.model_presets ? JSON.parse(config.model_presets) : []
    if (Array.isArray(parsed)) {
      return parsed
        .filter((item) => item && typeof item === 'object')
        .map((item, index) => ({
          id: String(item.id || `preset-${index + 1}`),
          name: String(item.name || item.model || `Chat preset ${index + 1}`),
          provider: String(item.provider || config.chat_provider || 'custom'),
          model: String(item.model || ''),
          base_url: String(item.base_url || ''),
          api_key: String(item.api_key || ''),
          title_model: String(item.title_model || item.model || ''),
          enable_thinking: typeof item.enable_thinking === 'boolean' ? item.enable_thinking : undefined,
          max_tokens: Number.isInteger(Number(item.max_tokens)) && Number(item.max_tokens) > 0
            ? Number(item.max_tokens)
            : undefined,
          context_window: Number.isInteger(Number(item.context_window)) && Number(item.context_window) > 0
            ? Number(item.context_window)
            : undefined,
          temperature: item.temperature !== '' && Number.isFinite(Number(item.temperature))
            && Number(item.temperature) >= 0 && Number(item.temperature) <= 2
            ? Number(item.temperature)
            : undefined,
        }))
        .filter((item) => item.model || item.base_url)
    }
  } catch (error) {
    console.error(error)
  }

  if (!config.chat_model && !config.chat_base_url) return []

  return [
    {
      id: config.active_chat_preset_id || 'default-chat-preset',
      name: config.chat_model || 'Chat model',
      provider: config.chat_provider || 'custom',
      model: config.chat_model || '',
      base_url: config.chat_base_url || '',
      api_key: config.chat_api_key || '',
      title_model: config.title_model || config.chat_model || '',
    },
  ]
}

function getActiveChatPreset(config?: ApiConfig | null) {
  const presets = parseChatPresets(config)
  if (presets.length === 0) return null
  return presets.find((preset) => preset.id === config?.active_chat_preset_id) || presets[0]
}

const DRAFT_CONVERSATION_ID = '__draft__'
const PENDING_CONVERSATION_PREFIX = 'pending-chat-'

function isUuid(value: string) {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)
}

function getDraftStorageKey(scope: ScopeId) {
  return `sora:draft-session:${scope === 'daily' ? 'daily' : scope}`
}

function createFallbackUuid() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (char) => {
    const random = Math.random() * 16 | 0
    const value = char === 'x' ? random : (random & 0x3) | 0x8
    return value.toString(16)
  })
}

// 生成真实 UUID 作消息 id。用于「乐观消息」——前端先用这个 id 占位、并把它一起发给后端，
// 后端建库时复用同一个 id，于是流式结束后重新拉取的消息 id 与乐观 id 一致，
// React 的 key 不变 → 不会把整条消息卸载重建 → 根治「生成结束后页面上跳」。
function newUuid() {
  return typeof globalThis.crypto !== 'undefined' && typeof globalThis.crypto.randomUUID === 'function'
    ? globalThis.crypto.randomUUID()
    : createFallbackUuid()
}

function getOrCreateDraftSessionId(scope: ScopeId) {
  const key = getDraftStorageKey(scope)
  const existing = window.localStorage.getItem(key)
  if (existing && isUuid(existing)) return existing

  const created =
    typeof globalThis.crypto !== 'undefined' && typeof globalThis.crypto.randomUUID === 'function'
      ? globalThis.crypto.randomUUID()
      : createFallbackUuid()

  window.localStorage.setItem(key, created)
  return created
}

function CollapsibleBubble({ content }: { content: string }) {
  const [expanded, setExpanded] = useState(false)
  const [isLong, setIsLong] = useState(false)
  const textRef = useRef<HTMLSpanElement>(null)
  const isMobile = typeof window !== 'undefined' && window.innerWidth <= 768
  const MAX_LINES = isMobile ? 5 : 2

  useEffect(() => {
    const el = textRef.current
    if (!el) return
    const prev = el.style.cssText
    el.style.display = 'block'
    el.style.webkitLineClamp = 'unset'
    el.style.overflow = 'visible'
    const lh = parseFloat(getComputedStyle(el).lineHeight) || 26
    const full = el.scrollHeight
    el.style.cssText = prev
    setIsLong(full > lh * MAX_LINES + 4)
  }, [content])

  return (
    <div className="chat-user-bubble">
      <span
        ref={textRef}
        style={isLong && !expanded ? {
          display: '-webkit-box',
          WebkitLineClamp: MAX_LINES,
          WebkitBoxOrient: 'vertical' as const,
          overflow: 'hidden',
        } : {}}
      >{content}</span>
      {isLong && (
        <button
          type="button"
          onClick={() => setExpanded(e => !e)}
          style={{
            display: 'block', marginTop: '6px', padding: 0, border: 'none',
            background: 'none', color: 'var(--accent)', fontSize: '12px',
            fontWeight: 500, cursor: 'pointer', opacity: 0.6,
          }}
        >{expanded ? 'Collapse ▲' : 'Expand ▼'}</button>
      )}
    </div>
  )
}

function App() {
  const [sidebarOpen, setSidebarOpen] = useState(() => typeof window === 'undefined' ? true : window.innerWidth >= 900)
  const [sidebarClosing, setSidebarClosing] = useState(false)
  const [sidebarOpening, setSidebarOpening] = useState(false)
  const [sidebarWidth, setSidebarWidth] = useState(256)
  // 电脑端侧栏/预览栏伸缩：追踪窗口宽度、按聊天容器剩余宽度判定是否用覆盖模式（阈值 480px）
  const CHAT_SAFE_MIN = 520
  const LAYOUT_OVERLAY_WIDTH = 900
  const [windowWidth, setWindowWidth] = useState(() => typeof window === 'undefined' ? 1200 : window.innerWidth)
  useEffect(() => {
    if (typeof window === 'undefined') return
    let raf = 0
    const onResize = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => setWindowWidth(window.innerWidth))
    }
    window.addEventListener('resize', onResize)
    return () => { window.removeEventListener('resize', onResize); cancelAnimationFrame(raf) }
  }, [])
  const [modal, setModal] = useState<ModalKind>(null)
  const [activeView, setActiveView] = useState<MainView>('chat')
  const [isEmbedExt] = useState<boolean>(() => typeof window !== 'undefined' && window.location.hash.includes('ext=chrome'))
  const [readerCategories, setReaderCategories] = useState<BookCategory[]>([])
  const [readerCategoryFilter, setReaderCategoryFilter] = useState<string | null>('all')
  const [readerBookCount, setReaderBookCount] = useState(0)
  const [readerNewCatOpen, setReaderNewCatOpen] = useState(false)
  const [readerNewCatDraft, setReaderNewCatDraft] = useState('')
  const [readerMode, setReaderMode] = useState<'shelf' | 'reading'>('shelf')
  const [activeLifeSubview, setActiveLifeSubview] = useState<LifeSubview>('overview')
  const [lifeSubMenuOpen, setLifeSubMenuOpen] = useState(true)
  const [momentScopeFilter, setMomentScopeFilter] = useState<'all' | 'daily' | 'project'>('all')
  const [momentProjectFilter, setMomentProjectFilter] = useState<string | null>(null)
  const [momentSourceFilter, setMomentSourceFilter] = useState<'all' | 'manual' | 'proactive'>('all')
  const [momentLockedOnly, setMomentLockedOnly] = useState(false)
  const [momentsProjectsOpen, setMomentsProjectsOpen] = useState(true)
  const [moments, setMoments] = useState<MomentRecord[]>([])
  const [momentsArchiveMode, setMomentsArchiveMode] = useState(false)
  const [momentsLoading, setMomentsLoading] = useState(false)
  const momentsFirstLoadDoneRef = useRef(false)
  const [momentsError, setMomentsError] = useState('')
  const [momentSearchQuery, setMomentSearchQuery] = useState('')
  const [momentComposer, setMomentComposer] = useState('')
  const [momentComposerScope, setMomentComposerScope] = useState<string>('daily')
  const [momentComposerScopeOpen, setMomentComposerScopeOpen] = useState(false)
  const [momentImages, setMomentImages] = useState<MomentImageRecord[]>([])
  const [momentImageUploading, setMomentImageUploading] = useState(false)
  const momentImageInputRef = useRef<HTMLInputElement | null>(null)
  const [momentComposerOpen, setMomentComposerOpen] = useState(false)
  const [momentDeleteConfirmId, setMomentDeleteConfirmId] = useState<string | null>(null)
  const [momentReplyDrafts, setMomentReplyDrafts] = useState<Record<string, string>>({})
  const [momentReplyOpen, setMomentReplyOpen] = useState<Record<string, boolean>>({})
  const [momentCommentsOpen, setMomentCommentsOpen] = useState<Record<string, boolean>>({})
  const [momentExpandedIds, setMomentExpandedIds] = useState<string[]>([])
  const [momentOverflowIds, setMomentOverflowIds] = useState<string[]>([])
  const [momentBusyId, setMomentBusyId] = useState<string | null>(null)
  const [memoryRecords, setMemoryRecords] = useState<MemoryRecord[]>([])
  const [memoryToolView, setMemoryToolView] = useState<'memory' | 'diary'>('memory')
  const [diaryToolMode, setDiaryToolMode] = useState<'daily' | 'weekly' | 'monthly' | 'yearly'>('daily')
  const [lifeCalendarInitialDate, setLifeCalendarInitialDate] = useState<string | null>(null)
  const [memoryLoading, setMemoryLoading] = useState(false)
  const memoryFirstLoadDoneRef = useRef(false)
  const [memoryError, setMemoryError] = useState('')
  const [memorySearchQuery, setMemorySearchQuery] = useState('')
  const [memoryScopeFilter, setMemoryScopeFilter] = useState('all')
  const [memorySourceFilter, setMemorySourceFilter] = useState('all')
  const [memoryLockedOnly, setMemoryLockedOnly] = useState(false)
  const [memoryProjectsOpen, setMemoryProjectsOpen] = useState(true)
  const [memoryCreateOpen, setMemoryCreateOpen] = useState(false)
  const [memoryCreateDraft, setMemoryCreateDraft] = useState('')
  const [memoryCreateScope, setMemoryCreateScope] = useState<string>('daily')
  const [memoryCreateScopeOpen, setMemoryCreateScopeOpen] = useState(false)
  const [memoryEditingId, setMemoryEditingId] = useState<string | null>(null)
  const [memoryEditingText, setMemoryEditingText] = useState('')
  const [memoryDeleteConfirmId, setMemoryDeleteConfirmId] = useState<string | null>(null)
  const [memoryExpandedIds, setMemoryExpandedIds] = useState<string[]>([])
  const [memoryOverflowIds, setMemoryOverflowIds] = useState<string[]>([])
  const [memoryBusyId, setMemoryBusyId] = useState<string | null>(null)
  const [memoryConsolidateOpen, setMemoryConsolidateOpen] = useState(false)
  const [memoryConsolidateDeleteSources, setMemoryConsolidateDeleteSources] = useState(false)
  const [memoryArchiveMode, setMemoryArchiveMode] = useState(false)
  const [activeProject, setActiveProject] = useState<ScopeId>('daily')
  const [projects, setProjects] = useState<Project[]>([])
  const [projectPanelId, setProjectPanelId] = useState<ProjectId | null>(null)
  const [draftProjectOpen, setDraftProjectOpen] = useState(false)
  const [expandedProjects, setExpandedProjects] = useState<ProjectId[]>([])
  const [activeConversationId, setActiveConversationId] = useState(DRAFT_CONVERSATION_ID)
  const [compressingConvs, setCompressingConvs] = useState<Set<string>>(() => new Set())
  const [conversations, setConversations] = useState<Conversation[]>([])
  const refreshConversationListRef = useRef<(() => Promise<void>) | null>(null)
  const chatSendingByConversationRef = useRef<Record<string, boolean>>({})
  const [, setBackendLoadError] = useState<string | null>(null)
  const [toolsOpen, setToolsOpen] = useState(false)
  const [modelMenuOpen, setModelMenuOpen] = useState(false)
  const [topApiConfig, setTopApiConfig] = useState<ApiConfig | null>(null)
  const [chatThinkingEnabled, setChatThinkingEnabled] = useState(true)
  const [showArchive, setShowArchive] = useState(false)
  const [conversationMenuId, setConversationMenuId] = useState<string | null>(null)
  const [renamingConversationId, setRenamingConversationId] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const [messagesByConversation, setMessagesByConversation] = useState<Record<string, MessageRecord[]>>({})
  const [messagesLoading, setMessagesLoading] = useState(false)
  // 长窗口减负：被压缩分界折叠起来的历史，点开才单独拉。
  // expandedSegments: 已展开的 summary id；segmentMessages: 展开后拉到的那段消息缓存；segmentLoading: 正在拉的 summary id。
  const [expandedSegments, setExpandedSegments] = useState<Set<string>>(() => new Set())
  const [segmentMessages, setSegmentMessages] = useState<Record<string, MessageRecord[]>>({})
  const [segmentLoading, setSegmentLoading] = useState<Set<string>>(() => new Set())
  const [showScrollButton, setShowScrollButton] = useState(false)
  const [customBgDesktop, setCustomBgDesktop] = useState<string | null>(null)
  const [customBgMobile, setCustomBgMobile] = useState<string | null>(null)

  useEffect(() => {
    let stableHeight = 0

    const setStableCustomBgHeight = () => {
      const visualHeight = window.visualViewport?.height || 0
      const layoutHeight = window.innerHeight || 0
      const screenHeight = window.screen?.height || 0
      const nextHeight = Math.round(Math.max(visualHeight, layoutHeight, screenHeight, stableHeight))

      if (nextHeight > stableHeight) {
        stableHeight = nextHeight
        document.documentElement.style.setProperty('--custom-bg-stable-height', `${stableHeight}px`)
      }
    }

    setStableCustomBgHeight()
    window.addEventListener('resize', setStableCustomBgHeight)
    window.visualViewport?.addEventListener('resize', setStableCustomBgHeight)

    return () => {
      window.removeEventListener('resize', setStableCustomBgHeight)
      window.visualViewport?.removeEventListener('resize', setStableCustomBgHeight)
    }
  }, [])
  const [appThemeName, setAppThemeName] = useState(() => {
    try { return localStorage.getItem('sora-theme-mode') || 'Serif light' } catch { return 'Serif light' }
  })
  const chatTextareaRef = useRef<HTMLTextAreaElement | null>(null)
  const autoResize = (el: HTMLTextAreaElement | null, maxLines = 6) => {
    if (!el) return
    const scroller = chatScrollRef.current
    const wasNearBottom = scroller
      ? scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight <= 96
      : false
    const previousScrollTop = scroller?.scrollTop ?? 0
    const previousHeight = el.getBoundingClientRect().height || el.clientHeight
    const previousExtraHeight = Number.parseFloat(
      document.documentElement.style.getPropertyValue('--composer-extra-height') || '0',
    ) || 0
    const caretAtEnd =
      typeof el.selectionStart === 'number' &&
      typeof el.selectionEnd === 'number' &&
      el.selectionStart >= el.value.length - 1 &&
      el.selectionEnd >= el.value.length - 1
    const style = window.getComputedStyle(el)
    const lineHeight = Number.parseFloat(style.lineHeight || '20') || 20
    const paddingBlock =
      (Number.parseFloat(style.paddingTop || '0') || 0) +
      (Number.parseFloat(style.paddingBottom || '0') || 0)
    const cssMaxHeight = Number.parseFloat(style.maxHeight || '')
    const configuredMaxHeight = Number.isFinite(cssMaxHeight) && cssMaxHeight > 0
      ? cssMaxHeight
      : Number.POSITIVE_INFINITY
    const maxHeight = Math.round(Math.min(lineHeight * maxLines + paddingBlock, configuredMaxHeight))
    el.style.setProperty('height', 'auto', 'important')
    const nextHeight = Math.min(el.scrollHeight, maxHeight)
    el.style.setProperty('height', `${nextHeight}px`, 'important')
    el.style.overflowY = el.scrollHeight > maxHeight + 1 ? 'auto' : 'hidden'
    el.style.scrollbarWidth = 'none'
    const minHeight = Number.parseFloat(style.minHeight || '0') || lineHeight
    const extraHeight = Math.max(0, Math.round(nextHeight - minHeight))
    const heightChanged = Math.abs(nextHeight - previousHeight) >= 1
    const extraHeightChanged = Math.abs(extraHeight - previousExtraHeight) >= 1
    if (extraHeightChanged) {
      document.documentElement.style.setProperty('--composer-extra-height', `${extraHeight}px`)
    }
    if (wasNearBottom && heightChanged) {
      window.requestAnimationFrame(() => scrollChatToBottom())
    } else if (scroller && !heightChanged && !extraHeightChanged) {
      window.requestAnimationFrame(() => {
        const current = chatScrollRef.current
        if (current) current.scrollTop = previousScrollTop
      })
    }
    if (caretAtEnd && el.scrollHeight > maxHeight + 1) {
      window.requestAnimationFrame(() => {
        const current = chatTextareaRef.current
        if (!current) return
        const currentCaretAtEnd =
          typeof current.selectionStart === 'number' &&
          typeof current.selectionEnd === 'number' &&
          current.selectionStart >= current.value.length - 1 &&
          current.selectionEnd >= current.value.length - 1
        if (currentCaretAtEnd) current.scrollTop = current.scrollHeight
      })
    }
  }

  const resetChatTextareaHeight = () => {
    const el = chatTextareaRef.current
    if (!el) return

    window.requestAnimationFrame(() => {
      el.style.height = 'auto'
      el.style.overflowY = 'hidden'
      document.documentElement.style.setProperty('--composer-extra-height', '0px')
      autoResize(el)
    })
  }
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null)
  const [sourceMenuMessageId, setSourceMenuMessageId] = useState<string | null>(null)
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null)
  const [editingMessageDraft, setEditingMessageDraft] = useState('')
  const [editingMessageAttachments, setEditingMessageAttachments] = useState<ConversationAttachmentRecord[]>([])
  const [editingAttachmentUploading, setEditingAttachmentUploading] = useState(false)
  const [editingAttachmentCleaning, setEditingAttachmentCleaning] = useState(false)
  const editAttachmentInputRef = useRef<HTMLInputElement | null>(null)
  const [, setConversationAttachments] = useState<ConversationAttachmentRecord[]>([])
  const messageAttachmentDisplayRef = useRef<ConversationAttachmentRecord[]>([])
  const [pendingAttachmentPreview, setPendingAttachmentPreview] = useState<ConversationAttachmentRecord[]>([])
  const [chatDraft, setChatDraft] = useState('')

  useEffect(() => {
    if (chatDraft !== '') return
    resetChatTextareaHeight()
  }, [chatDraft])

  useEffect(() => {
    if (!memoryConsolidateOpen) return
    const close = () => setMemoryConsolidateOpen(false)
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [memoryConsolidateOpen])
  const [chatSendingByConversation, setChatSendingByConversation] = useState<Record<string, boolean>>({})
  const messagesByConversationRef = useRef(messagesByConversation)
  const deletedConversationIdsRef = useRef<Set<string>>(new Set())
  const [attachmentUploading, setAttachmentUploading] = useState(false)
  const [attachmentNotice, setAttachmentNotice] = useState('')
  const [worthRememberingEnabled, setWorthRememberingEnabled] = useState(false)
  const [openArtifact, setOpenArtifact] = useState<{ artifactId: string | null; filename: string; downloadUrl: string | null; inProject: boolean } | null>(null)
  const [artifactsById, setArtifactsById] = useState<Record<string, ArtifactRecord>>({})
  const [artifactPanelWidth, setArtifactPanelWidth] = useState(360)
  const [artifactPanelOpen, setArtifactPanelOpen] = useState(false)
  // v3：预览栏 opening/closing 动画状态（180ms closing 内 DOM 保留、允许 CSS 过渡）
  const [artifactPanelOpening, setArtifactPanelOpening] = useState(false)
  const [artifactPanelClosing, setArtifactPanelClosing] = useState(false)
  const [artifactPanelMode, setArtifactPanelMode] = useState<'list' | 'canvas'>('list')
  const [webSearchEnabledForTurn, setWebSearchEnabledForTurn] = useState(false)
  const webSearchEnabledForTurnRef = useRef(false)
  const [toolAvailability, setToolAvailability] = useState({
    webSearch: true,
    createFile: true,
  })
  const [welcomeStats, setWelcomeStats] = useState({
    moment: 'Loading',
    memory: 'Loading',
    theme: 'Serif light',
  })
  const [projectWelcomeMemoryCount, setProjectWelcomeMemoryCount] = useState<number | null>(null)
  const [syncVersions, setSyncVersions] = useState<Record<string, string> | null>(null)
  const [mobileProjectBannerOpen, setMobileProjectBannerOpen] = useState(false)
  const [sidebarSearchQuery, setSidebarSearchQuery] = useState('')


  useEffect(() => {
    getAppSettings().then((settings) => {
      const theme = getDeviceAppearanceTheme(settings)
      setAppThemeName(theme)
      applyAppearanceTheme(theme)
      setCustomBgDesktop(settings.appearance_bg_image_desktop || settings.appearance_bg_image || null)
      setCustomBgMobile(settings.appearance_bg_image_mobile || settings.appearance_bg_image || null)

      const nextToolAvailability = {
        webSearch: settings.web_search_enabled !== 'false',
        createFile: settings.file_tools_enabled !== 'false',
      }
      setToolAvailability(nextToolAvailability)
      setChatThinkingEnabled(settings.chat_enable_thinking !== 'false')
    }).catch(() => {})
  }, [])

  useEffect(() => {
    let cancelled = false
    let syncing = false

    const refreshSyncVersions = async () => {
      if (cancelled) return
      if (document.visibilityState !== 'visible') return
      if (syncing) return

      syncing = true
      try {
        const versions = await getSyncVersions()
        if (!cancelled) setSyncVersions(versions)
      } catch (error) {
        console.error(error)
      } finally {
        syncing = false
      }
    }

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') refreshSyncVersions()
    }

    refreshSyncVersions()
    const intervalId = window.setInterval(refreshSyncVersions, 5000)
    window.addEventListener('focus', refreshSyncVersions)
    document.addEventListener('visibilitychange', handleVisibilityChange)

    return () => {
      cancelled = true
      window.clearInterval(intervalId)
      window.removeEventListener('focus', refreshSyncVersions)
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
  }, [])

  useEffect(() => {
    let ws: WebSocket | null = null
    let closed = false
    let reconnectTimer: number | undefined
    const connect = async () => {
      if (closed) return
      // WebSocket 地址：Capacitor 里页面跑在 localhost，必须连远程后端，否则收不到 compressing 等推送
      // （曾导致 App 内压缩 Tidying up 提示不渲染、网页端却正常）。复用 api.ts 的 API_BASE_URL：
      // Capacitor 下走 VITE_API_BASE_URL 指向的远程 API（→ 对应 wss），网页下是相对的 /api（→ 用当前 host）。
      // 网页端用同站 cookie；Capacitor 先用 HTTP 鉴权换取 30 秒、单次使用的 ticket，
      // 长期 session token 不再进入 URL 或访问日志。
      let wsUrl: string
      if (API_BASE_URL.startsWith('http')) {
        let ticket: string
        try {
          ticket = (await getWebSocketTicket()).ticket
        } catch {
          if (!closed) reconnectTimer = window.setTimeout(() => { void connect() }, 4000)
          return
        }
        if (closed) return
        const wsBase = API_BASE_URL.replace(/\/api\/?$/, '').replace(/^http/, 'ws')
        wsUrl = `${wsBase}/ws/events?ticket=${encodeURIComponent(ticket)}`
      } else {
        const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
        wsUrl = `${proto}//${window.location.host}/ws/events`
      }
      try {
        ws = new WebSocket(wsUrl)
      } catch {
        return
      }
      ws.onmessage = (event) => {
        let data: { type?: string; conv_id?: string }
        try {
          data = JSON.parse(event.data)
        } catch {
          return
        }
        const convId = data.conv_id
        if (!convId) return
        if (data.type === 'compressing') {
          setCompressingConvs((prev) => { const next = new Set(prev); next.add(convId); return next })
        } else if (data.type === 'compressed') {
          setCompressingConvs((prev) => { const next = new Set(prev); next.delete(convId); return next })
          getConversationMessages(convId, { collapse: true }).then((items) => replaceConversationMessages(convId, items)).catch(() => {})
        } else if (data.type === 'compress_idle') {
          setCompressingConvs((prev) => { const next = new Set(prev); next.delete(convId); return next })
        }
      }
      ws.onclose = () => {
        if (!closed) reconnectTimer = window.setTimeout(() => { void connect() }, 4000)
      }
      ws.onerror = () => { try { ws?.close() } catch { /* noop */ } }
    }
    void connect()
    return () => {
      closed = true
      if (reconnectTimer) window.clearTimeout(reconnectTimer)
      try { ws?.close() } catch { /* noop */ }
    }
  }, [])

  useEffect(() => {
    const nativeColorSchemeDark = (event?: Event) => {
      if (!(event instanceof CustomEvent)) return undefined
      const dark = (event.detail as { dark?: unknown } | null)?.dark
      return typeof dark === 'boolean' ? dark : undefined
    }

    const colorSchemeQuery = window.matchMedia('(prefers-color-scheme: dark)')
    const syncAutoTheme = (event?: Event) => {
      let theme = appThemeName
      try { theme = localStorage.getItem('sora-theme-mode') || theme } catch { /* ignore */ }
      if (theme === 'Auto') {
        // 本次事件带的原生值优先；否则用原生权威缓存(systemPrefersDarkNow 内部 matchMedia 兜底)。
        applyAppearanceTheme(theme, nativeColorSchemeDark(event) ?? systemPrefersDarkNow())
      }
    }

    syncAutoTheme()
    colorSchemeQuery.addEventListener('change', syncAutoTheme)
    window.addEventListener('sora-native-color-scheme-change', syncAutoTheme)
    window.addEventListener('focus', syncAutoTheme)
    document.addEventListener('visibilitychange', syncAutoTheme)
    return () => {
      colorSchemeQuery.removeEventListener('change', syncAutoTheme)
      window.removeEventListener('sora-native-color-scheme-change', syncAutoTheme)
      window.removeEventListener('focus', syncAutoTheme)
      document.removeEventListener('visibilitychange', syncAutoTheme)
    }
  }, [appThemeName])

  // 安卓硬件返回键：按洋葱层级关最上面一层；到任一顶级板块根状态则 minimizeApp 退到后台(不杀 App、状态保留)。
  const backHandlerRef = useRef<() => void>(() => {})
  const readerReadingCloseRef = useRef<() => void>(() => {})
  const readerAnnCloseRef = useRef<() => void>(() => {})
  useEffect(() => {
    backHandlerRef.current = () => {
      if (modal) { setModal(null); return }
      // Reader 场景 LIFO 关闭：陪读栏 (z 220) → 划线弹窗 (z 200) → reading 回书架
      if (activeView === 'reader' && readerDrawerOpen) { setReaderDrawerOpen(false); return }
      if (activeView === 'reader' && typeof document !== 'undefined' && document.body.classList.contains('reader-ann-open')) { readerAnnCloseRef.current(); return }
      if (activeView === 'reader' && readerMode === 'reading') { readerReadingCloseRef.current(); return }
      if (artifactPanelOpen || artifactPanelClosing) { closeArtifactPanel(); return }
      if (projectPanelId) { setProjectPanelId(null); return }
      if (draftProjectOpen) { setDraftProjectOpen(false); return }
      const mobileOrOverlay = (typeof window !== 'undefined' && window.innerWidth <= 840) || sidebarOverlayMode
      if (mobileOrOverlay && (sidebarOpen || sidebarClosing)) { closeSidebarOnMobile(); return }
      if (activeView === 'life' && activeLifeSubview !== 'overview') { setActiveLifeSubview('overview'); return }
      void (async () => {
        try {
          const { App: CapApp } = await import('@capacitor/app')
          await CapApp.minimizeApp()
        } catch { /* noop */ }
      })()
    }
  })
  useEffect(() => {
    let cancelled = false
    let removeListener: (() => void) | undefined
    ;(async () => {
      try {
        const { Capacitor } = await import('@capacitor/core')
        if (!Capacitor.isNativePlatform()) return
        const { App: CapApp } = await import('@capacitor/app')
        const handle = await CapApp.addListener('backButton', () => { backHandlerRef.current() })
        if (cancelled) { handle.remove(); return }
        removeListener = () => { handle.remove() }
      } catch { /* noop */ }
    })()
    return () => { cancelled = true; removeListener?.() }
  }, [])

  const attachmentInputRef = useRef<HTMLInputElement | null>(null)
  const mobilePhotoInputRef = useRef<HTMLInputElement | null>(null)
  const streamAbortRef = useRef<Record<string, AbortController>>({})
  const userStoppedConversationRef = useRef<Record<string, boolean>>({})
  const pendingLocalConversationRef = useRef<string | null>(null)
  const recentLocalConversationIdsRef = useRef<Set<string>>(new Set())
  const toolsRef = useRef<HTMLDivElement | null>(null)
  const chatScrollRef = useRef<HTMLElement | null>(null)
  const composerWrapRef = useRef<HTMLElement | null>(null)
  // 展开/折叠压缩段时，用来把那条分界锚定在视口原位(记下切换前它的视口 top，DOM 更新后补偿 scrollTop)。
  const pendingSegmentAnchorRef = useRef<{ id: string; top: number } | null>(null)
  const shouldAutoFollowScrollRef = useRef(true)
  const stickToBottomAfterRenderRef = useRef(false)
  const programmaticScrollRef = useRef(false)
  const lastScrolledConvRef = useRef<string | null>(null)
  const userScrollingRef = useRef(false)
  const userScrollIdleTimerRef = useRef<number | null>(null)
  const messagesEndRef = useRef<HTMLDivElement | null>(null)
  const scrollChatToBottom = (behavior: ScrollBehavior = 'auto') => {
    const el = chatScrollRef.current
    if (!el) return
    const target = el.scrollHeight - el.clientHeight
    // 已在底部就不重复滚动、也不打标记——避免"打了标记却没产生 scroll 事件"导致标记残留、误吞用户的下一次滚动。
    if (Math.abs(el.scrollTop - target) < 1) return
    // 标记本次是程序触发的滚动，让 updateChatScrollState 忽略由它派发的 scroll 事件。
    programmaticScrollRef.current = true
    if (behavior === 'smooth') {
      el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
    } else {
      el.scrollTop = el.scrollHeight
    }
  }

  const followStreamingScrollIfNeeded = () => {
    if (!shouldAutoFollowScrollRef.current) return
    window.requestAnimationFrame(() => {
      if (!shouldAutoFollowScrollRef.current) return
      scrollChatToBottom()
    })
  }

  const settleScrollChatToBottom = (force = false) => {
    ;[0, 60, 140, 300, 520].forEach((delay) => {
      window.setTimeout(() => {
        if (force || shouldAutoFollowScrollRef.current) {
          scrollChatToBottom()
        }
      }, delay)
    })
  }

  useEffect(() => {
    if (compressingConvs.has(activeConversationId)) settleScrollChatToBottom()
  }, [compressingConvs, activeConversationId])

  useLayoutEffect(() => {
    const convId = activeConversationId
    // 初次切入某对话：等消息渲染出来后，在浏览器 paint 之前同步滚到底，
    // 消除"先显示在顶部、再闪回底部"——旧逻辑只靠异步 settle/rAF 滚，会先把顶部 paint 出来。
    if (convId !== lastScrolledConvRef.current) {
      const messages = messagesByConversation[convId] ?? []
      if (messages.length === 0) return // 消息还没到，待其到达后本 effect 会再触发
      lastScrolledConvRef.current = convId
      shouldAutoFollowScrollRef.current = true
      scrollChatToBottom()
      window.requestAnimationFrame(() => scrollChatToBottom())
      return
    }

    if (!stickToBottomAfterRenderRef.current) return
    stickToBottomAfterRenderRef.current = false
    // 用户已上拉脱离底部时不要把页面拽回去（这是流式中上拉仍"卡一下"的残留来源）。
    if (!shouldAutoFollowScrollRef.current) return
    scrollChatToBottom()

    window.requestAnimationFrame(() => {
      if (!shouldAutoFollowScrollRef.current) return
      scrollChatToBottom()
    })
  }, [messagesByConversation, activeConversationId, chatSendingByConversation])

  useEffect(() => {
    if (activeView !== 'chat') return

    shouldAutoFollowScrollRef.current = true
    settleScrollChatToBottom(true)
    window.requestAnimationFrame(() => {
      scrollChatToBottom()
      autoResize(chatTextareaRef.current)
    })
  }, [activeView, activeConversationId])

  // 阶段4a：会话切换/进入时拉 artifact 最新状态列表，供卡片和画布共用（乐观兜底 timeline node）
  useEffect(() => {
    if (!activeConversationId) return
    let cancelled = false
    listConversationArtifacts(activeConversationId)
      .then((items) => {
        if (cancelled) return
        setArtifactsById((prev) => {
          const next = { ...prev }
          for (const it of items) next[it.artifact_id] = it
          return next
        })
      })
      .catch(() => { /* 静默失败，卡片会 fallback 到 timeline node */ })
    return () => { cancelled = true }
  }, [activeConversationId])

  // ① 切会话时如果 artifact panel 开着就关掉（避免看到另一个会话的产物）
  useEffect(() => {
    if (artifactPanelOpen || artifactPanelClosing) closeArtifactPanel()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeConversationId])

  const markUserScrolling = (wheelDeltaY?: number) => {
    userScrollingRef.current = true
    if (userScrollIdleTimerRef.current !== null) {
      window.clearTimeout(userScrollIdleTimerRef.current)
      userScrollIdleTimerRef.current = null
    }
    // 滚轮向上：用户明确要看上文，立即冻结自动跟随。
    // 这是用户手势的最早信号，先于任何 in-flight 的程序自动滚动，从源头阻止"被拽回底部"的对抗（电脑端抖动根治）。
    // 不操作滚轮时不会进入这里，自动跟读完全不受影响。
    if (typeof wheelDeltaY === 'number' && wheelDeltaY < 0) {
      shouldAutoFollowScrollRef.current = false
    }
  }

  const updateChatScrollState = () => {
    const el = chatScrollRef.current
    if (!el) return

    const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight

    // 程序触发的自动滚动（滚到底部）也会派发 scroll 事件——直接忽略，绝不改动"是否跟随"。
    // 否则程序把页面拽回底部后，这里会把"距底≈0"误判成"用户已回到底部"而重新打开跟随，与用户上拉对抗（抖动根因）；
    // 同时也保证用户不操作时的自动跟读不会被程序自身的 scroll 事件干扰。
    if (programmaticScrollRef.current) {
      programmaticScrollRef.current = false
      setShowScrollButton((visible) => {
        const nextVisible = distanceToBottom > 200
        return visible === nextVisible ? visible : nextVisible
      })
      return
    }

    // 真实用户滚动：滚动过程中只有贴底(<=4px)才即时恢复跟随，否则停止跟随；
    // 停手 180ms 后再用宽松阈值(<=96px)兜底恢复，便于停在接近底部时继续跟读。
    shouldAutoFollowScrollRef.current = distanceToBottom <= 4

    setShowScrollButton((visible) => {
      const nextVisible = distanceToBottom > 200
      return visible === nextVisible ? visible : nextVisible
    })

    if (userScrollIdleTimerRef.current !== null) {
      window.clearTimeout(userScrollIdleTimerRef.current)
    }

    userScrollIdleTimerRef.current = window.setTimeout(() => {
      userScrollingRef.current = false
      const current = chatScrollRef.current
      if (!current) return
      const currentDistance = current.scrollHeight - current.scrollTop - current.clientHeight
      shouldAutoFollowScrollRef.current = currentDistance <= 96
    }, 180)
  }

  const handleChatInputFocus = () => {
    if (typeof window === 'undefined' || window.innerWidth > 840) return

    const scroller = chatScrollRef.current
    const composerWrap = chatTextareaRef.current?.closest('.composer-wrap') as HTMLElement | null
    if (!scroller || !composerWrap) return

    const startScrollTop = scroller.scrollTop
    const startComposerTop = composerWrap.getBoundingClientRect().top
    const startViewportHeight = window.visualViewport?.height ?? window.innerHeight
    let bestLift = 0

    ;[60, 140, 260, 420, 680].forEach((delay) => {
      window.setTimeout(() => {
        const el = chatScrollRef.current
        const wrap = chatTextareaRef.current?.closest('.composer-wrap') as HTMLElement | null
        if (!el || !wrap) return

        const currentComposerTop = wrap.getBoundingClientRect().top
        const currentViewportHeight = window.visualViewport?.height ?? window.innerHeight

        const composerLift = Math.max(0, startComposerTop - currentComposerTop)
        const viewportLift = Math.max(0, startViewportHeight - currentViewportHeight)
        const nextLift = composerLift > 8 ? composerLift : viewportLift

        bestLift = Math.max(bestLift, Math.round(nextLift))
        if (bestLift <= 0) return

        const maxTop = Math.max(0, el.scrollHeight - el.clientHeight)
        el.scrollTop = Math.min(maxTop, startScrollTop + bestLift)
      }, delay)
    })
  }

  const handleChatInputBlur = () => {
    if (typeof window === 'undefined' || window.innerWidth > 840) return
    window.setTimeout(() => {
    }, 160)
  }

  const modelMenuRef = useRef<HTMLDivElement | null>(null)

  const getConversationMessagesState = (conversationId: string | null) =>
    conversationId ? (messagesByConversation[conversationId] ?? []) : []

  const getMessageSortTime = (message: MessageRecord) => {
    const parsed = Date.parse(message.created_at || '')
    return Number.isFinite(parsed) ? parsed : 0
  }

  const getMessageRoleOrder = (message: MessageRecord) => {
    if (message.role === 'user') return 0
    if (message.role === 'assistant') return 1
    return 2
  }

  const normalizeConversationMessages = (items: MessageRecord[]) =>
    [...items].sort((a, b) => {
      const timeDiff = getMessageSortTime(a) - getMessageSortTime(b)
      if (timeDiff !== 0) return timeDiff

      const roleDiff = getMessageRoleOrder(a) - getMessageRoleOrder(b)
      if (roleDiff !== 0) return roleDiff

      return String(a.id || '').localeCompare(String(b.id || ''))
    })

  const replaceConversationMessages = (conversationId: string, items: MessageRecord[]) => {
    const incomingItems = normalizeConversationMessages(items)
    setMessagesByConversation((state) => {
      const currentItems = state[conversationId] ?? []
      const normalizedItems = incomingItems.map((nextItem) => {
        if (nextItem.role !== 'assistant') return nextItem
        const currentItem = currentItems.find((item) => item.id === nextItem.id && item.role === 'assistant')
        const currentMeta = (currentItem?.meta || {}) as Record<string, unknown>
        const nextMeta = (nextItem.meta || {}) as Record<string, unknown>
        if (
          Object.prototype.hasOwnProperty.call(nextMeta, 'event_timeline') ||
          !Object.prototype.hasOwnProperty.call(currentMeta, 'event_timeline')
        ) {
          return nextItem
        }
        return {
          ...nextItem,
          meta: {
            ...(nextItem.meta || {}),
            tool_status: currentMeta.tool_status,
            event_timeline: currentMeta.event_timeline,
          },
        }
      })
      const currentLast = currentItems[currentItems.length - 1]
      const nextLast = normalizedItems[normalizedItems.length - 1]
      const currentLastId = String(currentLast?.id || '')
      const nextLastId = String(nextLast?.id || '')

      const isLocalAssistant =
        currentLastId.startsWith('local-assistant-') ||
        currentLastId.startsWith('local-edit-assistant-') ||
        currentLastId.startsWith('local-regenerate-assistant-') ||
        currentLast?.meta?.restoring_generation === true

      const currentCreatedAt = Date.parse(currentLast?.created_at || '')
      const nextCreatedAt = Date.parse(nextLast?.created_at || '')

      const nextLastMeta = nextLast?.meta || {}
      const nextLastHasFinalAssistantSnapshot =
        nextLast?.role === 'assistant' &&
        (
          Object.prototype.hasOwnProperty.call(nextLastMeta, 'tools_used') ||
          Object.prototype.hasOwnProperty.call(nextLastMeta, 'injected_memories') ||
          Object.prototype.hasOwnProperty.call(nextLastMeta, 'injected_memory_count') ||
          Object.prototype.hasOwnProperty.call(nextLastMeta, 'stream_status')
        )

      const isSameRegeneratingAssistant =
        currentLast?.meta?.restoring_generation === true &&
        nextLast?.role === 'assistant' &&
        nextLastId === currentLastId &&
        !nextLastHasFinalAssistantSnapshot

      const isStaleEditAssistantSnapshot =
        currentLastId.startsWith('local-edit-assistant-') &&
        nextLast?.role === 'assistant' &&
        Number.isFinite(currentCreatedAt) &&
        Number.isFinite(nextCreatedAt) &&
        nextCreatedAt < currentCreatedAt

      const shouldKeepLocalAssistant =
        currentLast?.role === 'assistant' &&
        isLocalAssistant &&
        (
          nextLast?.role !== 'assistant' ||
          isSameRegeneratingAssistant ||
          isStaleEditAssistantSnapshot
        )

      if (!shouldKeepLocalAssistant) {
        return {
          ...state,
          [conversationId]: normalizedItems,
        }
      }

      if (isSameRegeneratingAssistant) {
        return {
          ...state,
          [conversationId]: items.map((item) => nextLastId === String(item.id || '') ? currentLast : item),
        }
      }

      if (isStaleEditAssistantSnapshot) {
        return {
          ...state,
          [conversationId]: [...items.slice(0, -1), currentLast],
        }
      }

      return {
        ...state,
        [conversationId]: [...items, currentLast],
      }
    })
  }

  // 点击压缩分界：展开则(必要时)懒加载那段历史并显示，再点收起。拉取失败就不展开。
  const toggleCompressedSegment = async (summaryId: string) => {
    const conversationId = activeConversationId
    if (!conversationId) return
    const willExpand = !expandedSegments.has(summaryId)
    if (willExpand && !segmentMessages[summaryId] && !segmentLoading.has(summaryId)) {
      setSegmentLoading((prev) => { const next = new Set(prev); next.add(summaryId); return next })
      try {
        const items = await getConversationMessageSegment(conversationId, summaryId)
        setSegmentMessages((prev) => ({ ...prev, [summaryId]: items }))
      } catch (error) {
        console.error(error)
        setSegmentLoading((prev) => { const next = new Set(prev); next.delete(summaryId); return next })
        return
      }
      setSegmentLoading((prev) => { const next = new Set(prev); next.delete(summaryId); return next })
    }
    // 记录切换前分界在视口里的位置，DOM 更新后由 useLayoutEffect 补偿 scrollTop，让分界稳在原位。
    const anchorEl = chatScrollRef.current?.querySelector(`[data-message-id="${summaryId}"]`) as HTMLElement | null
    if (anchorEl) pendingSegmentAnchorRef.current = { id: summaryId, top: anchorEl.getBoundingClientRect().top }
    setExpandedSegments((prev) => {
      const next = new Set(prev)
      if (next.has(summaryId)) next.delete(summaryId)
      else next.add(summaryId)
      return next
    })
  }

  // 展开/折叠后把那条分界锚回原视口位置：DOM 变更后(paint 前)按分界位移补偿 scrollTop，避免跳到顶/底。
  useLayoutEffect(() => {
    const anchor = pendingSegmentAnchorRef.current
    if (!anchor) return
    pendingSegmentAnchorRef.current = null
    const scroller = chatScrollRef.current
    const el = scroller?.querySelector(`[data-message-id="${anchor.id}"]`) as HTMLElement | null
    if (!scroller || !el) return
    const delta = el.getBoundingClientRect().top - anchor.top
    if (delta !== 0) {
      // 标记为程序滚动，让 updateChatScrollState 忽略这次、不误改自动跟随状态。
      programmaticScrollRef.current = true
      scroller.scrollTop += delta
    }
  }, [expandedSegments, segmentMessages])

  const normalizeEventTimelineForRender = (timeline: Array<{t: string, [key: string]: unknown}> | undefined) => {
    if (!timeline || timeline.length === 0) return []
    const finalToolKeys = new Set(
      timeline
        .filter((node) => node.t === 'tool' && (node.status === 'done' || node.status === 'error'))
        .map((node) => `${String(node.round ?? '')}:${String(node.tool ?? '')}`),
    )
    return timeline.filter((node) => {
      if (node.t !== 'tool' || node.status !== 'start') return true
      return !finalToolKeys.has(`${String(node.round ?? '')}:${String(node.tool ?? '')}`)
    })
  }

  // 展开压缩分界后，渲染那段历史消息(只读：无编辑/重生成按钮，因为是已折叠的旧对话)。
  const renderCompressedHistoryMessage = (message: MessageRecord) => {
    if (message.role === 'user') {
      return (
        <article className="chat-message chat-message-user chat-message-collapsed-history" data-message-id={message.id} key={`seg-${message.id}`}>
          {renderUserMessageAttachments(message, () => {})}
          <div className="user-message-line">
            <CollapsibleBubble content={message.content} />
          </div>
        </article>
      )
    }
    const reasoningContent = String(((message.meta || {}) as { reasoning_content?: string }).reasoning_content ?? '').trim()
    const rawTimeline = ((message.meta || {}) as Record<string, unknown>).event_timeline as Array<{t: string, [key: string]: unknown}> | undefined
    const timelineHasReasoning = Array.isArray(rawTimeline) && rawTimeline.some((node) => node && node.t === 'reasoning')
    const timeline = normalizeEventTimelineForRender(rawTimeline)
    return (
      <article className="chat-message chat-message-assistant chat-message-collapsed-history" data-message-id={message.id} key={`seg-${message.id}`}>
        {reasoningContent && !timelineHasReasoning && (
          <div className="message-disclosure-row">
            <details className="message-reasoning">
              <summary><Lightbulb size={14} /> <span>Sora's Thinking</span></summary>
              <div>{reasoningContent}</div>
            </details>
          </div>
        )}
        {timeline && timeline.length > 0
          ? timeline.map((node, i) =>
              node.t === 'text'
                ? <span key={`seg-tl-${i}`}>{renderMessageContent(node.text as string)}</span>
                : node.t === 'reasoning'
                  ? (
                    <div className="message-disclosure-row" key={`seg-tl-${i}`}>
                      <details className="message-reasoning">
                        <summary><Lightbulb size={14} /> <span>Sora's Thinking</span></summary>
                        <div>{node.text as string}</div>
                      </details>
                    </div>
                  )
                  : <ToolCard key={`seg-tl-${i}`} tool={node.tool as string} status={node.status as 'start' | 'done' | 'error'} label={node.label as string} count={node.count as number | null} returnedCount={node.returned_count as number | null} />
            )
          : renderMessageContent(message.content)}
        {(() => {
          const _rawTl2 = ((message.meta || {}) as Record<string, unknown>).event_timeline as Array<{t: string, [key: string]: unknown}> | undefined
          const _files2 = (Array.isArray(_rawTl2) ? _rawTl2 : []).filter((n) => n && n.t === 'tool' && n.tool === 'create_file' && n.status === 'done' && n.filename).filter((n) => {
            // 阶段5：同一 artifact_id 只在最后出现的消息里显示，跨 artifact_id 独立不干扰
            const _artId = n.artifact_id as string | undefined
            if (!_artId) return true
            const _lastMsgId = lastMsgIdOfArtifact.get(_artId)
            if (!_lastMsgId) return true
            return _lastMsgId === message.id
          })
          if (!_files2.length) return null
          return (
            <div className="artifact-card-list">
              {_files2.map((n, i) => {
                const artifactId = (n.artifact_id as string | undefined) ?? null
                const latest = artifactId ? artifactsById[artifactId] : undefined
                const fname = latest?.filename ?? (n.filename as string)
                const dl = latest?.download_url ?? (n.download_url as string | null)
                const ext = latest?.extension ?? (n.extension as string | undefined) ?? ''
                const ver = latest?.version ?? (n.version as number | undefined) ?? 1
                const wc = latest?.word_count ?? (n.word_count as number | undefined) ?? 0
                const lc = latest?.line_count ?? (n.line_count as number | undefined) ?? 0
                const upd = latest?.updated_at ?? null
                return (
                  <ArtifactCard key={`seg-art-${i}`} artifactId={artifactId} filename={fname} extension={ext} version={ver} wordCount={wc} lineCount={lc} downloadUrl={dl} updatedAt={upd} onOpen={() => { const _conv = conversations.find((c) => c.id === activeConversationId); setOpenArtifact({ artifactId, filename: fname, downloadUrl: dl, inProject: Boolean(_conv?.projectId) }); setArtifactPanelWidth(480); openArtifactPanel('canvas') }} />
                )
              })}
            </div>
          )
        })()}
      </article>
    )
  }


  const updateConversationMessages = (
    conversationId: string,
    updater: (items: MessageRecord[]) => MessageRecord[],
  ) => {
    setMessagesByConversation((state) => ({
      ...state,
      [conversationId]: updater(state[conversationId] ?? []),
    }))
  }

  const clearConversationMessages = (conversationId: string) => {
    setMessagesByConversation((state) => {
      if (!state[conversationId]) return state
      const next = { ...state }
      delete next[conversationId]
      return next
    })
  }

  const markAssistantBackgroundGenerating = (conversationId: string, messageId: string) => {
    updateConversationMessages(conversationId, (items) =>
      items.map((message) =>
        message.id === messageId && message.role === 'assistant'
          ? {
              ...message,
              meta: {
                ...(message.meta || {}),
                restoring_generation: true,
                background_generating: true,
              },
            }
          : message,
      ),
    )
  }

  const refreshConversationMessagesWithRetries = async (conversationId: string) => {
    const delays = [600, 1500, 3000, 6000]
    for (const delay of delays) {
      await new Promise(resolve => window.setTimeout(resolve, delay))
      try {
        const freshMessages = await getConversationMessages(conversationId, { collapse: true })
        const hasAssistant = freshMessages.some((message) => message.role === 'assistant')
        if (freshMessages.length > 0 && hasAssistant) {
          replaceConversationMessages(conversationId, freshMessages)
          return true
        }
      } catch (error) {
        console.error(error)
      }
    }
    return false
  }

  const setConversationSending = (conversationId: string, sending: boolean) => {
    setChatSendingByConversation((state) => {
      if (!sending) {
        const next = { ...state }
        delete next[conversationId]
        return next
      }
      return { ...state, [conversationId]: true }
    })
  }

  useEffect(() => {
    let cancelled = false

    Promise.allSettled([
      getMemories(null, 'all'),
      getAppSettings(),
    ]).then(([memoryResult, settingsResult]) => {
      if (cancelled) return

      const memories = memoryResult.status === 'fulfilled' ? memoryResult.value : []
      const activeMemories = memories.filter(isActiveMemoryRecord).length

      const settings = settingsResult.status === 'fulfilled' ? settingsResult.value : {}
      const theme = settings.appearance_theme || settings.theme || 'Serif light'
      const momentEnabled = settings.proactive_enabled !== 'false'

      setWelcomeStats({
        moment: momentEnabled ? 'updated' : 'unauthorized',
        memory: `${activeMemories} active`,
        theme,
      })
    }).catch((error) => console.error(error))

    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    if (!syncVersions?.settings) return
    let cancelled = false

    getAppSettings()
      .then((settings) => {
        if (cancelled) return
        setWelcomeStats((current) => ({
          ...current,
          moment: settings.proactive_enabled !== 'false' ? 'updated' : 'unauthorized',
        }))
      })
      .catch((error) => console.error(error))

    return () => {
      cancelled = true
    }
  }, [syncVersions?.settings])

  useEffect(() => {
    let cancelled = false

    if (!activeProject || activeProject === 'daily') {
      setProjectWelcomeMemoryCount(null)
      return () => {
        cancelled = true
      }
    }

    setProjectWelcomeMemoryCount(null)

    getMemories(activeProject, 'project')
      .then((memories) => {
        if (!cancelled) {
          setProjectWelcomeMemoryCount(memories.filter(isActiveMemoryRecord).length)
        }
      })
      .catch((error) => {
        console.error(error)
        if (!cancelled) {
          setProjectWelcomeMemoryCount(null)
        }
      })

    return () => {
      cancelled = true
    }
  }, [activeProject])


  useEffect(() => {
    let cancelled = false
    let refreshing = false

    const refreshWelcomeMemoryCounts = async () => {
      if (cancelled) return
      if (refreshing) return

      refreshing = true
      try {
        const memories = await getMemories(null, 'all')
        if (!cancelled) {
          setWelcomeStats((stats) => ({
            ...stats,
            memory: `${memories.filter(isActiveMemoryRecord).length} active`,
          }))
        }

        if (activeProject && activeProject !== 'daily') {
          const projectMemories = await getMemories(activeProject, 'project')
          if (!cancelled) {
            setProjectWelcomeMemoryCount(projectMemories.filter(isActiveMemoryRecord).length)
          }
        }
      } catch (error) {
        console.error(error)
      } finally {
        refreshing = false
      }
    }

    if (syncVersions?.memories) refreshWelcomeMemoryCounts()

    return () => {
      cancelled = true
    }
  }, [activeProject, syncVersions?.memories])

  const messages = useMemo(
    () => getConversationMessagesState(activeConversationId),
    [activeConversationId, messagesByConversation],
  )

  // 选择卡片(ask_choice) v4：本地累积的用户答案（每张卡一个字符串），全部答完后一次性组合发送
  const [choicePendingAnswers, setChoicePendingAnswers] = useState<string[]>([])
  const [inlineChoiceAnswers, setInlineChoiceAnswers] = useState<Record<string, string[]>>({})

  // 阶段5：扫可见消息 event_timeline 收集 artifact 信息
  // visibleArtifactIds：顶栏数量/列表面板过滤用
  // lastMsgIdOfArtifact：每个 artifact_id 最后出现的消息 id；对话流卡片只在"最后出现"的消息里显示
  //   （替代原来依赖 n.version 字段的过滤——老消息 timeline 里字段缺失时会误伤跨 artifact 的卡片）
  const visibleArtifactIds = useMemo(() => {
    const s = new Set<string>()
    for (const m of messages) {
      const tl = ((m.meta || {}) as Record<string, unknown>).event_timeline
      if (!Array.isArray(tl)) continue
      for (const n of tl) {
        const nn = n as Record<string, unknown>
        if (nn && nn.t === 'tool' && nn.tool === 'create_file' && nn.status === 'done' && typeof nn.artifact_id === 'string') {
          s.add(nn.artifact_id)
        }
      }
    }
    return s
  }, [messages])

  const lastMsgIdOfArtifact = useMemo(() => {
    const map = new Map<string, string>()
    for (const m of messages) {
      const tl = ((m.meta || {}) as Record<string, unknown>).event_timeline
      if (!Array.isArray(tl)) continue
      for (const n of tl) {
        const nn = n as Record<string, unknown>
        if (nn && nn.t === 'tool' && nn.tool === 'create_file' && nn.status === 'done' && typeof nn.artifact_id === 'string') {
          map.set(nn.artifact_id, m.id)
        }
      }
    }
    return map
  }, [messages])

  // 选择卡片(ask_choice) v4：单张点即发 + 本地累积
  // 收集：找最后一条 assistant 消息里所有 ask_choice done 节点作为 items（本次批次的全部卡片）
  // 显示：items[choicePendingAnswers.length] 是当前 pending 那张（用户点即发累积到 answers 后 index 前进）
  // 组合发送：当"流式结束 + answers 数 >= items 数"时，一次性 sendCurrentMessage（见下方 useEffect）
  const currentChoiceItems = useMemo(() => {
    if (!messages.length) return []
    let lastAssistantIdx = -1
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].role === 'assistant') { lastAssistantIdx = i; break }
      if (messages[i].role === 'user') return []
    }
    if (lastAssistantIdx < 0) return []
    for (let i = lastAssistantIdx + 1; i < messages.length; i += 1) {
      if (messages[i].role === 'user') return []
    }
    const m = messages[lastAssistantIdx]
    if (readInlinePendingChoice(m)) return []
    const tl = ((m.meta || {}) as Record<string, unknown>).event_timeline
    if (!Array.isArray(tl)) return []
    const items: Array<{ id: string; question: string; options: string[]; multi: boolean }> = []
    ;(tl as Array<Record<string, unknown>>).forEach((n, i) => {
      if (n && n.t === 'tool' && n.tool === 'ask_choice' && n.status === 'done') {
        const opts = ((n.options as string[]) ?? []).filter((o) => typeof o === 'string')
        if ((n.question as string) && opts.length >= 2) {
          items.push({
            id: `${m.id}-${i}`,
            question: (n.question as string) ?? '',
            options: opts,
            multi: Boolean(n.multi),
          })
        }
      }
    })
    return items
  }, [messages])

  const currentPendingChoice = useMemo(() => {
    if (currentChoiceItems.length === 0) return null
    if (choicePendingAnswers.length >= currentChoiceItems.length) return null
    return currentChoiceItems[choicePendingAnswers.length]
  }, [currentChoiceItems, choicePendingAnswers])

  const activeInlineChoiceMessage = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const message = messages[index]
      if (message.role !== 'assistant') continue
      const pendingChoice = readInlinePendingChoice(message)
      if (pendingChoice?.status === 'pending' || pendingChoice?.status === 'resuming') return message
    }
    return null
  }, [messages])
  const hasActiveInlineChoice = Boolean(activeInlineChoiceMessage)
  const activeInlinePendingChoice = activeInlineChoiceMessage
    ? readInlinePendingChoice(activeInlineChoiceMessage)
    : null
  const activeInlineAnswers = activeInlineChoiceMessage
    ? inlineChoiceAnswers[activeInlineChoiceMessage.id] || []
    : []
  const currentInlinePendingChoice = activeInlinePendingChoice?.status === 'pending'
    ? activeInlinePendingChoice.choices[activeInlineAnswers.length] || null
    : null
  const inlineChoiceRenderKey = activeInlineChoiceMessage
    ? `${activeInlineChoiceMessage.id}:${readInlinePendingChoice(activeInlineChoiceMessage)?.status}:${(inlineChoiceAnswers[activeInlineChoiceMessage.id] || []).length}`
    : ''
  const choiceCardLayoutKey = currentInlinePendingChoice
    ? inlineChoiceRenderKey
    : currentPendingChoice?.id || ''

  useEffect(() => {
    if (!inlineChoiceRenderKey || !shouldAutoFollowScrollRef.current) return
    window.requestAnimationFrame(() => scrollChatToBottom('smooth'))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inlineChoiceRenderKey])

  // ③ ChoiceCard 弹出时，如果正在跟随流末尾则平滑滚到底（避免流被卡片遮住）
  useEffect(() => {
    if (!currentPendingChoice) return
    if (shouldAutoFollowScrollRef.current) {
      window.requestAnimationFrame(() => scrollChatToBottom('smooth'))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentPendingChoice])

  // ③b 手机端 composer-wrap 是 fixed 叠在底部（App.css 8587 附近），高度变化 chat-scroll 感知不到。
  // 【只在 ChoiceCard 弹出时】把"composer-wrap 顶部到屏幕底部的距离"写进 CSS 变量 --composer-h，
  // 让 chat-thread padding-bottom 精确等于这个距离，最后消息底部对齐卡片顶部。
  // 无卡片时清除变量→CSS fallback 18px→跟老代码/capacitor 视觉完全一致。
  useEffect(() => {
    const el = composerWrapRef.current
    if (!el) return
    const update = () => {
      if (!choiceCardLayoutKey) {
        document.documentElement.style.removeProperty('--composer-h')
        return
      }
      // v4：闭环修正——直接测最后消息底部到卡片顶的实际 gap，一次修正 padding 到目标呼吸值。
      // 前几版从 composer-wrap top / card top 反推 padding，都因 chat-thread 内不可见偏移量算不准。
      // 直接测实际 gap 最简单：目标呼吸 12px，测出真实 gap - 12 = 需要调整的 padding delta。
      const scrollEl = chatScrollRef.current
      if (!scrollEl) return
      const cardEl = el.querySelector('.choice-card') as HTMLElement | null
      if (!cardEl) {
        // 卡片还没渲染完（进入 pending 瞬间），先用 composer-wrap top 兜个底
        const composerTop = el.getBoundingClientRect().top
        const scrollBottom = scrollEl.getBoundingClientRect().bottom
        document.documentElement.style.setProperty('--composer-h', `${Math.round(Math.max(0, scrollBottom - composerTop))}px`)
        return
      }
      const msgs = scrollEl.querySelectorAll('.chat-thread > .chat-message')
      const lastMsg = msgs[msgs.length - 1] as HTMLElement | undefined
      if (!lastMsg) return
      const threadEl = scrollEl.querySelector('.chat-thread') as HTMLElement | null
      if (!threadEl) return
      const targetGap = 18
      // v6：加"必须在底部"守卫。
      // v5 公式基于"滚到底"不变量（lastMsgBot + padding = threadBottom）。
      // 用户不在底部时 lastMsgBot 视口 y 巨大（在视口外远处），公式算出天文数字 padding，
      // chat-thread 变很长 → 无限滑动 + 追不上流式底部（观察到的现象）。
      const distToBottom = scrollEl.scrollHeight - scrollEl.clientHeight - scrollEl.scrollTop
      if (distToBottom > 10) {
        if (shouldAutoFollowScrollRef.current) {
          // auto-follow 开着：强制滚到底再测量
          scrollEl.scrollTop = scrollEl.scrollHeight
          void scrollEl.offsetHeight
        } else {
          // 用户手动上滑了：用兜底几何（不精确但不发散）
          const composerTop = el.getBoundingClientRect().top
          const scrollBottom = scrollEl.getBoundingClientRect().bottom
          document.documentElement.style.setProperty('--composer-h', `${Math.round(Math.max(0, scrollBottom - composerTop))}px`)
          return
        }
      }
      // 在底部：用精确公式（不变量成立）
      const currentPadding = parseFloat(getComputedStyle(threadEl).paddingBottom) || 0
      const cardTop = cardEl.getBoundingClientRect().top
      const lastMsgBot = lastMsg.getBoundingClientRect().bottom
      const newPadding = Math.max(0, lastMsgBot + currentPadding - cardTop + targetGap)
      document.documentElement.style.setProperty('--composer-h', `${Math.round(newPadding)}px`)
    }
    update()
    let ro: ResizeObserver | null = null
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(update)
      ro.observe(el)
    }
    window.addEventListener('resize', update)
    return () => {
      ro?.disconnect()
      window.removeEventListener('resize', update)
    }
  }, [choiceCardLayoutKey])

  // 预览栏覆盖模式：页面宽度 - 预览栏 < 阈值 → 覆盖模式（否则 flex 展开）
  const artifactPanelOverlayMode = useMemo(() => {
    if (!artifactPanelOpen) return false
    // v6：预览栏覆盖 = 聊天区剩余小于安全宽度（同时避免顶栏 4 按钮挤压）
    return windowWidth - artifactPanelWidth < CHAT_SAFE_MIN
  }, [windowWidth, artifactPanelOpen, artifactPanelWidth])
  // C3: readerDrawer 基础 state (放这里是因为 sidebarOverlayMode 需要感知 drawer push 占用)
  const [readerDrawerOpen, setReaderDrawerOpen] = useState<boolean>(false)
  const [readerDrawerWidth, setReaderDrawerWidth] = useState<number>(() => {
    if (typeof window === 'undefined') return 400
    const v = parseInt(window.localStorage.getItem('reader-drawer-width') || '400', 10)
    return Number.isFinite(v) && v >= 320 ? Math.min(800, v) : 400
  })
  const readerDrawerOverlayMode = useMemo(() => {
    if (!readerDrawerOpen) return false
    if (windowWidth < LAYOUT_OVERLAY_WIDTH) return true
    return windowWidth - readerDrawerWidth < CHAT_SAFE_MIN
  }, [windowWidth, readerDrawerWidth, readerDrawerOpen])
  // 侧栏覆盖模式：侧栏开 && 剩余(减去 flex 态的预览栏) < 阈值 → 覆盖模式
  const sidebarOverlayMode = useMemo(() => {
    if (!sidebarOpen) return false
    // v5：小宽度绝对断点 或 三栏挤压聊天区 → 覆盖
    if (windowWidth < LAYOUT_OVERLAY_WIDTH) return true
    const panelFlex = artifactPanelOpen && !artifactPanelOverlayMode
    const drawerFlex = readerDrawerOpen && !readerDrawerOverlayMode
    const remaining = windowWidth - sidebarWidth - (panelFlex ? artifactPanelWidth : 0) - (drawerFlex ? readerDrawerWidth : 0)
    return remaining < CHAT_SAFE_MIN
  }, [windowWidth, sidebarOpen, sidebarWidth, artifactPanelOpen, artifactPanelWidth, artifactPanelOverlayMode, readerDrawerOpen, readerDrawerOverlayMode, readerDrawerWidth])
  // v3: 预览栏 open/close helper（含动画类切换 + 联动关侧栏）
  const openArtifactPanel = (mode?: 'list' | 'canvas') => {
    if (mode) setArtifactPanelMode(mode)
    setArtifactPanelOpen(true)
    setArtifactPanelClosing(false)
    setArtifactPanelOpening(true)
    requestAnimationFrame(() => {
      requestAnimationFrame(() => setArtifactPanelOpening(false))
    })
    // v7：任何情况打开预览栏都先关侧栏一次
    if (sidebarOpen) closeSidebarAnimated()
  }
  const closeArtifactPanel = () => {
    if (!artifactPanelOpen && !artifactPanelClosing) return
    setArtifactPanelClosing(true)
    setArtifactPanelOpening(false)
    window.setTimeout(() => {
      setArtifactPanelOpen(false)
      setArtifactPanelClosing(false)
      setOpenArtifact(null)
    }, 220)
  }
  const toggleArtifactPanel = () => {
    if (artifactPanelClosing) return
    if (artifactPanelOpen) closeArtifactPanel()
    else openArtifactPanel('list')
  }

  // v9：拉窗口从 >=900 缩到 <900 那一刻，自动关一次侧栏
  const prevWindowWidthRef = useRef<number>(windowWidth)
  useEffect(() => {
    const prev = prevWindowWidthRef.current
    prevWindowWidthRef.current = windowWidth
    if (prev >= LAYOUT_OVERLAY_WIDTH && windowWidth < LAYOUT_OVERLAY_WIDTH && sidebarOpen) {
      closeSidebarAnimated()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [windowWidth])

  // C3 Step 1f (fix): 用"纯挤压信号"替代监听 sidebarOverlayMode。
  // 原写法有死循环：sidebarOverlayMode 定义里 !sidebarOpen return false，
  // 关侧栏后信号回落 false，用户重开侧栏又让信号变 true，effect 再关一次。
  // 改用不依赖 sidebarOpen 的挤压信号 + ref 读 sidebarOpen（不放依赖数组）。
  const sidebarOpenRef = useRef(sidebarOpen)
  useEffect(() => { sidebarOpenRef.current = sidebarOpen }, [sidebarOpen])
  const prevSidebarSqueezedRef = useRef<boolean>(false)
  useEffect(() => {
    // 窗口 <900 由 v9 兜底管，这里只管挤压场景
    if (windowWidth < LAYOUT_OVERLAY_WIDTH) {
      prevSidebarSqueezedRef.current = true
      return
    }
    const panelFlex = artifactPanelOpen && !artifactPanelOverlayMode
    const drawerFlex = readerDrawerOpen && !readerDrawerOverlayMode
    const remaining = windowWidth - sidebarWidth
      - (panelFlex ? artifactPanelWidth : 0)
      - (drawerFlex ? readerDrawerWidth : 0)
    const isSqueezed = remaining < CHAT_SAFE_MIN
    const prev = prevSidebarSqueezedRef.current
    prevSidebarSqueezedRef.current = isSqueezed
    if (!prev && isSqueezed && sidebarOpenRef.current) {
      closeSidebarAnimated()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [windowWidth, sidebarWidth, artifactPanelOpen, artifactPanelWidth, artifactPanelOverlayMode, readerDrawerOpen, readerDrawerOverlayMode, readerDrawerWidth])

  const activeProjectName = useMemo(() => {
    if (!activeProject || activeProject === 'daily') return ''
    return projects.find((project) => project.id === activeProject)?.name || ''
  }, [activeProject, projects])

  // 选择卡片 v4：当"流式结束 + 用户已答完当前批次所有卡片"时组合成一条 user 消息发送
  // 注：这里用 chatSendingByConversation[activeConversationId] 而不是 chatSending，因为
  // chatSending 是更下方 useMemo 声明的、这里读会 TDZ；两者语义等价（当前会话是否流式中）。
  useEffect(() => {
    const sendingNow = Boolean(chatSendingByConversation[activeConversationId])
    if (sendingNow) return
    if (choicePendingAnswers.length === 0) return
    if (currentChoiceItems.length === 0) return
    if (choicePendingAnswers.length < currentChoiceItems.length) return
    const parts: string[] = []
    currentChoiceItems.forEach((it, i) => {
      const ans = choicePendingAnswers[i]
      if (!ans) return
      if (currentChoiceItems.length > 1) {
        parts.push(`关于「${it.question}」：${ans}`)
      } else {
        parts.push(ans)
      }
    })
    if (parts.length === 0) return
    const combined = parts.join('\n\n')
    setChoicePendingAnswers([])
    sendCurrentMessage(combined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatSendingByConversation, activeConversationId, choicePendingAnswers, currentChoiceItems])

  // 切会话时清空累积答案，避免跨会话串扰
  useEffect(() => {
    setChoicePendingAnswers([])
  }, [activeConversationId])

  useEffect(() => {
    setMobileProjectBannerOpen(false)
  }, [activeProject, activeProjectName])

  useEffect(() => {
    if (!mobileProjectBannerOpen) return

    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target
      if (!(target instanceof HTMLElement)) return
      if (target.closest('.mobile-project-context-button')) return
      if (target.closest('.mobile-project-context-banner')) return
      setMobileProjectBannerOpen(false)
    }

    document.addEventListener('pointerdown', handlePointerDown)
    return () => document.removeEventListener('pointerdown', handlePointerDown)
  }, [mobileProjectBannerOpen])




  useEffect(() => {
    messagesByConversationRef.current = messagesByConversation
  }, [messagesByConversation])

  const shouldPreserveLocalAssistantSnapshot = (conversationId: string, freshMessages: MessageRecord[]) => {
    const cachedMessages = messagesByConversationRef.current[conversationId] ?? []
    const cachedLast = cachedMessages[cachedMessages.length - 1]
    const freshHasAssistant = freshMessages.some((message) => message.role === 'assistant')

    return cachedLast?.role === 'assistant' && !freshHasAssistant
  }

  const chatSending = useMemo(
    () => Boolean(activeConversationId && chatSendingByConversation[activeConversationId]),
    [activeConversationId, chatSendingByConversation],
  )

  useEffect(() => {
    let cancelled = false

    getApiConfig()
      .then((config) => {
        if (!cancelled) setTopApiConfig(config)
      })
      .catch((error) => console.error(error))

    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    let syncing = false

    const refreshApiConfig = async () => {
      if (cancelled) return
      if (syncing) return

      syncing = true
      try {
        const config = await getApiConfig()
        if (!cancelled) setTopApiConfig(config)
      } catch (error) {
        console.error(error)
      } finally {
        syncing = false
      }
    }

    if (syncVersions?.settings) refreshApiConfig()
    window.addEventListener('sora-api-config-updated', refreshApiConfig)

    return () => {
      cancelled = true
      window.removeEventListener('sora-api-config-updated', refreshApiConfig)
    }
  }, [syncVersions?.settings])



  useEffect(() => {
    if (!sourceMenuMessageId) return

    const closeSourceMenu = (event: PointerEvent) => {
      const target = event.target
      if (target instanceof Element && target.closest('.message-source-action')) return
      setSourceMenuMessageId(null)
    }

    document.addEventListener('pointerdown', closeSourceMenu)
    return () => document.removeEventListener('pointerdown', closeSourceMenu)
  }, [sourceMenuMessageId])

  useEffect(() => {
    if (!toolsOpen) return

    const handlePointerDown = (event: PointerEvent) => {
      if (!toolsRef.current) return
      if (!toolsRef.current.contains(event.target as Node)) {
        setToolsOpen(false)
      }
    }

    document.addEventListener('pointerdown', handlePointerDown)
    return () => document.removeEventListener('pointerdown', handlePointerDown)
  }, [toolsOpen])

  useEffect(() => {
    if (!modelMenuOpen) return

    const handlePointerDown = (event: PointerEvent) => {
      if (!modelMenuRef.current) return
      if (!modelMenuRef.current.contains(event.target as Node)) {
        setModelMenuOpen(false)
      }
    }

    document.addEventListener('pointerdown', handlePointerDown)
    return () => document.removeEventListener('pointerdown', handlePointerDown)
  }, [modelMenuOpen])

  useEffect(() => {
    let cancelled = false

    async function loadWorkspaceData() {
      try {
        const backendProjects = await getProjects()
        const backendConversations = await getAllConversations(backendProjects)

        if (cancelled) return

        const nextProjects: Project[] = backendProjects.map((project) => ({
          id: project.id as ProjectId,
          name: project.name || 'Untitled project',
          description: project.description && project.description !== 'Project workspace' ? project.description : '',
          system_prompt: project.system_prompt || '',
          meta: project.meta || {},
          created_at: project.created_at || null,
        }))

        const nextConversations: Conversation[] = backendConversations
          .filter((conversation) => !deletedConversationIdsRef.current.has(conversation.id))
          .map((conversation) => ({
            id: conversation.id,
            projectId: (conversation.project_id ?? null) as ProjectId | null,
            title: conversation.title || 'Untitled chat',
            lastMessage: conversation.summary || conversation.carryover_context || 'No summary yet',
            createdAt: conversation.created_at || null,
            updatedAt: conversation.updated_at || null,
            archived: Boolean(conversation.archived),
            pinned: Boolean(conversation.pinned),
          }))

        setProjects(nextProjects)
        setConversations((currentItems) => {
          const backendIds = new Set(nextConversations.map((conversation) => conversation.id))
          const protectedIds = new Set<string>()
          const pendingId = pendingLocalConversationRef.current
          if (pendingId) protectedIds.add(pendingId)

          for (const id of Array.from(recentLocalConversationIdsRef.current)) {
            if (backendIds.has(id)) {
              recentLocalConversationIdsRef.current.delete(id)
            } else {
              protectedIds.add(id)
            }
          }

          const protectedConversations = currentItems.filter(
            (conversation) => protectedIds.has(conversation.id) && !backendIds.has(conversation.id),
          )

          return [...protectedConversations, ...nextConversations]
        })

        const pinnedProjectIds = sortProjectsForSidebar(nextProjects)
          .filter((project) => isProjectPinned(project))
          .map((project) => project.id)

        setExpandedProjects(pinnedProjectIds)

        if (deletedConversationIdsRef.current.has(activeConversationId)) {
          setActiveConversationId(DRAFT_CONVERSATION_ID)
        } else if (nextConversations.length > 0) {
          setActiveConversationId((current) =>
            deletedConversationIdsRef.current.has(current)
              ? DRAFT_CONVERSATION_ID
              : current === DRAFT_CONVERSATION_ID
              ? current
              : current && nextConversations.some((conversation) => conversation.id === current)
                ? current
                : nextConversations[0].id,
          )
        }

        setBackendLoadError(null)
      } catch (error) {
        if (!cancelled) {
          setBackendLoadError(error instanceof Error ? error.message : 'Backend load failed')
        }
      }
    }

    loadWorkspaceData()

    return () => {
      cancelled = true
    }
  }, [])

  const refreshConversationList = async () => {
    const backendProjects = await getProjects()
    const backendConversations = await getAllConversations(backendProjects)

    const nextProjects: Project[] = backendProjects.map((project) => ({
      id: project.id as ProjectId,
      name: project.name || 'Untitled project',
      description: project.description && project.description !== 'Project workspace' ? project.description : '',
      system_prompt: project.system_prompt || '',
      meta: project.meta || {},
      created_at: project.created_at || null,
    }))

    const nextConversations: Conversation[] = backendConversations.map((conversation) => ({
      id: conversation.id,
      projectId: (conversation.project_id ?? null) as ProjectId | null,
      title: conversation.title || 'Untitled chat',
      lastMessage: conversation.summary || conversation.carryover_context || 'No summary yet',
      createdAt: conversation.created_at || null,
      updatedAt: conversation.updated_at || null,
      archived: Boolean(conversation.archived),
      pinned: Boolean(conversation.pinned),
    }))

    setProjects(nextProjects)
    setConversations((currentItems) => {
      const backendIds = new Set(nextConversations.map((conversation) => conversation.id))
      const protectedIds = new Set<string>()
      const pendingId = pendingLocalConversationRef.current
      if (pendingId) protectedIds.add(pendingId)

      for (const id of Array.from(recentLocalConversationIdsRef.current)) {
        if (backendIds.has(id)) {
          recentLocalConversationIdsRef.current.delete(id)
        } else {
          protectedIds.add(id)
        }
      }

      const protectedConversations = currentItems.filter(
        (conversation) => protectedIds.has(conversation.id) && !backendIds.has(conversation.id),
      )

      return [...protectedConversations, ...nextConversations]
    })

  }

  refreshConversationListRef.current = refreshConversationList

  const isMobileViewport = () => typeof window !== 'undefined' && window.innerWidth <= 840

  const formatMomentTime = (value?: string | null) => {
    if (!value) return ''
    try {
      return new Date(value).toLocaleString('zh-CN', {
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
      })
    } catch {
      return value
    }
  }

  const loadMoments = async () => {
    setMomentsLoading(true)
    setMomentsError('')
    try {
      const nextMoments = await getMoments({
        limit: 200,
        includeComments: !momentsArchiveMode,
        scope: momentScopeFilter === 'all' ? undefined : momentScopeFilter,
        projectId: momentScopeFilter === 'project' ? momentProjectFilter : null,
        sourceType: momentsArchiveMode || momentSourceFilter === 'all' ? null : momentSourceFilter,
        archived: momentsArchiveMode,
        query: momentSearchQuery.trim() || undefined,
      })
      setMoments((currentMoments) => {
        const nextById = new Map(nextMoments.map((moment) => [moment.id, moment]))
        const merged = nextMoments.map((moment) => {
          const current = currentMoments.find((item) => item.id === moment.id)
          if (!current) return moment

          const currentComments = current.comments || []
          const serverComments = moment.comments || []
          const shouldPreserveCurrentComments =
            momentBusyId === moment.id && currentComments.length >= serverComments.length

          const pendingComments = currentComments.filter((comment) =>
            String(comment.id || '').startsWith('local-comment-')
          )

          if (!shouldPreserveCurrentComments && pendingComments.length === 0) return moment

          const baseComments = shouldPreserveCurrentComments ? currentComments : serverComments
          const existingIds = new Set(baseComments.map((comment) => String(comment.id || '')))
          const comments = [
            ...baseComments,
            ...pendingComments.filter((comment) => !existingIds.has(String(comment.id || ''))),
          ]

          return {
            ...moment,
            comments,
            comment_count: Math.max(moment.comment_count || 0, comments.length),
          }
        })

        const pendingMoments = currentMoments.filter((moment) =>
          String(moment.id || '').startsWith('local-moment-') && !nextById.has(moment.id)
        )

        return [...pendingMoments, ...merged]
      })
    } catch (error) {
      console.error(error)
      setMomentsError(error instanceof Error ? error.message : 'Moments load failed')
    } finally {
      setMomentsLoading(false)
      momentsFirstLoadDoneRef.current = true
    }
  }

  const getMomentImages = (moment: MomentRecord): MomentImageRecord[] => {
    const images = moment.meta?.images
    return Array.isArray(images) ? images.filter((item): item is MomentImageRecord => Boolean(item && typeof item === 'object' && 'url' in item)) : []
  }

  const visibleMoments = useMemo(
    () => momentLockedOnly ? moments.filter((moment) => moment.locked) : moments,
    [moments, momentLockedOnly],
  )

  const getDefaultMomentComposerScope = () => {
    if (momentScopeFilter === 'project') {
      if (momentProjectFilter) return `project:${momentProjectFilter}`
      const firstProject = sortProjectsForSidebar(projects)[0]
      if (firstProject) return `project:${firstProject.id}`
    }
    return 'daily'
  }

  const getScopePickerLabel = (value: string) => {
    if (value === 'daily') return 'Daily'
    if (value.startsWith('project:')) {
      const projectId = value.slice('project:'.length)
      return projects.find((project) => project.id === projectId)?.name || 'Project'
    }
    return 'Daily'
  }

  const openMomentComposer = () => {
    setMomentComposerScope(getDefaultMomentComposerScope())
    setMomentComposerScopeOpen(false)
    setMomentComposerOpen(true)
  }

  const switchMomentsArchiveMode = (nextArchiveMode: boolean) => {
    setMoments([])
    setMomentsLoading(true)
    setMomentsError('')
    setMomentReplyOpen({})
    setMomentCommentsOpen({})
    setMomentExpandedIds([])
    setMomentOverflowIds([])
    setMomentsArchiveMode(nextArchiveMode)
  }

  const uploadMomentImageFiles = async (files: FileList | null | undefined) => {
    const selected = Array.from(files || []).filter((file) => file.type.startsWith('image/'))
    if (selected.length === 0) return

    setMomentImageUploading(true)
    setMomentsError('')
    try {
      for (const file of selected) {
        let shouldUpload = true
        setMomentImages((items) => {
          if (items.length >= 9) {
            shouldUpload = false
            return items
          }
          return items
        })
        if (!shouldUpload) break

        const result = await uploadMomentImage(file)
        setMomentImages((items) => [...items, result.image].slice(0, 9))
      }
    } catch (error) {
      console.error(error)
      setMomentsError(error instanceof Error ? error.message : 'Moment image upload failed')
    } finally {
      setMomentImageUploading(false)
      if (momentImageInputRef.current) momentImageInputRef.current.value = ''
    }
  }

  const publishMoment = async () => {
    const content = momentComposer.trim()
    if (!content) return

    const tempId = `local-moment-${Date.now()}`
    const images = momentImages
    const selectedProjectId = momentComposerScope.startsWith('project:') ? momentComposerScope.slice('project:'.length) : null
    const selectedScope = selectedProjectId ? 'project' : 'daily'
    const optimisticMoment: MomentRecord = {
      id: tempId,
      content,
      source_type: 'manual',
      visibility: 'private',
      scope: selectedScope,
      project_id: selectedProjectId,
      sources_used: ['manual'],
      meta: images.length ? { images } : {},
      comments: [],
      comment_count: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      locked: false,
    }

    setMomentsError('')
    setMomentComposer('')
    setMomentImages([])
    setMomentComposerScopeOpen(false)
    setMomentComposerOpen(false)
    setMoments((items) => [optimisticMoment, ...items])

    try {
      const created = await createMomentRecord({
        content,
        source_type: 'manual',
        visibility: 'private',
        scope: selectedScope,
        project_id: selectedProjectId,
        meta: images.length ? { images } : {},
      })
      setMoments((items) => items.map((item) => item.id === tempId ? created : item))
    } catch (error) {
      console.error(error)
      setMoments((items) => items.filter((item) => item.id !== tempId))
      setMomentComposer(content)
      setMomentImages(images)
      setMomentComposerScopeOpen(false)
      setMomentComposerOpen(true)
      setMomentsError(error instanceof Error ? error.message : 'Moment publish failed')
    }
  }

  const deleteMoment = async (moment: MomentRecord) => {
    setMomentBusyId(moment.id)
    setMomentsError('')
    try {
      await deleteMomentRecord(moment.id)
      setMomentDeleteConfirmId(null)
      setMoments((items) => items.filter((item) => item.id !== moment.id))
    } catch (error) {
      console.error(error)
      setMomentsError(error instanceof Error ? error.message : 'Moment delete failed')
    } finally {
      setMomentBusyId(null)
    }
  }

  const toggleMomentLocked = async (moment: MomentRecord) => {
    const nextLocked = !moment.locked
    setMomentBusyId(moment.id)
    setMomentsError('')
    setMoments((items) => items.map((item) =>
      item.id === moment.id
        ? {
            ...item,
            locked: nextLocked,
            locked_at: nextLocked ? new Date().toISOString() : null,
            archived: nextLocked ? false : item.archived,
            archived_at: nextLocked ? null : item.archived_at,
            archive_reason: nextLocked ? null : item.archive_reason,
          }
        : item
    ))
    try {
      const updated = await updateMomentRecord(moment.id, { locked: nextLocked })
      setMoments((items) => {
        if (Boolean(updated.archived) !== momentsArchiveMode) {
          return items.filter((item) => item.id !== moment.id)
        }
        return items.map((item) => {
          if (item.id !== moment.id) return item
          const comments = item.comments || []
          return {
            ...item,
            ...updated,
            comments,
            comment_count: Math.max(updated.comment_count || 0, item.comment_count || comments.length),
          }
        })
      })
    } catch (error) {
      console.error(error)
      setMoments((items) => items.map((item) => item.id === moment.id ? moment : item))
      setMomentsError(error instanceof Error ? error.message : 'Moment lock failed')
    } finally {
      setMomentBusyId(null)
    }
  }

  const sendMomentReply = async (moment: MomentRecord) => {
    const content = (momentReplyDrafts[moment.id] || '').trim()
    if (!content) return

    const tempCommentId = `local-comment-${moment.id}-${Date.now()}`
    const optimisticComment = {
      id: tempCommentId,
      moment_id: moment.id,
      role: 'user',
      author: 'Me',
      content,
      created_at: new Date().toISOString(),
    }

    setMomentBusyId(moment.id)
    setMomentsError('')
    setMomentReplyDrafts((items) => ({ ...items, [moment.id]: '' }))
    setMomentReplyOpen((items) => ({ ...items, [moment.id]: false }))
    setMomentCommentsOpen((items) => ({ ...items, [moment.id]: true }))
    setMoments((items) => items.map((item) => {
      if (item.id !== moment.id) return item
      const existing = item.comments || []
      return {
        ...item,
        comments: [...existing, optimisticComment],
        comment_count: (item.comment_count || existing.length || 0) + 1,
      }
    }))

    try {
      const result = await replyToMoment(moment.id, content)
      setMoments((items) => items.map((item) => {
        if (item.id !== moment.id) return item
        const withoutTemp = (item.comments || []).filter((comment) => comment.id !== tempCommentId)
        const nextComments = [
          ...(result.user_comment ? [result.user_comment] : [optimisticComment]),
          result.assistant_comment,
        ].filter(Boolean) as NonNullable<MomentRecord['comments']>
        return {
          ...item,
          comments: [...withoutTemp, ...nextComments],
          comment_count: withoutTemp.length + nextComments.length,
        }
      }))
    } catch (error) {
      console.error(error)
      setMoments((items) => items.map((item) => {
        if (item.id !== moment.id) return item
        const withoutTemp = (item.comments || []).filter((comment) => comment.id !== tempCommentId)
        return {
          ...item,
          comments: withoutTemp,
          comment_count: withoutTemp.length,
        }
      }))
      setMomentReplyDrafts((items) => ({ ...items, [moment.id]: content }))
      setMomentReplyOpen((items) => ({ ...items, [moment.id]: true }))
      setMomentsError(error instanceof Error ? error.message : 'Moment reply failed')
    } finally {
      setMomentBusyId(null)
    }
  }

  useEffect(() => {
    if (activeView !== 'life') return

    let cancelled = false
    let syncing = false

    const refreshMoments = async () => {
      if (cancelled) return
      if (syncing) return

      syncing = true
      try {
        await loadMoments()
      } catch (error) {
        console.error(error)
      } finally {
        syncing = false
      }
    }

    refreshMoments()

    return () => {
      cancelled = true
    }
  }, [
    activeView,
    activeLifeSubview,
    momentScopeFilter,
    momentProjectFilter,
    momentSourceFilter,
    momentsArchiveMode,
    momentSearchQuery,
    syncVersions?.moments,
    syncVersions?.moment_comments,
  ])

  useEffect(() => {
    chatSendingByConversationRef.current = chatSendingByConversation
  }, [chatSendingByConversation])

  useEffect(() => {
    let cancelled = false
    let syncing = false

    const syncConversationList = async () => {
      if (cancelled) return
      if (pendingLocalConversationRef.current) return
      if (Object.values(chatSendingByConversationRef.current).some(Boolean)) return
      if (syncing) return

      syncing = true
      try {
        await refreshConversationListRef.current?.()
        if (!cancelled) setBackendLoadError(null)
      } catch (error) {
        console.error(error)
      } finally {
        syncing = false
      }
    }

    if (syncVersions?.conversations) syncConversationList()

    return () => {
      cancelled = true
    }
  }, [syncVersions?.conversations])


  useEffect(() => {
    if (!conversationMenuId) return

    const closeMenu = () => setConversationMenuId(null)
    document.addEventListener('pointerdown', closeMenu)
    return () => document.removeEventListener('pointerdown', closeMenu)
  }, [conversationMenuId])

  useEffect(() => {
    let cancelled = false

    if (activeConversationId === DRAFT_CONVERSATION_ID) {
      replaceConversationMessages(DRAFT_CONVERSATION_ID, [])
      setMessagesLoading(false)

      const draftSessionId = getOrCreateDraftSessionId(activeProject)
      getDraftAttachments(draftSessionId)
        .then((items) => {
          if (cancelled) return
          const normalized = items as ConversationAttachmentRecord[]
          setConversationAttachments(normalized)
          messageAttachmentDisplayRef.current = normalized
          setPendingAttachmentPreview([...normalized])
        })
        .catch((error) => {
          console.error(error)
          if (cancelled) return
          setConversationAttachments([])
          messageAttachmentDisplayRef.current = []
          setPendingAttachmentPreview([])
        })

      return () => {
        cancelled = true
      }
    }

    if (!activeConversationId || !isUuid(activeConversationId)) {
      replaceConversationMessages(DRAFT_CONVERSATION_ID, [])
      setMessagesLoading(false)
      return
    }

    messageAttachmentDisplayRef.current = []
    setPendingAttachmentPreview([])

    if (pendingLocalConversationRef.current === activeConversationId || chatSendingByConversation[activeConversationId]) {
      setMessagesLoading(false)
      window.setTimeout(() => scrollChatToBottom(), 200)
      return
    }

    const hasCachedMessages = (messagesByConversation[activeConversationId] ?? []).length > 0

    if (hasCachedMessages) {
      // 已有缓存：先立即滚到底部，再静默刷新
      setMessagesLoading(false)
      requestAnimationFrame(() => {
        scrollChatToBottom()
      })
      getConversationMessages(activeConversationId, { collapse: true })
        .then((items) => {
          if (
            !cancelled &&
            !deletedConversationIdsRef.current.has(activeConversationId) &&
            !shouldPreserveLocalAssistantSnapshot(activeConversationId, items)
          ) {
            replaceConversationMessages(activeConversationId, items)
          }
        })
        .catch((error) => console.error(error))
    } else {
      // 无缓存：显示 loading 状态
      setMessagesLoading(true)
      getConversationMessages(activeConversationId, { collapse: true })
        .then((items) => {
          if (!cancelled && !deletedConversationIdsRef.current.has(activeConversationId)) {
            replaceConversationMessages(activeConversationId, items)
            requestAnimationFrame(() => {
              requestAnimationFrame(() => {
                scrollChatToBottom()
              })
            })
          }
        })
        .catch((error) => {
          console.error(error)
          if (!cancelled && !deletedConversationIdsRef.current.has(activeConversationId)) replaceConversationMessages(activeConversationId, [])
        })
        .finally(() => {
          if (!cancelled) setMessagesLoading(false)
        })
    }

    getConversationAttachments(activeConversationId)
        .then((items) => {
          if (cancelled || deletedConversationIdsRef.current.has(activeConversationId)) return
          setConversationAttachments(items)
        messageAttachmentDisplayRef.current = []
        setPendingAttachmentPreview([])
      })
      .catch((error) => {
        console.error(error)
        if (cancelled) return
        setConversationAttachments([])
        messageAttachmentDisplayRef.current = []
        setPendingAttachmentPreview([])
      })

    return () => {
      cancelled = true
    }
  }, [activeConversationId, activeProject])

  useEffect(() => {
    if (!activeConversationId || !isUuid(activeConversationId)) return
    if (activeConversationId === DRAFT_CONVERSATION_ID) return
    if (!syncVersions?.messages) return

    let cancelled = false
    let syncing = false

    const syncActiveConversationMessages = async () => {
      if (cancelled) return
      if (chatSendingByConversationRef.current[activeConversationId]) return
      if (syncing) return

      syncing = true
      try {
        const freshMessages = await getConversationMessages(activeConversationId, { collapse: true })
        if (deletedConversationIdsRef.current.has(activeConversationId)) {
          return
        }
        const latestMessage = freshMessages[freshMessages.length - 1]
        const latestMeta = latestMessage?.meta || {}
        const latestAssistantIsStillStreaming =
          latestMessage?.role === 'assistant' &&
          !Object.prototype.hasOwnProperty.call(latestMeta, 'tools_used') &&
          !Object.prototype.hasOwnProperty.call(latestMeta, 'injected_memories') &&
          !Object.prototype.hasOwnProperty.call(latestMeta, 'injected_memory_count')

        if (shouldPreserveLocalAssistantSnapshot(activeConversationId, freshMessages)) {
          return
        }

        if (
          !cancelled &&
          !chatSendingByConversationRef.current[activeConversationId] &&
          !latestAssistantIsStillStreaming
        ) {
          replaceConversationMessages(activeConversationId, freshMessages)
        }
      } catch (error) {
        if (error instanceof Error && error.message.startsWith('404')) {
          deletedConversationIdsRef.current.add(activeConversationId)
          clearConversationMessages(activeConversationId)
          setActiveConversationId(DRAFT_CONVERSATION_ID)
          replaceConversationMessages(DRAFT_CONVERSATION_ID, [])
          messageAttachmentDisplayRef.current = []
          setPendingAttachmentPreview([])
          setConversationAttachments([])
          return
        }
        console.error(error)
      } finally {
        syncing = false
      }
    }

    syncActiveConversationMessages()

    return () => {
      cancelled = true
    }
  }, [activeConversationId, syncVersions?.messages])

  useEffect(() => {
    if (activeConversationId === DRAFT_CONVERSATION_ID) return

    if (!activeConversationId || !isUuid(activeConversationId)) {
      setActiveConversationId(DRAFT_CONVERSATION_ID)
      replaceConversationMessages(DRAFT_CONVERSATION_ID, [])
      return
    }

    if (
      pendingLocalConversationRef.current === activeConversationId ||
      recentLocalConversationIdsRef.current.has(activeConversationId)
    ) {
      return
    }

    const activeExists = conversations.some((conversation) => conversation.id === activeConversationId)

    if (deletedConversationIdsRef.current.has(activeConversationId) || !activeExists) {
      clearConversationMessages(activeConversationId)
      setActiveConversationId(DRAFT_CONVERSATION_ID)
      replaceConversationMessages(DRAFT_CONVERSATION_ID, [])
      messageAttachmentDisplayRef.current = []
      setPendingAttachmentPreview([])
      setConversationAttachments([])
    }
  }, [activeConversationId, conversations])

  const chooseConversationAttachment = () => {
    if (attachmentUploading) return
    attachmentInputRef.current?.click()
  }

  const normalizePastedAttachmentName = (file: File, index: number) => {
    if (file.name.trim()) return file
    if (!file.type.toLowerCase().startsWith('image/')) return file

    const rawSubtype = file.type.split('/')[1]?.split('+')[0]?.toLowerCase() || 'png'
    const extension = rawSubtype === 'jpeg' ? 'jpg' : rawSubtype.replace(/[^a-z0-9]/g, '') || 'png'
    const timestamp = new Date().toISOString().replace(/[-:TZ.]/g, '').slice(0, 14)
    const suffix = index > 0 ? `-${index + 1}` : ''
    return new File([file], `pasted-image-${timestamp}${suffix}.${extension}`, {
      type: file.type,
      lastModified: file.lastModified,
    })
  }

  const validateConversationAttachment = (file: File) => {
    if (file.size > 10 * 1024 * 1024) return `${file.name || 'Attachment'} is larger than 10MB`

    const isImage = file.type.toLowerCase().startsWith('image/') || /\.(png|jpe?g|webp|gif)$/i.test(file.name)
    const extension = file.name.includes('.') ? file.name.split('.').pop()?.toLowerCase() || '' : ''
    const supportedExtensions = new Set([
      'pdf', 'docx', 'txt', 'md', 'markdown', 'py', 'js', 'ts', 'tsx', 'jsx', 'json', 'csv', 'log',
    ])
    if (!isImage && !supportedExtensions.has(extension)) {
      return `${file.name || 'Attachment'} is not a supported file type`
    }
    return ''
  }

  const uploadConversationFiles = async (incomingFiles: File[]) => {
    if (attachmentUploading || incomingFiles.length === 0) return

    const files = incomingFiles.map(normalizePastedAttachmentName)
    const validFiles: File[] = []
    const failures: string[] = []
    files.forEach((file) => {
      const validationError = validateConversationAttachment(file)
      if (validationError) failures.push(validationError)
      else validFiles.push(file)
    })

    if (validFiles.length === 0) {
      setAttachmentNotice(failures[0] || 'No supported attachments found')
      return
    }

    setAttachmentUploading(true)
    setAttachmentNotice(validFiles.length > 1 ? `Uploading ${validFiles.length} attachments...` : 'Uploading attachment...')
    let attachedCount = 0

    try {
      for (const file of validFiles) {
        try {
          let attachment: ConversationAttachmentRecord
          if (activeConversationId === DRAFT_CONVERSATION_ID) {
            const draftSessionId = getOrCreateDraftSessionId(activeProject)
            const result = await uploadDraftAttachment(draftSessionId, file)
            attachment = result.attachment as ConversationAttachmentRecord
          } else if (activeConversationId && isUuid(activeConversationId)) {
            const result = await uploadConversationAttachment(activeConversationId, file)
            attachment = result.attachment
          } else {
            failures.push(`${file.name} could not be attached here`)
            continue
          }

          setConversationAttachments((items) => [attachment, ...items])
          messageAttachmentDisplayRef.current = [attachment, ...messageAttachmentDisplayRef.current]
          setPendingAttachmentPreview([...messageAttachmentDisplayRef.current])
          attachedCount += 1
        } catch (error) {
          console.error(error)
          failures.push(`${file.name} failed to upload`)
        }
      }
    } finally {
      setAttachmentUploading(false)
    }

    if (failures.length === 0) {
      setAttachmentNotice(attachedCount === 1 ? `Attached ${validFiles[0].name}` : `Attached ${attachedCount} files`)
    } else if (attachedCount > 0) {
      setAttachmentNotice(`Attached ${attachedCount}; ${failures.length} failed`)
    } else {
      setAttachmentNotice(failures[0])
    }
  }

  // === Sora Chrome 扩展：收扩展传来的页面正文，包装成 .md 走 uploadConversationFiles 现有通道 ===
  const uploadConversationFilesRef = useRef(uploadConversationFiles)
  uploadConversationFilesRef.current = uploadConversationFiles
  useEffect(() => {
    if (!isEmbedExt) return
    const handler = (event: MessageEvent) => {
      if (!event.origin.startsWith('chrome-extension://')) return
      const msg = event.data as { type?: string; title?: string; url?: string; text?: string } | null
      if (!msg || typeof msg !== 'object' || msg.type !== 'sora-page-context') return
      const text = (msg.text || '').trim()
      const source = event.source as Window | null
      if (!text) {
        source?.postMessage({ type: 'sora-page-context-ack', ok: false, error: 'empty text' }, { targetOrigin: event.origin })
        return
      }
      const rawTitle = msg.title || 'page'
      const safeTitle = rawTitle.replace(/[/\\?%*:|"<>]/g, '_').trim().slice(0, 60) || 'page'
      const header = `# ${rawTitle}\n\nSource: ${msg.url || 'unknown'}\n\n---\n\n`
      const file = new File([header + text], `${safeTitle}.md`, { type: 'text/markdown' })
      void uploadConversationFilesRef.current([file])
        .then(() => source?.postMessage({ type: 'sora-page-context-ack', ok: true }, { targetOrigin: event.origin }))
        .catch((err: unknown) => source?.postMessage({ type: 'sora-page-context-ack', ok: false, error: String((err as Error)?.message || err) }, { targetOrigin: event.origin }))
    }
    window.addEventListener('message', handler)
    return () => window.removeEventListener('message', handler)
  }, [isEmbedExt])

  const handleConversationAttachmentChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files || [])
    event.target.value = ''
    await uploadConversationFiles(files)
  }

  const handleConversationAttachmentPaste = (event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const clipboardFiles = Array.from(event.clipboardData.files)
    const files = clipboardFiles.length > 0
      ? clipboardFiles
      : Array.from(event.clipboardData.items)
          .filter((item) => item.kind === 'file')
          .map((item) => item.getAsFile())
          .filter((file): file is File => Boolean(file))

    if (files.length === 0) return
    if (!event.clipboardData.getData('text/plain')) event.preventDefault()
    if (attachmentUploading) {
      setAttachmentNotice('Please wait for the current attachment upload')
      return
    }
    void uploadConversationFiles(files)
  }

  const removeConversationAttachment = async (attachmentId: string) => {
    if (!activeConversationId) return

    setConversationAttachments((items) => items.filter((item) => item.id !== attachmentId))
    messageAttachmentDisplayRef.current = messageAttachmentDisplayRef.current.filter((item) => item.id !== attachmentId)
    setPendingAttachmentPreview([...messageAttachmentDisplayRef.current])
    updateConversationMessages(activeConversationId, (items) =>
      items.map((message) => {
        const meta = message.meta || {}
        const attachments = Array.isArray(meta.attachments) ? meta.attachments : []
        if (attachments.length === 0) return message

        return {
          ...message,
          meta: {
            ...meta,
            attachments: attachments.filter((attachment) => {
              const item = attachment && typeof attachment === 'object' ? attachment as Record<string, unknown> : {}
              return String(item.id || '') !== attachmentId
            }),
          },
        }
      }),
    )

    try {
      if (activeConversationId === DRAFT_CONVERSATION_ID) {
        await deleteDraftAttachment(attachmentId)
      } else if (isUuid(activeConversationId)) {
        await deleteConversationAttachment(activeConversationId, attachmentId)
      }
    } catch (error) {
      console.error(error)

      if (activeConversationId === DRAFT_CONVERSATION_ID) {
        const draftSessionId = getOrCreateDraftSessionId(activeProject)
        getDraftAttachments(draftSessionId)
          .then((items) => {
            const normalized = items as ConversationAttachmentRecord[]
            setConversationAttachments(normalized)
            messageAttachmentDisplayRef.current = normalized
            setPendingAttachmentPreview([...normalized])
          })
          .catch((reloadError) => console.error(reloadError))
      } else if (isUuid(activeConversationId)) {
        getConversationAttachments(activeConversationId)
          .then((items) => {
            setConversationAttachments(items)
            messageAttachmentDisplayRef.current = []
            setPendingAttachmentPreview([])
          })
          .catch((reloadError) => console.error(reloadError))
      }
    }
  }

  const copyMessageContent = async (messageId: string, content: string) => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(content)
        setCopiedMessageId(messageId)
        window.setTimeout(() => setCopiedMessageId((current) => current === messageId ? null : current), 1100)
        return
      }
    } catch (error) {
      console.error(error)
    }

    const textarea = document.createElement('textarea')
    textarea.value = content
    textarea.setAttribute('readonly', '')
    textarea.style.position = 'fixed'
    textarea.style.left = '-9999px'
    textarea.style.top = '0'
    document.body.appendChild(textarea)
    textarea.select()

    try {
      document.execCommand('copy')
      setCopiedMessageId(messageId)
      window.setTimeout(() => setCopiedMessageId((current) => current === messageId ? null : current), 1100)
    } catch (error) {
      console.error(error)
    } finally {
      document.body.removeChild(textarea)
    }
  }

  const getAttachmentOnlyMessageText = (attachments: ConversationAttachmentRecord[]) => {
    const hasImage = attachments.some((attachment) => (attachment.file_type || '').toLowerCase() === 'image')
    return hasImage ? '[图片]' : '[附件]'
  }

  const markGenerationStopped = (conversationId: string) => {
    updateConversationMessages(conversationId, (items) => {
      const nextItems = [...items]
      for (let index = nextItems.length - 1; index >= 0; index -= 1) {
        const message = nextItems[index]
        if (message.role !== 'assistant') continue
        if ((message.content || '').trim()) break

        nextItems[index] = {
          ...message,
          content: 'Generation stopped.',
          meta: {
            ...(message.meta || {}),
            restoring_generation: false,
            background_generating: false,
            generation_stopped: true,
          },
        }
        break
      }
      return nextItems
    })
  }

  const stopCurrentGeneration = () => {
    if (!activeConversationId || !isUuid(activeConversationId)) return

    const conversationId = activeConversationId
    userStoppedConversationRef.current[conversationId] = true
    cancelConversationStream(conversationId).catch((error) => console.error(error))

    window.setTimeout(() => {
      if (
        userStoppedConversationRef.current[conversationId] &&
        chatSendingByConversationRef.current[conversationId]
      ) {
        streamAbortRef.current[conversationId]?.abort()
      }
    }, 5000)
  }

  const resumeInlineChoice = async (message: MessageRecord, answers: string[]) => {
    const conversationId = message.conversation_id || activeConversationId
    const pendingChoice = readInlinePendingChoice(message)
    if (!conversationId || !isUuid(conversationId) || !pendingChoice || pendingChoice.status !== 'pending') return
    if (answers.length !== pendingChoice.choices.length || chatSendingByConversationRef.current[conversationId]) return

    const originalMessage = message
    const answeredChoices = pendingChoice.choices.map((choice, index) => ({
      ...choice,
      answer: answers[index],
    }))
    const choiceRecord = buildInlineChoiceRecordMarkdown(answeredChoices, answers)
    let streamedContent = (message.content || '') + choiceRecord
    let streamedReasoning = String(((message.meta || {}) as Record<string, unknown>).reasoning_content || '')
    let streamedToolStatus = ((message.meta || {}) as Record<string, unknown>).tool_status
    let streamedTimeline = Array.isArray(((message.meta || {}) as Record<string, unknown>).event_timeline)
      ? [...(((message.meta || {}) as Record<string, unknown>).event_timeline as Array<{t: string, [key: string]: unknown}>)]
      : []
    streamedTimeline.push({ t: 'text', text: choiceRecord })

    const abortController = new AbortController()
    streamAbortRef.current[conversationId] = abortController
    delete userStoppedConversationRef.current[conversationId]
    setConversationSending(conversationId, true)
    updateConversationMessages(conversationId, (items) => items.map((item) =>
      item.id === message.id
        ? {
            ...item,
            content: streamedContent,
            meta: {
              ...(item.meta || {}),
              event_timeline: streamedTimeline,
              pending_choice: {
                ...pendingChoice.raw,
                status: 'resuming',
                choices: answeredChoices,
              },
            },
          }
        : item,
    ))
    followStreamingScrollIfNeeded()

    let sawDone = false
    let pausedAgain = false
    const renderResume = () => {
      updateConversationMessages(conversationId, (items) => items.map((item) =>
        item.id === message.id
          ? {
              ...item,
              content: streamedContent,
              meta: {
                ...(item.meta || {}),
                reasoning_content: streamedReasoning,
                reasoning_visible: Boolean(streamedReasoning),
                tool_status: streamedToolStatus,
                event_timeline: streamedTimeline,
              },
            }
          : item,
      ))
    }

    try {
      for await (const event of resumeChoice(conversationId, message.id, answers, abortController.signal)) {
        if (event.type === 'reasoning') {
          streamedReasoning += event.text
          const lastNode = streamedTimeline[streamedTimeline.length - 1]
          if (lastNode?.t === 'reasoning') lastNode.text = String(lastNode.text || '') + event.text
          else streamedTimeline.push({ t: 'reasoning', text: event.text })
          renderResume()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'content') {
          streamedContent += event.text
          const lastNode = streamedTimeline[streamedTimeline.length - 1]
          if (lastNode?.t === 'text') lastNode.text = String(lastNode.text || '') + event.text
          else streamedTimeline.push({ t: 'text', text: event.text })
          renderResume()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'tool_status') {
          streamedToolStatus = event
          if (event.status === 'start') {
            if (!streamedTimeline.some((node) => node.t === 'tool' && node.round === event.round && node.tool === event.tool && node.status === 'start')) {
              streamedTimeline.push({ ...(event as unknown as Record<string, unknown>), t: 'tool' })
            }
          } else if (event.status === 'done' || event.status === 'error') {
            if (event.tool === 'add_annotation' && event.status === 'done') {
              window.dispatchEvent(new CustomEvent('sora-annotation-added'))
            }
            const index = streamedTimeline.findIndex(
              (node) => node.t === 'tool' && node.round === event.round && node.tool === event.tool && node.status === 'start',
            )
            const node = { ...(event as unknown as Record<string, unknown>), t: 'tool' }
            if (index >= 0) streamedTimeline[index] = node
            else streamedTimeline.push(node)
          }
          renderResume()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'choice_paused') {
          pausedAgain = true
          updateConversationMessages(conversationId, (items) => items.map((item) =>
            item.id === message.id
              ? {
                  ...item,
                  content: streamedContent,
                  meta: {
                    ...(item.meta || {}),
                    reasoning_content: streamedReasoning,
                    reasoning_visible: Boolean(streamedReasoning),
                    tool_status: streamedToolStatus,
                    event_timeline: streamedTimeline,
                    pending_choice: { status: 'pending', choices: event.choices },
                  },
                }
              : item,
          ))
          setInlineChoiceAnswers((state) => {
            const next = { ...state }
            delete next[message.id]
            return next
          })
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'error') throw new Error(event.message)

        if (event.type === 'done') {
          sawDone = true
          streamedContent = event.response
          updateConversationMessages(conversationId, (items) => items.map((item) =>
            item.id === message.id
              ? {
                  ...item,
                  content: event.response,
                  meta: event.status
                    ? { ...(item.meta || {}), ...event.status }
                    : item.meta,
                }
              : item,
          ))
        }
      }

      if (!sawDone && !pausedAgain) throw new Error('Resume stream ended unexpectedly')
      if (sawDone) {
        touchConversationLocally(conversationId, {
          lastMessage: streamedContent || undefined,
          updatedAt: new Date().toISOString(),
        })
        refreshConversationTitlesSoon(conversationId)
        listConversationArtifacts(conversationId).then((items) => {
          setArtifactsById((previous) => {
            const next = { ...previous }
            for (const item of items) next[item.artifact_id] = item
            return next
          })
        }).catch(() => { /* silent */ })
      }
    } catch (error) {
      console.error(error)
      try {
        const freshMessages = await getConversationMessages(conversationId, { collapse: true })
        replaceConversationMessages(conversationId, freshMessages)
      } catch (reloadError) {
        console.error(reloadError)
        updateConversationMessages(conversationId, (items) => items.map((item) =>
          item.id === message.id ? originalMessage : item,
        ))
      }
    } finally {
      const stoppedByUser = Boolean(userStoppedConversationRef.current[conversationId])
      delete streamAbortRef.current[conversationId]
      setConversationSending(conversationId, false)
      if (stoppedByUser) markGenerationStopped(conversationId)
      delete userStoppedConversationRef.current[conversationId]
      setInlineChoiceAnswers((state) => {
        if (!state[message.id]) return state
        const next = { ...state }
        delete next[message.id]
        return next
      })
      settleScrollChatToBottom()
    }
  }

  const handleInlineChoiceSubmit = (message: MessageRecord, text: string) => {
    const answer = text.trim()
    const pendingChoice = readInlinePendingChoice(message)
    if (!answer || !pendingChoice || pendingChoice.status !== 'pending') return
    const previous = inlineChoiceAnswers[message.id] || []
    const nextAnswers = [...previous, answer]
    setInlineChoiceAnswers((state) => ({ ...state, [message.id]: nextAnswers }))
    if (nextAnswers.length === pendingChoice.choices.length) {
      void resumeInlineChoice(message, nextAnswers)
    }
  }

  const startEditUserMessage = (message: MessageRecord) => {
    if (chatSending || hasActiveInlineChoice || message.role !== 'user') return
    if (document.activeElement === chatTextareaRef.current && document.activeElement instanceof HTMLElement) {
      document.activeElement.blur()
    }
    setEditingMessageId(message.id)
    setEditingMessageDraft(message.content)
  }

  const discardEditSession = async () => {
    if (editingAttachmentUploading || editingAttachmentCleaning) return false

    const attachments = [...editingMessageAttachments]
    if (attachments.length > 0) {
      if (!activeConversationId || !isUuid(activeConversationId)) {
        setAttachmentNotice('Could not discard edit attachments without an active conversation')
        return false
      }

      setEditingAttachmentCleaning(true)
      const failedAttachments: ConversationAttachmentRecord[] = []
      for (const attachment of attachments) {
        try {
          await deleteConversationAttachment(activeConversationId, attachment.id)
        } catch (error) {
          console.error(error)
          failedAttachments.push(attachment)
        }
      }
      setEditingAttachmentCleaning(false)

      if (failedAttachments.length > 0) {
        setEditingMessageAttachments(failedAttachments)
        setAttachmentNotice(`Could not discard ${failedAttachments.length} edit attachment${failedAttachments.length === 1 ? '' : 's'}. Please try again.`)
        return false
      }
    }

    setEditingMessageId(null)
    setEditingMessageDraft('')
    setEditingMessageAttachments([])
    setAttachmentNotice('')
    return true
  }

  const cancelEditUserMessage = () => {
    void discardEditSession()
  }

  const changeActiveView = async (nextView: MainView) => {
    if (nextView !== activeView && editingMessageId) {
      const discarded = await discardEditSession()
      if (!discarded) return false
    }
    setActiveView(nextView)
    if (nextView === 'life') {
      setActiveLifeSubview('overview')
      setLifeSubMenuOpen(true)
      setLifeCalendarInitialDate(null)
    }
    return true
  }


  const chooseEditAttachment = () => {
    if (!activeConversationId || editingAttachmentUploading || editingAttachmentCleaning) return
    editAttachmentInputRef.current?.click()
  }

  const uploadEditAttachments = async (incomingFiles: File[]) => {
    if (editingAttachmentUploading || editingAttachmentCleaning || incomingFiles.length === 0 || !activeConversationId || !isUuid(activeConversationId)) return

    const files = incomingFiles.map(normalizePastedAttachmentName)
    const validFiles: File[] = []
    const failures: string[] = []
    files.forEach((file) => {
      const validationError = validateConversationAttachment(file)
      if (validationError) failures.push(validationError)
      else validFiles.push(file)
    })

    if (validFiles.length === 0) {
      setAttachmentNotice(failures[0] || 'No supported attachments found')
      return
    }

    setEditingAttachmentUploading(true)
    setAttachmentNotice(validFiles.length > 1 ? `Uploading ${validFiles.length} edit attachments...` : 'Uploading edit attachment...')
    let attachedCount = 0
    try {
      for (const file of validFiles) {
        try {
          const result = await uploadConversationAttachment(activeConversationId, file)
          setEditingMessageAttachments((items) => [result.attachment, ...items])
          attachedCount += 1
        } catch (error) {
          console.error(error)
          failures.push(`${file.name} failed to upload`)
        }
      }
    } finally {
      setEditingAttachmentUploading(false)
    }

    if (failures.length === 0) {
      setAttachmentNotice(attachedCount === 1 ? `Attached ${validFiles[0].name}` : `Attached ${attachedCount} files to edit`)
    } else if (attachedCount > 0) {
      setAttachmentNotice(`Attached ${attachedCount} to edit; ${failures.length} failed`)
    } else {
      setAttachmentNotice(failures[0])
    }
  }

  const handleEditAttachmentChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files || [])
    event.target.value = ''
    await uploadEditAttachments(files)
  }

  const handleEditAttachmentPaste = (event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const clipboardFiles = Array.from(event.clipboardData.files)
    const files = clipboardFiles.length > 0
      ? clipboardFiles
      : Array.from(event.clipboardData.items)
          .filter((item) => item.kind === 'file')
          .map((item) => item.getAsFile())
          .filter((file): file is File => Boolean(file))

    if (files.length === 0) return
    if (!event.clipboardData.getData('text/plain')) event.preventDefault()
    if (editingAttachmentUploading || editingAttachmentCleaning) {
      setAttachmentNotice('Please wait for the current edit attachment upload')
      return
    }
    void uploadEditAttachments(files)
  }

  const removeEditingAttachment = async (attachmentId: string) => {
    if (!activeConversationId || editingAttachmentUploading || editingAttachmentCleaning) return
    setEditingAttachmentCleaning(true)
    try {
      await deleteConversationAttachment(activeConversationId, attachmentId)
      setEditingMessageAttachments((items) => items.filter((item) => item.id !== attachmentId))
    } catch (error) {
      console.error(error)
      setAttachmentNotice('Could not remove edit attachment. Please try again.')
    } finally {
      setEditingAttachmentCleaning(false)
    }
  }

  const saveEditedUserMessage = async (messageId: string) => {
    if (!activeConversationId || chatSending || editingAttachmentUploading || editingAttachmentCleaning) return

    const conversationId = activeConversationId
    const nextContent = editingMessageDraft.trim()
    if (!nextContent) return

    const targetMessage = messages.find((message) => message.id === messageId)
    if (!targetMessage) return

    const targetIndex = messages.findIndex((message) => message.id === messageId)
    // 预分配真实 UUID：编辑后新 assistant 的乐观 id 与入库共用，避免结束换 key 重挂载上跳。
    const assistantMessageId = newUuid()
    const editAttachments = [...editingMessageAttachments]
    setEditingMessageAttachments([])
    const abortController = new AbortController()
    streamAbortRef.current[conversationId] = abortController

    setEditingMessageId(null)
    setEditingMessageDraft('')
    setConversationSending(conversationId, true)
    touchConversationLocally(conversationId, {
      lastMessage: nextContent,
      updatedAt: new Date().toISOString(),
    })

    const editedAttachmentIds = new Set(editAttachments.map((attachment) => attachment.id))
    const existingAttachments = Array.isArray(targetMessage.meta?.attachments)
      ? targetMessage.meta.attachments.filter((attachment) => {
          const item = attachment && typeof attachment === 'object' ? attachment as Record<string, unknown> : {}
          return !editedAttachmentIds.has(String(item.id || ''))
        })
      : []

    updateConversationMessages(conversationId, (items) => [
      ...items.slice(0, targetIndex),
      {
        ...targetMessage,
        content: nextContent,
        meta: {
          ...(targetMessage.meta || {}),
          attachments: [...existingAttachments, ...editAttachments],
        },
      },
      {
        id: assistantMessageId,
        conversation_id: conversationId,
        role: 'assistant',
        content: '',
        meta: {
          restoring_generation: true,
          reasoning_content: '',
        },
        created_at: new Date().toISOString(),
      },
    ])

    let streamedContent = ''
    let streamedReasoning = ''
    let streamedToolStatus: unknown = null
    const streamedEventTimeline: Array<{t: string, [key: string]: unknown}> = []
    let choicePaused = false
    let pausedMessageId = assistantMessageId

    const updateEditedAssistant = () => {
      updateConversationMessages(conversationId, (items) =>
        items.map((message) =>
          message.id === assistantMessageId
            ? {
                ...message,
                content: streamedContent,
                meta: {
                  restoring_generation: true,
                  reasoning_content: streamedReasoning,
                  reasoning_visible: Boolean(streamedReasoning),
                  tool_status: streamedToolStatus,
                  event_timeline: streamedEventTimeline,
                },
              }
            : message,
        ),
      )
    }

    try {
      for await (const event of editUserMessageStream(conversationId, messageId, {
        message: nextContent,
        attachment_ids: editAttachments.map((attachment) => attachment.id),
        enable_thinking: chatThinkingEnabled,
        create_file: toolAvailability.createFile,
        client_assistant_message_id: assistantMessageId,
      }, abortController.signal, chatMountLocation === 'reader-drawer' ? readerContextRef.current : undefined)) {
        if (event.type === 'reasoning') {
          streamedReasoning += event.text
          // 思考链也按发生顺序编进时间线，让「工具调用后的新思考」排在工具卡片之后而非并回顶部。
          {
            const lastNode = streamedEventTimeline[streamedEventTimeline.length - 1]
            if (lastNode && lastNode.t === 'reasoning') {
              lastNode.text = (lastNode.text as string) + event.text
            } else {
              streamedEventTimeline.push({ t: 'reasoning', text: event.text })
            }
          }
          updateEditedAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'content') {
          streamedContent += event.text
          const lastNode = streamedEventTimeline[streamedEventTimeline.length - 1]
          if (lastNode && lastNode.t === 'text') {
            lastNode.text = (lastNode.text as string) + event.text
          } else {
            streamedEventTimeline.push({ t: 'text', text: event.text })
          }
          updateEditedAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'tool_status') {
          streamedToolStatus = event
          if (event.status === 'start') {
            if (!streamedEventTimeline.some((n) => n.t === 'tool' && n.round === event.round && n.tool === event.tool && n.status === 'start')) {
              streamedEventTimeline.push({
                ...(event as unknown as Record<string, unknown>),
                t: 'tool',
                tool: event.tool,
                status: 'start',
                label: event.label,
                count: null,
                returned_count: null,
                round: event.round,
              })
            }
          } else if (event.status === 'done' || event.status === 'error') {
            if (event.tool === 'add_annotation' && event.status === 'done') {
              window.dispatchEvent(new CustomEvent('sora-annotation-added'))
            }
            const idx = streamedEventTimeline.findIndex(
              (n) => n.t === 'tool' && n.round === event.round && n.status === 'start'
            )
            const node = {
              ...(event as unknown as Record<string, unknown>),
              t: 'tool',
              tool: event.tool,
              status: event.status,
              label: event.label,
              count: event.count ?? null,
              returned_count: event.returned_count ?? null,
              round: event.round,
            }
            if (idx >= 0) {
              streamedEventTimeline[idx] = node
            } else {
              streamedEventTimeline.push(node)
            }
          }
          updateEditedAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'choice_paused') {
          choicePaused = true
          pausedMessageId = event.message_id || assistantMessageId
          updateConversationMessages(conversationId, (items) =>
            items.map((message) =>
              message.id === assistantMessageId
                ? {
                    ...message,
                    id: pausedMessageId,
                    content: streamedContent,
                    meta: {
                      ...(message.meta || {}),
                      reasoning_content: streamedReasoning,
                      reasoning_visible: Boolean(streamedReasoning),
                      tool_status: streamedToolStatus,
                      event_timeline: streamedEventTimeline,
                      pending_choice: {
                        status: 'pending',
                        choices: event.choices,
                      },
                      restoring_generation: false,
                      background_generating: false,
                    },
                  }
                : message,
            ),
          )
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'error') {
          throw new Error(event.message)
        }

        if (event.type === 'done' && event.status) {
          updateConversationMessages(conversationId, (items) =>
            items.map((message) =>
              message.id === assistantMessageId
                ? {
                    ...message,
                    meta: {
                      ...(message.meta || {}),
                      ...event.status,
                      tool_status: streamedToolStatus,
                      event_timeline: streamedEventTimeline,
                      restoring_generation: false,
                      background_generating: false,
                    },
                  }
                : message,
            ),
          )
        }
      }

      if (choicePaused) {
        touchConversationLocally(conversationId, {
          lastMessage: streamedContent || nextContent,
          updatedAt: new Date().toISOString(),
        })
        refreshConversationTitlesSoon(conversationId)
        return
      }

      if (userStoppedConversationRef.current[conversationId]) {
        touchConversationLocally(conversationId, {
          lastMessage: streamedContent || 'Generation stopped.',
          updatedAt: new Date().toISOString(),
        })
        return
      }

      const freshMessages = await getConversationMessages(conversationId, { collapse: true })
      replaceConversationMessages(conversationId, freshMessages)

      // 阶段4b-fix (2026-07-05)：edit 流结束时也刷新 artifact 列表，跟主 chat 一致
      listConversationArtifacts(conversationId).then((items) => {
        setArtifactsById((prev) => {
          const next = { ...prev }
          for (const it of items) next[it.artifact_id] = it
          return next
        })
      }).catch(() => { /* silent */ })

      touchConversationLocally(conversationId, {
        lastMessage: streamedContent || nextContent,
        updatedAt: new Date().toISOString(),
      })
    } catch (error) {
      pendingLocalConversationRef.current = null

      const isBackgroundStreamDetach =
        (error instanceof DOMException && error.name === 'AbortError') ||
        (streamedContent.length > 0 && document.visibilityState !== 'visible')

      const isUserStopped = Boolean(userStoppedConversationRef.current[conversationId])

      if (isBackgroundStreamDetach && !isUserStopped) {
        markAssistantBackgroundGenerating(conversationId, assistantMessageId)
        await refreshConversationMessagesWithRetries(conversationId)
        return
      }

      if (isUserStopped) {
        updateConversationMessages(conversationId, (items) =>
          items.map((message) =>
            message.id === assistantMessageId
              ? {
                  ...message,
                  content: streamedContent || 'Generation stopped.',
                  meta: {
                    ...(message.meta || {}),
                    reasoning_content: streamedReasoning,
                    reasoning_visible: Boolean(streamedReasoning),
                    tool_status: streamedToolStatus,
                    event_timeline: streamedEventTimeline,
                    restoring_generation: false,
                    background_generating: false,
                  },
                }
              : message,
          ),
        )
        return
      }

      console.error(error)
      const fallbackErrorContent =
        error instanceof Error && error.message.startsWith('Model API stream failed:')
          ? 'The upstream model provider timed out before sending a response. Please retry in a moment.'
          : error instanceof Error
            ? `Regeneration failed: ${error.message}`
            : 'Regeneration failed'

      updateConversationMessages(conversationId, (items) =>
        items.map((message) =>
          message.id === assistantMessageId
            ? {
                ...message,
                content: streamedContent || fallbackErrorContent,
                meta: {
                  ...(message.meta || {}),
                  reasoning_content: streamedReasoning,
                  reasoning_visible: Boolean(streamedReasoning),
                  stream_error: error instanceof Error ? error.message : String(error),
                  restoring_generation: false,
                  background_generating: false,
                },
              }
            : message,
        ),
      )
    } finally {
      const shouldStickToBottom = shouldAutoFollowScrollRef.current
      if (shouldStickToBottom) {
        stickToBottomAfterRenderRef.current = true
      }
      const stoppedByUser = Boolean(userStoppedConversationRef.current[conversationId])
      pendingLocalConversationRef.current = null
      delete streamAbortRef.current[conversationId]
      setConversationSending(conversationId, false)
      if (stoppedByUser) {
        markGenerationStopped(conversationId)
      }
      delete userStoppedConversationRef.current[conversationId]
      if (shouldStickToBottom) {
        settleScrollChatToBottom()
      }
    }
  }

  const formatToolStatusText = (status: unknown): string => {
    const item = status && typeof status === 'object' ? status as Record<string, unknown> : {}
    const tool = String(item.tool || '')
    const state = String(item.status || '')
    const label = String(item.label || '')
    const count = typeof item.count === 'number' ? item.count : null

    if (tool === 'memory_search') {
      if (state === 'start') return 'Searching memory...'
      if (state === 'done') return count === null ? 'Memory checked' : `Memory checked: ${count} results`
      if (state === 'error') return 'Memory search failed'
    }

    if (label) return label
    if (tool === 'create_file') {
      if (state === 'start') return 'Creating file...'
      if (state === 'done') return 'File created'
      if (state === 'error') return 'File creation failed'
    }

    if (state === 'start') return 'Using tool...'
    if (state === 'done') return 'Tool completed'
    if (state === 'error') return 'Tool failed'
    return ''
  }

  const regenerateAssistant = async (messageId: string) => {
    if (!activeConversationId || chatSending) return
    const conversationId = activeConversationId

    const targetIndex = messages.findIndex((message) => message.id === messageId)
    if (targetIndex === -1) return

    const targetAssistant = messages[targetIndex]
    if (targetAssistant.role !== 'assistant') return

    const abortController = new AbortController()
    streamAbortRef.current[conversationId] = abortController
    setConversationSending(conversationId, true)
    let streamedContent = ''
    let streamedReasoning = ''
    let streamedToolStatus: unknown = null
    const streamedEventTimeline: Array<{t: string, [key: string]: unknown}> = []
    let choicePaused = false
    let pausedMessageId = messageId

    const normalizeRegeneratedMessages = (freshMessages: MessageRecord[]) => {
      const orderedFreshMessages = normalizeConversationMessages(freshMessages)
      const finalAssistant = [...orderedFreshMessages].reverse().find((message) => message.role === 'assistant')
      if (!finalAssistant) return orderedFreshMessages

      const previousStableMessage = [...messages.slice(0, targetIndex)]
        .reverse()
        .find((message) => !String(message.id || '').startsWith('local-'))
      const previousStableIndex = previousStableMessage
        ? orderedFreshMessages.findIndex((message) => message.id === previousStableMessage.id)
        : -1
      const beforeTarget = previousStableIndex >= 0
        ? orderedFreshMessages.slice(0, previousStableIndex + 1)
        : orderedFreshMessages.filter((message) => message.id !== finalAssistant.id).slice(0, targetIndex)

      return [
        ...beforeTarget,
        {
          ...finalAssistant,
          content: finalAssistant.content || streamedContent || targetAssistant.content,
          meta: {
            ...(finalAssistant.meta || {}),
            ...(streamedEventTimeline.length > 0 ? {
              tool_status: streamedToolStatus,
              event_timeline: streamedEventTimeline,
            } : {}),
            restoring_generation: false,
            background_generating: false,
          },
        },
      ]
    }

    updateConversationMessages(conversationId, (items) => [
      ...items.slice(0, targetIndex),
      {
        ...targetAssistant,
        content: '',
        meta: {
          restoring_generation: true,
          reasoning_content: '',
        },
      },
    ])

    const updateRegeneratedAssistant = () => {
      updateConversationMessages(conversationId, (items) =>
        items.map((message) =>
          message.id === messageId
            ? {
                ...message,
                content: streamedContent,
                meta: {
                  ...(message.meta || {}),
                  reasoning_content: streamedReasoning,
                  reasoning_visible: Boolean(streamedReasoning),
                  tool_status: streamedToolStatus,
                  event_timeline: streamedEventTimeline,
                },
              }
            : message,
        ),
      )
    }

    try {
      for await (const event of regenerateAssistantStream(conversationId, messageId, {
        enable_thinking: chatThinkingEnabled,
        create_file: toolAvailability.createFile,
        // 复用被重新生成的这条 assistant 的 id：后端先 flush 删旧、再以同 id 建新，
        // 前端流式一直用这个 id，结束不换 key → 不重挂载 → 不上跳。
        client_assistant_message_id: messageId,
      }, abortController.signal, chatMountLocation === 'reader-drawer' ? readerContextRef.current : undefined)) {

        if (event.type === 'reasoning') {
          streamedReasoning += event.text
          // 思考链也按发生顺序编进时间线，让「工具调用后的新思考」排在工具卡片之后而非并回顶部。
          {
            const lastNode = streamedEventTimeline[streamedEventTimeline.length - 1]
            if (lastNode && lastNode.t === 'reasoning') {
              lastNode.text = (lastNode.text as string) + event.text
            } else {
              streamedEventTimeline.push({ t: 'reasoning', text: event.text })
            }
          }
          updateRegeneratedAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'content') {
          streamedContent += event.text
          const lastNode = streamedEventTimeline[streamedEventTimeline.length - 1]
          if (lastNode && lastNode.t === 'text') {
            lastNode.text = (lastNode.text as string) + event.text
          } else {
            streamedEventTimeline.push({ t: 'text', text: event.text })
          }
          updateRegeneratedAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'tool_status') {
          streamedToolStatus = event
          if (event.status === 'start') {
            if (!streamedEventTimeline.some((n) => n.t === 'tool' && n.round === event.round && n.tool === event.tool && n.status === 'start')) {
              streamedEventTimeline.push({
                ...(event as unknown as Record<string, unknown>),
                t: 'tool',
                tool: event.tool,
                status: 'start',
                label: event.label,
                count: null,
                returned_count: null,
                round: event.round,
              })
            }
          } else if (event.status === 'done' || event.status === 'error') {
            if (event.tool === 'add_annotation' && event.status === 'done') {
              window.dispatchEvent(new CustomEvent('sora-annotation-added'))
            }
            const idx = streamedEventTimeline.findIndex(
              (n) => n.t === 'tool' && n.round === event.round && n.status === 'start'
            )
            const node = {
              ...(event as unknown as Record<string, unknown>),
              t: 'tool',
              tool: event.tool,
              status: event.status,
              label: event.label,
              count: event.count ?? null,
              returned_count: event.returned_count ?? null,
              round: event.round,
            }
            if (idx >= 0) {
              streamedEventTimeline[idx] = node
            } else {
              streamedEventTimeline.push(node)
            }
          }
          updateRegeneratedAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'choice_paused') {
          choicePaused = true
          pausedMessageId = event.message_id || messageId
          updateConversationMessages(conversationId, (items) =>
            items.map((message) =>
              message.id === messageId
                ? {
                    ...message,
                    id: pausedMessageId,
                    content: streamedContent,
                    meta: {
                      ...(message.meta || {}),
                      reasoning_content: streamedReasoning,
                      reasoning_visible: Boolean(streamedReasoning),
                      tool_status: streamedToolStatus,
                      event_timeline: streamedEventTimeline,
                      pending_choice: {
                        status: 'pending',
                        choices: event.choices,
                      },
                      restoring_generation: false,
                      background_generating: false,
                    },
                  }
                : message,
            ),
          )
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'error') {
          throw new Error(event.message)
        }

        if (event.type === 'cancelled') {
          await new Promise(resolve => window.setTimeout(resolve, 300))
          const freshMessages = await getConversationMessages(conversationId, { collapse: true })
          replaceConversationMessages(conversationId, normalizeRegeneratedMessages(freshMessages))
          break
        }
        if (event.type === 'done' && event.status) {
          updateConversationMessages(conversationId, (items) =>
            items.map((message) =>
              message.id === messageId
                ? {
                    ...message,
                    meta: {
                      ...(message.meta || {}),
                      ...event.status,
                      tool_status: streamedToolStatus,
                      event_timeline: streamedEventTimeline,
                    restoring_generation: false,
                    background_generating: false,
                    },
                  }
                : message,
            ),
          )
        }
      }

      if (choicePaused) {
        touchConversationLocally(conversationId, {
          lastMessage: streamedContent || undefined,
          updatedAt: new Date().toISOString(),
        })
        refreshConversationTitlesSoon(conversationId)
        return
      }

      if (userStoppedConversationRef.current[conversationId]) {
        touchConversationLocally(conversationId, {
          lastMessage: streamedContent || targetAssistant.content || 'Generation stopped.',
          updatedAt: new Date().toISOString(),
        })
        return
      }

      const freshMessages = await getConversationMessages(conversationId, { collapse: true })
      replaceConversationMessages(conversationId, normalizeRegeneratedMessages(freshMessages))

      // 阶段4b-A：regen 流结束时也刷新 artifact 列表
      listConversationArtifacts(conversationId).then((items) => {
        setArtifactsById((prev) => {
          const next = { ...prev }
          for (const it of items) next[it.artifact_id] = it
          return next
        })
      }).catch(() => { /* silent */ })

      touchConversationLocally(conversationId, {
        lastMessage: streamedContent || targetAssistant.content || 'Regenerated response',
        updatedAt: new Date().toISOString(),
      })
    } catch (error) {
      pendingLocalConversationRef.current = null

      const isBackgroundStreamDetach =
        (error instanceof DOMException && error.name === 'AbortError') ||
        (streamedContent.length > 0 && document.visibilityState !== 'visible')

      const isUserStopped = Boolean(userStoppedConversationRef.current[conversationId])

      if (isBackgroundStreamDetach && !isUserStopped) {
        markAssistantBackgroundGenerating(conversationId, messageId)
        // 后台断开 SSE 时，后端 producer 仍会继续生成；延迟重拉直到后端真实消息落库。
        await refreshConversationMessagesWithRetries(conversationId)
        return
      }

      if (isUserStopped) {
        updateConversationMessages(conversationId, (items) =>
          items.map((message) =>
            message.id === messageId
              ? {
                  ...message,
                  content: streamedContent || 'Generation stopped.',
                  meta: {
                    ...(message.meta || {}),
                    reasoning_content: streamedReasoning,
                    reasoning_visible: Boolean(streamedReasoning),
                    restoring_generation: false,
                    background_generating: false,
                  },
                }
              : message,
          ),
        )
        return
      }

      console.error(error)
      const fallbackErrorContent =
        error instanceof Error && error.message.startsWith('Model API stream failed:')
          ? 'The upstream model provider timed out before sending a response. Please retry in a moment.'
          : error instanceof Error
            ? `Regeneration failed: ${error.message}`
            : 'Regeneration failed'

      updateConversationMessages(conversationId, (items) =>
        items.map((message) =>
          message.id === messageId
            ? {
                ...message,
                content: streamedContent || fallbackErrorContent,
                meta: {
                  ...(message.meta || {}),
                  reasoning_content: streamedReasoning,
                  reasoning_visible: Boolean(streamedReasoning),
                  stream_error: error instanceof Error ? error.message : String(error),
                  restoring_generation: false,
                  background_generating: false,
                },
              }
            : message,
        ),
      )
    } finally {
      const shouldStickToBottom = shouldAutoFollowScrollRef.current
      if (shouldStickToBottom) {
        stickToBottomAfterRenderRef.current = true
      }
      const stoppedByUser = Boolean(userStoppedConversationRef.current[conversationId])
      pendingLocalConversationRef.current = null
      delete streamAbortRef.current[conversationId]
      setConversationSending(conversationId, false)
      if (stoppedByUser) {
        markGenerationStopped(conversationId)
      }
      delete userStoppedConversationRef.current[conversationId]
      window.setTimeout(() => {
        refreshConversationListRef.current?.().catch((error) => console.error(error))
      }, 300)
      if (shouldStickToBottom) {
        settleScrollChatToBottom()
      }
    }
  }

  const sendCurrentMessage = async (overrideText?: string) => {
    if (hasActiveInlineChoice) return
    if (compressingConvs.has(activeConversationId)) return
    if (editingMessageId) return
    if (attachmentUploading) return
    const draftContent = (overrideText ?? chatDraft).trim()
    const hasPendingAttachments = messageAttachmentDisplayRef.current.length > 0 || pendingAttachmentPreview.length > 0
    if (!draftContent && !hasPendingAttachments) return

    let conversationId = activeConversationId
    const scope = activeProject
    const wasDraftConversation = activeConversationId === DRAFT_CONVERSATION_ID
    const draftSessionId = getOrCreateDraftSessionId(scope)
    const pendingConversationId = `${PENDING_CONVERSATION_PREFIX}${draftSessionId}`

    if (!conversationId || !isUuid(conversationId)) {
      const pendingConversation: Conversation = {
        id: pendingConversationId,
        projectId: scope === 'daily' ? null : scope,
        title: 'New chat',
        lastMessage: draftContent || 'Attachment',
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString(),
        archived: false,
        pinned: false,
      }
      setConversations((items) => [
        pendingConversation,
        ...items.filter((item) => item.id !== pendingConversationId),
      ])
      pendingLocalConversationRef.current = pendingConversationId
      recentLocalConversationIdsRef.current.add(pendingConversationId)

      try {
        const created = await createConversation(scope === 'daily' ? null : scope)
        const conversation: Conversation = {
          id: created.id,
          projectId: (created.project_id ?? null) as ProjectId | null,
          title: created.title || 'New chat',
          lastMessage: created.summary || created.carryover_context || 'No messages yet',
          createdAt: created.created_at || null,
          updatedAt: created.updated_at || null,
          archived: Boolean(created.archived),
          pinned: Boolean(created.pinned),
        }

        setConversations((items) => [
          conversation,
          ...items.filter((item) => item.id !== pendingConversationId && item.id !== conversation.id),
        ])
        recentLocalConversationIdsRef.current.delete(pendingConversationId)
        pendingLocalConversationRef.current = conversation.id
        recentLocalConversationIdsRef.current.add(conversation.id)
        setActiveConversationId(conversation.id)
        setActiveProject(scope)
        conversationId = conversation.id

        if (scope !== 'daily') {
          setExpandedProjects((items) => (items.includes(scope) ? items : [...items, scope]))
        }
      } catch (error) {
        setConversations((items) => items.filter((item) => item.id !== pendingConversationId))
        recentLocalConversationIdsRef.current.delete(pendingConversationId)
        if (pendingLocalConversationRef.current === pendingConversationId) {
          pendingLocalConversationRef.current = null
        }
        console.error(error)
        return
      }
    }

    let attachmentsForMessageDisplay = messageAttachmentDisplayRef.current

    if (wasDraftConversation && attachmentsForMessageDisplay.length > 0) {
      try {
        const bindResult = await bindDraftAttachments(draftSessionId, conversationId)
        attachmentsForMessageDisplay = bindResult.attachments
        setConversationAttachments(bindResult.attachments)
        messageAttachmentDisplayRef.current = bindResult.attachments
        window.localStorage.removeItem(getDraftStorageKey(scope))
      } catch (error) {
        console.error(error)
        setAttachmentNotice('Draft attachment bind failed')
        pendingLocalConversationRef.current = null
        return
      }
    }

    const content = draftContent || getAttachmentOnlyMessageText(attachmentsForMessageDisplay)

    // 预分配真实 UUID：乐观占位与后端入库共用同一 id，避免结束时换 key 重挂载导致上跳。
    const userMessageId = newUuid()
    const assistantMessageId = newUuid()
    const optimisticUserMessage: MessageRecord = {
      id: userMessageId,
      conversation_id: conversationId,
      role: 'user',
      content,
      meta: attachmentsForMessageDisplay.length > 0 ? { attachments: attachmentsForMessageDisplay } : undefined,
      created_at: new Date().toISOString(),
    }

    const optimisticAssistantMessage: MessageRecord = {
      id: assistantMessageId,
      conversation_id: conversationId,
      role: 'assistant',
      content: '',
      meta: { reasoning_content: '' },
      created_at: new Date().toISOString(),
    }

    if (overrideText === undefined) setChatDraft('')
    chatTextareaRef.current?.blur()
    setAttachmentNotice('')
    messageAttachmentDisplayRef.current = []
    setPendingAttachmentPreview([])
    const abortController = new AbortController()
    streamAbortRef.current[conversationId] = abortController
    setConversationSending(conversationId, true)
    touchConversationLocally(conversationId, {
      lastMessage: content,
      updatedAt: new Date().toISOString(),
      archived: false,
      projectId: scope === 'daily' ? null : scope,
    })
    updateConversationMessages(conversationId, (items) => [...items, optimisticUserMessage, optimisticAssistantMessage])
    if (shouldAutoFollowScrollRef.current) {
      stickToBottomAfterRenderRef.current = true
    }
    followStreamingScrollIfNeeded()

    let streamedContent = ''
    let streamedReasoning = ''
    let streamedToolStatus: unknown = null
    const streamedEventTimeline: Array<{t: string, [key: string]: unknown}> = []
    let finalTitle: string | null | undefined = null
    let choicePaused = false

    // Render-on-demand with rAF coalescing.
    // Previous implementation throttled to 150ms which made streaming feel
    // chunky once the backend SSE frame rate exceeded ~7 Hz. rAF gives us
    // ~60Hz updates aligned to the browser repaint cycle: smooth, and any
    // burst of multiple events within one frame is naturally coalesced into
    // a single render.
    let pendingRenderFrame: number | null = null
    const renderStreamingAssistant = () => {
      updateConversationMessages(conversationId, (items) =>
        items.map((message) =>
          message.id === assistantMessageId
            ? {
                ...message,
                content: streamedContent,
                meta: {
                  ...(message.meta || {}),
                  reasoning_content: streamedReasoning,
                  reasoning_visible: Boolean(streamedReasoning),
                  tool_status: streamedToolStatus,
                  event_timeline: streamedEventTimeline,
                },
              }
            : message,
        ),
      )
    }
    const updateStreamingAssistant = () => {
      if (pendingRenderFrame !== null) return
      pendingRenderFrame = window.requestAnimationFrame(() => {
        pendingRenderFrame = null
        renderStreamingAssistant()
      })
    }

    try {
      // 统一读 ref 快照：ref 已更新而 state 未重渲染的瞬间，混读会让两个工具同时被选中
      const webSearchOnForTurn = webSearchEnabledForTurnRef.current
      const useWebSearchTool = webSearchOnForTurn && !worthRememberingEnabled
      const useCreateFileTool = toolAvailability.createFile
      const useWorthRemembering = worthRememberingEnabled && !useWebSearchTool
      if (useWebSearchTool) {
        webSearchEnabledForTurnRef.current = false
        setWebSearchEnabledForTurn(false)
      }
      if (useWorthRemembering) setWorthRememberingEnabled(false)
      for await (const event of sendChatMessageStream(conversationId, {
        message: content,
        create_file: useCreateFileTool,
        worth_remembering: useWorthRemembering,
        force_web_search: useWebSearchTool,
        attachment_ids: attachmentsForMessageDisplay.map((attachment) => attachment.id),
        enable_thinking: chatThinkingEnabled,
        client_user_message_id: userMessageId,
        client_assistant_message_id: assistantMessageId,
      }, abortController.signal, chatMountLocation === 'reader-drawer' ? readerContextRef.current : undefined)) {

        if (event.type === 'reasoning') {
          streamedReasoning += event.text
          // 思考链也按发生顺序编进时间线，让「工具调用后的新思考」排在工具卡片之后而非并回顶部。
          {
            const lastNode = streamedEventTimeline[streamedEventTimeline.length - 1]
            if (lastNode && lastNode.t === 'reasoning') {
              lastNode.text = (lastNode.text as string) + event.text
            } else {
              streamedEventTimeline.push({ t: 'reasoning', text: event.text })
            }
          }
          updateStreamingAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'content') {
          streamedContent += event.text
          const lastNode = streamedEventTimeline[streamedEventTimeline.length - 1]
          if (lastNode && lastNode.t === 'text') {
            lastNode.text = (lastNode.text as string) + event.text
          } else {
            streamedEventTimeline.push({ t: 'text', text: event.text })
          }
          updateStreamingAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'tool_status') {
          streamedToolStatus = event
          if (event.status === 'start') {
            if (!streamedEventTimeline.some((n) => n.t === 'tool' && n.round === event.round && n.tool === event.tool && n.status === 'start')) {
              streamedEventTimeline.push({
                ...(event as unknown as Record<string, unknown>),
                t: 'tool',
                tool: event.tool,
                status: 'start',
                label: event.label,
                count: null,
                returned_count: null,
                round: event.round,
              })
            }
          } else if (event.status === 'done' || event.status === 'error') {
            if (event.tool === 'add_annotation' && event.status === 'done') {
              window.dispatchEvent(new CustomEvent('sora-annotation-added'))
            }
            const idx = streamedEventTimeline.findIndex(
              (n) => n.t === 'tool' && n.round === event.round && n.status === 'start'
            )
            const node = {
              ...(event as unknown as Record<string, unknown>),
              t: 'tool',
              tool: event.tool,
              status: event.status,
              label: event.label,
              count: event.count ?? null,
              returned_count: event.returned_count ?? null,
              round: event.round,
            }
            if (idx >= 0) {
              streamedEventTimeline[idx] = node
            } else {
              streamedEventTimeline.push(node)
            }
          }
          renderStreamingAssistant()
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'choice_paused') {
          choicePaused = true
          if (pendingRenderFrame !== null) {
            window.cancelAnimationFrame(pendingRenderFrame)
            pendingRenderFrame = null
          }
          updateConversationMessages(conversationId, (items) =>
            items.map((message) =>
              message.id === assistantMessageId
                ? {
                    ...message,
                    content: streamedContent,
                    meta: {
                      ...(message.meta || {}),
                      reasoning_content: streamedReasoning,
                      reasoning_visible: Boolean(streamedReasoning),
                      tool_status: streamedToolStatus,
                      event_timeline: streamedEventTimeline,
                      pending_choice: {
                        status: 'pending',
                        choices: event.choices,
                      },
                      restoring_generation: false,
                      background_generating: false,
                    },
                  }
                : message,
            ),
          )
          followStreamingScrollIfNeeded()
        }

        if (event.type === 'error') {
          throw new Error(event.message)
        }

        if (event.type === 'done') {
          finalTitle = event.title
          if (event.status) {
            updateConversationMessages(conversationId, (items) =>
              items.map((message) =>
                message.id === assistantMessageId
                  ? {
                      ...message,
                      meta: {
                        ...(message.meta || {}),
                        ...event.status,
                      restoring_generation: false,
                      background_generating: false,
                      },
                    }
                  : message,
              ),
            )
          }
        }
      }

      renderStreamingAssistant()
      followStreamingScrollIfNeeded()

      if (userStoppedConversationRef.current[conversationId]) {
        pendingLocalConversationRef.current = null
        touchConversationLocally(conversationId, {
          title: finalTitle || undefined,
          lastMessage: streamedContent || 'Generation stopped.',
          updatedAt: new Date().toISOString(),
        })
        refreshConversationTitlesSoon(conversationId)
        return
      }

      if (choicePaused) {
        pendingLocalConversationRef.current = null
        touchConversationLocally(conversationId, {
          lastMessage: streamedContent || undefined,
          updatedAt: new Date().toISOString(),
        })
        refreshConversationTitlesSoon(conversationId)
        return
      }

      const freshMessages = await getConversationMessages(conversationId, { collapse: true })
      pendingLocalConversationRef.current = null
      replaceConversationMessages(conversationId, freshMessages)

      // 阶段4b：流式结束时刷新会话 artifact 列表，AI 改的新版本能立即显示
      listConversationArtifacts(conversationId).then((items) => {
        setArtifactsById((prev) => {
          const next = { ...prev }
          for (const it of items) next[it.artifact_id] = it
          return next
        })
      }).catch(() => { /* silent */ })

      touchConversationLocally(conversationId, {
        title: finalTitle || undefined,
        lastMessage: streamedContent || undefined,
        updatedAt: new Date().toISOString(),
      })

      refreshConversationTitlesSoon(conversationId)
    } catch (error) {
      pendingLocalConversationRef.current = null

      const isModelStreamError =
        error instanceof Error && error.message.startsWith('Model API stream failed:')

      const isBackgroundStreamDetach =
        (error instanceof DOMException && error.name === 'AbortError') ||
        // 只把 fetch 的网络断流类 TypeError 当后台断流；
        // 普通代码 TypeError 不能吞，要走下面的错误展示分支
        (error instanceof TypeError && /fetch|network|load failed/i.test(error.message)) ||
        (streamedContent.length > 0 && document.visibilityState !== 'visible')

      const isUserStopped = Boolean(userStoppedConversationRef.current[conversationId])

      if (isBackgroundStreamDetach && !isModelStreamError && !isUserStopped) {
        markAssistantBackgroundGenerating(conversationId, assistantMessageId)
        await refreshConversationMessagesWithRetries(conversationId)
        return
      }

      if (isUserStopped) {
        updateConversationMessages(conversationId, (items) =>
          items.map((message) =>
            message.id === assistantMessageId
              ? {
                  ...message,
                  content: streamedContent || 'Generation stopped.',
                  meta: {
                    ...(message.meta || {}),
                    reasoning_content: streamedReasoning,
                    reasoning_visible: Boolean(streamedReasoning),
                    tool_status: streamedToolStatus,
                    restoring_generation: false,
                    background_generating: false,
                  },
                }
              : message,
          ),
        )
        return
      }

      console.error(error)
      const fallbackErrorContent = isModelStreamError
        ? 'The upstream model provider timed out before sending a response. Please retry in a moment.'
        : 'Restoring generation...'

      updateConversationMessages(conversationId, (items) =>
        items.map((message) =>
          message.id === assistantMessageId
            ? {
                ...message,
                content: streamedContent || fallbackErrorContent,
                meta: {
                  ...(message.meta || {}),
                  reasoning_content: streamedReasoning,
                  reasoning_visible: Boolean(streamedReasoning),
                  stream_error: error instanceof Error ? error.message : String(error),
                  restoring_generation: false,
                  background_generating: false,
                },
              }
            : message,
        ),
      )
    } finally {
      const shouldStickToBottom = shouldAutoFollowScrollRef.current
      if (shouldStickToBottom) {
        stickToBottomAfterRenderRef.current = true
      }
      const stoppedByUser = Boolean(userStoppedConversationRef.current[conversationId])
      pendingLocalConversationRef.current = null
      delete streamAbortRef.current[conversationId]
      setConversationSending(conversationId, false)
      if (stoppedByUser) {
        markGenerationStopped(conversationId)
      }
      delete userStoppedConversationRef.current[conversationId]
      if (shouldStickToBottom) {
        settleScrollChatToBottom()
      }
    }
  }

  const activeProjectLabel = useMemo(() => {
    if (activeProject === 'daily') return 'Daily'
    return projects.find((project) => project.id === activeProject)?.name ?? '项目'
  }, [activeProject])

  const normalizeSidebarSearch = (value: string | null | undefined) => (value || '').toLowerCase().trim()

  const conversationMatchesSidebarSearch = (conversation: Conversation, query: string) => {
    const normalized = normalizeSidebarSearch(query)
    if (!normalized) return true

    const projectName = conversation.projectId
      ? projects.find((project) => project.id === conversation.projectId)?.name || ''
      : 'Daily'

    return [
      conversation.title,
      conversation.lastMessage,
      projectName,
    ].some((value) => normalizeSidebarSearch(value).includes(normalized))
  }

  const sortedProjects = useMemo(
    () => sortProjectsForSidebar(projects),
    [projects],
  )

  const topChatPresets = useMemo(() => parseChatPresets(topApiConfig), [topApiConfig])
  const activeChatPreset = useMemo(() => getActiveChatPreset(topApiConfig), [topApiConfig])
  const activeModel = useMemo(
    () => ({
      id: activeChatPreset?.id || 'chat-model',
      name: activeChatPreset?.name || activeChatPreset?.model || topApiConfig?.chat_model || 'Chat model',
      model: activeChatPreset?.model || topApiConfig?.chat_model || 'Model',
      description: activeChatPreset?.base_url || topApiConfig?.chat_base_url || topApiConfig?.chat_provider || 'Default model from Settings',
    }),
    [activeChatPreset, topApiConfig],
  )

  const activeModelPickerLabel = chatThinkingEnabled ? `${activeModel.name} · Thinking` : activeModel.name
  const activeModelMeta = activeModelPickerLabel

  const selectChatPreset = async (preset: ChatModelPreset) => {
    try {
      const values: Record<string, string> = {
        active_chat_preset_id: preset.id,
        chat_provider: preset.provider,
        chat_model: preset.model,
        chat_base_url: preset.base_url,
        title_model: preset.title_model || preset.model,
        title_base_url: preset.base_url,
      }

      if (topApiConfig?.model_presets) values.model_presets = topApiConfig.model_presets
      if (preset.api_key) {
        values.chat_api_key = preset.api_key
        values.title_api_key = preset.api_key
      }

      await updateApiConfig(values)
      const nextConfig = await getApiConfig()
      setTopApiConfig(nextConfig)
      setModelMenuOpen(false)
    } catch (error) {
      console.error(error)
    }
  }

  const updateActivePresetThinking = async (nextEnabled: boolean) => {
    setChatThinkingEnabled(nextEnabled)

    try {
      await updateAppSetting('chat_enable_thinking', String(nextEnabled))
      window.dispatchEvent(new Event('sora-api-config-updated'))
    } catch (error) {
      console.error(error)
    }
  }

  const dailyConversations = useMemo(
    () => conversations
      .filter((conversation) => conversation.projectId === null && !conversation.archived)
      .filter((conversation) => conversationMatchesSidebarSearch(conversation, sidebarSearchQuery))
      .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned))),
    [conversations, sidebarSearchQuery, projects],
  )

  const activeConversation = useMemo(
    () =>
      activeConversationId === DRAFT_CONVERSATION_ID
        ? null
        : conversations.find((conversation) => conversation.id === activeConversationId) ?? null,
    [activeConversationId, conversations],
  )
  const mobileModelPickerTitle = activeConversation?.title ?? (activeConversationId === DRAFT_CONVERSATION_ID ? 'Sora' : 'New chat')

  const conversationsByProject = (projectId: ProjectId) =>
    conversations
      .filter((conversation) => conversation.projectId === projectId && !conversation.archived)
      .filter((conversation) => conversationMatchesSidebarSearch(conversation, sidebarSearchQuery))
      .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)))

  const archivedConversations = useMemo(
    () => conversations
      .filter((conversation) => conversation.archived)
      .filter((conversation) => conversationMatchesSidebarSearch(conversation, sidebarSearchQuery)),
    [conversations, sidebarSearchQuery, projects],
  )

  const archivedDailyConversations = useMemo(
    () => archivedConversations.filter((conversation) => conversation.projectId === null),
    [archivedConversations],
  )

  const archivedConversationsByProject = (projectId: ProjectId) =>
    archivedConversations.filter((conversation) => conversation.projectId === projectId)

  const refreshConversationTitlesSoon = (conversationId: string) => {
    void conversationId
    const delays = [1200, 2500, 6000, 15000]

    delays.forEach((delay) => {
      window.setTimeout(() => {
        getAllConversations(projects)
          .then((backendConversations) => {
            setConversations((items) => {
              const byId = new Map(backendConversations.map((conversation) => [conversation.id, conversation]))

              return items.map((item) => {
                const fresh = byId.get(item.id)
                if (!fresh) return item

                return {
                  ...item,
                  title: fresh.title || item.title,
                  lastMessage: fresh.summary || fresh.carryover_context || item.lastMessage,
                  createdAt: fresh.created_at || item.createdAt || null,
                  updatedAt: fresh.updated_at || item.updatedAt || null,
                  archived: Boolean(fresh.archived),
                  pinned: Boolean(fresh.pinned),
                }
              })
            })
          })
          .catch((error) => console.error(error))
      }, delay)
    })
  }


  const archiveConversation = async (conversationId: string) => {
    setConversations((items) =>
      items.map((conversation) =>
        conversation.id === conversationId ? { ...conversation, archived: true, pinned: false } : conversation,
      ),
    )
    setConversationMenuId(null)

    try {
      await updateConversation(conversationId, { archived: true, pinned: false })
    } catch (error) {
      console.error(error)
    }
  }

  const unarchiveConversation = async (conversationId: string) => {
    setConversations((items) =>
      items.map((conversation) =>
        conversation.id === conversationId ? { ...conversation, archived: false } : conversation,
      ),
    )
    setConversationMenuId(null)

    try {
      await updateConversation(conversationId, { archived: false })
    } catch (error) {
      console.error(error)
    }
  }

  const togglePinConversation = async (conversationId: string) => {
    const target = conversations.find((conversation) => conversation.id === conversationId)
    if (!target) return

    const nextPinned = !target.pinned

    setConversations((items) =>
      items.map((conversation) =>
        conversation.id === conversationId ? { ...conversation, pinned: nextPinned, ...(nextPinned && { archived: false }) } : conversation,
      ),
    )
    setConversationMenuId(null)

    try {
      await updateConversation(conversationId, { pinned: nextPinned, ...(nextPinned && { archived: false }) })

      const backendConversations = await getAllConversations(projects)
      const normalized = backendConversations.map((conversation) => ({
        id: conversation.id,
        projectId: (conversation.project_id ?? null) as ProjectId | null,
        title: conversation.title || 'New chat',
        lastMessage: conversation.summary || conversation.carryover_context || 'No summary yet',
        createdAt: conversation.created_at || null,
        updatedAt: conversation.updated_at || null,
        archived: Boolean(conversation.archived),
        pinned: Boolean(conversation.pinned),
      }))

      setConversations(normalized)
    } catch (error) {
      console.error(error)
    }
  }

  const deleteConversation = async (conversationId: string) => {
    const previousConversations = conversations

    deletedConversationIdsRef.current.add(conversationId)
    setConversations((items) => items.filter((conversation) => conversation.id !== conversationId))
    clearConversationMessages(conversationId)
    if (activeConversationId === conversationId) {
      setActiveConversationId(DRAFT_CONVERSATION_ID)
      replaceConversationMessages(DRAFT_CONVERSATION_ID, [])
      messageAttachmentDisplayRef.current = []
      setPendingAttachmentPreview([])
      setConversationAttachments([])
    }
    setConversationMenuId(null)

    try {
      await deleteConversationRecord(conversationId)
      await refreshConversationListRef.current?.()
    } catch (error) {
      console.error(error)
      deletedConversationIdsRef.current.delete(conversationId)
      setConversations(previousConversations)
    }
  }

  const startRenameConversation = (conversationId: string) => {
    const conversation = conversations.find((item) => item.id === conversationId)
    setRenamingConversationId(conversationId)
    setRenameDraft(conversation?.title ?? '')
    setConversationMenuId(null)
  }

  const finishRenameConversation = async () => {
    if (!renamingConversationId) return

    const conversationId = renamingConversationId
    const nextTitle = renameDraft.trim()
    const previousTitle = conversations.find((item) => item.id === conversationId)?.title || 'New chat'

    setRenamingConversationId(null)
    setRenameDraft('')

    if (!nextTitle || nextTitle === previousTitle) return

    setConversations((items) =>
      items.map((item) => (item.id === conversationId ? { ...item, title: nextTitle } : item)),
    )

    try {
      await updateConversation(conversationId, { title: nextTitle })
      await refreshConversationListRef.current?.()
    } catch (error) {
      console.error(error)
      setConversations((items) =>
        items.map((item) => (item.id === conversationId ? { ...item, title: previousTitle } : item)),
      )
    }
  }

  const cancelRenameConversation = () => {
    setRenamingConversationId(null)
    setRenameDraft('')
  }

  const touchConversationLocally = (
    conversationId: string,
    updates: Partial<Pick<Conversation, 'title' | 'lastMessage' | 'createdAt' | 'updatedAt' | 'archived' | 'projectId' | 'pinned'>> = {},
  ) => {
    setConversations((items) => {
      const target = items.find((item) => item.id === conversationId)
      if (!target) return items

      const nextTarget = {
        ...target,
        ...updates,
      }

      return [nextTarget, ...items.filter((item) => item.id !== conversationId)]
    })
  }

  const closeSidebarOnMobile = () => {
    // v5：恢复 v2 的"手机 || 覆盖模式才自动关"判定，避免电脑端 flex 点进会话时侧栏被误关
    if (typeof window === 'undefined') return
    const isMobile = window.innerWidth <= 840
    if (!isMobile && !sidebarOverlayMode) return
    if (!sidebarOpen && !sidebarClosing) return
    setSidebarClosing(true)
    window.setTimeout(() => {
      setSidebarOpen(false)
      setSidebarClosing(false)
    }, 200)
  }
  // v5：显式关侧栏（任何场景都走动画），用在顶栏关按钮和 backdrop click
  const closeSidebarAnimated = () => {
    if (!sidebarOpen && !sidebarClosing) return
    setSidebarClosing(true)
    window.setTimeout(() => {
      setSidebarOpen(false)
      setSidebarClosing(false)
    }, 200)
  }

  const openSidebar = () => {
    setSidebarOpen(true)
    // v3：所有场景都触发 opening 类一帧（隐藏起点），下一帧移除触发过渡到常态
    setSidebarOpening(true)
    requestAnimationFrame(() => {
      requestAnimationFrame(() => setSidebarOpening(false))
    })
  }

  const selectConversation = async (conversation: Conversation) => {
    if (!isUuid(conversation.id)) return
    if (conversation.id !== activeConversationId && editingMessageId) {
      const discarded = await discardEditSession()
      if (!discarded) return
    }
    setActiveConversationId(conversation.id)
    setActiveProject(conversation.projectId ?? 'daily')
    setConversationMenuId(null)
    closeSidebarOnMobile()
  }

  const moveConversation = async (conversationId: string, targetProjectId: ProjectId | null) => {
    setConversations((items) =>
      items.map((item) => (item.id === conversationId ? { ...item, projectId: targetProjectId } : item)),
    )
    setConversationMenuId(null)

    if (activeConversationId === conversationId) {
      setActiveProject(targetProjectId ?? 'daily')
    }

    if (targetProjectId) {
      setExpandedProjects((items) => (items.includes(targetProjectId) ? items : [...items, targetProjectId]))
    }

    try {
      await updateConversation(conversationId, { project_id: targetProjectId })

      const backendConversations = await getAllConversations(projects)
      const normalized = backendConversations.map((conversation) => ({
        id: conversation.id,
        projectId: (conversation.project_id ?? null) as ProjectId | null,
        title: conversation.title || 'New chat',
        lastMessage: conversation.summary || conversation.carryover_context || 'No summary yet',
        createdAt: conversation.created_at || null,
        updatedAt: conversation.updated_at || null,
        archived: Boolean(conversation.archived),
        pinned: Boolean(conversation.pinned),
      }))

      setConversations(normalized)
    } catch (error) {
      console.error(error)
    }
  }

  const startNewChat = async (scope: ScopeId = activeProject) => {
    if (editingMessageId) {
      const discarded = await discardEditSession()
      if (!discarded) return
    }
    setActiveProject(scope)
    setActiveConversationId(DRAFT_CONVERSATION_ID)
    replaceConversationMessages(DRAFT_CONVERSATION_ID, [])
    setEditingMessageId(null)
    setEditingMessageDraft('')
    setEditingMessageAttachments([])
    setAttachmentNotice('')
    messageAttachmentDisplayRef.current = []
    setPendingAttachmentPreview([])
    setConversationMenuId(null)

    if (scope !== 'daily') {
      setExpandedProjects((items) => (items.includes(scope) ? items : [...items, scope]))
    }

    closeSidebarOnMobile()
  }

  const [settingsInitialTab, setSettingsInitialTab] = useState<'profile' | 'models' | 'integrations' | 'appearance' | 'data'>('models')

  const [timeGreeting, setTimeGreeting] = useState(() => {
    const hour = new Date().getHours()
    if (hour < 5 || hour >= 21) return 'Moonlit thoughts.'
    if (hour < 9) return 'Still in sleep?'
    if (hour < 12) return 'Morning, good day ahead.'
    if (hour < 15) return 'A little pause?'
    if (hour < 18) return 'Coffee and Sora time?'
    return 'Stay with Sora.'
  })
  useEffect(() => {
    const updateGreeting = () => {
      const hour = new Date().getHours()
      let g = 'Stay with Sora.'
      if (hour < 5 || hour >= 21) g = 'Moonlit thoughts.'
      else if (hour < 9) g = 'Still in sleep?'
      else if (hour < 12) g = 'Morning, good day ahead.'
      else if (hour < 15) g = 'A little pause?'
      else if (hour < 18) g = 'Coffee and Sora time?'
      setTimeGreeting(g)
    }
    const interval = setInterval(updateGreeting, 60_000)
    return () => clearInterval(interval)
  }, [])

  const openModalWithMobileSidebarClosing = (open: () => void) => {
    open()
    closeSidebarOnMobile()
  }

  const openSettings = (targetTab: 'profile' | 'models' | 'integrations' | 'appearance' | 'data' = 'profile') => {
    setSettingsInitialTab(targetTab)
    setModal(null)
    openModalWithMobileSidebarClosing(() => setModal('settings'))
  }

  const refreshReaderCategories = useCallback(async () => {
    try { setReaderCategories(await listBookCategories()) }
    catch { /* ignore */ }
  }, [])
  useEffect(() => {
    if (activeView === 'reader') void refreshReaderCategories()
  }, [activeView, refreshReaderCategories])
  const confirmCreateReaderCategory = useCallback(async () => {
    const name = readerNewCatDraft.trim()
    if (!name) return
    try {
      await createBookCategory(name)
      await refreshReaderCategories()
      setReaderCategoryFilter(name)
      setReaderNewCatDraft('')
      setReaderNewCatOpen(false)
    } catch (err) { console.error(err) }
  }, [readerNewCatDraft, refreshReaderCategories])
  const doDeleteReaderCategory = useCallback(async (name: string) => {
    if (!name) return
    try {
      await deleteBookCategory(name)
      await refreshReaderCategories()
      if (readerCategoryFilter === name) setReaderCategoryFilter('all')
    } catch (err) { console.error(err) }
  }, [refreshReaderCategories, readerCategoryFilter])

  const effectiveView: EffectiveView = activeView === 'life' ? activeLifeSubview : activeView

  const lifeSubviewTitle: Record<LifeSubview, string> = {
    overview: 'Life',
    moments: 'Moments',
    calendar: 'Calendar',
    console: 'Console',
  }

  const [isDraggingDrawer, setIsDraggingDrawer] = useState(false)
  const [readerDrawerListOpen, setReaderDrawerListOpen] = useState(false)
  const [drawerModelMenuOpen, setDrawerModelMenuOpen] = useState(false)
  const drawerModelMenuRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!drawerModelMenuOpen) return
    const onDown = (e: MouseEvent) => {
      if (drawerModelMenuRef.current && !drawerModelMenuRef.current.contains(e.target as Node)) {
        setDrawerModelMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [drawerModelMenuOpen])
  useEffect(() => { if (!readerDrawerOpen) setReaderDrawerListOpen(false) }, [readerDrawerOpen])
  useEffect(() => { window.localStorage.setItem('reader-drawer-width', String(readerDrawerWidth)) }, [readerDrawerWidth])
  useEffect(() => {
    if (!isDraggingDrawer) return
    const onMove = (e: MouseEvent) => {
      const w = Math.min(800, Math.max(320, window.innerWidth - e.clientX))
      setReaderDrawerWidth(w)
    }
    const onUp = () => setIsDraggingDrawer(false)
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'col-resize'
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
      document.body.style.userSelect = ''
      document.body.style.cursor = ''
    }
  }, [isDraggingDrawer])
  const chatMountLocation: 'main' | 'reader-drawer' | 'hidden' = activeView === 'chat' ? 'main' : (activeView === 'reader' && readerDrawerOpen) ? 'reader-drawer' : 'hidden'

  // C3 Step 2: 陪读 chat 上下文 ref。ReaderPage 内 book/chapter/page 等状态变化时
  // 通过 onContextChange 更新 ref.current，三条流调用时按需读取
  // （用 ref 避免每次翻页/选划线都 rerender App）。
  const readerContextRef = useRef<ReaderContext | null>(null)
  const handleReaderContextChange = useCallback((ctx: ReaderContext | null) => {
    readerContextRef.current = ctx
  }, [])
  // C3 Step 1d-2: overlay mode when squeezed under CHAT_SAFE_MIN, mirrors artifactPanelOverlayMode
  // auto-close sidebar when drawer opens (mirrors openArtifactPanel v7 behavior)
  useEffect(() => {
    if (readerDrawerOpen && sidebarOpen) closeSidebarAnimated()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readerDrawerOpen])
  // auto-close drawer when window shrinks below LAYOUT_OVERLAY_WIDTH (mirrors sidebar v9)
  // C3: 窗口缩小时不自动关 drawer，改成让 overlay-mode 全屏覆盖处理（参考 artifact 的做法）
  const activeViewTitle =
    activeView === 'life'
      ? lifeSubviewTitle[activeLifeSubview]
      : ({ chat: 'Sora', reader: 'Reader', memory: 'Memory' } as const)[activeView]

  const mainViewItems: Array<{ id: MainView; label: string; icon: React.ReactNode }> = [
    { id: 'chat', label: 'Chat', icon: <MessageCircle size={17} /> },
    { id: 'life', label: 'Life', icon: <Sparkles size={17} /> },
    { id: 'memory', label: 'Memory', icon: <Brain size={17} /> },
    { id: 'reader', label: 'Reader', icon: <BookOpen size={17} /> },
  ]

  const mobileBottomViewItems = mainViewItems


  const openActiveMemories = async () => {
    const changed = await changeActiveView('memory')
    if (!changed) return
    setMemoryArchiveMode(false)
    setMemoryToolView('memory')
    setMemorySourceFilter('not_consolidated')
    setMemoryLockedOnly(false)
    setMemorySearchQuery('')
    if (activeProject === 'daily') {
      setMemoryScopeFilter('all')
    } else {
      setMemoryScopeFilter(`project:${activeProject}`)
      setMemoryProjectsOpen(true)
    }
    closeSidebarOnMobile()
  }

  const loadMemoryPage = async (options: { silent?: boolean } = {}) => {
    const silent = options.silent === true
    if (!silent) setMemoryLoading(true)
    setMemoryError('')
    try {
      const memories = await getMemories(null, 'all', memoryArchiveMode)
      setMemoryRecords(memories)
    } catch (error) {
      setMemoryError(error instanceof Error ? error.message : 'Memory load failed')
    } finally {
      if (!silent) setMemoryLoading(false)
      memoryFirstLoadDoneRef.current = true
    }
  }

  const switchMemoryArchiveMode = (nextArchiveMode: boolean) => {
    setMemoryRecords([])
    setMemoryLoading(false)
    setMemoryError('')
    setMemoryEditingId(null)
    setMemoryExpandedIds([])
    setMemoryOverflowIds([])
    setMemoryArchiveMode(nextArchiveMode)
  }

  useEffect(() => {
    if (activeView !== 'memory') return
    let cancelled = false
    let syncing = false

    const refreshMemoryPage = async (silent = true) => {
      if (cancelled) return
      if (memoryEditingId || memoryBusyId) return
      if (syncing) return

      syncing = true
      try {
        await loadMemoryPage({ silent })
      } catch (error) {
        console.error(error)
      } finally {
        syncing = false
      }
    }

    if (syncVersions?.memories && memoryRecords.length > 0) {
      refreshMemoryPage(true)
    } else {
      loadMemoryPage({ silent: false }).catch((error) => console.error(error))
    }

    return () => {
      cancelled = true
    }
  }, [activeView, memoryEditingId, memoryBusyId, memoryArchiveMode, syncVersions?.memories, memoryRecords.length])

  const formatMemoryDate = (value?: string | null) => {
    if (!value) return 'No date'
    const parsed = new Date(value)
    if (Number.isNaN(parsed.getTime())) return value.slice(0, 10)
    return new Intl.DateTimeFormat('en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }).format(parsed)
  }

  const memoryProjectName = (memory: MemoryRecord) =>
    memory.project_name || projects.find((project) => project.id === memory.project_id)?.name || 'Project'

  const memoryDisplayScore = (memory: MemoryRecord) => {
    const heat = Math.max(0, Math.min(Number(memory.heat ?? 0), 1))
    const activeTime = Date.parse(memory.last_active || memory.updated_at || memory.created_at || '')
    if (!Number.isFinite(activeTime)) return heat * 0.75
    const ageDays = Math.max(0, (Date.now() - activeTime) / 86400000)
    const recentActiveBonus = Math.exp(-ageDays / 14)
    return heat * 0.75 + recentActiveBonus * 0.25
  }

  const filteredMemoryRecords = useMemo(() => {
    const query = memorySearchQuery.trim().toLowerCase()

    return memoryRecords.filter((memory) => {
      const scope = memory.project_id ? 'project' : 'daily'
      if (memoryScopeFilter === 'daily' && scope !== 'daily') return false
      if (memoryScopeFilter === 'project' && scope !== 'project') return false
      if (memoryScopeFilter.startsWith('project:') && memory.project_id !== memoryScopeFilter.slice('project:'.length)) return false
      if (!memoryArchiveMode) {
        if (memorySourceFilter === 'consolidated' && (memory.source || 'chat') !== 'consolidation') return false
        if (memorySourceFilter === 'not_consolidated' && (memory.source || 'chat') === 'consolidation') return false
        if (memoryLockedOnly && !memory.locked) return false
      }

      if (!query) return true
      const haystack = [
        memory.content,
        memory.summary || '',
        memory.category || '',
        memory.source || '',
        memoryProjectName(memory),
        ...(memory.tags || []),
      ].join(' ').toLowerCase()
      return haystack.includes(query)
    }).sort((a, b) => {
      if (a.locked !== b.locked) return a.locked ? -1 : 1
      const scoreDiff = memoryDisplayScore(b) - memoryDisplayScore(a)
      if (Math.abs(scoreDiff) > 0.0001) return scoreDiff
      const createdDiff = Date.parse(b.created_at || '') - Date.parse(a.created_at || '')
      if (createdDiff !== 0) return createdDiff
      return String(b.id || '').localeCompare(String(a.id || ''))
    })
  }, [memoryRecords, memorySearchQuery, memoryScopeFilter, memorySourceFilter, memoryLockedOnly, memoryArchiveMode, projects])

  const createMemoryFromPage = async () => {
    const content = memoryCreateDraft.trim()
    if (!content) return
    const projectId = memoryCreateScope.startsWith('project:') ? memoryCreateScope.slice('project:'.length) : null

    setMemoryBusyId('create')
    setMemoryError('')
    try {
      const created = await createMemoryRecord({
        content,
        project_id: projectId,
        source: 'manual',
      })
      setMemoryRecords((items) => [created, ...items])
      setMemoryCreateDraft('')
      setMemoryCreateOpen(false)
    } catch (error) {
      setMemoryError(error instanceof Error ? error.message : 'Memory create failed')
    } finally {
      setMemoryBusyId(null)
    }
  }

  const getDefaultMemoryCreateScope = () => {
    if (memoryScopeFilter.startsWith('project:')) return memoryScopeFilter
    if (memoryScopeFilter === 'project') {
      const firstProject = sortProjectsForSidebar(projects)[0]
      if (firstProject) return `project:${firstProject.id}`
    }
    return 'daily'
  }

  const openMemoryCreate = () => {
    setMemoryCreateScope(getDefaultMemoryCreateScope())
    setMemoryCreateScopeOpen(false)
    setMemoryCreateOpen(true)
  }

  const measureMemoryOverflow = () => {
    window.requestAnimationFrame(() => {
      const overflowIds = Array.from(document.querySelectorAll<HTMLElement>('.memory-content-text'))
        .filter((element) => element.scrollHeight > element.clientHeight + 2)
        .map((element) => element.dataset.memoryId || '')
        .filter(Boolean)
      setMemoryOverflowIds(overflowIds)
    })
  }

  useEffect(() => {
    if (activeView !== 'memory') return
    measureMemoryOverflow()
    window.addEventListener('resize', measureMemoryOverflow)
    return () => window.removeEventListener('resize', measureMemoryOverflow)
  }, [activeView, filteredMemoryRecords, memoryExpandedIds])

  const toggleMemoryPageExpanded = (memoryId: string) => {
    setMemoryExpandedIds((ids) => ids.includes(memoryId) ? ids.filter((id) => id !== memoryId) : [...ids, memoryId])
  }

  const startMemoryPageEdit = (memory: MemoryRecord) => {
    setMemoryEditingId(memory.id)
    setMemoryEditingText(memory.content)
  }

  const saveMemoryPageEdit = async () => {
    if (!memoryEditingId) return
    const content = memoryEditingText.trim()
    if (!content) return

    const id = memoryEditingId
    setMemoryEditingId(null)
    setMemoryEditingText('')
    setMemoryBusyId(id)
    setMemoryError('')
    try {
      const updated = await updateMemoryRecord(id, { content })
      setMemoryRecords((items) => items.map((item) => item.id === id ? { ...item, ...updated } : item))
    } catch (error) {
      setMemoryEditingId(id)
      setMemoryEditingText(content)
      setMemoryError(error instanceof Error ? error.message : 'Memory update failed')
    } finally {
      setMemoryBusyId(null)
    }
  }

  const toggleMemoryPageLock = async (memory: MemoryRecord) => {
    setMemoryBusyId(memory.id)
    setMemoryError('')
    try {
      const updated = await updateMemoryRecord(memory.id, { locked: !memory.locked })
      setMemoryRecords((items) => items.map((item) => item.id === memory.id ? { ...item, ...updated } : item))
    } catch (error) {
      setMemoryError(error instanceof Error ? error.message : 'Memory lock update failed')
    } finally {
      setMemoryBusyId(null)
    }
  }

  const deleteMemoryFromPage = async () => {
    if (!memoryDeleteConfirmId) return
    const id = memoryDeleteConfirmId
    setMemoryBusyId(id)
    setMemoryError('')
    try {
      await deleteMemoryRecord(id)
      setMemoryRecords((items) => items.filter((item) => item.id !== id))
      setMemoryDeleteConfirmId(null)
    } catch (error) {
      setMemoryError(error instanceof Error ? error.message : 'Memory delete failed')
    } finally {
      setMemoryBusyId(null)
    }
  }

  const consolidateMemoryFromPage = async () => {
    const projectId = memoryScopeFilter.startsWith('project:') ? memoryScopeFilter.slice('project:'.length) : null
    const canConsolidateScope = memoryScopeFilter === 'daily' || memoryScopeFilter.startsWith('project:')
    if (!canConsolidateScope) {
      setMemoryError('Choose Daily or a single project before consolidating memories.')
      return
    }
    if (memorySourceFilter === 'consolidated') {
      setMemoryError('Switch to active memories before consolidating.')
      return
    }

    setMemoryBusyId('consolidate')
    setMemoryError('')
    try {
      await consolidateMemoryRecords(projectId, memoryConsolidateDeleteSources)
      await loadMemoryPage()
      setMemorySourceFilter('not_consolidated')
      setMemoryConsolidateOpen(false)
    } catch (error) {
      setMemoryError(error instanceof Error ? error.message : 'Memory consolidation failed')
    } finally {
      setMemoryBusyId(null)
    }
  }

  const renderMemoryView = () => (
    <section className="memory-view" aria-label="Memory">
      <div className="memory-panel">
        <header className="memory-page-head">
            <div className="page-title-lockup memory-title-lockup">
              <h1>{memoryArchiveMode ? 'Memory Archive' : 'Memory'}</h1>
              <p>
                <span>{memoryArchiveMode ? 'Archived memories' : 'Everything Sora memorized'}</span>
                <span className="memory-title-count">
                  <strong>{filteredMemoryRecords.length}</strong> shown
                  <em>{memoryRecords.length} {memoryArchiveMode ? 'archived' : 'active'}</em>
                </span>
              </p>
            </div>
          {!memoryArchiveMode && (
          <div className="memory-page-actions">
            <button
              className={memoryConsolidateOpen ? 'memory-consolidate-trigger open' : 'memory-consolidate-trigger'}
              type="button"
              onClick={() => setMemoryConsolidateOpen((value) => !value)}
              disabled={memoryBusyId === 'consolidate' || memoryLoading || filteredMemoryRecords.length < 2 || memorySourceFilter === 'consolidated'}
            >
              Consolidate
            </button>
            {memoryConsolidateOpen && (
              <div className="memory-consolidate-popover" onPointerDown={(e) => e.stopPropagation()}>
                <strong>Consolidate</strong>
                <label>
                  <input
                    type="checkbox"
                    checked={memoryConsolidateDeleteSources}
                    onChange={(event) => setMemoryConsolidateDeleteSources(event.target.checked)}
                  />
                  Delete source memories
                </label>
                <div>
                  <button type="button" onClick={() => setMemoryConsolidateOpen(false)}>
                    Cancel
                  </button>
                  <button type="button" className="primary" onClick={consolidateMemoryFromPage} disabled={memoryBusyId === 'consolidate'}>
                    {memoryBusyId === 'consolidate' ? 'Working...' : 'Consolidate'}
                  </button>
                </div>
              </div>
            )}
          </div>
          )}
        </header>

        <div className="memory-toolbar">
          <label className="memory-search">
              <span className="memory-search-ghost" aria-hidden="true">
                <Search size={15} />
                <span>Search memories</span>
              </span>
              <input
                type="search"
                value={memorySearchQuery}
                onChange={(event) => setMemorySearchQuery(event.target.value)}
                placeholder=" "
                aria-label="Search memories"
              />
            </label>
        </div>

        {memoryCreateOpen && (
          <div className="memory-create-backdrop" onMouseDown={() => { setMemoryCreateScopeOpen(false); setMemoryCreateOpen(false) }}>
            <section className="memory-create-panel" onMouseDown={(event) => event.stopPropagation()}>
              <div className="memory-create-head">
                <div className="scope-picker">
                  <button
                    type="button"
                    className="scope-picker-trigger"
                    onClick={() => setMemoryCreateScopeOpen((value) => !value)}
                    aria-haspopup="listbox"
                    aria-expanded={memoryCreateScopeOpen}
                  >
                    {getScopePickerLabel(memoryCreateScope)}
                  </button>
                  {memoryCreateScopeOpen && (
                    <div className="scope-picker-menu" role="listbox">
                      <button
                        type="button"
                        className={memoryCreateScope === 'daily' ? 'active' : ''}
                        onClick={() => {
                          setMemoryCreateScope('daily')
                          setMemoryCreateScopeOpen(false)
                        }}
                      >
                        Daily
                      </button>
                      {sortProjectsForSidebar(projects).map((project) => {
                        const value = `project:${project.id}`
                        return (
                          <button
                            key={project.id}
                            type="button"
                            className={memoryCreateScope === value ? 'active' : ''}
                            onClick={() => {
                              setMemoryCreateScope(value)
                              setMemoryCreateScopeOpen(false)
                            }}
                          >
                            {project.name}
                          </button>
                        )
                      })}
                    </div>
                  )}
                </div>
                <button type="button" onClick={() => { setMemoryCreateScopeOpen(false); setMemoryCreateOpen(false) }} aria-label="Close new memory">
                  <X size={14} />
                </button>
              </div>
              <textarea
                value={memoryCreateDraft}
                onChange={(event) => setMemoryCreateDraft(event.target.value)}
                placeholder="Write a manual memory..."
                autoFocus
              />
              <div className="memory-create-actions">
                <span>{memoryCreateScope.startsWith('project:') ? 'Project memory' : 'Daily memory'}</span>
                <button type="button" className="memory-create-cancel" onClick={() => { setMemoryCreateScopeOpen(false); setMemoryCreateOpen(false) }}>
                  Cancel
                </button>
                <button type="button" className="memory-create-submit" onClick={createMemoryFromPage} disabled={!memoryCreateDraft.trim() || memoryBusyId === 'create'} aria-label="Create memory">
                  +
                </button>
              </div>
            </section>
          </div>
        )}

        {memoryError && <div className="memory-error">{memoryError}</div>}

        <div className="memory-list">
          {(memoryLoading || !memoryFirstLoadDoneRef.current) && memoryRecords.length === 0 ? (
            <div className="memory-empty">Loading memories...</div>
          ) : filteredMemoryRecords.length === 0 ? (
            <div className="memory-empty">{memoryArchiveMode ? 'No archived memories match this view.' : 'No memories match this view.'}</div>
          ) : filteredMemoryRecords.map((memory) => {
            const isEditing = memoryEditingId === memory.id
            const source = memory.source || 'chat'
            const scope = memory.project_id ? memoryProjectName(memory) : 'Daily'
            const createdTime = Date.parse(memory.created_at || '')
            const contentUpdatedTime = Date.parse(memory.content_updated_at || '')
            const wasContentUpdated = Number.isFinite(createdTime) && Number.isFinite(contentUpdatedTime) && contentUpdatedTime > createdTime + 1000
            const displayDate = wasContentUpdated ? memory.content_updated_at : memory.created_at

            return (
              <article className={`memory-card ${memory.locked ? 'locked' : ''}`} key={memory.id}>
                <div className="memory-card-main">
                  <div className="memory-card-title">
                    <strong>{formatMemoryDate(displayDate)}</strong>
                    <span>{source}{memory.project_id ? ` / project · ${scope}` : ` / ${scope}`}{wasContentUpdated ? ' · updated' : ''}</span>
                  </div>
                  {isEditing ? (
                    <div className="memory-edit-box">
                      <textarea
                        value={memoryEditingText}
                        onChange={(event) => setMemoryEditingText(event.target.value)}
                        className={memoryEditingText.length > 90 ? 'expanded' : ''}
                      />
                      <div>
                        <button type="button" onClick={saveMemoryPageEdit} disabled={!memoryEditingText.trim()}>Save</button>
                        <button type="button" onClick={() => setMemoryEditingId(null)}>Cancel</button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <p
                        className={memoryExpandedIds.includes(memory.id) ? 'memory-content-text expanded' : 'memory-content-text'}
                        data-memory-id={memory.id}
                      >
                        {memory.content}
                      </p>
                      {(memoryOverflowIds.includes(memory.id) || memoryExpandedIds.includes(memory.id)) && (
                        <button className="memory-inline-expand" type="button" onClick={() => toggleMemoryPageExpanded(memory.id)}>
                          {memoryExpandedIds.includes(memory.id) ? '▴ Collapse' : '▾ Expand'}
                        </button>
                      )}
                    </>
                  )}

                </div>
                <aside className="memory-card-side">
                  <div className="memory-card-actions">
                    <button className={memory.locked ? 'memory-action-lock active' : 'memory-action-lock'} type="button" onClick={() => toggleMemoryPageLock(memory)} disabled={memoryBusyId === memory.id} aria-label={memory.locked ? 'Unlock memory' : 'Lock memory'}>
                      {memory.locked ? <Lock size={14} /> : <Unlock size={14} />}
                    </button>
                    <button type="button" onClick={() => startMemoryPageEdit(memory)} disabled={memoryBusyId === memory.id} aria-label="Edit memory">
                      <SquarePen size={14} />
                    </button>
                    <button className="danger" type="button" onClick={() => setMemoryDeleteConfirmId(memory.id)} disabled={memoryBusyId === memory.id} aria-label="Delete memory">
                      <Trash2 size={14} />
                    </button>
                  </div>
                </aside>
              </article>
            )
          })}
        </div>
      </div>

      {!memoryArchiveMode && (
      <button
        className="memory-create-fab"
        type="button"
        onClick={openMemoryCreate}
        aria-label="New memory"
      >
        <Plus size={22} />
      </button>
      )}

      {memoryDeleteConfirmId && (
        <div className="moment-modal-backdrop" onMouseDown={() => setMemoryDeleteConfirmId(null)}>
          <div className="moment-delete-modal" onMouseDown={(event) => event.stopPropagation()}>
            <strong>Delete this memory?</strong>
            <span>This only removes the selected memory record.</span>
            <div>
              <button type="button" onClick={() => setMemoryDeleteConfirmId(null)}>Cancel</button>
              <button className="danger" type="button" onClick={deleteMemoryFromPage} disabled={memoryBusyId === memoryDeleteConfirmId}>Delete</button>
            </div>
          </div>
        </div>
      )}
    </section>
  )


  const measureMomentOverflow = () => {
    window.requestAnimationFrame(() => {
      const overflowIds = Array.from(document.querySelectorAll<HTMLElement>('.moment-content-text'))
        .filter((element) => element.scrollHeight > element.clientHeight + 2)
        .map((element) => element.dataset.momentId || '')
        .filter(Boolean)
      setMomentOverflowIds(overflowIds)
    })
  }

  useEffect(() => {
    if (!(activeView === 'life' && activeLifeSubview === 'moments')) return
    measureMomentOverflow()
    window.addEventListener('resize', measureMomentOverflow)
    return () => window.removeEventListener('resize', measureMomentOverflow)
  }, [activeView, activeLifeSubview, visibleMoments, momentsArchiveMode, momentExpandedIds])

  const toggleMomentExpanded = (momentId: string) => {
    setMomentExpandedIds((ids) => ids.includes(momentId) ? ids.filter((id) => id !== momentId) : [...ids, momentId])
  }

  const renderMomentMetaRow = (moment: MomentRecord) => (
    <div className="moment-card-meta-row">
      <div className="moment-card-inline-actions">
        <button
          type="button"
          className={moment.locked ? 'moment-action-lock active' : 'moment-action-lock'}
          onClick={() => toggleMomentLocked(moment)}
          disabled={momentBusyId === moment.id}
          aria-label={moment.locked ? 'Unlock moment' : 'Lock moment'}
          title={moment.locked ? 'Unlock' : 'Lock'}
        >
          {moment.locked ? <Lock size={14} /> : <Unlock size={14} />}
        </button>
        <button
          type="button"
          className="moment-action-reply"
          onClick={() => setMomentReplyOpen((items) => ({ ...items, [moment.id]: !items[moment.id] }))}
          aria-label="Reply"
        >
          <MessageSquare size={14} />
        </button>
        <button
          type="button"
          className="danger"
          onClick={() => setMomentDeleteConfirmId(moment.id)}
          aria-label="Delete"
        >
          <Trash2 size={14} />
        </button>
      </div>
      <span className="moment-card-time">{formatMomentTime(moment.created_at)}</span>
    </div>
  )

  const toggleMomentComments = async (moment: MomentRecord) => {
    const isOpen = Boolean(momentCommentsOpen[moment.id])
    if (isOpen) {
      setMomentCommentsOpen((items) => ({ ...items, [moment.id]: false }))
      return
    }

    if (momentsArchiveMode && (moment.comment_count || 0) > 0 && (moment.comments || []).length === 0) {
      setMomentBusyId(moment.id)
      setMomentsError('')
      try {
        const loaded = await getMomentRecord(moment.id)
        setMoments((items) => items.map((item) => item.id === moment.id ? { ...item, ...loaded } : item))
      } catch (error) {
        setMomentsError(error instanceof Error ? error.message : 'Moment comments load failed')
        return
      } finally {
        setMomentBusyId(null)
      }
    }

    setMomentCommentsOpen((items) => ({ ...items, [moment.id]: true }))
  }

  const renderMomentsView = () => (
    <section
      className="moments-view"
      aria-label="Moments"
      onMouseDown={(event) => {
        const target = event.target as HTMLElement
        if (target.closest('.moment-reply-row') || target.closest('.moment-action-reply')) return
        setMomentReplyOpen({})
      }}
    >
      <div className="moments-panel">
        <div className="moments-head">
            <div className="page-title-lockup moments-title-lockup">
              <h1>{momentsArchiveMode ? 'Moment Archive' : 'Moment'}</h1>
              <p>{momentsArchiveMode ? 'Archived moments with Sora' : 'Moments with Sora'}</p>
            </div>
          </div>

        <div className="moments-toolbar">
          <label className="memory-search moments-search">
            <span className="memory-search-ghost" aria-hidden="true">
              <Search size={15} />
              <span>Search moments</span>
            </span>
            <input
              type="search"
              value={momentSearchQuery}
              onChange={(event) => setMomentSearchQuery(event.target.value)}
              placeholder=" "
              aria-label="Search moments"
            />
          </label>
        </div>

        {momentsError && <div className="moments-error">{momentsError}</div>}
        {(momentsLoading || !momentsFirstLoadDoneRef.current) && moments.length === 0 ? (
          <div className="memory-empty">Moments loading......</div>
        ) : visibleMoments.length === 0 ? (
          <div className="memory-empty">{momentsArchiveMode ? 'No archived moments match this view.' : 'No moments match this view.'}</div>
        ) : (
          <div className="moments-list">
            {visibleMoments.map((moment) => {
              const isUserMoment = moment.source_type === 'manual'
              const sourceLabel = isUserMoment ? 'manual' : (moment.scope === 'project' ? 'project' : 'daily')
              const comments = moment.comments || []
              const commentsExpanded = Boolean(momentCommentsOpen[moment.id])
              const hasLazyArchiveComments = momentsArchiveMode && (moment.comment_count || 0) > 0 && comments.length === 0
              const visibleComments = momentsArchiveMode
                ? (commentsExpanded ? comments : [])
                : (commentsExpanded ? comments : comments.slice(0, 2))

              return (
                <div className="moment-card-wrap" key={moment.id}>
                  <article className="moment-card">
                  <div className="moment-card-head">
                    <div className="moment-profile">
                      <div className={`moment-avatar ${isUserMoment ? 'user' : 'sora'}`} aria-hidden="true" />
                      <div className="moment-author-block">
                        <strong>{isUserMoment ? 'Me' : 'Sora'}</strong>
                        <span className="moment-source-pill">{sourceLabel}</span>
                      </div>
                    </div>
                  </div>

                  <div className={momentExpandedIds.includes(moment.id) ? 'moment-content-wrap expanded' : 'moment-content-wrap'}>
                      <p
                        className={momentExpandedIds.includes(moment.id) ? 'moment-content moment-content-text expanded' : 'moment-content moment-content-text'}
                        data-moment-id={moment.id}
                      >
                        {moment.content}
                      </p>
                      {(momentOverflowIds.includes(moment.id) || momentExpandedIds.includes(moment.id)) && (
                        <button className="moment-inline-expand" type="button" onClick={() => toggleMomentExpanded(moment.id)}>
                          {momentExpandedIds.includes(moment.id) ? 'Collapse' : 'Expand'}
                        </button>
                      )}
                    </div>

                  {getMomentImages(moment).length > 0 && (
                    <div className="moment-image-grid">
                      {getMomentImages(moment).map((image) => (
                        <img key={image.url} src={image.url} alt={image.filename || 'Moment image'} loading="lazy" />
                      ))}
                    </div>
                  )}

                    {renderMomentMetaRow(moment)}

                  {(comments.length > 0 || hasLazyArchiveComments) && (
                    <div className="moment-comments">
                      {visibleComments.map((comment) => (
                        <div className={`moment-comment ${comment.role}`} key={comment.id}>
                          <strong
                            className={comment.role === 'assistant' ? 'moment-comment-avatar sora' : 'moment-comment-avatar user'}
                            aria-label={comment.role === 'assistant' ? 'Sora' : (comment.author || 'Me')}
                          />
                          <span className="moment-comment-body">
                            <b>{comment.role === 'assistant' ? 'Sora' : 'Me'}</b>
                            <span>{comment.content}</span>
                          </span>
                        </div>
                      ))}
                      {(momentsArchiveMode ? (moment.comment_count || comments.length) > 0 : comments.length > 2) && (
                        <button
                          type="button"
                          className="moment-comments-toggle"
                          onClick={() => toggleMomentComments(moment)}
                          disabled={momentBusyId === moment.id}
                        >
                          {commentsExpanded ? 'Show less' : (momentsArchiveMode ? `Show comments (${moment.comment_count || comments.length})` : `Show ${comments.length - 2} more`)}
                        </button>
                      )}
                    </div>
                  )}

                  {momentReplyOpen[moment.id] && (
                    <div className="moment-reply-row">
                      <textarea
                        id={`moment-reply-${moment.id}`}
                        value={momentReplyDrafts[moment.id] || ''}
                        onChange={(event) => setMomentReplyDrafts((items) => ({ ...items, [moment.id]: event.target.value }))}
                        onKeyDown={(event) => {
                          if (
                            !isMobileViewport() &&
                            event.key === 'Enter' &&
                            !event.shiftKey &&
                            !event.nativeEvent.isComposing
                          ) {
                            event.preventDefault()
                            sendMomentReply(moment)
                          }
                        }}
                        placeholder="Comment..."
                        rows={1}
                        autoFocus
                      />
                      <button
                        type="button"
                        className={`moment-reply-send ${(momentReplyDrafts[moment.id] || '').trim() ? 'ready' : ''}`}
                        onClick={() => sendMomentReply(moment)}
                        disabled={momentBusyId === moment.id}
                        aria-label="Send reply"
                      >
                        <Send size={15} />
                      </button>
                    </div>
                  )}
                </article>
                </div>
              )
            })}
          </div>
        )}
      </div>
      {!momentsArchiveMode && (
        <button
          type="button"
          className="moment-compose-fab"
          onClick={openMomentComposer}
          aria-label="Write a moment"
        >
          <Plus size={20} />
        </button>
      )}

      {momentComposerOpen && (
        <div className="moment-modal-backdrop" onMouseDown={() => { setMomentComposerScopeOpen(false); setMomentComposerOpen(false) }}>
          <div className="moment-compose-modal" onMouseDown={(event) => event.stopPropagation()}>
            <div className="moment-compose-page-head">
              <div className="scope-picker">
                <button
                  type="button"
                  className="scope-picker-trigger"
                  onClick={() => setMomentComposerScopeOpen((value) => !value)}
                  aria-haspopup="listbox"
                  aria-expanded={momentComposerScopeOpen}
                >
                  {getScopePickerLabel(momentComposerScope)}
                </button>
                {momentComposerScopeOpen && (
                  <div className="scope-picker-menu" role="listbox">
                    <button
                      type="button"
                      className={momentComposerScope === 'daily' ? 'active' : ''}
                      onClick={() => {
                        setMomentComposerScope('daily')
                        setMomentComposerScopeOpen(false)
                      }}
                    >
                      Daily
                    </button>
                    {sortProjectsForSidebar(projects).map((project) => {
                      const value = `project:${project.id}`
                      return (
                        <button
                          key={project.id}
                          type="button"
                          className={momentComposerScope === value ? 'active' : ''}
                          onClick={() => {
                            setMomentComposerScope(value)
                            setMomentComposerScopeOpen(false)
                          }}
                        >
                          {project.name}
                        </button>
                      )
                    })}
                  </div>
                )}
              </div>
              <button type="button" onClick={() => { setMomentComposerScopeOpen(false); setMomentComposerOpen(false) }} aria-label="Back to moments">
                <X size={16} />
              </button>
            </div>
            <textarea
              value={momentComposer}
              onChange={(event) => setMomentComposer(event.target.value)}
              onKeyDown={(event) => {
                if (!isMobileViewport() && event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  publishMoment()
                }
              }}
              placeholder="Write a moment..."
              rows={7}
              autoFocus
            />
            <input
              ref={momentImageInputRef}
              type="file"
              accept="image/*"
              multiple
              style={{ display: 'none' }}
              onChange={(event) => uploadMomentImageFiles(event.target.files)}
            />
            <div className="moment-image-compose-row">
              {momentImages.map((image) => (
                <div className="moment-image-preview" key={image.url}>
                  <img src={image.url} alt={image.filename || 'Moment image'} />
                  <button type="button" onClick={() => setMomentImages((items) => items.filter((item) => item.url !== image.url))} aria-label="Remove image">
                    <X size={12} />
                  </button>
                </div>
              ))}
            </div>
            <div className="moment-compose-page-actions">
              <button
                type="button"
                className="moment-compose-image-button"
                onClick={() => momentImageInputRef.current?.click()}
                disabled={momentImageUploading}
                aria-label="Add image"
              >
                <ImagePlus size={15} />
                <span>{momentImageUploading ? 'Reading...' : 'Image'}</span>
              </button>
              <span className="moment-compose-action-spacer" />
              <button type="button" onClick={() => { setMomentComposerScopeOpen(false); setMomentComposerOpen(false) }}>
                Cancel
              </button>
              <button
                type="button"
                className={`moment-reply-send moment-compose-send ${momentComposer.trim() ? 'ready' : ''}`}
                onClick={publishMoment}
                disabled={!momentComposer.trim()}
                aria-label="Post moment"
              >
                <Send size={15} />
              </button>
            </div>
          </div>
        </div>
      )}

      {momentDeleteConfirmId && (
        <div className="moment-modal-backdrop" onMouseDown={() => setMomentDeleteConfirmId(null)}>
          <div className="moment-delete-modal" onMouseDown={(event) => event.stopPropagation()}>
            <strong>Delete this moment?</strong>
            <span>This will remove it from Moments.</span>
            <div>
              <button type="button" onClick={() => setMomentDeleteConfirmId(null)}>
                Cancel
              </button>
              <button
                type="button"
                className="danger icon"
                onClick={() => {
                  const target = moments.find((item) => item.id === momentDeleteConfirmId)
                  if (target) deleteMoment(target)
                }}
                disabled={momentBusyId === momentDeleteConfirmId}
                aria-label="Delete moment"
              >
                <Trash2 size={15} />
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  )

  return (
    <>
      {isEmbedExt && (activeView !== 'chat' || modal !== null || projectPanelId !== null || draftProjectOpen) && (
        <div className="sora-ext-nonchat-overlay">
          <div className="sora-ext-nonchat-card">
            <p>This view is best used in the main app.</p>
            <a href={(import.meta.env.VITE_PUBLIC_BASE_URL as string | undefined) || '/'} target="_blank" rel="noopener noreferrer">Open in main app</a>
            <button type="button" onClick={() => {
              setModal(null)
              setProjectPanelId(null)
              setDraftProjectOpen(false)
              void changeActiveView('chat')
            }}>Back to Chat</button>
          </div>
        </div>
      )}
      {(customBgDesktop || customBgMobile) && (
        <>
          {customBgDesktop && <div className="custom-bg-layer custom-bg-layer-desktop" style={{ backgroundImage: `url(${resolveAssetUrl(customBgDesktop)})` }} />}
          {(customBgMobile || customBgDesktop) && <div className="custom-bg-layer custom-bg-layer-mobile" style={{ backgroundImage: `url(${resolveAssetUrl(customBgMobile || customBgDesktop)})` }} />}
        </>
      )}
      <div
        className={`app-shell ${sidebarOpen ? '' : 'sidebar-closed'} ${sidebarClosing ? 'sidebar-closing' : ''} ${sidebarOpening ? 'sidebar-opening' : ''} ${sidebarOverlayMode ? 'desktop-sidebar-overlay' : ''} ${(artifactPanelOpen || artifactPanelClosing) ? '' : 'artifact-panel-closed'} ${artifactPanelOpening ? 'artifact-panel-opening' : ''} ${artifactPanelClosing ? 'artifact-panel-closing' : ''} ${artifactPanelOverlayMode ? 'artifact-panel-overlay' : ''} ${modal ? 'modal-open' : ''} ${(projectPanelId || draftProjectOpen) ? 'project-panel-open' : ''}`}
        style={{
          '--sidebar-width': `${sidebarWidth}px`,
          '--custom-bg-desktop-image': customBgDesktop ? `url(${resolveAssetUrl(customBgDesktop)})` : 'none',
          '--custom-bg-mobile-image': (customBgMobile || customBgDesktop) ? `url(${resolveAssetUrl(customBgMobile || customBgDesktop)})` : 'none',
        } as React.CSSProperties}
      >
      {(sidebarOpen || sidebarClosing) && <div className="mobile-sidebar-overlay" role="button" tabIndex={-1} aria-label="关闭会话栏" onClick={closeSidebarOnMobile} />}
      {sidebarOverlayMode && (sidebarOpen || sidebarClosing) && <div className="desktop-sidebar-overlay-backdrop" role="button" tabIndex={-1} aria-label="关闭会话栏" onClick={closeSidebarAnimated} />}
      {(sidebarOpen || sidebarClosing) && (
        <aside className="sidebar">
          <div
            className="sidebar-resizer"
            onPointerDown={(event) => {
              event.preventDefault()
              const startX = event.clientX
              const startWidth = sidebarWidth

              const handlePointerMove = (moveEvent: PointerEvent) => {
                const nextWidth = Math.min(360, Math.max(224, startWidth + moveEvent.clientX - startX))
                setSidebarWidth(nextWidth)
              }

              const handlePointerUp = () => {
                window.removeEventListener('pointermove', handlePointerMove)
                window.removeEventListener('pointerup', handlePointerUp)
              }

              window.addEventListener('pointermove', handlePointerMove)
              window.addEventListener('pointerup', handlePointerUp)
            }}
          />
          <div className="sidebar-head">
            <div className="brand">My Sora 🐆</div>
          </div>

          <nav className="main-view-switcher" aria-label="Main views" style={{ display: 'grid', gridAutoFlow: 'column', gridAutoColumns: '1fr' }}>
            {mainViewItems.map((item) => (
              <button
                key={item.id}
                className={`main-view-button ${activeView === item.id ? 'active' : ''}`}
                type="button"
                onClick={() => { void changeActiveView(item.id) }}
                aria-label={item.label}
                style={{ justifyContent: 'center' }}
              >
                {item.icon}
              </button>
            ))}
          </nav>
            {activeView === 'life' && activeLifeSubview === 'overview' ? (
              <div className="memory-sidebar-panel life-sidebar-panel">
                <div className="memory-sidebar-section">
                  <button
                    type="button"
                    className={`life-sidebar-title-row ${activeLifeSubview === 'overview' ? 'active' : ''}`}
                    onClick={() => setActiveLifeSubview('overview')}
                  >
                    <Sparkles size={13} />
                    <span>Life</span>
                    <span
                      className={`life-sidebar-caret ${lifeSubMenuOpen ? 'open' : ''}`}
                      role="button"
                      tabIndex={0}
                      aria-label={lifeSubMenuOpen ? 'Collapse Life submenu' : 'Expand Life submenu'}
                      onClick={(event) => { event.stopPropagation(); setLifeSubMenuOpen((value) => !value) }}
                      onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); event.stopPropagation(); setLifeSubMenuOpen((value) => !value) } }}
                    >
                      <ChevronRight size={13} />
                    </span>
                  </button>
                  {lifeSubMenuOpen && (
                    <div className="life-sidebar-submenu">
                      <button
                        type="button"
                        onClick={() => setActiveLifeSubview('console')}
                      >
                        <Gauge size={13} />
                        <span>Console</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => setActiveLifeSubview('moments')}
                      >
                        <MessageCircle size={13} />
                        <span>Moments</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setDiaryToolMode('daily')
                          setLifeCalendarInitialDate(null)
                          setActiveLifeSubview('calendar')
                        }}
                      >
                        <CalendarDays size={13} />
                        <span>Diary</span>
                      </button>
                    </div>
                  )}
                </div>
              </div>
            ) : effectiveView === 'moments' ? (
              <div className="moments-sidebar-panel">
                <button
                  className="life-subview-home-row"
                  type="button"
                  onClick={() => { setActiveLifeSubview('overview'); setLifeSubMenuOpen(true) }}
                >
                  <Sparkles size={13} />
                  <span>Life</span>
                </button>
                {momentsArchiveMode ? (
                  <>
                    <div className="archive-mode">
                      <div className="archive-mode-head">
                        <div>
                          <strong>Archive</strong>
                          <span>{moments.length} saved moments</span>
                        </div>
                      </div>
                      <button className="archive-row active archive-mode-back" type="button" onClick={() => switchMomentsArchiveMode(false)}>
                        <Archive size={15} />
                        Back to moments
                        <ChevronRight size={14} />
                      </button>
                    </div>
                    <div className="moments-sidebar-section">
                      <span className="moments-sidebar-title">Scope</span>
                      <button
                        type="button"
                        className={momentScopeFilter === 'all' ? 'active' : ''}
                        onClick={() => {
                          setMomentScopeFilter('all')
                          setMomentProjectFilter(null)
                        }}
                      >
                        All
                      </button>
                      <button
                        type="button"
                        className={momentScopeFilter === 'daily' ? 'active' : ''}
                        onClick={() => {
                          setMomentScopeFilter('daily')
                          setMomentProjectFilter(null)
                        }}
                      >
                        Daily
                      </button>
                      <button
                        type="button"
                        className={momentScopeFilter === 'project' && !momentProjectFilter ? 'active' : ''}
                        onClick={() => {
                          setMomentScopeFilter('project')
                          setMomentProjectFilter(null)
                        }}
                      >
                        Project
                      </button>
                    </div>
                    <div className="moments-sidebar-section">
                      <button
                        type="button"
                        className="moments-sidebar-title-button"
                        onClick={() => setMomentsProjectsOpen((value) => !value)}
                      >
                        <span>Projects</span>
                        <ChevronDown size={13} className={momentsProjectsOpen ? 'open' : ''} />
                      </button>
                      {momentsProjectsOpen && (
                        <>
                          {projects.length === 0 ? (
                            <span className="moments-sidebar-empty">No projects yet</span>
                          ) : projects.map((project) => (
                            <button
                              key={project.id}
                              type="button"
                              className={momentScopeFilter === 'project' && momentProjectFilter === project.id ? 'active' : ''}
                              onClick={() => {
                                setMomentScopeFilter('project')
                                setMomentProjectFilter(project.id)
                              }}
                            >
                              <FolderKanban size={13} />
                              <span>{project.name}</span>
                            </button>
                          ))}
                        </>
                      )}
                    </div>
                  </>
                ) : (
                  <>
                <div className="moments-sidebar-section">
                  <span className="moments-sidebar-title">Scope</span>
                  <button
                    type="button"
                    className={momentScopeFilter === 'all' ? 'active' : ''}
                    onClick={() => {
                      setMomentScopeFilter('all')
                      setMomentProjectFilter(null)
                    }}
                  >
                    All
                  </button>
                  <button
                    type="button"
                    className={momentScopeFilter === 'daily' ? 'active' : ''}
                    onClick={() => {
                      setMomentScopeFilter('daily')
                      setMomentProjectFilter(null)
                    }}
                  >
                    Daily
                  </button>
                  <button
                    type="button"
                    className={momentScopeFilter === 'project' && !momentProjectFilter ? 'active' : ''}
                    onClick={() => {
                      setMomentScopeFilter('project')
                      setMomentProjectFilter(null)
                    }}
                  >
                    Project
                  </button>
                </div>

                <div className="moments-sidebar-section">
                  <button
                    type="button"
                    className="moments-sidebar-title-button"
                    onClick={() => setMomentsProjectsOpen((value) => !value)}
                  >
                    <span>Projects</span>
                    <ChevronDown size={13} className={momentsProjectsOpen ? 'open' : ''} />
                  </button>
                  {momentsProjectsOpen && (
                    <>
                      {projects.length === 0 ? (
                        <span className="moments-sidebar-empty">No projects yet</span>
                      ) : projects.map((project) => (
                        <button
                          key={project.id}
                          type="button"
                          className={momentScopeFilter === 'project' && momentProjectFilter === project.id ? 'active' : ''}
                          onClick={() => {
                            setMomentScopeFilter('project')
                            setMomentProjectFilter(project.id)
                          }}
                        >
                          <FolderKanban size={13} />
                          <span>{project.name}</span>
                        </button>
                      ))}
                    </>
                  )}
                </div>

                <div className="moments-sidebar-section">
                  <span className="moments-sidebar-title">Source</span>
                      <button
                        type="button"
                        className={momentSourceFilter === 'all' ? 'active' : ''}
                        onClick={() => setMomentSourceFilter('all')}
                      >
                        All
                      </button>
                      <button
                        type="button"
                        className={momentSourceFilter === 'manual' ? 'active' : ''}
                        onClick={() => setMomentSourceFilter('manual')}
                      >
                        Me
                      </button>
                      <button
                        type="button"
                        className={momentSourceFilter === 'proactive' ? 'active' : ''}
                        onClick={() => setMomentSourceFilter('proactive')}
                      >
                        Sora
                      </button>
                </div>
                <div className="moments-sidebar-section">
                  <button
                    className={momentLockedOnly ? 'active' : ''}
                    type="button"
                    onClick={() => setMomentLockedOnly((value) => !value)}
                  >
                    <Lock size={13} />
                    <span>Locked only</span>
                  </button>
                </div>
                <button className="archive-row" type="button" style={{color: 'var(--text-faint)'}} onClick={() => switchMomentsArchiveMode(true)}>
                  <Archive size={14} />
                  Archive
                  <ChevronRight size={13} />
                </button>
                  </>
                )}
              </div>
            ) : activeView === 'chat' ? (
              <>


          <div className="utility-row sidebar-search-inline">
            <Search size={14} />
            <input
              type="search"
              value={sidebarSearchQuery}
              onChange={(event) => setSidebarSearchQuery(event.target.value)}
              placeholder="Search"
              autoComplete="off"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              inputMode="search"
              aria-label="Search chats"
            />
            {sidebarSearchQuery && (
              <button type="button" onClick={() => setSidebarSearchQuery('')} aria-label="Clear search">
                <X size={12} />
              </button>
            )}
          </div>

          <div className="scroll-area">
            {showArchive ? (
              <div className="archive-mode">
                <div className="archive-mode-head">
                  <div>
                    <strong>Archive</strong>
                    <span>{archivedConversations.length} saved chats</span>
                  </div>
                </div>
                <button className="archive-row active archive-mode-back" type="button" onClick={() => setShowArchive(false)}>
                  <Archive size={15} />
                  Back to chats
                  <ChevronRight size={14} />
                </button>

                {archivedConversations.length === 0 ? (
                  <div className="empty-archive">No archived conversations</div>
                ) : (
                  <>
                    <div className="section-title-row">
                      <SectionTitle>Projects</SectionTitle>
                    </div>
                    {sortedProjects
                      .filter((project) => archivedConversationsByProject(project.id).length > 0)
                      .map((project) => {
                        const expanded = expandedProjects.includes(project.id)
                        const projectConversations = archivedConversationsByProject(project.id)
                        const projectHasActiveConversation = activeConversation?.projectId === project.id
                        return (
                          <div key={project.id} className="project-block">
                            <div className={`project-item ${projectHasActiveConversation ? 'active' : ''}`}>
                              <button
                                className="project-expand"
                                type="button"
                                onClick={() => {
                                  setExpandedProjects((items) =>
                                    items.includes(project.id)
                                      ? items.filter((id) => id !== project.id)
                                      : [...items, project.id],
                                  )
                                }}
                              >
                                <FolderKanban size={15} />
                                <span>
                                  <strong>{project.name}</strong>
                                  <em>{project.description}</em>
                                </span>
                              </button>
                              <button
                                className="project-open"
                                type="button"
                                onClick={() => {
                                  setActiveProject(project.id)
                                  setProjectPanelId(project.id)
                                  closeSidebarOnMobile()
                                }}
                                aria-label={`Open ${project.name}`}
                              >
                                <ChevronRight size={13} />
                              </button>
                            </div>
                            {expanded && (
                              <div className="project-conversations">
                                {projectConversations.map((conversation) => (
                                  <ThreadItem
                                    key={conversation.id}
                                    title={conversation.title}
                                    meta={formatConversationTimestamp(conversation)}
                                    active={activeConversation?.id === conversation.id}
                                    pinned={Boolean(conversation.pinned)}
                                    onClick={() => selectConversation(conversation)}
                                    menuOpen={conversationMenuId === conversation.id}
                                    onMenuToggle={() => setConversationMenuId((id) => (id === conversation.id ? null : conversation.id))}
                                    onRename={() => startRenameConversation(conversation.id)}
                                    onTogglePin={() => togglePinConversation(conversation.id)}
                                    projects={projects}
                                    onMoveToProject={(targetProjectId) => moveConversation(conversation.id, targetProjectId)}
                                    onArchive={() => unarchiveConversation(conversation.id)}
                                    archiveLabel="Unarchive"
                                    onDelete={() => deleteConversation(conversation.id)}
                                    renaming={renamingConversationId === conversation.id}
                                    renameDraft={renameDraft}
                                    onRenameDraftChange={setRenameDraft}
                                    onRenameFinish={finishRenameConversation}
                                    onRenameCancel={cancelRenameConversation}
                                  />
                                ))}
                              </div>
                            )}
                          </div>
                        )
                      })}

                    <div className="section-title-row">
                      <SectionTitle>Daily</SectionTitle>
                    </div>
                    {archivedDailyConversations.map((conversation) => (
                      <ThreadItem
                        key={conversation.id}
                        title={conversation.title}
                        meta={formatConversationTimestamp(conversation)}
                        active={activeConversation?.id === conversation.id}
                        pinned={Boolean(conversation.pinned)}
                        onClick={() => selectConversation(conversation)}
                        menuOpen={conversationMenuId === conversation.id}
                        onMenuToggle={() => setConversationMenuId((id) => (id === conversation.id ? null : conversation.id))}
                        onRename={() => startRenameConversation(conversation.id)}
                        onTogglePin={() => togglePinConversation(conversation.id)}
                        projects={projects}
                        onMoveToProject={(targetProjectId) => moveConversation(conversation.id, targetProjectId)}
                        onArchive={() => unarchiveConversation(conversation.id)}
                        archiveLabel="Unarchive"
                        onDelete={() => deleteConversation(conversation.id)}
                        renaming={renamingConversationId === conversation.id}
                        renameDraft={renameDraft}
                        onRenameDraftChange={setRenameDraft}
                        onRenameFinish={finishRenameConversation}
                        onRenameCancel={cancelRenameConversation}
                      />
                    ))}
                  </>
                )}
              </div>
            ) : (
              <>
            <div className="section-title-row">
              <SectionTitle>Projects</SectionTitle>
              <button type="button" onClick={() => { setDraftProjectOpen(true); closeSidebarOnMobile() }} aria-label="New project">
                <Plus size={12} />
              </button>
            </div>
            {sortedProjects.map((project) => {
              const expanded = expandedProjects.includes(project.id)
              const projectHasActiveConversation = activeConversation?.projectId === project.id
              return (
                <div key={project.id} className="project-block">
                  <div className={`project-item ${projectHasActiveConversation ? 'active' : ''}`}>
                    <button
                      className="project-expand"
                      type="button"
                      onClick={() => {
                        setExpandedProjects((items) =>
                          items.includes(project.id)
                            ? items.filter((id) => id !== project.id)
                            : [...items, project.id],
                        )
                      }}
                    >
                      <FolderKanban size={15} />
                      <span>
                        <strong>{project.name}</strong>
                        <em>{project.description}</em>
                      </span>
                    </button>
                    <button
                      className="project-open"
                      type="button"
                      onClick={() => {
                        setActiveProject(project.id)
                        setProjectPanelId(project.id)
                        closeSidebarOnMobile()
                      }}
                      aria-label={`Open ${project.name}`}
                    >
                      <ChevronRight size={13} />
                    </button>
                  </div>
                  {expanded && (
                    <div className="project-conversations">
                      <button className="mini-new-chat" type="button" onClick={() => startNewChat(project.id)}>
                        <Plus size={11} />
                        New project chat
                      </button>
                      {conversationsByProject(project.id).map((conversation) => (
                        <ThreadItem
                          key={conversation.id}
                          title={conversation.title}
                          meta={formatConversationTimestamp(conversation)}
                          active={activeConversation?.id === conversation.id}
                          pinned={Boolean(conversation.pinned)}
                          onClick={() => selectConversation(conversation)}
                          menuOpen={conversationMenuId === conversation.id}
                          onMenuToggle={() => setConversationMenuId((id) => (id === conversation.id ? null : conversation.id))}
                          onRename={() => startRenameConversation(conversation.id)}
                          onTogglePin={() => togglePinConversation(conversation.id)}
                          projects={projects}
                          onMoveToProject={(targetProjectId) => moveConversation(conversation.id, targetProjectId)}
                          onArchive={() => archiveConversation(conversation.id)}
                          onDelete={() => deleteConversation(conversation.id)}
                          renaming={renamingConversationId === conversation.id}
                          renameDraft={renameDraft}
                          onRenameDraftChange={setRenameDraft}
                          onRenameFinish={finishRenameConversation}
                          onRenameCancel={cancelRenameConversation}
                        />
                      ))}
                    </div>
                  )}
                </div>
              )
            })}

            <div className="section-title-row">
              <SectionTitle>Daily</SectionTitle>
              <button type="button" onClick={() => startNewChat('daily')} aria-label="New daily chat">
                <Plus size={12} />
              </button>
            </div>
            {dailyConversations.map((conversation) => (
              <ThreadItem
                key={conversation.id}
                title={conversation.title}
                meta={formatConversationTimestamp(conversation)}
                active={activeConversation?.id === conversation.id}
                pinned={Boolean(conversation.pinned)}
                onClick={() => selectConversation(conversation)}
                menuOpen={conversationMenuId === conversation.id}
                onMenuToggle={() => setConversationMenuId((id) => (id === conversation.id ? null : conversation.id))}
                onRename={() => startRenameConversation(conversation.id)}
                onTogglePin={() => togglePinConversation(conversation.id)}
                projects={projects}
                onMoveToProject={(targetProjectId) => moveConversation(conversation.id, targetProjectId)}
                onArchive={() => archiveConversation(conversation.id)}
                onDelete={() => deleteConversation(conversation.id)}
                renaming={renamingConversationId === conversation.id}
                renameDraft={renameDraft}
                onRenameDraftChange={setRenameDraft}
                onRenameFinish={finishRenameConversation}
                onRenameCancel={cancelRenameConversation}
              />
            ))}

              </>
            )}

            {!showArchive && (
              <button className="archive-row" type="button" style={{color: 'var(--text-faint)'}} onClick={() => setShowArchive(true)}>
                <Archive size={14} />
                Archive
                <ChevronRight size={13} />
              </button>
            )}
          </div>


              </>
            ) : effectiveView === 'calendar' ? (
              <div className="memory-sidebar-panel">
                <button
                  className="life-subview-home-row"
                  type="button"
                  onClick={() => { setActiveLifeSubview('overview'); setLifeSubMenuOpen(true) }}
                >
                  <Sparkles size={13} />
                  <span>Life</span>
                </button>
                <div className="memory-sidebar-section">
                  <span className="memory-sidebar-title">Calendar</span>
                  {[
                    ['daily', 'Daily'],
                    ['weekly', 'Weekly'],
                    ['monthly', 'Monthly'],
                    ['yearly', 'Yearly'],
                  ].map(([id, label]) => (
                    <button
                      key={id}
                      className={diaryToolMode === id ? 'active' : ''}
                      type="button"
                      onClick={() => setDiaryToolMode(id as 'daily' | 'weekly' | 'monthly' | 'yearly')}
                    >
                      <CalendarDays size={13} />
                      <span>{label}</span>
                    </button>
                  ))}
                </div>
              </div>
            ) : activeView === 'reader' ? (
              readerMode === 'reading' ? (
                <div className="moments-sidebar-panel reader-sidebar-panel reading">
                  <div id="reader-reading-sidebar-slot" className="reader-reading-sidebar-slot" />
                </div>
              ) : (
                <div className="moments-sidebar-panel reader-sidebar-panel">
                <div className="reader-sidebar-list">
                  <button
                    className={(!readerCategoryFilter || readerCategoryFilter === 'all') ? 'active' : ''}
                    type="button"
                    onClick={() => setReaderCategoryFilter('all')}
                  >
                    <span>All</span>
                    <span className="reader-sidebar-count">{readerBookCount}</span>
                  </button>
                  <button
                    className={readerCategoryFilter === 'pinned' ? 'active' : ''}
                    type="button"
                    onClick={() => setReaderCategoryFilter('pinned')}
                  >
                    <Pin size={13} />
                    <span>Pinned</span>
                  </button>
                </div>
                <div className="reader-sidebar-head">
                  <span className="reader-sidebar-title">Categories</span>
                  <button
                    className={readerNewCatOpen ? 'reader-sidebar-new open' : 'reader-sidebar-new'}
                    type="button"
                    onClick={() => setReaderNewCatOpen((v) => !v)}
                    aria-label="New category"
                  >
                    <Plus size={15} />
                  </button>
                </div>
                {readerNewCatOpen && (
                  <div className="reader-sidebar-new-inline">
                    <input
                      className="settings-input"
                      autoFocus
                      value={readerNewCatDraft}
                      onChange={(e) => setReaderNewCatDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') { void confirmCreateReaderCategory() }
                        else if (e.key === 'Escape') { setReaderNewCatOpen(false); setReaderNewCatDraft('') }
                      }}
                      placeholder="Name…"
                    />
                    <button
                      className="primary-button reader-sidebar-new-confirm"
                      type="button"
                      disabled={!readerNewCatDraft.trim()}
                      onClick={() => void confirmCreateReaderCategory()}
                    >
                      <Check size={14} />
                    </button>
                  </div>
                )}
                <div className="reader-sidebar-list">
                  {readerCategories.length === 0 ? (
                    <span className="reader-sidebar-empty">No categories yet</span>
                  ) : readerCategories.map((c) => (
                    <button
                      key={c.name}
                      className={readerCategoryFilter === c.name ? 'active' : ''}
                      type="button"
                      onClick={() => setReaderCategoryFilter(c.name)}
                    >
                      <span>{c.name}</span>
                      <span className="reader-sidebar-count">{c.count}</span>
                      <span
                        role="button"
                        tabIndex={0}
                        className="reader-sidebar-del"
                        aria-label={`Delete category ${c.name}`}
                        onClick={(e) => { e.stopPropagation(); void doDeleteReaderCategory(c.name) }}
                      >
                        <X size={11} />
                      </span>
                    </button>
                  ))}
                </div>
              </div>
              )
            ) : activeView === 'memory' ? (
              <div className="memory-sidebar-panel">
                {memoryArchiveMode ? (
                  <>
                    <div className="archive-mode">
                      <div className="archive-mode-head">
                        <div>
                          <strong>Archive</strong>
                          <span>{memoryRecords.length} saved memories</span>
                        </div>
                      </div>
                      <button className="archive-row active archive-mode-back" type="button" onClick={() => switchMemoryArchiveMode(false)}>
                        <Archive size={15} />
                        Back to memories
                        <ChevronRight size={14} />
                      </button>
                    </div>
                    <div className="memory-sidebar-section">
                      <span className="memory-sidebar-title">Scope</span>
                      {[
                        ['all', 'All'],
                        ['daily', 'Daily'],
                        ['project', 'Project'],
                      ].map(([id, label]) => (
                        <button
                          key={id}
                          className={memoryToolView === 'memory' && memoryScopeFilter === id ? 'active' : ''}
                          type="button"
                          onClick={() => {
                            setMemoryToolView('memory')
                            setMemoryScopeFilter(id)
                          }}
                        >
                          <span>{label}</span>
                        </button>
                      ))}
                    </div>
                    <div className="memory-sidebar-section">
                      <button
                        type="button"
                        className="memory-sidebar-title-button"
                        onClick={() => setMemoryProjectsOpen((value) => !value)}
                      >
                        <span>Projects</span>
                        <ChevronDown size={13} className={memoryProjectsOpen ? 'open' : ''} />
                      </button>
                      {memoryProjectsOpen && (
                        <>
                          {sortProjectsForSidebar(projects).length === 0 ? (
                            <span className="memory-sidebar-empty">No projects yet</span>
                          ) : sortProjectsForSidebar(projects).map((project) => (
                            <button
                              key={project.id}
                              className={memoryToolView === 'memory' && memoryScopeFilter === `project:${project.id}` ? 'active' : ''}
                              type="button"
                              onClick={() => {
                                setMemoryToolView('memory')
                                setMemoryScopeFilter(`project:${project.id}`)
                              }}
                            >
                              <FolderKanban size={13} />
                              <span>{project.name}</span>
                            </button>
                          ))}
                        </>
                      )}
                    </div>
                  </>
                ) : (
                  <>
                    <div className="memory-sidebar-section">
                      <span className="memory-sidebar-title">Scope</span>
                      {[
                        ['all', 'All'],
                        ['daily', 'Daily'],
                        ['project', 'Project'],
                      ].map(([id, label]) => (
                        <button
                          key={id}
                          className={memoryToolView === 'memory' && memoryScopeFilter === id ? 'active' : ''}
                          type="button"
                          onClick={() => {
                            setMemoryToolView('memory')
                            setMemoryScopeFilter(id)
                          }}
                        >
                          <span>{label}</span>
                        </button>
                      ))}
                    </div>

                    <div className="memory-sidebar-section">
                      <button
                        type="button"
                        className="memory-sidebar-title-button"
                        onClick={() => setMemoryProjectsOpen((value) => !value)}
                      >
                        <span>Projects</span>
                        <ChevronDown size={13} className={memoryProjectsOpen ? 'open' : ''} />
                      </button>
                      {memoryProjectsOpen && (
                        <>
                          {sortProjectsForSidebar(projects).length === 0 ? (
                            <span className="memory-sidebar-empty">No projects yet</span>
                          ) : sortProjectsForSidebar(projects).map((project) => (
                            <button
                              key={project.id}
                              className={memoryToolView === 'memory' && memoryScopeFilter === `project:${project.id}` ? 'active' : ''}
                              type="button"
                              onClick={() => {
                                setMemoryToolView('memory')
                                setMemoryScopeFilter(`project:${project.id}`)
                              }}
                            >
                              <FolderKanban size={13} />
                              <span>{project.name}</span>
                            </button>
                          ))}
                        </>
                      )}
                    </div>

                    <div className="memory-sidebar-section">
                      <span className="memory-sidebar-title">Source</span>
                      {[
                        ['all', 'All'],
                        ['consolidated', 'Consolidated'],
                        ['not_consolidated', 'Not consolidated'],
                      ].map(([id, label]) => (
                        <button
                          key={id}
                          className={memoryToolView === 'memory' && memorySourceFilter === id ? 'active' : ''}
                          type="button"
                          onClick={() => {
                            setMemoryToolView('memory')
                            setMemorySourceFilter(id)
                          }}
                        >
                          <span>{label}</span>
                        </button>
                      ))}
                    </div>

                    <div className="memory-sidebar-section">
                      <button
                        className={memoryToolView === 'memory' && memoryLockedOnly ? 'active' : ''}
                        type="button"
                        onClick={() => {
                          setMemoryToolView('memory')
                          setMemoryLockedOnly((value) => !value)
                        }}
                      >
                        <Lock size={13} />
                        <span>Locked only</span>
                      </button>
                    </div>
                <button className="archive-row" type="button" style={{color: 'var(--text-faint)'}} onClick={() => switchMemoryArchiveMode(true)}>
                  <Archive size={14} />
                  Archive
                  <ChevronRight size={13} />
                </button>
                  </>
                )}
              </div>
            ) : effectiveView === 'console' ? (
              <div className="memory-sidebar-panel">
                <button
                  className="life-subview-home-row"
                  type="button"
                  onClick={() => { setActiveLifeSubview('overview'); setLifeSubMenuOpen(true) }}
                >
                  <Sparkles size={13} />
                  <span>Life</span>
                </button>
                <div className="memory-sidebar-section">
                  <span className="memory-sidebar-title">Console</span>
                  {['Weather', 'Steps', 'Screen time', 'App activity', 'Chat heatmap'].map((label) => (
                    <span className="console-sidebar-decoration" key={label}>{label}</span>
                  ))}
                </div>
              </div>
            ) : (
              <div className="moments-sidebar-panel">
                <div className="moments-sidebar-section">
                  <span className="moments-sidebar-title">{activeViewTitle}</span>
                  <span className="moments-sidebar-empty">Coming soon</span>
                </div>
              </div>
            )}
          <div className="sidebar-footer">
            <button
              className="footer-button"
              type="button"
              onClick={() => openSettings('profile')}
            >
              <Settings size={17} />
              Settings
            </button>
          </div>
        </aside>
      )}

      <main className={`main ${chatMountLocation === 'reader-drawer' ? 'main-has-drawer' : ''} ${readerDrawerOverlayMode ? 'main-drawer-overlay' : ''}`} style={{ ["--reader-drawer-width" as string]: `${readerDrawerWidth}px` }}>
        <header className={`topbar ${activeView === 'chat' ? 'topbar-chat' : ''}`}>
          <div className="topbar-left">
            <button
              className={`conversation-toggle ${activeView !== 'chat' ? 'icon-only' : ''}`}
              type="button"
              onClick={() => {
                if (sidebarClosing || sidebarOpening) return
                if (sidebarOpen) {
                  closeSidebarAnimated()
                } else {
                  openSidebar()
                }
              }}
              aria-label={sidebarOpen ? '收起会话栏' : '展开会话栏'}
            >
              <span className="sidebar-toggle-icon" aria-hidden="true">
                <span />
                <span />
              </span>
              {activeView === 'chat' && (
                <span className="conversation-title">
                  {activeConversation?.title ?? (activeConversationId === DRAFT_CONVERSATION_ID ? 'Sora' : 'New chat')}
                </span>
              )}
            </button>
          </div>

          {activeView === 'chat' && (() => {
            // 只数可见消息 timeline 里出现的 artifact_id（跟消息卡片同口径，不会误显示历史多余）
            const artifactCount = Object.values(artifactsById).filter((a) => a.conversation_id === activeConversationId && visibleArtifactIds.has(a.artifact_id)).length
            const showFeather = activeProject !== 'daily' && !!activeProjectName
            const showArtifactBtn = artifactCount > 0
            if (!showFeather && !showArtifactBtn) return null
            return (
              <div className={`topbar-center-actions${showArtifactBtn ? ' has-artifact-btn' : ''}${showFeather ? ' has-feather-btn' : ''}`}>
                {showArtifactBtn && (
                  <button
                    className="top-new-chat-button topbar-artifacts-button"
                    type="button"
                    onClick={toggleArtifactPanel}
                    aria-label={`Show artifacts (${artifactCount})`}
                  >
                    <FileText size={14} />
                    <span className="topbar-artifacts-count">{artifactCount}</span>
                  </button>
                )}
                {showFeather && (
                  <div className="mobile-project-context-wrap">
                    <button
                      className={`top-new-chat-button mobile-project-context-button${mobileProjectBannerOpen ? ' is-open' : ''}`}
                      type="button"
                      onPointerDown={(event) => {
                        event.preventDefault()
                        event.currentTarget.blur()
                      }}
                      onClick={(event) => {
                        event.currentTarget.blur()
                        setMobileProjectBannerOpen((value) => !value)
                      }}
                      aria-label={`Show project name: ${activeProjectName}`}
                    >
                      <Feather size={14} />
                    </button>
                    {mobileProjectBannerOpen && (
                      <div className="mobile-project-context-banner">
                        In Project {activeProjectName}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )
          })()}

          {activeView === 'chat' && (
          <div className="topbar-right">
            <button
              className="top-new-chat-button"
              type="button"
              onClick={() => startNewChat(activeProject)}
              aria-label="New chat"
            >
              <SquarePen size={14} />
            </button>
            <button
              className="project-picker"
              type="button"
              onClick={() => {
                if (activeProject === 'daily') {
                  openSettings('profile')
                } else {
                  setProjectPanelId(activeProject)
                }
              }}
            >
              {activeProject !== 'daily' && <FolderKanban size={13} />}
              {activeProjectLabel}
            </button>
            <div className="model-picker-wrap" ref={modelMenuRef}>
              <button
                className={`model-picker ${modelMenuOpen ? 'menu-open' : ''}`}
                type="button"
                onClick={() => setModelMenuOpen((value) => !value)}
              >
                <Cpu size={13} />
                <span className="model-picker-text">
                  <span className="model-picker-title model-picker-title-desktop">{activeModelPickerLabel}</span>
                  <span className="model-picker-title model-picker-title-mobile">{mobileModelPickerTitle}</span>
                  <span className="model-picker-meta">{activeModelMeta}</span>
                </span>
                <ChevronDown size={13} />
              </button>
              {modelMenuOpen && (
                <div className="model-menu">
                  <div className="model-thinking-row settings-switch-row flat">
                    <div>
                      <strong>Thinking</strong>
                      <span>{chatThinkingEnabled ? 'On for this turn' : 'Off for this turn'}</span>
                    </div>
                    <button
                      className={chatThinkingEnabled ? 'settings-switch active' : 'settings-switch'}
                      type="button"
                      onClick={() => updateActivePresetThinking(!chatThinkingEnabled)}
                    >
                      <span />
                    </button>
                  </div>
                  <div className="model-menu-divider" />
                  {topChatPresets.length > 0 ? (
                    topChatPresets.map((preset) => (
                      <button
                        className={preset.id === activeChatPreset?.id ? 'active' : ''}
                        type="button"
                        key={preset.id}
                        onClick={() => selectChatPreset(preset)}
                      >
                        <span>{preset.name || preset.model}</span>
                        <em>{preset.model}</em>
                      </button>
                    ))
                  ) : (
                    <button className="active" type="button">
                      <span>{activeModel.name}</span>
                      <em>{activeModel.description}</em>
                    </button>
                  )}
                  <div className="model-menu-divider" />
                  <button
                    type="button"
                    className="new-model-button"
                    onClick={() => {
                      openSettings('models')
                      setModelMenuOpen(false)
                    }}
                  >
                    <span>Model settings</span>
                    <em>Edit the backend default chat model</em>
                  </button>
                </div>
              )}
            </div>
          </div>
          )}
        </header>

        <div
          className={`chat-mount chat-mount-${chatMountLocation}${chatMountLocation === 'reader-drawer' && readerDrawerOverlayMode ? ' overlay-mode' : ''}`}
          style={chatMountLocation === 'reader-drawer' ? { width: `${readerDrawerWidth}px` } : undefined}
        >
        {chatMountLocation === 'reader-drawer' && (
          <div
            className="chat-drawer-resizer"
            onMouseDown={(e) => { e.preventDefault(); setIsDraggingDrawer(true) }}
            aria-label="Drag to resize co-reading chat width"
          />
        )}
        {chatMountLocation === 'reader-drawer' && (
          <header className="chat-drawer-topbar">
            <div className="chat-drawer-topbar-left">
            <button
              type="button"
              className={`top-new-chat-button chat-drawer-topbar-btn ${readerDrawerListOpen ? 'is-open' : ''}`}
              onClick={() => setReaderDrawerListOpen((v) => !v)}
              aria-label={readerDrawerListOpen ? '返回对话' : '选择会话'}
            >
              <MessageSquare size={14} />
            </button>
            <div className="model-picker-wrap drawer-model-picker-wrap" ref={drawerModelMenuRef}>
              <button
                className={`model-picker ${drawerModelMenuOpen ? 'menu-open' : ''}`}
                type="button"
                onClick={() => setDrawerModelMenuOpen((v) => !v)}
                aria-label="选择模型"
              >
                <Cpu size={13} />
                <ChevronDown size={13} />
              </button>
              {drawerModelMenuOpen && (
                <div className="model-menu drawer-model-menu">
                  <div className="model-thinking-row settings-switch-row flat">
                    <div>
                      <strong>Thinking</strong>
                      <span>{chatThinkingEnabled ? 'On for this turn' : 'Off for this turn'}</span>
                    </div>
                    <button
                      className={chatThinkingEnabled ? 'settings-switch active' : 'settings-switch'}
                      type="button"
                      onClick={() => updateActivePresetThinking(!chatThinkingEnabled)}
                    >
                      <span />
                    </button>
                  </div>
                  <div className="model-menu-divider" />
                  {topChatPresets.length > 0 ? (
                    topChatPresets.map((preset) => (
                      <button
                        className={preset.id === activeChatPreset?.id ? 'active' : ''}
                        type="button"
                        key={preset.id}
                        onClick={() => { selectChatPreset(preset); setDrawerModelMenuOpen(false) }}
                      >
                        <span>{preset.name || preset.model}</span>
                        <em>{preset.model}</em>
                      </button>
                    ))
                  ) : (
                    <button className="active" type="button">
                      <span>{activeModel.name}</span>
                      <em>{activeModel.description}</em>
                    </button>
                  )}
                  <div className="model-menu-divider" />
                  <button
                    type="button"
                    className="new-model-button"
                    onClick={() => { openSettings('models'); setDrawerModelMenuOpen(false) }}
                  >
                    <span>Model settings</span>
                    <em>Edit the backend default chat model</em>
                  </button>
                </div>
              )}
            </div>
            </div>
            <div className="chat-drawer-topbar-right">
            <button
              type="button"
              className="top-new-chat-button chat-drawer-topbar-btn"
              onClick={() => {
                setActiveConversationId(DRAFT_CONVERSATION_ID)
                replaceConversationMessages(DRAFT_CONVERSATION_ID, [])
                setReaderDrawerListOpen(false)
              }}
              aria-label="新建对话"
            >
              <SquarePen size={14} />
            </button>
            <button
              type="button"
              className="top-new-chat-button chat-drawer-topbar-btn"
              onClick={() => setReaderDrawerOpen(false)}
              aria-label="关闭陪读"
            >
              <PanelRightClose size={14} />
            </button>
            </div>
          </header>
        )}
        {chatMountLocation === 'reader-drawer' && readerDrawerListOpen && (
          <div
            className={`chat-drawer-list-overlay ${readerDrawerOverlayMode ? 'in-overlay-drawer' : 'in-push-drawer'}`}
          >
            <div className="chat-drawer-list-scroll">
              {sortedProjects.map((project) => {
                const expanded = expandedProjects.includes(project.id)
                const projectConversations = conversationsByProject(project.id)
                const projectHasActiveConversation = activeConversation?.projectId === project.id
                return (
                  <div key={project.id} className="project-block">
                    <div className={`project-item ${projectHasActiveConversation ? 'active' : ''}`}>
                      <button
                        className="project-expand"
                        type="button"
                        onClick={() => {
                          setExpandedProjects((items) =>
                            items.includes(project.id)
                              ? items.filter((id) => id !== project.id)
                              : [...items, project.id],
                          )
                        }}
                      >
                        <FolderKanban size={15} />
                        <span>
                          <strong>{project.name}</strong>
                          <em>{project.description}</em>
                        </span>
                      </button>
                    </div>
                    {expanded && (
                      <div className="project-conversations">
                        {projectConversations.map((conversation) => (
                          <ThreadItem
                            key={conversation.id}
                            title={conversation.title}
                            meta={formatConversationTimestamp(conversation)}
                            active={activeConversation?.id === conversation.id}
                            pinned={Boolean(conversation.pinned)}
                            onClick={() => { selectConversation(conversation); setReaderDrawerListOpen(false) }}
                            menuOpen={conversationMenuId === conversation.id}
                            onMenuToggle={() => setConversationMenuId((id) => (id === conversation.id ? null : conversation.id))}
                            onRename={() => startRenameConversation(conversation.id)}
                            onTogglePin={() => togglePinConversation(conversation.id)}
                            projects={projects}
                            onMoveToProject={(targetProjectId) => moveConversation(conversation.id, targetProjectId)}
                            onArchive={() => archiveConversation(conversation.id)}
                            onDelete={() => deleteConversation(conversation.id)}
                            renaming={renamingConversationId === conversation.id}
                            renameDraft={renameDraft}
                            onRenameDraftChange={setRenameDraft}
                            onRenameFinish={finishRenameConversation}
                            onRenameCancel={cancelRenameConversation}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                )
              })}
              {dailyConversations.map((conversation) => (
                <ThreadItem
                  key={conversation.id}
                  title={conversation.title}
                  meta={formatConversationTimestamp(conversation)}
                  active={activeConversation?.id === conversation.id}
                  pinned={Boolean(conversation.pinned)}
                  onClick={() => { selectConversation(conversation); setReaderDrawerListOpen(false) }}
                  menuOpen={conversationMenuId === conversation.id}
                  onMenuToggle={() => setConversationMenuId((id) => (id === conversation.id ? null : conversation.id))}
                  onRename={() => startRenameConversation(conversation.id)}
                  onTogglePin={() => togglePinConversation(conversation.id)}
                  projects={projects}
                  onMoveToProject={(targetProjectId) => moveConversation(conversation.id, targetProjectId)}
                  onArchive={() => archiveConversation(conversation.id)}
                  onDelete={() => deleteConversation(conversation.id)}
                  renaming={renamingConversationId === conversation.id}
                  renameDraft={renameDraft}
                  onRenameDraftChange={setRenameDraft}
                  onRenameFinish={finishRenameConversation}
                  onRenameCancel={() => setRenamingConversationId(null)}
                />
              ))}
            </div>
          </div>
        )}
        <section
          className="chat-scroll"
          ref={chatScrollRef}
          onPointerDown={() => markUserScrolling()}
          onTouchStart={() => markUserScrolling()}
          onWheel={(event) => markUserScrolling(event.deltaY)}
          onScroll={updateChatScrollState}
        >
          <div className="chat-thread">
            {messages.length > 0 || messagesLoading ? (
              <>
                {messagesLoading && messages.length === 0 ? (
                  <div className="chat-loading chat-loading-center">Loading conversation...</div>
                ) : (
                  messages.map((message) => {
                    if (message.role === 'summary') {
                      const summaryMeta = (message.meta || {}) as Record<string, unknown>
                      const tidiedTs = (summaryMeta.compressed_at as string) || message.created_at || ''
                      const tidiedAt = tidiedTs ? new Date(tidiedTs).toLocaleString(undefined, { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }) : ''
                      const coveredCount = Array.isArray(summaryMeta.covered_ids) ? (summaryMeta.covered_ids as unknown[]).length : 0
                      const isExpanded = expandedSegments.has(message.id)
                      const isSegLoading = segmentLoading.has(message.id)
                      const segItems = segmentMessages[message.id] || []
                      return (
                        <div key={message.id}>
                          {isExpanded && segItems.map((segMessage) => renderCompressedHistoryMessage(segMessage))}
                          <button
                            type="button"
                            className={`compression-divider compression-divider-toggle${isExpanded ? ' expanded' : ''}`}
                            data-message-id={message.id}
                            onClick={() => toggleCompressedSegment(message.id)}
                            disabled={isSegLoading}
                          >
                            <span className="compression-divider-label">
                              Conversation tidied{tidiedAt ? ` · ${tidiedAt}` : ''}
                              {coveredCount > 0 && ` · ${isSegLoading ? 'Loading…' : isExpanded ? 'Hide' : `Show ${coveredCount}`}`}
                            </span>
                          </button>
                        </div>
                      )
                    }
                    const reasoningContent =
                      message.role === 'assistant'
                        ? String(((message as MessageRecord & { meta?: { reasoning_content?: string } }).meta?.reasoning_content ?? '')).trim()
                        : ''
                    const toolStatusText =
                      message.role === 'assistant'
                        ? formatToolStatusText((message.meta || {}).tool_status)
                        : ''
                    const toolStatusState =
                      message.role === 'assistant'
                        ? String(((message.meta || {}).tool_status as Record<string, unknown> | undefined)?.status || '')
                        : ''
                    const messagePendingChoice = message.role === 'assistant'
                      ? readInlinePendingChoice(message)
                      : null
                    const messageChoiceActive = messagePendingChoice?.status === 'pending' || messagePendingChoice?.status === 'resuming'
                    // 时间线里若已带思考节点(新消息)，就走「内联、按顺序」渲染，不再显示顶部整坨思考块；
                    // 老消息没有思考节点，仍回退到顶部整坨块(向后兼容)。
                    const timelineHasReasoning =
                      Array.isArray((message.meta || {} as Record<string, unknown>).event_timeline) &&
                      ((message.meta as Record<string, unknown>).event_timeline as Array<{t?: string}>).some((node) => node && node.t === 'reasoning')

                    return (
                      <article
                        className={message.role === 'user' ? 'chat-message chat-message-user' : 'chat-message chat-message-assistant'}
                        data-message-id={message.id}
                        key={message.id}
                      >
                        {message.role === 'user' ? (
                          <>
                            {renderUserMessageAttachments(message, removeConversationAttachment)}
                            {editingMessageId === message.id ? (
                              <div className="user-edit-box">
                                <div className="user-edit-scroll">
                                  <textarea
                                    value={editingMessageDraft}
                                    onChange={(event) => setEditingMessageDraft(event.target.value)}
                                    onPaste={handleEditAttachmentPaste}
                                    onKeyDown={(event) => {
                                      if (
                                        !isMobileViewport() &&
                                        event.key === 'Enter' &&
                                        !event.shiftKey &&
                                        !event.nativeEvent.isComposing
                                      ) {
                                        event.preventDefault()
                                        saveEditedUserMessage(message.id)
                                      }
                                    }}
                                    rows={typeof window !== 'undefined' && window.innerWidth <= 840 ? 1 : 2}
                                    autoFocus
                                  />
                                </div>
                                <input
                                  ref={editAttachmentInputRef}
                                  type="file"
                                  multiple
                                  accept="image/*,.pdf,.docx,.txt,.md,.markdown,.py,.js,.ts,.tsx,.jsx,.json,.csv,.log"
                                  style={{ display: 'none' }}
                                  onChange={handleEditAttachmentChange}
                                />
                                <div className="user-edit-actions">
                                  {editingMessageAttachments.length > 0 && (
                                    <div className="user-edit-attachments">
                                      {editingMessageAttachments.map((attachment) => (
                                        <span className="message-attachment-chip" key={attachment.id} title={attachment.filename}>
                                          <Paperclip size={12} />
                                          <span>{attachment.filename}</span>
                                          <button type="button" onClick={() => removeEditingAttachment(attachment.id)} disabled={editingAttachmentUploading || editingAttachmentCleaning} aria-label={`Remove ${attachment.filename}`}>
                                            <X size={12} />
                                          </button>
                                        </span>
                                      ))}
                                    </div>
                                  )}
                                  <button type="button" onClick={chooseEditAttachment} disabled={editingAttachmentUploading || editingAttachmentCleaning || chatSending}>
                                    {editingAttachmentUploading ? 'Uploading...' : editingAttachmentCleaning ? 'Discarding...' : 'Attach'}
                                  </button>
                                  <button type="button" onClick={cancelEditUserMessage} disabled={editingAttachmentUploading || editingAttachmentCleaning}>
                                    {editingAttachmentCleaning ? 'Discarding...' : 'Cancel'}
                                  </button>
                                  <button type="button" onClick={() => saveEditedUserMessage(message.id)} disabled={!editingMessageDraft.trim() || chatSending || editingAttachmentUploading || editingAttachmentCleaning}>Save</button>
                                </div>
                              </div>
                            ) : (
                              <div className="user-message-line">
                                <div className="user-message-actions">
                                  {!hasActiveInlineChoice && (
                                    <button type="button" onClick={() => startEditUserMessage(message)} disabled={chatSending} aria-label="Edit message">
                                      <SquarePen size={14} />
                                    </button>
                                  )}
                                </div>
                                <CollapsibleBubble content={message.content} />
                              </div>
                            )}
                          </>
                        ) : (
                          <>
                            {message.meta?.background_generating === true ? (
                              <div className="background-generating-wrap" aria-label="Sora is generating in background">
                                <div className="typing-indicator background-generating">
                                  <span />
                                  <span />
                                  <span />
                                </div>
                                <div className="background-generating-text"><em>Generating in background</em></div>
                              </div>
                            ) : (
                              <>
                                {reasoningContent && !timelineHasReasoning && (
                                  <div className="message-disclosure-row">
                                    <details className="message-reasoning">
                                      <summary><Lightbulb size={14} /> <span>Sora's Thinking</span></summary>
                                      <div>{reasoningContent}</div>
                                    </details>
                                  </div>
                                )}
                                {(() => {
                                  const rawTimeline = ((message.meta || {}) as Record<string, unknown>).event_timeline as Array<{t: string, [key: string]: unknown}> | undefined
                                  const timeline = normalizeEventTimelineForRender(rawTimeline)
                                  if (timeline && timeline.length > 0) {
                                    return timeline.map((node, i) =>
                                      node.t === 'text'
                                        ? <span key={`tl-${i}`}>{renderMessageContent(node.text as string)}</span>
                                        : node.t === 'reasoning'
                                          ? (
                                            <div className="message-disclosure-row" key={`tl-${i}`}>
                                              <details className="message-reasoning">
                                                <summary><Lightbulb size={14} /> <span>Sora's Thinking</span></summary>
                                                <div>{node.text as string}</div>
                                              </details>
                                            </div>
                                          )
                                          : <ToolCard key={`tl-${i}`} tool={node.tool as string} status={node.status as 'start' | 'done' | 'error'} label={node.label as string} count={node.count as number | null} returnedCount={node.returned_count as number | null} />
                                    )
                                  }
                                  if (message.content) return renderMessageContent(message.content)

                                  const messageMeta = (message.meta || {}) as Record<string, unknown>
                                  const isLatestMessage = message.id === messages[messages.length - 1]?.id
                                  const shouldShowTyping =
                                    (chatSending || messageChoiceActive) &&
                                    isLatestMessage &&
                                    !messageMeta.generation_stopped &&
                                    !reasoningContent &&
                                    !toolStatusText

                                  if (shouldShowTyping) {
                                    return (
                                      <div className="typing-indicator" aria-label="Sora is thinking">
                                        <span />
                                        <span />
                                        <span />
                                      </div>
                                    )
                                  }

                                  return !reasoningContent && !toolStatusText ? <span>Generation stopped.</span> : null
                                })()}
                                {(() => {
                                  const _rawTl = ((message.meta || {}) as Record<string, unknown>).event_timeline as Array<{t: string, [key: string]: unknown}> | undefined
                                  const _files = (Array.isArray(_rawTl) ? _rawTl : []).filter((n) => n && n.t === 'tool' && n.tool === 'create_file' && n.status === 'done' && n.filename).filter((n) => {
                                    // 阶段5：同一 artifact_id 只在最后出现的消息里显示，跨 artifact_id 独立不干扰
                                    const _artId = n.artifact_id as string | undefined
                                    if (!_artId) return true
                                    const _lastMsgId = lastMsgIdOfArtifact.get(_artId)
                                    if (!_lastMsgId) return true
                                    return _lastMsgId === message.id
                                  })
                                  if (!_files.length) return null
                                  return (
                                    <div className="artifact-card-list">
                                      {_files.map((n, i) => {
                                        const artifactId = (n.artifact_id as string | undefined) ?? null
                                        const latest = artifactId ? artifactsById[artifactId] : undefined
                                        const fname = latest?.filename ?? (n.filename as string)
                                        const dl = latest?.download_url ?? (n.download_url as string | null)
                                        const ext = latest?.extension ?? (n.extension as string | undefined) ?? ''
                                        const ver = latest?.version ?? (n.version as number | undefined) ?? 1
                                        const wc = latest?.word_count ?? (n.word_count as number | undefined) ?? 0
                                        const lc = latest?.line_count ?? (n.line_count as number | undefined) ?? 0
                                        const upd = latest?.updated_at ?? null
                                        return (
                                          <ArtifactCard key={`art-${i}`} artifactId={artifactId} filename={fname} extension={ext} version={ver} wordCount={wc} lineCount={lc} downloadUrl={dl} updatedAt={upd} onOpen={() => { const _conv = conversations.find((c) => c.id === activeConversationId); setOpenArtifact({ artifactId, filename: fname, downloadUrl: dl, inProject: Boolean(_conv?.projectId) }); setArtifactPanelWidth(480); openArtifactPanel('canvas') }} />
                                        )
                                      })}
                                    </div>
                                  )
                                })()}
                                {!normalizeEventTimelineForRender(((message.meta || {}) as Record<string, unknown>).event_timeline as Array<{t: string, [key: string]: unknown}> | undefined).length && toolStatusText && (
                                  <div className={`chat-message-tool-status ${toolStatusState === 'error' ? 'error' : ''}`}>
                                    {toolStatusText}
                                  </div>
                                )}
                                {(message.content || reasoningContent || toolStatusText || !chatSending) && (
                                  chatSending || messageChoiceActive ? (
                                    <div className="message-actions message-actions-placeholder" aria-hidden="true" />
                                  ) : (
                                    <div className="message-actions">
                                      {(renderMessageSourceBody(message) || formatMessageSourceTime(message) || formatMessageSourceModel(message)) && (
                                        <div className="message-source-action">
                                          <button
                                            className={sourceMenuMessageId === message.id ? 'menu-open' : ''}
                                            type="button"
                                            onClick={() => setSourceMenuMessageId((value) => value === message.id ? null : message.id)}
                                            aria-label="Show source"
                                          >
                                            <FileSearch size={16} />
                                          </button>
                                          {sourceMenuMessageId === message.id && (
                                            <div className="message-source-popover">
                                              <div className="message-source-head">
                                                <div className="message-source-time">{formatMessageSourceTime(message)}</div>
                                                {formatMessageSourceModel(message) && (
                                                  <div className="message-source-model">{formatMessageSourceModel(message)}</div>
                                                )}
                                              </div>
                                              {renderMessageSourceBody(message)}
                                            </div>
                                          )}
                                        </div>
                                      )}
                                      {(message.content || (!chatSending && !reasoningContent && !toolStatusText)) && (
                                        <button
                                          className={copiedMessageId === message.id ? 'copied' : ''}
                                          type="button"
                                          onClick={() => copyMessageContent(message.id, message.content || 'Generation stopped.')}
                                          aria-label="Copy message"
                                          title={copiedMessageId === message.id ? 'Copied' : 'Copy'}
                                        >
                                          {copiedMessageId === message.id ? <Check size={16} /> : <Copy size={16} />}
                                        </button>
                                      )}
                                      {!hasActiveInlineChoice && (
                                        <button type="button" onClick={() => regenerateAssistant(message.id)} disabled={chatSending} aria-label="Regenerate response">
                                          <RotateCcw size={16} />
                                        </button>
                                      )}
                                    </div>
                                  )
                                )}
                              </>
                            )}
                          </>
                        )}
                      </article>
                    )
                  })
                )}
                {compressingConvs.has(activeConversationId) && (
                  <div className="compression-divider compressing">
                    <span className="compression-divider-label"><Timer size={13} style={{ verticalAlign: '-2px' }} /> Tidying up…</span>
                  </div>
                )}
                <div ref={messagesEndRef} style={{ height: 0 }} />
              </>
            ) : (
              <section className="welcome">
                <div className="welcome-title">
                  <h1>{timeGreeting}</h1>
                  {activeProject !== 'daily' && activeProjectName && (
                    <p className="welcome-project-context">In Project {activeProjectName}</p>
                  )}
                  <div className="today-strip" aria-label="Today">
                    <button
                      type="button"
                      onClick={() => {
                        void changeActiveView('life').then((changed) => {
                          if (!changed) return
                          setActiveLifeSubview('moments')
                        })
                      }}
                    >
                      <span>Moment</span>
                      <strong>{welcomeStats.moment}</strong>
                    </button>
                    <button type="button" onClick={openActiveMemories}>
                      <span>Memory</span>
                      <strong>{activeProject === 'daily'
                        ? welcomeStats.memory
                        : projectWelcomeMemoryCount === null
                          ? 'Loading'
                          : `${projectWelcomeMemoryCount} separate`}</strong>
                    </button>
                    <button type="button" onClick={() => openSettings('appearance')}>
                      <span>Theme</span>
                      <strong>{appThemeName}</strong>
                    </button>
                  </div>
                </div>
              </section>
            )}
          </div>
        </section>

        {showScrollButton && (
          <button
            className="scroll-to-bottom-btn"
            type="button"
            onClick={() => scrollChatToBottom('smooth')}
            aria-label="Scroll to bottom"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">
              <path d="M8 3v10M3 9l5 5 5-5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          </button>
        )}

        <section className="composer-wrap" ref={composerWrapRef}>
          {currentInlinePendingChoice && activeInlineChoiceMessage ? (
            <ChoiceCard
              key={`${activeInlineChoiceMessage.id}-${activeInlineAnswers.length}`}
              question={currentInlinePendingChoice.question}
              options={currentInlinePendingChoice.options}
              multi={currentInlinePendingChoice.multi}
              onSubmit={(text) => handleInlineChoiceSubmit(activeInlineChoiceMessage, text)}
            />
          ) : currentPendingChoice ? (
            <ChoiceCard
              key={currentPendingChoice.id}
              question={currentPendingChoice.question}
              options={currentPendingChoice.options}
              multi={currentPendingChoice.multi}
              onSubmit={(txt) => {
                if (!txt || !txt.trim()) return
                setChoicePendingAnswers((prev) => [...prev, txt])
              }}
            />
          ) : (
          <div className="composer">
            <textarea
              placeholder={hasActiveInlineChoice ? 'Please answer the choice above…' : attachmentUploading ? 'Uploading...' : 'Chat with Sora...'}
              rows={1}
              ref={chatTextareaRef}
              value={chatDraft}
              disabled={Boolean(editingMessageId) || hasActiveInlineChoice}
              onChange={(event) => {
                if (editingMessageId) return
                setChatDraft(event.target.value)
                autoResize(chatTextareaRef.current)
              }}
              onPaste={handleConversationAttachmentPaste}
              onPointerDown={(event) => {
                if (editingMessageId) {
                  event.preventDefault()
                  return
                }
                handleChatInputFocus()
              }}
              onFocus={(event) => {
                if (editingMessageId) {
                  event.currentTarget.blur()
                  return
                }
                handleChatInputFocus()
              }}
              onBlur={handleChatInputBlur}
              onKeyDown={(event) => {
                if (editingMessageId) {
                  event.preventDefault()
                  return
                }
                const isMobile = !isEmbedExt && typeof window !== 'undefined' && window.innerWidth <= 840
                if (!isMobile && event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  sendCurrentMessage()
                }
              }}
              style={{ resize: 'none' }}
            />
            {pendingAttachmentPreview.length > 0 && (
              <div className="composer-pending-attachments" aria-label="Attachments ready for this conversation">
                {pendingAttachmentPreview.map((attachment) => (
                  <span className="composer-attachment-chip" key={attachment.id} title={attachment.filename}>
                    <Paperclip size={12} />
                    <span>{attachment.filename}</span>
                    <button type="button" onClick={() => removeConversationAttachment(attachment.id)} aria-label={`Remove ${attachment.filename}`}>
                      <X size={12} />
                    </button>
                  </span>
                ))}
              </div>
            )}
            <div className="composer-actions">
              <div className="composer-left">
                <input
                  ref={attachmentInputRef}
                  type="file"
                  multiple
                  accept="image/*,.pdf,.docx,.txt,.md,.markdown,.py,.js,.ts,.tsx,.jsx,.json,.csv,.log"
                  style={{ display: 'none' }}
                  onChange={handleConversationAttachmentChange}
                />
                <input
                  ref={mobilePhotoInputRef}
                  type="file"
                  multiple
                  accept="image/*"
                  style={{ display: 'none' }}
                  onChange={handleConversationAttachmentChange}
                />
                <button
                  className="icon-button small composer-attach-button"
                  type="button"
                  onPointerDown={(event) => {
                    event.preventDefault()
                    if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
                  }}
                  onClick={(event) => {
                    event.currentTarget.blur()
                    chooseConversationAttachment()
                  }}
                  disabled={attachmentUploading}
                  aria-label="Upload attachment"
                  title={attachmentUploading ? 'Uploading attachment...' : 'Upload attachment'}
                >
                  <Paperclip size={17} />
                </button>
                <div className="tool-menu-wrap" ref={toolsRef}>
                  <button
                    className={`icon-button small ${toolsOpen ? 'menu-open' : ''}`}
                    type="button"
                    onPointerDown={(event) => {
                      event.preventDefault()
                      if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
                    }}
                    onClick={(event) => {
                      event.currentTarget.blur()
                      setToolsOpen((value) => !value)
                    }}
                    aria-label="Tools"
                  >
                    <Code2 size={16} />
                  </button>
                  {toolsOpen && (
                    <div className="tool-menu">
                      {isMobileViewport() ? (
                        <>
                          <button
                            className="mobile-tool-attachment"
                            type="button"
                            disabled={attachmentUploading}
                            onPointerDown={(event) => {
                              event.preventDefault()
                              if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
                            }}
                            onClick={(event) => {
                              event.currentTarget.blur()
                              mobilePhotoInputRef.current?.click()
                              setToolsOpen(false)
                            }}
                          >
                            <ImagePlus size={14} />
                            Photos
                            <span>{attachmentUploading ? 'Uploading' : 'Gallery'}</span>
                          </button>
                          <button
                            className="mobile-tool-attachment"
                            type="button"
                            disabled={attachmentUploading}
                            onPointerDown={(event) => {
                              event.preventDefault()
                              if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
                            }}
                            onClick={(event) => {
                              event.currentTarget.blur()
                              chooseConversationAttachment()
                              setToolsOpen(false)
                            }}
                          >
                            <Paperclip size={14} />
                            Files
                            <span>{attachmentUploading ? 'Uploading' : 'Browse'}</span>
                          </button>
                        </>
                      ) : (
                        <button
                          className="mobile-tool-attachment"
                          type="button"
                          disabled={attachmentUploading}
                          onPointerDown={(event) => {
                            event.preventDefault()
                            if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
                          }}
                          onClick={(event) => {
                            event.currentTarget.blur()
                            chooseConversationAttachment()
                            setToolsOpen(false)
                          }}
                        >
                          <Paperclip size={14} />
                          Attachment
                          <span>{attachmentUploading ? 'Uploading' : 'Upload'}</span>
                        </button>
                      )}
                      <button
                        className={worthRememberingEnabled ? 'active' : ''}
                        type="button"
                        onPointerDown={(event) => {
                          event.preventDefault()
                          if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
                        }}
                        onClick={(event) => {
                          event.currentTarget.blur()
                          const next = !worthRememberingEnabled
                          setWorthRememberingEnabled(next)
                          if (next) {
                            webSearchEnabledForTurnRef.current = false
                            setWebSearchEnabledForTurn(false)
                          }
                        }}
                      >
                        <Brain size={14} />
                        Worth remembering
                        <span>{worthRememberingEnabled ? 'On' : 'Off'}</span>
                      </button>
                      <button
                        className={webSearchEnabledForTurn ? 'active' : ''}
                        type="button"
                        onPointerDown={(event) => {
                          event.preventDefault()
                          if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
                        }}
                        onClick={(event) => {
                          event.currentTarget.blur()
                          const next = !webSearchEnabledForTurn
                          webSearchEnabledForTurnRef.current = next
                          setWebSearchEnabledForTurn(next)
                          if (next) {
                            setWorthRememberingEnabled(false)
                          }
                        }}
                      >
                        <Search size={14} />
                        Web search
                        <span>{webSearchEnabledForTurn ? 'On' : 'Off'}</span>
                      </button>
                    </div>
                  )}
                </div>
                <span>{attachmentUploading ? 'Uploading attachment...' : attachmentNotice || 'Enter to send · Shift+Enter for new line'}</span>
              </div>
              <div className="composer-right">
                <button
                  className={chatSending ? 'send-button stop' : 'send-button'}
                  type="button"
                  onClick={chatSending ? stopCurrentGeneration : () => sendCurrentMessage()}
                  disabled={!chatSending && (hasActiveInlineChoice || compressingConvs.has(activeConversationId) || Boolean(editingMessageId) || attachmentUploading || (!chatDraft.trim() && pendingAttachmentPreview.length === 0))}
                  aria-label={chatSending ? 'Stop generation' : attachmentUploading ? 'Uploading attachment' : 'Send message'}
                  title={chatSending ? 'Stop generation' : attachmentUploading ? 'Uploading attachment' : 'Send'}
                >
                  {chatSending ? <Square size={14} /> : <Send size={16} />}
                </button>
              </div>
            </div>
          </div>
          )}
        </section>
        </div>
        {activeView === 'reader' && readerMode === 'reading' && !readerDrawerOpen && (
          <button
            type="button"
            className="reader-drawer-open-btn"
            onClick={() => setReaderDrawerOpen(true)}
            aria-label="打开陪读"
            title="打开陪读"
          >
            <PanelRightOpen size={18} />
          </button>
        )}
        {activeView === 'chat' ? null
         : activeView === 'life' ? (
          activeLifeSubview === 'overview' ? (
            <LifeOverviewPage
              moments={moments}
              momentsReady={moments.length > 0 || momentsFirstLoadDoneRef.current}
              diaryVersion={syncVersions?.diary ?? null}
              onOpenMoments={() => setActiveLifeSubview('moments')}
              onOpenCalendar={(date) => {
                setDiaryToolMode('daily')
                setLifeCalendarInitialDate(date || null)
                setActiveLifeSubview('calendar')
              }}
              onOpenConsole={() => setActiveLifeSubview('console')}
            />
          ) : (
            <div className="life-sub-page-wrap">
              <button
                type="button"
                className="life-sub-back-button"
                onClick={() => setActiveLifeSubview('overview')}
                aria-label="Back to Life overview"
              >
                <ChevronRight size={16} />
              </button>
              {activeLifeSubview === 'moments' ? (
                renderMomentsView()
              ) : activeLifeSubview === 'calendar' ? (
                <CalendarPage
                  initialMode={diaryToolMode}
                  initialDate={lifeCalendarInitialDate}
                  diaryVersion={syncVersions?.diary ?? null}
                />
              ) : (
                <ConsolePage />
              )}
            </div>
          )
        ) : activeView === 'reader' ? (
          <ReaderPage
            categoryFilter={readerCategoryFilter}
            onCategoriesShouldRefresh={refreshReaderCategories}
            onBookCountChange={setReaderBookCount}
            onModeChange={setReaderMode}
            onContextChange={handleReaderContextChange}
            booksVersion={syncVersions?.books ?? null}
            readerBackRef={readerReadingCloseRef}
            readerAnnCloseRef={readerAnnCloseRef}
          />
        ) : activeView === 'memory' ? (
          renderMemoryView()
        ) : (
          <section className="view-placeholder" aria-label={activeViewTitle}>
            <div className="view-placeholder-inner">
              <div className="view-placeholder-icon">
                {mainViewItems.find((item) => item.id === activeView)?.icon}
              </div>
              <h1>{activeViewTitle}</h1>
            </div>
          </section>
        )}
      <div className={`mobile-bottom-fade ${activeView === 'chat' ? 'active' : ''}`} aria-hidden="true" />

      <nav className="mobile-bottom-nav" aria-label="Mobile primary navigation" style={{ gridAutoFlow: 'column', gridAutoColumns: '1fr' }}>
        {mobileBottomViewItems.map((item) => (
          <button
            key={item.id}
            className={activeView === item.id ? 'active' : ''}
            type="button"
            onClick={() => { void changeActiveView(item.id) }}
            aria-label={item.label}
          >
            {item.icon}
            <span>{item.label}</span>
          </button>
        ))}
      </nav>

      </main>
      {(artifactPanelOpen || artifactPanelClosing) && (() => {
        const closeAll = () => { closeArtifactPanel() }
        const currentConv = conversations.find((c) => c.id === activeConversationId)
        const inProjectHere = Boolean(currentConv?.projectId)
        const conversationArtifacts = Object.values(artifactsById)
          .filter((a) => a.conversation_id === activeConversationId && visibleArtifactIds.has(a.artifact_id))
          .sort((a, b) => {
            const ta = a.updated_at ? Date.parse(a.updated_at) : 0
            const tb = b.updated_at ? Date.parse(b.updated_at) : 0
            return (tb || 0) - (ta || 0)
          })
        return (
          <>
          <div className="artifact-backdrop" onClick={closeAll} />
          <aside className={`artifact-panel ${artifactPanelOverlayMode ? 'overlay-mode' : ''}`} style={{ ['--artifact-width' as string]: `${artifactPanelWidth}px` } as React.CSSProperties}>
            <div
              className="artifact-resizer"
              onPointerDown={(event) => {
                event.preventDefault()
                const startX = event.clientX
                const startWidth = artifactPanelWidth
                const handlePointerMove = (moveEvent: PointerEvent) => {
                  const nextWidth = Math.min(720, Math.max(360, startWidth - (moveEvent.clientX - startX)))
                  setArtifactPanelWidth(nextWidth)
                }
                const handlePointerUp = () => {
                  window.removeEventListener("pointermove", handlePointerMove)
                  window.removeEventListener("pointerup", handlePointerUp)
                }
                window.addEventListener("pointermove", handlePointerMove)
                window.addEventListener("pointerup", handlePointerUp)
              }}
            />
            {artifactPanelMode === 'list' || !openArtifact ? (
              <div className="artifact-list">
                <div className="artifact-list-head">
                  <span className="artifact-list-title">Artifacts ({conversationArtifacts.length})</span>
                  <button type="button" className="artifact-list-close" onClick={closeAll} aria-label="Close">
                    <X size={16} />
                  </button>
                </div>
                <div className="artifact-list-items">
                  {conversationArtifacts.length === 0 ? (
                    <div className="artifact-list-empty">No artifacts yet.</div>
                  ) : (
                    conversationArtifacts.map((rec) => (
                      <ArtifactCard
                        key={rec.artifact_id}
                        artifactId={rec.artifact_id}
                        filename={rec.filename}
                        extension={rec.extension}
                        version={rec.current_version}
                        wordCount={rec.word_count}
                        lineCount={rec.line_count}
                        downloadUrl={rec.download_url}
                        updatedAt={rec.updated_at}
                        onOpen={() => {
                          setOpenArtifact({ artifactId: rec.artifact_id, filename: rec.filename, downloadUrl: rec.download_url, inProject: inProjectHere })
                          setArtifactPanelMode('canvas')
                        }}
                      />
                    ))
                  )}
                </div>
              </div>
            ) : (
              <ArtifactCanvas
                artifactId={openArtifact.artifactId}
                filename={openArtifact.filename}
                downloadUrl={openArtifact.downloadUrl}
                inProject={openArtifact.inProject}
                onClose={closeAll}
                onBackToList={() => setArtifactPanelMode('list')}
                onVersionSaved={(rec) => {
                  setArtifactsById((prev) => ({ ...prev, [rec.artifact_id]: rec }))
                  setOpenArtifact((cur) => cur && cur.artifactId === rec.artifact_id ? { artifactId: rec.artifact_id, filename: rec.filename, downloadUrl: rec.download_url, inProject: cur.inProject } : cur)
                }}
              />
            )}
          </aside>
          </>
        )
      })()}


      {projectPanelId && (
        <ProjectPanel
          project={projects.find((item) => item.id === projectPanelId)!}
          onClose={() => setProjectPanelId(null)}
          onSaved={(savedProject) => {
            setProjects((items) =>
              items.map((item) =>
                item.id === savedProject.id
                  ? {
                      ...item,
                      name: savedProject.name || item.name,
                      description: savedProject.description && savedProject.description !== 'Project workspace'
                        ? savedProject.description
                        : (item.description === 'Project workspace' ? '' : item.description || ''),
                      system_prompt: savedProject.system_prompt || item.system_prompt || '',
                      meta: savedProject.meta || item.meta || {},
                      created_at: savedProject.created_at || item.created_at || null,
                    }
                  : item,
              ),
            )
          }}
          onDeleted={(projectId) => {
            setProjects((items) => items.filter((item) => item.id !== projectId))
            setConversations((items) => items.filter((item) => item.projectId !== projectId))
            setProjectPanelId(null)
            setActiveProject('daily')
          }}
        />
      )}

      {draftProjectOpen && (
        <ProjectPanel
          project={{ id: 'new-project', name: 'New project', description: 'Configure prompt, memory, and files.' }}
          onClose={() => setDraftProjectOpen(false)}
          onSaved={(savedProject) => {
            const project = {
              id: savedProject.id as ProjectId,
              name: savedProject.name || 'Untitled project',
              description: savedProject.description && savedProject.description !== 'Project workspace' ? savedProject.description : '',
              system_prompt: savedProject.system_prompt || '',
              meta: savedProject.meta || {},
              created_at: savedProject.created_at || null,
            }
            setProjects((items) => [project, ...items])
            setExpandedProjects((items) => (items.includes(project.id) ? items : [project.id, ...items]))
            setDraftProjectOpen(false)
            setProjectPanelId(project.id)
            setActiveProject(project.id)
          }}
          onDeleted={() => setDraftProjectOpen(false)}
        />
      )}

      {modal === 'settings' && (
        <SettingsModal
          key={settingsInitialTab}
          initialTab={settingsInitialTab}
          onClose={() => setModal(null)}
          customBgDesktop={customBgDesktop}
          setCustomBgDesktop={setCustomBgDesktop}
          customBgMobile={customBgMobile}
          setCustomBgMobile={setCustomBgMobile}
          onThemeChange={setAppThemeName}
          onIntegrationSettingsChange={(availability) => {
            setToolAvailability(availability)
          }}
        />
      )}
      </div>
    </>
  )
}





function renderUserMessageAttachments(
  message: MessageRecord,
  onRemove?: (attachmentId: string) => void,
) {
  const attachments = Array.isArray(message.meta?.attachments) ? message.meta.attachments : []
  if (attachments.length === 0) return null

  return (
    <div className="message-attachment-row">
      {attachments.map((attachment, index) => {
        const item = attachment && typeof attachment === 'object' ? attachment as Record<string, unknown> : {}
        const id = String(item.id || '')
        const filename = String(item.filename || 'attachment')
        const contentLength = Number(item.content_length || 0)

        return (
          <span className="message-attachment-chip" key={`${id || filename}-${index}`} title={filename}>
            <Paperclip size={12} />
            <span>{filename}</span>
            {contentLength > 0 && <em>{contentLength.toLocaleString()} chars</em>}
            {id && onRemove && (
              <button type="button" onClick={() => onRemove(id)} aria-label={`Remove ${filename}`}>
                <X size={12} />
              </button>
            )}
          </span>
        )
      })}
    </div>
  )
}



const MessageContent = memo(function MessageContent({ content }: { content: string }) {
  // 模型输出的 markdown 转 HTML 后必须消毒，防止内容里夹带的脚本被执行
  const html = useMemo(
    () => DOMPurify.sanitize(enhanceRenderedMessageHtml(marked.parse(content || '') as string)),
    [content],
  )

  // 流式中若整块替换 innerHTML，正在横滚的表格/代码块容器会被销毁重建，
  // 用户的横滚手势被每帧打断（根本滚不动）。改用 morphdom 原地增量更新：
  // 只改真正变化的节点，滚动容器 DOM 被复用 -> 手势不被打断、scrollLeft 天然保留。
  const proseRef = useRef<HTMLDivElement | null>(null)

  useLayoutEffect(() => {
    const root = proseRef.current
    if (!root) return
    const next = document.createElement('div')
    next.innerHTML = html
    // childrenOnly: 只 morph 子节点，保留 React 管理的外层 div（ref/onClick/className 不动）
    morphdom(root, next, { childrenOnly: true })
  }, [html])

  const copyCodeBlock = async (event: React.MouseEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement

    // 生成文件的下载接口现在需要登录，普通 <a> 点击不带凭证（尤其安卓 App），
    // 所以拦截这类链接改成带凭证拉取 blob 再触发保存
    const downloadLink = target.closest('a[href]') as HTMLAnchorElement | null
    if (downloadLink && downloadLink.href.includes('/api/tools/download/')) {
      event.preventDefault()
      try {
        await saveDownloadedFile(downloadLink.href)
      } catch {
        alert('Download failed, please try again')
      }
      return
    }

    const button = target.closest('[data-code-copy]') as HTMLButtonElement | null
    if (!button) return

    const block = button.closest('.prose-code-block')
    const code = block?.querySelector('code')?.textContent || ''
    if (!code) return

    try {
      await navigator.clipboard.writeText(code)
    } catch {
      const textarea = document.createElement('textarea')
      textarea.value = code
      textarea.setAttribute('readonly', '')
      textarea.style.position = 'fixed'
      textarea.style.left = '-9999px'
      document.body.appendChild(textarea)
      textarea.select()
      document.execCommand('copy')
      document.body.removeChild(textarea)
    }

    button.dataset.copied = 'true'
    button.title = 'Copied'
    button.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"></path></svg>'
    window.setTimeout(() => {
      delete button.dataset.copied
      button.title = 'Copy'
      button.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"></rect><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"></path></svg>'
    }, 900)
  }

  return <div ref={proseRef} className="prose-sora" onClick={copyCodeBlock} />
})

function renderMessageContent(content: string) {
  return <MessageContent content={content} />
}


function formatMessageSourceTime(message: MessageRecord) {
  const value = message.created_at
  if (!value) return ''

  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''

  return new Intl.DateTimeFormat('en-GB', {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)
}

function formatMessageSourceModel(message: MessageRecord) {
  const meta = message.meta || {}
  const modelPresetName = typeof meta.model_preset_name === 'string' ? meta.model_preset_name.trim() : ''
  const modelName = typeof meta.model === 'string' ? meta.model.trim() : ''
  return modelPresetName || modelName
}

function renderMessageSourceBody(message: MessageRecord) {
  if (message.role !== 'assistant') return null

  const meta = message.meta || {}
  const toolsUsed = Array.isArray(meta.tools_used) ? meta.tools_used : []
  const getToolName = (tool: unknown) => {
    if (!tool || typeof tool !== 'object') return ''
    return 'name' in tool ? String((tool as Record<string, unknown>).name || '') : ''
  }

  const getArrayField = (item: Record<string, unknown>, keys: string[]) => {
    for (const key of keys) {
      const value = item[key]
      if (Array.isArray(value)) return value as unknown[]
    }
    return []
  }
  const normalizeSourceItem = (value: unknown, index: number, fallbackSource: string): Record<string, unknown> | null => {
    if (value && typeof value === 'object') {
      const item = value as Record<string, unknown>
      return {
        ...item,
        source: item.source || fallbackSource,
      }
    }
    const label = String(value || '').trim()
    if (!label) return null
    return {
      id: `${fallbackSource}-${index}-${label}`,
      title: label,
      filename: label,
      source: fallbackSource,
    }
  }
  const isSourceImageItem = (item: Record<string, unknown>) => {
    const typeText = String(item.file_type || item.type || '').toLowerCase()
    const nameText = String(item.filename || item.title || '').toLowerCase()
    return typeText.includes('image') || /\.(png|jpe?g|gif|webp|bmp|svg|heic|heif)$/i.test(nameText)
  }
  const getHref = (value: unknown) => {
    const raw = String(value || '')
    if (!raw) return ''
    if (/^https?:\/\//.test(raw)) return raw
    if (raw.startsWith('/api/')) return resolveAssetUrl(raw)
    if (raw.startsWith('/')) return resolveAssetUrl(`/api${raw}`)
    return raw
  }
  const memoryToolRounds = toolsUsed.filter((tool) => getToolName(tool) === 'memory_tool_loop')
  const directMcpTools = toolsUsed.filter((tool) => {
    const name = getToolName(tool).toLowerCase()
    if (!name || name === 'memory_tool_loop') return false
    if (name.includes('project_files') || name.includes('conversation_attachments') || name.includes('web_search')) return false
    const item = tool && typeof tool === 'object' ? tool as Record<string, unknown> : {}
    return Boolean(item.used) || Boolean(item.error) || Boolean(item.detail) || getArrayField(item, ['items', 'files', 'results']).length > 0
  })
  const truncateSourceText = (value: unknown, maxLength = 180) => {
    const text = String(value || '').replace(/\s+/g, ' ').trim()
    return text.length > maxLength ? `${text.slice(0, maxLength).trim()}...` : text
  }
  const isMomentSourceItem = (item: Record<string, unknown>) =>
    String(item.source || '').toLowerCase() === 'moment' || Boolean(item.moment_id)

  const formatMomentSourceMeta = (item: Record<string, unknown>) => {
    const parts: string[] = []
    const sourceType = String(item.source_type || '').toLowerCase()
    if (sourceType === 'manual') {
      parts.push('User')
    } else if (sourceType === 'proactive') {
      parts.push('Sora')
    } else if (sourceType) {
      parts.push(sourceType)
    }
    const scope = String(item.scope || '')
    if (scope === 'project') {
      parts.push('Project')
    } else if (scope === 'daily') {
      parts.push('Daily')
    }
    const commentCount = Number(item.comment_count || 0)
    if (commentCount > 0) {
      parts.push(`${commentCount} comment${commentCount === 1 ? '' : 's'}`)
    }
    return parts.join(' / ')
  }

  const getMomentSourceContent = (item: Record<string, unknown>) => {
    const explicitContent = item.display_content || item.moment_content
    if (explicitContent) return explicitContent
    const fallbackContent = item.content || item.summary
    if (typeof fallbackContent !== 'string') return fallbackContent
    const contentMarkerIndex = fallbackContent.lastIndexOf('内容：')
    if (contentMarkerIndex >= 0) {
      return fallbackContent.slice(contentMarkerIndex + '内容：'.length).trim()
    }
    const asciiMarkerIndex = fallbackContent.lastIndexOf('Content:')
    if (asciiMarkerIndex >= 0) {
      return fallbackContent.slice(asciiMarkerIndex + 'Content:'.length).trim()
    }
    return fallbackContent
  }

  const renderSourceToolItem = (
    resultItemRaw: unknown,
    resultIndex: number,
    keyPrefix: string,
  ) => {
    const resultItem = normalizeSourceItem(resultItemRaw, resultIndex, '')
    if (!resultItem) return null
    // 阶段4b：create_file 的 source 卡片直接不渲染（会话里已经有独立 artifact 卡片了）
    if (String(resultItem.source || '').toLowerCase() === 'generated_file') return null
    const resultUrl = getHref(resultItem.url || resultItem.download_url)
    const label = String(resultItem.title || resultItem.filename || '')

    if (isMomentSourceItem(resultItem)) {
      const sourceText = truncateSourceText(
        getMomentSourceContent(resultItem),
        220,
      )
      const sourceMeta = truncateSourceText(resultItem.display_meta || formatMomentSourceMeta(resultItem), 120)
      return (
        <p className="message-source-tool-item message-source-line" key={`${keyPrefix}-${resultIndex}`}>
          <span>moment</span>
          {sourceText || label || 'Moment'}
          {sourceMeta ? ` / ${sourceMeta}` : ''}
        </p>
      )
    }

    if (String(resultItem.source || '').toLowerCase() === 'memory_source') {
      const memoryTitle = String(resultItem.conversation_title || 'Historical conversation')
      const quoteText = truncateSourceText(resultItem.quote, 150)
      const contextBeforeText = truncateSourceText(resultItem.context_before, 110)
      const sourceText = [quoteText, contextBeforeText].filter(Boolean).join(' / ')
      return (
        <p className="message-source-tool-item message-source-line" key={`${keyPrefix}-${resultIndex}`}>
          <span>recall</span>
          {memoryTitle}
          {sourceText ? ` ${sourceText}` : ''}
        </p>
      )
    }

    // annotation_id branch: co-reading annotation (search_annotations / add_annotation result)
    if (resultItem.annotation_id) {
      const annSource = String(resultItem.source || 'ai')
      const bookTitle = String(resultItem.book_title || '')
      const anchorText = truncateSourceText(resultItem.anchor_text, 80)
      const noteText = truncateSourceText(resultItem.note, 100)
      const anchorPart = anchorText ? `「${anchorText}」` : ''
      const bookPart = bookTitle ? `${anchorPart ? ' · ' : ''}${bookTitle}` : ''
      const notePart = noteText ? ` / ${noteText}` : ''
      return (
        <p className="message-source-tool-item message-source-line" key={`${keyPrefix}-${resultIndex}`}>
          <span>{annSource}</span>
          {anchorPart}{bookPart}{notePart}
        </p>
      )
    }

    const sourceText = truncateSourceText(resultItem.content || resultItem.summary)
    const hasResultLead = Boolean(resultUrl || label)
    return (
      <p className="message-source-tool-item message-source-line" key={`${keyPrefix}-${resultIndex}`}>
        <span>{String(resultItem.source || resultItem.entry_type || resultIndex + 1)}</span>
        {resultUrl
          ? <a href={resultUrl} target="_blank" rel="noopener noreferrer">{label}</a>
          : label}
        {sourceText ? `${hasResultLead ? ' ' : ''}${sourceText}` : ''}
      </p>
    )
  }

  const collectInjectedToolItems = (nameParts: string[]) =>
    toolsUsed.flatMap((tool) => {
      const item = tool && typeof tool === 'object' ? tool as Record<string, unknown> : {}
      const name = getToolName(tool).toLowerCase()
      if (!nameParts.some((part) => name.includes(part))) return []
      const fallbackSource = name.includes('conversation_attachments') ? 'attachment' : name.replaceAll('_', ' ')
      return getArrayField(item, ['items', 'files', 'results'])
        .map((value, index) => normalizeSourceItem(value, index, fallbackSource))
        .filter(Boolean) as Record<string, unknown>[]
    })
  const injectedFiles = [
    ...(Array.isArray(meta.injected_files) ? meta.injected_files as Record<string, unknown>[] : []),
    ...collectInjectedToolItems(['project_files', 'conversation_attachments']).filter((item) =>
      !isSourceImageItem(item)
    ),
  ]
  const injectedImages = [
    ...(Array.isArray(meta.injected_images) ? meta.injected_images as Record<string, unknown>[] : []),
    ...collectInjectedToolItems(['conversation_attachments']).filter((item) =>
      isSourceImageItem(item)
    ),
  ]

  if (memoryToolRounds.length === 0 && directMcpTools.length === 0 && injectedFiles.length === 0 && injectedImages.length === 0) {
    return (
      <div className="message-status-body">
        <section>
          <strong>MCP tools</strong>
          <p className="message-source-line">No MCP tools or injected files/images for this reply.</p>
        </section>
      </div>
    )
  }

  return (
    <div className="message-status-body">
        {(memoryToolRounds.length > 0 || directMcpTools.length > 0) && (
          <section>
            <strong>MCP tools</strong>
            {directMcpTools.map((tool, index) => {
              const item = tool && typeof tool === 'object' ? tool as Record<string, unknown> : {}
              const name = getToolName(tool).replaceAll('_', ' ')
              const resultItems = getArrayField(item, ['items', 'files', 'results'])
              const url = getHref(item.url || item.download_url)
              const count = item.returned_count ?? item.result_count ?? item.count

              return (
                <div className="message-source-tool-round" key={`direct-${name}-${index}`}>
                  <p className="message-source-line">
                    {item.error ? <span>error</span> : (name !== 'memories' && <span>done</span>)}
                    {url
                      ? <a href={url} target="_blank" rel="noopener noreferrer">{String(item.title || item.filename || name)}</a>
                      : String(item.title || item.filename || name)}
                    {typeof count !== 'undefined' ? ` · ${String(count)} result${String(count) === '1' ? '' : 's'}` : ''}
                    {item.detail ? ` · ${String(item.detail)}` : ''}
                  </p>
                  {resultItems.slice(0, 30).map((resultItemRaw, resultIndex) =>
                    renderSourceToolItem(resultItemRaw, resultIndex, `direct-${index}`)
                  )}
                </div>
              )
            })}
            {memoryToolRounds.map((tool, index) => {
              const item = tool && typeof tool === 'object' ? tool as Record<string, unknown> : {}
              const calls = Array.isArray(item.items) ? item.items as Record<string, unknown>[] : []
              const firstCall = calls[0] || {}
              const args = firstCall.arguments && typeof firstCall.arguments === 'object'
                ? firstCall.arguments as Record<string, unknown>
                : {}
              const result = firstCall.result && typeof firstCall.result === 'object'
                ? firstCall.result as Record<string, unknown>
                : {}
              const resultItems = Array.isArray(result.items) ? result.items as Record<string, unknown>[] : []

              return (
                <div className="message-source-tool-round" key={`mcp-${index}`}>
                  <p>
                    <span>round {String(item.round || index + 1)}</span>
                    {String(firstCall.name || 'tool').replaceAll('_', ' ')}
                    {args.query ? ` · ${String(args.query)}` : ''}
                    {typeof result.count !== 'undefined' ? ` · ${String(result.returned_count ?? 0)}/${String(result.count)} results` : ''}
                  </p>
                  {resultItems.slice(0, 30).map((resultItemRaw, resultIndex) =>
                    renderSourceToolItem(resultItemRaw, resultIndex, `mcp-${index}`)
                  )}
                </div>
              )
            })}
          </section>
        )}

        {injectedFiles.length > 0 && (
          <section>
            <strong>Injected files</strong>
            {injectedFiles.slice(0, 6).map((item, index) => {
              const href = getHref(item.url || item.download_url)
              const title = String(item.title || item.filename || item.id || `File ${index + 1}`)
              return (
                <p className="message-source-line" key={`file-${String(item.id || index)}-${index}`}>
                  <span>{String(index + 1)}</span>
                  {href ? <a href={href} target="_blank" rel="noopener noreferrer">{title}</a> : title}
                  {item.content || item.summary ? ` · ${truncateSourceText(item.content || item.summary)}` : ''}
                </p>
              )
            })}
          </section>
        )}

        {injectedImages.length > 0 && (
          <section>
            <strong>Injected images</strong>
            {injectedImages.slice(0, 6).map((item, index) => {
              const href = getHref(item.url || item.download_url)
              const title = String(item.title || item.filename || item.id || `Image ${index + 1}`)
              return (
                <p className="message-source-line" key={`image-${String(item.id || index)}-${index}`}>
                  <span>{String(item.source || item.file_type || 'image')}</span>
                  {href ? <a href={href} target="_blank" rel="noopener noreferrer">{title}</a> : title}
                  {item.content || item.summary ? ` · ${truncateSourceText(item.content || item.summary)}` : ''}
                </p>
              )
            })}
          </section>
        )}
    </div>
  )
}


function SectionTitle({ children }: { children: React.ReactNode }) {
  return <div className="section-title">{children}</div>
}

function ThreadItem({
  title,
  meta,
  active = false,
  menuOpen = false,
  onClick,
  onMenuToggle,
  onRename,
  pinned = false,
  onTogglePin,
  projects = [],
  onMoveToProject,
  onArchive,
  archiveLabel = 'Archive',
  onDelete,
  renaming = false,
  renameDraft = '',
  onRenameDraftChange,
  onRenameFinish,
  onRenameCancel,
}: {
  title: string
  meta: string
  active?: boolean
  menuOpen?: boolean
  onClick?: () => void
  onMenuToggle?: () => void
  onRename?: () => void
  pinned?: boolean
  onTogglePin?: () => void
  projects?: Project[]
  onMoveToProject?: (projectId: ProjectId | null) => void
  onArchive?: () => void
  archiveLabel?: string
  onDelete?: () => void
  renaming?: boolean
  renameDraft?: string
  onRenameDraftChange?: (value: string) => void
  onRenameFinish?: () => void
  onRenameCancel?: () => void
}) {
  const menuButtonRef = useRef<HTMLButtonElement | null>(null)
  const moveMenuButtonRef = useRef<HTMLButtonElement | null>(null)
  const moveSubmenuPanelRef = useRef<HTMLDivElement | null>(null)
  const [menuPosition, setMenuPosition] = useState({ top: -9999, left: -9999 })
  const [moveMenuOpen, setMoveMenuOpen] = useState(false)
  const [moveSubmenuOpensUp, setMoveSubmenuOpensUp] = useState(false)

  useEffect(() => {
    if (!menuOpen || !menuButtonRef.current) return

    const updateMenuPosition = () => {
      if (!menuButtonRef.current) return

      const rect = menuButtonRef.current.getBoundingClientRect()
      const isMobileMenu = window.matchMedia('(max-width: 840px) and (pointer: coarse)').matches
      const edgePadding = 8
      const menuWidth = 150
      const menuHeight = 174
      const submenuGap = isMobileMenu ? 4 : 6
      const reservedSubmenuWidth = isMobileMenu ? 112 : 0
      const preferredLeft = rect.right + submenuGap
      const fallbackLeft = rect.left - menuWidth - submenuGap
      const maxLeft = Math.max(edgePadding, window.innerWidth - menuWidth - reservedSubmenuWidth - submenuGap - edgePadding)
      const canOpenRight = preferredLeft + menuWidth + reservedSubmenuWidth + submenuGap <= window.innerWidth - edgePadding
      const nextLeft = canOpenRight ? preferredLeft : Math.min(maxLeft, Math.max(edgePadding, fallbackLeft))
      const maxTop = Math.max(edgePadding, window.innerHeight - menuHeight - edgePadding)
      const nextTop = Math.min(Math.max(edgePadding, rect.top), maxTop)

      setMenuPosition({ top: nextTop, left: nextLeft })
    }

    updateMenuPosition()
    window.addEventListener('resize', updateMenuPosition)
    window.addEventListener('scroll', updateMenuPosition, true)

    return () => {
      window.removeEventListener('resize', updateMenuPosition)
      window.removeEventListener('scroll', updateMenuPosition, true)
    }
  }, [menuOpen])

  useEffect(() => {
    if (!menuOpen) {
      setMoveMenuOpen(false)
      setMoveSubmenuOpensUp(false)
    }
  }, [menuOpen])

  useLayoutEffect(() => {
    if (!menuOpen || !moveMenuOpen) {
      setMoveSubmenuOpensUp(false)
      return
    }

    const updateMoveSubmenuDirection = () => {
      if (!moveMenuButtonRef.current || !moveSubmenuPanelRef.current) return

      const buttonRect = moveMenuButtonRef.current.getBoundingClientRect()
      const panelRect = moveSubmenuPanelRef.current.getBoundingClientRect()
      const edgePadding = 8
      const panelHeight = panelRect.height || Math.min(260, 14 + (projects.length + 1) * 34)
      const spaceBelow = window.innerHeight - buttonRect.top - edgePadding

      setMoveSubmenuOpensUp(spaceBelow < panelHeight)
    }

    updateMoveSubmenuDirection()
    window.addEventListener('resize', updateMoveSubmenuDirection)
    window.addEventListener('scroll', updateMoveSubmenuDirection, true)

    return () => {
      window.removeEventListener('resize', updateMoveSubmenuDirection)
      window.removeEventListener('scroll', updateMoveSubmenuDirection, true)
    }
  }, [menuOpen, moveMenuOpen, projects.length])

  return (
    <div className={`thread-row ${active ? 'active' : ''}`}>
      {renaming ? (
        <div className="thread-item thread-rename">
          <input
            autoFocus
            value={renameDraft}
            onChange={(event) => onRenameDraftChange?.(event.target.value)}
            onBlur={onRenameFinish}
            onKeyDown={(event) => {
              if (event.key === 'Enter') onRenameFinish?.()
              if (event.key === 'Escape') onRenameCancel?.()
            }}
          />
        </div>
      ) : (
        <button className="thread-item" type="button" onClick={onClick}>
          <span className="thread-title">
            {pinned && <Pin size={12} className="thread-pin-icon" aria-hidden="true" />}
            <span>{title}</span>
          </span>
          <span className="thread-meta">{meta}</span>
        </button>
      )}
      <button
        ref={menuButtonRef}
        className={`thread-menu-button ${menuOpen ? 'menu-open' : ''}`}
        type="button"
        aria-label={`Open menu for ${title}`}
        onPointerDown={(event) => event.stopPropagation()}
        onClick={(event) => {
          event.stopPropagation()
          onMenuToggle?.()
        }}
      >
        <MoreHorizontal size={14} />
      </button>
      {menuOpen && createPortal(
        <div
          className="thread-menu thread-menu-portal"
          style={{ "--thread-menu-top": `${menuPosition.top}px`, "--thread-menu-left": `${menuPosition.left}px` } as React.CSSProperties}
          onPointerDown={(event) => event.stopPropagation()}
          onClick={(event) => event.stopPropagation()}
        >
          <button type="button" onClick={onRename}>Rename</button>
          <button type="button" onClick={onTogglePin}>{pinned ? 'Unpin' : 'Pin'}</button>
          <div className="thread-submenu">
            <button
              ref={moveMenuButtonRef}
              className={moveMenuOpen ? 'menu-open' : ''}
              type="button"
              onClick={(event) => {
                event.stopPropagation()
                event.currentTarget.blur()
                setMoveMenuOpen((value) => !value)
              }}
            >
              Move to project
            </button>
            <div
              ref={moveSubmenuPanelRef}
              className={`thread-submenu-panel ${moveMenuOpen ? 'open' : ''} ${moveSubmenuOpensUp ? 'open-up' : ''}`}
            >
              <button
                type="button"
                onClick={(event) => {
                  event.stopPropagation()
                  onMoveToProject?.(null)
                }}
              >
                Daily
              </button>
              {projects.map((project) => (
                <button
                  key={project.id}
                  type="button"
                  onClick={(event) => {
                    event.stopPropagation()
                    onMoveToProject?.(project.id)
                  }}
                >
                  {project.name}
                </button>
              ))}
            </div>
          </div>
          <button type="button" onClick={onArchive}>{archiveLabel}</button>
          <button type="button" className="danger" onClick={onDelete}>Delete</button>
        </div>,
        document.body,
      )}
    </div>
  )
}

function ProjectPanel({
  project,
  onClose,
  onSaved,
  onDeleted,
}: {
  project: { id: string; name: string; description?: string; system_prompt?: string | null; meta?: Record<string, unknown> | null }
  onClose: () => void
  onSaved?: (project: ProjectRecord) => void
  onDeleted?: (projectId: string) => void
}) {
  const [projectTab, setProjectTab] = useState<'edit' | 'memory'>('edit')
  const [projectMemoryCreateOpen, setProjectMemoryCreateOpen] = useState(false)
  const [projectMemories, setProjectMemories] = useState<Array<{ id: string; content: string; locked?: boolean }>>([])
  const [projectMemoriesLoading, setProjectMemoriesLoading] = useState(false)
  const [projectMemoryDraft, setProjectMemoryDraft] = useState('')
  const [editingProjectMemoryId, setEditingProjectMemoryId] = useState<string | null>(null)
  const [editingProjectMemoryText, setEditingProjectMemoryText] = useState('')
  const [expandedProjectMemoryIds, setExpandedProjectMemoryIds] = useState<string[]>([])
  const [projectName, setProjectName] = useState(project.name === 'New project' ? '' : project.name)
  const [projectPrompt, setProjectPrompt] = useState(project.system_prompt || '')
  const [projectPinned, setProjectPinned] = useState(Boolean(project.meta && (project.meta as Record<string, unknown>).pinned))
  const [projectCompressionEnabled, setProjectCompressionEnabled] = useState(String((project.meta as Record<string, unknown> | undefined)?.compression_enabled) === 'true')
  const [projectCompressionThreshold, setProjectCompressionThreshold] = useState(String((project.meta as Record<string, unknown> | undefined)?.compression_threshold ?? ''))
  const [globalCompressionThreshold, setGlobalCompressionThreshold] = useState('128')
  const [projectSaving, setProjectSaving] = useState(false)
  const [projectNotice, setProjectNotice] = useState<string | null>(null)
  const [projectFiles, setProjectFiles] = useState<ProjectFileRecord[]>([])
  const [projectFilesLoading, setProjectFilesLoading] = useState(false)
  const [projectFileUploading, setProjectFileUploading] = useState(false)
  const projectFileInputRef = useRef<HTMLInputElement | null>(null)
  const isNewProject = project.id === 'new-project'

  useEffect(() => {
    getAppSettings().then((s) => { if (s && s.compression_threshold) setGlobalCompressionThreshold(s.compression_threshold) }).catch(() => {})
  }, [])

  useEffect(() => {
    if (isNewProject) return

    let cancelled = false
    setProjectFilesLoading(true)

    getProjectFiles(project.id)
      .then((files) => {
        if (!cancelled) setProjectFiles(files)
      })
      .catch((error) => console.error(error))
      .finally(() => {
        if (!cancelled) setProjectFilesLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [project.id, isNewProject])

  useEffect(() => {
    if (isNewProject) {
      setProjectMemories([])
      return
    }

    let cancelled = false
    setProjectMemoriesLoading(true)

    getMemories(project.id, 'project')
      .then((items) => {
        if (!cancelled) {
          setProjectMemories(items.map((item) => ({
            id: item.id,
            content: item.content,
            locked: Boolean(item.locked),
          })))
        }
      })
      .catch((error) => console.error(error))
      .finally(() => {
        if (!cancelled) setProjectMemoriesLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [project.id, isNewProject])

  const createProjectMemory = async () => {
    const content = projectMemoryDraft.trim()
    if (!content || isNewProject) return

    try {
      const created = await createMemoryRecord({ content, project_id: project.id })
      setProjectMemories((items) => [{ id: created.id, content: created.content, locked: Boolean(created.locked) }, ...items])
      setProjectMemoryDraft('')
      setProjectMemoryCreateOpen(false)
    } catch (error) {
      console.error(error)
    }
  }

  const toggleProjectMemoryLock = async (memoryId: string) => {
    const target = projectMemories.find((memory) => memory.id === memoryId)
    if (!target) return
    const nextLocked = !target.locked

    setProjectMemories((items) =>
      items.map((memory) => memory.id === memoryId ? { ...memory, locked: nextLocked } : memory),
    )

    try {
      await updateMemoryRecord(memoryId, { locked: nextLocked })
    } catch (error) {
      console.error(error)
      setProjectMemories((items) =>
        items.map((memory) => memory.id === memoryId ? { ...memory, locked: target.locked } : memory),
      )
      setProjectNotice(error instanceof Error ? error.message : 'Lock update failed')
    }
  }

  const startProjectMemoryEdit = (memoryId: string, content: string) => {
    setEditingProjectMemoryId(memoryId)
    setEditingProjectMemoryText(content)
  }

  const toggleProjectMemoryExpanded = (memoryId: string) => {
    setExpandedProjectMemoryIds((ids) =>
      ids.includes(memoryId) ? ids.filter((id) => id !== memoryId) : [...ids, memoryId],
    )
  }

  const saveProjectMemoryEdit = async () => {
    if (!editingProjectMemoryId) return
    const memoryId = editingProjectMemoryId
    const content = editingProjectMemoryText.trim()
    if (!content) return

    setEditingProjectMemoryId(null)
    setEditingProjectMemoryText('')
    setProjectMemories((items) =>
      items.map((memory) => memory.id === memoryId ? { ...memory, content } : memory),
    )

    try {
      await updateMemoryRecord(memoryId, { content })
    } catch (error) {
      console.error(error)
    }
  }

  const removeProjectMemory = async (memoryId: string) => {
    const target = projectMemories.find((memory) => memory.id === memoryId)
    if (target?.locked) return

    setProjectMemories((items) => items.filter((memory) => memory.id !== memoryId))

    try {
      await deleteMemoryRecord(memoryId)
    } catch (error) {
      console.error(error)
      if (target) setProjectMemories((items) => [target, ...items])
    }
  }

  const [projectConsolidateOpen, setProjectConsolidateOpen] = useState(false)
  const [projectConsolidateDeleteSources, setProjectConsolidateDeleteSources] = useState(false)

  const consolidateProjectMemories = async () => {
    if (isNewProject) return

    try {
      await consolidateMemoryRecords(project.id, projectConsolidateDeleteSources)
      const refreshed = await getMemories(project.id, 'project')
      setProjectMemories(refreshed.map((item) => ({
        id: item.id,
        content: item.content,
        locked: Boolean(item.locked),
      })))
      setProjectConsolidateOpen(false)
    } catch (error) {
      console.error(error)
    }
  }

  const chooseProjectFile = () => {
    projectFileInputRef.current?.click()
  }

  const handleProjectFileChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file || isNewProject) return

    setProjectFileUploading(true)
    try {
      const result = await uploadProjectFile(project.id, file)
      setProjectFiles((items) => [result.file, ...items])
    } catch (error) {
      console.error(error)
    } finally {
      setProjectFileUploading(false)
    }
  }

  const removeProjectFile = async (fileId: string) => {
    setProjectFiles((items) => items.filter((file) => file.id !== fileId))

    try {
      await deleteProjectFileRecord(fileId)
    } catch (error) {
      console.error(error)
    }
  }

  const saveProject = async () => {
    const name = projectName.trim()
    if (!name) return

    setProjectSaving(true)
    try {
      const effectiveThreshold = projectCompressionThreshold.trim() || globalCompressionThreshold || '128'
      const nextMeta = { ...(project.meta || {}), pinned: projectPinned, compression_enabled: projectCompressionEnabled, compression_threshold: effectiveThreshold }
      if (!projectCompressionThreshold.trim()) setProjectCompressionThreshold(effectiveThreshold)

      const savedProject = isNewProject
        ? await createProject({
            name,
            description: '',
            system_prompt: projectPrompt,
            meta: nextMeta,
          })
        : await updateProject(project.id, {
            name,
            system_prompt: projectPrompt,
            meta: nextMeta,
          })

      onSaved?.(savedProject)
      setProjectNotice('Project changes saved')
      window.setTimeout(() => setProjectNotice(null), 1600)
    } catch (error) {
      console.error(error)
      setProjectNotice(error instanceof Error ? error.message : 'Save failed')
      window.setTimeout(() => setProjectNotice(null), 2200)
    } finally {
      setProjectSaving(false)
    }
  }

  const deleteProject = async () => {
    if (isNewProject) {
      onDeleted?.(project.id)
      return
    }

    setProjectSaving(true)
    try {
      await deleteProjectRecord(project.id)
      onDeleted?.(project.id)
    } catch (error) {
      console.error(error)
    } finally {
      setProjectSaving(false)
    }
  }

  return (
    <ModalFrame onClose={onClose}>
      <div className="project-settings">
        <header className="project-settings-head">
          <div className="project-settings-title">
            <div className="project-subtabs" aria-label="Project settings tabs">
              <button
                className={projectTab === 'edit' ? 'active' : ''}
                type="button"
                onClick={() => setProjectTab('edit')}
              >
                Edit project
              </button>
              <button
                className={projectTab === 'memory' ? 'active' : ''}
                type="button"
                onClick={() => setProjectTab('memory')}
              >
                Project memory
              </button>
            </div>
          </div>

          <button className="project-back-inline" type="button" onClick={onClose}>
            <X size={15} />
            <span>Back</span>
          </button>
        </header>

        {projectTab === 'edit' ? (
          <section className="project-settings-body">
            <div className="project-edit-grid">
              <div className="project-edit-side">
              <label className="project-field">
                <span>Project name</span>
                <input className="settings-input" value={projectName} onChange={(event) => setProjectName(event.target.value)} placeholder="Project name" />
              </label>
              <div className="project-field">
                <span>Project pin</span>
                <button
                  className={projectPinned ? 'project-pin-toggle active' : 'project-pin-toggle'}
                  type="button"
                  onClick={() => setProjectPinned((value) => !value)}
                >
                  <Pin size={14} />
                  <span>
                    <strong>Pin project</strong>
                    <em>Show above regular projects.</em>
                  </span>
                </button>
              </div>
              <div className="project-field project-compression-field">
                <span>Context compression</span>
                <div className="project-compression-controls">
                  <input
                    className="settings-input"
                    type="number"
                    min="1"
                    value={projectCompressionThreshold}
                    onChange={(event) => setProjectCompressionThreshold(event.target.value)}
                    placeholder="Inherit global"
                  />
                  <button
                    className={projectCompressionEnabled ? 'settings-switch active' : 'settings-switch'}
                    type="button"
                    onClick={() => setProjectCompressionEnabled((value) => !value)}
                  >
                    <span />
                  </button>
                </div>
              </div>
              </div>

              <label className="project-field project-prompt-field">
                <span>Project system prompt</span>
                <textarea
                  className="settings-input project-prompt-input"
                  value={projectPrompt}
                  onChange={(event) => setProjectPrompt(event.target.value)}
                  placeholder="Customize Sora's behavior for conversations inside this project."
                />
              </label>

              <p className="project-edit-note">Project details stay separate from Daily and only affect chats inside this project.</p>
            </div>

            {!isNewProject && (
            <section className="project-file-section">
              <div className="project-file-head">
                <span>Project files</span>
              </div>

              <input
                ref={projectFileInputRef}
                type="file"
                style={{ display: 'none' }}
                onChange={handleProjectFileChange}
              />

              {projectFiles.length === 0 ? (
                <button className="project-file-row" type="button" onClick={chooseProjectFile} disabled={isNewProject || projectFileUploading}>
                  <FileUp size={17} />
                  <div>
                    <strong>{projectFilesLoading ? 'Loading files...' : projectFileUploading ? 'Uploading...' : 'Upload a project file'}</strong>
                    <span>{isNewProject ? 'Save this project before uploading files.' : 'PDF, DOCX, Markdown, text, code, JSON, and CSV are supported.'}</span>
                  </div>
                  <span className="project-file-row-hint">Upload</span>
                </button>
              ) : (
                projectFiles.map((file) => (
                  <button className="project-file-row" type="button" key={file.id} onClick={chooseProjectFile}>
                    <FileUp size={17} />
                    <div>
                      <strong>{file.filename}</strong>
                      <span>{file.content_length ? `${file.content_length.toLocaleString()} chars` : file.file_type || 'Project file'} · searchable</span>
                    </div>
                    <span
                      className="project-file-row-hint danger"
                      onClick={(event) => {
                        event.stopPropagation()
                        removeProjectFile(file.id)
                      }}
                    >
                      Delete
                    </span>
                  </button>
                ))
              )}

              <button className="project-file-more" type="button" onClick={chooseProjectFile} disabled={isNewProject || projectFileUploading}>
                {projectFileUploading ? 'Uploading...' : '+ Continue adding'}
              </button>
            </section>
            )}
          </section>
        ) : (
          <section className="project-settings-body project-memory-preview">
            <section className="settings-section-card memory-create-card">
              <button className="memory-create-toggle" type="button" onClick={() => setProjectMemoryCreateOpen((value) => !value)}>
                <span>{projectMemoryCreateOpen ? '▾' : '▸'}</span>
                <strong><span className="settings-emoji">🧠</span>Create memory</strong>
                <span className="memory-create-actions">
                  <em>Create</em>
                  <button
                    className={projectConsolidateOpen ? 'memory-consolidate-inline active' : 'memory-consolidate-inline'}
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation()
                      setProjectConsolidateOpen((value) => !value)
                    }}
                  >
                    Consolidate
                  </button>
                </span>
              </button>

              {projectConsolidateOpen && (
                <div className="project-consolidate-body">
                  <label>
                    <input
                      type="checkbox"
                      checked={projectConsolidateDeleteSources}
                      onChange={(event) => setProjectConsolidateDeleteSources(event.target.checked)}
                    />
                    <span>Delete source memories</span>
                  </label>
                  <div>
                    <button type="button" onClick={() => setProjectConsolidateOpen(false)}>
                      Cancel
                    </button>
                    <button type="button" className="primary" onClick={consolidateProjectMemories}>
                      Consolidate
                    </button>
                  </div>
                </div>
              )}

              {projectMemoryCreateOpen && (
                <div className="memory-create-body">
                  <div className="settings-field-grid">
                    <label>
                      <span>New memory</span>
                      <textarea
                        className="settings-input settings-textarea"
                        placeholder="Write something Sora should remember for this project..."
                        value={projectMemoryDraft}
                        onChange={(event) => setProjectMemoryDraft(event.target.value)}
                      />
                    </label>
                  </div>
                  <div className="settings-button-row">
                    <button className="primary-button" type="button" onClick={createProjectMemory} disabled={isNewProject || !projectMemoryDraft.trim()}>
                      Create memory
                    </button>
                  </div>
                </div>
              )}
            </section>

            <div className="project-memory-scroll">
              {projectMemoriesLoading ? (
                <article className="project-memory-item">
                  <p className="project-memory-text">Loading project memories...</p>
                </article>
              ) : projectMemories.length === 0 ? (
                <article className="project-memory-item">
                  <p className="project-memory-text">{isNewProject ? 'Save this project before creating memories.' : 'No project memories yet.'}</p>
                </article>
              ) : (
                projectMemories.map((memory) => {
                  const expandedProjectMemory = expandedProjectMemoryIds.includes(memory.id)

                  return (
                    <article className={memory.locked ? 'project-memory-item locked' : 'project-memory-item'} key={memory.id}>
                      {editingProjectMemoryId === memory.id ? (
                        <div className="project-memory-edit-form">
                          <textarea
                            className="settings-input settings-textarea"
                            value={editingProjectMemoryText}
                            onChange={(event) => setEditingProjectMemoryText(event.target.value)}
                          />
                          <div className="settings-button-row">
                            <button className="primary-button" type="button" onClick={saveProjectMemoryEdit}>Save</button>
                            <button className="settings-pill-button" type="button" onClick={() => setEditingProjectMemoryId(null)}>Cancel</button>
                          </div>
                        </div>
                      ) : (
                        <p className={expandedProjectMemory ? 'project-memory-text expanded' : 'project-memory-text'}>{memory.content}</p>
                      )}
                      <div className="project-memory-footer">
                        <button className="project-memory-expand-button" type="button" onClick={() => toggleProjectMemoryExpanded(memory.id)}>
                          {expandedProjectMemory ? '▴' : '▾'}
                        </button>
                        <div className="project-memory-actions">
                          <button type="button" onClick={() => toggleProjectMemoryLock(memory.id)} aria-label={memory.locked ? 'Unlock memory' : 'Lock memory'}>
                            {memory.locked ? <Lock size={13} /> : <Unlock size={13} />}
                          </button>
                          <button type="button" onClick={() => startProjectMemoryEdit(memory.id, memory.content)} aria-label="Edit memory"><SquarePen size={14} /></button>
                          <button className="danger" type="button" onClick={() => removeProjectMemory(memory.id)} aria-label="Delete memory" disabled={memory.locked}><Trash2 size={13} /></button>
                        </div>
                      </div>
                    </article>
                  )
                })
              )}
            </div>
          </section>
        )}

        <footer className="project-settings-footer">
          <div className="project-footer-notice-slot">
            {projectNotice && <span className="settings-toast project-settings-toast">{projectNotice}</span>}
          </div>
          <div className="project-footer-actions">
            <button className="project-delete-button" type="button" onClick={deleteProject}>
              {projectSaving ? 'Working...' : 'Delete'}
            </button>
            <button className="primary-button" type="button" onClick={saveProject}>
              {projectSaving ? 'Saving...' : 'Save'}
            </button>
          </div>
        </footer>
      </div>
    </ModalFrame>
  )
}


function ModelGroup({
  title,
  models,
  onAdd,
  onSelect,
  onReorder,
}: {
  title: string
  models: ModelOption[]
  onAdd?: () => void
  onSelect: (model: ModelOption) => void
  onReorder?: (fromIndex: number, toIndex: number) => void
}) {
  const listRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<{
    index: number
    startY: number
    pointerId: number
    pointerType: string
    moved: boolean
    activated: boolean
    overIndex: number
    timer: ReturnType<typeof setTimeout> | null
  } | null>(null)
  const [dragVisual, setDragVisual] = useState<{ dragIdx: number; overIdx: number } | null>(null)

  useEffect(() => {
    const el = listRef.current
    if (!el || !onReorder) return
    const onTouchMove = (e: TouchEvent) => {
      if (dragRef.current?.activated) e.preventDefault()
    }
    el.addEventListener('touchmove', onTouchMove, { passive: false })
    return () => el.removeEventListener('touchmove', onTouchMove)
  })

  const calcOverIndex = (clientY: number) => {
    if (!listRef.current) return 0
    const cards = Array.from(listRef.current.querySelectorAll('.settings-model-card'))
    for (let i = 0; i < cards.length; i++) {
      const rect = cards[i].getBoundingClientRect()
      if (clientY < rect.top + rect.height / 2) return i
    }
    return cards.length - 1
  }

  const activateDrag = (ds: NonNullable<typeof dragRef.current>) => {
    ds.activated = true
    setDragVisual({ dragIdx: ds.index, overIdx: ds.index })
  }

  const endDrag = () => {
    const ds = dragRef.current
    if (ds?.timer) clearTimeout(ds.timer)
    dragRef.current = null
    setDragVisual(null)
  }

  const handlePointerDown = (e: React.PointerEvent, index: number) => {
    if (!onReorder || models.length < 2) return
    if (e.pointerType === 'mouse' && e.button !== 0) return

    const ds = {
      index,
      startY: e.clientY,
      pointerId: e.pointerId,
      pointerType: e.pointerType,
      moved: false,
      activated: false,
      overIndex: index,
      timer: null as ReturnType<typeof setTimeout> | null,
    }

    if (e.pointerType === 'touch') {
      ds.timer = setTimeout(() => {
        ds.timer = null
        activateDrag(ds)
        try { (e.target as HTMLElement).closest('.settings-model-card')?.setPointerCapture(ds.pointerId) } catch {}
      }, 200)
    }

    dragRef.current = ds
  }

  const handlePointerMove = (e: React.PointerEvent) => {
    const ds = dragRef.current
    if (!ds || ds.pointerId !== e.pointerId) return

    const dy = Math.abs(e.clientY - ds.startY)

    if (!ds.activated) {
      if (ds.pointerType === 'touch') {
        if (dy > 10 && ds.timer) { clearTimeout(ds.timer); ds.timer = null; dragRef.current = null; return }
        if (!ds.timer) return
      } else {
        if (dy < 8) return
        ds.activated = true
        setDragVisual({ dragIdx: ds.index, overIdx: ds.index })
        try { (e.target as HTMLElement).closest('.settings-model-card')?.setPointerCapture(ds.pointerId) } catch {}
      }
    }

    if (!ds.activated) return

    e.preventDefault()
    const over = calcOverIndex(e.clientY)
    if (over !== ds.overIndex) {
      ds.overIndex = over
      setDragVisual({ dragIdx: ds.index, overIdx: over })
    }
  }

  const handlePointerUp = (e: React.PointerEvent) => {
    const ds = dragRef.current
    if (!ds || ds.pointerId !== e.pointerId) return

    if (ds.activated && ds.index !== ds.overIndex && onReorder) {
      onReorder(ds.index, ds.overIndex)
    }

    if (!ds.activated) {
      onSelect(models[ds.index])
    }

    endDrag()
  }

  const handlePointerCancel = (e: React.PointerEvent) => {
    const ds = dragRef.current
    if (ds && ds.pointerId === e.pointerId) endDrag()
  }

  return (
    <section className="settings-model-group">
      <div className="settings-model-group-head">
        <h3>{title}</h3>
        {onAdd && (
          <button type="button" onClick={onAdd} aria-label={`Add ${title}`}>
            <Plus size={14} />
          </button>
        )}
      </div>
      <div className="settings-model-list" ref={onReorder ? listRef : undefined}>
        {models.map((model, i) => {
          const dv = dragVisual
          const isDragging = dv?.dragIdx === i
          const showLineBefore = dv && dv.dragIdx !== dv.overIdx && dv.overIdx === i && dv.overIdx < dv.dragIdx
          const showLineAfter = dv && dv.dragIdx !== dv.overIdx && dv.overIdx === i && dv.overIdx > dv.dragIdx
          return (
            <button
              className={`settings-model-card${isDragging ? ' model-dragging' : ''}${showLineBefore ? ' model-drop-before' : ''}${showLineAfter ? ' model-drop-after' : ''}`}
              type="button"
              key={model.id}
              onClick={onReorder ? undefined : () => onSelect(model)}
              onPointerDown={onReorder ? (e) => handlePointerDown(e, i) : undefined}
              onPointerMove={onReorder ? handlePointerMove : undefined}
              onPointerUp={onReorder ? handlePointerUp : undefined}
              onPointerCancel={onReorder ? handlePointerCancel : undefined}
              style={onReorder ? { WebkitUserSelect: 'none', userSelect: 'none' } : undefined}
            >
              <div>
                <strong>{model.name}</strong>
                <span>{model.description}</span>
              </div>
              <ChevronRight size={14} />
            </button>
          )
        })}
      </div>
    </section>
  )
}

function SettingsModal({ initialTab = 'profile', onClose, onApiConfigChange, customBgDesktop, setCustomBgDesktop, customBgMobile, setCustomBgMobile, onThemeChange, onIntegrationSettingsChange }: { initialTab?: 'profile' | 'models' | 'integrations' | 'memory' | 'appearance' | 'data'; onClose: () => void; onApiConfigChange?: (config: ApiConfig) => void; customBgDesktop?: string | null; setCustomBgDesktop?: (v: string | null) => void; customBgMobile?: string | null; setCustomBgMobile?: (v: string | null) => void; onThemeChange?: (name: string) => void; onIntegrationSettingsChange?: (availability: { webSearch: boolean; createFile: boolean }) => void }) {
  const [tab, setTab] = useState<'profile' | 'models' | 'integrations' | 'memory' | 'appearance' | 'data'>(initialTab)
  const [editingModel, setEditingModel] = useState<ModelOption | null>(null)
  const [modelDraft, setModelDraft] = useState({
    provider: '',
    name: '',
    baseUrl: '',
    modelId: '',
    titleModelId: '',
    memoryModelId: '',
    apiKey: '',
    temperature: '',
    maxTokens: '',
    contextWindow: '',
    enableThinking: false,
  })
  const [modelSaving, setModelSaving] = useState(false)
  const [thinkingRules, setThinkingRules] = useState<ThinkingRule[]>([])
  const [thinkingRulesLoaded, setThinkingRulesLoaded] = useState(false)
  const [editingRuleIndex, setEditingRuleIndex] = useState<number | null>(null)
  const [ruleDraft, setRuleDraft] = useState<ThinkingRule>({ name: '' })
  const [ruleSaving, setRuleSaving] = useState(false)
  const [baseUrlKwText, setBaseUrlKwText] = useState('')
  const [baseUrlAnyKwText, setBaseUrlAnyKwText] = useState('')
  const [modelKwText, setModelKwText] = useState('')
  const [modelAnyKwText, setModelAnyKwText] = useState('')
  const [enablePayloadText, setEnablePayloadText] = useState('{}')
  const [disablePayloadText, setDisablePayloadText] = useState('{}')


  useEffect(() => {
    setTab(initialTab)
    setEditingModel(null)
  }, [initialTab])

  useEffect(() => {
    if (tab === 'models' && !thinkingRulesLoaded) {
      getThinkingRules().then(({ rules }) => {
        setThinkingRules(rules)
        setThinkingRulesLoaded(true)
      }).catch(console.error)
    }
  }, [tab, thinkingRulesLoaded])

  const [integrationPanel, setIntegrationPanel] = useState<string | null>(null)
  const [appearanceTheme, setAppearanceTheme] = useState('Serif light')
  const [savedNotice, setSavedNotice] = useState<string | null>(null)
  const [integrationSaving, setIntegrationSaving] = useState<string | null>(null)
  const [integrationDraft, setIntegrationDraft] = useState({
    compressionEnabled: false,
    compressionThreshold: '128',
    webSearchEnabled: true,
    webSearchLimit: '10',
    visionEnabled: true,
    multimodalEnabled: false,
    fileToolsEnabled: true,
    passiveDailyMemory: false,
    passiveProjectMemory: false,
    passiveMemoryEvery: '3',
    passiveDailyMemoryInjection: false,
    passiveProjectMemoryInjection: false,
    passiveMemoryInjectLimit: '4',
    tavilyApiKey: '',
    calendarEnabled: true,
    dailyDiary: true,
    weeklyConsolidation: true,
    monthlyConsolidation: true,
    yearlyConsolidation: true,
    proactiveEnabled: true,
    proactiveInterval: '90',
  })

  const [profileDraft, setProfileDraft] = useState({
    assistantName: '',
    userName: '',
    responseStyle: '',
    background: '',
    enabled: true,
  })
  const [dataSummary, setDataSummary] = useState<DataSummary | null>(null)
  const [dataSummaryLoading, setDataSummaryLoading] = useState(false)
  const [dataSummaryError, setDataSummaryError] = useState<string | null>(null)
  const [apiConfig, setApiConfig] = useState<ApiConfig | null>(null)
  const [apiConfigLoading, setApiConfigLoading] = useState(false)
  const [, setApiConfigError] = useState<string | null>(null)
  const [settingsInitialLoading, setSettingsInitialLoading] = useState(true)

  const showSavedNotice = (message = 'Changes saved locally') => {
    setSavedNotice(message)
    window.setTimeout(() => setSavedNotice(null), 1600)
  }



  useEffect(() => {
    let cancelled = false

    Promise.all([getAppSettings(), getApiConfig()])
      .then(([settings, apiConf]) => {
        if (cancelled) return

        setApiConfig(apiConf)
        setIntegrationDraft((draft) => ({
          ...draft,
          compressionEnabled: settings.compression_enabled === 'true',
          compressionThreshold: settings.compression_threshold || '128',
          webSearchEnabled: settings.web_search_enabled !== 'false',
          webSearchLimit: settings.web_search_result_limit || '10',
          visionEnabled: settings.vision_enabled !== 'false',
          multimodalEnabled: settings.multimodal_enabled === 'true',
          fileToolsEnabled: settings.file_tools_enabled !== 'false',
          passiveDailyMemory: settings.passive_daily_memory_extraction_enabled === 'true',
          passiveProjectMemory: settings.passive_project_memory_extraction_enabled === 'true',
          passiveMemoryEvery: settings.passive_memory_extract_every || '3',
          passiveDailyMemoryInjection: settings.passive_daily_memory_injection_enabled === 'true',
          passiveProjectMemoryInjection: settings.passive_project_memory_injection_enabled === 'true',
          passiveMemoryInjectLimit: settings.passive_memory_inject_limit || '4',
          tavilyApiKey: apiConf?.tavily_api_key || '',
          calendarEnabled: settings.calendar_enabled !== 'false',
          dailyDiary: settings.diary_daily_auto_enabled !== 'false',
          weeklyConsolidation: settings.diary_weekly_auto_consolidate !== 'false',
          monthlyConsolidation: settings.diary_monthly_auto_consolidate !== 'false',
          yearlyConsolidation: settings.diary_yearly_auto_consolidate !== 'false',
          proactiveEnabled: settings.proactive_enabled !== 'false',
          proactiveInterval: settings.proactive_idle_minutes || '90',
        }))

        setProfileDraft({
          assistantName: settings.profile_assistant_name || 'Sora',
          userName: settings.profile_user_name || 'Ayu',
          responseStyle: settings.profile_response_style || 'Warm, concise, emotionally aware. Prefer concrete next steps over abstract explanations.',
          background: settings.profile_background || '',
          enabled: settings.profile_enabled !== 'false',
        })
        const savedTheme = getDeviceAppearanceTheme(settings)
        setAppearanceTheme(savedTheme)
        applyAppearanceTheme(savedTheme)
        setCustomBgDesktop?.(settings.appearance_bg_image_desktop || settings.appearance_bg_image || null)
        setCustomBgMobile?.(settings.appearance_bg_image_mobile || settings.appearance_bg_image || null)
      })
      .catch(() => {
        showSavedNotice('Could not load integration settings')
      })
      .finally(() => {
        if (!cancelled) setSettingsInitialLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [])

  const saveIntegrationSettings = async (name: string) => {
    setIntegrationSaving(name)

    const updates: Array<[string, string]> = []

    if (name === 'Context compression') {
      updates.push(['compression_enabled', String(integrationDraft.compressionEnabled)])
      updates.push(['compression_threshold', integrationDraft.compressionThreshold || '128'])
    }

    if (name === 'Web search') {
      updates.push(['web_search_enabled', String(integrationDraft.webSearchEnabled)])
      updates.push(['web_search_result_limit', integrationDraft.webSearchLimit])
    }

    if (name === 'Vision') {
      updates.push(['vision_enabled', String(integrationDraft.visionEnabled)])
      updates.push(['multimodal_enabled', String(integrationDraft.multimodalEnabled)])
    }

    if (name === 'File tools') {
      updates.push(['file_tools_enabled', String(integrationDraft.fileToolsEnabled)])
    }

    if (name === 'Passive memory') {
      updates.push(['passive_daily_memory_extraction_enabled', String(integrationDraft.passiveDailyMemory)])
      updates.push(['passive_project_memory_extraction_enabled', String(integrationDraft.passiveProjectMemory)])
      updates.push(['passive_memory_extract_every', integrationDraft.passiveMemoryEvery])
    }

    if (name === 'Memory context injection') {
      updates.push(['passive_daily_memory_injection_enabled', String(integrationDraft.passiveDailyMemoryInjection)])
      updates.push(['passive_project_memory_injection_enabled', String(integrationDraft.passiveProjectMemoryInjection)])
      updates.push(['passive_memory_inject_limit', integrationDraft.passiveMemoryInjectLimit])
    }

    if (name === 'Calendar') {
      updates.push(['calendar_enabled', String(integrationDraft.calendarEnabled)])
      updates.push(['diary_daily_auto_enabled', String(integrationDraft.dailyDiary)])
      updates.push(['diary_weekly_auto_consolidate', String(integrationDraft.weeklyConsolidation)])
      updates.push(['diary_monthly_auto_consolidate', String(integrationDraft.monthlyConsolidation)])
      updates.push(['diary_yearly_auto_consolidate', String(integrationDraft.yearlyConsolidation)])
    }

    if (name === 'Moment prompts') {
      updates.push(['proactive_enabled', String(integrationDraft.proactiveEnabled)])
      updates.push(['proactive_idle_minutes', integrationDraft.proactiveInterval])
    }

    try {
      await Promise.all(updates.map(([key, value]) => updateAppSetting(key, value)))

      if (name === 'Context compression') {
        setIntegrationDraft((draft) => ({ ...draft, compressionThreshold: draft.compressionThreshold.trim() || '128' }))
      }

      if (name === 'Web search') {
        await updateApiConfig({
          tavily_api_key: integrationDraft.tavilyApiKey,
        })
        const nextConfig = await getApiConfig()
        setApiConfig(nextConfig)
      }

      onIntegrationSettingsChange?.({
        webSearch: integrationDraft.webSearchEnabled,
        createFile: integrationDraft.fileToolsEnabled,
      })

      showSavedNotice(`${name} settings saved`)
    } catch (error) {
      showSavedNotice(error instanceof Error ? error.message : 'Save failed')
    } finally {
      setIntegrationSaving(null)
    }
  }

  const getIntegrationEnabled = (name: string) => {
    if (name === 'Context compression') return integrationDraft.compressionEnabled
    if (name === 'Web search') return integrationDraft.webSearchEnabled
    if (name === 'Vision') return integrationDraft.visionEnabled
    if (name === 'File tools') return integrationDraft.fileToolsEnabled
    if (name === 'Passive memory') return integrationDraft.passiveDailyMemory || integrationDraft.passiveProjectMemory
    if (name === 'Memory context injection') return integrationDraft.passiveDailyMemoryInjection || integrationDraft.passiveProjectMemoryInjection
    if (name === 'Calendar') return integrationDraft.calendarEnabled
    return integrationDraft.proactiveEnabled
  }

  const toggleIntegrationEnabled = (name: string) => {
    setIntegrationDraft((draft) => {
      if (name === 'Context compression') return { ...draft, compressionEnabled: !draft.compressionEnabled }
      if (name === 'Web search') return { ...draft, webSearchEnabled: !draft.webSearchEnabled }
      if (name === 'Vision') return { ...draft, visionEnabled: !draft.visionEnabled }
      if (name === 'File tools') return { ...draft, fileToolsEnabled: !draft.fileToolsEnabled }
      if (name === 'Passive memory') {
        const next = !(draft.passiveDailyMemory || draft.passiveProjectMemory)
        return { ...draft, passiveDailyMemory: next, passiveProjectMemory: next }
      }
      if (name === 'Memory context injection') {
        const next = !(draft.passiveDailyMemoryInjection || draft.passiveProjectMemoryInjection)
        return { ...draft, passiveDailyMemoryInjection: next, passiveProjectMemoryInjection: next }
      }
      if (name === 'Calendar') return { ...draft, calendarEnabled: !draft.calendarEnabled }
      return { ...draft, proactiveEnabled: !draft.proactiveEnabled }
    })
  }


  useEffect(() => {
    if (tab !== 'models') return

    let cancelled = false
    setApiConfigLoading(true)
    setApiConfigError(null)

    getApiConfig()
      .then((config) => {
        if (!cancelled) setApiConfig(config)
      })
      .catch((error: Error) => {
        if (!cancelled) setApiConfigError(error.message)
      })
      .finally(() => {
        if (!cancelled) setApiConfigLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [tab])

  useEffect(() => {
    if (tab !== 'data') return

    let cancelled = false
    setDataSummaryLoading(true)
    setDataSummaryError(null)

    getDataSummary()
      .then((summary) => {
        if (!cancelled) setDataSummary(summary)
      })
      .catch((error: Error) => {
        if (!cancelled) setDataSummaryError(error.message)
      })
      .finally(() => {
        if (!cancelled) setDataSummaryLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [tab])

  const chatPresets = useMemo(() => parseChatPresets(apiConfig), [apiConfig])
  const activeChatPresetId = apiConfig?.active_chat_preset_id || chatPresets[0]?.id || ''
  const chatPresetModels: ModelOption[] = chatPresets.map((preset) => ({
    id: `chat-preset:${preset.id}`,
    name: preset.name || preset.model || 'Chat preset',
    description: `${preset.model || 'No model'} · ${preset.base_url || 'No base URL'} · ${preset.api_key ? 'API key configured' : 'No API key'} · Title: ${preset.title_model || 'same as chat'}${preset.id === activeChatPresetId ? ' · Active' : ''}`,
    preset,
  }))

  const configuredModels: ModelOption[] = [
    {
      id: 'memory-model-config',
      name: apiConfig?.memory_model || 'Memory & Moment model',
      description: `${apiConfig?.memory_base_url || 'No base URL'} · ${apiConfig?.memory_api_key ? 'API key configured' : 'No API key'}`,
    },
    {
      id: 'embedding-model-config',
      name: apiConfig?.embedding_model || 'BAAI/bge-large-zh-v1.5',
      description: `${apiConfig?.embedding_base_url || 'No base URL'} · ${apiConfig?.embedding_api_key ? 'API key configured' : 'No API key'}`,
    },
    {
      id: 'vision-model-config',
      name: apiConfig?.vision_model || 'Vision model',
      description: `${apiConfig?.vision_base_url || 'No base URL'} · ${apiConfig?.vision_api_key ? 'API key configured' : 'No API key'}`,
    },
  ]

  const dataSummaryText = dataSummary
    ? `${dataSummary.conversations} conversations · ${dataSummary.messages} messages · ${dataSummary.memories} memories · ${dataSummary.modelConfigs} model configs`
    : dataSummaryLoading
      ? 'Loading current data...'
      : dataSummaryError
        ? `Could not load current data: ${dataSummaryError}`
        : 'Current data will load when this page opens.'

  const startModelEdit = (model: ModelOption) => {
    setEditingModel(model)
    setEditingRuleIndex(null)

    if (model.preset) {
      setModelDraft({
        provider: model.preset.provider || 'custom',
        name: model.preset.name || model.preset.model || 'Chat preset',
        baseUrl: model.preset.base_url || '',
        modelId: model.preset.model || '',
        titleModelId: model.preset.title_model || model.preset.model || '',
        memoryModelId: '',
        apiKey: model.preset.api_key || '',
        temperature: typeof model.preset.temperature === 'number' ? String(model.preset.temperature) : '',
        maxTokens: model.preset.max_tokens ? String(model.preset.max_tokens) : '',
        contextWindow: model.preset.context_window ? String(model.preset.context_window) : '',
        enableThinking: Boolean(model.preset.enable_thinking),
      })
      return
    }

    const modelId =
      model.id === 'memory-model-config'
        ? apiConfig?.memory_model || ''
        : model.id === 'embedding-model-config'
          ? apiConfig?.embedding_model || ''
          : model.id === 'vision-model-config'
            ? apiConfig?.vision_model || ''
            : model.id

    const baseUrl =
      model.id === 'memory-model-config'
        ? apiConfig?.memory_base_url || ''
        : model.id === 'embedding-model-config'
          ? apiConfig?.embedding_base_url || ''
          : model.id === 'vision-model-config'
            ? apiConfig?.vision_base_url || ''
            : ''

    const apiKey =
      model.id === 'memory-model-config'
        ? apiConfig?.memory_api_key || ''
        : model.id === 'embedding-model-config'
          ? apiConfig?.embedding_api_key || ''
          : model.id === 'vision-model-config'
            ? apiConfig?.vision_api_key || ''
            : ''

    setModelDraft({
      provider: apiConfig?.chat_provider || 'custom',
      name: model.name,
      baseUrl,
      modelId,
      titleModelId: '',
      memoryModelId: '',
      apiKey,
      temperature: '',
      maxTokens: '',
      contextWindow: '',
      enableThinking: false,
    })
  }

  const createChatPreset = () => {
    setEditingModel({
      id: 'chat-preset:new',
      name: 'New chat preset',
      description: 'Create a reusable chat model preset',
      preset: {
        id: createPresetId(),
        name: 'New chat preset',
        provider: apiConfig?.chat_provider || 'custom',
        model: '',
        base_url: apiConfig?.chat_base_url || '',
        api_key: apiConfig?.chat_api_key || '',
        title_model: apiConfig?.title_model || apiConfig?.chat_model || '',
      },
    })

    setModelDraft({
      provider: apiConfig?.chat_provider || 'custom',
      name: 'New chat preset',
      baseUrl: apiConfig?.chat_base_url || '',
      modelId: '',
      titleModelId: apiConfig?.title_model || apiConfig?.chat_model || '',
      memoryModelId: '',
      apiKey: apiConfig?.chat_api_key || '',
      temperature: '',
      maxTokens: '',
      contextWindow: '',
      enableThinking: false,
    })
  }

  const reorderChatPresets = async (fromIndex: number, toIndex: number) => {
    if (fromIndex === toIndex) return
    const next = [...chatPresets]
    const [item] = next.splice(fromIndex, 1)
    next.splice(toIndex, 0, item)
    try {
      await updateApiConfig({ model_presets: JSON.stringify(next) })
      const nextConfig = await getApiConfig()
      setApiConfig(nextConfig)
      onApiConfigChange?.(nextConfig)
    } catch (e) { console.error(e) }
  }

  const thinkingRuleModels: ModelOption[] = thinkingRules.map((rule, i) => ({
    id: `thinking-rule:${i}`,
    name: rule.name,
    description: [
      ...(rule.base_url_keywords?.length ? [rule.base_url_keywords.join(' + ')] : []),
      ...(rule.base_url_any_keywords?.length ? [rule.base_url_any_keywords.join(' | ')] : []),
      ...(rule.model_keywords?.length ? [rule.model_keywords.join(' + ')] : []),
      ...(rule.model_any_keywords?.length ? [rule.model_any_keywords.join(' | ')] : []),
    ].join(' · ') || 'No match criteria',
  }))

  const startThinkingRuleEdit = (model: ModelOption) => {
    const i = parseInt(model.id.replace('thinking-rule:', ''), 10)
    const rule = thinkingRules[i]
    if (!rule) return
    setEditingModel(null)
    setEditingRuleIndex(i)
    setRuleDraft({
      name: rule.name,
      base_url_keywords: rule.base_url_keywords || [],
      base_url_any_keywords: rule.base_url_any_keywords || [],
      model_keywords: rule.model_keywords || [],
      model_any_keywords: rule.model_any_keywords || [],
      enable_payload: rule.enable_payload || {},
      disable_payload: rule.disable_payload || {},
    })
    setBaseUrlKwText((rule.base_url_keywords || []).join(', '))
    setBaseUrlAnyKwText((rule.base_url_any_keywords || []).join(', '))
    setModelKwText((rule.model_keywords || []).join(', '))
    setModelAnyKwText((rule.model_any_keywords || []).join(', '))
    setEnablePayloadText(JSON.stringify(rule.enable_payload || {}, null, 2))
    setDisablePayloadText(JSON.stringify(rule.disable_payload || {}, null, 2))
  }

  const reorderThinkingRules = async (fromIndex: number, toIndex: number) => {
    if (fromIndex === toIndex) return
    const next = [...thinkingRules]
    const [item] = next.splice(fromIndex, 1)
    next.splice(toIndex, 0, item)
    try {
      const { rules } = await updateThinkingRules(next)
      setThinkingRules(rules)
    } catch (e) { console.error(e) }
  }

  const saveModelDraft = async () => {
    if (!editingModel) return

    const values: Record<string, string> = {}

    if (editingModel.preset || editingModel.id === 'chat-preset:new') {
      const presetId = editingModel.preset?.id || createPresetId()
      const nextPreset: ChatModelPreset = {
        id: presetId,
        name: modelDraft.name || modelDraft.modelId || 'Chat preset',
        provider: modelDraft.provider,
        model: modelDraft.modelId,
        base_url: modelDraft.baseUrl,
        api_key: modelDraft.apiKey,
        title_model: modelDraft.titleModelId || modelDraft.modelId,
        enable_thinking: editingModel.preset?.enable_thinking ?? modelDraft.enableThinking,
        max_tokens: Number.isInteger(Number(modelDraft.maxTokens)) && Number(modelDraft.maxTokens) > 0
          ? Number(modelDraft.maxTokens)
          : undefined,
        context_window: Number.isInteger(Number(modelDraft.contextWindow)) && Number(modelDraft.contextWindow) > 0
          ? Number(modelDraft.contextWindow)
          : undefined,
        temperature: modelDraft.temperature !== '' && Number.isFinite(Number(modelDraft.temperature))
          && Number(modelDraft.temperature) >= 0 && Number(modelDraft.temperature) <= 2
          ? Number(modelDraft.temperature)
          : undefined,
      }

      const existing = chatPresets.length > 0 ? chatPresets : parseChatPresets(apiConfig)
      const exists = existing.some((preset) => preset.id === presetId)
      const nextPresets = exists
        ? existing.map((preset) => (preset.id === presetId ? nextPreset : preset))
        : [...existing, nextPreset]

      values.model_presets = JSON.stringify(nextPresets)
      values.active_chat_preset_id = presetId
      values.chat_provider = nextPreset.provider
      values.chat_model = nextPreset.model
      values.chat_base_url = nextPreset.base_url
      values.title_model = nextPreset.title_model || nextPreset.model
      values.title_base_url = nextPreset.base_url
      if (nextPreset.api_key) {
        values.chat_api_key = nextPreset.api_key
        values.title_api_key = nextPreset.api_key
      }
    }

    if (editingModel.id === 'memory-model-config') {
      values.memory_model = modelDraft.modelId
      values.memory_base_url = modelDraft.baseUrl
      if (modelDraft.apiKey) values.memory_api_key = modelDraft.apiKey
    }

    if (editingModel.id === 'embedding-model-config') {
      values.embedding_model = modelDraft.modelId
      values.embedding_base_url = modelDraft.baseUrl
      if (modelDraft.apiKey) values.embedding_api_key = modelDraft.apiKey
    }

    if (editingModel.id === 'vision-model-config') {
      values.vision_model = modelDraft.modelId
      values.vision_base_url = modelDraft.baseUrl
      if (modelDraft.apiKey) values.vision_api_key = modelDraft.apiKey
    }

    setModelSaving(true)
    try {
      await updateApiConfig(values)
      const nextConfig = await getApiConfig()
      setApiConfig(nextConfig)
      onApiConfigChange?.(nextConfig)
      window.dispatchEvent(new Event('sora-api-config-updated'))
      setEditingModel(null)
      showSavedNotice('Model settings saved')
    } catch (error) {
      showSavedNotice(error instanceof Error ? error.message : 'Save failed')
    } finally {
      setModelSaving(false)
    }
  }

  const deleteModelDraft = async () => {
    if (!editingModel?.preset) return

    const remaining = chatPresets.filter((preset) => preset.id !== editingModel.preset?.id)
    const nextActive = remaining[0] || null

    const values: Record<string, string> = {
      model_presets: JSON.stringify(remaining),
      active_chat_preset_id: nextActive?.id || '',
      chat_provider: nextActive?.provider || '',
      chat_model: nextActive?.model || '',
      chat_base_url: nextActive?.base_url || '',
      title_model: nextActive?.title_model || nextActive?.model || '',
      title_base_url: nextActive?.base_url || '',
    }

    if (nextActive?.api_key) {
      values.chat_api_key = nextActive.api_key
      values.title_api_key = nextActive.api_key
    }

    setModelSaving(true)
    try {
      await updateApiConfig(values)
      const nextConfig = await getApiConfig()
      setApiConfig(nextConfig)
      onApiConfigChange?.(nextConfig)
      window.dispatchEvent(new Event('sora-api-config-updated'))
      setEditingModel(null)
      showSavedNotice('Model preset deleted')
    } catch (error) {
      showSavedNotice(error instanceof Error ? error.message : 'Delete failed')
    } finally {
      setModelSaving(false)
    }
  }

  const saveProfileSettings = async () => {
    try {
      await Promise.all([
        updateAppSetting('profile_assistant_name', profileDraft.assistantName),
        updateAppSetting('profile_user_name', profileDraft.userName),
        updateAppSetting('profile_response_style', profileDraft.responseStyle),
        updateAppSetting('profile_background', profileDraft.background),
        updateAppSetting('profile_enabled', String(profileDraft.enabled)),
      ])
      showSavedNotice('Profile settings saved')
    } catch (error) {
      showSavedNotice(error instanceof Error ? error.message : 'Save failed')
    }
  }

  const tabs = [
    { id: 'profile' as const, label: 'Profile', icon: User },
    { id: 'models' as const, label: 'Models', icon: Cpu },
    { id: 'integrations' as const, label: 'Integrations', icon: Zap },
    { id: 'appearance' as const, label: 'Appearance', icon: Palette },
    { id: 'data' as const, label: 'Data', icon: Database },
  ]

  return (
    <ModalFrame onClose={onClose}>
      <div className="settings-modal settings-modal-v2">
        <aside className="settings-nav">
          <div className="settings-nav-title">Settings</div>
          <div className="settings-nav-list">
            {tabs.map((item) => {
              const Icon = item.icon
              return (
                <button
                  key={item.id}
                  className={`settings-nav-item ${tab === item.id ? 'active' : ''}`}
                  type="button"
                  onClick={() => {
                    setTab(item.id)
                    setEditingModel(null)
                    setEditingRuleIndex(null)
                    setIntegrationPanel(null)
                  }}
                >
                  <Icon size={15} />
                  {item.label}
                </button>
              )
            })}
          </div>
          <button className="settings-close" type="button" onClick={onClose}>
            <X size={15} />
            Close
          </button>
        </aside>

        <section className="settings-content">
          {settingsInitialLoading ? (
            <div className="settings-page settings-loading-page">connecting...</div>
          ) : (
            <>
          {tab === 'models' && (
            apiConfigLoading ? (
              <div className="settings-page settings-loading-page">connecting...</div>
            ) : editingModel ? (
              <div className="settings-page">
                <div className="settings-page-head settings-page-head-right">
                  <button className="settings-back" type="button" onClick={() => setEditingModel(null)}>
                    Back
                  </button>
                </div>

                <div className="settings-field-grid">
                  {(editingModel?.preset || editingModel?.id === 'chat-preset:new') && (
                    <label>
                      <span>Preset name</span>
                      <input className="settings-input" value={modelDraft.name} onChange={(event) => setModelDraft((draft) => ({ ...draft, name: event.target.value }))} placeholder="e.g. SiliconFlow DeepSeek" />
                    </label>
                  )}
                  <label>
                    <span>Provider</span>
                    <input className="settings-input" value={modelDraft.provider} onChange={(event) => setModelDraft((draft) => ({ ...draft, provider: event.target.value }))} />
                  </label>
                  <label>
                    <span>API Base URL</span>
                    <input className="settings-input mono" value={modelDraft.baseUrl} onChange={(event) => setModelDraft((draft) => ({ ...draft, baseUrl: event.target.value }))} placeholder="https://api.example.com/v1/chat/completions" />
                    <em>Full endpoint path. Any OpenAI-compatible API can be used.</em>
                  </label>
                  <label>
                    <span>Model ID</span>
                    <input className="settings-input mono" value={modelDraft.modelId} onChange={(event) => setModelDraft((draft) => ({ ...draft, modelId: event.target.value }))} />
                  </label>
                  <label>
                    <span>API Key</span>
                    <input className="settings-input mono" type="password" value={modelDraft.apiKey} onChange={(event) => setModelDraft((draft) => ({ ...draft, apiKey: event.target.value }))} placeholder="Leave blank to keep existing key" />
                  </label>
                  {(Boolean(editingModel?.preset) || editingModel?.id === 'chat-preset:new') && (
                    <div className="settings-three-col">
                      <label>
                        <span>Temperature</span>
                        <input className="settings-input" type="number" min="0" max="2" step="0.1" value={modelDraft.temperature} onChange={(event) => setModelDraft((draft) => ({ ...draft, temperature: event.target.value }))} placeholder="Provider default" />
                      </label>
                      <label>
                        <span>Max tokens</span>
                        <input className="settings-input" type="number" min="1" step="1" value={modelDraft.maxTokens} onChange={(event) => setModelDraft((draft) => ({ ...draft, maxTokens: event.target.value }))} placeholder="No limit" />
                      </label>
                      <label>
                        <span>Context window (k tokens)</span>
                        <input className="settings-input" type="number" min="1" step="1" value={modelDraft.contextWindow} onChange={(event) => setModelDraft((draft) => ({ ...draft, contextWindow: event.target.value }))} placeholder="128" />
                      </label>
                    </div>
                  )}
                  {(Boolean(editingModel?.preset) || editingModel?.id === 'chat-preset:new') && (
                    <label>
                      <span>Title model ID</span>
                      <input className="settings-input mono" value={modelDraft.titleModelId} onChange={(event) => setModelDraft((draft) => ({ ...draft, titleModelId: event.target.value }))} placeholder="Defaults to chat model" />
                    </label>
                  )}
                </div>

                <div className="settings-action-bar">
                  {(editingModel?.preset || editingModel?.id === 'chat-preset:new') ? (
                    <button className="settings-danger" type="button" onClick={deleteModelDraft} disabled={modelSaving || editingModel?.id === 'chat-preset:new'}>Delete</button>
                  ) : (
                    <span />
                  )}
                  <button className="primary-button" type="button" onClick={saveModelDraft}>{modelSaving ? "Saving..." : "Save changes"}</button>
                </div>
                <div className="settings-model-action-spacer" aria-hidden="true" />
              </div>
            ) : editingRuleIndex !== null ? (
              <div className="settings-page">
                <div className="settings-page-head settings-page-head-right">
                  <button className="settings-back" type="button" onClick={() => setEditingRuleIndex(null)}>
                    Back
                  </button>
                </div>

                <div className="settings-field-grid">
                  <label>
                    <span>Rule name</span>
                    <input className="settings-input" value={ruleDraft.name} onChange={(e) => setRuleDraft((d) => ({ ...d, name: e.target.value }))} placeholder="e.g. DeepSeek V4 Official" />
                  </label>
                  <label>
                    <span>API URL keywords (all must match, comma-separated)</span>
                    <input className="settings-input mono" value={baseUrlKwText} onChange={(e) => setBaseUrlKwText(e.target.value)} placeholder="e.g. api.deepseek.com" />
                  </label>
                  <label>
                    <span>API URL keywords (any one matches, comma-separated)</span>
                    <input className="settings-input mono" value={baseUrlAnyKwText} onChange={(e) => setBaseUrlAnyKwText(e.target.value)} placeholder="e.g. volces.com, volcengine" />
                  </label>
                  <label>
                    <span>Model keywords (all must match, comma-separated)</span>
                    <input className="settings-input mono" value={modelKwText} onChange={(e) => setModelKwText(e.target.value)} placeholder="e.g. deepseek, v4" />
                  </label>
                  <label>
                    <span>Model keywords (any one matches, comma-separated)</span>
                    <input className="settings-input mono" value={modelAnyKwText} onChange={(e) => setModelAnyKwText(e.target.value)} placeholder="e.g. v3.1, v3.2, v4" />
                  </label>
                  <div>
                    <span>Payload template</span>
                    <em>Click to fill the payload fields below</em>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {[
                        { label: 'thinking', enable: { thinking: { type: 'enabled' } }, disable: { thinking: { type: 'disabled' } } },
                        { label: 'thinking + effort', enable: { thinking: { type: 'enabled' }, reasoning_effort: 'high' }, disable: { thinking: { type: 'disabled' } } },
                        { label: 'thinking + effort (both)', enable: { thinking: { type: 'enabled' }, reasoning_effort: 'high' }, disable: { thinking: { type: 'disabled' }, reasoning_effort: 'minimal' } },
                        { label: 'enable_thinking', enable: { enable_thinking: true }, disable: { enable_thinking: false } },
                      ].map((t) => (
                        <button key={t.label} type="button" className="thinking-template-btn" onClick={() => {
                          setRuleDraft((d) => ({ ...d, enable_payload: t.enable, disable_payload: t.disable }))
                          setEnablePayloadText(JSON.stringify(t.enable, null, 2))
                          setDisablePayloadText(JSON.stringify(t.disable, null, 2))
                        }}>{t.label}</button>
                      ))}
                    </div>
                  </div>
                  <label>
                    <span>Enable payload (JSON)</span>
                    <textarea className="settings-input mono thinking-payload-textarea" rows={3} style={{ padding: '8px 11px', resize: 'vertical' }} value={enablePayloadText} onChange={(e) => setEnablePayloadText(e.target.value)} />
                  </label>
                  <label>
                    <span>Disable payload (JSON)</span>
                    <textarea className="settings-input mono thinking-payload-textarea" rows={3} style={{ padding: '8px 11px', resize: 'vertical' }} value={disablePayloadText} onChange={(e) => setDisablePayloadText(e.target.value)} />
                  </label>
                </div>

                <div className="settings-action-bar">
                  {editingRuleIndex >= 0 ? (
                    <button className="settings-danger" type="button" disabled={ruleSaving} onClick={async () => {
                      setRuleSaving(true)
                      try {
                        const next = thinkingRules.filter((_, j) => j !== editingRuleIndex)
                        const { rules } = await updateThinkingRules(next)
                        setThinkingRules(rules)
                        setEditingRuleIndex(null)
                      } catch (e) { console.error(e) } finally { setRuleSaving(false) }
                    }}>Delete</button>
                  ) : (
                    <span />
                  )}
                  <button className="primary-button" type="button" disabled={ruleSaving || !ruleDraft.name} onClick={async () => {
                    setRuleSaving(true)
                    try {
                      const next = [...thinkingRules]
                      const parseKw = (s: string) => s.split(',').map((t) => t.trim()).filter(Boolean)
                      const clean: ThinkingRule = { name: ruleDraft.name }
                      const buk = parseKw(baseUrlKwText); if (buk.length) clean.base_url_keywords = buk
                      const buak = parseKw(baseUrlAnyKwText); if (buak.length) clean.base_url_any_keywords = buak
                      const mk = parseKw(modelKwText); if (mk.length) clean.model_keywords = mk
                      const mak = parseKw(modelAnyKwText); if (mak.length) clean.model_any_keywords = mak
                      try { const ep = JSON.parse(enablePayloadText); if (ep && typeof ep === 'object' && Object.keys(ep).length) clean.enable_payload = ep } catch {}
                      try { const dp = JSON.parse(disablePayloadText); if (dp && typeof dp === 'object' && Object.keys(dp).length) clean.disable_payload = dp } catch {}
                      if (editingRuleIndex === -1) next.push(clean)
                      else next[editingRuleIndex] = clean
                      const { rules } = await updateThinkingRules(next)
                      setThinkingRules(rules)
                      setEditingRuleIndex(null)
                    } catch (e) { console.error(e) } finally { setRuleSaving(false) }
                  }}>{ruleSaving ? 'Saving...' : 'Save changes'}</button>
                </div>
                <div className="settings-model-action-spacer" aria-hidden="true" />
              </div>
            ) : (
              <div className="settings-page">
                <div className="settings-model-groups">
                  <ModelGroup
                    title="Chat model"
                    models={chatPresetModels}
                    onAdd={createChatPreset}
                    onSelect={startModelEdit}
                    onReorder={reorderChatPresets}
                  />
                  <ModelGroup
                    title="Memory & Moment model"
                    models={[configuredModels[0]]}
                    onSelect={startModelEdit}
                  />
                  <ModelGroup
                    title="Embedding model"
                    models={[configuredModels[1]]}
                    onSelect={startModelEdit}
                  />
                  <ModelGroup
                    title="Vision model"
                    models={[configuredModels[2]]}
                    onSelect={startModelEdit}
                  />

                {thinkingRulesLoaded && (
                  <ModelGroup
                    title="Thinking rules"
                    models={thinkingRuleModels}
                    onAdd={() => {
                      setEditingModel(null)
                      setEditingRuleIndex(-1)
                      setRuleDraft({ name: '', base_url_keywords: [], model_keywords: [], enable_payload: {}, disable_payload: {} })
                      setBaseUrlKwText(''); setBaseUrlAnyKwText(''); setModelKwText(''); setModelAnyKwText('')
                      setEnablePayloadText('{}'); setDisablePayloadText('{}')
                    }}
                    onSelect={startThinkingRuleEdit}
                    onReorder={reorderThinkingRules}
                  />
                )}
                </div>
              </div>
            )
          )}

          {tab === 'profile' && (
            <div className="settings-page">
              <div className="settings-panel-stack">
                <section className="settings-section-card">
                  <div className="settings-section-head">
                    <div>
                      <strong><span className="settings-emoji">🌿</span>Companion profile</strong>
                      <span>Used as stable context when Sora talks with you.</span>
                    </div>
                  </div>
                  <div className="settings-field-grid">
                    <label>
                      <span>Assistant name</span>
                      <input className="settings-input" value={profileDraft.assistantName} onChange={(event) => setProfileDraft((draft) => ({ ...draft, assistantName: event.target.value }))} />
                    </label>
                    <label>
                      <span>Your name</span>
                      <input className="settings-input" value={profileDraft.userName} onChange={(event) => setProfileDraft((draft) => ({ ...draft, userName: event.target.value }))} />
                    </label>
                    <label>
                      <span>Response style</span>
                      <textarea
                        className="settings-input settings-textarea"
                        value={profileDraft.responseStyle}
                        onChange={(event) => setProfileDraft((draft) => ({ ...draft, responseStyle: event.target.value }))}
                      />
                    </label>
                    <label>
                      <span>Basic background</span>
                      <textarea
                        className="settings-input settings-textarea"
                        value={profileDraft.background}
                        onChange={(event) => setProfileDraft((draft) => ({ ...draft, background: event.target.value }))}
                        placeholder="Stable facts you want Sora to know without searching memory."
                      />
                      <em>Injected into the current message context, not saved into chat history.</em>
                    </label>
                  </div>
                </section>

                <section className="settings-section-card">
                  <div className="settings-switch-row flat">
                    <div>
                      <strong>Use profile in new chats</strong>
                      <span>Daily and project chats can still add their own context.</span>
                    </div>
                    <button className={profileDraft.enabled ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setProfileDraft((draft) => ({ ...draft, enabled: !draft.enabled }))}><span /></button>
                  </div>
                </section>
                <SettingsSaveBar onSave={saveProfileSettings} />
              </div>
            </div>
          )}

          {tab === 'integrations' && (
            <div className="settings-page">
              <div className="settings-panel-stack">
                {[
                  ['Context compression', 'Summarize older turns to save tokens in long chats.'],
                  ['Web search', 'Tavily search for current information.'],
                  ['Vision', 'Text description and native multimodal image viewing.'],
                  ['File tools', 'Create local files from a conversation.'],
                  ['Passive memory', 'Background memory extraction after completed turns.'],
                  ['Memory context injection', 'Include relevant long-term memories in chat context.'],
                  ['Calendar', 'Diary windows, daily summaries, and review schedule.'],
                  ['Moment prompts', 'Moments generation controls and daily-board delivery.'],
                ].map(([name, description]) => (
                  <section className={integrationPanel === name ? 'settings-integration-row open' : 'settings-integration-row'} key={name}>
                    <div className="settings-integration-top">
                      <div>
                        <strong><span className="settings-emoji">{name === 'Context compression' ? '🗜️' : name === 'Web search' ? '🔎' : name === 'Vision' ? '👁️' : name === 'File tools' ? '📄' : name === 'Passive memory' ? '🧠' : name === 'Memory context injection' ? '🧩' : name === 'Calendar' ? '🗓️' : '💬'}</span><span>{name}</span></strong>
                        <span>{description}</span>
                      </div>
                      <button
                        className="settings-pill-button"
                        type="button"
                        onClick={() => setIntegrationPanel((current) => (current === name ? null : name))}
                      >
                        Configure
                      </button>
                    </div>

                    {integrationPanel === name && (
                      <div className="settings-config-panel inline">
                        {name !== 'Vision' && (
                        <div className="settings-switch-row flat">
                          <div>
                            <strong>Enabled</strong>
                            <span>Allow Sora to use this capability when requested.</span>
                          </div>
                          <button
                            className={getIntegrationEnabled(name) ? "settings-switch active" : "settings-switch"}
                            type="button"
                            onClick={() => toggleIntegrationEnabled(name)}
                          >
                            <span />
                          </button>
                        </div>
                        )}

                        {name === 'Vision' && (
                          <div className="settings-panel-stack compact">
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Text description</strong>
                                <span>Convert images to text via a vision model. Works with any model, and is kept as the image's text record in history.</span>
                              </div>
                              <button className={integrationDraft.visionEnabled ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, visionEnabled: !draft.visionEnabled }))}><span /></button>
                            </div>
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Multimodal vision</strong>
                                <span>Vision-capable models read the original image directly for better accuracy. Text-only models fall back to the description above.</span>
                              </div>
                              <button className={integrationDraft.multimodalEnabled ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, multimodalEnabled: !draft.multimodalEnabled }))}><span /></button>
                            </div>
                          </div>
                        )}

                        {name === 'Context compression' && (
                          <div className="settings-field-grid">
                            <label>
                              <span>Threshold (k tokens)</span>
                              <input
                                className="settings-input"
                                type="number"
                                min="1"
                                value={integrationDraft.compressionThreshold}
                                onChange={(event) => setIntegrationDraft((draft) => ({ ...draft, compressionThreshold: event.target.value }))}
                              />
                              <em>Auto-summarize older turns when the chat nears this limit. Empty saves as 128.</em>
                            </label>
                          </div>
                        )}

                        {name === 'Web search' && (
                          <div className="settings-field-grid">
                            <label>
                              <span>Tavily API Key</span>
                              <input
                                className="settings-input mono"
                                type="password"
                                value={integrationDraft.tavilyApiKey}
                                onChange={(event) => setIntegrationDraft((draft) => ({ ...draft, tavilyApiKey: event.target.value }))}
                                placeholder="tvly-..."
                              />
                              <em>Used to authenticate web search requests.</em>
                            </label>
                            <label>
                              <span>Allowed results</span>
                              <input
                                className="settings-input"
                                type="number"
                                min="1"
                                max="20"
                                value={integrationDraft.webSearchLimit}
                                onChange={(event) => setIntegrationDraft((draft) => ({ ...draft, webSearchLimit: event.target.value }))}
                              />
                              <em>Maximum search results returned to Sora.</em>
                            </label>
                          </div>
                        )}

                        {name === 'Passive memory' && (
                          <div className="settings-panel-stack compact">
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Daily extraction</strong>
                                <span>Try to save daily long-term memory in the background.</span>
                              </div>
                              <button className={integrationDraft.passiveDailyMemory ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, passiveDailyMemory: !draft.passiveDailyMemory }))}><span /></button>
                            </div>
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Project extraction</strong>
                                <span>Try to save current-project memory in the background.</span>
                              </div>
                              <button className={integrationDraft.passiveProjectMemory ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, passiveProjectMemory: !draft.passiveProjectMemory }))}><span /></button>
                            </div>
                            <div className="settings-field-grid">
                              <label>
                                <span>Extract every</span>
                                <input
                                  className="settings-input"
                                  type="number"
                                  min="1"
                                  max="20"
                                  value={integrationDraft.passiveMemoryEvery}
                                  onChange={(event) => setIntegrationDraft((draft) => ({ ...draft, passiveMemoryEvery: event.target.value }))}
                                />
                                <em>Completed turns between background extraction attempts. Vector prompt injection stays off.</em>
                              </label>
                            </div>
                          </div>
                        )}

                        {name === 'Memory context injection' && (
                          <div className="settings-panel-stack compact">
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Daily injection</strong>
                                <span>Add relevant daily memories to chat context when useful.</span>
                              </div>
                              <button className={integrationDraft.passiveDailyMemoryInjection ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, passiveDailyMemoryInjection: !draft.passiveDailyMemoryInjection }))}><span /></button>
                            </div>
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Project injection</strong>
                                <span>Add current-project memories to project chat context.</span>
                              </div>
                              <button className={integrationDraft.passiveProjectMemoryInjection ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, passiveProjectMemoryInjection: !draft.passiveProjectMemoryInjection }))}><span /></button>
                            </div>
                            <div className="settings-field-grid">
                              <label>
                                <span>Inject limit</span>
                                <input
                                  className="settings-input"
                                  type="number"
                                  min="1"
                                  max="10"
                                  value={integrationDraft.passiveMemoryInjectLimit}
                                  onChange={(event) => setIntegrationDraft((draft) => ({ ...draft, passiveMemoryInjectLimit: event.target.value }))}
                                />
                                <em>Maximum memories injected per message. Explicit recall adds +1.</em>
                              </label>
                            </div>
                          </div>
                        )}

                        {name === 'Calendar' && (
                          <div className="settings-panel-stack compact">
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Daily diary</strong>
                                <span>Auto-generate a daily diary entry every night.</span>
                              </div>
                              <button className={integrationDraft.dailyDiary ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, dailyDiary: !draft.dailyDiary }))}><span /></button>
                            </div>
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Weekly consolidation</strong>
                                <span>Generate a weekly diary summary automatically.</span>
                              </div>
                              <button className={integrationDraft.weeklyConsolidation ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, weeklyConsolidation: !draft.weeklyConsolidation }))}><span /></button>
                            </div>
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Monthly consolidation</strong>
                                <span>Generate a monthly diary summary automatically.</span>
                              </div>
                              <button className={integrationDraft.monthlyConsolidation ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, monthlyConsolidation: !draft.monthlyConsolidation }))}><span /></button>
                            </div>
                            <div className="settings-switch-row flat">
                              <div>
                                <strong>Yearly consolidation</strong>
                                <span>Generate a yearly diary summary automatically.</span>
                              </div>
                              <button className={integrationDraft.yearlyConsolidation ? "settings-switch active" : "settings-switch"} type="button" onClick={() => setIntegrationDraft((draft) => ({ ...draft, yearlyConsolidation: !draft.yearlyConsolidation }))}><span /></button>
                            </div>
                          </div>
                        )}

                        {name === 'Moment prompts' && (
                          <div className="settings-field-grid">
                            <label>
                              <span>Message interval</span>
                              <input
                                className="settings-input"
                                type="number"
                                min="15"
                                step="15"
                                value={integrationDraft.proactiveInterval}
                                onChange={(event) => setIntegrationDraft((draft) => ({ ...draft, proactiveInterval: event.target.value }))}
                              />
                              <em>Minutes between proactive daily messages.</em>
                            </label>
                          </div>
                        )}

                        <div className="settings-inline-actions">
                          <button className="primary-button" type="button" onClick={() => saveIntegrationSettings(name)}>
                            {integrationSaving === name ? 'Saving...' : 'Save changes'}
                          </button>
                        </div>
                      </div>
                    )}
                  </section>
                ))}
              </div>
            </div>
          )}

          {tab === 'appearance' && (
            <div className="settings-page">
              <div className="settings-panel-stack">
                <section className="settings-section-card">
                  <div className="settings-section-head">
                    <div>
                      <strong><span className="settings-emoji">🎨</span>Theme</strong>
                      <span>Keep the main chat quiet. More expressive looks can live here.</span>
                    </div>
                  </div>
                  <div className="settings-choice-grid">
                    {['Serif light', 'Custom', 'Work mode', 'Dark calm'].map((theme) => (
                      <button
                        className={appearanceTheme === theme ? 'settings-choice active' : 'settings-choice'}
                        type="button"
                        key={theme}
                        onClick={() => {
                          setAppearanceTheme(theme)
                          applyAppearanceTheme(theme)
                          saveDeviceAppearanceTheme(theme)
                          onThemeChange?.(theme)
                        }}
                      >
                        <strong>{theme}</strong>
                        <span>{appearanceTheme === theme ? 'Current' : 'Preview'}</span>
                      </button>
                    ))}
                  </div>
                  <button
                    className={appearanceTheme === 'Auto' ? 'settings-choice-wide active' : 'settings-choice-wide'}
                    type="button"
                    onClick={() => {
                      setAppearanceTheme('Auto')
                      applyAppearanceTheme('Auto')
                      saveDeviceAppearanceTheme('Auto')
                      onThemeChange?.('Auto')
                    }}
                  >
                    <strong>Auto</strong>
                    <span>{appearanceTheme === 'Auto' ? 'Current \u00b7 Follow system' : 'Follow system light/dark'}</span>
                  </button>

                  {appearanceTheme === 'Custom' && (
                    <div style={{ marginTop: '12px', display: 'grid', gap: '12px' }}>
                      {[
                        { label: 'Desktop background image', value: customBgDesktop, setter: setCustomBgDesktop, keyName: 'appearance_bg_image_desktop' },
                        { label: 'Mobile background image', value: customBgMobile, setter: setCustomBgMobile, keyName: 'appearance_bg_image_mobile' },
                      ].map((item) => (
                        <div key={item.keyName} style={{ padding: '16px', border: '1px dashed var(--border)', borderRadius: '10px' }}>
                          <label style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '8px', cursor: 'pointer' }}>
                            <span style={{ color: 'var(--text-muted)', fontSize: '13px' }}>{item.label}</span>
                            <input type="file" accept="image/*" style={{ display: 'none' }} onChange={(e) => {
                              const file = e.target.files?.[0]
                              if (!file) return
                              uploadBackgroundImage(file).then(({ url }) => {
                                item.setter?.(url)
                                return updateAppSetting(item.keyName, url)
                              }).catch((error) => {
                                console.error('Background image upload failed', error)
                              })
                            }} />
                            {item.value ? (
                              <div style={{ width: '100%', height: '80px', borderRadius: '6px', backgroundImage: `url(${resolveAssetUrl(item.value)})`, backgroundSize: 'cover', backgroundPosition: 'center' }} />
                            ) : (
                              <div style={{ width: '100%', height: '80px', borderRadius: '6px', background: 'var(--bg-hover)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--text-faint)', fontSize: '12px' }}>No image set</div>
                            )}
                          </label>
                        </div>
                      ))}
                    </div>
                  )}
                </section>

                <section className="settings-section-card">
                  <div className="settings-field-grid">
                    <label>
                      <span>Brand label</span>
                      <input className="settings-input" defaultValue="My Sora 🐆" disabled style={{opacity:0.45,cursor:'not-allowed'}} />
                    </label>
                  </div>
                </section>
              </div>
            </div>
          )}

          {tab === 'data' && (
            <div className="settings-page data-page-v2">
              <div className="settings-panel-stack">
                <section className="data-summary-card">
                  <strong>Current data</strong>
                  <span>{dataSummaryText}</span><em>Linked to live backend data.</em>
                </section>

                <button className="data-wide-button filled" type="button" onClick={async () => {
                  try {
                    const blob = await exportAllData()
                    const url = URL.createObjectURL(blob)
                    const a = document.createElement('a')
                    a.href = url
                    a.download = `sora-export-${new Date().toISOString().slice(0,10)}.json`
                    a.click()
                    URL.revokeObjectURL(url)
                  } catch {
                    alert('Export failed, please try again')
                  }
                }}>
                  Export all data (JSON)
                </button>

                <button className="data-wide-button sign-out" type="button" onClick={async () => {
                  await (window as Window & { soraSignOut?: () => Promise<void> }).soraSignOut?.()
                  onClose()
                }}>
                  Sign out
                </button>
              </div>
            </div>
          )}

          {savedNotice && <div className="settings-toast">{savedNotice}</div>}
            </>
          )}
        </section>
      </div>
    </ModalFrame>
  )
}

function SettingsSaveBar({ onSave }: { onSave: () => void }) {
  return (
    <div className="settings-save-bar">
      <span>Local preview. Backend saving comes next.</span>
      <button className="primary-button" type="button" onClick={onSave}>
        Save changes
      </button>
    </div>
  )
}



type CalendarDiaryMode = 'daily' | 'weekly' | 'monthly' | 'yearly'
type DiaryGenerationTask = { promise: Promise<DiaryRecord>; status: 'pending' | 'running' | 'done' | 'error'; taskId?: string; entry?: DiaryRecord; error?: unknown }
type PersistedDiaryGenerationTask = { taskId: string; status: 'pending' | 'running' | 'done' | 'error'; entryType: CalendarDiaryMode; offset: number }
const diaryGenerationTasks = new Map<string, DiaryGenerationTask>()
const DIARY_GENERATION_STORAGE_KEY = 'sora_diary_generation_tasks'
const diaryGenerationListeners = new Set<() => void>()
const notifyDiaryGenerationListeners = () => diaryGenerationListeners.forEach((listener) => listener())
const subscribeDiaryGenerationTasks = (listener: () => void) => {
  diaryGenerationListeners.add(listener)
  return () => diaryGenerationListeners.delete(listener)
}
const readPersistedDiaryGenerationTasks = (): Record<string, PersistedDiaryGenerationTask> => {
  if (typeof window === 'undefined') return {}
  try {
    const raw = window.localStorage.getItem(DIARY_GENERATION_STORAGE_KEY)
    return raw ? JSON.parse(raw) as Record<string, PersistedDiaryGenerationTask> : {}
  } catch {
    return {}
  }
}
const writePersistedDiaryGenerationTasks = (items: Record<string, PersistedDiaryGenerationTask>) => {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(DIARY_GENERATION_STORAGE_KEY, JSON.stringify(items))
  } catch { /* ignore */ }
}
const persistDiaryGenerationTask = (key: string, value: PersistedDiaryGenerationTask) => {
  const items = readPersistedDiaryGenerationTasks()
  items[key] = value
  writePersistedDiaryGenerationTasks(items)
}
const forgetPersistedDiaryGenerationTask = (key: string) => {
  const items = readPersistedDiaryGenerationTasks()
  if (!items[key]) return
  delete items[key]
  writePersistedDiaryGenerationTasks(items)
}
const waitForDiaryGeneration = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms))
const pollDiaryGenerationTask = async (taskId: string, key: string): Promise<DiaryRecord> => {
  let pollRetries = 0
  while (true) {
    let snapshot: DiaryGenerationTaskRecord
    try {
      snapshot = await getDiaryGenerationTask(taskId)
      pollRetries = 0
    } catch (err) {
      pollRetries++
      if (pollRetries >= 5) throw err
      await waitForDiaryGeneration(3000)
      continue
    }
    const task = diaryGenerationTasks.get(key)
    if (task) {
      task.taskId = snapshot.task_id
      task.status = snapshot.status === 'done' ? 'done' : snapshot.status === 'error' ? 'error' : snapshot.status === 'running' ? 'running' : 'pending'
      task.entry = snapshot.entry || undefined
      task.error = snapshot.error || undefined
    }
    persistDiaryGenerationTask(key, {
      taskId: snapshot.task_id,
      status: snapshot.status,
      entryType: (snapshot.entry_type || 'daily') as CalendarDiaryMode,
      offset: Number(snapshot.offset || 0),
    })
    notifyDiaryGenerationListeners()
    if (snapshot.status === 'done' && snapshot.entry) return snapshot.entry
    if (snapshot.status === 'error') throw new Error(snapshot.error || 'Generate failed')
    await waitForDiaryGeneration(1800)
  }
}
const runDiaryGenerationTask = (key: string, start: () => Promise<DiaryGenerationTaskRecord>) => {
  const existing = diaryGenerationTasks.get(key)
  if (existing && (existing.status === 'pending' || existing.status === 'running')) return existing.promise
  let task: DiaryGenerationTask
  task = {
    status: 'pending',
    promise: start()
      .then((snapshot) => {
        task.taskId = snapshot.task_id
        task.status = snapshot.status === 'running' ? 'running' : snapshot.status === 'pending' ? 'pending' : snapshot.status
        task.entry = snapshot.entry || undefined
        task.error = snapshot.error || undefined
        persistDiaryGenerationTask(key, {
          taskId: snapshot.task_id,
          status: task.status,
          entryType: (snapshot.entry_type || 'daily') as CalendarDiaryMode,
          offset: Number(snapshot.offset || 0),
        })
        notifyDiaryGenerationListeners()
        if (snapshot.status === 'done' && snapshot.entry) return snapshot.entry
        if (snapshot.status === 'error') throw new Error(snapshot.error || 'Generate failed')
        return pollDiaryGenerationTask(snapshot.task_id, key)
      })
      .then((entry) => {
        task.status = 'done'
        task.entry = entry
        notifyDiaryGenerationListeners()
        window.setTimeout(() => {
          if (diaryGenerationTasks.get(key) === task) {
            diaryGenerationTasks.delete(key)
            forgetPersistedDiaryGenerationTask(key)
            notifyDiaryGenerationListeners()
          }
        }, 5 * 60 * 1000)
        return entry
      })
      .catch((error) => {
        task.status = 'error'
        task.error = error
        notifyDiaryGenerationListeners()
        window.setTimeout(() => {
          if (diaryGenerationTasks.get(key) === task) {
            diaryGenerationTasks.delete(key)
            forgetPersistedDiaryGenerationTask(key)
            notifyDiaryGenerationListeners()
          }
        }, 60 * 1000)
        throw error
      }),
  }
  diaryGenerationTasks.set(key, task)
  notifyDiaryGenerationListeners()
  return task.promise
}
const restoreDiaryGenerationTask = (key: string) => {
  if (diaryGenerationTasks.has(key)) return null
  const persisted = readPersistedDiaryGenerationTasks()[key]
  if (!persisted || !persisted.taskId || persisted.status === 'done' || persisted.status === 'error') return null
  let task: DiaryGenerationTask
  task = {
    status: persisted.status,
    taskId: persisted.taskId,
    promise: pollDiaryGenerationTask(persisted.taskId, key)
      .then((entry) => {
        task.status = 'done'
        task.entry = entry
        notifyDiaryGenerationListeners()
        return entry
      })
      .catch((error) => {
        task.status = 'error'
        task.error = error
        notifyDiaryGenerationListeners()
        throw error
      }),
  }
  diaryGenerationTasks.set(key, task)
  notifyDiaryGenerationListeners()
  return task.promise
}

const getActiveDiaryGenerationDate = (mode: CalendarDiaryMode) => {
  const activeDates = new Set<string>()
  const keyPrefix = `${mode}:`
  diaryGenerationTasks.forEach((task, key) => {
    if (
      key.startsWith(keyPrefix) &&
      (task.status === 'pending' || task.status === 'running')
    ) {
      activeDates.add(key.slice(keyPrefix.length))
    }
  })
  Object.entries(readPersistedDiaryGenerationTasks()).forEach(([key, task]) => {
    if (
      key.startsWith(keyPrefix) &&
      task.entryType === mode &&
      (task.status === 'pending' || task.status === 'running')
    ) {
      activeDates.add(key.slice(keyPrefix.length))
    }
  })
  return [...activeDates].filter(Boolean).sort().pop() || null
}

// 模块级缓存：日记数据按模式跨组件挂载保留，使重进日记页时能先显示上次内容、后台静默刷新，不再每次空白闪 loading。
const diaryEntriesCacheByMode: Partial<Record<CalendarDiaryMode, DiaryRecord[]>> = {}

function CalendarPage({
  initialMode = 'daily',
  initialDate = null,
  diaryVersion = null,
}: {
  initialMode?: CalendarDiaryMode
  initialDate?: string | null
  diaryVersion?: string | null
}) {
  const getLatestCompleteDiaryDate = () => {
    const now = new Date()
    const beijingNow = new Date(now.toLocaleString('en-US', { timeZone: 'Asia/Shanghai' }))
    const diaryDate = new Date(beijingNow)
    diaryDate.setDate(diaryDate.getDate() - (beijingNow.getHours() < 3 ? 2 : 1))
    return diaryDate
  }

  const initialDiaryDate = getLatestCompleteDiaryDate()
  const initialDiaryKey = `${initialDiaryDate.getFullYear()}-${String(initialDiaryDate.getMonth() + 1).padStart(2, '0')}-${String(initialDiaryDate.getDate()).padStart(2, '0')}`
  const initialWorkingDiaryKey = getActiveDiaryGenerationDate(initialMode)
  const initialSelectedDiaryKey = initialDate || initialWorkingDiaryKey || initialDiaryKey
  const initialSelectedDiaryDate = new Date(`${initialSelectedDiaryKey}T12:00:00`)
  const [diaryMode, setDiaryMode] = useState<CalendarDiaryMode>(initialMode)
  const [selectedDate, setSelectedDate] = useState(initialSelectedDiaryKey)
  const [calendarYear, setCalendarYear] = useState(initialSelectedDiaryDate.getFullYear())
  const [calendarMonth, setCalendarMonth] = useState(initialSelectedDiaryDate.getMonth())
  const [diaryEntries, setDiaryEntries] = useState<DiaryRecord[]>(() => diaryEntriesCacheByMode[initialMode] ?? [])
  const [diaryLoading, setDiaryLoading] = useState(false)
  const [diaryNotice, setDiaryNotice] = useState('')
  const [, setDiaryGenerationVersion] = useState(0)
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false)
  const [calendarPanelOpen, setCalendarPanelOpen] = useState(true)
  const noticeTimerRef = useRef<number | null>(null)

  const showDiaryNotice = (message: string) => {
    if (noticeTimerRef.current) window.clearTimeout(noticeTimerRef.current)
    setDiaryNotice(message)
    noticeTimerRef.current = window.setTimeout(() => {
      setDiaryNotice('')
      noticeTimerRef.current = null
    }, 1800)
  }

  useEffect(() => {
    const unsubscribe = subscribeDiaryGenerationTasks(() => setDiaryGenerationVersion((value) => value + 1))
    return () => {
      unsubscribe()
      if (noticeTimerRef.current) window.clearTimeout(noticeTimerRef.current)
    }
  }, [])

  useEffect(() => {
    setDiaryMode(initialMode)
  }, [initialMode])

  useEffect(() => {
    if (!initialDate) return
    const targetDate = new Date(`${initialDate}T12:00:00`)
    if (!Number.isFinite(targetDate.getTime())) return
    setSelectedDate(initialDate)
    setCalendarYear(targetDate.getFullYear())
    setCalendarMonth(targetDate.getMonth())
  }, [initialDate])

  const beijingDateKey = (value?: string | null) => {
    if (!value) return ''
    const parsed = new Date(value)
    if (Number.isNaN(parsed.getTime())) return value.slice(0, 10)
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(parsed)
    const year = parts.find((part) => part.type === 'year')?.value
    const month = parts.find((part) => part.type === 'month')?.value
    const day = parts.find((part) => part.type === 'day')?.value
    return year && month && day ? `${year}-${month}-${day}` : value.slice(0, 10)
  }

  const diaryDateKey = (entry: DiaryRecord) => beijingDateKey(entry.period_start || entry.date || entry.period_end)
  const replaceDiaryEntryForPeriod = (items: DiaryRecord[], entry: DiaryRecord) => {
    const nextKey = diaryDateKey(entry)
    return [
      entry,
      ...items.filter((item) => (
        item.id !== entry.id &&
        !(item.entry_type === entry.entry_type && diaryDateKey(item) === nextKey)
      )),
    ]
  }

  const loadDiaryEntriesForPage = async (mode = diaryMode, selectLatest = false) => {
    // 有缓存就静默刷新（沿用已显示的旧内容、不弹加载界面），只有首次（该模式无缓存）才显示 loading。
    const hasCache = (diaryEntriesCacheByMode[mode]?.length ?? 0) > 0
    if (!hasCache) setDiaryLoading(true)
    setDiaryNotice('')
    try {
      const entries = await getDiaryEntries(mode, 180)
      diaryEntriesCacheByMode[mode] = entries
      setDiaryEntries(entries)
      if (selectLatest) {
        const activeTaskDate = getActiveDiaryGenerationDate(mode)
        const targetDate = activeTaskDate || entries
          .filter((entry) => entry.entry_type === mode)
          .map(diaryDateKey)
          .filter(Boolean)
          .sort()
          .pop()
        if (targetDate) {
          const targetDateObject = new Date(`${targetDate}T12:00:00`)
          setSelectedDate(targetDate)
          setCalendarYear(targetDateObject.getFullYear())
          setCalendarMonth(targetDateObject.getMonth())
        }
      }
    } catch (error) {
      showDiaryNotice(error instanceof Error ? error.message : 'Diary load failed')
    } finally {
      if (!hasCache) setDiaryLoading(false)
    }
  }

  useEffect(() => {
    // 仅在该模式首次加载（无缓存）时跳到最新日记；重进/切回已缓存的模式不要 selectLatest，
    // 否则静默刷新的异步结果会在用户点开其他日记后把选择跳回最新（"第一次跳一下"）。
    const firstLoad = !initialDate && (diaryEntriesCacheByMode[diaryMode]?.length ?? 0) === 0
    loadDiaryEntriesForPage(diaryMode, firstLoad)
  }, [diaryMode])

  const lastDiaryVersionRef = useRef<string | null>(diaryVersion)

  useEffect(() => {
    // 复用全局 5s 轮询器拿回的 diary 版本号：版本变化（如后台定时/重新生成新日记）时静默刷新当前页。
    // 跳过首次（挂载时上面的 mount-effect 已加载过），且 selectLatest=false——不抢用户正在看的那条、有缓存不闪 loading。
    if (diaryVersion === lastDiaryVersionRef.current) return
    lastDiaryVersionRef.current = diaryVersion
    loadDiaryEntriesForPage(diaryMode, false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [diaryVersion])

  const entriesForMode = diaryEntries.filter((entry) => entry.entry_type === diaryMode)
  const entriesByDate = new Map<string, DiaryRecord>()
  entriesForMode.forEach((entry) => {
    const key = diaryDateKey(entry)
    if (key && !entriesByDate.has(key)) entriesByDate.set(key, entry)
  })

  const selectedEntry =
    diaryMode === 'daily'
      ? entriesByDate.get(selectedDate) ?? null
      : entriesForMode.find((entry) => {
          if (!entry.period_start || !entry.period_end) return false
          const selected = new Date(`${selectedDate}T12:00:00`).getTime()
          const start = new Date(entry.period_start).getTime()
          const end = new Date(entry.period_end).getTime()
          return selected >= start && selected < end
        }) ?? null

  const selectedDiaryTaskKey = `${diaryMode}:${selectedDate}`
  const selectedDiaryTask = diaryGenerationTasks.get(selectedDiaryTaskKey)
  const persistedSelectedDiaryTask = readPersistedDiaryGenerationTasks()[selectedDiaryTaskKey]
  const selectedDiaryGenerating =
    selectedDiaryTask?.status === 'pending' ||
    selectedDiaryTask?.status === 'running' ||
    persistedSelectedDiaryTask?.status === 'pending' ||
    persistedSelectedDiaryTask?.status === 'running'
  const diaryBusy = diaryLoading || selectedDiaryGenerating

  useEffect(() => {
    const restored = restoreDiaryGenerationTask(selectedDiaryTaskKey)
    restored?.catch(() => {
      // The mounted CalendarPage consumes the task error below.
    })
  }, [selectedDiaryTaskKey])

  useEffect(() => {
    const task = diaryGenerationTasks.get(selectedDiaryTaskKey)
    if (!task || task.status === 'pending' || task.status === 'running') return
    if (task.status === 'done' && task.entry) {
      const entry = task.entry
      setDiaryEntries((items) => replaceDiaryEntryForPeriod(items, entry))
      setSelectedDate(diaryDateKey(entry) || selectedDate)
      diaryGenerationTasks.delete(selectedDiaryTaskKey)
      forgetPersistedDiaryGenerationTask(selectedDiaryTaskKey)
      notifyDiaryGenerationListeners()
      loadDiaryEntriesForPage(diaryMode)
      showDiaryNotice(`${diaryMode[0].toUpperCase()}${diaryMode.slice(1)} diary generated`)
    } else if (task.status === 'error') {
      diaryGenerationTasks.delete(selectedDiaryTaskKey)
      forgetPersistedDiaryGenerationTask(selectedDiaryTaskKey)
      notifyDiaryGenerationListeners()
      showDiaryNotice(task.error instanceof Error ? task.error.message : 'Generate failed')
    }
  }, [selectedDiaryTaskKey, selectedDiaryTask?.status, diaryMode])

  const selectedDateObject = new Date(`${selectedDate}T12:00:00`)
  const monthLabel = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' }).format(new Date(calendarYear, calendarMonth, 1))
  const selectedTitleDate = new Intl.DateTimeFormat('en-US', { month: 'long', day: 'numeric', year: 'numeric' }).format(selectedDateObject)
  const selectedDayLabel = new Intl.DateTimeFormat('en-US', { weekday: 'long' }).format(selectedDateObject)
  const selectedShortDate = new Intl.DateTimeFormat('en-US', { day: 'numeric', month: 'long' }).format(selectedDateObject)

  const title =
    diaryMode === 'daily'
      ? selectedEntry?.title || selectedTitleDate
      : selectedEntry?.title || (diaryMode === 'weekly' ? 'Latest week' : diaryMode === 'monthly' ? monthLabel : String(calendarYear))

  const label =
    diaryMode === 'daily'
      ? 'Daily diary'
      : diaryMode === 'weekly'
        ? 'Weekly consolidation'
        : diaryMode === 'monthly'
          ? 'Monthly consolidation'
          : 'Yearly consolidation'

  const selectedMoodScore = selectedEntry?.mood_score
  const moodScoreLabel = typeof selectedMoodScore === 'number' && Number.isFinite(selectedMoodScore)
    ? Number(selectedMoodScore.toFixed(2)).toString()
    : ''
  const moodLabel = selectedEntry?.mood?.trim() || (moodScoreLabel ? 'neutral' : '')
  const entryLabel = [label, moodLabel, moodScoreLabel].filter(Boolean).join(' · ')

  const firstDay = new Date(calendarYear, calendarMonth, 1)
  const monthDays = new Date(calendarYear, calendarMonth + 1, 0).getDate()
  const leadingDays = (firstDay.getDay() + 6) % 7
  const totalCells = Math.ceil((leadingDays + monthDays) / 7) * 7
  const gridDays = Array.from({ length: totalCells }, (_, index) => {
    const dayNumber = index - leadingDays + 1
    const inMonth = dayNumber >= 1 && dayNumber <= monthDays
    const date = new Date(calendarYear, calendarMonth, dayNumber)
    const key = inMonth
      ? `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
      : ''
    return { dayNumber, inMonth, key }
  })

  const moveMonth = (delta: number) => {
    const next = new Date(calendarYear, calendarMonth + delta, 1)
    setCalendarYear(next.getFullYear())
    setCalendarMonth(next.getMonth())
  }

  const beijingNowDate = () => new Date(new Date().toLocaleString('en-US', { timeZone: 'Asia/Shanghai' }))

  const completePeriodBaseDate = () => {
    const now = beijingNowDate()
    if (now.getHours() < 3) now.setDate(now.getDate() - 1)
    return now
  }

  const mondayStart = (date: Date) => {
    const value = new Date(date.getFullYear(), date.getMonth(), date.getDate())
    const day = (value.getDay() + 6) % 7
    value.setDate(value.getDate() - day)
    value.setHours(0, 0, 0, 0)
    return value
  }

  const diaryPeriodOffset = () => {
    const selected = new Date(`${selectedDate}T12:00:00`)
    const base = completePeriodBaseDate()

    if (diaryMode === 'weekly') {
      const selectedWeek = mondayStart(selected)
      const currentWeek = mondayStart(base)
      const diff = Math.round((currentWeek.getTime() - selectedWeek.getTime()) / (7 * 86400000))
      return diff < 0 ? null : diff
    }

    if (diaryMode === 'monthly') {
      const diff = (base.getFullYear() - selected.getFullYear()) * 12 + (base.getMonth() - selected.getMonth())
      return diff < 0 ? null : diff
    }

    if (diaryMode === 'yearly') {
      const diff = base.getFullYear() - selected.getFullYear()
      return diff < 0 ? null : diff
    }

    return 0
  }

  const deleteSelectedDiary = async () => {
    if (!selectedEntry) return
    setDiaryLoading(true)
    setDiaryNotice('')
    try {
      await deleteDiaryRecord(selectedEntry.id)
      setDiaryEntries((items) => items.filter((item) => item.id !== selectedEntry.id))
      setDeleteConfirmOpen(false)
      showDiaryNotice('Diary deleted')
    } catch (error) {
      showDiaryNotice(error instanceof Error ? error.message : 'Delete failed')
    } finally {
      setDiaryLoading(false)
    }
  }

  const generateSelectedDiary = async () => {
    setDiaryNotice('')
    const taskKey = selectedDiaryTaskKey

    const resolveOffset = () => {
      if (diaryMode !== 'daily') {
        const offset = diaryPeriodOffset()
        if (offset === null) throw new Error('Cannot generate a future diary')
        return offset
      }

      const now = new Date()
      const beijingNow = new Date(now.toLocaleString('en-US', { timeZone: 'Asia/Shanghai' }))
      const currentWindowStartDate = new Date(beijingNow)
      if (beijingNow.getHours() < 3) currentWindowStartDate.setDate(currentWindowStartDate.getDate() - 1)
      const currentWindowKey = `${currentWindowStartDate.getFullYear()}-${String(currentWindowStartDate.getMonth() + 1).padStart(2, '0')}-${String(currentWindowStartDate.getDate()).padStart(2, '0')}`
      const diffMs = new Date(`${currentWindowKey}T12:00:00`).getTime() - new Date(`${selectedDate}T12:00:00`).getTime()
      const rawDaysOffset = Math.round(diffMs / 86400000)
      if (rawDaysOffset < 0) throw new Error('Cannot generate a future diary')
      return Math.min(30, rawDaysOffset)
    }

    let offset = 0
    try {
      offset = resolveOffset()
    } catch (error) {
      showDiaryNotice(error instanceof Error ? error.message : 'Generate failed')
      return
    }

    runDiaryGenerationTask(taskKey, () => startDiaryGenerationTask(diaryMode, offset, taskKey)).catch(() => {
      // The task registry keeps the error for the mounted CalendarPage to consume.
    })
  }

  return (
    <section className="calendar-page" aria-label="Calendar">
      <div className="calendar-page-shell">
        <aside className="calendar-page-side">
          <header className="calendar-page-title">
            <h1>{selectedShortDate}</h1>
            <span>{selectedDayLabel}</span>
          </header>

          <div className="calendar-controls-card">
            <button className="calendar-panel-toggle" type="button" onClick={() => setCalendarPanelOpen((value) => !value)}>
              <span>Calendar</span>
              <ChevronDown size={14} className={calendarPanelOpen ? 'open' : ''} />
            </button>

            {calendarPanelOpen && (
              <>
            <div className="calendar-switch-row">
              <button
                className="icon-button small calendar-year-step calendar-step-back"
                type="button"
                onClick={() => setCalendarYear((year) => year - 1)}
                aria-label="Previous year"
              >
                <ChevronRight size={14} className="rotate-left" />
                <ChevronRight size={14} className="rotate-left" />
              </button>
              <button
                className="icon-button small calendar-month-step"
                type="button"
                onClick={() => moveMonth(-1)}
                aria-label="Previous month"
              >
                <ChevronRight size={15} className="rotate-left" />
              </button>
              <span className="calendar-period-label">
                {calendarYear} {new Intl.DateTimeFormat('en-US', { month: 'long' }).format(new Date(calendarYear, calendarMonth, 1))}
              </span>
              <button
                className="icon-button small calendar-month-step"
                type="button"
                onClick={() => moveMonth(1)}
                aria-label="Next month"
              >
                <ChevronRight size={15} />
              </button>
              <button
                className="icon-button small calendar-year-step calendar-step-forward"
                type="button"
                onClick={() => setCalendarYear((year) => year + 1)}
                aria-label="Next year"
              >
                <ChevronRight size={14} />
                <ChevronRight size={14} />
              </button>
            </div>

            <div className="calendar-weekdays">
              {['M', 'T', 'W', 'T', 'F', 'S', 'S'].map((day, index) => (
                <span key={`${day}-${index}`}>{day}</span>
              ))}
            </div>

            <div className="calendar-grid">
              {gridDays.map((day, index) => {
                const hasDiary = Boolean(day.key && (
                  diaryMode === 'daily'
                    ? entriesByDate.has(day.key)
                    : entriesForMode.some((entry) => {
                        if (!entry.period_start || !entry.period_end) return false
                        const current = new Date(`${day.key}T12:00:00`).getTime()
                        const start = new Date(entry.period_start).getTime()
                        const end = new Date(entry.period_end).getTime()
                        return current >= start && current < end
                      })
                ))

                return (
                  <button
                    key={index}
                    className={[
                      'calendar-day',
                      selectedDate === day.key ? 'active' : '',
                      hasDiary ? 'has-entry' : '',
                      day.inMonth ? '' : 'muted',
                    ].join(' ')}
                    type="button"
                    disabled={!day.inMonth}
                    onClick={() => {
                      if (day.inMonth) setSelectedDate(day.key)
                    }}
                  >
                    <span>{day.inMonth ? day.dayNumber : ''}</span>
                  </button>
                )
              })}
            </div>
              </>
            )}
          </div>

        </aside>
        <article className="calendar-entry-panel">
          <header className="calendar-entry-head">
            <div>
              <h2>{title}</h2>
            </div>
            <span className="calendar-entry-label">{entryLabel}</span>
          </header>

          <section className="calendar-entry-card">
            {selectedEntry ? (
              <p className="calendar-entry-text">{selectedEntry.content}</p>
            ) : (
              <p className="calendar-empty-text">{selectedDiaryGenerating ? 'Generating diary...' : diaryLoading ? 'Loading diary...' : 'No diary entry for this selection yet.'}</p>
            )}
          </section>

          <footer className="calendar-entry-footer">
            <div className="calendar-entry-actions">
              <button type="button" onClick={() => loadDiaryEntriesForPage()} disabled={diaryLoading}>
                Refresh
              </button>
              <button type="button" onClick={generateSelectedDiary} disabled={diaryBusy}>
                {selectedDiaryGenerating ? 'Working...' : selectedEntry ? 'Regenerate' : 'Generate'}
              </button>
              <button className="danger" type="button" onClick={() => setDeleteConfirmOpen(true)} disabled={!selectedEntry || diaryBusy}>
                Delete
              </button>
            </div>
          </footer>

          {diaryNotice && <div className="calendar-toast">{diaryNotice}</div>}
        </article>
      </div>

      {deleteConfirmOpen && (
        <div className="moment-modal-backdrop" onMouseDown={() => setDeleteConfirmOpen(false)}>
          <div className="moment-delete-modal" onMouseDown={(event) => event.stopPropagation()}>
            <strong>Delete this diary?</strong>
            <span>This will remove the selected diary entry.</span>
            <div>
              <button type="button" onClick={() => setDeleteConfirmOpen(false)}>Cancel</button>
              <button className="danger" type="button" onClick={deleteSelectedDiary} disabled={diaryLoading}>Delete</button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
function ModalFrame({
  children,
  onClose,
  compact = false,
}: {
  children: React.ReactNode
  onClose: () => void
  compact?: boolean
}) {
  return (
    <div className="modal-layer">
      <button className="modal-backdrop" type="button" onClick={onClose} aria-label="关闭弹窗" />
      <div className={`modal-card ${compact ? 'compact' : ''}`}>{children}</div>
    </div>
  )
}

export default App
