import { displayName } from '../lib/skillDisplayNames'
import { useEffect, useState } from 'react'
import { editorialProfile, sameRelease, type EditorialProfile } from '../lib/editorialProfile'
import { channels, isChannel } from '../lib/manuscripts'
import { describeRequirements, isBounded, requirementNames, ruleValue, type Requirement } from '../lib/generationContract'

function readableRule(rule:Requirement) {
  const role=rule.role==='body'?'正文图':rule.role==='cover'?'封面':rule.role
  return { ...rule,role }
}

function profileSourceLabel(source:string) {
  if (!source.startsWith('技能 ')) return source
  const skill=source.slice(3).split('/')[0]
  const labels:Record<string,string>={
    article:'长稿采编',brief:'基础简报',
  }
  if (Object.hasOwn(labels,skill)) return labels[skill]
  const name = displayName(skill)
  return name === skill ? '采编技能' : name
}

type Props = { accountId: string; method: string; formal?: boolean; frozen?: unknown }

export default function SkillsFlowProfile({ accountId, method, formal, frozen }: Props) {
  const [profile, set] = useState<EditorialProfile>()
  const [error, fail] = useState('')
  const [revision, reload] = useState(0)
  useEffect(() => {
    let active = true
    if (!accountId) return
    editorialProfile(accountId, method).then((data) => { if (active) set(data) })
      .catch((e) => { if (active) fail(e.message) })
    return () => { active = false }
  }, [accountId, method, revision])
  if (!accountId) return <p role="alert">请先选择经营账号。</p>
  if (error) return <p role="alert">{error} <button type="button" className="btn btn-sm"
    onClick={() => { fail(''); reload(n => n + 1) }}>重新核对</button></p>
  if (profile?.accountId !== accountId || profile.method !== method) return <p>正在核对当前账号包…</p>
  const gaps = [...new Set([...profile.readiness.issues, ...profile.conflicts])]
  const changed = formal && !sameRelease(frozen, profile)
  const effective = profile.effectiveRequirements
  const hard = effective.filter(rule => rule.mode !== 'reference').length
  return <section className="sf-impact" style={{ overflowWrap: 'anywhere' }}>
    <h4>{profile.name} v{profile.version} · {profile.activeVersion ? '账号包 v' + profile.activeVersion : '账号包未启用'}</h4>
    {changed && <p role="alert">{frozen ? '启用时的技能与本机版本不同。' : '此流程沿用历史技能。'}
      以下为本机声明。请回到画布核对草稿，选择「新建版本」或「启用新版」，再开新轮。原轮保留。</p>}
    <p>交稿要求 · 必须满足 {hard} 项，参考 {effective.length - hard} 项</p>
    {effective.filter(rule => rule.kind === 'length' || rule.kind === 'images').map((rule, index) =>
      <p key={index}>{rule.mode === 'reference' ? '参考' : '必须'} · {requirementNames[rule.kind]} · {ruleValue(readableRule(rule))}
        {' · '+profileSourceLabel(rule.source)}</p>)}
    <details><summary>查看合并要求与来源</summary>
      {effective.map((rule, index) => <p key={index}>
        {rule.mode === 'reference' ? '参考' : '必须'} · {requirementNames[rule.kind] ?? rule.kind}
        {isBounded(rule.kind) && ' · ' + ruleValue(readableRule(rule))} · {profileSourceLabel(rule.source)}
      </p>)}
    </details>
    <details><summary>技能声明 · {Object.keys(profile.skills).length} 项</summary>
      <p>已安装技能 · {Object.keys(profile.skills).map(name => profileSourceLabel('技能 ' + name)).join('、')}</p>
      <p style={{ whiteSpace: 'pre-wrap' }}>{describeRequirements(profile.requirements.map(readableRule),
        key=>isChannel(key)?channels[key].label:key)}</p>
    </details>
    {(!profile.readiness.ready || gaps.length > 0) && <>
      {!!gaps.length && <details><summary>待补齐的要求 · {gaps.length} 项</summary>
        {gaps.map(gap => <p key={gap}>{gap}</p>)}
      </details>}
      <a href="#/profile?package=delivery">核对本账号的交稿要求与启用版本</a>
    </>}
  </section>
}
