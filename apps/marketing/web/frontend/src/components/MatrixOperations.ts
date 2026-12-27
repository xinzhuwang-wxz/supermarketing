export type WorkChoice = {
  id: string
  title: string
  campaign: string
  account: string | null
  state: string | null
  signal: string | null
}

export const workStates: Record<string, string> = {
  ready: '可执行', needs_reevaluation: '待重新分配', waiting: '等待补料', deferred: '延期',
  adopted: '已采用', expired: '已逾期', received: '已收到', late: '迟到待核',
}

export function workLabel(work: WorkChoice) {
  return [work.title, workStates[work.state ?? ''], work.id.slice(0, 8)].filter(Boolean).join(' · ')
}

export type CaptureTrace = {
  shot: { shotId: string; action: string; campaignId: string }
  receipts: { assetId?: string; usable: boolean; semanticPass: boolean }[]
}

export function recheckAssets(original: string[], captures: CaptureTrace[], available: Set<string>) {
  const selected = new Set(original.filter(id => available.has(id)))
  for (const { shot, receipts } of captures) {
    const accepted = receipts.find(receipt => receipt.semanticPass)
    if (!accepted) throw new Error(shot.action + '尚未通过验收，请先在拍摄单核对回传')
    if (!accepted.usable || !accepted.assetId || !available.has(accepted.assetId)) {
      throw new Error(shot.action + '的验收片段暂不可用，请切换到工作账号并核对授权')
    }
    selected.add(accepted.assetId)
  }
  return [...selected]
}
