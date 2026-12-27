/** Keep keyboard focus inside modal surfaces, skipping hidden details and disabled controls. */
import type { KeyboardEvent } from 'react'

export function cycleDialogFocus(event: KeyboardEvent<HTMLDialogElement>) {
  if (event.defaultPrevented || event.key !== 'Tab') return
  const stops = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(
    'button:enabled, input:enabled, textarea:enabled, select:enabled, a[href], summary, [tabindex], [contenteditable="true"]',
  )).filter(node => node.getClientRects().length > 0 && node.tabIndex >= 0 && !node.closest('[inert]') && !node.matches(':disabled'))
  const first = stops[0]
  const last = stops.at(-1)
  if (!first || !last) { event.preventDefault(); return }
  if (event.target === (event.shiftKey ? first : last) || event.target === event.currentTarget) {
    const next = event.shiftKey ? last : first
    event.preventDefault()
    next.focus()
  }
}
