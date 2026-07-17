export type DiaryRecord = {
  id: string
  entry_type: 'daily' | 'weekly' | 'monthly' | 'yearly' | string
  title?: string | null
  content: string
  mood?: string | null
  mood_score?: number | null
  locked?: boolean
  tags?: string[]
  period_start?: string | null
  period_end?: string | null
  date?: string | null
  created_at?: string | null
  updated_at?: string | null
  content_updated_at?: string | null
}

export type DiaryGenerationTaskRecord = {
  task_id: string
  status: 'pending' | 'running' | 'done' | 'error'
  entry_type: 'daily' | 'weekly' | 'monthly' | 'yearly' | string
  offset: number
  client_key?: string | null
  entry?: DiaryRecord | null
  error?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export async function startDiaryGenerationTask(entryType: string, offset: number, clientKey: string): Promise<DiaryGenerationTaskRecord> {
  const response = await authFetch(`${API_BASE_URL}/diary/generation_tasks`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ entry_type: entryType, offset, client_key: clientKey }),
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<DiaryGenerationTaskRecord>
}

export async function getDiaryGenerationTask(taskId: string): Promise<DiaryGenerationTaskRecord> {
  return fetchJson<DiaryGenerationTaskRecord>(`/diary/generation_tasks/${taskId}`)
}

export async function getDiaryEntries(entryType?: string, limit = 120): Promise<DiaryRecord[]> {
  const params = new URLSearchParams()
  params.set("limit", String(limit))
  if (entryType) params.set("entry_type", entryType)
  return fetchJson<DiaryRecord[]>(`/diary/?${params.toString()}`)
}

