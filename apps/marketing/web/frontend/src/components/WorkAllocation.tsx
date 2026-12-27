import { useCallback,useEffect,useRef,useState } from 'react';
import WorkRunPanel from './WorkRunPanel';
import { workStates as labels } from './MatrixOperations';
import { discoveryFilter } from './discovery';
import { localStamp, orderAccounts, selectedVersion } from './signalView';
import { ApiError,request } from '../lib/api';
import { pendingCommandKey,readPendingCommand,storePendingCommand } from '../lib/pendingCommand';

type Target = { account: string; name: string };
type Choice = Target & {
  carried_from?: string
  matchRun?: string; brief_version?:number; id: string; work: string | null; gap: string | null; reservation: string | null; state: string;
  reason: string; next_review: string; cold_start: boolean; unselected_windows: number; retained_cents?: number };
type Result = { key: string; work: string; status: string; evidence: string };
type Allocation = { brief?:{ brief_version:number; budget_cents:number; deadline:string }; id: string; run: string; previous: string | null; version: number; inputs: { reason: string; budget: number; deadline: string;
  window: string; production_minutes_each?: number; review_minutes: number; minutes_each: number; unit_cents: number; priority: string[]; platform_cap: number; frequency: number }; decisions: Choice[]; results: Result[]; wakes?: { accepted: string; work: string; gap: string; status: string; reason: string; currentState: string }[] };

