// Kept by one visit to IdeasPage, outside its account-keyed editor. No records,
// form values or search terms are written to browser history or storage.
type GalleryReturn = {
  campaign: string
  work: string
  account: string
  generation: number
  query: string
  delivery?: string
  page: number
  view: 'list' | 'compare'
  campaignQuery: string
}

type CandidateReturn = {
  run: string
  expanded: string
  search: string
  basis: boolean
  evidence: boolean
}

export class CampaignReturn {
  gallery?: GalleryReturn
  signals = new Map<string, { query: string; status: string; pane: 'plan' | 'evidence' | 'decision' }>()
  candidates = new Map<string, CandidateReturn>()

  clear() {
    this.gallery = undefined
    this.signals.clear()
    this.candidates.clear()
  }

  visit(target?: { campaign?: string; work?: string; signal?: string }) {
    if (target?.campaign !== this.gallery?.campaign || target?.work && target.work !== this.gallery?.work) {
      this.gallery = undefined
    }
    if (!target?.signal) {
      this.signals.clear()
      this.candidates.clear()
    }
  }

  take(campaign: string, work: string | undefined, account: string | null, generation: number | undefined,
    works: { accountId: string; workId: string }[]) {
    const saved = this.gallery
    this.gallery = undefined
    if (saved && saved.campaign === campaign && saved.work === work && saved.account === account &&
      saved.generation === generation && works.some(row => row.accountId === account && row.workId === work)) return saved
  }
}

export const pageSize = 30
export function workPage(ids: string[], requested: number, previous?: string) {
  const index = previous ? ids.indexOf(previous) : -1
  const count = Math.max(1, Math.ceil(ids.length / pageSize))
  const page = index < 0 ? Math.min(requested, count) : Math.floor(index / pageSize) + 1
  return { page, count, offset: (page - 1) * pageSize }
}
