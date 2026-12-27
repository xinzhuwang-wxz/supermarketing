import { useState } from 'react'
import { request } from '../lib/api'
import { editorialProfile, type EditorialProfile, sameRelease, useEditorialDirectory, type EditorialListing } from '../lib/editorialProfile'
import { PLATFORMS } from '../lib/publicationPlatforms'
import {
  ruleValue, packageAdditions, isBounded, evidenceLabels, metricUnits, requirementIssue, requirementNames, activationHint,
  type GenerationContract, type Requirement, type RequirementKind,
} from '../lib/generationContract'
import RequirementsCheck from './RequirementsCheck'

type Props = {
  account: string
  platform: string
  rules: Requirement[]
  skills: string
  onChange: (rules: Requirement[], skills?: string) => void
}

const platformName = (platform: string) => PLATFORMS.find(p => p.key === platform)?.label ?? platform

const examples: { title: string; rules: Requirement[] }[] = [
  { title: '文字稿', rules: [
    { kind: 'length', min: 100, max: 500 },
    { kind: 'review', value: '由另一位编辑逐段核对事实与原始出处', rework: '更正与出处不符的表述并交回独立复核' },
  ] },
  { title: '图文', rules: [
    { kind: 'images', min: 1, role: 'body' },
    { kind: 'placements', min: 1, evidence: ['source', 'caption', 'license'] },
    { kind: 'review', value: '逐图比对正文事实与授权范围', rework: '替换不符的图片，补齐来源和图注后复核' },
  ] },
  { title: '视频', rules: [
    { kind: 'videos', min: 1 },
    { kind: 'review', value: '逐段对照字幕和画面中的产品信息', rework: '修正错字或画面后重新导出，并逐段复看' },
  ] },
  { title: '音频', rules: [
    { kind: 'audio', min: 1 },
    { kind: 'review', value: '听审片头片尾和人名读音，核对口播稿', rework: '重录读错或截断的句子并重新听审' },
  ] },
]

const prompts: Partial<Record<RequirementKind, string>> = {
  file: '完整文件名，含扩展名', role: '如 cover', review: '说明需人工核对的语气、风格或事实',
  required: '标题或正文中必须出现的短语', forbidden: '标题和正文应避免的短语',
}

function SkillDeclarations({ rules }: { rules: Requirement[] }) {
  return <ul className="req-declarations">{rules.map((rule, index) => {
    const reference = rule.mode === 'reference'
    const role = rule.role === 'body' ? '正文' : rule.role === 'cover' ? '封面' : rule.role
    const value = rule.kind === 'review' ? rule.value : ruleValue({ ...rule, role })
    return <li key={index}>
      <span className="req-mode" data-reference={reference}>{reference ? '参考' : '强制'}</span>
      <strong>{requirementNames[rule.kind]}</strong>
      <div>{rule.platform && platformName(rule.platform) + ' · '}{value}
        {rule.rework && <small>返工办法 · {rule.rework}</small>}
      </div>
    </li>
  })}</ul>
}

