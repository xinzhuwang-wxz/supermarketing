export function localStamp(value: string | null) {
  if (!value) return '时间待核'
  const when = new Date(value)
  if (!Number.isFinite(when.valueOf())) return '时间待核'
  return when.toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

export function selectedVersion<T extends { id: string; decisions: { work: string | null }[] }>(
  rows: T[], chosen: string, targetWork?: string,
) {
  return rows.find(row => row.id === chosen) ??
    (targetWork ? rows.find(row => row.decisions.some(d => d.work === targetWork)) : undefined) ??
    rows[0]
}

export function orderAccounts<T extends { account: string; work?: string | null }>(rows: T[], active?: string | null) {
  const rank = (row: T) => row.account === active ? 0 : row.work ? 1 : 2
  return [...rows].sort((a, b) => rank(a) - rank(b))
}
