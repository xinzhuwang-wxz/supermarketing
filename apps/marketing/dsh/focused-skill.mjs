/** Narrow only the first catalog of an explicitly requested marketing skill. */
import { resolve } from 'node:path'
import { createUserMessage } from '@deepseek-ai/dsh-llm'

export const name = 'marketing-focused-skill'
export const inject = ['skills', 'workingDirectory']

// Match the app's execution gesture, never a slash embedded in a path or the
// many skill examples in the workspace and profile instructions.
function explicitSkill(message) {
  if (message.source.kind !== 'user' || message.content.length !== 1 || message.content[0].type !== 'text') return
  const parts = message.content[0].text.split('## 面向运营的回复\n')
  if (parts.length !== 2 || !parts[0].includes('## 运行时项目根与执行引擎')) return
  const prompt = parts[1].split('\n\n').slice(1).join('\n\n').split('〔内部提醒·')[0]
    .split('【已选画像资料结束】').at(-1)
  const names = new Set()
  for (const match of prompt.matchAll(/^请执行\s+\/([a-z0-9-]+)(?=[，,。\s]|$)/gm)) names.add(match[1])
  const explicitPath = /^[^\n]{0,24}使用[^\n]{0,16}读取[^\n]{0,12}skills\/builtin\/([a-z0-9-]+)\/SKILL\.md/gm
  for (const [line, skill] of prompt.matchAll(explicitPath)) {
    if (/(?:禁止|不要|无需|勿|不必|不应|避免|不)\s*(?:使用|执行|读取|调用)/.test(line)) return
    names.add(skill)
  }
  if (names.size !== 1) return
  const [target] = names
  for (const match of prompt.matchAll(/(?:^|[\s，、；])\/(?:skill-)?([a-z0-9-]+)(?=[,。\s，]|$)/gm)) {
    if (match[1] !== target.replace(/^skill-/, '')) return
  }
  if ([...prompt.matchAll(/\bskill-[a-z0-9-]+/g)].some(m => m[0] !== target)) return
  if ([...prompt.matchAll(/skills\/builtin\/([a-z0-9-]+)\/SKILL\.md/g)].some(m => m[1] !== target)) return
  return target
}

function compactCatalog(catalog, skill) {
  if (catalog.content.length !== 1 || catalog.content[0].type !== 'text') return
  const text = catalog.content[0].text
  const start = text.indexOf('<available_skills>\n')
  const end = text.indexOf('\n</available_skills>')
  if (start < 0 || end <= start) return
  const lines = text.slice(start, end).split('\n')
  if (lines.length !== catalog.source.entries.length + 1) return
  const entries = []
  for (const [index, entry] of catalog.source.entries.entries()) {
    const item = '- `' + entry.name + '`'
    if (!lines[index + 1].startsWith(item + ': ')) return
    // Preserve every callable name, and the original routing descriptions for
    // the selected skill and its references (including prefix-free aliases).
    if (entry.name === skill.name || skill.content.includes(entry.name.replace(/^skill-/, ''))) {
      entries.push(entry)
    } else {
      entries.push({ name: entry.name, description: '' })
      lines[index + 1] = item
    }
  }
  return createUserMessage({
    source: { ...catalog.source, entries },
    content: [{ type: 'text', text: text.slice(0, start) + lines.join('\n') + text.slice(end) }],
  })
}

function instructions(skill) {
  const directory = skill.resourceBase.path
  const body = [
    '<skill_content name="' + skill.name + '">',
    '<skill_resources>',
    'Base directory for this skill: ' + directory,
    '相对引用从上述技能目录解析。按需读取引用文件，保留原有权限、发布和交付限制。',
    ...(skill.content.includes('../../shared/') ? ['共享引用 ../../shared/ 对应 ' + resolve(directory, '../../shared')] : []),
    '</skill_resources>',
    '<skill_instructions>', skill.content, '</skill_instructions>',
    '</skill_content>',
  ].join('\n')
  return createUserMessage({
    source: { kind: 'skill-invocation', form: 'instructions', name: skill.name },
    content: [{ type: 'text', text: body }],
  })
}

