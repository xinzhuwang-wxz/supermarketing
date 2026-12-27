import type { Dispatch, SetStateAction } from 'react'

export type MaterialOwner = { accountId: string; displayName: string; platform: string; bindingGeneration: number }
export type UploadDraft = {
  fields: Record<string, string>
  readers: string[]
  file?: File
}
export type MaterialDrafts = Record<string, UploadDraft>
export type UploadScope = {
  ready: boolean
  owner?: MaterialOwner
  accounts: MaterialOwner[]
  drafts: MaterialDrafts
  setDrafts: Dispatch<SetStateAction<MaterialDrafts>>
}
export type Capture = { shotId: string; sku: string; variant: string; readers: string[] }

export function uploadKey(owner?: MaterialOwner, shotId?: string) {
  return JSON.stringify([owner?.accountId, owner?.bindingGeneration, shotId])
}

export function uploadData(draft: UploadDraft, owner?: MaterialOwner, capture?: Capture) {
  if (!draft.file) throw new Error('请选择素材文件')
  const data = new FormData()
  for (const [name, value] of Object.entries(draft.fields)) data.set(name, value)
  if (capture) {
    data.set('sku', capture.sku)
    data.set('variant', capture.variant)
    data.set('use', 'production')
    data.set('batch', 'capture-' + capture.shotId)
  }
  if (data.get('visibility') === 'accounts') {
    if (!owner) throw new Error('请先选择素材所属账号')
    data.set('readers', JSON.stringify([...new Set(capture?.readers ?? draft.readers)]))
  }
  // A derived asset inherits a restricted parent's scope even under "workspace".
  if (owner && (data.get('visibility') === 'accounts' || data.get('parent'))) {
    data.set('ownerAccountId', owner.accountId)
    data.set('bindingGeneration', String(owner.bindingGeneration))
  }
  data.set('file', draft.file)
  return data
}
