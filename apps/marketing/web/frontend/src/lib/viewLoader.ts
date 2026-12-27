/** Vite remembers even a failed stylesheet preload. Restore the original link in place
 * before mounting the page on retry, keeping the same URL, nonce and cascade order. */
function reloadStyle(link: HTMLLinkElement) {
  return new Promise<void>((resolve, reject) => {
    link.addEventListener('load', () => resolve(), { once: true })
    link.addEventListener('error', reject, { once: true })
    const next = link.nextSibling
    link.remove()
    document.head.insertBefore(link, next)
  })
}

/** Share the pending import across mounts. Only a successful view stays cached. */
export function viewLoader<T>(importView: () => Promise<{ default: T }>) {
  let loaded: T | undefined
  let pending: Promise<T> | undefined
  let styles: HTMLLinkElement[] = []

  async function load() {
    if (styles.length) {
      await Promise.all(styles.filter(link => link.isConnected && !link.sheet).map(reloadStyle))
    }
    // Only track links appended synchronously by this import, never other page assets.
    const previous = document.head.lastElementChild
    const request = importView()
    let node = previous ? previous.nextElementSibling : document.head.firstElementChild
    while (node) {
      if (node instanceof HTMLLinkElement && node.rel === 'stylesheet') styles.push(node)
      node = node.nextElementSibling
    }
    const module = await request
    styles = []
    loaded = module.default
    return loaded
  }

  return {
    current: () => loaded,
    load() {
      pending ??= load().catch(error => {
        pending = undefined
        throw error
      })
      return pending
    },
  }
}
