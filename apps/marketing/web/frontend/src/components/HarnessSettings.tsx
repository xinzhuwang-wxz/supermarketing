// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { useEffect, useRef, useState } from 'react'
import { fetchHarnessModels, fetchHarnessSettings, saveHarnessSettings } from '../lib/api'
import type { HarnessModel, HarnessSettingsResponse } from '../lib/api'
import SettingsSelect from './SettingsSelect'

export default function HarnessSettings({ onChange, onSelect, onDirty, onBusy, onError, blockSwitch }: {
  onDirty?: (dirty: boolean) => void
  onBusy?: (busy: boolean) => void
  onError?: (error: string) => void
  blockSwitch?: boolean
  onChange: (runtime: string) => void
  onSelect: (runtime: string) => void
}) {
  const [settings, setSettings] = useState<HarnessSettingsResponse | null>(null)
  const [runtime, setRuntime] = useState('api')
  const [model, setModel] = useState('')
  const [sandbox, setSandbox] = useState('workspace-write')
  const [autoApprove, setAutoApprove] = useState(false)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [catalogs, setCatalogs] = useState<Record<string, HarnessModel[]>>({})
  const [modelLoading, setModelLoading] = useState(false)
  const [modelNote, setModelNote] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [settingsLoading, setSettingsLoading] = useState(true)
  const modelRequest = useRef(0)
  const dirty = !!settings && (runtime !== settings.runtime || model !== (settings.models[runtime] || '') ||
    sandbox !== settings.sandbox || (runtime === 'codex' && autoApprove !== !!settings.codex_auto_approve))
  useEffect(() => { onDirty?.(dirty) }, [dirty, onDirty])
  useEffect(() => { onBusy?.(busy) }, [busy, onBusy])

  useEffect(() => {
    let alive = true
    fetchHarnessSettings().then((value) => {
      if (!alive) return
      setSettings(value)
      setRuntime(value.runtime)
      setModel(value.models[value.runtime] || '')
      setSandbox(value.sandbox)
      setAutoApprove(value.codex_auto_approve ?? false)
      onChange(value.runtime)
      onSelect(value.runtime)
    }).catch((error) => {
      if (alive) {
        const message = `读取失败：${error instanceof Error ? error.message : String(error)}`
        setNote(message)
        onError?.(message)
      }
    }).finally(() => {
      if (alive) setSettingsLoading(false)
    })
    return () => { alive = false; modelRequest.current += 1 }
  }, [onChange, onSelect, onError, refresh])

  const selected = settings?.agents.find(agent => agent.id === runtime)
  const labelFor = (agent: { id: string; label: string }) => agent.label ||
    ({ dsh:'本机对话服务', api:'仅聊天', openclaw:'OpenClaw', codex:'Codex', opencode:'OpenCode' } as Record<string,string>)[agent.id] ||
    '其他运行环境'
  const managedDsh = settings?.locked && runtime === 'dsh'
  const nativeModels = catalogs[runtime] || []
  const pullModels = async () => {
    const requested = runtime
    const sequence = ++modelRequest.current
    setModelLoading(true)
    setModelNote('')
    try {
      const result = await fetchHarnessModels(requested)
      if (modelRequest.current !== sequence) return
      setCatalogs(previous => ({ ...previous, [requested]: result.models }))
      if (managedDsh) setModelNote(result.models.length
        ? `已读取 ${result.models.length} 个原生模型：${result.models.slice(0, 5).map(item => item.label).join('、')}${result.models.length > 5 ? '…' : ''}`
        : '未读取到原生模型，请检查「对话与写作」中的主模型。')
      else if (!result.models.length) setModelNote('原生 CLI 没有返回模型，可使用默认模型或手动填写。')
    } catch (error) {
      if (modelRequest.current === sequence) {
        setModelNote(`读取失败：${error instanceof Error ? error.message : String(error)}`)
      }
    } finally {
      if (modelRequest.current === sequence) setModelLoading(false)
    }
  }
  const save = async () => {
    setBusy(true)
    setNote('')
    try {
      const value = await saveHarnessSettings(runtime, model, sandbox, runtime === 'codex' ? autoApprove : undefined)
      setSettings(value)
      onChange(value.runtime)
      setNote('已保存，请新建对话；旧对话仍保留在原运行环境，不迁移历史。')
    } catch (error) {
      setNote(`保存失败：${error instanceof Error ? error.message : String(error)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="harness-settings">
      <div className="runtime-actions">
        {!managedDsh && <button className="sm-btn sm-btn--primary"
          disabled={!settings || settingsLoading || busy || settings.locked || !selected?.installed || !!blockSwitch}
          onClick={() => void save()}>{busy ? '保存中…' : '保存运行环境'}</button>}
        <button className="btn btn-sm" disabled={settingsLoading || busy || !!blockSwitch}
          onClick={() => {
            if (dirty && !window.confirm('放弃运行环境的修改并重新读取？')) return
            modelRequest.current++
            setModelLoading(false)
            setModelNote('')
            setSettingsLoading(true)
            onError?.('')
            setNote('')
            setRefresh(previous => previous + 1)
          }}>{settingsLoading ? '读取中…' : '重新读取'}</button>
      </div>
      {blockSwitch && <p role="status">其他服务有未保存的修改或正在保存，请先处理后再切换运行环境。</p>}
      <div className="settings-field">
        <span className="settings-field-label">运行环境</span>
        <div className="settings-field-body">
          <div className="settings-engine-control">
            <SettingsSelect label="运行环境" value={runtime} disabled={!settings || settingsLoading || busy || settings.locked || !!blockSwitch}
              options={(settings?.agents || [{ id: 'api', label: '仅聊天模式', installed: true }])
                .map(agent => ({
                  value: agent.id,
                  label: `${labelFor(agent)}${agent.installed ? '' : '（未安装 / 未配置）'}`,
                }))}
              onChange={(value) => {
                setRuntime(value)
                setModel(settings?.models[value] || '')
                modelRequest.current += 1
                setModelLoading(false)
                setModelNote('')
                setNote('')
                onSelect(value)
              }} />
            {!managedDsh && <span className="settings-help">
              <button type="button" className="settings-help-trigger" aria-label="仅聊天模式说明"
                aria-describedby="chat-only-help">ⓘ</button>
              <span id="chat-only-help" className="settings-help-tooltip" role="tooltip">
                仅聊天模式直接调用模型 API，适合问答、写作和内容分析，不启动 Agent，
                不能操作本机文件、运行命令、使用浏览器或执行技能。请在「对话与写作」填写模型、服务地址和访问密钥；
                需要工具时，请选择当前安装支持的 Agent。切换后请新建对话，旧历史保留。
              </span>
            </span>}
          </div>
          <p className="desc">{runtime === 'api' ? '直接连接模型服务，无需安装工具；请在「对话与写作」填写服务信息'
            : runtime === 'openclaw' ? '请在「对话与写作」填写 OpenClaw 使用的模型、服务地址和访问密钥，保存后同步到服务'
              : '连接方式由运行环境管理，无需另选'}</p>

          {selected && !selected.installed && (
            <p className="desc" role="status">未检测到 {labelFor(selected)}。请让管理员在运行工作台的电脑上安装并重启服务。原有配置未删除。</p>
          )}
          {runtime !== settings?.runtime && <p className="desc">当前为配置预览；请先「保存运行环境」，再保存服务连接配置。旧对话不迁移。</p>}
        </div>
      </div>
      {runtime !== 'openclaw' && runtime !== 'api' && (
        <details className="settings-advanced" open={runtime === 'codex'}>
          <summary>模型与文件权限</summary>
          <div className="settings-field">
            <label className="settings-field-label" htmlFor="harness-model">指定模型</label>
            <div className="settings-field-body">
              {(runtime === 'dsh' || runtime === 'codex' || runtime === 'opencode') && (
                <div className="settings-native-models">
                  <SettingsSelect label="原生模型" value={model} disabled={settingsLoading || busy || settings?.locked}
                    options={[
                      { value: '', label: '使用原生默认模型' },
                      ...nativeModels.map(item => ({ value: item.id,
                        label: `${item.label}${item.default ? '（原生默认）' : ''}` })),
                      ...(model && !nativeModels.some(item => item.id === model)
                        ? [{ value: model, label: `${model}（当前 / 自定义）` }] : []),
                    ]} onChange={setModel} />
                  <button className="btn btn-sm" disabled={settingsLoading || modelLoading || busy || !selected?.installed}
                    onClick={() => void pullModels()}>{modelLoading ? '读取中…' : '拉取模型'}</button>
                </div>
              )}
              <input id="harness-model" className="mock" value={model} disabled={settingsLoading || busy || settings?.locked} maxLength={240}
                onChange={event => setModel(event.target.value)}
                placeholder={runtime === 'codex' ? '留空使用 Codex 原生配置' : '服务商/模型，留空使用默认配置'} />
              {managedDsh ? <p className="desc">请在「对话与写作」配置主模型，或接入本机对话工具。</p>
                : <p className="desc">可选择或手填模型。留空时使用该工具的默认模型。</p>}
              {modelNote && <p className="desc" role="status" style={{ overflowWrap: 'anywhere' }}>{modelNote}</p>}
            </div>
          </div>
          {(runtime === 'dsh' || runtime === 'codex') && (
            <div className="settings-field">
              <span className="settings-field-label">{runtime === 'dsh' ? 'DSH 沙箱' : 'Codex 沙箱'}</span>
              <div className="settings-field-body">
                <SettingsSelect label={runtime === 'dsh' ? 'DSH 沙箱' : 'Codex 沙箱'}
                  value={sandbox} disabled={settingsLoading || busy || settings?.locked}
                  options={[
                    { value: 'workspace-write', label: '项目工作区写入' },
                    { value: 'read-only', label: '只读' },
                  ]}
                  onChange={setSandbox} />
                <p className="desc">只读模式可查看文件，写入模式允许修改项目内的文件。</p>
              </div>
            </div>
          )}
          {runtime === 'codex' && (
            <div className="settings-field">
              <label className="settings-field-label" htmlFor="codex-auto-approve">永久通过授权</label>
              <div className="settings-field-body">
                <button id="codex-auto-approve" type="button" role="switch"
                  aria-checked={autoApprove} aria-label="永久通过授权"
                  aria-describedby="codex-auto-approve-help" className="settings-permission-switch"
                  disabled={busy || settingsLoading || !settings || settings.locked}
                  onClick={() => setAutoApprove(previous => !previous)}>
                  <span className="settings-permission-switch__thumb" />
                </button>
                <p id="codex-auto-approve-help" className="desc">保存后持续生效，仅影响 SuperMarketing 的 Codex：
                  自动批准普通文件读取、搜索、Git 查看/拉取，以及项目工作区内的文件修改授权。
                  sudo、删除、系统修改、执行脚本及无法判断安全性的操作仍需确认。可随时关闭。</p>
              </div>
            </div>
          )}
          {managedDsh ? <p className="desc">网页版使用本机对话服务，权限由管理员管理。</p> : <>
            <p className="desc">请在所选工具中登录。对话中如需额外权限，请按提示确认。</p>
            <p className="desc">找到本机工具不代表模型已登录，请在新对话中发送一条消息验证。</p>
          </>}
        </details>
      )}
      {settings?.locked && !managedDsh && <p className="desc">当前运行环境由安装配置管理。需要切换时，请联系部署负责人。</p>}
      {note && <div className={`save-note${note.includes('失败') ? ' err' : ''}`} role="status">{note}</div>}
    </section>
  )
}
