/** Optional per-turn tool admission and elapsed-time budget for marketing sessions. */
import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import type { Agent, PreStepDecision } from '@deepseek-ai/dsh-agent'
import type { SessionId } from '@deepseek-ai/dsh-session'
import type { PreToolDecision, ToolExecution } from '@deepseek-ai/dsh-tools'
import { deadline, type Deadline } from '@deepseek-ai/dsh-timeout'
import { ToolBudget } from '../agents/tool-budget/budget.mjs'

export const name = 'marketing-tool-budget'
export const inject = ['agents', 'tools']

/** Omit both fields to leave execution unrestricted; configuring one requires both. */
export interface Config {
  maxCalls?: number
  timeoutMs?: number
}

export const Config: z<Config> = z.object({
  maxCalls: z.number(),
  timeoutMs: z.number(),
})

/** Aggregate counts contain no tool arguments, output, prompts, or credentials. */
export interface ToolBudgetSummary {
  sessionId: SessionId
  turn: number
  phase: 'started' | 'stopping' | 'finished'
  admitted: number
  rejected: number
  pending: number
  succeeded: number
  failed: number
  stopReason: string | null
}

declare module '@deepseek-ai/cordis' {
  interface Events {
    /**
     * A marketing turn's budget changed lifecycle phase. Consumers own display or storage.
     * @mode emit
     * @param summary - session identity and aggregate counts without user content.
     */
    'marketing/tool-budget'(summary: Readonly<ToolBudgetSummary>): void
  }
}

interface BudgetLedger {
  admit(callId: string): { allowed: boolean; reason?: string | undefined }
  expire(): string | null
  remainingMs(): number
  settle(callId: string, failed?: boolean): boolean
  finish(): void
  snapshot(): Pick<ToolBudgetSummary, 'admitted' | 'rejected' | 'pending' | 'succeeded' | 'failed' | 'stopReason'>
}

interface Run {
  agent: Agent
  turn: number
  budget: BudgetLedger
  timer: Deadline
  onDeadline: () => void
  stopping: boolean
  finished: boolean
  stopReason: string | null
}

/**
 * Mount the budget through DSH turn events and tool admission, preserving queued turns.
 * @param ctx - owning plugin context with the native agent and tool services.
 * @param config - an optional complete pair of limits; empty configuration has no effects.
 */
export function apply(ctx: Context, config: Config = {}): void {
  if (config.maxCalls === undefined && config.timeoutMs === undefined) return
  if (config.maxCalls === undefined || config.timeoutMs === undefined) {
    throw new Error('marketing-tool-budget requires both maxCalls and timeoutMs')
  }
  const limits = { maxCalls: config.maxCalls, timeoutMs: config.timeoutMs }
  new ToolBudget(limits)
  const runs = new Map<Agent, Run>()
  let closing = false

  function publish(run: Run, phase: ToolBudgetSummary['phase']): void {
    const summary: ToolBudgetSummary = Object.freeze({
      ...run.budget.snapshot(), sessionId: run.agent.id, turn: run.turn, phase,
      stopReason: run.stopReason ?? run.budget.snapshot().stopReason,
    })
    ctx.logger.info(JSON.stringify({ event: 'marketing_tool_budget', ...summary }))
    try {
      ctx.emit('marketing/tool-budget', summary)
    } catch (error) {
      ctx.logger.warn('marketing-tool-budget observer failed: %o', error)
    }
  }

  function stop(run: Run, reason: string): void {
    if (run.finished || run.stopping) return
    run.stopping = true
    run.stopReason = reason
    publish(run, 'stopping')
    // cancel() requests native teardown; turn/end or disposal waits for quiescence.
    run.agent.cancel({ kind: 'hook', reason: `SuperMarketing tool budget: ${reason}` }, { keepInbox: true })
  }

  function finish(run: Run): void {
    if (run.finished) return
    run.finished = true
    run.timer.signal.removeEventListener('abort', run.onDeadline)
    run.timer[Symbol.dispose]()
    run.budget.finish()
    publish(run, 'finished')
    if (runs.get(run.agent) === run) runs.delete(run.agent)
  }

  function begin(agent: Agent, turn: number): void {
    if (closing || runs.has(agent)) return
    const budget: BudgetLedger = new ToolBudget(limits)
    const timer = deadline(undefined, budget.remainingMs(), 'MARKETING_TURN_TIMEOUT')
    const run: Run = {
      agent, turn, budget, timer, stopping: false, finished: false, stopReason: null,
      onDeadline: () => stop(run, budget.expire() ?? 'time_budget_exhausted'),
    }
    runs.set(agent, run)
    timer.signal.addEventListener('abort', run.onDeadline, { once: true })
    publish(run, 'started')
  }

  function admit(exec: ToolExecution): Run | undefined {
    if (!exec.agent) return undefined
    const run = runs.get(exec.agent)
    if (run === undefined || run.finished || closing) return undefined
    const decision = run.budget.admit(exec.callId)
    if (decision.reason !== undefined) stop(run, decision.reason)
    return run
  }

  // A composite effect keeps the admission listeners mounted until active work settles.
  ctx.effect(function* () {
    yield ctx.on('session/event', (session, event) => {
      if (event.type === 'turn/start') {
        const agent = ctx.agents.get(session.id)
        if (agent !== undefined) begin(agent, event.data.turn)
      } else if (event.type === 'turn/end') {
        const agent = ctx.agents.get(session.id)
        const run = agent === undefined ? undefined : runs.get(agent)
        if (run !== undefined && run.turn === event.data.turn) finish(run)
      }
    })
    yield ctx.on('agent/pre-step', ({ agent, turn }, next): Promise<PreStepDecision> => {
      const run = runs.get(agent)
      if (closing || run === undefined || run.turn !== turn) {
        agent.cancel({ kind: 'hook', reason: 'SuperMarketing tool budget: run_not_admitted' }, { keepInbox: true })
        return Promise.resolve({ kind: 'reject' })
      }
      const reason = run.budget.expire()
      if (reason !== null) stop(run, reason)
      return run.stopping ? Promise.resolve({ kind: 'reject' }) : next()
    }, { prepend: true })
    yield ctx.on('tools/pre-execute', (exec, next): Promise<PreToolDecision> => {
      if (!exec.agent) return next()
      const run = admit(exec)
      if (run === undefined || run.stopping) {
        return Promise.resolve({ kind: 'deny', reason: `SuperMarketing tool budget: ${run?.stopReason ?? 'run_not_admitted'}` })
      }
      return next()
    }, { prepend: true })
    yield ctx.on('tools/result', (exec, result) => {
      const run = exec.agent === undefined ? undefined : runs.get(exec.agent)
      if (run !== undefined) run.budget.settle(exec.callId, result.isError)
    })
    yield ctx.on('agent/disposed', ({ agent }) => {
      const run = runs.get(agent)
      if (run !== undefined) finish(run)
    })
    // Publish the validated pair only after all admission listeners exist.
    // Cordis withdraws the service whenever this fiber stops being active.
    yield ctx.provide('marketingToolBudget', Object.freeze(limits))
    yield async () => {
      closing = true
      const pending = [...runs.values()]
      for (const run of pending) stop(run, 'plugin_disposed')
      await Promise.all(pending.map(async (run) => {
        await run.agent.whenIdle()
        finish(run)
      }))
    }
  })

  // Enabling/reloading a budget cannot grant a fresh allowance to an already running turn.
  for (const agent of ctx.agents.list()) {
    if (agent.status === 'running') {
      agent.cancel({ kind: 'hook', reason: 'SuperMarketing tool budget: enabled_during_turn' }, { keepInbox: true })
    }
  }
}
