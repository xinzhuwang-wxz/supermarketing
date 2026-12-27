import { Component, useState, type ReactNode } from 'react'
import { pageDefinition, type Page } from '../lib/pageNavigation'
import { WorkspaceScope } from '../lib/workspaceScope'

/** Keep navigation and ongoing chat streams available if one view fails to render. */
class WorkspacePageBoundary extends Component<{ label: string; children: ReactNode }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  render() {
    if (!this.state.failed) return this.props.children
    return <div className="shell-notice" role="alert">
      <span>{this.props.label}显示异常，可以重新打开页面或从菜单切换到其他页面</span>
      <button type="button" className="sm-btn" onClick={() => this.setState({ failed: false })}>重新打开</button>
    </div>
  }
}

interface Props {
  page: Page
  confirmedScope?: string
  workspaceName: string
  children: ReactNode
}

/** Keyed by page and visit. A refresh can retain an existing editor, but a
 * newly opened view must never inherit the previous page's unconfirmed scope. */
export default function WorkspacePage({ page, confirmedScope, workspaceName, children }: Props) {
  const { label, scope } = pageDefinition(page)
  const [retained, setRetained] = useState(confirmedScope)
  if (confirmedScope && retained !== confirmedScope) setRetained(confirmedScope)
  const owner = confirmedScope ?? retained
  const waiting = scope === 'workspace' && !confirmedScope
  const content = <WorkspacePageBoundary label={label}>{children}</WorkspacePageBoundary>
  return <>
    {waiting && <div className="shell-notice" role="status">{workspaceName} · 等待确认工作区</div>}
    <div className="page-host" inert={waiting} style={waiting ? { display: 'none' } : undefined}>
      {scope === 'workspace' ? owner && <WorkspaceScope.Provider key={owner} value={owner}>
        {content}
      </WorkspaceScope.Provider> : content}
    </div>
  </>
}
