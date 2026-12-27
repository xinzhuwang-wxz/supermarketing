import { useState } from 'react'

type Target = { key: string; label: string; bodyLimit: number; titleLimit?: number; hint: string }

export function usePreviewTarget<T extends Target>(options: T[], selected: string[]) {
  const [choice, choose] = useState('')
  const targets = options.filter(item => selected.includes(item.key))
  const active = targets.find(item => item.key === choice) ?? targets[0]
  return { targets, active, choose }
}
