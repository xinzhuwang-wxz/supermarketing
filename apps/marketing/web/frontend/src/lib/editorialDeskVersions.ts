import type { Article, Version } from './useEditorialDesk'

export function versionLabel(article: Article, version: Version) {
  return [version.label, article.final === version.key && '定稿', version.shelved && '已搁置',
    Object.values(version.notes).some(Boolean) && '有批注'].filter(Boolean).join(' · ')
}

// Use unchanged paragraphs as anchors so an insertion doesn't mark every following paragraph.
export function differences(base: Version, selected: Version) {
  const changes: { label: string; left: string; right: string }[] = []
  if (base.title !== selected.title) changes.push({ label: '标题', left: base.title, right: selected.title })
  const left = base.paragraphs
  const right = selected.paragraphs
  const positions = new Map<string, number>()
  left.forEach((text, i) => {
    positions.set(text, positions.has(text) ? -1 : i)
  })
  let a = 0
  let b = 0
  function append(endA: number, endB: number) {
    while (a < endA || b < endB) {
      const label = a === endA ? '新增第 ' + (b + 1) + ' 段'
        : b === endB ? '删去原第 ' + (a + 1) + ' 段' : '第 ' + (b + 1) + ' 段'
      const before = a < endA ? left[a++] : undefined
      const after = b < endB ? right[b++] : undefined
      if (before !== after) changes.push({ label, left: before ?? '', right: after ?? '' })
    }
  }
  right.forEach((text, j) => {
    const i = left[a] === text ? a : positions.get(text)
    if (i === undefined || i < a) return
    append(i, j)
    a = i + 1
    b = j + 1
  })
  append(left.length, right.length)
  return changes
}
