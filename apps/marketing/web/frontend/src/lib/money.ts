// The API and saved drafts use integer fen. Parse digits directly to avoid rounding a yuan float.
export function parseYuan(text: string, maxFen = Number.MAX_SAFE_INTEGER): number | null {
  if (text.length > 32 || !/^[0-9]+(?:\.[0-9]{1,2})?$/.test(text)) return null
  const [whole, fraction = ''] = text.split('.')
  const fen = Number(whole + fraction.padEnd(2, '0'))
  return Number.isSafeInteger(fen) && fen <= maxFen ? fen : null
}

export function yuanText(fen: number | null | undefined): string {
  if (fen == null || !Number.isSafeInteger(fen) || fen < 0) return ''
  const digits = String(fen).padStart(3, '0')
  return digits.slice(0, -2) + '.' + digits.slice(-2)
}

export function savedYuan(fen: string | undefined): string {
  return fen && /^\d+$/.test(fen) ? yuanText(Number(fen)) : ''
}

export function formatFen(fen: number | null | undefined): string {
  const text = yuanText(fen)
  return text ? '¥' + text : '待核对'
}

// Per-adoption averages can contain fractions of a fen. Never submit a displayed average.
export function formatMeanFen(fen: number | null | undefined): string {
  if (fen == null || !Number.isFinite(fen) || fen < 0) return '待核对'
  if (Number.isInteger(fen)) return formatFen(fen)
  return fen < 0.01 ? '低于 ¥0.0001' : '约 ¥' + (fen / 100).toFixed(4)
}
