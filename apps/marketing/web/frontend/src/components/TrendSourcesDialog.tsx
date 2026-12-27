// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { ApiError, fetchTrendManagement, updateTrendSource } from '../lib/api'
import type { TrendManagedSource, TrendSourceEdit } from '../lib/api'
import { cycleDialogFocus } from '../lib/navigationFocus'
import SettingsSelect from './SettingsSelect'

type EditDraft = {
  id: string
  type: TrendManagedSource['type']
  originalLabel: string
  original: TrendSourceEdit
  label: string
  refresh: string
  url: string
  method: string
  headers: string
  body: string
  scriptCode: string
  scriptName: string
}

function sourceIssue(message: string, fallback: string) {
  return /[一-龥]/.test(message) && !/Traceback|Error:|\n\s*at /.test(message) ? message : fallback
}

function parseHeaders(input: string) {
  const parsed: unknown = JSON.parse(input)
  if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object' || Object.values(parsed).some(value => typeof value !== 'string')) {
    throw new Error('请求头需要填写 JSON 字符串映射，例如 {"Authorization":"Bearer ${TOKEN}"}。')
  }
  return parsed
}

export default function TrendSourcesDialog({ onClose, onChanged }: { onClose: () => void; onChanged: (addedId?: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const errorBox = useRef<HTMLDivElement>(null)
  const alive = useRef(true)
  const [sources, setSources] = useState<TrendManagedSource[]>([])
  const [template, setTemplate] = useState('')
  const [scriptCode, setScriptCode] = useState('')
  const [scriptName, setScriptName] = useState('collector.py')
  const [maxScriptBytes, setMaxScriptBytes] = useState(65536)
  const fileInput = useRef<HTMLInputElement>(null)
  const [readingScript, setReadingScript] = useState(false)
  const [warnings, setWarnings] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [loadFailed, setLoadFailed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [findSource,setFindSource]=useState('')
  const [needsRefresh, setNeedsRefresh] = useState(false)
  const [removing, setRemoving] = useState('')
  const [adding, setAdding] = useState(false)
  const addLabel = useRef<HTMLInputElement>(null)
  const addButton = useRef<HTMLButtonElement>(null)
  const [kind, setKind] = useState('rss')
  const [label, setLabel] = useState('')
  const [url, setUrl] = useState('')
  const [method, setMethod] = useState('GET')
  const [headers, setHeaders] = useState('{}')
  const [body, setBody] = useState('{}')
  const [refresh, setRefresh] = useState(300)
  const [draft, setDraft] = useState<EditDraft | null>(null)
  const draftLabel = useRef<HTMLInputElement>(null)
  const editingId = draft?.id
  const latestSource = sources.find(source => source.id === editingId)
  const latestEdit = latestSource?.type === draft?.type ? latestSource?.edit : undefined
  const draftIsStale = draft !== null && latestEdit?.revision !== draft.original.revision

  const generation = useRef(0)
  const reload = useCallback(async () => {
    const id = ++generation.current
    const result = await fetchTrendManagement()
    if (!alive.current || id !== generation.current) return
    setSources(result.sources); setWarnings(result.warnings)
    setTemplate(result.python_template); setMaxScriptBytes(result.script_max_bytes)
    setScriptCode(prev => prev || result.python_template)
  }, [])
  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      await reload()
      if (alive.current) { setLoadFailed(false); setNeedsRefresh(false) }
    } catch (e: unknown) {
      if (alive.current) {
        setLoadFailed(true)
        setError(sourceIssue(e instanceof Error ? e.message : '', '无法读取来源，请检查连接后重试。'))
      }
    } finally { if (alive.current) setLoading(false) }
  }, [reload])
  useEffect(() => {
    alive.current = true
    const element = dialog.current
    element?.showModal()
    const first = window.setTimeout(() => void load(), 0)
    return () => { window.clearTimeout(first); alive.current = false; element?.close() }
  }, [load])
  useEffect(() => { if (adding) addLabel.current?.focus() }, [adding])
  useEffect(() => { if (editingId) draftLabel.current?.focus() }, [editingId])
  useEffect(() => { if (error) errorBox.current?.focus() }, [error])

  const reconcile = async () => {
    await load()
    if (alive.current && needsRefresh) onChanged()
  }

  const mutate = async (value: Record<string, unknown>, added = false) => {
    if (busy || needsRefresh) return
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await updateTrendSource(value)
      onChanged(added || value.enabled === true ? result.id : undefined)
      if (alive.current) {
        if (added) {
          setKind('rss'); setAdding(false); setFindSource(''); setRefresh(300)
          setLabel(''); setUrl(''); setHeaders('{}'); setBody('{}'); setMethod('GET')
          setScriptCode(template); setScriptName('collector.py')
        }
        if (value.action === 'edit') setDraft(null)
        setRemoving(''); setNotice(added ? '已添加，热点雷达会自动选中这个来源。' : '已保存。')
        await load()
      }
    } catch (e: unknown) {
      if (!alive.current) return
      const message = sourceIssue(e instanceof Error ? e.message : '', '未确认保存结果，请先重新读取来源核对。')
      if (value.action === 'edit' && e instanceof ApiError && e.status === 409) {
        try {
          await reload()
        } catch {
          if (alive.current) setError(`${message}，数据源列表刷新失败，请重试。`)
          return
        }
      }
      if (value.action === 'toggle' && alive.current) {
        setNeedsRefresh(true)
        setError('未确认来源是否已' + (value.enabled ? '启用' : '停用') + '。请重新读取状态后再操作。')
      } else if (alive.current) setError(message)
    } finally { if (alive.current) setBusy(false) }
  }

  const readScript = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (!file || readingScript) return
    setReadingScript(true)
    try {
      if (!/\.py$/i.test(file.name) || file.size > maxScriptBytes) throw new Error()
      const code = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
      if (!alive.current) return
      if (draft) {
        if (!code.trim()) {
          setError('请选择包含采集代码的 .py 文件。')
          return
        }
        setDraft(current => current?.id === draft.id ? { ...current, scriptCode: code, scriptName: file.name } : current)
      } else {
        setScriptCode(code)
        setScriptName(file.name)
        setLabel(prev => prev || file.name.replace(/\.py$/i, '').slice(0, 80))
      }
      setError('')
    } catch {
      if (alive.current) setError('无法读取脚本，请选择不超过 64 KiB 的 UTF-8 .py 文件。')
    } finally {
      if (alive.current) setReadingScript(false)
    }
  }

  const validateScript = (code: string) => {
    if (!code.trim() || new TextEncoder().encode(code).length > maxScriptBytes) {
      throw new Error('请填写采集代码，UTF-8 脚本上限为 64 KiB。')
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (readingScript) return
    try {
      if (!label.trim()) { addLabel.current?.focus(); throw new Error('请输入来源名称。') }
      if (kind !== 'python' && !/^https?:\/\//i.test(url.trim())) throw new Error('请填写以 https:// 或 http:// 开头的完整地址。')
      const value: Record<string, unknown> = { action: 'add', label: label.trim(), type: kind, refresh_seconds: refresh }
      if (kind === 'python') {
        validateScript(scriptCode)
        value.script_name = scriptName
        value.script_code = scriptCode
      }
      else {
        value.url = url.trim()
        value.headers = parseHeaders(headers)
        if (kind === 'http') {
          value.method = method
          if (method === 'POST') value.body = JSON.parse(body)
        }
      }
      void mutate(value, true)
    } catch (e: unknown) {
      setError(e instanceof SyntaxError ? '高级设置中的格式有误，请检查请求头和请求正文。'
        : e instanceof Error ? e.message : '请核对来源信息。')
    }
  }

  const startEdit = (source: TrendManagedSource) => {
    if (!source.edit) return
    setError(''); setNotice(''); setRemoving('')
    setDraft({
      id: source.id, type: source.type, originalLabel: source.label, original: source.edit,
      label: source.label, refresh: String(source.edit.refresh_seconds), url: '',
      method: source.edit.method ?? 'GET', headers: '', body: '', scriptCode: '', scriptName: '',
    })
  }

  const refreshDraft = () => {
    if (!draft || !latestSource || !latestEdit) return
    setDraft({
      ...draft,
      originalLabel: latestSource.label,
      original: latestEdit,
      label: draft.label === draft.originalLabel ? latestSource.label : draft.label,
      refresh: draft.refresh === String(draft.original.refresh_seconds) ? String(latestEdit.refresh_seconds) : draft.refresh,
      method: draft.method === draft.original.method && !draft.body.trim() ? latestEdit.method ?? 'GET' : draft.method,
    })
    setError('')
  }

  const submitEdit = (event: FormEvent) => {
    event.preventDefault()
    if (!draft || draftIsStale || readingScript) return
    try {
      const value: Record<string, unknown> = {
        action: 'edit', id: draft.id, revision: draft.original.revision,
        label: draft.label.trim(), refresh_seconds: Number(draft.refresh),
      }
      if (!value.label) throw new Error('请输入数据源名称。')
      if (draft.type === 'python' && draft.original.script_replaceable && draft.scriptCode.trim()) {
        validateScript(draft.scriptCode)
        value.script_code = draft.scriptCode
        value.script_name = draft.scriptName || draft.original.script_name || 'collector.py'
      }
      if (draft.type !== 'python') {
        if (draft.url.trim()) value.url = draft.url.trim()
        if (draft.headers.trim()) value.headers = parseHeaders(draft.headers)
      }
      if (draft.type === 'http') {
        value.method = draft.method
        if (draft.method === 'POST' && draft.body.trim()) value.body = JSON.parse(draft.body)
      }
      void mutate(value)
    } catch (e: unknown) {
      setError(e instanceof SyntaxError ? '请检查请求头和请求正文的 JSON 格式。' : e instanceof Error ? e.message : '无法保存数据源。')
    }
  }

  const scriptPicker = <input ref={fileInput} type="file" accept=".py" hidden aria-label="选择 Python 脚本" onChange={readScript} />

  const cancelAdd = () => {
    if ((label || url || headers !== '{}' || body !== '{}' || scriptCode !== template || refresh !== 300) &&
      !window.confirm('放弃正在填写的来源？')) return
    setAdding(false)
    setLabel(''); setUrl(''); setKind('rss'); setRefresh(300)
    setMethod('GET'); setHeaders('{}'); setBody('{}'); setScriptCode(template); setScriptName('collector.py')
    setError('')
    requestAnimationFrame(() => addButton.current?.focus())
  }

  function sourceName(source: TrendManagedSource) {
    const same = sources.filter(row => row.label === source.label)
    if (same.length < 2) return source.label
    const siblings = same.filter(row => row.builtin === source.builtin)
    const number = siblings.length > 1 ? ' ' + (siblings.indexOf(source) + 1) : ''
    return source.label + '（' + (source.builtin ? '内置' : '自定义') + number + '）'
  }

  const close = () => {
    if (busy || readingScript) return
    const changed = draft || label || url || refresh !== 300 || headers !== '{}' || body !== '{}' || scriptCode !== template
    if (!changed || window.confirm('放弃未保存的数据源修改？')) {
      if (needsRefresh) onChanged()
      onClose()
    }
  }
  return <dialog ref={dialog} className="trend-manager" aria-labelledby="trend-manager-title"
    onKeyDown={cycleDialogFocus}
    onClick={(event) => {
      if (event.target !== event.currentTarget) return
      const { left, top, right, bottom } = event.currentTarget.getBoundingClientRect()
      if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) close()
    }}
    onCancel={(event) => { event.preventDefault(); close() }}>
    <div className="trend-manager-head"><h2 id="trend-manager-title">数据源</h2><button className="sm-btn" disabled={busy || readingScript} onClick={close}>关闭</button></div>
    {error && <div ref={errorBox} tabIndex={-1} className="trend-manager-error" role="alert">{error}
      {needsRefresh && !loadFailed && <button type="button" className="sm-btn" disabled={loading}
        onClick={() => void reconcile()}>重新读取状态</button>}
    </div>}
    {notice && <div className="trend-manager-notice" role="status">{notice}</div>}
    {warnings.map((warning, i) => <p className="trend-manager-error" key={i}>
      {sourceIssue(warning, '部分来源未能载入，请重新读取。')}
    </p>)}
    {loading ? <p role="status">正在加载数据源…</p> : loadFailed
      ? <button className="sm-btn" onClick={() => void reconcile()}>重试读取</button>
      : <>
        {!draft && !adding && sources.length > 0 && <section className="trend-manager-list" aria-label="已配置来源">
          <div className="trend-manage-tools">
            <input className="sm-field" type="search" value={findSource} placeholder="按名称查找来源" aria-label="查找数据源" onChange={e=>setFindSource(e.target.value)}/>
            <button type="button" ref={addButton} className="sm-btn sm-btn--primary" disabled={busy || needsRefresh}
              onClick={() => { setNotice(''); setRemoving(''); setError(''); setAdding(true) }}>添加来源</button>
          </div>
          <p className="trend-manager-hint">共 {sources.length} 个共享来源
            {!needsRefresh && '，已启用 ' + sources.filter(row => row.enabled).length + ' 个'}</p>
          {!sources.some(s => s.label.toLowerCase().includes(findSource.toLowerCase().trim())) && <p role="status">
            没有匹配的来源
            <button type="button" className="sm-btn sm-btn--ghost" onClick={() => setFindSource('')}>清除搜索</button>
          </p>}
          {sources.filter(s=>s.label.toLowerCase().includes(findSource.toLowerCase().trim())).map(source => <div key={source.id} className="trend-manager-row">
            <div>
              <strong>{sourceName(source)}</strong>
              <span>{source.builtin ? '内置' : '自定义'} · {needsRefresh ? '待核对' : source.enabled ? '已启用' : '已停用'}</span>
            </div>
            <button className="sm-btn" disabled={busy || needsRefresh} aria-label={(source.enabled ? '停用' : '启用') + sourceName(source)}
              onClick={() => { setRemoving(''); void mutate({ action: 'toggle', id: source.id, enabled: !source.enabled }) }}>
              {source.enabled ? '停用' : '启用'}
            </button>
            {source.edit && removing !== source.id && <button className="sm-btn" disabled={busy || needsRefresh}
              aria-label={'编辑' + sourceName(source)} onClick={() => startEdit(source)}>编辑</button>}
            {!source.builtin && (removing === source.id ? <>
              <button className="sm-btn sm-btn--danger" disabled={busy}
                onClick={() => { void mutate({ action: 'delete', id: source.id }) }}>确认删除</button>
              <button className="sm-btn" disabled={busy} onClick={() => setRemoving('')}>取消</button>
            </> : <button className="sm-btn sm-btn--ghost" disabled={busy || needsRefresh}
              aria-label={'删除' + sourceName(source)} onClick={() => setRemoving(source.id)}>删除</button>)}
          </div>)}
        </section>}
        {draft ? <form onSubmit={submitEdit} className="trend-manager-form" aria-busy={busy} aria-labelledby="trend-edit-title">
          <h3 id="trend-edit-title">编辑来源 · {latestSource ? sourceName(latestSource) : draft.originalLabel}</h3>
          {draftIsStale && (latestEdit
            ? <button className="sm-btn" type="button" disabled={busy} onClick={refreshDraft}>合并最新配置，保留已修改字段</button>
            : <p className="trend-manager-error" role="status">此来源已无法编辑。</p>)}
          <div className="trend-manager-fields">
            <label>名称<input ref={draftLabel} className="field sm-field" required maxLength={80} disabled={busy} value={draft.label} onChange={e => setDraft({ ...draft, label: e.target.value })} /></label>
            <label>刷新间隔（秒）<input className="field sm-field" type="number" min={1} max={86400} step="any" required disabled={busy} value={draft.refresh} onChange={e => setDraft({ ...draft, refresh: e.target.value })} /></label>
          </div>
          {draft.type === 'python' && !draft.original.script_replaceable && draft.scriptCode.trim() && <p className="trend-manager-hint" role="status">此来源当前只允许修改名称和刷新间隔，保存时将保留已配置的脚本。</p>}
          {draft.type === 'python' && draft.original.script_replaceable && <>
            <div className="trend-script-toolbar">
              {draft.original.script_name && <span>当前脚本 {draft.original.script_name}</span>}
              <button className="sm-btn" type="button" disabled={busy || readingScript} onClick={() => fileInput.current?.click()}>选择 .py 文件</button>
            </div>
            {scriptPicker}
            <label>替换 Python 采集代码
              <textarea className="field trend-code-editor" spellCheck={false} rows={12} wrap="off" maxLength={65536} disabled={busy || readingScript} value={draft.scriptCode} placeholder="留空保留现有脚本" onChange={e => setDraft({ ...draft, scriptCode: e.target.value, scriptName: e.target.value.trim() ? draft.scriptName : '' })} />
              {draft.scriptCode.trim() && draft.scriptName && <span className="trend-manager-hint">待替换为 {draft.scriptName}</span>}
            </label>
          </>}
          {draft.type !== 'python' && <label>{draft.type === 'rss' ? '订阅地址' : '接口地址'}
            <input className="field sm-field" type="url" maxLength={8192} disabled={busy} value={draft.url} onChange={e => setDraft({ ...draft, url: e.target.value })} placeholder="留空保留现有地址" />
            {draft.original.endpoint_origin && <span className="trend-manager-hint">当前源站 {draft.original.endpoint_origin}</span>}
          </label>}
          {draft.type !== 'python' && <details><summary>高级设置</summary>
            {draft.type === 'http' && <div><span className="field-label">请求方式</span><SettingsSelect label="请求方式" value={draft.method} disabled={busy} options={[{ value:'GET',label:'GET' },{ value:'POST',label:'POST' }]} onChange={method => setDraft({ ...draft, method })} /></div>}
            <label>请求头（JSON）
              <textarea className="field sm-field" rows={3} maxLength={8192} disabled={busy} value={draft.headers} onChange={e => setDraft({ ...draft, headers: e.target.value })} placeholder={draft.original.has_headers ? '已配置 · 留空保留，填写 {} 清除' : '未配置'} />
            </label>
            {draft.type === 'http' && draft.method === 'GET' && draft.original.has_body && <p className="trend-manager-hint">切换为 GET 会清除已配置的请求正文。</p>}
            {draft.type === 'http' && draft.method === 'POST' && <label>请求正文（JSON）
              <textarea className="field sm-field" rows={3} maxLength={8192} disabled={busy} value={draft.body} onChange={e => setDraft({ ...draft, body: e.target.value })} placeholder={draft.original.has_body ? '已配置 · 留空保留，填写 {} 清除' : '未配置'} />
            </label>}
          </details>}
          <div className="trend-manager-footer"><button className="sm-btn" type="button" disabled={busy || readingScript} onClick={() => { setDraft(null); setError('') }}>取消编辑</button><button className="sm-btn sm-btn--primary" type="submit" disabled={busy || readingScript || draftIsStale}>{busy ? '保存中…' : '保存修改'}</button></div>
        </form> : (adding || !sources.length) && <form onSubmit={submit} className="trend-manager-form" aria-busy={busy}>
          <fieldset disabled={busy || readingScript}>
            <h3>添加来源</h3>
            <div className="trend-manager-fields">
              <label>名称<input ref={addLabel} className="field sm-field" required maxLength={80} value={label}
                onChange={e => setLabel(e.target.value)} placeholder="例如：行业资讯" /></label>
              <div><span className="field-label">接入方式</span><SettingsSelect label="接入方式" value={kind} disabled={busy || readingScript} options={[{ value:'rss',label:'RSS / Atom 订阅' },{ value:'http',label:'HTTP 接口' },{ value:'python',label:'Python 脚本' }]} onChange={(next) => { setKind(next); if (next === 'python' && !scriptCode) setScriptCode(template) }} /></div>
            </div>
            {kind === 'python' ? <>
              <div className="trend-script-toolbar"><span>{scriptName}</span><button className="sm-btn" type="button" disabled={busy || readingScript} onClick={() => fileInput.current?.click()}>选择 .py 文件</button><button className="sm-btn" type="button" disabled={busy || readingScript || !template} onClick={() => { setScriptCode(template); setScriptName('collector.py') }}>恢复示例</button></div>
              {scriptPicker}
              <label>Python 采集代码<textarea className="field trend-code-editor" aria-label="Python 采集代码" required spellCheck={false} rows={12} wrap="off" maxLength={65536} disabled={readingScript} value={scriptCode} onChange={e => setScriptCode(e.target.value)} /></label>
              <p className="trend-manager-hint">保存前只检查语法。启用后将以服务账号运行代码，请只使用已核实的脚本。</p>
            </> : <label>{kind === 'rss' ? '订阅地址' : '接口地址'}<input className="field sm-field" type="url" required maxLength={8192} value={url} onChange={e => setUrl(e.target.value)} placeholder="https://…" /></label>}
            <details><summary>高级设置</summary>
              <label>刷新间隔（秒）<input className="field sm-field" type="number" min={1} max={86400} required value={refresh} onChange={e => setRefresh(Number(e.target.value))} /></label>
              {kind === 'http' && <div><span className="field-label">请求方式</span><SettingsSelect label="请求方式" value={method} disabled={busy} options={[{ value:'GET',label:'GET' },{ value:'POST',label:'POST' }]} onChange={setMethod} /></div>}
              {kind !== 'python' && <label>请求头（JSON，可用环境变量引用）<textarea className="field sm-field" aria-label="请求头" rows={3} maxLength={8192} value={headers} onChange={e => setHeaders(e.target.value)} /></label>}
              {kind === 'http' && method === 'POST' && <label>请求正文（JSON）<textarea className="field sm-field" aria-label="请求正文" rows={3} maxLength={8192} value={body} onChange={e => setBody(e.target.value)} /></label>}
            </details>
            <div className="trend-manager-footer">
              {!!sources.length && <button type="button" className="sm-btn" onClick={cancelAdd}>取消添加</button>}
              <span>启用后自动获取热点</span>
              <button className="sm-btn sm-btn--primary" type="submit"
                disabled={busy || readingScript || (kind === 'python' && !scriptCode.trim())}>
                {busy ? '保存中…' : kind === 'python' ? '保存并启用' : '添加来源'}</button></div>
          </fieldset>
        </form>}
      </>}
  </dialog>
}
