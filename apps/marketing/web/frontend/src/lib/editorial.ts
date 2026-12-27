/** Shared receipt and revision data for the idea board and manuscript studio. */
import { ApiError, request } from './api'
import type { Channel, Draft, Variant } from './manuscripts'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from './pendingCommand'

export type Destination = {
  platform: Channel
  accountId: string
  bindingGeneration: number | null
}
export type Receipt = Destination & {
  manuscriptId: string
  variantId: string
  requestId: string
  ideaId: string
  ideaRevision: number
}
export type Copy = Pick<Draft, 'title' | 'body' | 'summary' | 'placements' | 'captions' | 'coverMissing' |
  'imageEvidence' | 'visualReview'> & { media?: string[]; mediaHashes?: string[] }
export type MediaChoice = 'base' | 'current' | 'incoming' | 'proposed'
export type ManualCopy = Pick<Copy, 'title' | 'body' | 'summary' | 'placements'> & { mediaChoice?: MediaChoice }
export type Conflict = {
  id: string
  status: 'open' | 'resolved'
  baseRevision: number
  currentRevision: number
  reason: string
  base: Copy
  current: Copy
  incoming: Copy
  proposed?: Copy
  disputedFields?: string[]
  sourceReviewRequired?: boolean
  sourceChecked?: boolean
  resolution?: Copy
  rationale: string
  actor: string
  createdAt: string
  decision?: 'current' | 'incoming' | 'manual'
  resolvedRevision?: number
}
export type Proposal =
  | ({ action: 'edit' } & Copy)
  | { action: 'lock'; locked: boolean }
  | { action: 'undo'; targetRevision: number }
  | ({ action: 'resolve'; conflictId: string; sourceChecked?: boolean; decision: 'current' | 'incoming' | 'manual' } & Partial<ManualCopy>)
  | { action: 'grant'; enabled: boolean }

export type Command = Proposal & { requestId: string; baseRevision: number; rationale: string }
export type EditResult = {
  requestId: string
  variantId: string
  revision: number
  reviewInvalidated: boolean
  conflictId?: string
  status: 'merged' | 'applied' | 'unchanged' | 'conflict' | 'locked' | 'unlocked' | 'resolved' | 'undone'
}
export type History = {
  originalId: string
  variantId: string
  revision: number
  snapshots: Record<string, Variant>
  operations: Record<string, {
    kind: string
    actor: string
    actorKind: string
    rationale: string
    createdAt: string
    result: EditResult
  }>
  conflicts: Record<string, Conflict>
  lock: { locked: boolean; actor: string } | null
  grantId: string
  grantOperations: Record<string, { enabled: boolean; grantId: string; baseRevision: number }>
}

const ideas = (id: string) => '/api/ideas/' + encodeURIComponent(id) + '/manuscripts'
const edits = (source: string, variant: string) =>
  '/api/manuscripts/' + encodeURIComponent(source) + '/variants/' + encodeURIComponent(variant) + '/edits'
const write = (data: object, method = 'POST') =>
  ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })

/** Only a definitive rejection permits forgetting an unacknowledged command. */
export const rejected = (error: unknown) =>
  error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408

/** Scope retries to the exact selection and check the original request before writing again. */
export async function createFromIdea(id: string, ideaRevision: number, destination: Destination) {
  const key = await pendingCommandKey('sm_idea_manuscript', [location.pathname, id, ideaRevision, destination])
  const matchesSelection = (row: Receipt) => row.ideaId === id &&
    row.accountId === destination.accountId && row.platform === destination.platform &&
    row.bindingGeneration === destination.bindingGeneration && row.ideaRevision === ideaRevision
  const previous = readPendingCommand(key)
  const requestId = previous || crypto.randomUUID()
  const forget = () => {
    if (readPendingCommand(key) === requestId) storePendingCommand(key, null)
  }
  if (previous) {
    const matches = await request<Receipt[]>(ideas(id) + '?requestId=' + encodeURIComponent(previous))
    const found = matches.find(item => item.ideaId === id && item.requestId === previous)
    if (found && !matchesSelection(found)) throw Error('原建稿回执与当前账号、绑定或平台不一致，请核对原选题')
    if (found) { forget(); return found }
  }
  storePendingCommand(key, requestId)
  if (readPendingCommand(key) !== requestId) throw Error('无法暂存建稿编号，请允许本机存储后重试')
  try {
    const result = await request<Receipt>(ideas(id), write({ ...destination, ideaRevision, requestId }))
    if (!matchesSelection(result)) {
      throw Error('建稿回执与当前选择不一致')
    }
    forget()
    return result
  } catch (error) {
    if (rejected(error)) { forget(); throw error }
    throw Error('暂时无法确认建稿结果，请按原条件查回后继续', { cause: error })
  }
}

