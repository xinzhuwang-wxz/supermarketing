import { useRef, useState } from 'react'
import { mediaUrl, type OutputNode } from '../lib/api'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { fileSize } from './libraryModel'

/** Use original file links. Browsers may prompt for or block multiple downloads. */
export default function LibraryDownloads({ files, reset, projects }: {
  files: OutputNode[]
  reset: () => void
  projects: Map<string,string>
}) {
  const modal = useRef<HTMLDialogElement>(null)
  const [requested, setRequested] = useState(0)
  const total = files.every(f => f.size !== undefined)
    ? fileSize(files.reduce((sum, f) => sum + (f.size ?? 0), 0)) : ''
  return (
    <div className="library-selection sm-actions">
      <span role="status">已选 {files.length} 个文件</span>
      <button type="button" className="sm-btn sm-btn--ghost" onClick={reset}>取消选择</button>
      <button type="button" className="sm-btn sm-btn--primary" onClick={() => {
        setRequested(0)
        modal.current?.showModal()
      }}>下载所选</button>
      <dialog ref={modal} className="library-downloads" aria-label="核对下载文件" onKeyDown={cycleDialogFocus}
        onClick={(event) => { if (event.target === event.currentTarget) modal.current?.close() }}>
        <div>
          <header className="sm-inspector-head">
            <h2 className="sm-section-title">下载 {files.length} 个原文件{total && ' · ' + total}</h2>
            <button type="button" className="icon-btn" aria-label="关闭下载清单" onClick={() => modal.current?.close()}>×</button>
          </header>
          <ul className="sm-inspector-body">
            {files.map(file => <li key={file.path}>
              <span>{file.name}
                {file.path.includes('/') && <small>{file.path.split('/').slice(0,-1)
                  .map((name,i)=>i?name:projects.get(name)??name).join(' / ')}</small>}
              </span>
              <a className="sm-btn sm-btn--ghost" href={mediaUrl(file.path)} download={file.name}
                aria-label={'下载 ' + file.path}>下载</a>
            </li>)}
          </ul>
          <footer className="sm-action-bar">
            <p role="status">{requested > 0 && '已请求下载 ' + requested + ' 个文件，请在浏览器中核对。'}
              {files.length > 1 && '若浏览器拦截多个下载，可逐个下载。'}</p>
            {requested < files.length && <button type="button" className="sm-btn sm-btn--primary" onClick={() => {
              const links = modal.current?.querySelectorAll<HTMLAnchorElement>('a[download]')
              if (!links) return
              const next = Math.min(requested + 10, links.length)
              for (let i = requested; i < next; ++i) links[i].click()
              setRequested(next)
            }}>{files.length > 10 ? '下载' + (requested ? '接下来' : '前') + Math.min(10, files.length - requested) + ' 个' : '确认下载'}</button>}
          </footer>
        </div>
      </dialog>
    </div>
  )
}
