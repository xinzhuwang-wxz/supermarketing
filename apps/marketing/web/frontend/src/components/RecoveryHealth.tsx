import { localMoment } from '../lib/localMoment'
import { useEffect, useRef, useState } from 'react'
import { ApiError, request, onAccountBindingChange, onAccountSelectionChange } from '../lib/api'

const phases = {
  untracked:['未发现独立归档记录','请管理员确认原归档是否存在。首次快照前，先停止源网关并排空独立作业。'],
  source:['本机持有原日志写权','下一次快照前，停止网关并排空独立作业。写权仍需在每次外发前核对。'],
  source_sealed:['源实例已封存','本机外发保持暂停。请在恢复目标上核对原请求和接管状态。'],
  target_frozen:['恢复目标外发冻结中','根据下方运行记录核查原作业与费用，交由管理员预检证据。确认旧写者退出后再安排接管。'],
  transfer_pending:['接管尚未完成','接管记录和冻结标记同时存在。请管理员核对原日志与源端写权，勿重复提交。'],
  released:['已记录接管','继续核对已恢复账号的绑定授权、模型服务和暂停的定时规则，按需重新授权。'],
  transferred:['写权已转移','请在接管实例核查原结果，本机不再提交新请求。'],
  unverified:['无法确认外发条件','请保留原现场，由管理员核查控制记录和原始存储。'],
}
const stores:Record<string,string>={operations:'经营目录',outputs:'产物目录',sessions:'DSH 会话',attachments:'DSH 附件',objects:'共享对象'}
const access:Record<string,string>={accessible:'目录可读',writer:'有共享写者记录',shared:'共享目录可读',not_configured:'未配置',not_observed:'未发现目录',unverified:'待核原挂载',unavailable:'无法读取'}
const issues:Record<string,string>={control:'恢复控制记录不完整或已被替换',journal:'独立日志不可读、出现断档或与归档摘要不符',archive:'归档清单链或文件树摘要无法核实',ownership:'写者、接管水位或对账记录无法相互印证',changed:'检查期间状态已变化，请重新检查'}
const categories:Record<string,string>={work_model:'制作模型',scheduled:'渠道投递',scheduled_cancel:'渠道取消',legacy:'历史发布',skill:'技能操作',editorial:'审稿通知',other:'其他原请求'}
type Report = {
  phase:keyof typeof phases; issue?:string; fence?:string; checkedAt:string; selected:boolean
  storage: Record<string,string>; snapshot:string; archive:string; journal:string
  watermark?:number; latestCut?:number; cutSeq?:number; latestSeq?:number; baselineSeq?:number; calendarSeq?:number
  cutAt?:string; manifestFiles?:number; indexedObjects?:number; checkedObjects?:number
  sourceSealed?:boolean; categories?:Record<string,number>; otherPending?:boolean
}

export default function RecoveryHealth({busy}:{busy:boolean}) {
  const [report,setReport]=useState<Report>()
  const [error,setError]=useState('')
  const [loading,setLoading]=useState(false)
  const pending=useRef<AbortController|null>(null)
  useEffect(()=>{
    function reset(){
      pending.current?.abort()
      pending.current=null
      setReport(undefined);setError('');setLoading(false)
    }
    const offSelect=onAccountSelectionChange(reset)
    const offBinding=onAccountBindingChange(reset)
    return ()=>{offSelect();offBinding();pending.current?.abort()}
  },[])
  async function inspect(){
    if(pending.current)return
    const controller=new AbortController()
    pending.current=controller
    setLoading(true);setReport(undefined);setError('')
    try{
      const latest=await request<Report>('/api/operating-accounts/recovery-health',{cache:'no-store',signal:controller.signal})
      if(!controller.signal.aborted)setReport(latest)
    }catch(e){
      if(!controller.signal.aborted)setError(e instanceof ApiError&&e.status===409?'账号或检查状态正在变化，请稍后重试':
        '无法核实本机恢复状态。请管理员核对原经营目录、控制记录和挂载。')
    }finally{
      if(pending.current===controller)pending.current=null
      if(!controller.signal.aborted)setLoading(false)
    }
  }
  const affected=Object.entries(report?.categories??{})
  const unavailable=Object.entries(report?.storage??{}).filter(([,v])=>['unavailable','unverified'].includes(v))
  return <section className="recovery-health" aria-label="备份与恢复诊断">
    <div className="sm-actions">
      <h3>备份与恢复</h3>
      <button type="button" className="sm-btn" disabled={loading||busy} onClick={()=>void inspect()}>
        {loading?'正在核对…':report?'重新检查':'检查本机状态'}
      </button>
    </div>
    {!report&&!error&&<p className="foot-note">按需读取本机目录、归档清单和独立请求日志。不会创建快照、重发请求或解除冻结。</p>}
    {error&&<p role="alert">{error}</p>}
    {report&&<>
      <p className="recovery-phase" role="status">{phases[report.phase][0]} · {localMoment(report.checkedAt)}</p>
      {report.phase==='unverified'&&report.fence&&<p role="alert">{report.fence==='hold'?'已检测到外发冻结标记。':'恢复接管记录缺失，外发已暂停。'}</p>}
      {report.issue&&<p role="alert">{issues[report.issue]}</p>}
      {unavailable.length>0&&<p role="alert">{unavailable.map(([k])=>stores[k]).join('、')}待核实。请先接回原目录，避免用空目录覆盖。</p>}
      {report.archive==='missing_objects'&&<p role="alert">清单中有对象缺失。请从可信备份找回并核对原件。</p>}
      <p>{phases[report.phase][1]}</p>
      {report.phase==='target_frozen'&&<>
        <p>恢复水位 {report.watermark} · 原请求序号 {report.baselineSeq} 至当前 {report.latestSeq} · {report.sourceSealed?'源端已封存':'源端尚未确认封存'}</p>
        <p>{!report.selected?'选择经营账号后重新检查，可查看本号未结类别。':affected.length?
          '本号待核 · '+affected.map(([k,n])=>categories[k]+' '+n+' 笔').join('、'):'本号暂未发现缺少证据的原请求。'}</p>
        <p className="foot-note">{report.otherPending?'还有本号范围外或尚未归属的请求，请管理员逐笔核查。':'仍须由管理员核实源端写权和原渠道结果。'}</p>
      </>}
      <details><summary>快照条件与核查来源</summary>
        <dl>{Object.entries(report.storage).map(([k,v])=><div key={k}><dt>{stores[k]}</dt><dd>{access[v]}</dd></div>)}</dl>
        <p>{report.snapshot==='stop_first'?'正式快照须先停机，再检查独占写权。':report.snapshot==='blocked'?'当前快照条件未满足。':'快照条件尚未核实。'}</p>
        {Object.values(report.storage).includes('writer')&&<p>共享目录留有写者记录，请管理员先确认原进程及子进程已退出。</p>}
        {report.latestCut!=null&&<p>最新清单水位 {report.latestCut} · {report.cutAt&&localMoment(report.cutAt)} · {report.manifestFiles} 个文件，抽查对象位置 {report.checkedObjects} / {report.indexedObjects}。</p>}
        {report.latestSeq!=null&&<p>独立日志最新序号 {report.latestSeq} · 最新快照截止 {report.cutSeq} · 日历撤销记录水位 {report.calendarSeq}。</p>}
        {report.journal==='legacy'&&<p>旧版归档未保存独立日志前缀摘要，需另行核对。</p>}
        <p className="foot-note">目录可读不能证明会话可续接。请管理员用 verify-archive 核验全部文件和数据库，再用 reconcile --check 预检原请求证据。</p>
      </details>
    </>}
  </section>
}
