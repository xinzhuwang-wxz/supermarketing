/** The gateway and the Web parent share an ephemeral key, never a model-authored account field. */
import { createHmac } from 'node:crypto'

export const name = 'marketing-media-identity'
export const inject = ['shellEnv']

export function apply(ctx) {
  const secret = process.env.DSH_MARKETING_MEDIA_KEY
  delete process.env.DSH_MARKETING_MEDIA_KEY
  ctx.shellEnv.register({
    name,
    variables: { DSH_MARKETING_MEDIA_TICKET: { description: 'Opaque media task scope for this prompt. Keep private.' } },
    resolve({ agent }) {
      const session = agent?.session
      if (!secret || !session) return {}
      for (let index = session.surface.nodes.length - 1; index >= 0; index--) {
        const event = session.eventAt(session.surface.nodes[index])
        if (event?.type !== 'user/message' || event.data.source.kind !== 'user') continue
        const rpc = event.data.source.rpcId
        if (!rpc) return {}
        const input = JSON.stringify([session.header.id, rpc])
        return { DSH_MARKETING_MEDIA_TICKET: createHmac('sha256', secret).update(input).digest('hex') }
      }
      return {}
    },
  })
}
