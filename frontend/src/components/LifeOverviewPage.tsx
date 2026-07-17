import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ChevronRight,
  CloudSun,
  Smartphone,
  UnlockKeyhole,
} from 'lucide-react'
import {
  getDailySignal,
  getDiaryEntries,
  type DailySignalRecord,
  type DiaryRecord,
  type MomentImageRecord,
  type MomentRecord,
} from '../api'
import './LifeOverviewPage.css'

const BEIJING_TIME_ZONE = 'Asia/Shanghai'

const beijingDateString = () => {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: BEIJING_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date())
  const value = Object.fromEntries(parts.map((part) => [part.type, part.value]))
  return `${value.year}-${value.month}-${value.day}`
}

const asRecord = (value: unknown): Record<string, unknown> =>
  value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}

const numberValue = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null

const formatMinutes = (minutes: number) => {
  const rounded = Math.max(0, Math.round(minutes))
  const hours = Math.floor(rounded / 60)
  const remainder = rounded % 60
  if (hours === 0) return `${remainder}m`
  if (remainder === 0) return `${hours}h`
  return `${hours}h ${remainder}m`
}

const getMomentImages = (moment: MomentRecord): MomentImageRecord[] => {
  const images = moment.meta?.images
  return Array.isArray(images)
    ? images.filter((item): item is MomentImageRecord => Boolean(item && typeof item === 'object' && 'url' in item))
    : []
}

let signalCache: { date: string; data: DailySignalRecord | null } | null = null
let diaryCache: DiaryRecord[] = []

const diaryDateKey = (entry: DiaryRecord) => {
  const value = entry.period_start || entry.date || entry.period_end
  if (!value) return ''
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value.slice(0, 10)
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: BEIJING_TIME_ZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(parsed)
  const year = parts.find((part) => part.type === 'year')?.value
  const month = parts.find((part) => part.type === 'month')?.value
  const day = parts.find((part) => part.type === 'day')?.value
  return year && month && day ? `${year}-${month}-${day}` : value.slice(0, 10)
}

type LifeOverviewPageProps = {
  moments: MomentRecord[]
  momentsReady: boolean
  diaryVersion?: string | null
  onOpenMoments: () => void
  onOpenCalendar: (date?: string) => void
  onOpenConsole: () => void
}

