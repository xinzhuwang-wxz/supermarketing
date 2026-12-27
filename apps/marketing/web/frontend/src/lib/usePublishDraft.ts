import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { loadPublishDraft, PUBLISH_KEY, publishDraftIsCurrent, readPublishEdit, savePublishDraft, unusedPublishDraft } from './store'
import type { PublishDraft } from './store'

const CALENDAR = PUBLISH_KEY + ':calendar:'
const LAST_MANUAL = 'sm:last-manual-draft'

/** A recovered named calendar entry is never the shared temporary or automatic draft. */
function storageKey(mode: 'manual' | 'automatic' | 'temporary', seed?: PublishDraft, workspace?: string) {
  const lastKey = workspace ? LAST_MANUAL + ':' + workspace : LAST_MANUAL
  const source = seed?.manualDraftSource
  if (source && !source.accountId && workspace==='local') {
    const current = readPublishEdit().draft.manualDraftSource
    if (current && !current.accountId && current.id===source.id && current.revision===source.revision) return PUBLISH_KEY
    return CALENDAR + JSON.stringify([source.platform, '', 0, source.id, source.revision])
  }
  if (source?.accountId) {
    const last = sessionStorage.getItem(lastKey)
    if (last?.startsWith(CALENDAR)) {
      const saved = readPublishEdit(last).draft.manualDraftSource
      if (saved && saved.id === source.id && saved.platform === source.platform && saved.accountId === source.accountId &&
        (saved.bindingGeneration ?? 0) === (source.bindingGeneration ?? 0) && saved.revision === source.revision) return last
    }
    return CALENDAR + JSON.stringify([source.platform, source.accountId, source.bindingGeneration ?? 0, source.id, source.revision])
  }
  if (workspace) {
    if (mode === 'manual' && !source) {
      const previous = sessionStorage.getItem(lastKey) ?? sessionStorage.getItem(LAST_MANUAL)
      if (previous?.startsWith(CALENDAR)) {
        const prior = readPublishEdit(previous).draft.manualDraftSource
        if (prior && !prior.accountId && workspace==='local') return previous
        if (prior?.accountId && prior.accountId+'_'+(prior.bindingGeneration??0) === workspace) return previous
      }
    }
    const key = PUBLISH_KEY + ':workspace:' + workspace
    // Only a matching explicit owner may resume a former calendar entry in the shared slot.
    const legacy = readPublishEdit().draft.manualDraftSource
    if (mode==='manual' && !source && legacy?.accountId && legacy.accountId+'_'+(legacy.bindingGeneration??0)===workspace &&
      (!sessionStorage.getItem(lastKey) || sessionStorage.getItem(lastKey)===PUBLISH_KEY)) return PUBLISH_KEY
    if (workspace !== 'local') return key
    return legacy?.accountId ? PUBLISH_KEY + ':temporary' : PUBLISH_KEY
  }
  // Older installations could have saved a named entry in the shared slot.
  // Retain it under its original key and use a clean slot for unrelated edits.
  const legacy = !!readPublishEdit().draft.manualDraftSource?.accountId
  if (mode === 'manual' && !source) {
    const last = sessionStorage.getItem(lastKey)
    if (last?.startsWith(CALENDAR) || (legacy && (!last || last === PUBLISH_KEY))) return last || PUBLISH_KEY
  }
  return legacy ? PUBLISH_KEY + ':temporary' : PUBLISH_KEY
}

export function usePublishDraft(seed?: PublishDraft, mode: 'manual' | 'automatic' | 'temporary' = 'automatic', workspace?: string) {
  const [initial] = useState(() => {
    try {
      const key = storageKey(mode, seed, workspace)
      // The keyed editor owns both addresses. A late save must never point another workspace at this draft.
      const lastManualKey = mode === 'automatic' ? undefined : workspace ? LAST_MANUAL + ':' + workspace : LAST_MANUAL
      const { base, draft, touched } = readPublishEdit(key)
      const resume = (key.startsWith(CALENDAR) && !!draft.manualDraftSource) ||
        (workspace==='local' && !!seed?.manualDraftSource && !!draft.manualDraftSource &&
          seed.manualDraftSource.id===draft.manualDraftSource.id && seed.manualDraftSource.revision===draft.manualDraftSource.revision)
      return { key, lastManualKey, base, draft: seed && !resume ? { ...draft, ...seed } : draft, touched, error: '' }
    } catch {
      const draft = workspace ? { title:'',body:'',platforms:[],overrides:{},tags:'' } : loadPublishDraft(PUBLISH_KEY + ':temporary')
      return { key: PUBLISH_KEY, base: draft, draft: seed ?? draft, error: '无法读取浏览器草稿，原记录已保留。请先核对本机数据。' }
    }
  })
  const base = useRef(initial.base)
  const touched = useRef(new Set(initial.touched))
  const [draft, setDraft] = useState(initial.draft)
  const [error, setError] = useState(initial.error)
  const [conflict, setConflict] = useState<PublishDraft>()
  const [revision, setRevision] = useState(0)
  const resolution = useRef<{ against: PublishDraft; keepMine: boolean } | undefined>(undefined)
  const refresh = () => setRevision(value => value + 1)

  useEffect(() => {
    const changed = (event: StorageEvent) => {
      if (event.key === initial.key || event.key === null) refresh()
    }
    window.addEventListener('storage', changed)
    window.addEventListener('focus', refresh)
    return () => {
      window.removeEventListener('storage', changed)
      window.removeEventListener('focus', refresh)
    }
  }, [initial.key])

  useLayoutEffect(() => {
    if (initial.error) return
    let live = true
    const choice = resolution.current
    resolution.current = undefined
    void savePublishDraft({ base: base.current, draft, touched: [...touched.current] }, () => live, choice, initial.key).then(result => {
      if (!live || !result) return
      let storageError = ''
      if (initial.lastManualKey && 'saved' in result) {
        try { sessionStorage.setItem(initial.lastManualKey, initial.key) }
        catch { storageError = '浏览器无法记住本次稿件，请保留本页。' }
      }
      setError('error' in result ? result.error : storageError)
      setConflict('conflict' in result ? result.conflict : undefined)
      if ('saved' in result) {
        if (choice && !choice.keepMine) touched.current.clear()
        base.current = result.saved
        if (JSON.stringify(result.saved) !== JSON.stringify(draft)) setDraft(result.saved)
      }
    })
    return () => { live = false }
  }, [draft, revision, initial.error, initial.key, initial.lastManualKey])

  function update<K extends keyof PublishDraft>(key: K, fallback?: PublishDraft[K]) {
    return (value: PublishDraft[K] | ((previous: NonNullable<PublishDraft[K]>) => PublishDraft[K])) => {
      if (key !== 'douyinTarget' || typeof value !== 'function') touched.current.add(key)
      setDraft(previous => ({ ...previous, [key]: typeof value === 'function'
        ? value((previous[key] === undefined ? fallback : previous[key]) as NonNullable<PublishDraft[K]>) : value }))
    }
  }
  function resolve(keepMine: boolean) {
    if (!conflict) return
    resolution.current = { against: conflict, keepMine }
    refresh()
  }
  function canDefaultManualTarget() {
    return mode !== 'automatic' && !seed && !error && !conflict && !touched.current.size &&
      initial.draft === draft && unusedPublishDraft(initial.key, draft)
  }
  return { draft, update, error, conflict, resolve, canDefaultManualTarget, current: () => !error && !conflict && publishDraftIsCurrent(draft, initial.key) }
}
