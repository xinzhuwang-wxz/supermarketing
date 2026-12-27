import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import type { Variant } from '../lib/manuscripts'

const labels = {
  saved: '已存公众号草稿箱，发表情况待核实',
  sent: '渠道已发送，发表情况待核实',
  accepted: '渠道已受理，发表情况待核实',
  published: '平台有发表记录，以下为存稿内容',
  deleted: '平台作品已删除',
  unknown: '渠道结果待核实',
}
type RecordRow = {
  revision: number
  delivery?: keyof typeof labels
}

// The editor is keyed by owner, source, variant and revision. Only use the
// scoped local observation for this exact version, never a prior draft's receipt.
export function useArticleReceipt(source: string, version?: Variant) {
  const id = version?.id
  const revision = version?.revision
  const [row, setRow] = useState<RecordRow | null>()
  useEffect(() => {
    if (!id || !revision) return
    const controller = new AbortController()
    const url = '/api/manuscripts/' + encodeURIComponent(source) + '/variants/' + encodeURIComponent(id)
    request<RecordRow[]>(url + '/edits/versions?revision=' + revision, { signal: controller.signal, cache: 'no-store' })
      .then(rows => {
        if (!controller.signal.aborted) setRow(rows.find(item => item.revision === revision) ?? null)
      })
      .catch(() => { if (!controller.signal.aborted) setRow(null) })
    return () => controller.abort()
  }, [id, revision, source])
  return {
    label: row === null ? '交付记录暂不可用，请刷新后核对' : row?.delivery ? labels[row.delivery] : '',
    published: row?.delivery === 'published' || row?.delivery === 'deleted',
    verified: !!row && row.delivery !== 'unknown' && row.delivery !== 'accepted',
  }
}
