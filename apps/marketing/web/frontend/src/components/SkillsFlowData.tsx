import { channels, isChannel } from '../lib/manuscripts'
import { scalarText } from '../lib/inputText'
import { useEffect, useState } from 'react'
import type { DailyScope } from '../lib/skillsFlowDailyHot'
import { DailyHotPicker } from './SkillsFlowDailyHot'
import { Events, JsonInput } from './SkillsFlowEvents'
import { inputFeedback, inputIssue } from '../lib/skillsFlowInputs'
import { request } from '../lib/api'
import { caption, impact, writeLabels, type Fields, type Graph, type Plugins, type Snapshot } from '../lib/skillsFlow'
import { KindPicker, Scalar } from './SkillsFlowInspector'

type Asset = { id:string; name:string; use:string; mime:string; version:number; digest:string; revoked:number }
type InputProps = {
  data:Fields
  setData:(v:Fields)=>void
  editorial?:boolean
  dailyHotKey?:string
  dailyScope?:DailyScope
  skillFields?:string[]
  topics?:{ id:string;title:string }[]
}
const imageKeys = ['assetId','assetVersion','assetDigest']

function AssetPicker({ data,setData }:InputProps) {
  const [assets,setAssets] = useState<Asset[]>()
  const [error,setError] = useState('')
  const [revision,refresh] = useState(0)
  useEffect(() => {
    let active = true
    request<{ assets:Asset[] }>('/api/sku-library').then((response) => {
      if (active) setAssets(response.assets.filter(a => !a.revoked && a.use === 'production' &&
        ['image/png','image/jpeg','image/webp'].includes(a.mime)))
    }).catch((e) => {if (active) setError(e.message)})
    return () => {active=false}
  },[revision])
  const current = assets?.find(a => a.id === data.assetId && a.version === data.assetVersion && a.digest === data.assetDigest)
  return <div className="sf-impact">
    <label>制作原图<select value={current?.id || ''} onChange={(e) => {
      const asset = assets?.find(a => a.id === e.target.value)
      const next = { ...data }
      for (const key of imageKeys) delete next[key]
      if (asset) Object.assign(next,{ assetId:asset.id,assetVersion:asset.version,assetDigest:asset.digest })
      setData(next)
    }}>
      <option value="">选择本账号可用的原图</option>
      {assets?.map((a,i) => <option key={a.id} value={a.id}>{i+1}. {a.name} · v{a.version}</option>)}
    </select></label>
    {error && <p role="alert">{error}</p>}
    {assets && !!data.assetId && !current && <p role="alert">原件版本或授权已变化，请重新选图。</p>}
    {assets && !assets.length && <p>请先在<a href="#/outputs">内容库</a>登记允许制作的 JPEG、PNG 或 WebP 静态图。</p>}
    <button className="btn btn-sm" onClick={() => {setError(''); setAssets(undefined); refresh(v => v+1)}}>刷新图片</button>
  </div>
}

const editableText = ['title', 'body', 'cta', 'top', 'bottom']

function SkillFields({ data, setData, skillFields = [] }: InputProps) {
  function update(name: string, value: string) {
    const next = { ...data }
    if (value === '') delete next[name]
    else next[name] = name === 'targetLength' ? Number(value) : value
    setData(next)
  }
  const overlay = skillFields.includes('top') && skillFields.includes('bottom')
  return <>
    {overlay && <p>顶部或底部至少填一处。配文会保存在新图片中，原图保持不变。</p>}
    {skillFields.map((name) => {
      const value = data[name] ?? ''
      const props = { value: scalarText(value), onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
        update(name, e.target.value) }
      return <label key={name}>{caption(name)}
        {name === 'body' ? <textarea rows={5} {...props}/> :
          name === 'targetLength' ? <input type="number" min={1} max={10000} placeholder="默认 140" {...props}/> :
            <input type="text" maxLength={name === 'top' || name === 'bottom' ? 80 : undefined} {...props}/>}
      </label>
    })}
  </>
}

