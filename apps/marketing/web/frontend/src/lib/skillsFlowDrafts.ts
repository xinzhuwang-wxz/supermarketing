/** Local, tab-owned edits. Nothing in this module initiates a workflow command. */
import type { Fields, Graph } from './skillsFlow'

export type DraftOwner = { accountId:string; generation:number|null }
export type WorkspaceCopy = {
  layout?:import('./flowGraphDiff').LayoutBackup
  name:string; graph:Graph; inputs:Fields; mode:'画布'|'运行'|'记录'; runId:string
}
export type ArticleCopy = {title:string;body:string;note:string; supplements?:Fields}
type Kind = 'workspace'|'article'
type Content = {workspace:WorkspaceCopy;article:ArticleCopy}
export type DraftKey = DraftOwner & {
  kind:Kind; flowId:string; revision:number; runId?:string; waitId?:string; digest?:string
}
type Saved<T> = {key:DraftKey; data:T; updated:number}
const prefix = 'sm:flow-edit:v1:'
const memory = new Map<string,string>()
const hidden = /password|passwd|secret|authorization|cookie|token|api.?key|private.?key|access.?key|credential|(?:^|_)key$|keyNew|keyMasked|grantId|headers|attachment|rawFile|mediaBytes|base64|binary|password|密钥|密码|口令|令牌|凭据|隐私|附件|身份证|手机号|邮箱|privateNote|privateData/i
const sensitive = /(?:bearer\s+\S+|sk-[\w-]{12,}|-----BEGIN [\w ]*PRIVATE KEY|(?:password|passwd|token|api.?key|secret|signature|cookie|密码|密钥|令牌)\s*[=:：]\s*\S+|:\/\/[^/\s]+:[^/\s]+@|data:[^\s,]*,|blob:https?:|\/Users\/|\/home\/|[\w.+-]+@[\w.-]+\.\w+|(?:^|\D)1[3-9]\d{9}(?!\d)|[A-Za-z0-9+/]{160,}={0,2})/i
export function canStoreDraftText(value: string) { return !sensitive.test(value) }
function canStore(data:unknown):boolean {
  if(typeof data === 'string') return canStoreDraftText(data)
  if(data===null || typeof data!=='object') return true
  if(!Array.isArray(data) && Object.getPrototypeOf(data)!==Object.prototype) return false
  return Object.entries(data).every(([k,v])=>!hidden.test(k) && !['__proto__','constructor','prototype'].includes(k) && canStore(v))
}

export function workspaceKey(scope:DraftOwner,id='',revision=0):DraftKey {
  return {accountId:scope.accountId,generation:scope.generation,kind:'workspace',flowId:id,revision}
}
export function articleKey(scope:DraftOwner,flowId:string,version:number,runId:string,waitId:string,digest:string):DraftKey {
  return {accountId:scope.accountId,generation:scope.generation,kind:'article',flowId,revision:version,runId,waitId,digest}
}
function id(key:DraftKey) {
  return prefix + JSON.stringify([location.pathname,key.accountId,key.generation,key.kind,key.flowId,key.revision,key.runId,key.waitId,key.digest])
}
export function removeDraft(key:DraftKey) {
  const index=id(key)
  try { sessionStorage.removeItem(index); memory.delete(index) }
  catch { memory.set(index,'') }
}
export function storeDraft(key:DraftKey,data:WorkspaceCopy|ArticleCopy) {
  const index=id(key)
  const payload=JSON.stringify({key,data,updated:Date.now()})
  try {
    if (canStore(data)) {
      sessionStorage.setItem(index,payload)
      memory.delete(index)
      return true
    }
    sessionStorage.removeItem(index)
  } catch { /* Private input and quota failures both stay in this document only. */ }
  memory.set(index,payload)
  return false
}

function record(value:unknown):value is Fields {
  return !!value && typeof value==='object' && !Array.isArray(value)
}
function valid(kind:Kind,data:unknown) {
  if(!record(data)) return false
  if(kind==='article') return (data.supplements===undefined || record(data.supplements)) && ['title','body','note'].every(k => typeof data[k]==='string')
  const graph=data.graph
  return typeof data.name==='string' && typeof data.runId==='string' && ['画布','运行','记录'].includes(String(data.mode))
    && record(data.inputs) && record(graph) && Array.isArray(graph.nodes) && Array.isArray(graph.edges)
    && graph.nodes.every(n => record(n) && typeof n.id==='string' && typeof n.kind==='string' && (n.config===undefined || record(n.config)))
    && graph.edges.every(e => record(e) && typeof e.source==='string' && typeof e.target==='string')
}
function read<T>(index:string):Saved<T>|undefined {
  try {
    const raw=memory.get(index) ?? sessionStorage.getItem(index)
    if(!raw) return
    const row=JSON.parse(raw)
    if (!row.key || id(row.key)!==index || !Number.isSafeInteger(row.updated) ||
        !Number.isSafeInteger(row.key.revision) || !valid(row.key.kind,row.data)) return
    return row
  } catch { return }
}
export function drafts<K extends Kind>(owner:DraftOwner,kind:K) {
  const keys=new Set(memory.keys())
  try {
    for(let i=0;i<sessionStorage.length;i++) {
      const k=sessionStorage.key(i)
      if(k) keys.add(k)
    }
  } catch { /* Reads remain available in memory. */ }
  const start=prefix+JSON.stringify([location.pathname,owner.accountId,owner.generation,kind]).slice(0,-1)+','
  return [...keys].filter(k=>k.startsWith(start)).flatMap(k=>{
    const entry=read<Content[K]>(k)
    return entry ? [entry] : []
  }).sort((a,b)=>b.updated-a.updated)
}
export function readWorkspace(key:DraftKey) {
  return read<WorkspaceCopy>(id(key))?.data
}
export function readArticle(key:DraftKey) {
  return read<ArticleCopy>(id(key))?.data
}
