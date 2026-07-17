import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Activity,
  ChevronLeft,
  ChevronRight,
  CloudSun,
  Footprints,
  RefreshCw,
  Smartphone,
  UnlockKeyhole,
} from 'lucide-react'
import {
  getChatHeatmap,
  getDailySignal,
  getDailySignalRange,
  syncDailySignal,
  type ChatHeatmapRecord,
  type DailySignalRecord,
  type NativeDailySignalPayload,
} from '../api'
import './ConsolePage.css'

const BEIJING_TIME_ZONE = 'Asia/Shanghai'

type SoraSignalsNative = {
  collectToday: () => string
  openUsageAccessSettings: () => void
  requestLocationPermission: () => void
  requestHealthPermissions: () => void
}

const nativeSignals = () => (window as Window & { SoraSignals?: SoraSignalsNative }).SoraSignals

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
    ? value as Record<string, unknown>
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

const formatSeconds = (seconds: number) => formatMinutes(seconds / 60)

const formatCollectedAt = (value?: string | null) => {
  if (!value) return 'Not synced yet'
  const timestamp = Date.parse(value)
  if (!Number.isFinite(timestamp)) return 'Not synced yet'
  return new Intl.DateTimeFormat('en-US', {
    timeZone: BEIJING_TIME_ZONE,
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(timestamp))
}

const heatLevel = (value: number, max: number) => {
  if (value <= 0 || max <= 0) return 0
  const ratio = value / max
  if (ratio <= 0.2) return 1
  if (ratio <= 0.45) return 2
  if (ratio <= 0.7) return 3
  return 4
}

type TrendField = 'step_count' | 'screen_time_minutes'

const shiftDate = (value: string, days: number) => {
  const date = new Date(`${value}T12:00:00+08:00`)
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}

const weekdayLabel = (value?: string) => value
  ? new Intl.DateTimeFormat('en-US', { weekday: 'narrow', timeZone: 'UTC' }).format(new Date(`${value}T12:00:00Z`))
  : ''

function MetricPairCard({
  mainLabel,
  mainValue,
  icon,
  field,
  signals,
  selectedDate,
  secondaryLabel,
  secondaryValue,
  secondaryIcon,
  secondaryFirst = false,
}: {
  mainLabel: string
  mainValue: string
  icon: React.ReactNode
  field: TrendField
  signals: DailySignalRecord[]
  selectedDate: string
  secondaryLabel: string
  secondaryValue?: string | null
  secondaryIcon: React.ReactNode
  secondaryFirst?: boolean
}) {
  const values = signals.map((item) => Number(item[field] || 0))
  const max = Math.max(1, ...values)
  return (
    <article className={`console-pair-card ${secondaryFirst ? 'secondary-first' : ''}`}>
      {secondaryValue != null && (
        <div className="console-pair-secondary-value console-card">
          <span className="console-metric-icon">{secondaryIcon}</span>
          <div><span>{secondaryLabel}</span><strong>{secondaryValue}</strong></div>
        </div>
      )}
      <div className="console-pair-main console-card">
        <div className="console-pair-main-value">
          <span className="console-metric-icon">{icon}</span>
          <div><span>{mainLabel}</span><strong>{mainValue}</strong></div>
        </div>
        {secondaryValue != null && (
          <div className="console-pair-secondary-mobile">
            <span className="console-metric-icon">{secondaryIcon}</span>
            <div><span>{secondaryLabel}</span><strong>{secondaryValue}</strong></div>
          </div>
        )}
        <div className="console-seven-day-chart" aria-label={`${mainLabel} seven-day comparison`}>
          {values.map((amount, index) => (
            <div className="console-day-column" key={`${field}-${signals[index]?.date || index}`} title={`${signals[index]?.date || ''}: ${amount}`}>
              <span className={signals[index]?.date === selectedDate ? 'today' : ''} style={{ height: `${amount > 0 ? Math.max(14, amount / max * 100) : 4}%` }} />
              <small>{weekdayLabel(signals[index]?.date)}</small>
            </div>
          ))}
        </div>
      </div>
    </article>
  )
}

const signalCacheByDate: Record<string, DailySignalRecord | null> = {}
const heatmapCacheByMonth: Record<string, ChatHeatmapRecord> = {}
const trendsCacheByDate: Record<string, DailySignalRecord[]> = {}

export default function ConsolePage() {
  const today = useMemo(beijingDateString, [])
  const initialDate = useMemo(() => new Date(`${today}T12:00:00+08:00`), [today])
  const [selectedDate, setSelectedDate] = useState(today)
  const [signal, setSignal] = useState<DailySignalRecord | null>(() => signalCacheByDate[today] ?? null)
  const [signalLoading, setSignalLoading] = useState(() => !(today in signalCacheByDate))
  const [signalError, setSignalError] = useState('')
  const [nativeSyncing, setNativeSyncing] = useState(false)
  const [nativeNotice, setNativeNotice] = useState('')
  const [nativePermissions, setNativePermissions] = useState({ usage: true, location: true, health: true })
  const [heatmap, setHeatmap] = useState<ChatHeatmapRecord | null>(() => heatmapCacheByMonth[`${initialDate.getFullYear()}-${initialDate.getMonth() + 1}`] ?? null)
  const [heatmapLoading, setHeatmapLoading] = useState(() => !(`${initialDate.getFullYear()}-${initialDate.getMonth() + 1}` in heatmapCacheByMonth))
  const [heatmapError, setHeatmapError] = useState('')
  const [heatmapYear, setHeatmapYear] = useState(initialDate.getFullYear())
  const [heatmapMonth, setHeatmapMonth] = useState(initialDate.getMonth() + 1)
  const [trendSignals, setTrendSignals] = useState<DailySignalRecord[]>(() => trendsCacheByDate[today] ?? [])
  const [calendarOpen, setCalendarOpen] = useState(false)
  const [calendarYear, setCalendarYear] = useState(initialDate.getFullYear())
  const [calendarMonth, setCalendarMonth] = useState(initialDate.getMonth())
  const [selectedHeatDate, setSelectedHeatDate] = useState('')
  const [firstLoadDone, setFirstLoadDone] = useState(false)

  const loadSignal = useCallback(async () => {
    const hasCache = selectedDate in signalCacheByDate
    if (hasCache) setSignal(signalCacheByDate[selectedDate])
    else setSignalLoading(true)
    setSignalError('')
    try {
      const data = await getDailySignal(selectedDate)
      signalCacheByDate[selectedDate] = data
      setSignal(data)
    } catch (error) {
      setSignalError(error instanceof Error ? error.message : 'Could not load console data')
    } finally {
      if (!hasCache) setSignalLoading(false)
    }
  }, [selectedDate])

  const loadHeatmap = useCallback(async () => {
    const monthKey = `${heatmapYear}-${heatmapMonth}`
    const hasCache = monthKey in heatmapCacheByMonth
    if (hasCache) setHeatmap(heatmapCacheByMonth[monthKey])
    else setHeatmapLoading(true)
    setHeatmapError('')
    try {
      const data = await getChatHeatmap(heatmapYear, heatmapMonth)
      heatmapCacheByMonth[monthKey] = data
      setHeatmap(data)
    } catch (error) {
      setHeatmapError(error instanceof Error ? error.message : 'Could not load chat activity')
    } finally {
      if (!hasCache) setHeatmapLoading(false)
    }
  }, [heatmapMonth, heatmapYear])

  const loadTrends = useCallback(async () => {
    try {
      const selected = new Date(`${selectedDate}T12:00:00+08:00`)
      const start = shiftDate(selectedDate, -((selected.getUTCDay() + 6) % 7))
      const end = shiftDate(start, 6)
      const received = await getDailySignalRange(start, end)
      const byDate = new Map(received.map((item) => [item.date, item]))
      const week = Array.from({ length: 7 }, (_, index) => {
        const date = shiftDate(start, index)
        return byDate.get(date) || { id: date, date, app_usage: [], weather: {}, raw_payload: {} }
      })
      trendsCacheByDate[selectedDate] = week
      setTrendSignals(week)
    } catch {
      setTrendSignals([])
    }
  }, [selectedDate])

  const syncFromPhone = useCallback(async () => {
    const bridge = nativeSignals()
    if (!bridge || selectedDate !== today) return false
    setNativeSyncing(true)
    setNativeNotice('')
    try {
      const native = JSON.parse(bridge.collectToday()) as NativeDailySignalPayload & {
        usage_permission_granted?: boolean
        location_permission_granted?: boolean
        health_connect_available?: boolean
        health_permission_granted?: boolean
        health_error?: string
      }
      const permissions = {
        usage: native.usage_permission_granted !== false,
        location: native.location_permission_granted !== false,
        health: native.health_connect_available !== true || native.health_permission_granted !== false,
      }
      setNativePermissions(permissions)
      const {
        usage_permission_granted: _usage,
        location_permission_granted: _location,
        health_connect_available: _healthAvailable,
        health_permission_granted: _healthPermission,
        health_error: _healthError,
        ...payload
      } = native
      const synced = await syncDailySignal(payload)
      signalCacheByDate[selectedDate] = synced
      setSignal(synced)
      await loadTrends()
      setNativeNotice(permissions.usage ? '' : 'Usage access is needed to collect screen time')
      return true
    } catch (error) {
      setNativeNotice(error instanceof Error ? `Phone sync failed: ${error.message}` : 'Phone sync failed')
      return false
    } finally {
      setNativeSyncing(false)
    }
  }, [loadTrends, selectedDate, today])

  useEffect(() => { void loadSignal() }, [loadSignal])
  useEffect(() => { void loadHeatmap() }, [loadHeatmap])
  useEffect(() => { void loadTrends() }, [loadTrends])
  useEffect(() => { void syncFromPhone() }, [syncFromPhone])
  useEffect(() => {
    if (!signalLoading && !heatmapLoading) setFirstLoadDone(true)
  }, [signalLoading, heatmapLoading])
  useEffect(() => {
    if (!selectedHeatDate) return
    const closeOutside = (event: PointerEvent) => {
      const target = event.target
      if (target instanceof Element && (target.closest('.console-heat-tooltip') || target.closest('.console-heatmap-day'))) return
      setSelectedHeatDate('')
    }
    document.addEventListener('pointerdown', closeOutside)
    return () => document.removeEventListener('pointerdown', closeOutside)
  }, [selectedHeatDate])

  const weather = asRecord(signal?.weather)
  const weatherCurrent = asRecord(weather.current)
  const weatherDaily = asRecord(weather.daily)
  const weatherLocation = asRecord(weather.location)
  const temperature = numberValue(weatherCurrent.temperature_c)
  const apparentTemperature = numberValue(weatherCurrent.apparent_temperature_c)
  const highTemperature = numberValue(weatherDaily.temperature_max_c)
  const lowTemperature = numberValue(weatherDaily.temperature_min_c)
  const humidity = numberValue(weatherCurrent.relative_humidity_percent)
  const windSpeed = numberValue(weatherCurrent.wind_speed_kmh)

  const selectedDateObject = new Date(`${selectedDate}T12:00:00+08:00`)
  const selectedWeekStart = new Date(selectedDateObject)
  selectedWeekStart.setDate(selectedWeekStart.getDate() - ((selectedWeekStart.getDay() + 6) % 7))
  const selectedWeek = Array.from({ length: 7 }, (_, index) => {
    const date = new Date(selectedWeekStart)
    date.setDate(selectedWeekStart.getDate() + index)
    return {
      key: `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`,
      day: date.getDate(),
      weekday: ['M', 'T', 'W', 'T', 'F', 'S', 'S'][index],
    }
  })

  const datesWithData = new Set(
    trendSignals
      .filter((item) => item.screen_time_minutes != null || item.step_count != null || item.pickup_count != null || item.active_minutes != null || item.app_usage.length > 0)
      .map((item) => item.date)
  )

  const firstCalendarDay = new Date(calendarYear, calendarMonth, 1)
  const calendarLeadingDays = (firstCalendarDay.getDay() + 6) % 7
  const calendarMonthDays = new Date(calendarYear, calendarMonth + 1, 0).getDate()
  const calendarCells = Array.from({ length: Math.ceil((calendarLeadingDays + calendarMonthDays) / 7) * 7 }, (_, index) => {
    const day = index - calendarLeadingDays + 1
    const inMonth = day >= 1 && day <= calendarMonthDays
    const date = new Date(calendarYear, calendarMonth, day)
    return {
      day,
      inMonth,
      key: inMonth ? `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}` : '',
    }
  })

  const moveCalendarMonth = (delta: number) => {
    const next = new Date(calendarYear, calendarMonth + delta, 1)
    setCalendarYear(next.getFullYear())
    setCalendarMonth(next.getMonth())
  }

  const sortedApps = useMemo(
    () => [...(signal?.app_usage || [])]
      .filter((app) => !app.system && app.duration_seconds > 0)
      .sort((a, b) => b.duration_seconds - a.duration_seconds)
      .slice(0, 7),
    [signal],
  )
  const maxAppSeconds = sortedApps[0]?.duration_seconds || 1
  const monthLabel = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' })
    .format(new Date(heatmapYear, heatmapMonth - 1, 1))
  const firstWeekday = (new Date(heatmapYear, heatmapMonth - 1, 1).getDay() + 6) % 7
  const heatmapCells = [
    ...Array.from({ length: firstWeekday }, () => null),
    ...(heatmap?.days || []),
  ]

  const stepHeatmapMonth = (delta: number) => {
    const next = new Date(heatmapYear, heatmapMonth - 1 + delta, 1)
    setHeatmapYear(next.getFullYear())
    setHeatmapMonth(next.getMonth() + 1)
  }

  const handleDateChange = (value: string) => {
    setSelectedDate(value)
    const next = new Date(`${value}T12:00:00+08:00`)
    if (Number.isFinite(next.getTime())) {
      setHeatmapYear(next.getFullYear())
      setHeatmapMonth(next.getMonth() + 1)
      setCalendarYear(next.getFullYear())
      setCalendarMonth(next.getMonth())
    }
  }

  return (
    <section className="console-view" aria-label="Console">
      <div className="console-panel">
        <header className="console-page-head">
          <div className="page-title-lockup">
            <h1>Console</h1>
            <p>Your day with sora</p>
          </div>
          <div className="console-page-actions">
            <div className="console-week-picker" aria-label="Select console date">
              {selectedWeek.map((day) => (
                <button
                  className={[day.key === selectedDate ? 'active' : '', datesWithData.has(day.key) ? 'has-data' : ''].filter(Boolean).join(' ')}
                  type="button"
                  key={day.key}
                  disabled={day.key > today}
                  onClick={() => handleDateChange(day.key)}
                >
                  <small>{day.weekday}</small><span>{day.day}</span>
                </button>
              ))}
              <button className="console-open-calendar" type="button" onClick={() => setCalendarOpen(true)} aria-label="Open calendar">
                <ChevronRight size={16} />
              </button>
            </div>
            <button
              className="console-refresh-button"
              type="button"
              onClick={() => { void Promise.all([syncFromPhone().then(async (synced) => { if (!synced) await loadSignal() }), loadHeatmap()]) }}
              disabled={nativeSyncing}
              aria-label="Refresh console"
              title="Refresh"
            >
              <RefreshCw size={15} className={signalLoading || heatmapLoading || nativeSyncing ? 'spinning' : ''} />
            </button>
          </div>
        </header>

        {calendarOpen && (
          <div className="console-calendar-layer">
            <button className="console-calendar-backdrop" type="button" onClick={() => setCalendarOpen(false)} aria-label="Close calendar" />
            <div className="console-calendar-modal calendar-controls-card" role="dialog" aria-modal="true" aria-label="Choose a date">
              <div className="calendar-switch-row console-calendar-switch-row">
                <button className="icon-button small calendar-year-step calendar-step-back" type="button" onClick={() => setCalendarYear((year) => year - 1)} aria-label="Previous year">
                  <ChevronRight size={14} className="rotate-left" /><ChevronRight size={14} className="rotate-left" />
                </button>
                <button className="icon-button small calendar-month-step" type="button" onClick={() => moveCalendarMonth(-1)} aria-label="Previous month"><ChevronLeft size={15} /></button>
                <span className="calendar-period-label">{calendarYear} {new Intl.DateTimeFormat('en-US', { month: 'long' }).format(new Date(calendarYear, calendarMonth, 1))}</span>
                <button className="icon-button small calendar-month-step" type="button" onClick={() => moveCalendarMonth(1)} aria-label="Next month"><ChevronRight size={15} /></button>
                <button className="icon-button small calendar-year-step calendar-step-forward" type="button" onClick={() => setCalendarYear((year) => year + 1)} aria-label="Next year">
                  <ChevronRight size={14} /><ChevronRight size={14} />
                </button>
              </div>
              <div className="calendar-weekdays">{['M', 'T', 'W', 'T', 'F', 'S', 'S'].map((day, index) => <span key={`${day}-${index}`}>{day}</span>)}</div>
              <div className="calendar-grid">
                {calendarCells.map((day, index) => (
                  <button
                    className={['calendar-day', day.key === selectedDate ? 'active' : '', day.inMonth ? '' : 'muted'].join(' ')}
                    type="button"
                    key={index}
                    disabled={!day.inMonth || day.key > today}
                    onClick={() => { handleDateChange(day.key); setCalendarOpen(false) }}
                  ><span>{day.inMonth ? day.day : ''}</span></button>
                ))}
              </div>
            </div>
          </div>
        )}

        {signalError && <div className="console-error">{signalError}</div>}
        {nativeNotice && <div className="console-empty">{nativeNotice}</div>}
        {!nativePermissions.usage && (
          <button type="button" className="console-permission-button" onClick={() => nativeSignals()?.openUsageAccessSettings()}>
            Allow screen-time access
          </button>
        )}
        {!nativePermissions.location && (
          <button type="button" className="console-permission-button" onClick={() => nativeSignals()?.requestLocationPermission()}>
            Allow location for weather
          </button>
        )}
        {!nativePermissions.health && (
          <button type="button" className="console-permission-button" onClick={() => nativeSignals()?.requestHealthPermissions()}>
            Allow Health Connect access
          </button>
        )}

        {(!firstLoadDone && (signalLoading || heatmapLoading)) ? (
          <div className="memory-empty">Loading console data...</div>
        ) : (
          <>
        {signalLoading ? (
          <div className="memory-empty">Loading console data...</div>
        ) : signal ? (
          <>
            <section className="console-weather-card console-card">
              <div className="console-weather-icon"><CloudSun size={21} /></div>
              <div className="console-weather-main">
                <span>{String(weatherLocation.label || 'Current location')}</span>
                <strong>
                  {temperature != null ? `${Math.round(temperature)}°` : '--'}
                  <em>{String(weather.condition || '')}</em>
                </strong>
                <small>
                  {highTemperature != null && lowTemperature != null
                    ? `${Math.round(lowTemperature)}° / ${Math.round(highTemperature)}°`
                    : apparentTemperature != null ? `Feels like ${Math.round(apparentTemperature)}°` : 'Weather not synced yet'}
                  {humidity != null ? ` · Humidity ${Math.round(humidity)}%` : ''}
                  {windSpeed != null ? ` · Wind ${Math.round(windSpeed)} km/h` : ''}
                </small>
              </div>
              <div className="console-guide">
                <span>Sora says</span>
                <p>{signal.clothing_guide || 'A clothing guide will appear after weather sync.'}</p>
              </div>
            </section>

            <section className="console-trend-groups" aria-label="Daily metrics">
              <MetricPairCard
                mainLabel="Steps"
                mainValue={(signal.step_count || 0).toLocaleString()}
                icon={<Footprints size={17} />}
                field="step_count"
                signals={trendSignals}
                selectedDate={selectedDate}
                secondaryLabel="Active"
                secondaryValue={formatMinutes(signal.active_minutes || 0)}
                secondaryIcon={<Activity size={17} />}
              />
              <MetricPairCard
                mainLabel="Screen time"
                mainValue={formatMinutes(signal.screen_time_minutes || 0)}
                icon={<Smartphone size={17} />}
                field="screen_time_minutes"
                signals={trendSignals}
                selectedDate={selectedDate}
                secondaryLabel="Unlocks"
                secondaryValue={String(signal.pickup_count || 0)}
                secondaryIcon={<UnlockKeyhole size={17} />}
                secondaryFirst
              />
            </section>

            <div className="console-two-column">
              <section className="console-card console-section-card">
                <header className="console-card-head">
                  <div><h2>App activity</h2><span>Top apps today</span></div>
                </header>
                {sortedApps.length === 0 ? (
                  <div className="console-card-empty">No app activity for this date.</div>
                ) : (
                  <div className="console-app-list">
                    {sortedApps.map((app) => (
                      <div className="console-app-row" key={app.package}>
                        <div className="console-app-label">
                          <strong>{app.name}</strong>
                          <span>{app.package}</span>
                        </div>
                        <div className="console-app-track" aria-hidden="true">
                          <span style={{ width: `${Math.max(3, app.duration_seconds / maxAppSeconds * 100)}%` }} />
                        </div>
                        <em>{formatSeconds(app.duration_seconds)}</em>
                      </div>
                    ))}
                  </div>
                )}
                <footer className="console-sync-meta">
                  Last collected · {formatCollectedAt(signal.collected_at || signal.updated_at)}
                </footer>
              </section>
            </div>
          </>
        ) : (
          <div className="console-empty">No phone data for {selectedDate} yet.</div>
        )}

        <section className="console-card console-heatmap-card">
          <header className="console-card-head console-heatmap-head">
            <div>
              <h2>Chat heatmap</h2>
              <span>
                {heatmap?.summary.character_count.toLocaleString() || 0} characters · {heatmap?.summary.message_count.toLocaleString() || 0} messages
              </span>
            </div>
            <div className="calendar-switch-row console-heatmap-switcher">
              <button className="icon-button small calendar-year-step" type="button" onClick={() => setHeatmapYear((year) => year - 1)} aria-label="Previous heatmap year">
                <ChevronRight size={13} className="rotate-left" /><ChevronRight size={13} className="rotate-left" />
              </button>
              <button className="icon-button small calendar-month-step" type="button" onClick={() => stepHeatmapMonth(-1)} aria-label="Previous month"><ChevronLeft size={15} /></button>
              <span className="calendar-period-label">{monthLabel}</span>
              <button className="icon-button small calendar-month-step" type="button" onClick={() => stepHeatmapMonth(1)} aria-label="Next month"><ChevronRight size={15} /></button>
              <button className="icon-button small calendar-year-step" type="button" onClick={() => setHeatmapYear((year) => year + 1)} aria-label="Next heatmap year">
                <ChevronRight size={13} /><ChevronRight size={13} />
              </button>
            </div>
          </header>
          {heatmapError ? (
            <div className="console-error">{heatmapError}</div>
          ) : heatmapLoading ? (
            <div className="memory-empty">Loading chat activity...</div>
          ) : (
            <div className="console-heatmap-wrap">
              <div className="console-heatmap-weekdays">
                {['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((day) => <span key={day}>{day}</span>)}
              </div>
              <div className="console-heatmap-grid">
                {heatmapCells.map((day, index) => day ? (
                  <button
                    type="button"
                    className={`console-heatmap-day level-${heatLevel(day.character_count, heatmap?.summary.max_daily_character_count || 0)} ${selectedHeatDate === day.date ? 'selected' : ''}`}
                    key={day.date}
                    onClick={() => setSelectedHeatDate((value) => value === day.date ? '' : day.date)}
                  >
                    <span>{Number(day.date.slice(-2))}</span>
                    <em className="console-heat-tooltip">
                      <strong>{day.date}</strong>
                      <span>{day.character_count.toLocaleString()} characters</span>
                      <span>{day.message_count} messages</span>
                    </em>
                  </button>
                ) : <div className="console-heatmap-day blank" key={`blank-${index}`} />)}
              </div>
              <div className="console-heatmap-legend">
                <span>Less</span>
                {[0, 1, 2, 3, 4].map((level) => <i className={`level-${level}`} key={level} />)}
                <span>More</span>
              </div>
            </div>
          )}
        </section>
          </>
        )}
      </div>
    </section>
  )
}
