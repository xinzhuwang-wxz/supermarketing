import { useState } from 'react'
import type { SkillPreferences } from '../lib/skillPreferences'

type Props = {
  prepare: (input: string, preferences: SkillPreferences | null) => string
  input: string
  preferences: SkillPreferences | null
  disabled: boolean
}

export default function SkillPreparation({ prepare, input, preferences, disabled }: Props) {
  const [expanded, setExpanded] = useState(false)
  const text = expanded && !disabled ? prepare(input, preferences) : ''
  return <>
    <div className="sm-actions">
      <button type="button" className="btn btn-sm" disabled={disabled || !input.trim()}
        aria-expanded={!!text} onClick={() => setExpanded(!expanded)}>
        {text ? '收起待审文本' : '本地整理视觉简报与提示词'}
      </button>
      {text && <a className="btn btn-sm" download="商品视觉策划-待审.txt"
        href={'data:text/plain;charset=utf-8,' + encodeURIComponent(text)}>下载待审文本</a>}
    </div>
    {text && <textarea className="sm-field" aria-label="视觉简报与提示词待审文本" readOnly rows={10} value={text} />}
  </>
}
