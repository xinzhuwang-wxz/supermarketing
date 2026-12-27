import { useEffect, useRef, useState } from 'react'
import { ApiError, request } from '../lib/api'
import { importMediaBatch } from '../lib/importMedia'
import { chatScope } from '../lib/store'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { useWorkspaceAccount } from './useWorkspaceAccount'
import { IconPlus } from './icons'
import { fileSize } from './libraryModel'

const extensions = '.png,.jpg,.jpeg,.gif,.webp,.bmp,.mp4,.mov,.webm,.m4v,.mp3,.wav,.m4a,.ogg,.flac'

export default function useLibraryImport(onImported: (folder: string) => void) {
  const scope = useWorkspaceScope()
  const workspace = useWorkspaceAccount()
  const ready = !!workspace.accountId && chatScope(workspace.accountId, workspace.generation) === scope
  const paperPicker = useRef<HTMLInputElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const pending = useRef<AbortController | null>(null)
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState<File[]>([])
  const [error, setError] = useState('')
  const [status, setStatus] = useState('')
  useEffect(() => () => pending.current?.abort(), [])

  async function upload(files: File[]) {
    if (!ready || !files.length || pending.current) return
    setRetry([])
    setStatus('')
    setError('')
    if (files.length > 32) return setError('每批最多 32 个文件，请分批选择。')
    const paper = files.length === 1 && files[0].name.toLowerCase().endsWith('.pdf')
    const invalid = files.find(file => !file.size || file.size > 50 * 1024 * 1024 ||
      /^[._]/.test(file.name) || !paper && !extensions.split(',').some(ext => file.name.toLowerCase().endsWith(ext)))
    if(invalid){
      const issue=!invalid.size?'文件为空，请换一个文件。':invalid.size>50*1024*1024?'超过 50 MB，请压缩后重试。':
        /^[._]/.test(invalid.name)?'请移除文件名开头的点或下划线。':'暂不支持该格式，请选择图片、视频、录音或单个 PDF。'
      return setError(invalid.name+' · '+issue)
    }
    const body = new FormData()
    if (paper) {
      body.append('file', files[0])
      body.append('workspaceScope', scope)
    } else files.forEach(file => body.append('files', file))
    const controller = new AbortController()
    pending.current = controller
    setBusy(true)
    setStatus('正在导入 ' + files.length + ' 个文件 · ' + fileSize(files.reduce((sum, file) => sum + file.size, 0)))
    try {
      const result = paper
        ? await request<{ files: { path: string }[] }>('/api/media-tasks/production/paper', { method: 'POST', body, signal: controller.signal })
        : await importMediaBatch(scope, body, controller.signal)
      if (controller.signal.aborted) return
      const first = result.files[0]?.path
      if (!first || result.files.length !== files.length) throw Error('导入结果不完整')
      setStatus('已导入 ' + files.length + ' 个文件 · ' + first.split('/').pop())
      onImported(first.split('/')[0])
    } catch (err) {
      if (controller.signal.aborted) return
      setStatus('')
      setRetry(files)
      setError(err instanceof ApiError ? err.message : '尚未确认导入结果。可刷新内容库核对，或重试同一批文件。')
    } finally {
      pending.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return <div className="library-import">
    <input hidden ref={picker} type="file" multiple accept={extensions} aria-label="选择图片、视频或录音"
      disabled={!ready || busy} onChange={(event) => {
        const files = Array.from(event.currentTarget.files ?? [])
        event.currentTarget.value = ''
        void upload(files)
      }} />
    <button type="button" className="sm-btn sm-btn--primary" disabled={!ready || busy}
      onClick={() => picker.current?.click()}><IconPlus size={16} />导入图片、视频或录音</button>
    <input hidden ref={paperPicker} type="file" accept=".pdf" aria-label="选择论文 PDF"
      disabled={!ready || busy} onChange={(event) => {
        const files = Array.from(event.currentTarget.files ?? [])
        event.currentTarget.value = ''
        void upload(files)
      }} />
    <button type="button" className="sm-btn" disabled={!ready || busy}
      onClick={() => paperPicker.current?.click()}>导入论文 PDF</button>
    <span>{scope === 'local' ? '请先切换到经营账号，再导入私有文件。'
      : ready ? '仅「' + workspace.name + '」可见 · 每批最多 32 个，单件 50 MB 以内' : workspace.name}</span>
    {status && <div role="status">{busy && <progress aria-label="文件导入中" />}{status}</div>}
    {error && <div role="alert" className="notice-error">{error}
      {retry.length > 0 && <button type="button" className="sm-btn" disabled={!ready || busy}
        onClick={() => void upload(retry)}>重试这批文件（{retry.length}）</button>}
    </div>}
  </div>
}
