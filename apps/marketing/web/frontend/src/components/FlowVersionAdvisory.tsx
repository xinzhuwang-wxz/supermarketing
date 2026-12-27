import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import { sameRelease, useEditorialDirectory } from '../lib/editorialProfile'
import { compareProfile, pinnedProfiles, ruleChanges, unfinishedRuns, type PublicRule, type Release } from '../lib/flowVersionChanges'
import { requirementNames, ruleValue } from '../lib/generationContract'
import type { Run, Snapshot } from '../lib/skillsFlow'
import type { DraftOwner } from '../lib/skillsFlowDrafts'

export type VersionContext = {
  owner: DraftOwner
  runs: Run[]
  open: (run: string) => void
  inspect: () => void
}

type Props = VersionContext & { active: Snapshot; flowId: string }

export function FlowVersionAdvisory({ active, flowId, owner, runs, open, inspect }: Props) {
  const { accountId, generation } = owner
  const waiting = unfinishedRuns(runs, accountId, flowId)
  const pins = pinnedProfiles(active)
  return <>
    {!!pins.length && accountId && <InstalledProfiles key={JSON.stringify([accountId, generation, active.digest])}
      pins={pins} accountId={accountId} generation={generation} inspect={inspect} flowId={flowId} version={active.version} />}
    {!!waiting.length && <details>
      <summary>进行中的任务 · {waiting.length}</summary>
      <p>新版本只影响后续任务。继续原任务时仍会核对账号和授权。</p>
      {waiting.map(run => <div className="sf-row" key={run.id}>
        <span className="sf-status" data-state={run.status}>{run.status === 'waiting' ? '待确认' : '执行中'}</span>
        <span className="sf-spacer">流程 v{run.version} · {new Date(run.createdAt * 1000).toLocaleString('zh-CN')}</span>
        <button type="button" className="btn btn-sm" onClick={() => open(run.id)}>查看任务</button>
      </div>)}
    </details>}
  </>
}

type Scope = DraftOwner & { flowId: string; version: number }
type RulePair = {
  path: string
  profileId: string
  origin: 'snapshot' | 'run' | 'unavailable'
  previous: PublicRule[] | null
  current: PublicRule[] | null
  currentRelease: Release | null
}
type HistoryReply = Omit<Scope, 'generation'> & { bindingGeneration: number; items: RulePair[] }

function description(rule: PublicRule) {
  const role = rule.role === 'body' ? '正文' : rule.role === 'cover' ? '封面' : rule.role
  return (rule.mode === 'reference' ? '参考' : '必须') + ' · ' + ruleValue({ ...rule, role })
}

function RuleDetails({ pair, release }: { pair?: RulePair; release?: Release }) {
  if (!pair || !pair.previous || pair.origin === 'unavailable') return <p>旧版缺少完整的交稿声明，仅显示文件变更。</p>
  if (!pair.current || !release || !sameRelease(pair.currentRelease, release)) {
    return <p role="alert">本机声明又有变化，请重新检查更新</p>
  }
  const changes = ruleChanges(pair.previous, pair.current)
  if (!changes.length) return <p>交稿指标未变，请核对技能正文和配置。</p>
  return <div className="sf-item">
    <small>对比{pair.origin === 'run' ? '原任务记录' : '启用版'}与本机版本。账号包的要求单独生效。</small>
    {changes.map(({ before, after }, i) => {
      const rule = (after ?? before)!
      const label = !before ? '新增' : !after ? '移除' : '调整'
      return <div key={i}>
        <strong>{label} · {requirementNames[rule.kind] ?? rule.kind}</strong>
        {before && <p>原版　{description(before)}</p>}
        {after && <p>本机　{description(after)}</p>}
      </div>
    })}
  </div>
}

function InstalledProfiles({ pins, accountId, generation, inspect, flowId, version }: Scope & {
  pins: ReturnType<typeof pinnedProfiles>
  inspect: () => void
}) {
  const { directory, error, refresh } = useEditorialDirectory(accountId)
  const [history, setHistory] = useState<RulePair[]>()
  const [failed, setFailed] = useState(false)
  const [expanded, expand] = useState(false)
  const catalog = directory?.bindingGeneration === generation ? directory : undefined
  const issue = directory && !catalog ? '账号或授权已变化，请刷新工作流' : error
  const rows = catalog ? pins.map(pin => ({ path: pin.path, ...compareProfile(pin, catalog.profiles) })) : []
  const changed = rows.some(row => row.state === 'changed' || row.state === 'legacy')
  useEffect(() => {
    if (!expanded || !catalog || !changed) return
    const controller = new AbortController()
    const { signal } = controller
    const params = new URLSearchParams({ accountId, flowId, version: String(version) })
    request<HistoryReply>('/api/skills-flow/editorial/changes?' + params, { signal }).then((data) => {
      if (signal.aborted) return
      if (data.accountId !== accountId || data.bindingGeneration !== generation ||
        data.flowId !== flowId || data.version !== version || !Array.isArray(data.items)) throw Error()
      setHistory(data.items)
    }).catch(() => { if (!signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [expanded, catalog, changed, accountId, generation, flowId, version])
  function checkUpdates() {
    setHistory(undefined)
    setFailed(false)
    refresh()
  }
  return <div className="sf-item">
    <div className="sf-row">
      <h3 className="sf-spacer">采编插件</h3>
      <button type="button" className="btn btn-sm btn-ghost" disabled={!catalog && !issue}
        onClick={checkUpdates}>{issue ? '重试' : '检查更新'}</button>
    </div>
    {issue ? <p role="alert">{issue}</p> : !catalog && <p role="status">正在核对本机版本…</p>}
    {rows.map((row, index) => <div key={row.path}>
      <span className="sf-status" data-state={row.state === 'same' ? 'completed' : 'waiting'}>{row.name}</span>
      {rows.length > 1 && <small> · 采编步骤 {index+1}</small>}
      <p>{row.text}</p>
      {row.state === 'changed' && <details onToggle={(event) => { if (event.currentTarget.open) expand(true) }}>
        <summary>变更明细</summary>
        {failed ? <p role="alert">无法核对原版要求 <button type="button" className="btn btn-sm" onClick={checkUpdates}>重试</button></p>
          : !history ? <p role="status">正在对比交稿要求…</p>
            : <RuleDetails pair={history.find(p => p.path === row.path && p.profileId === pins[index].id)}
              release={catalog?.profiles.find(entry => entry.id === pins[index].id)?.release} />}
        {!!row.changes?.length && <small>{row.changes.join('、')}</small>}
      </details>}
    </div>)}
    {changed && <div className="sf-impact">
      <p>请先在画布核对新要求并试运行，再新建流程版本。启用后需重新确认 Agent 委托和付费调度。</p>
      <div><button type="button" className="btn btn-sm" onClick={inspect}>回画布核对</button></div>
    </div>}
  </div>
}
