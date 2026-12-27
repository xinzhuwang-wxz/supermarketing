// A tab remembers only the opaque lead locator. Comment content always comes from a fresh scoped radar read.
type Target = {
  signal: string
  scope: string
  uid: string | null
}

const key = (scope: string, signal: string) => 'sm:lead:' + JSON.stringify([scope, signal])
let pending: Target | undefined

export function rememberLead(scope: string, signal: string, uid: string) {
  try { sessionStorage.setItem(key(scope, signal), uid) }
  catch { /* A missing locator is explicit when returning. */ }
}

export function requestLead(scope: string, signal: string, current: boolean) {
  pending = { scope, signal, uid: null }
  if (!current) return
  try { pending.uid = sessionStorage.getItem(key(scope, signal)) }
  catch { /* No storage access. Never substitute another comment. */ }
}

export function leadTarget(scope: string) {
  if (pending && pending.scope !== scope) return { ...pending, uid: null }
  return pending
}

export function finishLeadNavigation() {
  pending = undefined
}