function post<T>(path: string, body: object) {
  return request<T>(path,{ method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body) });
}
export default function WorkAllocation({ opportunity, run, accounts, active, visible, targetWork, targetRun, prepare, matching, campaign, signal }: {
  opportunity: string; run: string; accounts: Target[]; active: string | null; visible: boolean; targetWork?: string; targetRun?: string; campaign: string; signal: string;
  prepare: (run: string, account: string, work: string) => Promise<void>; matching: boolean
}) {
  const api='/api/marketing-signals/opportunities/'+opportunity;
  const [versions,setVersions]=useState<Allocation[]>([]);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState('');
  const [selected,setSelected]=useState('');
  const [onlyAssigned,setOnlyAssigned]=useState(false);
  const pending=useRef(new Map<string,string>());
  const [account, setAccount]=useState<string>();
  const [editing, setEditing]=useState(false);
  const [loaded, setLoaded]=useState(false);
  const [error, setError]=useState('');
  const [query, setQuery]=useState('');
  const [preview,setPreview]=useState<{
    run:string
    inputs:Allocation['inputs']
    decisions:Pick<Choice,'account'|'name'|'state'|'reason'|'carried_from'>[]
  }>()
  const [prefill,setPrefill]=useState<Allocation>();
  const current=selectedVersion(versions, selected, targetWork);
  const ordered=orderAccounts(current?.decisions || [], active);
  const match=discoveryFilter(query);
  const rows=ordered.filter(d=>(!onlyAssigned || d.work) && match(d.name, d.reason, d.account, labels[d.state]));
  const focus=account ?? (targetWork ? rows.find(d=>d.work===targetWork)?.account : rows.find(d=>d.work)?.account);
  const setup=loaded && (editing || !versions.length);
  const generation=useRef(0);
  const load=useCallback(async () => {
    const seq=++generation.current;
    const rows=await request<Allocation[]>(api+'/allocations');
    if(seq===generation.current){setPreview(undefined);setVersions(rows);setLoaded(true);}
  },[api]);
  useEffect(()=>{
    const invalidate=()=>{ generation.current++ };
    if(visible) void act(load);
    return invalidate;
  },[load,visible]);
  async function act(fn: () => Promise<void>) {
    setBusy(true);setNotice('');setError('');
    try { await fn(); } catch(e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  }
  async function allocate(form:FormData, simulate:boolean) {
    setPreview(undefined)
    const deadline = form.get('deadline');
    if(typeof deadline !== 'string' || !Number.isFinite(Date.parse(deadline))) throw Error('请选择有效的截止日期和时间');
    const body:Record<string,unknown>={run,window:form.get('window'),
      deadline:values && Date.parse(deadline)===Date.parse(localDeadline!) ? values.deadline : new Date(deadline).toISOString(),reason:form.get('reason'),priority:form.getAll('priority')};
    for(const key of ['budget','unit_cents','review_minutes','minutes_each','platform_cap','frequency']) body[key]=Number(form.get(key));
    const estimate=form.get('production_minutes_each');
    if (estimate) body.production_minutes_each=Number(estimate);
    if (simulate) {
      const proposed=await post<NonNullable<typeof preview>>(api+'/allocations/preview',{
        ...body,command:crypto.randomUUID(),previous:versions[0]?.version??0
      })
      setPreview(proposed)
      return
    }
    const key=await pendingCommandKey('sm_pending_allocation',[opportunity,body]);
    const token=readPendingCommand(key) ?? pending.current.get(key) ?? '';
    const prior=/^([0-9a-f-]{36}):(\d+)$/.exec(token);
    const command=prior?.[1] ?? crypto.randomUUID();
    const previous=prior?Number(prior[2]):versions[0]?.version??0;
    const receipt=`${command}:${previous}`;
    pending.current.set(key,receipt);
    storePendingCommand(key,receipt);
    const forget=()=>{
      pending.current.delete(key);
      if(readPendingCommand(key)===receipt)storePendingCommand(key,null);
    };
    let allocation:Allocation;
    try {
      allocation=await post<Allocation>(api+'/allocations',{...body,command,previous});
    } catch (error) {
      if(error instanceof ApiError&&error.status<500&&error.status!==408) {
        forget();
        throw error;
      }
      throw new Error('分配结果暂无法确认，请按原条件重试，或刷新查看分配记录。',{cause:error});
    }
    setSelected(allocation.id);setAccount(undefined);setEditing(false);setQuery('');
    try {
      await load();
    } catch (error) {
      setNotice('组合分配已保存，暂时无法刷新记录，请稍后重试或查看分配记录。');
      void error;
      return;
    }
    forget();
    setNotice('组合分配已保存');
  }
  async function recordResult(work:string, allocation:string, form:FormData) {
    const body={allocation,outcome:form.get('outcome'),evidence:form.get('evidence')};
    const key=await pendingCommandKey('sm_pending_allocation_result',[opportunity,work,body]);
    const command=readPendingCommand(key) ?? pending.current.get(key) ?? crypto.randomUUID();
    pending.current.set(key,command);
    storePendingCommand(key,command);
    const forget=()=>{
      pending.current.delete(key);
      if(readPendingCommand(key)===command)storePendingCommand(key,null);
    };
    let result:Result;
    try {
      result=await post<Result>(api+'/works/'+work+'/result',{...body,key:command});
    } catch (error) {
      if(error instanceof ApiError&&error.status<500&&error.status!==408) {
        forget();
        throw error;
      }
      throw new Error('工作结果暂无法确认，请在原分配下按原凭据重试，或刷新查看结果。',{cause:error});
    }
    try {
      await load();
    } catch (error) {
      setNotice('工作结果已保存，暂时无法刷新记录。请稍后查看原分配或按原凭据重试。');
      void error;
      return;
    }
    forget();
    setNotice(labels[result.status]||result.status);
  }
  const values=prefill?.brief ? {...prefill.inputs,budget:prefill.brief.budget_cents,deadline:prefill.brief.deadline} : prefill?.inputs;
  const cutoff=values && new Date(values.deadline);
  const localDeadline=cutoff && new Date(cutoff.getTime()-cutoff.getTimezoneOffset()*60000).toISOString().slice(0,19);
  return <section className="work-allocation" aria-label="分配逐号工作">
    <div className="signal-tools">
      {current && <label>分配记录<select value={current.id} disabled={busy} onChange={e=>{
        setSelected(e.target.value); setAccount(undefined); setQuery('');
      }}>
        {versions.map(v=><option value={v.id} key={v.id}>v{v.version} · {v.inputs.reason}</option>)}</select></label>}
      <div className="sm-actions">
        {current && <button className="sm-btn" type="button" aria-expanded={setup} disabled={busy}
          onClick={()=>setEditing(!editing)}>{editing?'返回工作列表':'调整分配'}</button>}
        <button type="button" className="sm-btn" disabled={busy} onClick={()=>void act(load)}>刷新分配记录</button>
      </div>
    </div>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!loaded && busy && <p role="status">正在核对分配记录…</p>}
    <div hidden={!setup}>
    {versions.length > 0 && <p>
      <button className="btn btn-sm" type="button" disabled={busy} onClick={()=>{setPreview(undefined);setPrefill(versions[0])}}>沿用最新分配 v{versions[0].version} 的窗口与资源</button>
      {prefill && <> 已带入 v{prefill.version} 的容量与当前简报的预算、截止时间。调整预算或截止会更新活动简报。</>}
    </p>}
    <form key={prefill?.id} onChange={()=>setPreview(undefined)} onSubmit={e=>{e.preventDefault();const form=new FormData(e.currentTarget);const simulate=(e.nativeEvent as SubmitEvent).submitter?.getAttribute('value')==='preview'
        void act(()=>allocate(form,simulate));}}>
    <fieldset className="signal-fields" disabled={busy || matching}><legend>分配窗口与资源</legend>
      <label>资源日期（北京时间） <input required type="date" name="window" defaultValue={values?.window} /></label><label>分配截止（本机时间） <input required type="datetime-local" step="1" name="deadline" defaultValue={localDeadline} /></label>
      {([['budget','活动预算（分）',0],['unit_cents','每件预留（分）',0],['review_minutes','窗口审核分钟',0],
        ['minutes_each','每件审核分钟',1],['platform_cap','每平台件数',0],['frequency','每号频次',0]] as const).map(([name,label,min])=>
        <label key={name}>{label} <input name={name} type="number" min={min} required defaultValue={values?.[name]} /></label>)}
          <label>每件预计制作分钟（选填）<input name="production_minutes_each" type="number" min="0" max="100000" defaultValue={values?.production_minutes_each} /></label>
      <label>优先账号 <select multiple name="priority" defaultValue={values?.priority}>{accounts.map(a=><option key={a.account} value={a.account}>{a.name}</option>)}</select></label>
      <label>分配或调整理由 <input name="reason" required /></label><button className="sm-btn sm-btn--primary">提交组合分配</button>
          <button className="sm-btn" value="preview">预览分配影响</button>
          {preview && preview.run===run && <section className="signal-wide" aria-label="分配影响预览">
            <strong>试算结果 · 尚未占用新名额</strong>
            <p>审核 {preview.inputs.review_minutes} 分钟 · 每件审核 {preview.inputs.minutes_each} 分钟 · 每件预留 {preview.inputs.unit_cents} 分。提交时重新核对可用额度。</p>
            {preview.decisions.map(d=>{
              const previous=versions[0]?.decisions.find(old=>old.account===d.account)
              return <p key={d.account}>{d.name} · {previous && labels[previous.state]+' → '}{labels[d.state]} · {d.carried_from?'保留原分配':d.reason}</p>
            })}
          </section>}
    </fieldset></form>
    </div>
    {current && <div hidden={setup}>
      {current.run!==run && <p>来自其他匹配，本次提交将按上方匹配重新分配</p>}
      {targetWork && !current.decisions.some(d=>d.work===targetWork) && <p role="alert">此分配中没有指定工作，请核对分配版本</p>}
      <details className="signal-history">
        <summary>预算 {current.inputs.budget} 分 · 截止 {localStamp(current.inputs.deadline)} · 资源明细</summary>
        <p>资源日期 {current.inputs.window} · 审核 {current.inputs.review_minutes} 分钟 · 平台额度 {current.inputs.platform_cap} · 账号频次 {current.inputs.frequency}</p>
        <p>每件预计制作 {current.inputs.production_minutes_each === undefined ? '未登记' : current.inputs.production_minutes_each + ' 分钟'} · 制作估时不占审核额度</p>
        <p>每件预留 {current.inputs.unit_cents} 分 · 每件审核 {current.inputs.minutes_each} 分钟</p>
      </details>
      <div className="signal-tools">
        <input type="search" className="sm-field" aria-label="搜索分配记录" placeholder="搜索账号、状态或原因"
          value={query} onChange={event=>setQuery(event.target.value)} />
        <label className="matrix-assigned"><input type="checkbox" checked={onlyAssigned}
          onChange={e=>setOnlyAssigned(e.target.checked)}/> 只看已分配工作（{current.decisions.filter(d=>d.work).length}）</label>
      </div>
      {!rows.length && <p>没有匹配的分配记录 <button className="sm-btn" onClick={()=>{setQuery('');setOnlyAssigned(false)}}>清除筛选</button></p>}
      {ordered.map(d=><section key={d.id} data-allocation-account={d.account} hidden={!rows.includes(d)}>
        <button className="signal-row" aria-expanded={focus===d.account} onClick={()=>setAccount(focus===d.account?'':d.account)}>
          <span>{d.name}{d.account===active && ' · 当前账号'}</span><small>{labels[d.state]||d.state}</small>
        </button>
        <div hidden={focus!==d.account}>
        {current.brief && (d.brief_version || 1)<current.brief.brief_version && d.state!=='adopted' &&
          <p>此决定依据简报 v{d.brief_version || 1}，现为 v{current.brief.brief_version}。
            <a href={'#/ideas/campaign/'+campaign}>比较修订</a></p>}
        {d.carried_from && <p>本号保留原分配 · 简报 v{d.brief_version || 1}</p>}
          <p>{d.reason} · 复评 {d.next_review}</p>
        {d.retained_cents !== undefined && <p>本次保留原工作预留 {d.retained_cents} 分，已计入活动预算。</p>}
        {d.work && d.state!=='adopted' && <button type="button" className="sm-btn" disabled={busy || matching}
          onClick={()=>void prepare(d.matchRun || current.run, d.account, d.work!)}>{['waiting','needs_reevaluation'].includes(d.state)?'用验收素材复评本号':'仅复评本号'}</button>}
        {d.work && focus===d.account && <WorkRunPanel key={d.work} account={d.account} work={d.work} campaign={campaign}
          targeted={d.work===targetWork} targetRun={d.work===targetWork ? targetRun : undefined}/>}
        <div className="signal-tools">
          <details><summary>查看分配依据与编号</summary>
            <p>分配 {current.id} · 前版 {current.previous??'无'} · 匹配 {d.matchRun || current.run} · 决定 {d.id}</p>
            <p>工作 {d.work??'未投产'} · 资源预留 {d.reservation??'无'} · 缺口 {d.gap??'无'} · {d.cold_start?'冷启动':'有匹配历史'} · 连续未选窗口 {d.unselected_windows}</p>
          </details>
          {d.work && <a href={'#/ideas/signal/'+signal+'/'+d.work}>定位原工作</a>}
        </div>
        {d.work && <details><summary>登记工作结果</summary>
          <form onSubmit={e=>{e.preventDefault();const form=new FormData(e.currentTarget);const work=d.work;
            if(work)void act(()=>recordResult(work,current.id,form));
          }}><fieldset className="signal-fields" disabled={busy}><label>结果动作<select name="outcome"><option value="received">记录到达</option><option value="adopt">登记采用</option></select></label>
            <label>结果凭据<input required name="evidence" /></label><button className="sm-btn">登记工作结果</button></fieldset></form>
        </details>}
        </div>
      </section>)}
      {current.wakes?.map(w => <details key={w.accepted + w.work}>
        <summary>镜头回传 · {ordered.find(d=>d.work===w.work)?.name || '原工作'} · 当前{labels[w.currentState] ?? '待核实'}</summary>
        <p>验收时 · {w.reason}</p>
        <p>镜头验收 {w.accepted} · 原工作 {w.work} · 缺口 {w.gap}</p>
      </details>)}
      {current.results.map(r=><details key={r.key}><summary>{ordered.find(d=>d.work===r.work)?.name || '原工作'} · {labels[r.status]} · {r.evidence}</summary>
        <p>结果 {r.key} · 原工作 {r.work}</p></details>)}
    </div>}
  </section>;
}