export function InputFields({ data,setData,editorial,dailyHotKey,dailyScope,skillFields = [],topics }: InputProps) {
  const [key,setKey] = useState('')
  const [json,setJson] = useState<string>()
  const image = imageKeys.every(field => skillFields.includes(field))
  const simple = skillFields.filter(field =>
    (editableText.includes(field) && (!(field in data) || typeof data[field] === 'string')) ||
    (field === 'targetLength' && (!(field in data) || typeof data[field] === 'number')))
  const reserved = new Set(['sources', 'stories', ...simple, ...(image ? imageKeys : [])])
  const fields = Object.keys(data).filter(k => !reserved.has(k))
  const name = key.trim()
  const addable = !!name && !reserved.has(name) && !Object.hasOwn(data,name) && !['__proto__','constructor','prototype'].includes(name)
  const issue = inputIssue(data)
  return <div className="sf-fields">
    {image && <AssetPicker data={data} setData={setData} />}
    {!!simple.length && <SkillFields data={data} setData={setData} skillFields={simple} />}
    {editorial && <p>用「添加事件」把多条来源放在一起核对。单独采集一条原文可选「添加信息源」。</p>}
    {(editorial || 'stories' in data || 'sources' in data) && <div className="sf-input-actions">
      {dailyHotKey && <DailyHotPicker key={dailyHotKey+JSON.stringify(dailyScope)} scope={dailyScope} data={data} setData={setData}/>}
      <Events data={data} setData={setData} topics={topics}/>
    </div>}
    {json !== undefined && <JsonInput data={data} setData={setData} field={json} onClose={() => setJson(undefined)}/>}
    {issue && <p role="alert">{inputFeedback(issue)}</p>}
    <details className="sf-extra" open={fields.length>0}>
      <summary>自定义字段与批量导入{fields.length>0 && ' · '+fields.length+' 项'}</summary>
      <button className="btn btn-sm" onClick={() => setJson('')}>导入 JSON</button>
      {!editorial && !('stories' in data) && !('sources' in data) && <Events data={data} setData={setData} topics={topics}/>}
      {fields.map(k => <div key={k} className="sf-field">
        <div className="sf-row">{k}
          {typeof data[k] !== 'object' && <KindPicker value={data[k]} update={v => setData({ ...data,[k]:v })} />}
          <button className="btn btn-sm" onClick={() => {
            const next = { ...data }
            delete next[k]
            setData(next)
          }}>移除</button>
        </div>
        {typeof data[k] === 'object' ? <>
          <button className="btn btn-sm" onClick={() => setJson(k)}>编辑结构化数据</button>
          {data[k] !== null && <Values data={data[k] as Fields} />}
        </> : <Scalar name={k} value={data[k]} update={v => setData({ ...data,[k]:v })} />}
      </div>)}
      <div className="sf-row">
        <input className="sf-spacer" aria-label="新字段名称" placeholder="字段名，如 title" value={key} onChange={e => setKey(e.target.value)} />
        <button className="btn btn-sm" disabled={!addable} onClick={() => {setData({ ...data,[name]:'' }); setKey('')}}>添加字段</button>
      </div>
    </details>
  </div>
}

const names:Record<string,string> = {
  coverage:'来源覆盖', editorialRef:'采编记录标识', decisions:'选题决定',
  needsRevision:'需修改', providerBilling:'模型用量', previewDigest:'预览标识', previewBytes:'预览大小',
  draftCount:'稿件数', feedProof:'订阅凭证', sourceKey:'来源编号', updated_label:'网页时间说明', visibility:'可读范围',
  method:'采编方法', topic:'事件标题', action:'操作', object:'涉及对象', occurred:'发生日期', region:'地区', genre:'领域',
  editorial:'采编结果', receipts:'稿库回执', created:'新建数', reused:'复用数', gaps:'缺口', zeroReason:'零稿原因',
  approved:'通过核对', qualified:'合格数', returned:'待返修', story:'事件', draft:'稿件', paragraphs:'段落',
  reason:'原因', history:'历史', status:'状态', tags:'标签', images:'配图', review:'审核', cards:'选题', source:'来源',
  'editorial.read':'读取采编资料', 'editorial.prepare':'整理本轮采编材料',
}
const sensitive = /passwd|password|cookie|secret|token|authorization|api[-_]?key|credential|private[-_]?key|access[-_]?key|grantId|headers|keyMasked|keyNew|privateNote|privateData|密码|密钥|令牌/i
const assetPath = (id: unknown) => typeof id === 'string' && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id)
  ? '/api/sku-library/assets/'+id+'/original' : ''

function ImageResult({ url, title }: { url:string; title:string }) {
  const [unavailable, fail] = useState(false)
  return <figure className="sf-result-image">
    {unavailable
      ? <p>原件暂不可用，请检查当前账号和素材授权。</p>
      : <a href={url} target="_blank" rel="noreferrer" aria-label={'打开'+title+'原图'}>
        <img src={url} alt={title} loading="lazy" onError={() => fail(true)}/>
      </a>}
    <figcaption className="sf-row">
      <span className="sf-spacer">{title}</span>
      {unavailable ? <button type="button" className="btn btn-sm" onClick={() => fail(false)}>重新加载</button> :
        <a href={url} download={title+'.png'}>保存{title}</a>}
    </figcaption>
  </figure>
}

