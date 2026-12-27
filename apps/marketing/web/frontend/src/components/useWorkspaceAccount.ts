import { useEffect, useState } from 'react'
import { request, onAccountBindingChange, onAccountSelectionChange, onAccountDirectoryChange } from '../lib/api'
import { accountHint, accountPrefix, workspaceName, type Directory } from './workspaceNavigation'

export function useWorkspaceAccount() {
  const [scope, setScope] = useState<{
    name: string
    accountId?: string
    generation?: number
    displayName?: string
    platform?: string
    platformName?: string
    duplicate?: boolean
    hint?: string
    prefix?: string
    compactPrefix?: string
  }>({ name: '读取账号中…' })
  useEffect(() => {
    let pending: AbortController | undefined
    let ready = false
    const refresh = (directoryOnly = false) => {
      pending?.abort()
      pending = new AbortController()
      const { signal } = pending
      if (!directoryOnly) {
        ready = false
        setScope({ name: '读取账号中…' })
      }
      request<Directory>('/api/operating-accounts?overview=true&limit=0', { signal })
        .then((data) => {
          if (signal.aborted) return
          const active = data.current ?? data.accounts.find(item => item.accountId === data.active)
          ready = true
          setScope({
            name: workspaceName(data),
            accountId: data.active ? active?.accountId : '',
            generation: active?.bindingGeneration,
            displayName: active?.displayName,
            hint: active && (accountHint(active) || active.subject || undefined),
            prefix: active?.prefix ?? (active && accountPrefix(data.accounts, active.accountId)),
            compactPrefix: active?.compactPrefix ?? (active && accountPrefix(data.accounts, active.accountId, 4).slice(-4)),
            duplicate: active?.duplicate || !!active && data.accounts.some(row => row.accountId !== active.accountId &&
              row.platform === active.platform && row.displayName === active.displayName),
            platform: active?.platform,
            platformName: data.platforms?.find(item => item.platform === active?.platform)?.name ?? active?.platform,
          })
        })
        .catch(() => { if (!signal.aborted && !ready) setScope({ name: '请核对经营账号' }) })
    }
    refresh()
    const offSelect = onAccountSelectionChange(() => refresh())
    const offBinding = onAccountBindingChange(() => refresh())
    const offDirectory = onAccountDirectoryChange(() => refresh(true))
    return () => { pending?.abort(); offSelect(); offBinding(); offDirectory() }
  }, [])
  return scope
}
