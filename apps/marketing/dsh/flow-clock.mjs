/** Session-scoped sink for native Schedule inbox records. The workflow owns execution. */
export const name = 'marketing-flow-clock';
export const inject = ['tools'];

export function apply(ctx) {
  ctx.tools.restrict({allow: []});
  ctx.tools.guard(() => '调度收件箱不执行工具');
  // The driver claims the durable inbox before this hook. Empty first-step
  // admission closes the turn before step/start and before provider resolution.
  ctx.on('agent/pre-step', async () => ({kind: 'enter', messages: []}), {prepend: true});
}
