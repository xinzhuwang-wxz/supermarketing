/** Managed Web profiles keep dispatch closed while a requested budget is unavailable. */
export const name = 'marketing-budget-gate'
export const inject = ['agents', 'tools']

export function apply(ctx) {
  const reason = 'SuperMarketing tool budget: enforcement_unavailable'
  const admitted = () => {
    const live = ctx.get('marketingToolBudget')
    return live !== undefined && ctx.get('marketingBudgetVerified') === live
  }
  ctx.tools.guard(() => admitted() ? undefined : reason)
  ctx.on('agent/pre-step', ({ agent }, next) => {
    if (admitted()) return next()
    agent.cancel({ kind: 'hook', reason }, { keepInbox: true })
    return Promise.resolve({ kind: 'reject' })
  }, { prepend: true })
  // The managed agent loop requires this service. A broken gate cannot start an unrestricted loop.
  ctx.provide('marketingBudgetGate', true)
}
