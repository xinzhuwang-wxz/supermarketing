import { canStoreDraftText } from '../lib/skillsFlowDrafts.ts'
import type { Fields, Sample } from './trialMaterials.ts'

export type TrialDraft = {
  form: Fields
  samples: Sample[]
  index: number
  step: number
  classification: string
}
export function trialKey(account: string, generation: number, report: string, proposal: string,
  version: string, base: number, measured: boolean) {
  return 'sm:trial-draft:v1:' + JSON.stringify([location.pathname, account, generation, report, proposal, version, base, measured])
}

const plan = new Set(['key', 'standard', 'group', 'model', 'start', 'end', 'conditions', 'rubric', 'floor',
  'calibration', 'repeats', 'timeGain', 'timeMax', 'feeGain', 'feeMax'])
const work = new Set(['task', 'cohort', 'brief', 'material', 'draft', 'candidate'])
const round = new Set(['pass', 'adopt', 'cost', 'fact', 'rights', 'minutes'])
const memory = new Map<string, string>()

function fields(row: Fields, allowed: Set<string>) {
  return row && typeof row === 'object' && !Array.isArray(row) &&
    Object.entries(row).every(([k, value]) => allowed.has(k) && typeof value === 'string')
}
function valid(d: TrialDraft) {
  return d && Object.keys(d).every(k => ['form','samples','index','step','classification'].includes(k)) &&
    ['synthetic', 'measured'].includes(d.classification) && [0, 1, 2].includes(d.step) &&
    fields(d.form, plan) && Number.isInteger(d.index) && Array.isArray(d.samples) && d.samples.length <= 500 &&
    !!d.samples[d.index] && d.samples.every(s => s && Object.keys(s).every(k => k === 'work' || k === 'rounds') &&
      fields(s.work, work) && Array.isArray(s.rounds) && s.rounds.length <= 20 && s.rounds.every(r => fields(r, round)))
}
function warn(event: BeforeUnloadEvent) {
  event.preventDefault()
  event.returnValue = true
}
function mark(key: string, text?: string) {
  if (text === undefined) memory.delete(key)
  else memory.set(key, text)
  if ([...memory.values()].some(Boolean)) window.addEventListener('beforeunload', warn)
  else window.removeEventListener('beforeunload', warn)
}

export function readTrialDraft(key: string): { draft: TrialDraft, temporary: boolean } | undefined {
  try {
    const raw = memory.get(key) ?? sessionStorage.getItem(key)
    if (!raw) return
    const saved = JSON.parse(raw)
    if (saved.key === key && valid(saved.draft)) return { draft: saved.draft, temporary: memory.has(key) }
  } catch { /* An unreadable record must not supply trial inputs. */ }
}

export function clearTrialDraft(key: string, submitted?: TrialDraft) {
  if (submitted && JSON.stringify(readTrialDraft(key)?.draft) !== JSON.stringify(submitted)) return false
  try {
    sessionStorage.removeItem(key)
    mark(key)
    return true
  } catch {
    mark(key, '')
    return false
  }
}

export function saveTrialDraft(key: string, draft: TrialDraft) {
  if (!valid(draft)) return false
  const raw = JSON.stringify({ key, draft })
  const safe = (data: Fields) => Object.values(data).every(value =>
    canStoreDraftText(value) && !/(?:authorization|凭据|口令|access[_-]?key)\s*[:：=]\s*\S+/i.test(value))
  try {
    if (raw.length <= 1_000_000 && safe(draft.form) &&
      draft.samples.every(s => safe(s.work) && s.rounds.every(safe))) {
      sessionStorage.setItem(key, raw)
      mark(key)
      return true
    }
  } catch { /* Quota or browser policy. Keep the active edit in this document. */ }
  try { sessionStorage.removeItem(key) } catch { /* Do not restore an older copy over the in-memory edit. */ }
  mark(key, raw)
  return false
}
