export type Delivery={ work:string;status:string;reason:string;currentState?:string;woken?:boolean }
export type Handoff={
  semanticPass:boolean
  usable:boolean
  handoffPending?:boolean
  simulation?:boolean
  reason?:string
  deliveries:Delivery[]
}
export type Trace={ shot:{ shotId:string;action:string;campaignId:string };receipts:Handoff[] }

export function handoffState(receipt:Handoff,work?:string) {
  const delivery=receipt.deliveries.find(d=>d.work===work)
  if(!receipt.semanticPass)return '未通过验收'
  if(!receipt.usable)return '素材权限待核对'
  if(receipt.handoffPending&&!delivery)return '交接待恢复'
  if(!delivery)return '尚未确认递送'
  if(delivery.status==='waiting')return '已记录，仍缺镜头'
  if(delivery.status==='rights_denied')return '权限或来源待核对'
  if(delivery.status==='expired')return '已过截止，未唤醒'
  if(delivery.woken||delivery.status==='needs_reevaluation')return '交接已确认'
  return '已记录，未唤醒'
}
