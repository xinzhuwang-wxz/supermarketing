/** The native plugin inventory reports this entry active only for matching live limits. */
export const name = 'marketing-budget-status'
export const inject = ['marketingBudgetGate', 'marketingToolBudget']

export function apply(ctx) {
  const expected = JSON.parse(process.env.SUPERMARKETING_DSH_REQUESTED_TOOL_BUDGET)
  const actual = ctx.get('marketingToolBudget')
  if (!actual || expected.maxCalls !== actual.maxCalls || expected.timeoutMs !== actual.timeoutMs) {
    throw new Error('SuperMarketing tool budget: limits_mismatch')
  }
  ctx.provide('marketingBudgetVerified', actual)
}
