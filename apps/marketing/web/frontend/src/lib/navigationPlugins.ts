import { createElement, type ReactNode } from 'react'
import { deferredView } from '../components/deferredView'
import * as icons from '../components/icons'
import { definitions, pages, studio, type Page, type ShellPage } from './pageNavigation'

export const entries = pages.flatMap<(typeof pages)[number] | typeof studio>(item =>
  item.page === 'publish' ? [studio, item] : [item],
).map(item => ({ ...item, Icon: icons[item.icon] }))

export const shortcuts = entries.flatMap(item => item.quick ? [{
  page: item.page, Icon: item.Icon, order: item.quick,
  label: ('quickLabel' in item && item.quickLabel) || item.label,
}] : []).sort((a, b) => a.order - b.order)
export const TaskView = deferredView<{ embedded?: boolean }>(definitions.tasks.label, definitions.tasks.view)

// Construct once, so React instances and pending imports survive unrelated shell updates.
type Adapters = Record<ShellPage, () => ReactNode>
type Renderer = (adapters: Adapters) => ReactNode
const renderers = new Map<Page, Renderer>()
for (const { page, label, view } of pages) {
  if (view === 'shell') {
    renderers.set(page, adapters => adapters[page as ShellPage]())
  } else {
    const View = page === 'tasks' ? TaskView : deferredView(label, view)
    renderers.set(page, () => createElement(View))
  }
}

export function RegisteredPage({ page, adapters }: { page: Page; adapters: Adapters }) {
  return renderers.get(page)!(adapters)
}
