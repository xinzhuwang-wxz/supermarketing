/** Absolute operation timestamps use the operator's clock, independently of the browser language.
 * Unix values passed here are milliseconds. Calendar days and scheduled wall times stay in their own zones.
 */
const clock = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})

export function localMoment(value: string | number | Date | null | undefined) {
  if (value == null || value === '') return '时间待核对'
  const at = value instanceof Date ? value : new Date(value)
  return Number.isFinite(at.getTime()) ? clock.format(at) : '时间待核对'
}
