import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import { changedRange } from '../lib/editorial'
import { shanghaiTime } from '../lib/receiptTime'
import './ManuscriptVersions.css'

const labels = {
  original: '来源原稿', initial: '初稿', confirmed: '已确认终稿',
  manual: '人工登记', unknown: '发表情况待核实', saved: '已保存稿',
}
const delivery = {
  saved: '已存公众号草稿，发表情况待核实', accepted: '渠道已受理，发表情况待核实',
  sent: '渠道已发送，发表情况待核实', deleted: '平台作品已删除',
  published: '平台有发表记录', unknown: '渠道结果待核实',
}
type Edition = {
  revision: number
  kind: keyof typeof labels
  title: string
  body: string
  summary: string
  at: string
  day?: string
  delivery?: keyof typeof delivery
  publishedAt?: string
  savedAt?: string
  titleMatched?: boolean
  images: Array<{
    cover: boolean
    after?: number
    caption?: string
  }>
}

function Picture({ src, label }: { src: string; label: string }) {
  const [failed, fail] = useState(false)
  return <figure>{failed ? <small>原图已变化或暂不可查看</small> :
    <img loading="lazy" src={src} alt={label} onError={() => fail(true)} />}
    <figcaption>{label}</figcaption>
  </figure>
}

type Pair = {
  left?: string
  right?: string
  label: string
}

// Match identical lines in order. Bound the table for unusually long plain-text imports.
function compareLines(a: string, b: string): Pair[] {
  const left = a.split('\n')
  const right = b.split('\n')
  let i = 0, j = 0
  const pairs: Pair[] = []
  function take(l: boolean, r: boolean) {
    const line = l ? i + 1 : j + 1
    pairs.push({ left: l ? left[i++] : undefined, right: r ? right[j++] : undefined, label: '正文第 ' + line + ' 行' })
  }
  while (i < left.length && left[i] === right[j]) take(true, true)
  let m = left.length, n = right.length
  while (m > i && n > j && left[m - 1] === right[n - 1]) { m--; n-- }
  const width = n - j + 1
  const start = i * width + j
  const size = (m - i + 1) * width
  const counts = size <= 500000 ? new Uint32Array(size) : null
  if (counts) {
    for (let x = m - 1; x >= i; x--) {
      for (let y = n - 1; y >= j; y--) {
        const k = x * width + y - start
        counts[k] = left[x] === right[y] ? 1 + counts[k + width + 1] : Math.max(counts[k + 1], counts[k + width])
      }
    }
  }
  while (i < m || j < n) {
    const k = i * width + j - start
    if (i === m) take(false, true)
    else if (j === n || left[i] === right[j]) take(true, j < n)
    else if (counts && counts[k] > counts[k + width + 1]) {
      const skipLeft = counts[k + width] === counts[k]
      take(skipLeft, !skipLeft)
    } else take(true, true)
  }
  while (i < left.length) take(true, true)
  return pairs
}

function highlighted(value: string, before?: string) {
  if (before === undefined || before === value) return value
  const [start, change, end] = changedRange(before, value)
  return <>{start}{change && <mark>{change}</mark>}{end}</>
}

