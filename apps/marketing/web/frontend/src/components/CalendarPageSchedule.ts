import type { ScheduleItem } from '../lib/api'

/** Only local plans use the generic schedule endpoint. */
export function moveRestriction(item: ScheduleItem): string {
  if (item.status === 'published' || item.source === 'manual-receipt') return '已发作品保留实际发布日期，不能拖动改期'
  if (item.sourceBlock) return '来源待复核，请核对后再调整排期'
  if (item.manuscriptId || item.manuscriptVariantId) return '请到稿件工作室调整排期'
  if (item.operation_id || !['manual', 'manual-draft'].includes(item.source || '')) return '系统记录需回到来源调整排期'
  return ''
}

/** Move by calendar days, including across daylight saving and month boundaries. */
export function moveSchedule(item: ScheduleItem, date: string, hour?: number): ScheduleItem {
  const next = { ...item, date }
  if (item.kind === 'event' && item.end_date) {
    const days = Date.parse(item.end_date) - Date.parse(item.date)
    if (Number.isFinite(days)) next.end_date = new Date(Date.parse(date) + days).toISOString().slice(0, 10)
  } else if (hour !== undefined && item.kind !== 'event') {
    next.time = hour < 0 ? '' : String(hour).padStart(2, '0') + ':' + (item.time?.slice(3, 5) || '00')
  }
  return next
}
