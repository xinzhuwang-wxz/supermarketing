import type { Fields } from './skillsFlow'
import { inputIssue } from './skillsFlowInputs.ts'

export const snapshotLimit = 512 * 1024
type Candidate = {id:string; title:string; url:string}
type Group = {id:string; skipped:number; label:string; error:string; items:Candidate[]; checkedAt:string}
export type DailyScope = {
  subscriptions:{key:string;name:string}[]
  accountId:string; bindingGeneration:number; flowId:string; flowRevision:number
  grantRevision:number; version:number; snapshot:string
}

function timestamp(value:unknown) {
  return typeof value === 'string' && Number.isFinite(Date.parse(value)) ? new Date(value).toISOString() : ''
}
export type DailySnapshot = {
  fetched:string; groups:Group[]; items:Candidate[]
  coverage:{expected:number; fresh:number; failed:number}
}

function record(raw:unknown):Fields {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw Error('请使用开放榜单版本 1 的 JSON 快照')
  return raw as Fields
}

function item(raw:unknown):Candidate {
  const {id,title,url} = record(raw)
  if (typeof id !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(id) ||
      typeof title !== 'string' || !title.trim() || title.length > 500 ||
      typeof url !== 'string' || url.length > 2048 || !/^https?:\/\//i.test(url) ||
      /[\s<>"'\\]/.test(url) || /[\p{Cc}\p{Bidi_Control}]/u.test(title+url)) {
    throw Error('榜单条目缺少有效编号、标题或公开原链')
  }
  const parsed = URL.parse(url)
  if (!parsed || parsed.port === '0' || parsed.username || parsed.password || !parsed.hostname.includes('.') ||
      /(?:^|\.)(?:localhost|local|internal)\.?$|^\d+\.\d+\.\d+\.\d+$/.test(parsed.hostname)) {
    throw Error('榜单条目需使用无凭据的公开网页链接')
  }
  return {id,title:title.trim(),url}
}

export function parseDailySnapshot(text:string):DailySnapshot {
  if (new TextEncoder().encode(text).length > snapshotLimit) throw Error('榜单文件超过 512 KiB')
  let raw:unknown
  try { raw = JSON.parse(text) } catch { throw Error('无法解析 JSON，请选择原始榜单文件') }
  const data = record(raw)
  const issue = inputIssue({snapshot:data})
  if (issue) throw Error(issue)
  if (data.version !== 1 || data.column !== '开放榜单' ||
      !Array.isArray(data.sources) || !data.sources.length || !Array.isArray(data.items)) {
    throw Error('请选择开放榜单版本 1 快照，至少包含一个来源和对应的读取状态')
  }
  const seen = new Set<string>()
  const entries = new Map<string,Candidate>()
  const groups = data.sources.map((source:unknown):Group => {
    const {id,status,error,items,label=id,skipped=0} = record(source)
    if (typeof id !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(id) || seen.has(id) ||
        typeof label !== 'string' || !label.trim() || label.length > 120 || /[\p{Cc}\p{Bidi_Control}]/u.test(label) ||
        typeof skipped !== 'number' || !Number.isSafeInteger(skipped) || skipped<0 || !Array.isArray(items)) {
      throw Error('榜单来源缺失、重复或格式错误')
    }
    seen.add(id)
    const checkedAt = timestamp(record(source).checkedAt)
    if (status === 'error' && !items.length && typeof error === 'string' && error.trim()) {
      return {id,skipped,label,checkedAt,error:error.slice(0,260),items:[]}
    }
    if (status !== 'fresh' || !items.length || error) throw Error(label+' 缺少有效条目或失败原因')
    const rows = items.map((row:unknown) => {
      const value = item(row)
      if (record(row).source !== id || entries.has(value.id)) throw Error(label+' 条目来源不符或编号重复')
      entries.set(value.id,value)
      return value
    })
    return {id,skipped,label,checkedAt,error:'',items:rows}
  })
  const fresh = groups.filter(g => !g.error).length
  const coverage = record(data.coverage)
  const expected = groups.length
  if (coverage.expected !== expected || coverage.fresh !== fresh || coverage.failed !== expected-fresh ||
      data.complete !== (fresh === expected && groups.every(group => !group.skipped))) {
    throw Error('覆盖统计与快照中来源的实际状态不符')
  }
  const items = data.items.map(item)
  for (const row of items) {
    const origin = entries.get(row.id)
    if (!origin || origin.title !== row.title || origin.url !== row.url) throw Error('综合榜条目与原榜单不一致')
  }
  if (new Set(items.map(row => row.id)).size !== items.length || new Set(items.map(row => row.url)).size !== items.length) {
    throw Error('综合榜编号或原链重复，请先去重')
  }
  const fetched = timestamp(data.fetched_at)
  return {groups,items,fetched,coverage:{expected,fresh,failed:expected-fresh}}
}

export function appendDailyStories(data:Fields,snapshot:DailySnapshot,selected:string[]) {
  const stories:Fields[] = Array.isArray(data.stories) ? data.stories : []
  const known = new Set(stories.flatMap(row => Array.isArray(row.sources) ? row.sources.map(source => source.url) : []))
  const items = snapshot.items.filter(row => selected.includes(row.id) && !known.has(row.url))
  if (!items.length) throw Error('请选择尚未添加的榜单条目')
  const added = items.map(({title,url}) => ({topic:title,sources:[{title,url}]}))
  const next = {...data,stories:[...stories,...added]}
  const issue = inputIssue(next)
  if (issue) throw Error(issue)
  return next
}
