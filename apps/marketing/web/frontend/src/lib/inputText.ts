/** Never render arbitrary objects or files as labels, facts or submitted text. */
export function scalarText(value: unknown, fallback = ''): string {
  if (typeof value === 'string') return value
  if (typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value))) return String(value)
  return fallback
}

/** File attachments have their own upload flow and are never valid text fields. */
export function formText(form: FormData, name: string): string {
  const value = form.get(name)
  return typeof value === 'string' ? value : ''
}
