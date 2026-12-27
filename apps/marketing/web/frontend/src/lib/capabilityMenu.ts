import type { SkillItem } from './api'
import { displayName } from './skillDisplayNames'

export type CapabilityItem = { label: string; desc: string; skill: string; needsSetup: boolean }
const layers = [
  ['discover', '发现'], ['plan', '策划'], ['produce', '制作'],
  ['publish', '发布'], ['attribute', '归因'], ['general', '通用'], ['other', '其他'],
] as const

export function capabilityMenu(skills: SkillItem[]) {
  const groups = layers.map(([id, label]) => ({ id, label, items: [] as CapabilityItem[] }))
  for (const skill of skills) {
    const group = groups.find(row => row.id === skill.layer) ?? groups[groups.length - 1]
    group.items.push({
      skill: skill.name, label: displayName(skill.name), desc: skill.description,
      needsSetup: skill.needsApi && !skill.apiConfigured,
    })
  }
  return groups.filter(group => group.items.length)
}
