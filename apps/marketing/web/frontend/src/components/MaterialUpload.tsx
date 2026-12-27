import { batchTitle } from './libraryModel'
import { accountChoices } from './accountChoices'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { uploadData, uploadKey, type Capture, type UploadDraft, type UploadScope } from '../lib/materialUpload'

type Parent = { id: string; name: string; visibility: string; revoked: number }

export default function MaterialUpload({ scope, busy, parents = [], capture, upload, multiple = false, sealed = [] }: {
  scope: UploadScope
  busy: boolean
  parents?: Parent[]
  capture?: Capture
  multiple?: boolean
  sealed?: string[]
  upload: (data: FormData, committed: () => void, files?: File[]) => void
}) {
  const { owner, accounts, drafts, setDrafts, ready } = scope
  const labels=accountChoices(accounts)
  const key = uploadKey(owner, capture?.shotId)
  const draft: UploadDraft & { files?: File[] } = drafts[key] ?? { fields: { visibility: capture ? 'accounts' : 'workspace', use: 'research' }, readers: [] }
  const { fields, readers } = draft
  const update = (change: Partial<UploadDraft> & { files?: File[] }) => setDrafts(prev => ({ ...prev, [key]: { ...draft, ...change } }))
  const field = (name: string) => ({
    name, value: fields[name] ?? '',
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
      update({ fields: { ...fields, [name]: e.target.value } }),
  })
  const [derived, setDerived] = useState(false)
  const scoped = fields.visibility === 'accounts'
  const parent = parents.find(item => item.id === fields.parent && !item.revoked)
  const missingParent = !!fields.parent && !parent
  const needsOwner = scoped || parent?.visibility === 'accounts'
  const blocked = !ready || busy || missingParent || (needsOwner && !owner) || !draft.file
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (blocked) return
    const form = event.currentTarget
    upload(uploadData(draft, owner, capture), () => {
      setDrafts((prev) => {
        if (prev[key] !== draft) return prev
        const next = { ...prev }
        delete next[key]
        return next
      })
      form.reset()
    }, multiple ? draft.files : undefined)
  }
  return <form key={key} onSubmit={submit}><fieldset disabled={busy || !ready}>
    <legend>{capture ? '回传原件' : '登记素材'}</legend>
    {!capture && <>
      <label>商品编号（SKU）<input {...field('sku')} required /></label>
      <label>变体名称<input {...field('variant')} required /></label>
      <label>批次名称<input {...field('batch')} required maxLength={120} /></label>
      {multiple && <div><details>
        <summary>拍摄条件、补件与自动封口</summary>
        <fieldset>
          <legend>新批次档案</legend>
          <label>拍摄时间<input type="datetime-local" {...field('shoot')} /></label>
          <label>地点<input {...field('place')} maxLength={200} /></label>
          <label>主题与活动<input {...field('topic')} maxLength={500} /></label>
          <label>简报、镜头号与实际资源<input {...field('brief')} maxLength={500} /></label>
          <label>附加使用条件<input {...field('terms')} maxLength={500} /></label>
          <label>补件所属原批次<select {...field('supplement')}>
            <option value="">独立批次</option>
            {sealed.map((id,i) => <option key={id} value={id}>{batchTitle(id,i)}</option>)}
          </select></label>
          <label>自动封口所需原件数<input type="number" min={1} max={10000} placeholder="留空手动封口" {...field('target')} /></label>
          <p>追加时填写相同批次名，留空沿用原条件。收齐清单并达到去重后的原件数时自动封口。已封口批次请另取新名并选择原批次。</p>
        </fieldset>
      </details></div>}
    </>}
    <label>素材来源 <input {...field('source')} required /></label>
    {!capture && <label>允许用途 <select {...field('use')}>
      <option value="research">内部研究</option><option value="production">研究与外发制作</option>
    </select></label>}
    <label>{capture ? '授权范围' : '读取范围'} <select {...field('visibility')}>
      <option value="workspace">{capture ? '本地工作区共享' : '工作区共享'}</option>
      <option value="accounts" disabled={!owner}>{capture ? '当前经营账号与镜头受益账号' : '指定经营账号'}</option>
    </select></label>
    {needsOwner && <p>{owner ? `所属账号 · ${owner.displayName}`
      : '请先选择素材所属经营账号，或明确选择工作区共享'}</p>}
    {scoped && !capture && <fieldset><legend>可读取账号</legend>
      {labels.map(({ account:x,label }) => <label key={x.accountId}>
        <input type="checkbox" checked={x.accountId === owner?.accountId || readers.includes(x.accountId)}
          disabled={x.accountId === owner?.accountId}
          onChange={event => update({ readers: event.target.checked ? [...readers,
            x.accountId] : readers.filter(id => id !== x.accountId) })} />
        {label}</label>)}
    </fieldset>}
    <label className="material-picker">{capture ? '原件文件' : '原件或派生文件'}
      <input name="file" type="file" multiple={multiple} required={!draft.file}
        onChange={event => update({ file: event.target.files?.[0], ...(multiple ? { files: Array.from(event.target.files ??
        [])  } : {}) })} />
      <span className="sm-btn">{draft.file?'重新选择文件':multiple?'选择一批文件':'选择文件'}</span>
    </label>
    {multiple && <p>可多选图片、音频和视频，每份不超过 32 MB。相同来源和权限的重复文件会在本批复用。</p>}
    {multiple && !!draft.files?.length && <p>已选 {draft.files.length} 份 · {draft.files.map(file => file.name).join('、')}</p>}
    {draft.file && !multiple && <p>待上传 · {draft.file.name}</p>}
    {!capture && <>
      <label><input type="checkbox" checked={derived || !!fields.parent || !!fields.transform}
        disabled={!!fields.parent || !!fields.transform} onChange={event => setDerived(event.target.checked)} />关联派生原件</label>
      {(derived || fields.parent || fields.transform) && <>
        <label>派生自 <select {...field('parent')}><option value="">独立原件</option>
          {missingParent && <option value={fields.parent} disabled>原件已不可用，请重新选择</option>}
          {parents.filter(item => !item.revoked).map((item,i) => <option value={item.id}
            key={item.id}>{i+1}. {item.name}</option>)}
        </select></label>
        <label>变换说明 <input {...field('transform')} required={!!fields.parent} /></label>
      </>}
    </>}
    <button className="sm-btn sm-btn--primary" disabled={blocked}>{capture ? '上传回传素材' : '登记文件'}</button>
  </fieldset></form>
}
