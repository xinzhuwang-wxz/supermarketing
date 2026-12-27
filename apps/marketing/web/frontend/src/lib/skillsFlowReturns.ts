import type { Fields } from './skillsFlow'

export function candidate(story: Fields, draft: Fields) {
  const fields = ['topic', 'subject', 'action', 'object', 'occurred', 'region', 'edition', 'genre', 'sources', 'images',
    'chart', 'follow', 'changed_conclusion']
  const next: Fields = Object.fromEntries(fields.filter(k => k in story).map(k => [k, story[k]]))
  if (Array.isArray(draft.paragraphs) && draft.paragraphs.length) next.manualDraft = draft
  return { stories: [next] }
}

export function publicSource(value: unknown) {
  if (typeof value !== 'string' || !/^https?:\/\/[^\s\\]+$/i.test(value)) return
  try {
    const url = new URL(value)
    if (url.username || url.password || !url.hostname.includes('.') ||
      [...url.searchParams.keys()].some(key => /^(access_token|key|token|secret|signature|password|auth|cookie)$/i.test(key))) return
    return { href: value, label: url.hostname.replace(/^www\./i, '') }
  } catch { return }
}

export function returnReason(review: Fields) {
  const reason = typeof review.reason === 'string' ? review.reason.trim() : ''
  if (/(正文图|配图|图位|images?|imagePlan)/i.test(reason) && /(许可|授权)/.test(reason)) {
    return '独审要求核对正文图和使用许可，请对照下方原始记录。'
  }
  if (!reason || /\b(images?|imagePlan|license|chart)\b/i.test(reason)) return '请展开独审原文，核对需补充的材料。'
  return reason.length > 90 ? reason.slice(0, 88) + '…' : reason
}

export function previewFailure(status: number, detail: string) {
  if (status === 403 || /授权|撤销|权限/.test(detail)) return '原账号或归档授权未通过。请核对账号和画布中的长稿采编授权。'
  if (status === 404) return '原运行记录不可用，请重新选择所属账号和运行。'
  if (/图位|图注/.test(detail)) return '图位、图注或许可已变化，请对照本版原始材料。'
  if (/原图|图片|张图|图像/.test(detail)) return '未找到与审稿记录一致的原图，请核对素材版本。'
  if (status === 409) return '原回执与当前版本不一致，请刷新运行记录后核对。'
  return '暂时无法读取原图，请检查连接后重试。'
}
