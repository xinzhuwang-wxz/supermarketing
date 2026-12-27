export const directorySize = 25

export function DirectoryPaging({ offset, total, onPage, disabled }: {
  offset: number
  total: number
  onPage: (next: number) => void
  disabled?: boolean
}) {
  if (!total || total <= directorySize && !offset) return null
  return <nav className="ac-paging" aria-label="经营账号分页">
    <button type="button" className="sm-btn sm-btn--ghost" disabled={disabled || !offset}
      onClick={() => onPage(Math.max(0, offset - directorySize))}>上一页</button>
    <span role="status">{offset + 1}–{Math.min(total, offset + directorySize)} / {total}</span>
    <button type="button" className="sm-btn sm-btn--ghost" disabled={disabled || offset + directorySize >= total}
      onClick={() => onPage(offset + directorySize)}>下一页</button>
  </nav>
}
