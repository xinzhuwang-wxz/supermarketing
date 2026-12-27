import { useEffect, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { accountChoices } from './accountChoices'
import { PLATFORMS } from '../lib/publicationPlatforms'
import type { OperatingAccount } from './OperatingAccounts'
import './AuthorNotifications.css'

const names = { review: '待审核', due: '到期提醒', published: '发布回填后' }
const platforms = Object.fromEntries(PLATFORMS.map(p => [p.key, p.label]))
type Kind = keyof typeof names
type Profile = Record<Kind,boolean> & {
  revision: number
  enabled: boolean
  channel: 'wecom' | 'dingtalk'
  custom: string
}
type Inbox = {
  options: Profile
  configured: boolean
  signed: boolean
  paused: boolean
  bindingChanged: boolean
  items: { id: string; sourceId: string; variantId: string; text: string; time: number; kind: Kind; link: string }[]
  history: { id: string; kind: Kind; success: boolean; at: string }[]
}
const api = '/api/author-notifications/'
const button = 'btn btn-sm'
const describe = (e:unknown) => e instanceof Error ? e.message : '通知设置暂不可用，请稍后重试'

/** Settings and local previews are separate from manuscript approval and submission. */
export default function AuthorNotifications() {
  const [opened,setOpened] = useState(false)
  return <details className="author-notices" onToggle={(e)=>{if (e.currentTarget.open) setOpened(true)}}>
    <summary>通知设置 <span>待审核、到期和发布回填后提醒</span></summary>
    {opened && <Directory />}
  </details>
}

function Directory() {
  const [accounts,setAccounts] = useState<OperatingAccount[]>()
  const [key,setKey] = useState('')
  const [active,setActive] = useState<string|null>(null)
  const [selecting,setSelecting] = useState(false)
  const [error,setError] = useState('')
  const [retry,refresh] = useState(0)
  const [dirty,setDirty] = useState(false)
  useEffect(()=>{
    const controller = new AbortController()
    request<{ accounts: OperatingAccount[]; active: string|null }>('/api/operating-accounts', { signal:controller.signal })
      .then((result)=>{
        const rows = result.accounts.filter(row=>Object.hasOwn(platforms,row.platform))
        if (controller.signal.aborted) return
        setActive(result.active); setAccounts(rows); setKey(previous=>rows.find(a=>a.accountId===previous)?.accountId ??
          rows.find(a=>a.accountId===result.active)?.accountId ?? rows[0]?.accountId ?? '')
        setError('')
      }).catch((e)=>{if (!controller.signal.aborted) setError(describe(e))})
    return ()=>controller.abort()
  },[retry])
  useEffect(() => {
    const reload = () => { setKey(''); setActive(null); setDirty(false); refresh(n => n + 1) }
    const stopSelection = onAccountSelectionChange(reload)
    const stopBinding = onAccountBindingChange((id) => { if (id === key) reload() })
    return () => { stopSelection(); stopBinding() }
  }, [key])
  const account = accounts?.find(a => a.accountId === key)
  const canSwitch = ()=>!dirty || window.confirm('切换或刷新将放弃未保存的通知设置，继续吗？')
  return <div className="an-wrap">
    <div className="an-row">
      <label>通知所属账号
        <select aria-label="通知所属账号" className="field" value={key} onChange={(e)=>{
          if (canSwitch()) {setDirty(false); setKey(e.target.value)}
        }}>
          {!accounts?.length && <option value="">{accounts ? '请先添加经营账号' : '读取中…'}</option>}
          {accountChoices(accounts??[]).map(({ account:a,label })=>(
            <option key={a.accountId} value={a.accountId}>{label}</option>
          ))}
        </select>
      </label>
      {account && key !== active && <button className={button} disabled={selecting} onClick={async () => {
        setSelecting(true)
        try { await request('/api/operating-accounts/' + key + '/select', { method: 'POST' }) }
        catch (e) { setError(describe(e)) } finally { setSelecting(false) }
      }}>选中此经营账号</button>}
      <button className={button} onClick={()=>{if (canSwitch()) {setDirty(false); refresh(x=>x+1)}}}>刷新通知</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {account && key === active && <Panel key={key+retry+':'+account.bindingGeneration} generation={account.bindingGeneration} accountId={key} dirty={dirty} setDirty={setDirty} />}
  </div>
}

function Panel({ accountId, generation, dirty, setDirty }:{
  accountId:string
  generation:number
  dirty:boolean
  setDirty:(value:boolean)=>void
}) {
  const [box,setBox] = useState<Inbox>()
  const [prefs,setPrefs] = useState<Profile>()
  const [hook,setHook] = useState('')
  const [secret,setSecret] = useState('')
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  const [saving,setSaving] = useState(false)
  useEffect(()=>{
    const ctl = new AbortController()
    request<Inbox>(api+accountId+'?bindingGeneration='+generation,{ signal:ctl.signal }).then((data)=>{setBox(data); setPrefs(data.options)})
      .catch((e)=>{if (!ctl.signal.aborted) setError(describe(e))})
    return ()=>ctl.abort()
  },[accountId,generation])
  if (!box || !prefs) return <p role={error ? 'alert':'status'}>{error || '正在读取通知…'}</p>
  const preview = (item: Inbox['items'][number]) => item.kind === 'published'
    ? [item.text.split('\n')[0], prefs.custom, item.link].join('\n') : item.text
  const edit = (patch:Partial<Profile>)=>{setPrefs({ ...prefs,...patch });setDirty(true);setNotice('')}
  const configured = box.options.channel===prefs.channel && box.configured
  const save = async (clear=false)=>{
    const enabled = !clear && prefs.enabled
    if (clear && !window.confirm('清除本账号的机器人地址和签名并停用外发？')) return
    if (enabled && !window.confirm('确认将本账号之后新产生的选定通知发送到指定机器人群？消息包含账号名、稿件标题和已回填的作品链接。不会发送正文、图片，也不会发布稿件。')) return
    setSaving(true);setError('');setNotice('')
    try {
      const next = await request<Inbox>(api+accountId,{ method:'PUT',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ ...prefs,bindingGeneration:generation,enabled,clear,confirmed:enabled,webhook:clear?'':hook,secret:clear?'':secret }) })
      setBox(next);setPrefs(next.options);setHook('');setSecret('');setDirty(false)
      setNotice(enabled ? '群通知已启用，仅处理之后的新事件。' : '已保存，仅在工作室查看通知。')
    } catch (e) {setError(describe(e))} finally {setSaving(false)}
  }
  return <>
    <fieldset disabled={saving} className="an-grid">
      <label className="an-check"><input type="checkbox" checked={prefs.enabled} onChange={e=>edit({ enabled:e.target.checked })}/>开启本账号群通知</label>
      <p>默认只在本机预览。启用后每分钟检查新事件，只发通知，发布仍由人确认。</p>
      {box.paused && <p role="status">{box.bindingChanged ?
        '账号绑定已变化，旧机器人已停用。启用通知时请重新填写机器人地址。' : '当前为演练模式，群通知暂停发送。'}</p>}
      <div className="an-row">{(Object.keys(names) as Kind[]).map(k=>
        <label className="an-check" key={k}><input type="checkbox" checked={prefs[k]} onChange={e=>edit({ [k]:e.target.checked })}/>{names[k]}</label>)}</div>
      <label>发布回填后的群消息
        <textarea className="field" rows={2} value={prefs.custom} maxLength={240} onChange={e=>edit({ custom:e.target.value })}/>
      </label>
      <details open={prefs.enabled} className="an-setup"><summary>配置群机器人</summary>
        <label>群机器人渠道
          <select className="field" value={prefs.channel} onChange={(e)=>{setHook('');setSecret('');edit({ channel:e.target.value as Profile['channel'] })}}>
            <option value="wecom">企业微信</option><option value="dingtalk">钉钉</option>
          </select>
        </label>
        <label>群机器人地址
          <input className="field" type="password" autoComplete="off" value={hook} maxLength={600}
            onChange={(e)=>{setHook(e.target.value);setDirty(true)}}
            placeholder={configured ? '已保存，留空沿用' : (prefs.channel==='wecom'?'qyapi.weixin.qq.com':'oapi.dingtalk.com')}/>
        </label>
        {prefs.channel==='dingtalk' && <label>钉钉签名密钥（可选）
          <input type="password" className="field" autoComplete="off" value={secret} maxLength={180} onChange={(e)=>{setSecret(e.target.value);setDirty(true)}}
            placeholder={configured && !hook && box.signed ? '已保存，留空沿用' : '更换机器人时需重新填写签名'}/>
        </label>}
      </details>
      <div className="an-row">
        <button className={button+' btn-primary'} disabled={!dirty && !box.paused} onClick={()=>save()}>{saving ? '正在保存…':'保存通知设置'}</button>
        {(box.configured || box.bindingChanged) && <button className={button} onClick={()=>save(true)}>停用并清除机器人</button>}
      </div>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <strong>本机预览 · {box.items.length} 条</strong>
    {!box.items.length && <p>该账号暂时没有待审核、到期或已回填的稿件。</p>}
    {box.items.map(item=><section className="an-item" key={item.id}>
      <p>{item.kind==='published'?[item.text.split('\n')[0],prefs.custom].filter(Boolean).join('\n'):item.text}</p>
      {item.kind==='published'&&item.link&&<p>复制通知时会附上作品链接。</p>}
      <div className="an-row">
        <a href={'#/manuscripts/'+item.sourceId+(item.variantId?'/'+item.variantId:'')}>查看稿件</a>
        <button className={button} onClick={async()=>{
          try {await navigator.clipboard.writeText(preview(item));setNotice('通知已复制')}
          catch {setError('请选中文字手动复制')}
        }}>复制通知</button>
      </div>
    </section>)}
    {!!box.history.length && <details><summary>群通知回执</summary>{box.history.map(row=>
      <p key={row.id}>{new Date(row.at).toLocaleString('zh-CN')} · {names[row.kind]} · {row.success?'机器人已接收':'待核实，未自动重发'}</p>)}</details>}
  </>
}