export function RunResult({ data }: { data:Fields }) {
  const picture = assetPath(data.memeAssetId)
  const enhanced = assetPath(data.enhancedAssetId)
  const issues = Array.isArray(data.issues) ? data.issues.filter((value): value is string => typeof value === 'string') : []
  const checked = typeof data.needsReview === 'boolean' && Array.isArray(data.issues)
  if (!picture && !enhanced && !checked) return <Values data={data}/>
  return <div className="sf-item">
    {checked && <div className="sf-check-result">
      <span className="sf-status" data-state={data.needsReview ? 'waiting' : 'completed'}>
        {data.needsReview ? '内容待核对' : '本次检查未发现问题'}
      </span>
      {!!issues.length && <ul>{issues.map((issue, index) => <li key={index}>{issue}</li>)}</ul>}
      {typeof data.scope === 'string' && <small>{data.scope}</small>}
    </div>}
    {(picture || enhanced) && <div className="sf-result-gallery">
      {picture && <ImageResult key={picture} url={picture} title="配文图"/>}
      {enhanced && enhanced !== picture && <ImageResult key={enhanced} url={enhanced} title="增强图"/>}
    </div>}
    <details><summary>查看原始结果与素材编号</summary><Values data={data}/></details>
  </div>
}

export function Values({ data }: { data:Fields }) {
  const entries = Object.entries(data)
  const identifiers = entries.filter(([key,value])=>typeof value==='string'&&/^[a-f0-9-]{24,64}$/i.test(value)&&
    !sensitive.test(key)&&/(?:id|digest|sha256|hash|^editorialRef$)$/i.test(key))
  const order=['title','body','platform','preview']
  const rank=(key:string)=>order.includes(key)?order.indexOf(key):order.length
  const display=entries.filter(entry=>!identifiers.includes(entry)).sort(([a],[b])=>rank(a)-rank(b))
  const enhanced = assetPath(data.enhancedAssetId)
  const captioned = assetPath(data.memeAssetId)
  const manuscript = typeof data.manuscriptId === 'string' ? data.manuscriptId : ''
  const variant = typeof data.variantId === 'string' ? data.variantId : ''
  const valid = /^[a-f0-9]{32}$/
  return <div className="sf-values">
    {enhanced && <a href={enhanced} target="_blank" rel="noreferrer">查看增强图</a>}
    {captioned && <a href={captioned} target="_blank" rel="noreferrer">查看配文图</a>}
    {valid.test(manuscript) && <a href={'#/manuscripts/'+manuscript+(valid.test(variant) ? '/'+variant : '')}>查看待审稿</a>}
    {!entries.length && <small>无数据</small>}
    {display.map(([key,value]) => {
      const title = Object.hasOwn(names,key) ? names[key] : caption(key)
      if (sensitive.test(key)) return <p key={key}>敏感字段已隐藏</p>
      if (value && typeof value === 'object') return <Group key={key} title={title} data={value as Fields} />
      const text=key==='platform' && isChannel(value) ? channels[value].label :
        typeof value === 'boolean' ? (value ? '是' : '否') : scalarText(value)
      return <div key={key} className={key==='body'?'sf-output-body':''}><small>{title}</small> <span>{text || '—'}</span></div>
    })}
    {!!identifiers.length&&<details><summary>编号与摘要 · {identifiers.length}</summary>
      {identifiers.map(([key,value])=><p key={key}>{names[key] || caption(key)} · {scalarText(value)}</p>)}
    </details>}
  </div>
}
function Group({ title,data }: { title:string; data:Fields }) {
  const [show,setShow] = useState(false)
  return <details onToggle={e => setShow(e.currentTarget.open)}>
    <summary>{title} · {Object.keys(data).length}</summary>
    {show && <Values data={data} />}
  </details>
}

export function Impact({ graph,plugins,snapshot }: { graph:Graph; plugins:Plugins; snapshot?:Snapshot }) {
  const effects = impact(graph,plugins,snapshot?.nodes)
  const permissions = [...new Set(effects.flatMap(e => e.permissions))]
  const writes = writeLabels(effects, plugins)
  const collect = graph.nodes.find(n => n.kind === 'editorial.collect')
  const billed = Object.values(snapshot?.nodes ?? {}).some(node => node.frozen?.billing === 'provider')
  const uncertain = effects.some(effect => effect.cost === null) || (!snapshot && collect?.config?.method === 'article')
  return <div className="sf-impact sf-impact-list">
    <dl>
      <dt>预计写入</dt><dd>{writes.join('、') || '无'}</dd>
      <dt>所需权限</dt><dd>{permissions.map(k => names[k] || caption(k)).join('、') || '无额外权限'}</dd>
      <dt>节点费用</dt>{billed
        ? <dd>正式运行会将获准材料和本轮稿件发送给方舟，按实际用量计费。</dd>
        : uncertain ? <dd>费用待核对，请先确认授权模型和计费方式。</dd>
        : <dd>¥{effects.reduce((sum,e) => sum+(e.cost ?? 0),0).toFixed(2)} <small>按各节点执行一次估算</small></dd>}
    </dl>
    {permissions.includes('asset.derive') && <p>正式运行将派生图存入本账号的素材库，保留原图。</p>}
    {!!collect?.config?.feed && <p>正式运行将读取已授权订阅。</p>}
    {collect?.config?.method === 'article' && <p>正式运行使用当前流程授权的采编插件和模型。</p>}
  </div>
}
