import type { Page } from '../lib/pageNavigation'
import type { OperatingAccount } from './OperatingAccounts'

/** Manuscript URLs have a dedicated editor inside the registered publishing page. */
export type Destination = Page | 'manuscripts'

export function sectionsFor<T extends { page: string; label: string; group?: string; aliases?: string }>(
  entries: T[], query: string,
) {
  const term = query.trim().toLowerCase()
  const publishing = entries.find(item => item.page === 'publish')
  const groupOrder = new Map<string, number>()
  const matches = entries.flatMap((entry) => {
    const title = entry.group || (entry.page === 'manuscripts' && publishing?.group) || '更多工具'
    if (!term) {
      if (!groupOrder.has(title)) groupOrder.set(title, groupOrder.size)
      return [{ title, entry, rank: groupOrder.get(title)! }]
    }
    const label = entry.label.toLowerCase()
    const rank = label === term ? 0
      : label.startsWith(term) ? 1
        : label.includes(term) || entry.aliases?.toLowerCase().includes(term) || entry.page.toLowerCase().includes(term) ? 2
          : title.toLowerCase().includes(term) ? 3 : -1
    return rank < 0 ? [] : [{ title, entry, rank }]
  })
  // Stable ties preserve menu order. Keep lower-ranked group matches behind
  // direct hits even if the higher-ranked page belongs to that same group.
  const sections: { title: string; items: T[] }[] = []
  for (const { title, entry } of matches.sort((a, b) => a.rank - b.rank)) {
    const group = sections.at(-1)
    if (group?.title === title) group.items.push(entry)
    else sections.push({ title, items: [entry] })
  }
  return sections
}

type Account = Pick<OperatingAccount,
  'accountId' | 'displayName' | 'platform' | 'bindingGeneration' | 'revision' | 'duplicate' | 'prefix' | 'compactPrefix'
  | 'overview' | 'subject'>
export type Directory = {
  active: string | null
  accounts: Account[]
  current?: Account | null
  total?: number
  platforms?: { platform: string; name: string }[]
}

// Compute against the full directory so filtering never changes a visible identifier.
export function accountPrefix(accounts: readonly Pick<Account, 'accountId'>[], id: string, size = 8) {
  while (size < id.length && accounts.some(row => row.accountId !== id && row.accountId.startsWith(id.slice(0, size)))) size++
  return id.slice(0, size)
}

/** Identity is always the account ID. Display the channel once, even in user-named workspaces. */
export function accountLabel(name:string, platform:string, suffix='') {
  const alreadyNamed = name.split(/[·|｜]/u).some(part => part.trim() === platform)
  return [name, alreadyNamed ? '' : platform, suffix].filter(Boolean).join(' · ')
}

export function accountHint(account: Account) {
  const profile = account.overview
  return [profile?.positioning || profile?.brand, profile?.group].filter(Boolean).join(' · ')
}

export function workspaceName({ active, accounts, current, platforms }: Directory) {
  if (!active) return '本地工作区'
  const account = current?.accountId === active ? current : accounts.find(row => row.accountId === active)
  if (!account) return '请核对经营账号'
  const platform = platforms?.find(item => item.platform === account.platform)?.name || account.platform
  const duplicate = account.duplicate || accounts.some(row => row.accountId !== active && row.platform === account.platform &&
    row.displayName === account.displayName)
  const hint = accountHint(account)
  const ambiguous = accounts.some(other => other.accountId !== active && other.platform === account.platform &&
    other.displayName === account.displayName && accountHint(other) === hint)
  const identity = !ambiguous && hint || account.subject || account.prefix || accountPrefix(accounts, active)
  return [duplicate ? identity : '', accountLabel(account.displayName, platform)]
    .filter(Boolean).join(' · ')
}

export function selectionOptions(current?: Directory['current'], target?: Directory['accounts'][number]): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      active: current?.accountId ?? null, generation: current?.bindingGeneration ?? null,
      targetGeneration: target?.bindingGeneration, targetRevision: target?.revision,
    }),
  }
}
