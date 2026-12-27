import type { Idea, IdeaInput } from '../lib/api'

export type PendingEdit = { initial: IdeaInput; form: IdeaInput; id: string | null }
export type EditOwner = { workspace: string; accountId: string; generation?: number }

export function ideaInput(row: Idea): IdeaInput {
  return {
    revision: row.revision, accountId: row.accountId, bindingGeneration: row.bindingGeneration,
    title: row.title, note: row.note ?? '', source: row.source ?? '', status: row.status,
    campaignId: row.campaignId, workId: row.workId,
  }
}

export const mergeFields = ['title', 'note', 'source', 'status', 'links'] as const
export type MergeField = typeof mergeFields[number]
export type Choices = Partial<Record<MergeField, 'mine' | 'latest'>>

function value(input: IdeaInput, field: MergeField) {
  return field === 'links' ? JSON.stringify([input.campaignId || '', input.workId || '']) : input[field] || ''
}

export function compatible(initial: IdeaInput, form: IdeaInput, latest: IdeaInput) {
  return !!initial.revision && !!latest.revision && latest.revision > initial.revision &&
    initial.revision === form.revision && [latest, form].every(item =>
      (item.accountId || '') === (initial.accountId || '') && item.bindingGeneration === initial.bindingGeneration)
}

export function differences(initial: IdeaInput, form: IdeaInput, latest: IdeaInput) {
  return mergeFields.map(field => {
    const base = value(initial, field)
    const mine = value(form, field)
    const remote = value(latest, field)
    const choice: Choices[MergeField] = mine === remote || mine === base ? 'latest' : remote === base ? 'mine' : undefined
    return { field, choice, identical: mine === remote, changed: mine !== base || remote !== base }
  })
}

export function resolveEdit(initial: IdeaInput, form: IdeaInput, latest: IdeaInput, choices: Choices) {
  if (!compatible(initial, form, latest)) return
  const merged = { ...latest }
  for (const { field, choice } of differences(initial, form, latest)) {
    const selected = choices[field] ?? choice
    if (!selected) return
    if (selected !== 'mine') continue
    if (field === 'links') {
      // Explicit empty links clear the latest pair when the original had neither.
      merged.campaignId = form.campaignId || ''
      merged.workId = form.workId || ''
    } else if (field === 'title') merged.title = form.title
    else merged[field] = form[field]
  }
  return merged
}

// One open modal per owner. Keep the complete base with the edits, never substitute a fresh list row.
const fallback = new Map<string, string>()
export function ideaEditKey(owner: EditOwner) {
  return 'sm:idea-edit:v1:' + JSON.stringify([window.location.pathname, owner.workspace, owner.accountId, owner.generation])
}

function valid(input: IdeaInput, owner: EditOwner) {
  return input && typeof input.title === 'string' &&
    [input.note, input.status, input.source, input.campaignId, input.workId, input.accountId]
      .every(v => v === undefined || typeof v === 'string') &&
    (!input.accountId || input.accountId === owner.accountId) &&
    (input.bindingGeneration === undefined || input.bindingGeneration === owner.generation) &&
    Object.keys(input).every(k => ['title', 'note', 'source', 'status', 'campaignId', 'workId', 'accountId', 'bindingGeneration', 'revision'].includes(k))
}

export function readIdeaEdit(owner: EditOwner): PendingEdit | undefined {
  const key = ideaEditKey(owner)
  try {
    const text = fallback.get(key) ?? window.sessionStorage.getItem(key)
    if (!text) return
    const saved = JSON.parse(text)
    if (saved.key !== key) return
    const { id, initial, form } = saved.edit
    if (!valid(initial, owner) || !valid(form, owner) || form.revision !== initial.revision) return
    if (id === null ? initial.revision !== undefined :
      !id || typeof id !== 'string' || !Number.isSafeInteger(initial.revision) || initial.revision < 1) return
    if (id && initial.accountId && (initial.accountId !== form.accountId ||
        initial.bindingGeneration !== owner.generation || form.bindingGeneration !== owner.generation)) return
    return { id, initial, form }
  } catch { return }
}

export function rememberIdeaEdit(key: string, edit?: PendingEdit) {
  const text = edit ? JSON.stringify({ key, edit }) : ''
  try {
    if (text) window.sessionStorage.setItem(key, text)
    else window.sessionStorage.removeItem(key)
    fallback.delete(key)
    return true
  } catch {
    fallback.set(key, text)
    // A full quota can leave an obsolete revision on disk. Do not recover that copy.
    try { window.sessionStorage.removeItem(key) } catch { /* Storage access disabled. */ }
    return false
  }
}