export async function generateDailyDiary(daysOffset = 0): Promise<DiaryRecord> {
  const response = await authFetch(`${API_BASE_URL}/diary/generate_daily?days_offset=${daysOffset}`, {
    method: "POST",
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<DiaryRecord>
}


export async function generateWeeklyDiary(weeksOffset = 1): Promise<DiaryRecord> {
  const response = await authFetch(`${API_BASE_URL}/diary/consolidate_weekly?weeks_offset=${weeksOffset}`, {
    method: "POST",
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  const payload = await response.json() as { weekly: DiaryRecord }
  return payload.weekly
}

export async function generateMonthlyDiary(monthsOffset = 1): Promise<DiaryRecord> {
  const response = await authFetch(`${API_BASE_URL}/diary/consolidate_monthly?months_offset=${monthsOffset}`, {
    method: "POST",
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  const payload = await response.json() as { monthly: DiaryRecord }
  return payload.monthly
}

export async function generateYearlyDiary(yearsOffset = 1): Promise<DiaryRecord> {
  const response = await authFetch(`${API_BASE_URL}/diary/consolidate_yearly?years_offset=${yearsOffset}`, {
    method: "POST",
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  const payload = await response.json() as { yearly: DiaryRecord }
  return payload.yearly
}



export async function deleteDiaryRecord(id: string): Promise<{ ok: boolean }> {
  const response = await authFetch(`${API_BASE_URL}/diary/${id}`, {
    method: "DELETE",
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<{ ok: boolean }>
}

export type DataSummary = {
  conversations: number
  messages: number
  memories: number
  modelConfigs: number
}

const getApiBaseUrl = () => {
  const envUrl = import.meta.env.VITE_API_BASE_URL as string | undefined
  if (envUrl) return envUrl.replace(/\/$/, "")

  if (typeof window !== "undefined") {
    const origin = window.location.origin
    if (origin.startsWith("capacitor://") || origin === "http://localhost" || origin === "https://localhost") return "/api"
    return `/api`
  }

  return "/api"
}

export const API_BASE_URL = getApiBaseUrl()

export const resolveAssetUrl = (url?: string | null) => {
  if (!url) return ""
  if (/^(https?:|data:|blob:|capacitor:)/.test(url)) return url
  if (url.startsWith("/")) {
    if (API_BASE_URL.startsWith("http")) {
      return API_BASE_URL.replace(/\/api\/?$/, "") + url
    }
    if (typeof window !== "undefined" && window.location.origin.startsWith("capacitor://")) {
      const publicBase = (import.meta.env.VITE_PUBLIC_BASE_URL as string | undefined)?.replace(/\/$/, "")
      if (publicBase) return publicBase + url
    }
  }
  return url
}

export type AuthUser = {
  id: string
  email: string
  email_verified: boolean
  is_active: boolean
}

export type LoginResponse = {
  ok: boolean
  user: AuthUser
  access_token?: string | null
}

const AUTH_TOKEN_KEY = "sora_access_token"

const isCapacitorRuntime = () => {
  if (typeof window === "undefined") return false
  const origin = window.location.origin
  return origin.startsWith("capacitor://") || origin === "http://localhost" || origin === "https://localhost"
}

export function getStoredAccessToken(): string | null {
  if (typeof window === "undefined") return null
  try {
    return window.localStorage.getItem(AUTH_TOKEN_KEY)
  } catch {
    return null
  }
}

function storeAccessToken(token?: string | null) {
  if (typeof window === "undefined" || !token) return
  try {
    window.localStorage.setItem(AUTH_TOKEN_KEY, token)
  } catch { /* ignore */ }
}

function clearStoredAccessToken() {
  if (typeof window === "undefined") return
  try {
    window.localStorage.removeItem(AUTH_TOKEN_KEY)
  } catch { /* ignore */ }
}

async function authFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers || {})
  const token = getStoredAccessToken()

  if (token && isCapacitorRuntime() && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`)
  }

  const response = await fetch(input, {
    ...init,
    headers,
    credentials: "include",
  })

  if (response.status === 401 && typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("sora-auth-expired"))
  }

  return response
}

export async function getWebSocketTicket(): Promise<{ ticket: string; expires_in: number }> {
  const response = await authFetch(`${API_BASE_URL}/ws/ticket`, { method: "POST" })
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }
  return response.json()
}

export type ClientDiagnosticPayload = {
  event: string
  message?: string
  stack?: string
  component_stack?: string
  meta?: Record<string, unknown>
}

export async function reportClientDiagnostic(payload: ClientDiagnosticPayload): Promise<void> {
  const report = {
    ...payload,
    event: String(payload.event || 'unknown').slice(0, 100),
    message: payload.message ? String(payload.message).slice(0, 3000) : undefined,
    stack: payload.stack ? String(payload.stack).slice(0, 16000) : undefined,
    component_stack: payload.component_stack ? String(payload.component_stack).slice(0, 12000) : undefined,
    occurred_at: new Date().toISOString(),
    platform: isCapacitorRuntime() ? 'capacitor-android' : 'web',
    path: typeof window !== 'undefined' ? window.location.pathname : '',
  }

  try {
    window.localStorage.setItem('sora-last-client-diagnostic', JSON.stringify(report))
  } catch { /* diagnostic storage is best-effort */ }

  try {
    const bridge = (window as unknown as { SoraDiagnostics?: { report?: (value: string) => void } }).SoraDiagnostics
    bridge?.report?.(JSON.stringify(report))
  } catch { /* native diagnostic storage is best-effort */ }

  try {
    await authFetch(`${API_BASE_URL}/annotations/client-diagnostics`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(report),
    })
  } catch { /* never let diagnostics create another app error */ }
}

export async function login(email: string, password: string): Promise<LoginResponse> {
  const response = await authFetch(`${API_BASE_URL}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  const payload = await response.json() as LoginResponse
  storeAccessToken(payload.access_token)
  return payload
}

export async function logout(): Promise<void> {
  try {
    await authFetch(`${API_BASE_URL}/auth/logout`, { method: "POST" })
  } finally {
    clearStoredAccessToken()
  }
}

export async function getCurrentUser(): Promise<AuthUser> {
  const response = await authFetch(`${API_BASE_URL}/auth/me`)
  if (!response.ok) {
    clearStoredAccessToken()
    throw new Error(`${response.status} ${response.statusText}`)
  }
  return response.json() as Promise<AuthUser>
}


async function fetchJson<T>(path: string): Promise<T> {
  const response = await authFetch(`${API_BASE_URL}${path}`)

  if (!response.ok) {
    let detail = ''
    try {
      const payload = await response.json()
      detail = typeof payload?.detail === 'string' ? `: ${payload.detail}` : ''
    } catch {
      try {
        const text = await response.text()
        detail = text ? `: ${text.slice(0, 240)}` : ''
      } catch {
        detail = ''
      }
    }
    throw new Error(`${response.status} ${response.statusText}${detail}`)
  }

  return response.json() as Promise<T>
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const response = await authFetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`)
  return response.json() as Promise<T>
}

export type DailyAppUsageRecord = {
  package: string
  name: string
  duration_seconds: number
  system: boolean
}

export type DailySignalRecord = {
  id: string
  date: string
  screen_time_minutes?: number | null
  app_usage: DailyAppUsageRecord[]
  pickup_count?: number | null
  sleep_minutes?: number | null
  step_count?: number | null
  active_minutes?: number | null
  resting_heart_rate?: number | null
  weather: Record<string, unknown>
  clothing_guide?: string | null
  weather_updated_at?: string | null
  clothing_guide_generated_at?: string | null
  collected_at?: string | null
  device_timezone?: string | null
  raw_payload: Record<string, unknown>
  created_at?: string | null
  updated_at?: string | null
}

export type ChatHeatmapDay = {
  date: string
  message_count: number
  character_count: number
  user_character_count: number
  assistant_character_count: number
}

export type ChatHeatmapRecord = {
  ok: boolean
  year: number
  month: number
  timezone: string
  days: ChatHeatmapDay[]
  summary: {
    message_count: number
    character_count: number
    active_days: number
    max_daily_character_count: number
  }
}

export async function getDailySignal(signalDate: string): Promise<DailySignalRecord | null> {
  const payload = await fetchJson<{ ok: boolean; signal: DailySignalRecord | null }>(
    `/daily-signals?date=${encodeURIComponent(signalDate)}`,
  )
  return payload.signal
}

export type NativeDailySignalPayload = {
  date: string
  screen_time_minutes?: number
  app_usage?: DailyAppUsageRecord[]
  pickup_count?: number
  sleep_minutes?: number
  step_count?: number
  active_minutes?: number
  resting_heart_rate?: number
  collected_at?: string
  device_timezone?: string
  raw_payload?: Record<string, unknown>
  location?: { latitude: number; longitude: number; accuracy_m?: number }
}

export async function syncDailySignal(payload: NativeDailySignalPayload): Promise<DailySignalRecord> {
  const result = await postJson<{ ok: boolean; signal: DailySignalRecord }>('/daily-signals/sync', payload)
  return result.signal
}

export async function getDailySignalRange(start: string, end: string): Promise<DailySignalRecord[]> {
  const result = await fetchJson<{ ok: boolean; signals: DailySignalRecord[] }>(
    `/daily-signals/range?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`,
  )
  return result.signals
}

export async function getChatHeatmap(year: number, month: number): Promise<ChatHeatmapRecord> {
  return fetchJson<ChatHeatmapRecord>(`/daily-signals/chat-heatmap?year=${year}&month=${month}`)
}

export async function getSyncVersions(): Promise<Record<string, string>> {
  return fetchJson<Record<string, string>>("/sync/versions")
}

export async function getDataSummary(): Promise<DataSummary> {
  const counts = await fetchJson<{
    conversations: number
    messages: number
    memories: number
    model_configs: number
  }>("/admin/data-summary")

  return {
    conversations: counts.conversations,
    messages: counts.messages,
    memories: counts.memories,
    modelConfigs: counts.model_configs,
  }
}


export type ApiConfig = {
  chat_provider?: string
  chat_base_url?: string
  chat_model?: string
  chat_api_key?: string
  model_presets?: string
  active_chat_preset_id?: string
  title_model?: string
  title_base_url?: string
  title_api_key?: string
  memory_model?: string
  memory_base_url?: string
  memory_api_key?: string
  embedding_model?: string
  embedding_base_url?: string
  embedding_api_key?: string
  vision_model?: string
  vision_base_url?: string
  vision_api_key?: string
  tavily_api_key?: string
}

export async function getApiConfig(): Promise<ApiConfig> {
  return fetchJson<ApiConfig>("/admin/api-config")
}


export async function updateApiConfig(values: Record<string, string>): Promise<{ ok: boolean; saved: Record<string, string> }> {
  const response = await authFetch(`${API_BASE_URL}/admin/api-config`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ values }),
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<{ ok: boolean; saved: Record<string, string> }>
}


export async function getAppSettings(): Promise<Record<string, string>> {
  return fetchJson<Record<string, string>>("/admin/settings")
}

export async function updateAppSetting(key: string, value: string): Promise<{ ok: boolean; key: string; value: string }> {
  const response = await authFetch(`${API_BASE_URL}/admin/settings/${encodeURIComponent(key)}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ value }),
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean; key: string; value: string }>
}


export type ThinkingRule = {
  name: string
  base_url_keywords?: string[]
  base_url_any_keywords?: string[]
  model_keywords?: string[]
  model_any_keywords?: string[]
  enable_payload?: Record<string, unknown>
  disable_payload?: Record<string, unknown>
}

export async function getThinkingRules(): Promise<{ rules: ThinkingRule[]; is_default: boolean }> {
  return fetchJson<{ rules: ThinkingRule[]; is_default: boolean }>("/admin/thinking-rules")
}

export async function updateThinkingRules(rules: ThinkingRule[]): Promise<{ ok: boolean; rules: ThinkingRule[] }> {
  const response = await authFetch(`${API_BASE_URL}/admin/thinking-rules`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rules }),
  })
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`)
  return response.json() as Promise<{ ok: boolean; rules: ThinkingRule[] }>
}


export type ProjectRecord = {
  id: string
  name: string
  description?: string | null
  system_prompt?: string | null
  meta?: Record<string, unknown> | null
  created_at?: string | null
  updated_at?: string | null
}

export type ConversationRecord = {
  id: string
  title?: string | null
  summary?: string | null
  carryover_context?: string | null
  project_id?: string | null
  scope?: string
  project_name?: string | null
  pinned?: boolean
  archived?: boolean
  created_at?: string | null
  updated_at?: string | null
}

export async function getProjects(): Promise<ProjectRecord[]> {
  return fetchJson<ProjectRecord[]>("/projects/")
}

export async function getConversations(projectId?: string | null): Promise<ConversationRecord[]> {
  const params = new URLSearchParams()
  params.set("include_archived", "true")
  params.set("limit", "100")
  if (projectId) params.set("project_id", projectId)

  return fetchJson<ConversationRecord[]>(`/conversations/?${params.toString()}`)
}

export async function getAllConversations(projects: ProjectRecord[]): Promise<ConversationRecord[]> {
  const batches = await Promise.all([
    getConversations(null),
    ...projects.map((project) => getConversations(project.id)),
  ])

  return batches.flat()
}


export async function createConversation(projectId?: string | null): Promise<ConversationRecord> {
  const response = await authFetch(`${API_BASE_URL}/conversations/`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      title: "New chat",
      project_id: projectId ?? null,
    }),
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<ConversationRecord>
}

export async function updateConversation(
  id: string,
  values: { title?: string; pinned?: boolean; archived?: boolean; project_id?: string | null },
): Promise<ConversationRecord> {
  const response = await authFetch(`${API_BASE_URL}/conversations/${id}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(values),
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<ConversationRecord>
}

export async function deleteConversationRecord(id: string): Promise<{ ok: boolean }> {
  const response = await authFetch(`${API_BASE_URL}/conversations/${id}`, {
    method: "DELETE",
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean }>
}


export async function createProject(values: {
  name: string
  description?: string | null
  system_prompt?: string | null
  meta?: Record<string, unknown> | null
}): Promise<ProjectRecord> {
  const response = await authFetch(`${API_BASE_URL}/projects/`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(values),
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<ProjectRecord>
}

export async function updateProject(
  id: string,
  values: {
    name?: string
    description?: string | null
    system_prompt?: string | null
    meta?: Record<string, unknown> | null
  },
): Promise<ProjectRecord> {
  const response = await authFetch(`${API_BASE_URL}/projects/${id}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(values),
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<ProjectRecord>
}

export async function deleteProjectRecord(id: string): Promise<{ ok: boolean }> {
  const response = await authFetch(`${API_BASE_URL}/projects/${id}`, {
    method: "DELETE",
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean }>
}


export type ProjectFileRecord = {
  id: string
  project_id?: string | null
  conversation_id?: string | null
  filename: string
  file_type?: string | null
  summary?: string | null
  is_pinned?: boolean
  content_length?: number
  created_at?: string | null
  updated_at?: string | null
}

export async function getProjectFiles(projectId: string): Promise<ProjectFileRecord[]> {
  const params = new URLSearchParams()
  params.set("project_id", projectId)
  return fetchJson<ProjectFileRecord[]>(`/project-files/?${params.toString()}`)
}

export async function uploadProjectFile(projectId: string, file: File): Promise<{ ok: boolean; file: ProjectFileRecord }> {
  const formData = new FormData()
  formData.append("project_id", projectId)
  formData.append("file", file)

  const response = await authFetch(`${API_BASE_URL}/project-files/upload`, {
    method: "POST",
    body: formData,
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean; file: ProjectFileRecord }>
}


export type ConversationAttachmentRecord = {
  id: string
  conversation_id?: string | null
  filename: string
  file_type?: string | null
  content_length?: number
  created_at?: string | null
}

export async function uploadConversationAttachment(
  conversationId: string,
  file: File,
): Promise<{ ok: boolean; attachment: ConversationAttachmentRecord }> {
  const formData = new FormData()
  formData.append("file", file)

  const response = await authFetch(`${API_BASE_URL}/conversations/${conversationId}/attachments/upload`, {
    method: "POST",
    body: formData,
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean; attachment: ConversationAttachmentRecord }>
}


export async function getConversationAttachments(conversationId: string): Promise<ConversationAttachmentRecord[]> {
  if (!conversationId || conversationId === "__draft__") return []
  return fetchJson<ConversationAttachmentRecord[]>(`/conversations/${conversationId}/attachments`)
}

export async function deleteConversationAttachment(
  conversationId: string,
  attachmentId: string,
): Promise<{ ok: boolean }> {
  const response = await authFetch(`${API_BASE_URL}/conversations/${conversationId}/attachments/${attachmentId}`, {
    method: "DELETE",
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean }>
}

export type DraftAttachmentRecord = {
  id: string
  draft_session_id?: string | null
  filename: string
  file_type?: string | null
  content_length?: number
  created_at?: string | null
}

export async function uploadDraftAttachment(
  draftSessionId: string,
  file: File,
): Promise<{ ok: boolean; attachment: DraftAttachmentRecord }> {
  const formData = new FormData()
  formData.append("file", file)

  const response = await authFetch(`${API_BASE_URL}/conversations/draft-attachments/upload?draft_session_id=${encodeURIComponent(draftSessionId)}`, {
    method: "POST",
    body: formData,
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean; attachment: DraftAttachmentRecord }>
}

export async function getDraftAttachments(draftSessionId: string): Promise<DraftAttachmentRecord[]> {
  return fetchJson<DraftAttachmentRecord[]>(`/conversations/draft-attachments/${draftSessionId}`)
}

export async function deleteDraftAttachment(
  attachmentId: string,
): Promise<{ ok: boolean }> {
  const response = await authFetch(`${API_BASE_URL}/conversations/draft-attachments/${attachmentId}`, {
    method: "DELETE",
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean }>
}

export async function bindDraftAttachments(
  draftSessionId: string,
  conversationId: string,
): Promise<{ ok: boolean; attachments: ConversationAttachmentRecord[] }> {
  const response = await authFetch(`${API_BASE_URL}/conversations/draft-attachments/${draftSessionId}/bind/${conversationId}`, {
    method: "POST",
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean; attachments: ConversationAttachmentRecord[] }>
}


export async function deleteProjectFileRecord(id: string): Promise<{ ok: boolean }> {
  const response = await authFetch(`${API_BASE_URL}/project-files/${id}`, {
    method: "DELETE",
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean }>
}


export type MemoryRecord = {
  id: string
  content: string
  summary?: string | null
  heat?: number
  mood_score?: number
  locked?: boolean
  archived?: boolean
  archived_at?: string | null
  archive_reason?: string | null
  category?: string | null
  tags?: string[]
  project_id?: string | null
  source?: string | null
  source_id?: string | null
  scope?: string | null
  project_name?: string | null
  project_missing?: boolean
  activation_count?: number
  last_active?: string | null
  compressed_at?: string | null
  created_at?: string | null
  updated_at?: string | null
  content_updated_at?: string | null
}

export async function getMemories(projectId?: string | null, scope?: 'daily' | 'project' | 'all', archived = false): Promise<MemoryRecord[]> {
  const params = new URLSearchParams()
  params.set('limit', '510')
  params.set('archived', archived ? 'true' : 'false')
  if (projectId) {
    params.set('project_id', projectId)
    params.set('scope', 'project')
  } else {
    params.set('scope', scope ?? 'daily')
  }
  return fetchJson<MemoryRecord[]>(`/memories/?${params.toString()}`)
}

export async function createMemoryRecord(values: {
  content: string
  project_id?: string | null
  locked?: boolean
  source?: string
  category?: string | null
  tags?: string[]
}): Promise<MemoryRecord> {
  const response = await authFetch(`${API_BASE_URL}/memories/`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      content: values.content,
      project_id: values.project_id ?? null,
      locked: values.locked ?? false,
      source: values.source ?? "manual",
      category: values.category ?? null,
      tags: values.tags ?? [],
    }),
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<MemoryRecord>
}

export async function updateMemoryRecord(
  id: string,
  values: { content?: string; locked?: boolean; archived?: boolean; source?: string; category?: string | null; tags?: string[] },
): Promise<MemoryRecord> {
  const response = await authFetch(`${API_BASE_URL}/memories/${id}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(values),
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<MemoryRecord>
}

export async function deleteMemoryRecord(id: string): Promise<{ ok: boolean }> {
  const response = await authFetch(`${API_BASE_URL}/memories/${id}`, {
    method: "DELETE",
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean }>
}

export async function consolidateMemoryRecords(projectId?: string | null, deleteSources = false): Promise<{
  ok: boolean
  source_count: number
  created_count: number
  created_memories: string[]
  deleted_sources: boolean
}> {
  const response = await authFetch(`${API_BASE_URL}/memories/consolidate`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      project_id: projectId ?? null,
      limit: 14,
      max_heat: 1.0,
      delete_sources: deleteSources,
    }),
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<{
    ok: boolean
    source_count: number
    created_count: number
    created_memories: string[]
    deleted_sources: boolean
  }>
}


export type MessageRecord = {
  id: string
  conversation_id?: string | null
  role: "user" | "assistant" | "system" | "summary"
  content: string
  token_count?: number | null
  meta?: Record<string, unknown>
  created_at?: string | null
}

export async function getConversationMessages(
  conversationId: string,
  options: { collapse?: boolean } = {},
): Promise<MessageRecord[]> {
  if (!conversationId || conversationId === "__draft__") return []
  // collapse=1：长窗口减负，被压缩摘要覆盖的历史默认不下发，点展开时再走 getConversationMessageSegment 单独拉。
  const query = options.collapse ? "?collapse=1" : ""
  return fetchJson<MessageRecord[]>(`/conversations/${conversationId}/messages${query}`)
}

// 点击展开某条压缩分界时，单独拉取它折叠起来的那段历史消息。
export async function getConversationMessageSegment(
  conversationId: string,
  summaryId: string,
): Promise<MessageRecord[]> {
  if (!conversationId || conversationId === "__draft__") return []
  return fetchJson<MessageRecord[]>(`/conversations/${conversationId}/messages/segment?summary_id=${encodeURIComponent(summaryId)}`)
}

export type ReaderContext = {
  book_id: string
  chapter: number
  visible_start: number
  visible_end: number
  focused_annotation_id: string | null
}

export type ChatRequest = {
  message: string
  create_file?: boolean
  worth_remembering?: boolean
  force_web_search?: boolean
  attachment_ids?: string[]
  model?: string
  provider?: string
  enable_thinking?: boolean
  client_user_message_id?: string
  client_assistant_message_id?: string
  reader_context?: ReaderContext | null
}

export type EditRequest = {
  message: string
  attachment_ids?: string[]
  enable_thinking?: boolean
  create_file?: boolean
  client_assistant_message_id?: string
  reader_context?: ReaderContext | null
}

export type RegenRequest = {
  enable_thinking?: boolean
  create_file?: boolean
  client_assistant_message_id?: string
  reader_context?: ReaderContext | null
}

export type ChatStreamEvent =
  | { type: "reasoning"; text: string }
  | { type: "content"; text: string }
  | {
      type: "tool_status"
      tool?: string
      status?: "start" | "done" | "error"
      label?: string
      count?: number
      returned_count?: number
      round?: number
      message?: string
    }
  | {
      type: "choice_paused"
      message_id: string
      conversation_id: string
      choices: Array<{
        tool_call_id?: string | null
        question: string
        options: string[]
        multi: boolean
        answer?: string | null
      }>
    }
  | { type: "error"; message: string }
  | { type: "cancelled"; message: string }
  | {
      type: "done"
      response: string
      conversation_id: string
      message_id?: string
      title?: string | null
      summary?: string | null
      status?: Record<string, unknown>
    }

async function* readChatEventStream(response: Response): AsyncGenerator<ChatStreamEvent> {
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  if (!response.body) {
    throw new Error("Streaming response body is empty")
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    buffer += decoder.decode(value, { stream: true })
    const parts = buffer.split("\n\n")
    buffer = parts.pop() || ""

    for (const part of parts) {
      // SSE 允许一个事件携带多行 data:，按规范要拼接起来
      const data = part
        .split("\n")
        .filter((item) => item.trim().startsWith("data:"))
        .map((item) => item.replace(/^\s*data:\s?/, ""))
        .join("\n")
        .trim()

      if (!data || data === "[DONE]") continue

      // 单条事件坏了只跳过这一条，不要让整个流崩溃
      try {
        yield JSON.parse(data) as ChatStreamEvent
      } catch (error) {
        console.warn("[stream] skipped malformed event", error, data.slice(0, 200))
      }
    }
  }
}

export async function* sendChatMessageStream(
  conversationId: string,
  values: ChatRequest,
  signal?: AbortSignal,
  readerContext?: ReaderContext | null,
): AsyncGenerator<ChatStreamEvent> {
  const response = await authFetch(`${API_BASE_URL}/conversations/${conversationId}/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(readerContext === undefined ? values : { ...values, reader_context: readerContext }),
    signal,
  })

  yield* readChatEventStream(response)
}

export async function* resumeChoice(
  conversationId: string,
  messageId: string,
  answers: string[],
  signal?: AbortSignal,
): AsyncGenerator<ChatStreamEvent> {
  const response = await authFetch(
    `${API_BASE_URL}/conversations/${conversationId}/messages/${messageId}/resume-choice`,
    {
      method: "POST",
      signal,
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ answers }),
    },
  )

  yield* readChatEventStream(response)
}


export async function* regenerateAssistantStream(
  conversationId: string,
  messageId: string,
  values: RegenRequest = {},
  signal?: AbortSignal,
  readerContext?: ReaderContext | null,
): AsyncGenerator<ChatStreamEvent> {
  const response = await authFetch(`${API_BASE_URL}/conversations/${conversationId}/regenerate/stream`, {
    method: "POST",
    signal,
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(readerContext === undefined ? { message_id: messageId, ...values } : { message_id: messageId, ...values, reader_context: readerContext }),
  })

  yield* readChatEventStream(response)
}

// 生成文件的下载接口需要登录，聊天里的下载链接要带凭证去取再触发保存
export async function downloadGeneratedFile(url: string): Promise<Blob> {
  const response = await authFetch(url)
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }
  return response.blob()
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onloadend = () => {
      const result = String(reader.result || "")
      const comma = result.indexOf(",")
      resolve(comma >= 0 ? result.slice(comma + 1) : result)
    }
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
  })
}

function fileNameFromUrl(url: string, filename?: string): string {
  if (filename) return filename
  try {
    return decodeURIComponent(url.split("/").pop() || "file")
  } catch {
    return "file"
  }
}

// 统一的「拉取并保存文件」入口，三处下载按钮都走这里。
// 原生 App（Capacitor）：写入缓存后弹系统「分享 / 另存为」面板，让用户自己选保存位置。
//   —— 用 @capacitor/core 的 registerPlugin 调 Filesystem / Share 原生插件，
//      所以网页构建不需要装这两个包；插件在 APK 里编入后原生端才真正生效。
// 网页 / PWA：插入 DOM 触发下载 + 延迟 revoke —— 修复手机浏览器上「脱离 DOM 的 a.click()
// 不触发、且立刻 revoke 导致下载还没开始 blob 就失效」这两个点不动的老 bug。
export async function saveDownloadedFile(url: string, filename?: string): Promise<void> {
  const blob = await downloadGeneratedFile(url)
  const name = fileNameFromUrl(url, filename)

  try {
    const { Capacitor, registerPlugin } = await import("@capacitor/core")
    if (Capacitor.isNativePlatform()) {
      const Filesystem = registerPlugin<{
        writeFile(options: { path: string; data: string; directory?: string; recursive?: boolean }): Promise<{ uri: string }>
      }>("Filesystem")
      const Share = registerPlugin<{
        share(options: { title?: string; text?: string; url?: string; dialogTitle?: string }): Promise<unknown>
      }>("Share")
      const base64 = await blobToBase64(blob)
      // 先写进 App 缓存目录，拿到 file:// URI 再交给系统分享面板
      const written = await Filesystem.writeFile({ path: name, data: base64, directory: "CACHE", recursive: true })
      try {
        await Share.share({ title: name, url: written.uri, dialogTitle: "保存或分享文件" })
      } catch {
        // 用户取消分享面板 —— 文件已在缓存里，不算失败，静默忽略
      }
      return
    }
  } catch (err) {
    // 原生保存失败（比如插件还没编进 APK）→ 回退网页下载
    console.warn("native file save/share failed, fallback to web download", err)
  }

  const objectUrl = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = objectUrl
  a.download = name
  a.rel = "noopener"
  a.style.display = "none"
  document.body.appendChild(a)
  a.click()
  window.setTimeout(() => {
    URL.revokeObjectURL(objectUrl)
    a.remove()
  }, 4000)
}

export async function exportAllData(): Promise<Blob> {
  const response = await authFetch(`${API_BASE_URL}/admin/export`)
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }
  return response.blob()
}

export async function cancelConversationStream(conversationId: string): Promise<{ ok: boolean }> {
  if (!conversationId || conversationId === "__draft__") {
    return { ok: true }
  }

  const response = await authFetch(`${API_BASE_URL}/conversations/${conversationId}/chat/cancel`, {
    method: "POST",
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<{ ok: boolean }>
}

export async function* editUserMessageStream(
  conversationId: string,
  messageId: string,
  values: EditRequest,
  signal?: AbortSignal,
  readerContext?: ReaderContext | null,
): AsyncGenerator<ChatStreamEvent> {
  const response = await authFetch(`${API_BASE_URL}/conversations/${conversationId}/messages/${messageId}/edit/stream`, {
    method: "POST",
    signal,
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(readerContext === undefined ? values : { ...values, reader_context: readerContext }),
  })

  yield* readChatEventStream(response)
}

// ── Web Push ──────────────────────────────────────────────────────────────────

function urlBase64ToUint8Array(base64String: string): Uint8Array {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4)
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/')
  const raw = atob(base64)
  return new Uint8Array([...raw].map((c) => c.charCodeAt(0)))
}

export async function registerPushNotifications(): Promise<boolean> {
  try {
    if (!('serviceWorker' in navigator) || !('PushManager' in window)) return false

    const permission = await Notification.requestPermission()
    if (permission !== 'granted') return false

    const reg = await navigator.serviceWorker.register('/sw.js')
    await navigator.serviceWorker.ready

    const vapidRes = await authFetch(`${API_BASE_URL}/push/vapid-public-key`)
    if (!vapidRes.ok) return false
    const { public_key } = await vapidRes.json()

    // 先尝试直接订阅（已有同 key 订阅时会直接复用）；
    // 只有 key 变了导致订阅失败，才退订旧的重订，避免中途失败丢失订阅。
    const subscribeOptions = {
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(public_key).buffer as ArrayBuffer,
    }
    let sub: PushSubscription
    try {
      sub = await reg.pushManager.subscribe(subscribeOptions)
    } catch {
      const existing = await reg.pushManager.getSubscription()
      if (existing) await existing.unsubscribe()
      sub = await reg.pushManager.subscribe(subscribeOptions)
    }

    const subJson = sub.toJSON()
    const saveRes = await authFetch(`${API_BASE_URL}/push/subscribe`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        endpoint: sub.endpoint,
        p256dh: subJson.keys?.p256dh ?? '',
        auth: subJson.keys?.auth ?? '',
        user_agent: navigator.userAgent,
      }),
    })
    if (!saveRes.ok) {
      console.error('[push] backend rejected subscription', saveRes.status)
      return false
    }

    return true
  } catch (e) {
    console.error('[push] register failed', e)
    return false
  }
}

export async function unregisterPushNotifications(): Promise<void> {
  try {
    const reg = await navigator.serviceWorker.getRegistration('/sw.js')
    if (!reg) return
    const sub = await reg.pushManager.getSubscription()
    if (!sub) return
    await authFetch(`${API_BASE_URL}/push/unsubscribe`, {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        endpoint: sub.endpoint,
        p256dh: sub.toJSON().keys?.p256dh ?? '',
        auth: sub.toJSON().keys?.auth ?? '',
      }),
    })
    await sub.unsubscribe()
  } catch (e) {
    console.error('[push] unregister failed', e)
  }
}


export type MomentImageRecord = {
  url: string
  filename?: string
  content_type?: string
  description?: string
}

export type MomentCommentRecord = {
  id: string
  moment_id?: string | null
  role: 'user' | 'assistant' | 'system' | string
  author?: string | null
  content: string
  meta?: Record<string, unknown>
  created_at?: string | null
}

export type MomentRecord = {
  id: string
  content: string
  mood?: string | null
  mood_score?: number | null
  source_type?: string | null
  source_id?: string | null
  visibility?: string | null
  scope?: string | null
  project_id?: string | null
  meta?: Record<string, unknown>
  sources_used?: string[]
  archived?: boolean
  archived_at?: string | null
  archive_reason?: string | null
  locked?: boolean
  locked_at?: string | null
  comment_count?: number
  comments?: MomentCommentRecord[]
  created_at?: string | null
  updated_at?: string | null
}

export async function getMoments(options: {
  limit?: number
  scope?: 'daily' | 'project' | 'reading' | 'writing' | 'system'
  projectId?: string | null
  includeComments?: boolean
  sourceType?: 'manual' | 'proactive' | string | null
  archived?: boolean
  query?: string
} = {}): Promise<MomentRecord[]> {
  const params = new URLSearchParams()
  params.set("limit", String(options.limit ?? 200))
  params.set("archived", options.archived ? "true" : "false")
  if (options.scope) params.set("scope", options.scope)
  if (options.projectId) params.set("project_id", options.projectId)
  if (options.includeComments) params.set("include_comments", "true")
  if (options.sourceType) params.set("source_type", options.sourceType)
  if (options.query) params.set("query", options.query)
  return fetchJson<MomentRecord[]>(`/moments/?${params.toString()}`)
}

export async function getMomentRecord(momentId: string): Promise<MomentRecord> {
  return fetchJson<MomentRecord>(`/moments/${momentId}`)
}

export async function uploadMomentImage(file: File): Promise<{ ok: boolean; image: MomentImageRecord }> {
  const formData = new FormData()
  formData.append("file", file)

  const response = await authFetch(`${API_BASE_URL}/moments/upload-image`, {
    method: "POST",
    body: formData,
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<{ ok: boolean; image: MomentImageRecord }>
}

export async function createMomentRecord(values: {
  content: string
  visibility?: string
  scope?: string
  project_id?: string | null
  source_type?: string
  sources_used?: string[]
  meta?: Record<string, unknown>
}): Promise<MomentRecord> {
  const response = await authFetch(`${API_BASE_URL}/moments/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(values),
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<MomentRecord>
}

export async function updateMomentRecord(momentId: string, values: {
  locked?: boolean
}): Promise<MomentRecord> {
  const response = await authFetch(`${API_BASE_URL}/moments/${momentId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(values),
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<MomentRecord>
}

export async function deleteMomentRecord(momentId: string): Promise<void> {
  const response = await authFetch(`${API_BASE_URL}/moments/${momentId}`, { method: "DELETE" })
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }
}

export async function replyToMoment(momentId: string, content: string): Promise<{
  user_comment?: MomentCommentRecord | null
  assistant_comment: MomentCommentRecord
}> {
  const response = await authFetch(`${API_BASE_URL}/moments/${momentId}/reply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<{
    user_comment?: MomentCommentRecord | null
    assistant_comment: MomentCommentRecord
  }>
}

const setupCapacitorNativeUi = async () => {
  if (typeof window === "undefined") return

  const origin = window.location.origin
  const isCapacitor =
    origin.startsWith("capacitor://") ||
    origin === "http://localhost" ||
    origin === "https://localhost"

  if (!isCapacitor) return

  document.documentElement.classList.add("capacitor-app")

  try {
    const [{ Keyboard, KeyboardResize }, { StatusBar, Style }] = await Promise.all([
      import("@capacitor/keyboard"),
      import("@capacitor/status-bar"),
    ])

    await Keyboard.setResizeMode({ mode: KeyboardResize.Body }).catch(() => {})

    const setKeyboardInset = (height = 0) => {
      document.documentElement.style.setProperty("--capacitor-keyboard-height", `${Math.max(0, height)}px`)
    }

    setKeyboardInset(0)
    Keyboard.addListener("keyboardWillShow", (info) => setKeyboardInset(info.keyboardHeight || 0)).catch(() => {})
    Keyboard.addListener("keyboardDidShow", (info) => setKeyboardInset(info.keyboardHeight || 0)).catch(() => {})
    Keyboard.addListener("keyboardWillHide", () => setKeyboardInset(0)).catch(() => {})
    Keyboard.addListener("keyboardDidHide", () => setKeyboardInset(0)).catch(() => {})

    const syncStatusBar = async () => {
      const theme = document.documentElement.getAttribute("data-theme") || ""
      const isDark = theme === "dark"
      const color = isDark ? "#1C1B1A" : theme === "work" ? "#f8f9fa" : theme === "custom" ? "#edf0f2" : "#fbfaf7"
      await StatusBar.setBackgroundColor({ color }).catch(() => {})
      await StatusBar.setStyle({ style: isDark ? Style.Dark : Style.Light }).catch(() => {})

      const androidThemeBridge = (window as unknown as { AndroidThemeBridge?: { setTheme?: (theme: string) => void } }).AndroidThemeBridge
      androidThemeBridge?.setTheme?.(theme)
    }

    await syncStatusBar()

    new MutationObserver(syncStatusBar).observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    })
  } catch (error) {
    console.warn("Capacitor native UI setup skipped", error)
  }
}

void setupCapacitorNativeUi()


export async function uploadBackgroundImage(file: File): Promise<{ url: string }> {
  const formData = new FormData()
  formData.append("file", file)

  const response = await authFetch(`${API_BASE_URL}/admin/background-image`, {
    method: "POST",
    body: formData,
  })

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const payload = await response.json()
      if (payload?.detail) detail = String(payload.detail)
    } catch { /* ignore */ }
    throw new Error(detail)
  }

  return response.json() as Promise<{ url: string }>
}

// Artifact 画布 阶段4a：会话内 artifact 列表 + 用户手动保存新版本
export interface ArtifactRecord {
  artifact_id: string
  conversation_id: string
  filename: string
  base_name: string
  extension: string
  version: number
  current_version: number
  stored_filename: string
  download_url: string
  word_count: number
  line_count: number
  size_bytes: number
  created_by: 'ai' | 'user'
  created_at: string | null
  updated_at: string | null
}

export async function listConversationArtifacts(conversationId: string): Promise<ArtifactRecord[]> {
  const response = await authFetch(`${API_BASE_URL}/conversations/${conversationId}/artifacts`)
  if (!response.ok) throw new Error(`listConversationArtifacts failed: ${response.status}`)
  const data = await response.json()
  return (data.items || []) as ArtifactRecord[]
}

export async function saveArtifactVersion(artifactId: string, content: string): Promise<ArtifactRecord> {
  const response = await authFetch(`${API_BASE_URL}/artifacts/${artifactId}/versions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content }),
  })
  if (!response.ok) {
    const text = await response.text().catch(() => '')
    throw new Error(`saveArtifactVersion failed: ${response.status} ${text}`)
  }
  return response.json() as Promise<ArtifactRecord>
}

export async function syncArtifactToProject(artifactId: string): Promise<{ ok: boolean; artifact_id: string; project_id: string; version: number }> {
  const response = await authFetch(`${API_BASE_URL}/artifacts/${artifactId}/sync-to-project`, { method: 'POST' })
  if (!response.ok) {
    const text = await response.text().catch(() => '')
    throw new Error(`syncArtifactToProject failed: ${response.status} ${text}`)
  }
  return response.json()
}

// ─── Co-reading books (reader) ──────────────────────────────────────
export interface BookRecord {
  book_id: string
  title: string
  author: string | null
  format: string
  tags: string[]
  pinned: boolean
  total_chapters: number
  current_chapter: number
  max_progress?: number    // 0.0 ~ 1.0 全书最深阅读进度，只增不减
  footnotes?: Record<string, { visible: string; text: string }>
  annotation_count: number
  created_at?: string | null
  updated_at?: string | null
  last_offset?: number | null
  latest_ai_note?: string | null

}

export interface BookCategory {
  name: string
  count: number
}

export interface ChapterMeta {
  index: number
  title: string | null
  char_count: number
}

export interface ChapterContent {
  book_id: string
  book_title: string
  index: number
  title: string | null
  content: string
  char_count: number
  total_chapters: number
  has_prev: boolean
  has_next: boolean
}

export async function listBooks(): Promise<BookRecord[]> {
  const response = await authFetch(`${API_BASE_URL}/books`, { method: 'GET' })
  if (!response.ok) throw new Error('failed to list books')
  const data = await response.json()
  return (data.items || []) as BookRecord[]
}

export async function getBook(bookId: string): Promise<{ book: BookRecord; chapters: ChapterMeta[] }> {
  const response = await authFetch(`${API_BASE_URL}/books/${bookId}`, { method: 'GET' })
  if (!response.ok) throw new Error('failed to get book')
  const data = await response.json()
  return { book: data.book as BookRecord, chapters: (data.chapters || []) as ChapterMeta[] }
}

export async function getChapter(bookId: string, index: number): Promise<ChapterContent> {
  const response = await authFetch(`${API_BASE_URL}/books/${bookId}/chapters/${index}`, { method: 'GET' })
  if (!response.ok) throw new Error('failed to get chapter')
  return (await response.json()) as ChapterContent
}

export async function updateBook(
  bookId: string,
  patch: Partial<{ title: string; author: string; tags: string[]; pinned: boolean; current_chapter: number; last_offset: number; max_progress: number }>,
): Promise<BookRecord> {
  const response = await authFetch(`${API_BASE_URL}/books/${bookId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })
  if (!response.ok) throw new Error('failed to update book')
  const data = await response.json()
  return data.book as BookRecord
}

export async function uploadBook(
  file: File,
  meta?: { title?: string; author?: string; tags?: string },
): Promise<{ book_id: string; title: string; chapters: number }> {
  const form = new FormData()
  form.append('file', file)
  if (meta?.title) form.append('title', meta.title)
  if (meta?.author) form.append('author', meta.author)
  if (meta?.tags) form.append('tags', meta.tags)
  const response = await authFetch(`${API_BASE_URL}/books/upload`, { method: 'POST', body: form })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.detail || 'upload failed')
  }
  return await response.json()
}

export async function deleteBook(bookId: string): Promise<void> {
  const response = await authFetch(`${API_BASE_URL}/books/${bookId}`, { method: 'DELETE' })
  if (!response.ok) throw new Error('failed to delete book')
}

export async function triggerPreread(bookId: string, chapter: number): Promise<void> {
  await authFetch(`${API_BASE_URL}/books/${bookId}/preread?chapter=${chapter}`, { method: 'POST' }).catch(() => {})
}

export async function listBookCategories(): Promise<BookCategory[]> {
  const response = await authFetch(`${API_BASE_URL}/books/categories/all`, { method: 'GET' })
  if (!response.ok) throw new Error('failed to list categories')
  const data = await response.json()
  return (data.items || []) as BookCategory[]
}

export async function createBookCategory(name: string): Promise<void> {
  const response = await authFetch(`${API_BASE_URL}/books/categories`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.detail || 'failed to create category')
  }
}

export async function deleteBookCategory(name: string): Promise<void> {
  const response = await authFetch(`${API_BASE_URL}/books/categories/${encodeURIComponent(name)}`, { method: 'DELETE' })
  if (!response.ok) throw new Error('failed to delete category')
}

export async function renameBookCategory(oldName: string, newName: string): Promise<void> {
  const response = await authFetch(`${API_BASE_URL}/books/categories/${encodeURIComponent(oldName)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ new_name: newName }),
  })
  if (!response.ok) throw new Error('failed to rename category')
}



// ─── Co-reading annotations (highlights + inline thread) ────────────
export interface AnnotationRecord {
  annotation_id: string
  book_id: string
  chapter_index: number
  anchor_text: string
  start_offset: number | null
  end_offset: number | null
  note: string | null
  source: string
  comment_count: number
  created_at?: string | null
  updated_at?: string | null
}

export interface AnnotationCommentRecord {
  comment_id: string
  annotation_id: string
  role: string
  author: string | null
  content: string
  created_at?: string | null
}

export async function listAnnotations(bookId: string, chapter?: number): Promise<AnnotationRecord[]> {
  const q = chapter === undefined ? '' : `&chapter=${chapter}`
  const response = await authFetch(`${API_BASE_URL}/annotations?book_id=${bookId}${q}`, { method: 'GET' })
  if (!response.ok) throw new Error('failed to list annotations')
  const data = await response.json()
  return (data.items || []) as AnnotationRecord[]
}

export async function createAnnotation(input: {
  book_id: string
  chapter_index: number
  anchor_text: string
  start_offset?: number | null
  end_offset?: number | null
  note?: string | null
}): Promise<AnnotationRecord> {
  const response = await authFetch(`${API_BASE_URL}/annotations`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  })
  if (!response.ok) {
    const err = await response.json().catch(() => ({}))
    throw new Error(err.detail || 'failed to create annotation')
  }
  const data = await response.json()
  return data.item as AnnotationRecord
}

export async function deleteAnnotation(annotationId: string): Promise<void> {
  const response = await authFetch(`${API_BASE_URL}/annotations/${annotationId}`, { method: 'DELETE' })
  if (!response.ok) throw new Error('failed to delete annotation')
}

export async function listAnnotationComments(
  annotationId: string,
): Promise<{ annotation: AnnotationRecord; items: AnnotationCommentRecord[] }> {
  const response = await authFetch(`${API_BASE_URL}/annotations/${annotationId}/comments`, { method: 'GET' })
  if (!response.ok) throw new Error('failed to list comments')
  const data = await response.json()
  return { annotation: data.annotation as AnnotationRecord, items: (data.items || []) as AnnotationCommentRecord[] }
}

export async function addAnnotationComment(
  annotationId: string,
  content: string,
): Promise<{ items: AnnotationCommentRecord[]; reply_error: string | null }> {
  const response = await authFetch(`${API_BASE_URL}/annotations/${annotationId}/comments`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content }),
  })
  if (!response.ok) throw new Error('failed to add comment')
  const data = await response.json()
  return { items: (data.items || []) as AnnotationCommentRecord[], reply_error: data.reply_error ?? null }
}
