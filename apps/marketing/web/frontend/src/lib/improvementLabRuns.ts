import type { Run, Snapshot } from './skillsFlow'
import type { Experiment, Scope, View } from './improvementLab'

export type RunScope = Scope & {flowDigest:string}
export type MethodEvent = {action:string; at:string}
export type MethodTimeline = {id:string; digest:string; events:MethodEvent[]}[]
export type MethodTrace = RunScope & {timeline:MethodTimeline}
export type ExperimentTrace = MethodTrace & Pick<View,'options'|'feedback'> & {experiment:Experiment}
export type RecordedRun = Run & {bindingGeneration?:number; policies?:Record<string,unknown>}

export function syntheticRun(run: RecordedRun, feedback: View['feedback']) {
  return Object.values(run.policies ?? {}).some(policy =>
    !!policy && typeof policy === 'object' && 'classification' in policy && policy.classification === 'synthetic'
  ) || feedback.some(item => item.runId === run.id && item.classification === 'synthetic')
}

export function measuredSource(run: RecordedRun, feedback: View['feedback']) {
  return !syntheticRun(run, feedback) && !Object.values(run.policies ?? {}).some(policy =>
    !!policy && typeof policy === 'object' && Object.keys(policy).length > 0)
}

export const stepLabels: Record<string,string> = {
  spacing:'清理行首尾空白',direct:'删除固定寒暄开场',lead:'原文导读先行',abstract:'重点摘录',paragraph:'按句分段',
  tutorial:'教程动作索引摘录',punctuation:'规范中文标点',pipeline:'整理后分段',editorial:'自定编排步骤',
}
export const objectTypes: Record<string,string> = { preference:'偏好',strategy:'策略',skill:'技能',workflow:'流程' }
export function classification(value:string) {
  if (value === 'synthetic') return '合成演练'
  if (value === 'measured') return '离线实测'
  return '类型未记录'
}

export function traceAddress(scope:Scope, experimentId?:string) {
  const params = new URLSearchParams({accountId:scope.accountId,flowId:scope.flowId,version:String(scope.version)})
  if (experimentId) params.set('experimentId',experimentId)
  return '/api/rsi/trace?' + params
}

export function sameMethodScope(a:RunScope,b:RunScope) {
  return a.accountId === b.accountId && a.bindingGeneration === b.bindingGeneration &&
    a.flowId === b.flowId && a.version === b.version && !!a.flowDigest && a.flowDigest === b.flowDigest
}

type Policy = RunScope & {
  id:string; digest:string; key:string; level:number; classification:string
  objectVersion?: Experiment['objectVersion'] & {key:string}
}
type Method =
  | {kind:'unknown'}
  | {kind:'original'; scope:RunScope}
  | {kind:'trial'; scope:RunScope; policy:Policy}

/** The digest indexes the pinned parent or subflow, never today's editable graph. */
export function methodFor(run:RecordedRun, snapshot:Snapshot & {flowId?:string} = run.snapshot): Method {
  const {accountId,bindingGeneration,policies} = run
  const {flowId,version,digest:flowDigest} = snapshot
  if (!accountId || !Number.isSafeInteger(bindingGeneration) || bindingGeneration == null ||
      !version || !flowId || !flowDigest || !policies || !Object.hasOwn(policies,flowDigest) ||
      (snapshot === run.snapshot && (version !== run.version || flowId !== run.flowId))) return {kind:'unknown'}
  const scope = {accountId,bindingGeneration,flowId,version,flowDigest}
  const raw = policies[flowDigest]
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {kind:'unknown'}
  if (Object.keys(raw).length === 0) return {kind:'original',scope}
  const policy = raw as Policy
  if (!sameMethodScope(scope,policy) || !Object.hasOwn(stepLabels,policy.key) ||
      !Number.isInteger(policy.level) || policy.level < 1 || policy.level > 4 ||
      !/^[a-f0-9]{32}$/.test(policy.id) || !policy.digest ||
      (policy.objectVersion && policy.objectVersion.key !== policy.key)) return {kind:'unknown'}
  return {kind:'trial',scope,policy}
}

export function methodTitle(method:Method) {
  if (method.kind === 'unknown') return '方法未核实'
  if (method.kind === 'original') return '原方法'
  const {key,level,objectVersion} = method.policy
  const version = objectVersion?.revision ? ' v' + objectVersion.revision : ''
  return 'L' + level + ' ' + stepLabels[key] + version
}

// Preserve Python's microseconds when an automatic stop and run creation share a millisecond.
function microseconds(value:string) {
  const fraction = value.match(/\.(\d+)/)?.[1] ?? ''
  return Date.parse(value)*1000 + Number(fraction.padEnd(6,'0').slice(3,6))
}

/** A later rollback of an already paused trial cannot displace a newer activation. */
export function previousTrial(timeline:MethodTimeline, createdAt:number) {
  const started = Math.round(createdAt*1e6)
  const active = timeline.flatMap(row => row.events
    .filter(event => event.action === 'activate' && microseconds(event.at) <= started)
    .map(event => ({row,time:microseconds(event.at)})))
    .sort((a,b) => b.time-a.time)
  if (!active.length || active[0].time === active[1]?.time) return
  const {row,time} = active[0]
  const end = row.events.findLast(e => ['pause','rollback','stop'].includes(e.action) &&
    microseconds(e.at) >= time && microseconds(e.at) <= started)
  if (end) return {id:row.id,action:end.action}
}

export function relatedRuns(runs:RecordedRun[], scope:RunScope, row:Experiment, timeline:MethodTimeline) {
  const trials:RecordedRun[] = []
  const restored:RecordedRun[] = []
  for (const run of runs) {
    if (run.trial || run.accountId !== scope.accountId || run.bindingGeneration !== scope.bindingGeneration) continue
    const snapshots:Snapshot[] = [run.snapshot]
    for (const snapshot of snapshots) {
      for (const pin of Object.values(snapshot.nodes ?? {})) {
        if (pin.subflow) snapshots.push(pin.subflow)
      }
      if (snapshot.digest !== scope.flowDigest) continue
      const method = methodFor(run,snapshot)
      if (method.kind === 'unknown' || !sameMethodScope(method.scope,scope)) continue
      if (method.kind === 'trial' && method.policy.id === row.id && method.policy.digest === row.digest) trials.push(run)
      if (method.kind === 'original' && snapshot === run.snapshot &&
        previousTrial(timeline,run.createdAt)?.id === row.id) restored.push(run)
      break
    }
  }
  return {trials,restored:restored.sort((a,b) => a.createdAt-b.createdAt)[0]}
}