function lineText(value: string, before?: string, comparing = false) {
  const prefix = /^(#{1,6}[ \t]+|>[ \t]?)/.exec(value)?.[0] || ''
  const text = value.slice(prefix.length)
  const other = before?.replace(/^(#{1,6}[ \t]+|>[ \t]?)/, '')
  const source = /^(.+?)\s+·\s+(https?:\/\/[^\s<>"']+)\s*$/i.exec(text)
  if (source) {
    try {
      const url = new URL(source[2])
      if (!url.username && !url.password) {
        const prior = other?.split(/\s+·\s+/).at(-1)
        const changedUrl = comparing && prior && /^https?:\/\//i.test(prior) && prior !== source[2]
        const [head, middle, tail] = changedUrl ? changedRange(prior, source[2]) : ['', '', '']
        const link = <a href={url.href} target="_blank" rel="noopener noreferrer">{source[1]} · {url.host}</a>
        return <div className="ms-version-source">
          {before !== undefined && before !== value ? <mark>{link}</mark> : link}
          {changedUrl && <div>网址变化 · {head.length > 8 && '…'}{head.slice(-8)}
            <mark>{middle.length > 24 ? middle.slice(0, 24) + '…' : middle || '此处为空'}</mark>
            {tail.slice(0, 8)}{tail.length > 8 && '…'}</div>}
          <details><summary>完整网址</summary>{highlighted(source[2], prior)}</details>
        </div>
      }
    } catch { /* Keep malformed source lines as text. */ }
  }
  const body = highlighted(text, other)
  if (prefix.startsWith('#') && text) return <h5>{body}</h5>
  if (prefix.startsWith('>') && text) return <blockquote>{body}</blockquote>
  return <div className="ms-version-line">{prefix}{body}</div>
}

function Differences({ row, peer, lines }: { row: Edition; peer: Edition; lines: Pair[] }) {
  const edits = [
    { label: '标题', left: row.title, right: peer.title },
    { label: '摘要', left: row.summary, right: peer.summary },
    ...lines,
  ].filter(pair => pair.left !== pair.right)
  if (!edits.length) return <p>标题、摘要和正文相同。配图请在全文中核对。</p>
  return edits.map(({ label, left, right }, index) => {
    const formatting = left !== undefined && right !== undefined &&
      left.replace(/^(#{1,6}|>)\s*/, '').replace(/\s/g, '') === right.replace(/^(#{1,6}|>)\s*/, '').replace(/\s/g, '')
    const only = left === undefined ? peer : right === undefined ? row : undefined
    function side(kind: Edition['kind'], value?: string, other?: string) {
      if (value === undefined) return null
      return <div>{!only && <small>{labels[kind]}</small>}
        {value === '' ? <mark>{label.startsWith('正文') ? '空行' : '未填写'}</mark>
          : formatting || !value.trim() ? <p>{highlighted(value.replace(/ /g, '·').replace(/\t/g, '⇥'),
            other?.replace(/ /g, '·').replace(/\t/g, '⇥') ?? '')}</p>
            : label.startsWith('正文') ? lineText(value, other ?? '', true) : <p>{highlighted(value, other ?? '')}</p>}
      </div>
    }
    return <section className="ms-version-change" key={index}>
      <strong>{label}{formatting && ' · 格式变化'}{only && ' · 仅见于' + labels[only.kind]}</strong>
      {side(row.kind, left, right)}{side(peer.kind, right, left)}
    </section>
  })
}

function Copy({ row, base, path, revision, lines, reverse }: {
  row: Edition
  base?: Edition
  path: string
  revision: number
  lines: Pair[]
  reverse?: boolean
}) {
  return <article key={row.revision}>
    <small>{labels[row.kind]} · {shanghaiTime(row.at).slice(0, 16) || '时间待核实'}</small>
    {row.kind === 'manual' && <p>登记日期 {row.day || '待核实'} · 人工回填，平台结果另行核对</p>}
    {row.savedAt && <p>存入草稿箱 · {shanghaiTime(row.savedAt).slice(0, 16)}</p>}
    {row.delivery && <p>{delivery[row.delivery]} {shanghaiTime(row.publishedAt || '').slice(0, 16)}
      {row.delivery === 'published' && (row.titleMatched
        ? ' · 以下为存稿时的内容' : ' · 发表内容与存稿是否一致待核实')}</p>}
    <h4>{highlighted(row.title, base?.title)}</h4>
    {row.summary && <p>摘要 · {highlighted(row.summary, base?.summary)}</p>}
    {lines.map(({ left, right }, index) => {
      const value = reverse ? right : left
      const other = reverse ? left : right
      return value !== undefined && <div key={index}>{lineText(value, base ? other ?? '' : undefined)}</div>
    })}
    <div className="ms-version-images">{row.images.map((image, i) => {
      const position = image.cover ? '封面'
        : image.after === 0 ? '正文开头' : image.after ? '第 ' + image.after + ' 段后' : '配图 ' + (i + 1)
      const src = path + '/' + row.revision + '/images/' + i
      return <Picture key={src} src={src + '?revision=' + revision} label={[position, image.caption].filter(Boolean).join(' · ')} />
    })}</div>
  </article>
}

function Browse({ url, revision }: { url: string; revision: number }) {
  const [rows, setRows] = useState<Edition[]>()
  const [selected, select] = useState(0)
  const [changes, filter] = useState(false)
  const [compare, toggle] = useState(false)
  const [retry, reload] = useState(0)
  useEffect(() => {
    const abort = new AbortController()
    request<Edition[]>(url + '?revision=' + revision, { signal: abort.signal, cache: 'no-store' })
      .then(data => { if (!abort.signal.aborted) setRows(data) })
      .catch(() => { if (!abort.signal.aborted) setRows([]) })
    return () => abort.abort()
  }, [url, revision, retry])
  if (!rows) return <small role="status">正在读取版本…</small>
  if (!rows.length) return <p role="alert">请核对当前账号，刷新稿件后再查看。
    <button className="sm-btn" onClick={() => { setRows(undefined); reload(retry + 1) }}>重试</button></p>
  const row = rows[selected]
  const initial = rows.find(r => r.kind === 'initial') || rows.find(r => r.kind === 'original')
  const peer = row === initial || row.kind === 'original' ? rows[0] : initial
  const lines = compare && peer ? compareLines(row.body, peer.body) : row.body.split('\n').map(left => ({ left, label: '' }))
  return <div className="ms-versions">
    <select className="sm-field" aria-label="查看稿件版本" value={selected} onChange={e => select(Number(e.target.value))}>
      {rows.map((r, i) => <option key={r.revision} value={i}>
        {labels[r.kind]}{r.revision > 0 && ' · 版本 ' + r.revision}{!i && '（当前）'}
      </option>)}
    </select>
    {!initial && <small>没有可核对的初稿记录</small>}
    <div className="sm-actions">
      {peer && peer !== row && <button className="sm-btn" aria-pressed={compare} onClick={() => { toggle(!compare); filter(false) }}>
        {compare ? '结束对照' : peer === rows[0] ? '与当前版对照' : '与' + labels[peer.kind] + '对照'}</button>}
      {compare && peer && <button className="sm-btn" aria-pressed={changes} onClick={() => filter(!changes)}>
        {changes ? '查看全文' : '只看文字变化'}</button>}
    </div>
    <div className="ms-versions-reader" key={selected + ':' + changes} tabIndex={0}>
      {compare && changes && peer ? <Differences row={row} peer={peer} lines={lines} /> : <>
        <Copy lines={lines} row={row} base={compare ? peer : undefined} path={url} revision={revision} />
        {compare && peer && <Copy lines={lines} reverse row={peer} base={row} path={url} revision={revision} />}
      </>}
    </div>
  </div>
}

type Props = {
  source: string
  variant: string
  revision: number
}

export default function ManuscriptVersions({ source, variant, revision }: Props) {
  const [open, setOpen] = useState(false)
  const url = '/api/manuscripts/' + encodeURIComponent(source) + '/variants/' + encodeURIComponent(variant) + '/edits/versions'
  return <details className="ms-fold" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>版本回看<small>原稿、终稿与发表记录</small></summary>
    {open && <Browse url={url} revision={revision} />}
  </details>
}
