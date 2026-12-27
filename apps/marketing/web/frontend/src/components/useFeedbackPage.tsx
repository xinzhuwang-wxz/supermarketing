import { useState } from 'react'

const pageSize = 15
export function useFeedbackPage<T>(items: T[]) {
  const [position, setPosition] = useState(0)
  const last = Math.max(0,Math.ceil(items.length / pageSize) - 1)
  const page = Math.min(position,last)
  const pager = last>0 && <div className="fw-row fw-pages">
    <span>第 {page+1} / {last+1} 页 · 共 {items.length} 条</span>
    <div className="sm-actions">
      <button className="sm-btn" type="button" disabled={page===0} onClick={()=>setPosition(page-1)}>上一页</button>
      <button className="sm-btn" type="button" disabled={page===last} onClick={()=>setPosition(page+1)}>下一页</button>
    </div>
  </div>
  return { rows:items.slice(page*pageSize,(page+1)*pageSize), pager, resetPage:()=>setPosition(0), page }
}
