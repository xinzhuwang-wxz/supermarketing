import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, request } from './api'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from './pendingCommand'
import type { Catalog, Fields, Reply } from './skillsFlow'

type Command = { action:string; params:Fields; requestId:string; key:string }
export function useFlowService(initial:Catalog,onReply:(action:string,reply:Reply)=>void) {
  const [catalog,setCatalog] = useState(initial)
  const [error,setError] = useState('')
  const [pending,setPending] = useState<Command>()
  const [sending,setSending] = useState<Command>()
  const [cancelling,setCancelling] = useState(false)
  const serial = useRef(0)
  const leases = useRef(new Set<string>())
  const url = '/api/skills-flow?accountId='+encodeURIComponent(initial.accountId)

  const refresh = useCallback(async () => {
    const ticket = ++serial.current
    try {
      const next = await request<Catalog>(url)
      if (ticket === serial.current && next.accountId === initial.accountId) setCatalog(next)
    } catch (e) {
      if (ticket === serial.current) setError('读取最新状态失败。'+(e as Error).message)
    }
  },[url,initial.accountId])
  const polling = !!(sending && ['run','trial','confirm','retry','resume'].includes(sending.action))
    || catalog.runs.some(r => r.status === 'running')
  useEffect(() => {
    if (!polling) return
    const timer = window.setInterval(refresh,2000)
    return () => window.clearInterval(timer)
  },[polling,refresh])

  async function submit(action:string,params:Fields,recover?:Command) {
    const lane = action === 'cancel' ? 'cancel' : 'primary'
    if (leases.current.has(lane)) return
    leases.current.add(lane)
    setError('')
    let command:Command | undefined
    try {
      const key = recover?.key ?? await pendingCommandKey('sm-flow',[url,action,params])
      const requestId = recover?.requestId || readPendingCommand(key) || crypto.randomUUID()
      command = {action,params,key,requestId}
      if (lane === 'cancel') setCancelling(true)
      else setSending(command)
      storePendingCommand(key,requestId)
      const reply = await request<Reply>(url,{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action,requestId,...params})})
      storePendingCommand(key,null)
      if (recover) setPending(undefined)
      const {flow,run} = reply
      ++serial.current
      setCatalog(current => ({
        ...current, flows:flow ? [flow,...current.flows.filter(f => f.id !== flow.id)] : current.flows,
        runs:run ? [run,...current.runs.filter(r => r.id !== run.id)] : current.runs,
      }))
      onReply(action,reply)
      if (action !== 'validate') void refresh()
    } catch (e) {
      if (command && (!(e instanceof ApiError) || e.status >= 500 || e.status === 408)) {
        setPending(command)
        setError('操作结果待核对。请用原请求查回，避免重复创建。')
        void refresh()
      } else {
        if (command) storePendingCommand(command.key,null)
        if (recover) setPending(undefined)
        setError((e as Error).message)
        void refresh()
      }
    } finally {
      leases.current.delete(lane)
      if (lane === 'cancel') setCancelling(false)
      else setSending(undefined)
    }
  }
  return {catalog,refresh,submit,sending,cancelling,error,setError,pending,
    recover:() => { if (pending) void submit(pending.action,pending.params,pending) }}
}