function EditorialRequirements({ account, rules, skills, platform, onChange }: Props) {
  const { directory, error: listError, refresh } = useEditorialDirectory(account, platform)
  const [example, setExample] = useState<EditorialProfile>()
  const [loading, setLoading] = useState('')
  const [error, setError] = useState('')
  async function load(item: EditorialListing) {
    setLoading(item.id)
    setError('')
    setExample(undefined)
    try {
      const data = await editorialProfile(account, item.id)
      if (data.version !== item.version || data.name !== item.name || (item.release && !sameRelease(item.release, data))) throw Error('本机技能已更新，请刷新列表后重新载入。')
      if (data.requirements.some(rule => requirementIssue(rule))) throw Error('技能声明不完整，请核对本机安装的技能。')
      setExample(data)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '读取技能声明失败，请重试。')
    } finally { setLoading('') }
  }
  const profiles = directory?.profiles.filter(item => item.platform === platform) ?? []
  const { additions, missing, updated } = packageAdditions(rules, example?.requirements ?? [], skills,
    Object.keys(example?.skills ?? {}), platform)
  const complete = !additions.length && !missing.length
  return <section className="req-example" aria-label="采编技能" style={{ overflowWrap: 'anywhere' }}>
    {!directory && !listError && <small>正在查找适用于{platformName(platform)}的采编技能…</small>}
    {directory && !profiles.length && <small>本机暂无适用于{platformName(platform)}的采编技能。</small>}
    {!!profiles.length && <small>当前账号 · {platformName(platform)}。追加只修改草稿，保留技能声明中的强制项和参考项。</small>}
    <div className="sm-actions">
      {profiles.map(item => <button key={item.id} className="sm-btn" type="button" disabled={!!loading || item.unavailable}
        aria-pressed={example?.method === item.id} onClick={() => load(item)}>
        {loading === item.id ? '读取本机技能中…' : '预览 ' + item.name + ' · v' + item.version + ' · ' + (item.format === 'article' ? '图文' : item.format) + (item.unavailable ? ' · ' + (item.error || '不可用') : '')}
      </button>)}
      {(listError || directory) && <button type="button" className="sm-btn sm-btn--ghost" disabled={!!loading}
        onClick={() => { setError(''); setExample(undefined); refresh() }}>刷新技能列表</button>}
    </div>
    {directory?.diagnostics?.map(message => <small key={message}>{message}</small>)}
    {(error || listError) && <p role="alert">{error || listError}</p>}
    {example && <>
      <div className="req-preview-heading">
        <div>
          <strong>{example.name} v{example.version} · {example.activeVersion ? '当前账号包 v' + example.activeVersion : '尚未启用账号包'}</strong>
          <small role="status">{complete ? '本页已包含全部技能名与要求。' : '可追加 ' + missing.length + ' 个技能、' + additions.length + ' 条要求'}</small>
        </div>
        <button type="button" className="sm-btn req-add" disabled={complete || updated.length > 4000 || additions.length + rules.length > 64}
          onClick={() => onChange([...rules, ...additions], updated)}>追加到本页草稿</button>
      </div>
      {additions.length + rules.length > 64 && <p role="alert">追加后超过 64 条，请先整理重复项</p>}
      {updated.length > 4000 && <p role="alert">追加后技能字段超过 4000 字，请先在「案例与技能」中整理。</p>}
      {example.conflicts?.map((reason, index) => <p role="alert" key={index}>{reason}</p>)}
      {!!additions.length && <SkillDeclarations rules={additions} />}
      {!!missing.length && <small>补入「案例与技能」 · {missing.join('、')}</small>}
      <details><summary>技能来源与完整声明</summary>
        {Object.entries(example.skills).map(([name, digest]) => <p key={name}>{name} · {digest.slice(0, 12)}</p>)}
        <SkillDeclarations rules={example.requirements} />
      </details>
    </>}
  </section>
}

function RuleEditor({ initial, children }: { initial: boolean; children: React.ReactNode }) {
  const [expanded] = useState(initial)
  return <details className="req-item" open={expanded}>{children}</details>
}

