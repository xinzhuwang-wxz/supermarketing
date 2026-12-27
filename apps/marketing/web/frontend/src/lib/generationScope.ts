import type { GenerationContract } from './generationContract'

// The preview stays local. The server resolves the submitted instruction again before dispatch.
const limit = String.raw`(?:不超过|最多|上限(?:为|是)?|至多|≤|<=|限于)\s*([0-9]{1,7})\s*字?`
const article = new RegExp(
  String.raw`(?:整稿|完整(?:的)?(?:稿件?|文章|正文)|全文|净?正文|全篇|整篇(?:文章)?|文章)\s*[，,:：]?\s*(?:字数|篇幅)?\s*(?:要求|控制在|限制在)?\s*` + limit
  + String.raw`|(?:写|交付|生成|起草|撰写)(?:一篇|一份)?\s*` + limit + String.raw`\s*的?(?:完整的?)?(?:公众号)?(?:文章|整稿|稿件|正文)`, 'g',
)
const summary = new RegExp(
  String.raw`^(?:请执行\s*)?(?:/[a-zA-Z0-9_-]+[，,:：。\s]*)?(?:请|本次|这次|本轮|帮我)*`
  + String.raw`(?:(?:只|仅)(?:需|需要)?(?:交付|写|生成|提供|输出|做)?|单独(?:写|生成|交付|提供)?|独立)`
  + String.raw`(?:一份|一段|一个)?(?:分享)?摘要(?:委托)?(?:[，,:：\s]*` + limit + String.raw`)?[。！!\s]*$`,
)

export function writingScope(text: string, contract?: GenerationContract) {
  const instruction = text.trim().split(/\n[ \t]*(?:原文|材料|素材)[：:]/, 1)[0]
  const match = instruction.match(summary)
  if (match) return { summary: true, message: '本次只交独立摘要' + (match[1] ? '，至多 ' + match[1] + ' 字' : '') + '。整稿另行委托，摘要仍需审校。' }
  const limits = Array.from(instruction.matchAll(article), m => Number(m[1] || m[2]))
  if (!limits.length) return
  const max = Math.min(...limits)
  const minimum = contract?.requirements?.find(r => r.kind === 'length' && r.mode !== 'reference'
    && r.metric === 'visible' && (r.min ?? 0) > max)
  const message = '当次整稿要求至多 ' + max + ' 字'
  if (!minimum) return { message }
  const range = minimum.max == null ? '至少 ' + minimum.min : minimum.min + '–' + minimum.max
  return { blocked: true, message: minimum.source + ' 要求净正文 ' + range + ' 字，' + message + '。请调整篇幅，或另行委托“只写摘要”。' }
}
