const returnKey = 'easel_mp_login_return'
const requestKey = 'easel_mp_login_requested'

export function requestWechatLogin(target = window.location.hash): boolean {
  try {
    sessionStorage.setItem(returnKey, target)
    sessionStorage.setItem(requestKey, 'wechat-oa')
    window.location.hash = '#/accounts'
    return true
  } catch {
    return false
  }
}

export function consumeWechatLoginRequest(platform: string): boolean {
  try {
    if (sessionStorage.getItem(requestKey) !== platform) return false
    sessionStorage.removeItem(requestKey)
    return true
  } catch {
    return false
  }
}

export function completeWechatLoginReturn(platform: string): boolean {
  try {
    if (sessionStorage.getItem(requestKey)) return false
    const target = sessionStorage.getItem(returnKey)
    if (!target || platform !== 'wechat-oa') return false
    sessionStorage.removeItem(returnKey)
    window.location.hash = target
    return true
  } catch {
    return false
  }
}

export function cancelWechatLoginReturn(): void {
  try {
    sessionStorage.removeItem(requestKey)
    sessionStorage.removeItem(returnKey)
  } catch {
    return
  }
}
