import { PLATFORMS } from '../lib/publicationPlatforms'

export type PlanningAccount = {
  accountId: string
  displayName: string
  platform: string
  bindingGeneration?: number
  duplicate?: boolean
  hint?: string
  prefix?: string
  overview?: { positioning?: string; brand?: string; group?: string }
}

export function planPlatform(key: string) {
  return PLATFORMS.find(item => item.key === key)?.label || key
}

export function accountCaption(account?: PlanningAccount) {
  if (!account) return '公共工作区'
  const platform = planPlatform(account.platform)
  const named = account.displayName.split(/[·|｜]/).some(part => part.trim() === platform)
  const profile = account.overview
  const hint = account.hint || [profile?.positioning || profile?.brand, profile?.group].filter(Boolean).join(' · ')
  return [account.displayName, !named && platform, account.duplicate && (hint || account.prefix)].filter(Boolean).join(' · ')
}
