import { Fragment, useState } from 'react'
import { changesByLine } from '../lib/editorial'
import type { Article, Version } from '../lib/useEditorialDesk'

import { differences, versionLabel } from '../lib/editorialDeskVersions'

function Passage({ label, text, other }: { label: string; text: string; other: string }) {
  return <div>
    <small>{label}</small>
    <p>{text ? changesByLine(other, text).map(([prefix, changed, suffix], index) =>
      <Fragment key={index}>{prefix}{changed && <mark>{changed}</mark>}{suffix}</Fragment>) : '—'}</p>
  </div>
}

export function DeskCompare({ article, selected }: { article: Article; selected: Version }) {
  const [key, choose] = useState('')
  const choices = article.versions.filter(v => v.key !== selected.key)
  if (!choices.length) return <small>这篇稿件只有一个可读版本。</small>
  const base = choices.find(v => v.key === key) ?? choices.find(v => v.key === article.final) ?? choices.at(-1)!
  return <details className="sf-desk-compare">
    <summary>对照同稿版本</summary>
    <label>对照版<select value={base.key} onChange={e => choose(e.target.value)}>
      {choices.map(v => <option key={v.key} value={v.key}>{versionLabel(article, v)}</option>)}
    </select></label>
    <Comparison base={base} selected={selected}/>
  </details>
}

function Comparison({ base, selected }: { base: Version; selected: Version }) {
  const changes = differences(base, selected)
  if (!changes.length) return <p>两版标题和正文相同。</p>
  return <div>{changes.map(({ label, left, right }, index) =>
    <section key={index}>
      <h4>{label}</h4>
      <div className="sf-desk-change">
        <Passage label={'对照 · ' + base.label} text={left} other={right}/>
        <Passage label={'本版 · ' + selected.label} text={right} other={left}/>
      </div>
    </section>)}</div>
}
