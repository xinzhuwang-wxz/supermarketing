/** This preset serves only fixed marketing writing requests. */
export const name = 'marketing-work-copy-guard';
export const inject = ['tools'];
export function apply(ctx) {
  ctx.tools.restrict({allow: []});
  ctx.tools.guard(() => '固定正文节点不允许执行工具或对外操作');
  // One fresh session represents one admitted generation. Preserve the failed
  // attempt and its cause without delegating to retry or compaction recovery.
  ctx.on('agent/request-error', async () => undefined, {prepend: true});
  // A provider can return an unsolicited tool call even with no tools offered.
  // The first request header survives reloads and precedes provider dispatch.
  ctx.on('agent/pre-step', async ({agent}, next) => {
    if (agent.session.requestHeader() !== undefined) return {kind: 'reject'};
    return next();
  }, {prepend: true});
}
