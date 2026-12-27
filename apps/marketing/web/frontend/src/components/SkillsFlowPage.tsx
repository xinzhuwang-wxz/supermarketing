import { useEffect, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { isChannel, type Channel } from '../lib/manuscripts'
import { accountChoices } from './accountChoices'
import type { Catalog } from '../lib/skillsFlow'
import type { DraftOwner } from '../lib/skillsFlowDrafts'
import SkillsFlowWorkspace from './SkillsFlowWorkspace'
import './SkillsFlow.css'

type Account = { accountId:string; displayName:string; platform:string; bindingGeneration:number }

export default function SkillsFlowPage() {
  const [scope, setScope] = useState<{ label:string; platform?:Channel; initial:Catalog; owner:DraftOwner }>()
  const [error, setError] = useState('')
  const [revision, reload] = useState(0)
  useEffect(() => {
    let alive = true
    let key:string|undefined
    const changed = () => { alive = false; setError(''); setScope(undefined); reload(n => n + 1) }
    const unsubscribe = onAccountSelectionChange(changed)
    const unbind = onAccountBindingChange((id) => { if (key===undefined || key===id) changed() })
    async function open() {
      const { accounts, active } = await request<{ accounts: Account[]; active: string | null }>('/api/operating-accounts')
      if (!alive) return
      key = active || ''
      const selected = accountChoices(accounts).find(row => row.account.accountId === key)
      const account = selected?.account
      if (key && (!account || !Number.isSafeInteger(account.bindingGeneration))) throw Error('经营账号绑定需要重新核对。')
      const initial = await request<Catalog>('/api/skills-flow?accountId=' + encodeURIComponent(key))
      if (initial.accountId !== key) throw Error('经营账号已变化，请重新加载。')
      const platform = isChannel(account?.platform) ? account.platform : undefined
      if (alive) setScope({ initial, platform, owner:{ accountId:key,generation:account?.bindingGeneration ?? null },
        label: selected?.label ?? '本地工作区' })
    }
    open().catch((e) => { if (alive) setError(e.message) })
    return () => { alive = false; unsubscribe(); unbind() }
  }, [revision])
  return <section className="sf" aria-label="工作流">
    {scope ? <SkillsFlowWorkspace key={JSON.stringify(scope.owner)} {...scope} /> : error ?
      <p role="alert">{error} <button className="btn btn-sm" onClick={() => {setError(''); reload(n => n + 1)}}>重新加载</button></p> :
      <p role="status">正在读取当前账号的工作流…</p>}
  </section>
}
