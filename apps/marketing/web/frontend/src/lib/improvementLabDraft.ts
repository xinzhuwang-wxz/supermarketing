import type { Experiment, Scope } from './improvementLab'

type Review = Pick<Experiment,'scope'|'id'|'digest'|'state'|'canReview'|'pairs'>
export type Scores = Record<string,string>
type Draft = { order: string[]; current: string; scores: Scores }
const numeric = ['value','diversity','narrative','audience','minutes','costFen']
const outcomes = ['adopt','rework','decline']
const flags = ['fact','rights','privacy','permission']
const sides = ['left','right']

export function reviewKey({scope,id,digest}:Review) {
  return 'sm.review.v1:' + JSON.stringify([location.pathname,scope.accountId,scope.bindingGeneration,
    scope.flowId,scope.version,scope.flowDigest,id,digest])
}

function pointer(scope:Pick<Scope,'accountId'|'bindingGeneration'>) {
  return 'sm.last-review.v1:' + JSON.stringify([location.pathname,scope.accountId,scope.bindingGeneration])
}

export function lastReview(scope:Pick<Scope,'accountId'|'bindingGeneration'>) {
  try {
    const value = JSON.parse(sessionStorage.getItem(pointer(scope)) || 'null')
    if (value && typeof value.flowId === 'string' && Number.isSafeInteger(value.version) &&
        typeof value.experiment === 'string' && sessionStorage.getItem(value.key)) {
      return {accountId:scope.accountId,bindingGeneration:scope.bindingGeneration,flowId:value.flowId as string,version:value.version as number,experiment:value.experiment as string,pair:''}
    }
  } catch { /* Storage may be unavailable. */ }
}

// Only assessment fields are allowed. Never copy the whole form or a pair into storage.
export function pairScores(id:string, read:(name:string)=>string | undefined) {
  const scores:Scores = {}
  for (const side of sides) {
    const prefix = id + '-' + side + '-'
    for (const field of numeric) {
      const name = prefix + field
      const raw = read(name)
      if (typeof raw === 'string' && raw.length <= 64 && /^-?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(raw) && Number.isFinite(Number(raw))) scores[name] = raw
    }
    const outcome = read(prefix+'outcome')
    if (outcome && outcomes.includes(outcome)) scores[prefix+'outcome'] = outcome
    for (const flag of flags) {
      const name = prefix+'issues:'+flag
      if (read(name) === '1') scores[name] = '1'
    }
  }
  return scores
}

export function completePair(id:string, scores:Scores) {
  return sides.every(side => {
    const prefix = id + '-' + side + '-'
    return outcomes.includes(scores[prefix+'outcome']) && numeric.every(field => {
      const raw = scores[prefix+field]
      if (!raw) return field === 'costFen'
      const n = Number(raw)
      return n >= 0 && n <= (field === 'costFen' ? 1e10 : field === 'minutes' ? 1e5 : 100) &&
        (field === 'minutes' || Number.isInteger(n))
    })
  })
}

function eligible(row:Review) {
  return row.canReview && row.state === 'blind' && row.pairs.length > 0 &&
    new Set(row.pairs.map(p => p.id)).size === row.pairs.length
}

export function clearReview(row:Review) {
  try {
    sessionStorage.removeItem(reviewKey(row))
    const key = pointer(row.scope)
    if (JSON.parse(sessionStorage.getItem(key) || 'null')?.key === reviewKey(row)) sessionStorage.removeItem(key)
    return true
  } catch { return false }
}

export function readReview(row:Review) {
  if (!eligible(row)) return
  try {
    const draft:Draft = JSON.parse(sessionStorage.getItem(reviewKey(row)) || 'null')
    if (!draft || !Array.isArray(draft.order) || draft.order.length !== row.pairs.length ||
      !row.pairs.every(({id},i) => draft.order[i] === id) || !draft.order.includes(draft.current)) return
    const scores:Scores = {}
    for (const id of draft.order) Object.assign(scores,pairScores(id,key => draft.scores[key]))
    const firstMissing = draft.order.findIndex(id => !completePair(id,scores))
    const current = draft.order.indexOf(draft.current)
    return {scores,page:firstMissing < 0 ? current : Math.min(firstMissing,current)}
  } catch { return }
}

export function saveReview(row:Review, page:number, fields:Scores) {
  if (!eligible(row) || !row.pairs[page]) return false
  const order = row.pairs.map(p => p.id)
  const scores:Scores = {}
  for (const id of order) Object.assign(scores,pairScores(id,key => fields[key]))
  try {
    const key = reviewKey(row)
    sessionStorage.setItem(key,JSON.stringify({order,current:order[page],scores}))
    const {flowId,version} = row.scope
    sessionStorage.setItem(pointer(row.scope),JSON.stringify({flowId,version,experiment:row.id,key}))
    return true
  } catch {
    clearReview(row)
    return false
  }
}
