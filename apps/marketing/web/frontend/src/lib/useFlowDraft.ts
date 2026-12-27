import { useLayoutEffect, useMemo, useSyncExternalStore } from 'react'
import { removeDraft, storeDraft, type ArticleCopy, type DraftKey, type WorkspaceCopy } from './skillsFlowDrafts'

// The browser can deny storage or run out of quota on any individual write.
function draftStorage(key: DraftKey | undefined) {
  let memoryOnly = false
  const listeners = new Set<() => void>()
  return {
    subscribe: (listener: () => void) => {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    snapshot: () => memoryOnly,
    save(data: ArticleCopy | WorkspaceCopy | undefined) {
      if (!key) return
      if (!data) removeDraft(key)
      const next = !!data && !storeDraft(key, data)
      if (memoryOnly === next) return
      memoryOnly = next
      for (const listener of listeners) listener()
    },
  }
}

export function useFlowDraft(key: DraftKey | undefined, data: ArticleCopy | WorkspaceCopy | undefined) {
  const storage = useMemo(() => draftStorage(key), [key])
  useLayoutEffect(() => storage.save(data), [storage, data])
  return useSyncExternalStore(storage.subscribe, storage.snapshot)
}
