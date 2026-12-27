import { createContext, useContext } from 'react'

/** Stable owner of this page instance. Keep local drafts separate from each account binding. */
export const WorkspaceScope = createContext('local')

export function useWorkspaceScope(): string {
  return useContext(WorkspaceScope)
}