function stillVisible(agent, ids) {
  const remaining = new Set(ids)
  for (const seq of agent.session.surface.nodes) {
    const event = agent.session.eventAt(seq)
    if (event?.type === 'user/message') remaining.delete(event.data.id)
    if (!remaining.size) return true
  }
  return false
}

export function apply(ctx) {
  const focused = new WeakMap()
  ctx.on('agent/pre-step', async ({ agent, messages, signal, turn }, next) => {
    const result = await next()
    if (result.kind !== 'enter') return result
    const catalogs = result.messages.filter(m => m.source.kind === 'skill-catalog')
    const catalog = catalogs[0]
    if (catalogs.length !== 1 || catalog.source.incomplete || !catalog.source.entries?.length) return result
    const previous = focused.get(agent)
    // The stock loader detects the compact digest and proposes a replacement.
    // Suppress only an identical proposal while both accepted records remain
    // visible in this turn. New input, changed discovery and compaction win.
    if (previous && previous.turn === turn && !messages.length && catalog.source.update &&
        previous.entries === JSON.stringify(catalog.source.entries) && stillVisible(agent, previous.ids)) {
      return { ...result, messages: result.messages.filter(message => message !== catalog) }
    }
    focused.delete(agent)
    if (catalog.source.update || messages.length !== 1) return result
    const target = explicitSkill(messages[0])
    const root = process.env.DSH_BUNDLED_SKILL_DIR
    if (!root || !target || !catalog.source.entries.some(entry => entry.name === target)) return result
    // A verified application snapshot already contains this exact SKILL.md and
    // its references. Do not load or append a newer copy during a retry.
    const text = messages[0].content[0].text
    if (text.split('## 面向运营的回复')[0].includes('本轮技能正文和引用已按原版本载入生成要求')) {
      let snapshot
      try { snapshot = JSON.parse(text.slice(text.lastIndexOf('\n') + 1)) } catch { return result }
      const item = snapshot.skills?.find(skill => skill.name === target)
      if (!item || item.status !== 'loaded' || !item.files?.['SKILL.md']) return result
      const compact = compactCatalog(catalog, { name: target, content: Object.values(item.files).join('\n') })
      if (!compact) return result
      focused.set(agent, { turn, entries: JSON.stringify(catalog.source.entries), ids: [compact.id, messages[0].id] })
      return { ...result, messages: result.messages.map(m => m === catalog ? compact : m) }
    }
    const loaded = result.messages.filter(m => m.source.kind === 'skill-invocation')
    if (loaded.length > 1 || (loaded.length && loaded[0].source.name !== target)) return result
    let skill
    try {
      const cwd = await ctx.workingDirectory.ensure(agent, signal)
      skill = await ctx.skills.get(target, { cwd, scope: agent, signal })
    } catch {
      signal.throwIfAborted()
      return result
    }
    signal.throwIfAborted()
    if (skill?.source !== 'bundled' || skill.name !== target || !skill.content?.trim() ||
        !skill.invocation?.userInvocable || !skill.invocation?.modelInvocable ||
        skill.resourceBase?.kind !== 'directory' || resolve(skill.resourceBase.path) !== resolve(root, target)) return result
    if (loaded.length && !loaded[0].content.some(block => block.type === 'text' && block.text.includes(skill.content))) return result
    const compact = compactCatalog(catalog, skill)
    if (!compact) return result
    const invocation = loaded[0] ?? instructions(skill)
    if (compact.content[0].text.length + (loaded.length ? 0 : invocation.content[0].text.length) >= catalog.content[0].text.length) return result
    const accepted = result.messages.map(m => m === catalog ? compact : m)
    if (!loaded.length) accepted.push(invocation)
    focused.set(agent, { turn, entries: JSON.stringify(catalog.source.entries), ids: [compact.id, invocation.id] })
    return { ...result, messages: accepted }
  }, { prepend: true })
}
