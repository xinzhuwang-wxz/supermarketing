import { splitTask } from '../lib/skillMaterials'
import { useState } from 'react'
import { writingScope } from '../lib/generationScope'
import { displayName } from '../lib/skillDisplayNames'
import type { SkillItem } from '../lib/api'
import { skillDescription } from '../lib/skillPresentation'
import SkillBatch from './SkillBatch'

type Props = {
  catalog: SkillItem[]
  skill: string
  owner: string
  persona: string
  count: number
  input: string
  disabled: boolean
  setWorking: (value: boolean) => void
  transfer: (target: string, material: string, count: number) => boolean
  setInput: (value: string, count: number) => void
}

export default function SkillTransfer({ catalog, skill, owner, persona, input, count, disabled, setWorking, transfer, setInput }: Props) {
  const [target, choose] = useState('')
  const [error, fail] = useState('')
  const receiver = catalog.find(item => item.name === target)
  const unavailable = receiver?.needsApi && !receiver.apiConfigured
  const reference = '仅参考 skills/builtin/' + target + '/SKILL.md 的方法，仍按主技能交付。'
  function handoff(material: string, total = 1) {
    if (receiver && !unavailable && !transfer(target, material, total)) fail('草稿未能保存，请检查浏览器存储空间。')
  }
  return <details className="panel skill-transfer" open={skill === 'batch-process'}>
    <summary className="panel-title">{skill === 'batch-process' ? '本机批处理与交接' : '参考其他方法或转交材料'}</summary>
    {skill === 'batch-process' && <SkillBatch target={target} owner={owner} persona={persona} disabled={disabled}
      setWorking={setWorking} receive={receiver && !unavailable ? handoff : undefined} />}
    <label className="field-label">选择其他技能
      <select className="sm-field" disabled={disabled} value={target} onChange={(event) => { choose(event.target.value); fail('') }}>
        <option value="">请选择技能</option>
        {catalog.filter(item => item.name !== skill).map(item => <option key={item.name} value={item.name}>
          {displayName(item.name)}{item.needsApi && !item.apiConfigured ? ' · 待配置' : ''}
        </option>)}
      </select>
    </label>
    {receiver && <>
      <p className="skill-purpose">{skillDescription(receiver.description, target)}</p>
      {unavailable && <p role="status">接收方尚未配置服务，可先参考方法或改选其他技能。</p>}
      <div className="sm-actions">
        <button className="sm-btn" type="button"
          disabled={disabled || splitTask(input, count).records.some(row => row.original.endsWith(reference))}
          onClick={() => {
            const method = (writingScope(input)?.summary ? '材料：' : '') + reference
            setInput([input, method].filter(Boolean).join('\n'), count + 1)
          }}>仅参考方法</button>
        <button className="sm-btn" type="button" disabled={disabled || unavailable || !input.trim()}
          onClick={() => handoff(input, count)}>转交任务草稿</button>
      </div>
      <p className="skill-task-note">参考时沿用当前交稿要求。转交会把材料追加到对方草稿，核对后再提交。</p>
    </>}
    {error && <p className="notice-error" role="alert">{error}</p>}
  </details>
}
