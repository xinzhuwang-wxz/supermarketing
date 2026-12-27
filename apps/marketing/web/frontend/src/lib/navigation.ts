/** Addressable destinations, including links from chat, calendar and the review queue. */
import { pageFromHash, type Page } from './pageNavigation'
import { parseCalendarManuscriptHash, parseCalendarScheduleHash, type CalendarManuscriptTarget, type CalendarTarget } from './calendarNavigation'

export type ManuscriptLink = {
  source: string
  variant?: string
  focus?: 'cover' | 'body-images' | 'review' | 'collaboration'
  revision?: number
}

type Destination = {
  page: Page
  content?: boolean
  accountMatrix?: boolean
  publishMode?: 'manual' | 'automated'
  article?: ManuscriptLink
  day?: string
  calendarManuscript?: CalendarManuscriptTarget
  schedule?: CalendarTarget
  output?: string
}

export function experimentTarget(hash:string) {
  const match = hash.match(/^#\/improvements\/([a-f0-9]{32})\/([1-9]\d{0,8})\/([a-f0-9]{32})$/)
  if (match) return {flowId:match[1],version:Number(match[2]),experimentId:match[3]}
}

export function publicationReceiptTarget(hash: string) {
  const match = hash.match(/^#\/publish\/receipt\/([a-z][a-z0-9-]{0,63})\/([0-9a-f]{32})(?:\?from=(?:(dashboard|tasks)(-detail)?|publish-(manual|automated)))?$/)
  if (match && match[0] === hash) return {
    platform:match[1], operationId:match[2],
    ...(match[5] ? {returnTo:'#/publish/' + match[5] + '?operation=' + match[2]} : match[3] ? {returnTo:'#/' + match[3] + (match[4] ? '/detail' : '')} : {}),
  }
}

/** Resolve a saved URL without writing browser history or activating a different object. */
export function destination(hash: string): Destination | undefined {
  if (!hash || hash === '#/' || hash === '#/dashboard/detail') return { page: 'dashboard' }
  if (experimentTarget(hash)) return { page: 'improvements' }
  if (hash === '#/tasks/detail' || hash.startsWith('#/tasks/detail?') || hash === '#/tasks/updates') return { page: 'tasks' }
  if (hash === '#/dashboard/content') return { page: 'dashboard', content: true }
  if (hash === '#/accounts/matrix') return { page: 'accounts', accountMatrix: true }
  if (hash === '#/profile?package=delivery' || hash === '#/profile?package=account') return { page: 'profile' }
  if (publicationReceiptTarget(hash)) return { page: 'publish' }
  const channel = /^#\/publish\/(manual|automated)\?operation=[0-9a-f]{32}$/.exec(hash)
  if (channel) return { page: 'publish', publishMode: channel[1] === 'manual' ? 'manual' : 'automated' }
  if (hash === '#/publish/manual') return { page: 'publish', publishMode: 'manual' }
  if (hash === '#/publish/automated') return { page: 'publish', publishMode: 'automated' }
  const page = pageFromHash(hash)
  if (page) return { page, output: page === 'outputs' ? '/' : undefined }
  if (/^#\/flows\/[a-zA-Z0-9_-]{1,128}(?:\/[a-zA-Z0-9_-]{1,128})?$/.test(hash)) return { page: 'flows' }
  const collaboration = hash.match(/^#\/manuscripts\/([a-f0-9]{32})\/([a-f0-9]{32})\?focus=collaboration&revision=([1-9]\d{0,8})$/)
  if (collaboration) return { page: 'publish', article: {
    source: collaboration[1], variant: collaboration[2], focus: 'collaboration', revision: Number(collaboration[3]),
  } }
  const section = hash.match(/^#\/manuscripts\/([a-f0-9]{32})\/([a-f0-9]{32})\?focus=(cover|body-images|review)$/)
  if (section) return { page: 'publish', article: {
    source: section[1], variant: section[2], focus: section[3] as ManuscriptLink['focus'],
  } }
  const article = hash.match(/^#\/manuscripts(?:\/([a-f0-9]{32})(?:\/([a-f0-9]{32}))?)?$/)
  if (article) return { page: 'publish', article: { source: article[1] ?? '', variant: article[2] } }
  const day = hash.match(/^#\/calendar\/day\/(\d{4}-\d{1,2}-\d{1,2})$/)
  if (day) return { page: 'calendar', day: day[1] }
  const schedule = parseCalendarScheduleHash(hash)
  if (schedule) return { page: 'calendar', schedule }
  const calendarManuscript = parseCalendarManuscriptHash(hash)
  if (calendarManuscript) return { page: 'calendar', calendarManuscript }
  const output = hash.match(/^#\/outputs\/(.+)$/)
  if (output) {
    let path = output[1]
    try { path = decodeURIComponent(path) } catch { /* Legacy links can contain literal percent signs. */ }
    return { page: 'outputs', output: path }
  }
}
