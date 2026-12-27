/** Persist an installation before POST and resume by reading that exact job. */
import { ApiError, fetchEnvJob, startEnvInstall } from './api'
import type { EnvJob } from './api'

export type InstallTicket = { id: string; jobId: string; remaining: string[] }
const key = 'sm:environment-install'
const storageIssue = '无法保存或读取安装任务，请检查本页存储，已暂停安装。'

export function savedInstall(): InstallTicket | undefined {
  try {
    const raw = sessionStorage.getItem(key)
    if (raw === null) return
    const saved = JSON.parse(raw)
    if (typeof saved?.id !== 'string' || !saved.id || !/^(?:[0-9a-f]{16}|[0-9a-f]{32})$/.test(saved.jobId)
      || !Array.isArray(saved.remaining) || saved.remaining.some((v: unknown) => typeof v !== 'string')) throw Error()
    return saved
  } catch { throw Error(storageIssue) }
}

function storeInstall(ticket: InstallTicket) {
  const raw = JSON.stringify(ticket)
  try {
    sessionStorage.setItem(key, raw)
    if (sessionStorage.getItem(key) !== raw) throw Error()
  } catch { throw Error(storageIssue) }
}

function clearInstall(ticket: InstallTicket) {
  if (savedInstall()?.jobId === ticket.jobId) sessionStorage.removeItem(key)
}

type Observer = {
  active: () => boolean
  update: (id: string, state: 'running' | 'ok' | 'fail', line: string, detail?: string | null) => void
}

async function watch(ticket: InstallTicket, observer: Observer) {
  let failures = 0
  while (observer.active()) {
    let job: EnvJob
    try {
      job = await fetchEnvJob(ticket.jobId)
      if (job.id !== ticket.id || job.jobId !== ticket.jobId || !Array.isArray(job.lines)) return false
      failures = 0
    } catch {
      if (++failures >= 3) return false
      await new Promise(resolve => setTimeout(resolve, 1500))
      continue
    }
    if (!observer.active()) return false
    if (job.state !== 'running' && job.state !== 'ok' && job.state !== 'fail') return false
    if (job.state !== 'running' && (!Number.isFinite(job.ended) || (job.result && job.result.id !== ticket.id))) return false
    observer.update(ticket.id, job.state, (job.lines.at(-1) || '').trim().slice(0, 140), job.result?.detail)
    if (job.state !== 'running') return true
    await new Promise(resolve => setTimeout(resolve, 1500))
  }
  return false
}

/** A resume attempt is GET-only. Advancing a paused batch is a separate action. */
export async function resumeInstall(ticket: InstallTicket, observer: Observer) {
  if (savedInstall()?.jobId !== ticket.jobId || !await watch(ticket, observer)) return false
  clearInstall(ticket)
  return true
}

export async function installBatch(ids: string[], observer: Observer): Promise<InstallTicket | undefined> {
  const pending = savedInstall()
  if (pending) return pending
  for (let index = 0; index < ids.length && observer.active(); index++) {
    const id = ids[index]
    const ticket = { id, jobId: crypto.randomUUID().replaceAll('-', ''), remaining: ids.slice(index + 1) }
    storeInstall(ticket)
    observer.update(id, 'running', '启动中…')
    try {
      const started = await startEnvInstall(id, ticket.jobId)
      if (started.id !== id || !/^(?:[0-9a-f]{16}|[0-9a-f]{32})$/.test(started.jobId)) return ticket
      if (started.jobId !== ticket.jobId) {
        ticket.jobId = started.jobId
        storeInstall(ticket)
      }
    } catch (error) {
      if (error instanceof ApiError && [400, 403, 409, 422].includes(error.status)) {
        clearInstall(ticket)
        observer.update(id, 'fail', '', error.message)
        throw error
      }
      return ticket
    }
    if (!await resumeInstall(ticket, observer)) return ticket
  }
}
