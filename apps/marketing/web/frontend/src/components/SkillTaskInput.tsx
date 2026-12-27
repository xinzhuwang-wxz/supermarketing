import type { RefObject } from 'react'
import TaskMaterials from './TaskMaterials'
import { joinTask, splitTask } from '../lib/skillMaterials'
import contracts from '../lib/skillContracts.json'

function contractsForInput(skill: string) {
  const questions: Record<string, string> = {
    'skill-content-matrix': '想吸引哪类读者？围绕哪些主题、用哪些形式、准备多少期内容？',
    'skill-competitor-analysis': '列出要比较的账号或作品、观察时间和想了解的差异。',
    'skill-publish-checklist': '粘贴待发稿件，说明目标账号、平台、计划发布时间与素材授权。',
    'skill-article-outline': '读者遇到了什么问题？写出主要观点、事实依据和目标篇幅。',
    'ai-image-gen': '描述画面主体、背景和比例。使用参考图时请说明授权范围。',
    'skill-ugc-discovery': '提供已获准使用的匿名评论，说明想寻找的场景和使用范围。',
    'copywriting': '写给谁看？有哪些已核实的卖点？希望读者看完后做什么？',
  }
  if (Object.hasOwn(questions, skill)) return questions[skill]
  const entry = Object.hasOwn(contracts, skill) ? contracts[skill as keyof typeof contracts] : ''
  if (!entry) return '写下目标、已有材料和交付要求'
  return '请提供' + entry.split(' → ')[0] + '，再说明使用场景和具体要求。'
}

type Props = {
  field: RefObject<HTMLTextAreaElement | null>
  input: string
  count: number
  onChange: (input: string, count: number) => void
  placeholder?: string
  skill: string
}

export default function SkillTaskInput({ field, input, count, onChange, placeholder, skill }: Props) {
  const { text, records } = splitTask(input, count)
  return <>
    <textarea id="skill-prompt" ref={field} className="sm-field" rows={5}
      aria-label="任务内容" placeholder={placeholder || contractsForInput(skill)}
      value={text} onChange={e => onChange(joinTask(e.target.value, records), records.length)} />
    {!!records.length && <TaskMaterials records={records}
      remove={index => onChange(joinTask(text, records.filter((_, i) => i !== index)), records.length - 1)} />}
  </>
}
