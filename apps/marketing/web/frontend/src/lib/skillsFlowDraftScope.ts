import { createContext } from 'react'
import type { DraftOwner } from './skillsFlowDrafts'

export const FlowDraftScope = createContext<DraftOwner | null>(null)
