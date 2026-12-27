// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { Component } from 'react'
import type { ErrorInfo, ReactNode } from 'react'

interface Props { children: ReactNode }
interface State { hasError: boolean }

/** 全局错误边界：任一渲染期异常不再白屏整个应用。 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false }

  static getDerivedStateFromError(): State {
    return { hasError: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('SuperMarketing UI error:', error, info)
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{
          display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
          height: '100vh', gap: 12, color: 'var(--text)', background: 'var(--bg)', padding: 24, textAlign: 'center',
        }}>
          <h2 style={{ margin: 0 }}>工作台暂时无法显示</h2>
          <p style={{ color: 'var(--text-secondary)', fontSize: 14, maxWidth: 420 }}>请刷新页面。如果刚提交过任务，请先到收件箱核对结果，避免重复提交。</p>
          <button type="button" className="sm-btn sm-btn--primary" onClick={() => window.location.reload()}>
            刷新页面
          </button>
        </div>
      )
    }
    return this.props.children
  }
}
