// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { readFileSync } from 'node:fs'
import { isIP } from 'node:net'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const files = {
  NOTICE: '项目归属与许可范围',
  LICENSE: 'SuperMarketing · Apache License 2.0',
  'docs/third-party.md': '第三方组件与素材来源',
  'LICENSES/DSH-MIT.txt': 'DeepSeek Harness · MIT',
  'THIRD_PARTY_NOTICES.md': 'DeepSeek Harness 第三方声明',
  'apps/marketing/LICENSE': 'Easel · Apache 2.0',
  'apps/marketing/NOTICE': 'Easel 变更说明',
  'apps/marketing/skills/shared/NOTICE.md': '技能与工具来源',
  'apps/marketing/skills/shared/LICENSE-xiaohongshu-mcp.txt': 'xiaohongshu-mcp · Apache 2.0',
}
const read = (path: string) => readFileSync(new URL('../../../../' + path, import.meta.url), 'utf8')

function sourceUrl(value = '') {
  if (!value) return ''
  // Only plain public HTTPS hostnames and repository paths. Never log rejected input.
  const url = URL.parse(value)
  if (!url || !/^https:\/\/[a-z\d.-]+(?:\/[a-z\d._~-]*)*$/i.test(value) ||
      isIP(url.hostname) || !/^(?:[a-z\d](?:[a-z\d-]*[a-z\d])?\.)+[a-z]{2,}$/i.test(url.hostname) ||
      /\.(?:localhost|local|internal|lan|home|test|invalid|example|onion|arpa)$/i.test(url.hostname) ||
      /(?:^|[./_-])(?:auth|token|access[-_]?token|secret|password|signature|api[-_]?key|bearer|github_pat|gh[pousr]|glpat|sk)(?:[./_-]|$)/i.test(value) ||
      /\/(?:\.{1,2})(?:\/|$)|[a-z\d_-]{48,}/i.test(value)) {
    throw new Error('VITE_SUPERMARKETING_SOURCE_URL must be a public HTTPS source URL without credentials, tokens, query or fragment.')
  }
  return url.href
}

export default defineConfig({
  plugins: [react(), {
    name: 'distribution-notices',
    resolveId(id) {
      if (id === 'virtual:distribution-notices') return '\0' + id
    },
    load(id) {
      if (id !== '\0virtual:distribution-notices') return
      const { version } = JSON.parse(read('apps/marketing/package.json'))
      const data = {
        version, source: sourceUrl(process.env.VITE_SUPERMARKETING_SOURCE_URL),
        notices: Object.entries(files).map(([path, label]) => ({
          path, label, text: read(path),
        })),
      }
      return 'export default ' + JSON.stringify(data)
    },
  }],
  base: './',
})
