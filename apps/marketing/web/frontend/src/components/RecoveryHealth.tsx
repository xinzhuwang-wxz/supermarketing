import { localMoment } from '../lib/localMoment'
import { useEffect, useRef, useState } from 'react'
import { ApiError, request, onAccountBindingChange, onAccountSelectionChange } from '../lib/api'

const phases = {
  untracked:['尚未找到独立备份记录','请联系管理员确认是否已有备份。首次备份前，请先停止本机服务并等待后台任务结束。'],
  source:['本机负责记录提交结果','备份前请先停止本机服务，等待后台任务结束。每次外发前仍需确认本机有提交权限。'],
  source_sealed:['原设备已停止提交','请在恢复后的设备上核对原任务和接管状态。本机外发仍暂停。'],
  target_frozen:['恢复期间暂停外发','请核对原任务和费用，交给管理员预审。确认原设备已停止提交后再接管。'],
  transfer_pending:['接管尚未完成','请管理员核对原设备的提交权限和操作记录，避免重复提交。'],
  released:['已记录接管','请核对账号授权、模型服务和暂停的定时规则，按需重新授权。'],
  transferred:['已由其他设备接管','请在接管设备上核对原结果，本机不再提交新请求。'],
  unverified:['无法确认外发条件','请保留原有数据，由管理员检查恢复记录和原存储位置。'],
}
const stores:Record<string,string>={ operations:'经营数据',outputs:'作品文件',sessions:'对话记录',attachments:'对话附件',objects:'共享文件' }
const access:Record<string,string>={ accessible:'可读取',writer:'有写入记录',shared:'共享目录可读',not_configured:'未配置',
  not_observed:'未找到',unverified:'待核对存储位置',unavailable:'无法读取' }
const issues:Record<string,string>={ control:'恢复记录不完整或已变化',journal:'提交记录无法读取或与备份不一致',
  archive:'无法核实备份清单或文件',ownership:'接管权限和对账记录不一致',changed:'检查期间状态已变化，请重新检查' }
const categories:Record<string,string>={ work_model:'制作模型',scheduled:'渠道投递',scheduled_cancel:'渠道取消',legacy:'历史发布',skill:'技能操作',editorial:'审稿通知',other:'其他原请求' }
type Report = {
  phase:keyof typeof phases
  issue?:string
  fence?:string
  checkedAt:string
  selected:boolean
  storage: Record<string,string>
  snapshot:string
  archive:string
  journal:string
  watermark?:number
  latestCut?:number
  cutSeq?:number
  latestSeq?:number
  baselineSeq?:number
  calendarSeq?:number
  cutAt?:string
  manifestFiles?:number
  indexedObjects?:number
  checkedObjects?:number
  sourceSealed?:boolean
  categories?:Record<string,number>
  otherPending?:boolean
}

export default function RecoveryHealth({ busy }:{ busy:boolean }) {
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
      const latest=await request<Report>('/api/operating-accounts/recovery-health',{ cache:'no-store',signal:controller.signal })
      if(!controller.signal.aborted)setReport(latest)
    }catch(e){
      if(!controller.signal.aborted)setError(e instanceof ApiError&&e.status===409?'账号或检查状态正在变化，请稍后重试':
        '无法核实本机恢复状态。请管理员检查经营数据、恢复记录和存储位置。')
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
    {!report&&!error&&<p className="foot-note">检查备份是否可读，以及还有哪些提交待核对。检查不会创建备份、重发任务或恢复外发。</p>}
    {error&&<p role="alert">{error}</p>}
    {report&&<>
      <p className="recovery-phase" role="status">{phases[report.phase][0]} · {localMoment(report.checkedAt)}</p>
      {report.phase==='unverified'&&report.fence&&<p role="alert">{report.fence==='hold'?'已检测到外发冻结标记。':'恢复接管记录缺失，外发已暂停。'}</p>}
      {report.issue&&<p role="alert">{issues[report.issue]}</p>}
      {unavailable.length>0&&<p role="alert">{unavailable.map(([k])=>stores[k]).join('、')}待核实。请管理员核对原存储位置，避免用空目录覆盖。</p>}
      {report.archive==='missing_objects'&&<p role="alert">清单中有对象缺失。请从可信备份找回并核对原件。</p>}
      <p>{phases[report.phase][1]}</p>
      {report.phase==='target_frozen'&&<>
        <p>恢复批次 {report.watermark} · 原提交序号 {report.baselineSeq} 至当前 {report.latestSeq} · {report.sourceSealed?'源端已封存':'源端尚未确认封存'}</p>
        <p>{!report.selected?'选择经营账号后重新检查，可查看本号未结类别。':affected.length?
          '本号待核 · '+affected.map(([k,n])=>categories[k]+' '+n+' 笔').join('、'):'本号暂未发现缺少证据的原请求。'}</p>
        <p className="foot-note">{report.otherPending?'还有本号范围外或尚未归属的请求，请管理员逐笔核查。':'请管理员确认原设备已停止提交，并核查渠道结果。'}</p>
      </>}
      <details><summary>查看备份条件与检查明细</summary>
        <dl>{Object.entries(report.storage).map(([k,v])=><div key={k}><dt>{stores[k]}</dt><dd>{access[v]}</dd></div>)}</dl>
        <p>{report.snapshot==='stop_first'?'备份前须先停机，再确认仅本机能写入。':report.snapshot==='blocked'?'当前还不能备份。':'备份条件尚未核实。'}</p>
        {Object.values(report.storage).includes('writer')&&<p>共享目录留有写入记录，请管理员确认原服务和后台任务已结束。</p>}
        {report.latestCut!=null&&<p>备份批次 {report.latestCut} · {report.cutAt&&
          localMoment(report.cutAt)} · {report.manifestFiles} 个文件，抽查对象位置 {report.checkedObjects} / {report.indexedObjects}。</p>}
        {report.latestSeq!=null&&<p>最新操作序号 {report.latestSeq} · 最近备份截至 {report.cutSeq} · 日历撤销记录截至 {report.calendarSeq}。</p>}
        {report.journal==='legacy'&&<p>旧备份缺少部分校验信息，请管理员核对原记录。</p>}
        <p className="foot-note">恢复对话前，请管理员检查全部备份文件和数据，并预审原提交记录。</p>
      </details>
    </>}
  </section>
}
