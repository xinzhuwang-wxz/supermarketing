import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { request } from '../lib/api'
import { loadChatEdit, saveChatEdit } from '../lib/store'
import type { GenerationReport, GenerationResult, GenerationReview } from '../lib/generationContract'
import { useAccountEpoch } from './useChatRequirements'
import RequirementsCheck from './RequirementsCheck'

type Unit = { id: string; title: string; path: string; report: GenerationReport }
type Receipt = GenerationResult & {
  generationReport?: (GenerationReport & { units?: Unit[]; reusedImages?: string[][] }) | null
  documents?: { path: string; body: string }[]
  reviewHistory?: Record<string, GenerationReview[]>
  paths: string[]
  edit?: string
  fileBody?: string
  replyDigest?: string
  stale?: boolean
  deliveryReady?: boolean
  revision?: number
}

async function hash(text: string) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('')
}

type CheckProps = {
  session: string
  turn: string
  reply: string
  children?: (draftOnly: boolean) => ReactNode
}

export function ChatChecks(props: CheckProps) {
  return <TurnChecks key={JSON.stringify([props.session, props.turn, props.reply])} {...props} />
}

function TurnChecks({ session, turn, reply, children }: CheckProps) {
  const [epoch, reload] = useAccountEpoch()
  const currentEpoch = useRef<number | null>(epoch)
  useLayoutEffect(() => {
    currentEpoch.current = epoch
    return () => { currentEpoch.current = null }
  }, [epoch])
  const [state, set] = useState<{ epoch: number; data?: Receipt; error?: string }>()
  const editKey = JSON.stringify([session, turn])
  const [edit, setEdit] = useState(() => loadChatEdit(editKey))
  const draft = edit?.body
  const [fileIndex, setFileIndex] = useState(edit?.fileIndex ?? 0)
  const [saving, setSaving] = useState(false)
  const [copy, setCopy] = useState<{ epoch: number; message: string }>()
  const copyResult = copy?.epoch === epoch ? copy.message : ''
  const setCopyResult = (message: string) => setCopy({ epoch, message })
  const root = '/api/chat/jobs/' + encodeURIComponent(turn)
  useEffect(() => {
    const controller = new AbortController()
    request<Receipt>(root + '/requirements?sessionId=' + encodeURIComponent(session), { signal: controller.signal })
      .then(async (data) => {
        if (!data.replyDigest || data.replyDigest !== await hash(reply)) throw new Error('当前回复与原轮次不一致，无法沿用检查结果')
        if (!controller.signal.aborted) set({ epoch, data })
      }).catch((error) => {
        if (!controller.signal.aborted) set({ epoch, error: error instanceof Error && !(error instanceof TypeError)
          ? error.message : '无法读取本轮交稿记录，请重试' })
      })
    return () => controller.abort()
  }, [epoch, session, root, reply])
  if (state?.epoch !== epoch) return <p role="status">正在核对交稿记录…</p>
  const result = state.data
  if (!result) return <p role="alert">{state.error}<button className="sm-btn" type="button" onClick={reload}>查回检查记录</button></p>
  const digest = result.generationReport?.digest || ''
  const changed = !!edit && edit.digest !== digest
  const setDraft = (body?: string) => {
    const next = body === undefined ? undefined : { body, digest, fileIndex }
    setEdit(next)
    saveChatEdit(editKey, next)
  }
  const check = async (review?: GenerationReview, unitId?: string) => {
    if (changed) throw new Error('原稿已经改变，请先核对未保存的手改内容。')
    setSaving(true)
    try {
      const data = await request<Receipt>(root + '/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sessionId: session, baseDigest: result.generationReport?.digest || '', body: draft,
          fileIndex: draft !== undefined && result.documents ? fileIndex : undefined, unitId, review }),
      })
      if (currentEpoch.current !== epoch) return
      setCopy(undefined)
      set({ epoch, data })
      const waiting = loadChatEdit(editKey)
      if (waiting && waiting.body === draft && waiting.digest === edit?.digest && waiting.fileIndex === fileIndex) setDraft(undefined)
    } finally { setSaving(false) }
  }
  async function copyEdited() {
    try {
      const latest = await request<Receipt>(root + '/requirements?sessionId=' + encodeURIComponent(session))
      if (currentEpoch.current !== epoch) return
      if (!latest.deliveryReady || latest.generationReport?.digest !== result?.generationReport?.digest || !latest.edit) {
        reload()
        return
      }
      await navigator.clipboard.writeText(latest.edit)
      setCopyResult('已复制手改版')
    } catch { setCopyResult('未能核对或复制手改版，请刷新检查记录') }
  }
  const revised = !!result.revision
  const dirty = draft !== undefined
  const documents = result.documents
  const units = result.generationReport?.units
  const currentFile = documents?.[fileIndex] ?? documents?.[0]
  const editable = !result.paths.length || result.fileBody !== undefined || !!currentFile
  const pending = !result.deliveryReady || dirty
  return <>
    <p className="chat-draft-state" role="status">
      {revised ? '原回复 · 已另存手改版' : pending ? '待核对稿 · 尚未交付' : '本版已核对 · 发布另需确认'}
    </p>
    {children?.(pending || revised)}
    <div className="chat-requirements-result">
      {result.paths.length > 0 && <p>本轮实物
        {result.paths.map(path => pending ? <span key={path}> · {path.split('/').at(-1)}</span>
          : <a key={path} href={'#/outputs/' + path.split('/').map(encodeURIComponent).join('/')}>{path.split('/').at(-1)}</a>)}
      </p>}
      {changed && <div role="alert">
        <p>原稿已更新。已保留旧版手改内容，请复制需要的部分后再编辑新稿。</p>
        <textarea className="sm-field" readOnly aria-label="旧版手改内容" value={draft} rows={5} />
        <button className="sm-btn" type="button" onClick={() => {
          if (!window.confirm('放弃保留的旧版手改内容？')) return
          setDraft(undefined)
          setFileIndex(0)
        }}>放弃旧版手改</button>
      </div>}
      {editable && !changed && <details>
        <summary>{revised ? '查看与编辑手改版' : result.fileBody !== undefined ? '手改交付文件并复验' : '手改回复并复验'}</summary>
        {documents && <label>待修订文件
          <select className="sm-field" value={fileIndex} disabled={saving || dirty} onChange={event => setFileIndex(Number(event.target.value))}>
            {documents.map((doc, i) => <option key={doc.path} value={i}>{i + 1} · {doc.path.split('/').at(-1)}</option>)}
          </select>
        </label>}
        <textarea className="sm-field" aria-label="手改版正文" rows={7} disabled={saving}
          value={draft ?? currentFile?.body ?? result.fileBody ?? result.edit ?? reply} onChange={event => setDraft(event.target.value)} />
        <small>点击重新检查保存手改版，保留原稿。复验不调用模型。</small>
        {dirty && <button type="button" className="sm-btn" disabled={saving} onClick={() => {
          if (window.confirm('放弃本次未保存的修改？')) setDraft(undefined)
        }}>放弃本次修改</button>}
      </details>}
      {result.edit && !pending && <button type="button" className="sm-btn" onClick={() => void copyEdited()}>复制已核对的手改版</button>}
      {copyResult && !pending && <p role="status">{copyResult}</p>}
      {!result.generationReport && <p role="alert">本轮未能完成检查，请核对文件后重新检查。</p>}
      {units ? <section aria-label="逐篇交稿检查">
        <p>共 {units.length} 篇 · {units.filter(unit => unit.report.status === 'passed').length} 篇已核对</p>
        {result.generationReport?.checks.filter(row => row.kind === 'missing').map(row =>
          <p role="alert" key={row.id}>{row.message}</p>)}
        {result.generationReport?.reusedImages?.map((group, i) => <p key={i}>
          共用同一张正文图，请分别核对用途和许可 · {units.filter(unit => group.includes(unit.id)).map(unit => unit.title).join('、')}
        </p>)}
        {units.map((unit, index) => <RequirementsCheck key={unit.id} generationContract={result.generationContract}
          generationReport={unit.report} generationReviewHistory={result.reviewHistory?.[unit.id]}
          stale={result.stale || dirty} disabled={saving} defaultOpen={false}
          onCheck={review => check(review, unit.id)} label={`第 ${index + 1} 篇 · ${unit.title}`} />)}
      </section> : <RequirementsCheck {...result} generationReviewHistory={result.reviewHistory?.['']}
        stale={result.stale || dirty} disabled={saving} onCheck={check} defaultOpen={false}
        label={revised ? '手改版交稿检查' : '交稿检查'} />}
      {!dirty && <button type="button" className="sm-btn sm-btn--ghost" disabled={saving} onClick={reload}>刷新检查记录</button>}
    </div>
  </>
}
