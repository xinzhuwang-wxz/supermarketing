/** Keep the source list in the same Markdown body sent for review. */
export function articleSources(body: string) {
  const heading = /^##[ \t]+来源[ \t]*\r?$/m.exec(body)
  const before = heading ? body.slice(0, heading.index) : body
  const tail = heading ? body.slice(heading.index + heading[0].length).replace(/^\n(?:[ \t]*\r?\n)?/, '') : ''
  const section = tail.split(/^#{1,6}[ \t]+/m, 1)[0]
  const links = new Map<string, string>()
  let malformed = false
  for (const line of section.split(/\r?\n/)) {
    if (!line.trim()) continue
    const match = /^(.+?)[ \t]+·[ \t]+(https?:\/\/[^\s<>"']+)$/.exec(line.trim())
    if (match) {
      try {
        const url = new URL(match[2])
        if (!url.username && !url.password) {
          if (!links.has(url.href)) links.set(url.href, match[1])
          continue
        }
      } catch { /* The original line remains editable. */ }
    }
    malformed = true
  }
  return {
    before, links, malformed, section, followed: section !== tail,
    replace(value: string) {
      const rest = tail.slice(section.length)
      if (!value && !rest) return before.trimEnd()
      const separator = rest && !value.endsWith('\n') ? '\n\n' : ''
      return before.trimEnd() + '\n\n## 来源\n\n' + value + separator + rest
    },
  }
}
