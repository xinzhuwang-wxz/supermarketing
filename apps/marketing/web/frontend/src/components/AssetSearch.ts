import { useEffect, useMemo, useState } from 'react'
import { request } from '../lib/api'

type Scope<T> = { viewer?: string | null; generation?: number | null; assets: T[] }

export function useAssetSearch<T>(ledger: Scope<T>, term: string, enabled: boolean) {
  const [attempt, retry] = useState(0)
  const search = useMemo(() => enabled && term ? { ledger, term, attempt } : null, [enabled, ledger, term, attempt])
  const [reply, setReply] = useState<{ search: NonNullable<typeof search>; assets: T[]; error?: string }>()
  useEffect(() => {
    if (!search) return
    const controller = new AbortController()
    const { signal } = controller
    const timer = window.setTimeout(async () => {
      try {
        const data = await request<Scope<T>>('/api/sku-library?q=' + encodeURIComponent(search.term), { signal })
        if (data.viewer !== search.ledger.viewer || data.generation !== search.ledger.generation) {
          throw new Error('账号或绑定已变化，请刷新素材库。')
        }
        if (!signal.aborted) setReply({ search, assets: data.assets })
      } catch (error) {
        if (!signal.aborted) setReply({ search, assets: [],
          error: error instanceof Error ? error.message : '素材检索暂不可用。' })
      }
    }, 180)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [search])

  const current = reply?.search === search ? reply : null
  return {
    assets: enabled && term ? current?.assets ?? [] : ledger.assets,
    loading: enabled && !!term && !current,
    error: enabled && term ? current?.error : undefined,
    retry: () => retry(n => n + 1),
  }
}
