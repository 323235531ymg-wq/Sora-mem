import { memo, useState, type KeyboardEvent } from 'react'
import { Check, Send } from 'lucide-react'

interface ChoiceCardProps {
  question: string
  options: string[]
  multi: boolean
  onSubmit: (text: string) => void
}

const ChoiceCard = memo(function ChoiceCard({ question, options, multi, onSubmit }: ChoiceCardProps) {
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [freeText, setFreeText] = useState('')

  const toggleOption = (idx: number) => {
    if (multi) {
      setSelected((prev) => {
        const next = new Set(prev)
        if (next.has(idx)) next.delete(idx)
        else next.add(idx)
        return next
      })
    } else {
      // 单选：点即发（组合累积逻辑在 App 层，这里正常调 onSubmit）
      onSubmit(options[idx])
    }
  }

  const canSubmit = selected.size > 0 || freeText.trim().length > 0

  const doSubmit = () => {
    if (!canSubmit) return
    const parts: string[] = []
    if (selected.size > 0) {
      const sortedIdxs = Array.from(selected).sort((a, b) => a - b)
      parts.push(sortedIdxs.map((i) => options[i]).join('、'))
    }
    const extra = freeText.trim()
    if (extra) parts.push(extra)
    onSubmit(parts.join('\n'))
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const isMobile = typeof window !== 'undefined' && window.innerWidth <= 840
    if (!isMobile && e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      doSubmit()
    }
  }

  const classNames = ['choice-card']
  classNames.push(multi ? 'choice-card-multi' : 'choice-card-single')

  return (
    <div className={classNames.join(' ')}>
      {question && <div className="choice-card-question">{question}</div>}
      <div className="choice-card-options">
        {options.map((opt, i) => {
          const isSelected = selected.has(i)
          const optClassNames = ['choice-card-option']
          if (isSelected) optClassNames.push('selected')
          return (
            <button
              key={i}
              type="button"
              className={optClassNames.join(' ')}
              onClick={() => toggleOption(i)}
            >
              {multi && (
                <span className={`choice-card-checkbox${isSelected ? ' checked' : ''}`}>
                  {isSelected && <Check size={12} />}
                </span>
              )}
              <span className="choice-card-option-text">{opt}</span>
            </button>
          )
        })}
      </div>
      <div className="choice-card-composer">
        <textarea
          rows={1}
          className="choice-card-freetext"
          placeholder={multi ? 'Or add more…' : 'Or type your own…'}
          value={freeText}
          onChange={(e) => setFreeText(e.target.value)}
          onKeyDown={handleKeyDown}
          style={{ resize: 'none' }}
        />
        <button
          type="button"
          className="choice-card-send"
          onClick={doSubmit}
          disabled={!canSubmit}
          aria-label="Send choice"
        >
          <Send size={14} />
        </button>
      </div>
    </div>
  )
})

export default ChoiceCard
