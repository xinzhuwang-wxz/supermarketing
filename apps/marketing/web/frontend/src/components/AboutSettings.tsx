import distribution from 'virtual:distribution-notices'

export default function AboutSettings() {
  const { version, source, notices } = distribution
  return <div className="settings-about">
    <section>
      <h3>SuperMarketing · v{version}</h3>
      <p>SuperMarketing 在 DeepSeek Harness（DSH）的运行环境和 ZJU-REAL 的 Easel 应用基础上独立开发。</p>
      {source ? <a href={source} target="_blank" rel="noopener noreferrer">获取 v{version} 源码 ↗</a> :
        <p>本地安装的源码位于项目仓库。打开包含 <code>apps/marketing/package.json</code> 的仓库根目录，可在该文件中核对版本号。</p>}
    </section>
    <section>
      <h3>许可与声明</h3>
      <p>SuperMarketing 原创部分采用 Apache License 2.0。第三方组件和素材沿用各自的许可。</p>
      {notices.map(({path, label, text}) => <details key={path}>
        <summary>{label}<code>{path}</code></summary>
        <pre lang={path === 'docs/third-party.md' ? 'zh-CN' : 'en'} tabIndex={0}>{text}</pre>
      </details>)}
    </section>
  </div>
}