// Cross-tab invalidation carries no grant, draft text or preview.
const revocationPrefix = 'sm_editorial_revoked:'
export function onEditorialRevocation(listener: (variant: string) => void) {
  const receive = (event: StorageEvent) => {
    if (event.key?.startsWith(revocationPrefix) && event.newValue) listener(event.key.slice(revocationPrefix.length))
  }
  window.addEventListener('storage', receive)
  return () => window.removeEventListener('storage', receive)
}

/** Endpoints for one platform version. Agent authority is managed separately from text edits. */
export const editorial = {
  receipts: () => request<Receipt[]>('/api/ideas/manuscripts'),
  history: (source: string, variant: string, signal?: AbortSignal) =>
    request<History>(edits(source, variant), { signal }),
  submit: (source: string, variant: string, command: Command) => {
    const path = edits(source, variant)
    if (command.action !== 'grant') return request<EditResult>(path, write(command))
    const { enabled, requestId, baseRevision } = command
    return request<{ grantId: string }>(path + '/grant', write({ enabled, requestId, baseRevision }, 'PUT')).then(result => {
      if (!enabled && !result.grantId) {
        try {
          localStorage.setItem(revocationPrefix + variant, requestId)
          localStorage.removeItem(revocationPrefix + variant)
        } catch { /* The server still checks the active grant on every operation. */ }
      }
      return result
    })
  },
}

/** Format, author, generation and topic changes still use exact-revision saves. */
export function canCollaborate(before: Draft, after: Draft) {
  return (['platform', 'accountId', 'format', 'mode', 'skill', 'tags', 'requestOnly', 'sourceGenerationId'] as const)
    .every(key => before[key] === after[key])
}

export function editorialChange(before: Draft, after: Draft): Proposal {
  const { title, body, summary, media, placements, captions, coverMissing, imageEvidence, visualReview } = after
  const copy = { action: 'edit' as const, title, body }
  if (copyOnly(before, after)) return copy
  if (copyOnly({ ...before, summary }, after)) return { ...copy, summary: summary ?? '' }
  const inline = media.slice(coverMissing ? 0 : 1)
  return { ...copy, summary, media, placements, coverMissing, visualReview,
    captions: captions && Object.fromEntries(Object.entries(captions).filter(([path]) => inline.includes(path))),
    imageEvidence: imageEvidence && Object.fromEntries(Object.entries(imageEvidence).filter(([path]) => media.includes(path))) }
}


export function copyOnly(before: Draft, after: Draft) {
  const context = (draft: Draft) => JSON.stringify({ ...draft, title: '', body: '',
    placements: draft.placements && Object.keys(draft.placements).length ? draft.placements : undefined })
  return context(before) === context(after)
}

/** A changed first or last line can be highlighted without comparing quadratic pairs of lines. */
export function changedRange(base: string, text: string) {
  const original = Array.from(base)
  const next = Array.from(text)
  let start = 0
  while (start < original.length && original[start] === next[start]) start++
  let end = 0
  while (end < Math.min(original.length, next.length) - start && original.at(-end - 1) === next.at(-end - 1)) end++
  return [next.slice(0, start).join(''), next.slice(start, next.length - end).join(''), next.slice(next.length - end).join('')]
}

/** Use unique unchanged lines as anchors to keep intervening paragraphs unmarked. */
export function changesByLine(base: string, value: string) {
  if (base === value) return [[value, '', '']]
  const before = base.split(/(?<=\n)/)
  const after = value.split(/(?<=\n)/)
  const unique = (lines: string[]) => {
    const indices = new Map<string, number>()
    lines.forEach((line, i) => {
      if (line.trim()) indices.set(line, indices.has(line) ? -1 : i)
    })
    return indices
  }
  const left = unique(before)
  const right = unique(after)
  const parts: string[][] = []
  let i = 0
  let j = 0
  function compare(endBefore: number, endAfter: number) {
    if (i === endBefore && j === endAfter) return
    parts.push(changedRange(before.slice(i, endBefore).join(''), after.slice(j, endAfter).join('')))
  }
  after.forEach((line, index) => {
    const anchor = left.get(line)
    if (anchor === undefined || anchor < i || right.get(line) !== index) return
    compare(anchor, index)
    parts.push([line, '', ''])
    i = anchor + 1
    j = index + 1
  })
  compare(before.length, after.length)
  return parts
}

/** Local hand reconciliation is scoped to the exact unresolved conflict. */
export function resolutionKey(variantId: string, conflictId: string) {
  return ['ms-resolution', location.pathname, variantId, conflictId].join(':')
}
