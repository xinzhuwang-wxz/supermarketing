import { useEffect, useState } from 'react'
import { onAccountSelectionChange, onAccountBindingChange, notifyAccountBindingChange, request } from '../lib/api'
import AccountDirectory, { PlatformMark } from './AccountDirectory'
import { IconChevron, IconRefresh } from './icons'
import { accountPrefix } from './workspaceNavigation'
import './SourceAccounts.css'

const roles = { off: '不参与采集', collect: '仅采集', shared: '采集与经营' }
const names: Record<string,string> = {
  'twitter-x':'X', xiaohongshu:'小红书', douyin:'抖音', 'wechat-oa':'公众号',
  zhihu:'知乎', bilibili:'哔哩哔哩', juejin:'掘金', kuaishou:'快手', 'weixin-channels':'视频号',
}
type Source = {
  platform: string
  accountId: string
  displayName: string
  labelHint?: string
  subject: string | null
  generation: number
  role: keyof typeof roles
  preferred: boolean
  revision: number
  source: string
  eligible: boolean
  reason: string
  opencliProfile?: string
}
type Catalog = { active: string|null; accounts: Source[]; choices: { platform: string; reason: string; selected: Source|null }[] }
type Manage = { onManage?: () => void }
const api = '/api/source-accounts'

function AccountChoice({ entry, caption, active, first, saved, changed, onManage }: Manage & {
  caption: string
  entry: Source
  active: boolean
  first: boolean
  saved: boolean
  changed: () => void
}) {
  const [role,setRole] = useState(entry.role)
  const [preferred,setPreferred] = useState(entry.preferred)
  const [profile,setProfile] = useState(entry.opencliProfile ?? '')
  const [saving,setSaving] = useState(false)
  const [error,setError] = useState('')
  async function save() {
    if (saving) return
    if (role !== 'off' && profile.trim() && !/^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$/.test(profile.trim())) {
      setError('浏览器配置须以字母或数字开头，可使用短横线、下划线、点或冒号。')
      return
    }
    setSaving(true)
    setError('')
    try {
      await request(api+'/'+entry.accountId, { method:'PUT',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ role,preferred,opencliProfile:profile.trim(),revision:entry.revision,generation:entry.generation }) })
      notifyAccountBindingChange(entry.accountId,crypto.randomUUID())
      changed()
    } catch (e) { setError(e instanceof Error ? e.message : '未能保存，请刷新后核对') }
    finally { setSaving(false) }
  }
  return <details className="source-row" open={active}>
    <summary>
      <span className="source-item">
        <span>{caption}{active && <span className="acct-tag">当前账号</span>}</span>
        <small>{roles[entry.role]}{entry.preferred && !first && ' · 优先'} · {entry.source}</small>
      </span>
      <span className="acct-state" data-tone={entry.eligible ? 'good' : entry.role === 'off' ? 'muted' : 'warn'}>
        {first ? '首选来源' : entry.eligible ? '可用' : entry.role === 'off' ? '未加入' : '不可用'}
      </span>
      <IconChevron size={15}/>
    </summary>
    <div className="source-detail">
      <p className={!entry.eligible && entry.role !== 'off' ? 'acct-warning' : ''}>{entry.reason === '尚未绑定经营账号'
        ? '尚未绑定平台身份。请到「经营账号」核对连接与授权。' : entry.reason}</p>
      {entry.subject && <p>绑定主体 · {entry.subject}</p>}
      {active ? <fieldset disabled={saving}>
        <label>采集用途
          <select className="sm-field" aria-label={caption+' 的采集用途'} value={role} onChange={(e)=>{
            setRole(e.target.value as Source['role']); if (e.target.value==='off') setPreferred(false)
          }}>
            {Object.entries(roles).map(([key,label])=><option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <label className="source-priority"><input type="checkbox" checked={preferred} disabled={role==='off'}
          onChange={e=>setPreferred(e.target.checked)}/>本平台优先</label>
        <p>{role === 'collect' ? '仅用于采集，不能发布或创建平台草稿。' :
          role === 'shared' ? '采集与经营均受原授权限制，保存不会新增权限。' : '此账号不参与自动选择。'}
        {preferred && !entry.preferred && ' 保存后将替换同平台原优先账号。'}</p>
        <details className="source-profile" open={!!entry.opencliProfile}>
          <summary>指定采集浏览器（可选）</summary>
          <label>OpenCLI 浏览器配置
            <input className="sm-field" value={profile} onChange={e=>setProfile(e.target.value)}
              disabled={role==='off'} placeholder="配置别名或标识（选填）" maxLength={128} />
          </label>
          <small>此设置仅供 OpenCLI 使用。潜客雷达仍使用当前账号的登录状态。</small>
        </details>
        {error && <div role="alert">{error}</div>}
        <button type="button" className="sm-btn sm-btn--primary" onClick={save}>{saving?'保存中…':'保存采集设置'}</button>
        {saved && !error && !saving && role===entry.role && preferred===entry.preferred && profile===(entry.opencliProfile ?? '') &&
          <div role="status" className="acct-notice">本号采集设置已保存。</div>}
      </fieldset> : <>
        {entry.opencliProfile && <p>OpenCLI 浏览器配置 · {entry.opencliProfile}</p>}
        <p>先在经营账号中选中本号，再修改用途。</p>
        {onManage && <button className="sm-btn" type="button" onClick={onManage}>去选择经营账号</button>}
      </>}
    </div>
  </details>
}

export default function SourceAccounts({ onManage }: Manage) {
  const [data,setData] = useState<Catalog>()
  const [error,setError] = useState('')
  const [counter,setCounter] = useState(0)
  const [reading,setReading] = useState(true)
  const [query,setQuery] = useState('')
  const [platform,setPlatform] = useState('')
  const [filter,setFilter] = useState('all')
  const [detailOpen,setDetailOpen] = useState(false)
  const [saved,setSaved] = useState('')
  const reload = () => { setError(''); setReading(true); setCounter(old=>old+1) }
  useEffect(()=>{
    const control=new AbortController()
    request<Catalog>(api,{ signal:control.signal }).then((result)=>{
      if (!control.signal.aborted) setData(result)
    }).catch((e)=>{
      if (!control.signal.aborted) { setData(undefined); setError(e instanceof Error ? e.message : '读取采集授权失败') }
    }).finally(()=>{ if (!control.signal.aborted) setReading(false) })
    const stop=onAccountBindingChange(() => { setData(undefined); setSaved(''); reload() })
    const stopSelection = onAccountSelectionChange(()=>{ setData(undefined); setSaved(''); reload() })
    window.addEventListener('focus',reload)
    return ()=>{
      stop(); control.abort()
      stopSelection()
      window.removeEventListener('focus',reload)
    }
  },[counter])
  const search = query.trim().toLowerCase()
  const accounts = data?.accounts ?? []
  const counts = new Map<string, number>()
  const labels = new Map<string, number>()
  const key = (a: Source) => JSON.stringify([a.platform, a.displayName])
  const identity = (a: Source) => JSON.stringify([key(a), a.labelHint])
  for (const a of accounts) {
    counts.set(key(a), (counts.get(key(a)) ?? 0) + 1)
    labels.set(identity(a), (labels.get(identity(a)) ?? 0) + 1)
  }
  function caption(a: Source) {
    if ((counts.get(key(a)) ?? 0) < 2) return a.displayName
    const hint = a.labelHint && labels.get(identity(a)) === 1 ? a.labelHint : '账号编号 ' + accountPrefix(accounts, a.accountId)
    return a.displayName + ' · ' + hint
  }
  const matches = accounts.filter(a => [a.displayName, a.labelHint, a.accountId, a.subject,
    a.opencliProfile, names[a.platform], a.platform, a.reason]
    .some(text => text?.toLowerCase().includes(search)))
  const groups = (data?.choices ?? []).filter(g => matches.some(a => a.platform === g.platform)
    && (filter === 'all' || (!!g.selected === (filter === 'ready'))))
  const current = accounts.find(a => a.accountId === data?.active)
  const selected = groups.find(g => g.platform === platform) ?? groups.find(g => g.platform === current?.platform) ?? groups[0]
  return <section className="acct-tools source-accounts" aria-label="采集账号池">
    <header className="sm-actions acct-head">
      <div><h2 className="sm-section-title">采集账号池</h2>
        <p>{data?.choices.length ? data.choices.filter(g=>g.selected).length+' / '+data.choices.length+' 个平台有可用来源' : '按平台选择授权账号'}</p>
      </div>
      <button type="button" className="sm-btn" disabled={reading} onClick={()=>{setSaved('');reload()}}>
        <IconRefresh size={15}/>{reading ? '核对中…' : '重新核对授权'}
      </button>
    </header>
    {error && <p role="alert">{error}</p>}
    {reading && !data && <p role="status">正在读取账号和授权…</p>}
    {data && !accounts.length && <div className="ac-blank">
      <h3 className="sm-section-title">尚未登记采集来源</h3>
      <p>请先在经营账号中登记账号，并绑定允许身份核验和采集的授权。</p>
      {onManage && <button type="button" className="sm-btn" onClick={onManage}>管理经营账号</button>}
    </div>}
    {!!accounts.length && <AccountDirectory label="采集平台" searchLabel="查找采集来源" placeholder="平台、账号或主体"
      query={query} onQuery={setQuery} filterLabel="筛选来源状态" filter={filter} onFilter={setFilter}
      options={{ all: '全部平台', ready: '可采集', unavailable: '待配置' }}
      current={selected?.platform} detailOpen={detailOpen}
      onChoose={(id)=>{ setPlatform(id); setDetailOpen(true) }} onBack={()=>setDetailOpen(false)}
      rows={groups.map(group=>({
        id:group.platform, platform:group.platform, title:names[group.platform] || group.platform,
        subtitle:group.selected ? caption(group.selected) : '暂无可用来源',
        status:<span className={'ac-chip '+(group.selected?'ac-ok':'ac-warn')}>{group.selected?'授权可用':'待配置'}</span>,
      }))}>
      {!selected && <p>可搜索平台、账号名称、绑定主体或浏览器配置。</p>}
      {data?.choices.map(group=><section key={group.platform} hidden={group!==selected} className="source-group">
        <div className="ac-title">
          <PlatformMark platform={group.platform}/>
          <div><h2>{names[group.platform] || group.platform}</h2>
            <p>{group.selected ? group.reason+' · '+caption(group.selected) : '暂无可用采集账号，展开账号核对授权和用途。'}</p>
          </div>
        </div>
        {search && <div className="sm-actions">
          <small>正在筛选「{query}」</small>
          <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>setQuery('')}>显示平台全部账号</button>
        </div>}
        {accounts.filter(a=>a.platform===group.platform).sort((a,b)=>Number(b===current)-Number(a===current)).map(a=>
          <div key={a.accountId} hidden={!matches.includes(a)}>
            <AccountChoice key={[a.revision,a.generation,a===current].join(':')} caption={caption(a)} entry={a} active={a===current}
              first={group.selected?.accountId===a.accountId} saved={saved===a.accountId} onManage={onManage}
              changed={()=>{ setSaved(a.accountId);reload() }} />
          </div>)}
        <p>更换优先账号或重新绑定后，请在雷达设置中确认来源并保存。授权失效时不会自动换号。</p>
      </section>)}
    </AccountDirectory>}
  </section>
}
