import { request } from './api'

/** Pin the selection shown when the picker opened, including explicit local work. */
export function importMediaBatch(scope: string | undefined, body: FormData, signal?: AbortSignal) {
  if (!scope) throw Error('请先核对当前经营账号，再导入文件。')
  return request<{ files: { path: string }[] }>('/api/publish/media-import', {
    method: 'POST', headers: { 'X-SM-Import-Scope': scope }, body, signal,
  })
}
