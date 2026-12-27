import { useState } from 'react'
import { checkFiles, type Material } from '../lib/skillMaterials'
import './TaskMaterials.css'

type Props = {
  records: Material[]
  remove: (index: number) => void
}

export default function TaskMaterials({ records, remove }: Props) {
  const [expanded, setExpanded] = useState(false)
  return <section className="task-materials" aria-label="随任务提交的材料">
    {records.map((row, index) => <div className="task-material" key={index}>
      <div><strong>{row.label}</strong>
        {(expanded || row.file) && <p>{row.detail}</p>}
      </div>
      <button className="sm-btn sm-btn--ghost" type="button" aria-label={'移除' + row.label}
        onClick={() => remove(index)}>移除</button>
    </div>)}
    {expanded && records.some(row => row.file) && <p>{checkFiles}</p>}
    <button className="sm-btn sm-btn--ghost" type="button" aria-expanded={expanded}
      onClick={() => setExpanded(!expanded)}>{expanded ? '收起任务详情' : '查看完整任务'}</button>
  </section>
}
