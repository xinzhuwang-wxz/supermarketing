import { PLATFORMS } from '../lib/publicationPlatforms'

export type PlanningAccount = {
  accountId: string
  displayName: string
  platform: string
  bindingGeneration?: number
}

export function planPlatform(key: string) {
  return PLATFORMS.find(item => item.key === key)?.label || key
}

export function accountCaption(account?: PlanningAccount) {
  return account ? [planPlatform(account.platform), account.displayName, account.accountId.slice(0, 8)].join(' · ') : '公共工作区'
}
