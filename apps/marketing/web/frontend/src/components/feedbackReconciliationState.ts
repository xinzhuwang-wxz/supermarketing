export const labels = { pending:'待补',clock:'缺时刻',scheduled:'未到期',done:'已齐',all:'全部' }
export type Filter = keyof typeof labels
export type Progress = Exclude<Filter,'all'>
export type Position = { demo:boolean; filter?:Filter; query:string; page:number; anchor:string }
type Candidate = {
  simulation:boolean
  taskId:string
  publicationId:string
  operationId?:string
  versionId?:string
  actualTitle:string
  state:Progress
  hours?:number
  windowEnd?:string
  windowStart?:string
  overdue?:boolean
  readings:{ eventId?:string;late?:boolean;revision?:number;issue:string }[]
}
const key='sm:feedback-window-position'
const active='sm:feedback-window-active'
const pageSize=12

export function scopeKey(account:string,generation?:number) {
  let selection=''
  try { selection=localStorage.getItem('sm_account_selection_changed')??'' } catch { /* Session only. */ }
  return [account,generation,selection].join(':')
}
export function wasActive(scope:string) {
  try { return !!scope && sessionStorage.getItem(active)===scope } catch { return false }
}
export function markActive(scope:string,show:boolean) {
  if(!scope)return
  try {
    if(show)sessionStorage.setItem(active,scope)
    else sessionStorage.removeItem(active)
  } catch { /* The panel remains usable without session storage. */ }
}
export function restore(scope:string):Position {
  const empty={ demo:false,query:'',anchor:'',page:0 }
  try {
    const data=JSON.parse(sessionStorage.getItem(key)??'null')
    if(data?.scope===scope && typeof data.demo==='boolean' && typeof data.query==='string'
      && Number.isSafeInteger(data.page) && data.page>=0 && typeof data.anchor==='string'
      && (!data.filter||Object.hasOwn(labels,data.filter)))return data
  } catch { /* Fall back to the first page. */ }
  return empty
}
export function remember(scope:string,position:Position) {
  try { sessionStorage.setItem(key,JSON.stringify({ ...position,scope })) } catch { /* Tab-only state is optional. */ }
}

export function selectPage<T extends Candidate>(items:T[],position:Position,state:Filter) {
  const words=position.query.trim().toLowerCase().replace(/(\d)\s*小时/g,'$1h').split(/\s+/).filter(Boolean)
  const matched=items.filter((item)=>{
    if(item.simulation!==position.demo||(state!=='all'&&item.state!==state))return false
    if(!words.length)return true
    const text=[item.actualTitle,item.publicationId,item.operationId,item.versionId,item.taskId,labels[item.state],
      item.windowStart,item.windowEnd,item.hours&&item.hours+'h',item.overdue&&'超期',
      ...item.readings.flatMap(r=>[r.eventId,r.issue,r.late&&'迟到',(r.revision??0)>1&&'更正']),
    ].filter(Boolean).join(' ').toLowerCase()
    return words.every(word=>/^\d+h$/.test(word)?item.hours===Number(word.slice(0,-1)):text.includes(word))
  })
  const anchor=position.anchor?matched.findIndex(row=>row.taskId===position.anchor):-1
  const pages=Math.max(1,Math.ceil(matched.length/pageSize))
  const page=anchor>=0?Math.floor(anchor/pageSize):Math.min(position.page,pages-1)
  return { page,pages,total:matched.length,rows:matched.slice(page*pageSize,(page+1)*pageSize) }
}

export function entryIssue(fields:(name:string)=>string,windowEnd:string,now=Date.now()){
  const observed=Date.parse(fields('observed'))
  const received=Date.parse(fields('received'))
  if(!Number.isFinite(observed))return { field:'observed',message:'请填写有效的观察时间。' }
  if(fields('received')&&(!Number.isFinite(received)||received<observed))
    return { field:'received',message:'来源接收时间不能早于观察时间。请核对两个时刻，若来源未提供接收时间可留空。' }
  if(observed<Date.parse(windowEnd))return { field:'observed',message:'观察时间早于窗口截止，请填写窗口结束后的实际观察时间。' }
  if(observed>now)return { field:'observed',message:'观察时间不能晚于当前时间。' }
  if(received>now)return { field:'received',message:'来源接收时间不能晚于当前时间。' }
  if(!fields('value')&&!fields('missing'))return { field:'missing',message:'没有读数时请填写缺失原因。真实零值请在读数栏填 0。' }
  return null
}