export default function PackageRequirements({ account, platform, rules, skills, onChange }: Props) {
  const [result, setResult] = useState<{ rules: Requirement[]; contract?: GenerationContract; error?: string }>()
  const [busy, setBusy] = useState(false)
  const [scope, setScope] = useState('all')
  const matches = (rule:Requirement) => scope==='all'||(scope==='issue'?!!requirementIssue(rule):
    scope==='review'?rule.kind==='review':scope==='reference'?rule.mode==='reference':rule.kind!=='review'&&rule.mode!=='reference')
  const visible=rules.filter(matches)
  function append(next:Requirement[]) {
    setScope('all')
    onChange(next)
  }
  const current = result?.rules === rules ? result : undefined
  const issue = rules.some(rule => requirementIssue(rule))
  const platforms = [...new Set([...PLATFORMS.map(item => item.key), platform,
    ...rules.map(rule => rule.platform)])].filter(Boolean) as string[]
  async function preview() {
    setBusy(true)
    setResult(undefined)
    try {
      const contract = await request<GenerationContract>('/api/operating-accounts/' + encodeURIComponent(account) + '/package/requirements-preview', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ requirements: rules }),
      })
      if (contract.accountId !== account) throw Error('账号已变化，请重新核对')
      setResult({ rules, contract })
    } catch (cause) {
      setResult({ rules, error: cause instanceof Error ? cause.message : '校验失败，请重试' })
    } finally { setBusy(false) }
  }
  return <section className="package-requirements" aria-label="交稿要求">
    <h2 className="sm-section-title">交稿要求</h2>
    {account && platform && <EditorialRequirements key={JSON.stringify([account, platform])} account={account} platform={platform}
      rules={rules} skills={skills} onChange={onChange} />}
    <p>候选可分次补齐。启用需为本平台指定实际篇幅、媒体数量、图位或交付文件等硬指标，并写明独立审校标准和返工办法。参考目标偏离需逐项说明。</p>
    <details>
      <summary>按交付类型添加示例</summary>
      <p>示例只追加到本页草稿。请按实际任务调整，保存候选后再对比和启用。</p>
      <div className="sm-actions">{examples.map(example =>
        <button type="button" className="sm-btn" key={example.title} disabled={rules.length + example.rules.length > 64}
          onClick={() => append([...rules, ...example.rules])}>{example.title}</button>)}</div>
    </details>
    {!rules.length && <p>尚无交稿要求。请添加本平台的硬指标与审校项。</p>}
    {(rules.length>3||scope!=='all')&&<div className="req-tools req-filter">
      <label>筛选交稿要求<select aria-label="筛选交稿要求" value={scope} onChange={e=>setScope(e.target.value)}>
        <option value="all">全部要求</option><option value="hard">强制指标</option><option value="review">人工审校</option>
        <option value="reference">参考目标</option><option value="issue">填写有误</option>
      </select></label>
      <span role="status">显示 {visible.length} / {rules.length} 项</span>
    </div>}
    {rules.map((rule, index) => {
      if (!matches(rule)) return null
      const replace = (next: Requirement) => onChange(rules.map((entry, i) => i === index ? next : entry))
      const error = requirementIssue(rule)
      const hint = activationHint(rule, platform)
      const role = rule.role === 'body' ? '正文' : rule.role === 'cover' ? '封面' : rule.role
      return <RuleEditor key={index} initial={!!error || rules.length < 2}>
        <summary>
          <span><strong>要求 {index + 1} · {requirementNames[rule.kind]}</strong>
            <small>{rule.platform ? platformName(rule.platform) : '全部平台'} · {error || ruleValue({ ...rule, role })}</small>
          </span>
          <span className="req-mode" data-reference={rule.mode==='reference'}>{rule.mode==='reference'?'参考':'必须满足'}</span>
        </summary>
        <div className="req-tools">
          <small>编辑本项</small>
          <button className="sm-btn sm-btn--ghost" type="button" aria-label={'移除要求 ' + (index + 1)}
            onClick={() => onChange(rules.filter((_, i) => i !== index))}>移除</button>
        </div>
        <div className="req-row">
          <label>检查内容<select value={rule.kind} onChange={e => replace({
            kind: e.target.value as RequirementKind, mode: rule.mode, platform: rule.platform,
          })}>{Object.entries(requirementNames).map(([key, title]) => <option key={key} value={key}>{title}</option>)}</select></label>
          <label>适用平台<select value={rule.platform ?? ''} onChange={e => replace({ ...rule, platform: e.target.value || undefined })}>
            <option value="">全部平台</option>
            {platforms.map(key => <option key={key} value={key}>{platformName(key)}</option>)}
          </select></label>
        </div>
        {rule.kind === 'length' && <label>字数口径<select value={rule.metric === 'visible' ? 'visible' : ''} onChange={e => replace({ ...rule, metric: e.target.value ? 'visible' : undefined })}>
          <option value="">正文去空白</option><option value="visible">净正文（去除标记与非正文）</option>
        </select></label>}
        {['images', 'videos', 'audio', 'placements'].includes(rule.kind) && <label>限定用途（选填）
          <select value={rule.role ?? ''} onChange={e => replace({ ...rule, role: e.target.value || undefined })}>
            <option value="">全部用途</option>
            <option value="body">仅正文</option>
            {(rule.kind !== 'placements' || rule.role === 'cover') && <option value="cover">仅封面</option>}
            {rule.role && !['body','cover'].includes(rule.role) && <option value={rule.role}>{rule.role}</option>}
          </select>
          {rule.kind === 'images' && <small>选择「仅正文」时，封面不计入。</small>}
        </label>}
        {['images', 'videos', 'audio', 'placements'].includes(rule.kind) && <details>
          <summary>自定义素材用途</summary>
          <label>用途名称<input maxLength={80} value={rule.role ?? ''} placeholder="留空统计全部用途"
            onChange={e => replace({ ...rule, role: e.target.value || undefined })}/></label>
        </details>}
        {rule.kind === 'placements' && <fieldset>
          <legend>每处图位需要的证据</legend>
          {(Object.keys(evidenceLabels) as (keyof typeof evidenceLabels)[]).map(key =>
            <label key={key}><input type="checkbox" checked={!!rule.evidence?.includes(key)} onChange={(e) => {
              const evidence = e.target.checked ? [...(rule.evidence ?? []), key] : rule.evidence?.filter(item => item !== key)
              replace({ ...rule, evidence: evidence?.length ? evidence : undefined })
            }} />{evidenceLabels[key]}</label>)}
        </fieldset>}
        {rule.kind === 'summary' ? <p>要求提供独立的分享摘要。</p> : isBounded(rule.kind) ? <div className="req-row">
          {(['min', 'max'] as const).map(key => <label key={key}>{key === 'min' ? '下限' : '上限'}（{metricUnits[rule.kind]}）
            <input type="number" min="0" max="10000000" step="1" value={rule[key] ?? ''} placeholder="不限"
              onChange={e => replace({ ...rule, [key]: e.target.value ? e.target.valueAsNumber : undefined })} />
          </label>)}
        </div> : <label>具体要求<input value={rule.value ?? ''} maxLength={1000} placeholder={prompts[rule.kind]}
          onChange={e => replace({ ...rule, value: e.target.value })} /></label>}
        {rule.kind === 'review' && <small>启用时每项标准及返工办法各需至少 6 个文字，且内容应不同。</small>}
        {rule.kind === 'review' && <label>未通过时如何返工
          <textarea value={rule.rework ?? ''} rows={2} maxLength={1000} placeholder="说明补充、修正和复核的具体步骤"
            onChange={e => replace({ ...rule, rework: e.target.value || undefined })} />
        </label>}
        <label>执行方式<select value={rule.mode ?? 'hard'} onChange={e => replace({ ...rule, mode: e.target.value as Requirement['mode'] })}>
          <option value="hard">必须满足</option><option value="reference">参考目标</option>
        </select></label>
        {error ? <p role="alert">{error}</p> : hint && <p className="req-hint">{hint}</p>}
      </RuleEditor>
    })}
    <div className="req-tools">
      <button type="button" className="sm-btn" disabled={rules.length >= 64}
        onClick={() => append([...rules, { kind: 'review', mode: 'hard' }])}>添加审校项</button>
      <button type="button" className="sm-btn" disabled={rules.length >= 64} onClick={() => append([...rules, { kind: 'length' }])}>添加要求</button>
      <button type="button" className="sm-btn" disabled={busy || issue} onClick={preview}>{busy ? '校验中…' : '校验声明'}</button>
    </div>
    {current?.error && <p role="alert">{current.error}</p>}
    {current?.contract && <>
      <p role="status">{current.contract.readiness?.ready ? '声明校验通过，可保存候选并对比版本' : '声明格式已校验，请核对启用条件'}</p>
      {current.contract.readiness?.issues.map(issue => <p key={issue}>{issue}</p>)}
      <RequirementsCheck label="声明预览" preview defaultOpen generationContract={current.contract} />
    </>}
  </section>
}
