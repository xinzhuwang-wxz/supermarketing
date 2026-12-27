import type { EditorialListing } from './editorialProfile'
import type { Requirement } from './generationContract'
import type { Run, Snapshot } from './skillsFlow'

export type Release = NonNullable<EditorialListing['release']>
type PinnedProfile = { id: string; path: string; release?: Release }

/** Compare the installed declarations with exactly what a flow pinned, including nested flows. */
export function pinnedProfiles(snapshot: Snapshot, prefix = ''): PinnedProfile[] {
  const found: PinnedProfile[] = []
  for (const [nodeId, pin] of Object.entries(snapshot.nodes ?? {})) {
    const path = prefix + nodeId
    if (pin.kind === 'editorial.collect') {
      const id = pin.config.profileId || pin.config.method
      if (typeof id !== 'string') continue
      const release = (pin.frozen.generationProfile ?? pin.config.generationProfile) as Release | undefined
      found.push({id, path, release})
    }
    if (pin.subflow) found.push(...pinnedProfiles(pin.subflow, path + ' / '))
  }
  return found
}

export function compareProfile(pin: PinnedProfile, entries: EditorialListing[]) {
  const item = entries.find(entry => entry.id === pin.id)
  const saved = pin.release
  const current = item?.release
  const name = item?.name || pin.id
  if (!current?.skills || item?.unavailable) return {
    name, state: 'unavailable', text: item?.error || '当前账号下未找到可用的插件，请核对安装与适用平台',
  }
  if (!saved?.skills) return { name, state: 'legacy', text: '此版未记录技能清单，请先在画布试运行' }
  const prior = Object.keys(saved.skills)
  const next = Object.keys(current.skills)
  const changes = [
    ...next.filter(key => !Object.hasOwn(saved.skills, key)).map(key => '新增 ' + key),
    ...prior.filter(key => !Object.hasOwn(current.skills, key)).map(key => '移除 ' + key),
    ...next.filter(key => Object.hasOwn(saved.skills, key) && current.skills[key] !== saved.skills[key])
      .map(key => '更新 ' + key),
  ]
  if (saved.profileDigest && saved.profileDigest !== current.profileDigest) changes.push('插件声明已变更')
  if (saved.version === current.version && !changes.length) return {
    name, state: 'same', text: 'v' + saved.version + ' · 与本机安装一致',
  }
  const text = saved.version === current.version ? 'v' + saved.version + ' · 同版内容已变更'
    : '流程固定 v' + saved.version + ' · 本机安装 v' + current.version
  return { name, state: 'changed', text, changes }
}

export function unfinishedRuns(runs: Run[], accountId: string, flowId: string) {
  return runs.filter(run => run.accountId === accountId && run.flowId === flowId && !run.trial &&
    (run.status === 'running' || run.status === 'waiting')).sort((a, b) => b.createdAt - a.createdAt)
}

export type PublicRule = Requirement & {skill: string}
type Change = {before?: PublicRule; after?: PublicRule}

function ruleKey(rule: PublicRule) {
  return JSON.stringify([rule.skill, rule.kind, rule.platform, rule.role, rule.metric])
}
function signature(rule: PublicRule) {
  return JSON.stringify([ruleKey(rule), rule.mode ?? 'hard', rule.min, rule.max, rule.value,
    rule.rework, [...(rule.evidence ?? [])].sort()])
}

/** Subtract identical requirements first. Do not pair ambiguous edits by array index. */
export function ruleChanges(previous: PublicRule[], current: PublicRule[]): Change[] {
  const remaining = [...current]
  const removed = previous.filter(rule => {
    const index = remaining.findIndex(next => signature(next) === signature(rule))
    if (index < 0) return true
    remaining.splice(index, 1)
    return false
  })
  const changes: Change[] = removed.map(before => {
    const matches = (rule: PublicRule) => ruleKey(rule) === ruleKey(before)
    if (removed.filter(matches).length !== 1 || remaining.filter(matches).length !== 1) return {before}
    const [after] = remaining.splice(remaining.findIndex(matches), 1)
    return {before, after}
  })
  return [...changes, ...remaining.map(after => ({after}))]
}
