import { request } from './api'
import type { Knowledge } from '../components/AssetKnowledge'

export type Measurement = { id: string; summary: string; kind: string; segments: number[][] }
const base = '/api/sku-library/assets'
export function analyzeMedia(detail: Knowledge) {
  return request<Measurement>(base + '/' + detail.asset.id + '/inspect', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ commandId: crypto.randomUUID(), assetVersion: detail.asset.version,
      accessVersion: detail.accessVersion, accountId: detail.viewer, bindingGeneration: detail.generation }),
  })
}