export default function LifeOverviewPage({
  moments,
  momentsReady,
  diaryVersion = null,
  onOpenMoments,
  onOpenCalendar,
  onOpenConsole,
}: LifeOverviewPageProps) {
  const today = useMemo(beijingDateString, [])
  const [signal, setSignal] = useState<DailySignalRecord | null>(() =>
    signalCache?.date === today ? signalCache.data : null,
  )
  const [signalLoading, setSignalLoading] = useState(() => signalCache?.date !== today)
  const [diaryEntries, setDiaryEntries] = useState<DiaryRecord[]>(() => diaryCache)
  const [diaryLoading, setDiaryLoading] = useState(() => diaryCache.length === 0)

  const loadSignal = useCallback(async () => {
    const hasCache = signalCache?.date === today
    if (!hasCache) setSignalLoading(true)
    try {
      const data = await getDailySignal(today)
      signalCache = { date: today, data }
      setSignal(data)
    } catch {
      // silent
    } finally {
      if (!hasCache) setSignalLoading(false)
    }
  }, [today])

  const loadDiary = useCallback(async () => {
    const hasCache = diaryCache.length > 0
    if (!hasCache) setDiaryLoading(true)
    try {
      const entries = await getDiaryEntries('daily', 180)
      diaryCache = entries
      setDiaryEntries(entries)
    } catch {
      // silent
    } finally {
      if (!hasCache) setDiaryLoading(false)
    }
  }, [])

  useEffect(() => { void loadSignal() }, [loadSignal])
  useEffect(() => { void loadDiary() }, [loadDiary])
  const lastDiaryVersionRef = useRef<string | null>(diaryVersion)
  useEffect(() => {
    if (diaryVersion === lastDiaryVersionRef.current) return
    lastDiaryVersionRef.current = diaryVersion
    void loadDiary()
  }, [diaryVersion, loadDiary])

  const weather = asRecord(signal?.weather)
  const weatherCurrent = asRecord(weather.current)
  const weatherLocation = asRecord(weather.location)
  const temperature = numberValue(weatherCurrent.temperature_c)

  const diaryEntriesByDate = useMemo(() => {
    const byDate = new Map<string, DiaryRecord>()
    diaryEntries.forEach((entry) => {
      const key = diaryDateKey(entry)
      if (key && !byDate.has(key)) byDate.set(key, entry)
    })
    return byDate
  }, [diaryEntries])
  const latestDiaryDate = useMemo(
    () => [...diaryEntriesByDate.keys()].sort().pop() || '',
    [diaryEntriesByDate],
  )
  const latestDiary = latestDiaryDate ? diaryEntriesByDate.get(latestDiaryDate) || null : null
  const weekAnchorDate = new Date(`${latestDiaryDate || today}T12:00:00+08:00`)
  const weekStart = new Date(weekAnchorDate)
  weekStart.setDate(weekStart.getDate() - ((weekStart.getDay() + 6) % 7))
  const week = Array.from({ length: 7 }, (_, index) => {
    const date = new Date(weekStart)
    date.setDate(weekStart.getDate() + index)
    return {
      key: `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`,
      day: date.getDate(),
      weekday: ['M', 'T', 'W', 'T', 'F', 'S', 'S'][index],
    }
  })

  const guide = signal?.clothing_guide?.trim() || ''
  const visibleMoments = useMemo(() => moments.filter((moment) => !moment.archived).slice(0, 2), [moments])
  const openLatestDiary = () => onOpenCalendar(latestDiaryDate || undefined)
  const lifeLoading = signalLoading || diaryLoading || !momentsReady

  const openOnKey = (fn: () => void) => (event: React.KeyboardEvent) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      fn()
    }
  }

  const renderMomentPreview = (moment: MomentRecord) => {
    const isUserMoment = moment.source_type === 'manual'
    const sourceLabel = isUserMoment ? 'manual' : (moment.scope === 'project' ? 'project' : 'daily')
    const comments = (moment.comments || []).slice(0, 2)
    const images = getMomentImages(moment)
    return (
      <div className="moment-card-wrap life-overview-moment-card-wrap" key={moment.id}>
        <article className="moment-card life-overview-card">
          <div className="moment-card-head">
            <div className="moment-profile">
              <div className={`moment-avatar ${isUserMoment ? 'user' : 'sora'}`} aria-hidden="true" />
              <div className="moment-author-block">
                <strong>{isUserMoment ? 'Me' : 'Sora'}</strong>
                <span className="moment-source-pill">{sourceLabel}</span>
              </div>
            </div>
          </div>
          <div className="moment-content-wrap">
            <p className="moment-content moment-content-text">{moment.content}</p>
          </div>
          {images.length > 0 && (
            <div className="moment-image-grid">
              {images.map((image) => (
                <img key={image.url} src={image.url} alt={image.filename || 'Moment image'} loading="lazy" />
              ))}
            </div>
          )}
          {comments.length > 0 && (
            <div className="moment-comments">
              {comments.map((comment) => (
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
            </div>
          )}
        </article>
      </div>
    )
  }

  return (
    <section className="life-overview memory-view" aria-label="Life overview">
      <div className="memory-panel life-overview-panel">
        <header className="memory-page-head life-overview-head">
          <div className="page-title-lockup memory-title-lockup">
            <h1>Life</h1>
            <p><span>Console, Moment and Diary</span></p>
          </div>
        </header>

        {lifeLoading ? (
          <div className="memory-list life-overview-loading-list">
            <div className="memory-empty">Loading Life...</div>
          </div>
        ) : (
          <>
        <section className="life-overview-section">
          <span className="life-overview-section-label">Console</span>
          <div
            className="moment-card life-overview-card"
            role="button"
            tabIndex={0}
            onClick={onOpenConsole}
            onKeyDown={openOnKey(onOpenConsole)}
            aria-label="Open Console"
          >
          <div className="life-overview-weather">
            <span className="life-overview-weather-icon"><CloudSun size={20} /></span>
            <div className="life-overview-weather-info">
              <span className="life-overview-weather-location">{String(weatherLocation.label || 'Current location')}</span>
              <strong className="life-overview-weather-temp">
                {temperature != null ? `${Math.round(temperature)}°` : '--'}
                <em>{String(weather.condition || '')}</em>
              </strong>
              <small className="life-overview-weather-guide">
                {guide || (signalLoading ? 'Loading weather...' : 'Weather not synced yet')}
              </small>
            </div>
          </div>
          <div className="life-overview-metrics">
            <div className="life-overview-metric">
              <span className="life-overview-metric-icon"><Smartphone size={15} /></span>
              <div><small>Screen time</small><strong>{formatMinutes(signal?.screen_time_minutes || 0)}</strong></div>
            </div>
            <div className="life-overview-metric">
              <span className="life-overview-metric-icon"><UnlockKeyhole size={15} /></span>
              <div><small>Unlocks</small><strong>{signal?.pickup_count || 0}</strong></div>
            </div>
          </div>
          </div>
        </section>

        <section className="life-overview-section">
          <span className="life-overview-section-label">Moment</span>
          <div
            className="life-overview-moments"
            role="button"
            tabIndex={0}
            onClick={onOpenMoments}
            onKeyDown={openOnKey(onOpenMoments)}
            aria-label="Open Moments"
          >
            {visibleMoments.length === 0 ? (
              <div className="moment-card life-overview-card"><div className="life-overview-empty">No moments yet.</div></div>
            ) : (
              <div className="life-overview-moments-grid">
                {visibleMoments.map(renderMomentPreview)}
              </div>
            )}
          </div>
        </section>

        <section className="life-overview-section">
          <span className="life-overview-section-label">Diary</span>
          <div
            className="moment-card life-overview-card life-overview-calendar-card"
            role="button"
            tabIndex={0}
            onClick={openLatestDiary}
            onKeyDown={openOnKey(openLatestDiary)}
            aria-label="Open Diary"
          >
          <div className="console-page-actions life-overview-week-actions">
            <div className="console-week-picker" aria-label="Life week overview">
              {week.map((day) => (
                <button
                  key={day.key}
                  type="button"
                  className={[
                    day.key === latestDiaryDate ? 'active' : '',
                    diaryEntriesByDate.has(day.key) ? 'has-data' : '',
                  ].filter(Boolean).join(' ')}
                  onClick={(event) => { event.stopPropagation(); onOpenCalendar(day.key) }}
                >
                  <small>{day.weekday}</small><span>{day.day}</span>
                </button>
              ))}
              <button
                type="button"
                className="console-open-calendar"
                onClick={(event) => { event.stopPropagation(); openLatestDiary() }}
                aria-label="Open diary"
              >
                <ChevronRight size={16} />
              </button>
            </div>
          </div>
          <div className="life-overview-diary-label">diary</div>
          <div className="life-overview-latest-diary">
            {latestDiary?.title ? (
              <h3>{latestDiary.title}</h3>
            ) : (
              <small>No diary yet</small>
            )}
          </div>
          </div>
        </section>
          </>
        )}
      </div>
    </section>
  )
}
