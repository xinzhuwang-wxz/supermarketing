import type { ManuscriptLink } from './navigation'
import type { Account, Variant } from './manuscripts'

/** A task URL carries no authority to select an account or substitute a different variant. */
export function matchesTaskOwner(version: Variant, account?: Account) {
  if ((version.accountId || '') !== (account?.accountId || '') || version.generationUnavailable) return false
  if (account && account.platform !== version.platform) return false
  if (version.creationAccountId && version.creationAccountId !== account?.accountId) return false
  if (version.editorialGeneration != null && version.editorialGeneration !== account?.bindingGeneration) return false
  const contract = version.generationContract
  return (!contract?.accountId || contract.accountId === account?.accountId) &&
    (contract?.bindingGeneration == null || contract.bindingGeneration === account?.bindingGeneration)
}

export type FocusSection = NonNullable<ManuscriptLink['focus']> | 'body' | 'summary'

/** Open existing sections only. Never activate a model, upload, or approval control. */
export function revealSection(inspector: HTMLElement, section: FocusSection, approvalNeeded = false) {
  const layout = inspector.closest('.ms-edit-layout')
  const details = (selector: string) => inspector.querySelector<HTMLDetailsElement>(selector)
  const media = details('.ms-media')
  const format = details('.ms-options > .ms-fold')
  const checks = details(':scope > .requirements-check:last-of-type')
  const handoff = inspector.querySelector<HTMLElement>('.ms-handoff > h3')
  let target: HTMLElement | null = null
  if (section === 'body') {
    target = layout?.querySelector<HTMLTextAreaElement>('.ms-body') ?? null
  } else if (section === 'review' && !approvalNeeded && handoff) {
    target = handoff
  } else {
    const group = section === 'collaboration' ? details('.ms-collab.ms-fold')
      : section === 'cover' ? details('.mc') || media || format
      : section === 'body-images' ? media || format
        : section === 'summary' ? details('.ms-summary-edit') : checks
    if (group) {
      group.open = true
      if (section === 'review') {
        const review = group.querySelector<HTMLDetailsElement>('.req-review')
        if (review) review.open = true
      }
      target = group.querySelector<HTMLElement>(':scope > summary')
    }
  }
  if (!target) return false
  target.focus({ preventScroll: true })
  target.scrollIntoView({ block: 'start', inline: 'nearest' })
  return true
}
