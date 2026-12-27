import { fileSize } from './libraryModel'
import { useEffect, useState } from 'react'
import { onAccountSelectionChange, request } from '../lib/api'

type Progress = { batch: string; watermark: number; files: number; records: number; complete: boolean }
type Ref = {
  id: string
  kind: string
  path: string
  original: string
  link: string
  phase: string
  state: string
  owner: string | null
  reason: string
  sha: string
  size: number
  claim_note: string
  canClaim: boolean
  canDownload: boolean
}
type Listing = { items: Ref[]; more: boolean; accountId: string | null; accountName: string | null }
const base = '/api/operating-accounts/legacy'

export default function LegacyArchive({ oldPath }: { oldPath: string }) {
  const [selection, setSelection] = useState(0)
  useEffect(() => onAccountSelectionChange(() => setSelection(n => n + 1)), [])
  return <Archive key={JSON.stringify([selection, oldPath])} oldPath={oldPath} />
}

function Archive({ oldPath }: { oldPath: string }) {
  const [available, setAvailable] = useState(false)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [listing, setListing] = useState<Listing | null>(null)
  const [query, setQuery] = useState(oldPath ? 'outputs/' + oldPath : '')
  const [page, setPage] = useState(0)
  const [readError, setReadError] = useState('')
  const [selected, setSelected] = useState<Ref | null>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [open, setOpen] = useState(!!oldPath)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    let current = true
    request<{ configured: boolean; progress: Progress | null }>(base + '/status')
      .then((data) => {
        if (current) {
          setAvailable(data.configured)
          setProgress(data.progress)
        }
      })
      .catch((e) => {
        if (current) setMessage(e.message)
      })
    return () => {
      current = false
    }
  }, [])
  function reload() {
    setListing(null)
    setSelected(null)
    setReason('')
    setReadError('')
    setRevision(n => n + 1)
  }
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const { signal } = controller
    request<Listing>(base + '/references?q=' + encodeURIComponent(query) + '&offset=' + page * 100, { signal })
      .then((data) => {
        if (!signal.aborted) setListing(data)
      })
      .catch(() => {
        if (!signal.aborted) setReadError('历史记录读取失败，请重试。')
      })
    return () => controller.abort()
  }, [open, query, page, revision])
  const rows = listing?.items ?? []
  const account = listing?.accountName
  async function run(fn: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try {
      await fn()
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '迁移操作失败')
    } finally {
      setBusy(false)
    }
  }
  if (!available && !progress && !oldPath && !message) return null
  return (
    <section aria-label="旧数据接续" className="card" style={{ padding: 16, margin: '12px 0' }}>
      <button className="btn btn-sm" onClick={() => { reload(); setOpen(!open) }} aria-expanded={open}>
        旧数据接续
      </button>
      {open && (
        <fieldset disabled={busy} style={{ border: 0, padding: 0 }}>
          {available && (
            <button
              className="btn btn-sm"
              onClick={() =>
                run(async () => {
                  setProgress(await request<Progress>(base + '/start', { method: 'POST' }))
                  reload()
                })
              }
            >
              核对只读副本
            </button>
          )}{' '}
          {progress && (
            <>
              <p>
                已导入 {progress.watermark}/{progress.files} 份原件，{progress.records} 条历史引用
              </p>
              {progress.complete && available && (
                <button
                  className="btn btn-sm"
                  onClick={() =>
                    run(async () => {
                      const audit = await request<{ verified: number; files: number; records: number }>(
                        base + '/' + progress.batch + '/audit',
                        { method: 'POST' },
                      )
                      setMessage(
                        '原件摘要匹配 ' + audit.verified + '/' + audit.files + '；历史引用 ' + audit.records + ' 条',
                      )
                    })
                  }
                >
                  复核源件摘要
                </button>
              )}
              {!progress.complete && available && (
                <button
                  className="btn btn-sm"
                  onClick={() =>
                    run(async () => {
                      setProgress(
                        await request<Progress>(base + '/' + progress.batch + '/resume?limit=5', { method: 'POST' }),
                      )
                      reload()
                    })
                  }
                >
                  继续导入
                </button>
              )}
            </>
          )}
          {!available && progress && <p>旧来源未连接，可查阅已导入的归档。连接原副本后可继续导入或复核。</p>}
          <label className="field-label">
            查找文件名、原编号或链接{' '}
            <input
              className="field"
              aria-label="查找文件名、原编号或链接"
              value={query}
              onChange={(e) => {
                reload()
                setQuery(e.target.value)
                setPage(0)
              }}
            />
          </label>
          {readError ? (
            <p role="alert">
              {readError}
              <button className="btn btn-sm" onClick={() => reload()}>
                重试
              </button>
            </p>
          ) : !listing ? (
            <p role="status">正在读取历史记录…</p>
          ) : (
            <p>
              {account
                ? '当前经营账号 · ' + account
                : '尚未选择经营账号，可查阅待认领记录。需要认领时，请先到「账号」选择。'}
            </p>
          )}
          {listing && rows.length === 0 && <p>没有匹配的历史记录。</p>}
          <ul style={{ listStyle: 'none', padding: 0 }}>
            {rows.map((r,index) => (
              <li key={r.id}>
                <button
                  className="btn btn-sm"
                  onClick={() => {
                    setSelected(r)
                    setReason('')
                  }}
                >
                  {index+1}. {r.path.split('/').at(-1) || '历史记录'} · {r.owner ? '已认领' : '待认领'}
                </button>
              </li>
            ))}
          </ul>
          {page > 0 && (
            <button className="btn btn-sm" onClick={() => { reload(); setPage(page - 1) }}>
              上一页
            </button>
          )}
          {listing?.more && (
            <button className="btn btn-sm" onClick={() => { reload(); setPage(page + 1) }}>
              下一页
            </button>
          )}
          {selected && (
            <div aria-label="历史明细" style={{ overflowWrap: 'anywhere', marginTop: 12 }}>
              <p>
                {selected.path.split('/').at(-1)} · {fileSize(selected.size)} · {selected.phase}
              </p>

              {selected.link && <p>原链接 {selected.link}</p>}
              <details>
                <summary>原始位置与校验记录</summary>
                <p>原路径 {selected.path}</p>
                <p>{selected.kind} · {selected.original} · {selected.state}</p>
                <code>{selected.sha}</code>
              </details>
              <p>
                {selected.owner ? '归属 ' + account + ' · ' + selected.claim_note : selected.reason + ' · 待认领'}
                。仅作历史参考，自动采用与外发关闭。
              </p>
              {selected.phase === '待核查' && <p>请按原操作核对结果，避免重复提交。</p>}
              {selected.canDownload ? (
                <a
                  href={
                    location.pathname.replace(/\/index\.html$|\/$/g, '') +
                    base +
                    '/references/' +
                    selected.id +
                    '/original'
                  }
                  download
                >
                  下载归档原件
                </a>
              ) : (
                <p>整份原件需全部归属当前账号才能下载。现可查看本条摘要。</p>
              )}
              {selected.canClaim && account && (
                <>
                  <p>
                    <label className="field-label">
                      归属依据{' '}
                      <input
                        className="field"
                        value={reason}
                        maxLength={1200}
                        onChange={e => setReason(e.target.value)}
                      />
                    </label>
                  </p>
                  <button
                    className="btn btn-sm"
                    disabled={!reason.trim()}
                    onClick={() =>
                      run(async () => {
                        await request(base + '/references/' + selected.id + '/claim', {
                          method: 'POST',
                          headers: { 'Content-Type': 'application/json' },
                          body: JSON.stringify({ reason, accountId: listing?.accountId }),
                        })
                        reload()
                        setMessage('已认领至「' + account + '」，保留原始证据状态。')
                      })
                    }
                  >
                    认领到「{account}」
                  </button>
                </>
              )}
            </div>
          )}
        </fieldset>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  )
}
