import { taskAction, taskKey, type Task } from './operationsInbox'

type Scope = { accountId: string; bindingGeneration: number | null }
export type ObjectRef = Scope & { location?: string } & Pick<Task, 'kind' | 'id' | 'reference' | 'revision' | 'operationId' | 'requestId' | 'status' | 'at'>
export type ChatObject = { ref: ObjectRef; title: string; target: string; inbox: string }

const topic = 'sm:discuss-object'
const supported = new Set(['manuscript', 'flow', 'schedule', 'allocation', 'run', 'version',
  'capture', 'creative', 'delivery', 'feedback', 'signal', 'art', 'decision'])

export function canDiscussTask(task: Task) {
  if (task.discussable !== undefined) return task.discussable && !!task.id
  return supported.has(task.kind) && !!task.id && !(task.kind === 'schedule' && task.generation == null)
}

/** The browser holds the display label and return route. Only stable keys go to the server. */
export function discussionTarget(scope: Scope, task: Task) {
  if (!canDiscussTask(task)) return
  const { accountId, bindingGeneration } = scope
  const { kind, id, reference, revision, operationId, requestId, status, at } = task
  const inbox = '#/tasks/detail?item=' + encodeURIComponent(taskKey(task)) +
    '&account=' + encodeURIComponent(accountId) + '&generation=' + (bindingGeneration ?? '')
  const detail: ChatObject = {
    ref: { accountId, bindingGeneration, kind, id, reference, revision, operationId, requestId, status, at },
    title: task.title, target: taskAction(task), inbox,
  }
  return detail
}

export function openDiscussion(object: ChatObject, location?: string) {
  const ref = { ...object.ref }
  if (location) ref.location = location
  else delete ref.location
  window.dispatchEvent(new CustomEvent(topic, { detail: { ...object, ref } }))
}

export function discussTask(scope: Scope, task: Task) {
  const object = discussionTarget(scope, task)
  if (object) openDiscussion(object)
}

export function locationLabel(location: string) {
  const [kind, number, , x, y, width, height] = location.split(':')
  if (kind === 'p') return '正文第 ' + number + ' 段'
  if (kind === 'v') return '视频 ' + number + ' · ' + Number(x) / 1000 + '–' + Number(y) / 1000 + ' 秒'
  return '图片 ' + number + (width === '100' && height === '100' ? ' · 全图'
    : ' · 左 ' + x + '% 上 ' + y + '% · ' + width + '% × ' + height + '%')
}

export function onDiscussTask(open: (object: ChatObject) => void) {
  const listener = (event: Event) => open((event as CustomEvent<ChatObject>).detail)
  window.addEventListener(topic, listener)
  return () => window.removeEventListener(topic, listener)
}

export type Discussion = { sessionId: string; turnId: string; objectRef: ObjectRef }
const revisit = 'sm:revisit-discussion'
let requested: Discussion | undefined

export function revisitDiscussion(source: Discussion) {
  const event = new CustomEvent(revisit, { detail: source, cancelable: true })
  window.dispatchEvent(event)
  return event.defaultPrevented
}

export function onRevisitDiscussion(open: (source: Discussion) => boolean) {
  const listener = (event: Event) => {
    const source = (event as CustomEvent<Discussion>).detail
    if (!open(source)) return
    requested = source
    event.preventDefault()
  }
  window.addEventListener(revisit, listener)
  return () => window.removeEventListener(revisit, listener)
}

export function takeDiscussion(sessionId: string) {
  const source = requested
  requested = undefined
  return source?.sessionId === sessionId ? source.turnId : undefined
}
