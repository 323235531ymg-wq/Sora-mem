import { memo } from 'react'

interface ToolCardProps {
  tool: string
  status: 'start' | 'done' | 'error'
  label: string
  count?: number | null
  returnedCount?: number | null
}

const ToolCard = memo(function ToolCard({ status, label, count }: ToolCardProps) {
  const icon = status === 'start' ? '⏳' : status === 'done' ? '✓' : '✗'
  const countText = status === 'done' && typeof count === 'number' ? ` · ${count} results` : ''

  return (
    <div className={`tool-card tool-card-${status}`}>
      <span className="tool-card-icon">{icon}</span>{" "}<span className="tool-card-label">{label}{countText}</span>
    </div>
  )
})

export default ToolCard
