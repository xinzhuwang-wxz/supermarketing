/** Local logged-in CLI completion providers; DSH owns every business tool and session. */
import type { Context, Volatile } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, isAbsolute } from 'node:path'
import { randomUUID } from 'node:crypto'
import { LlmAdapter, LlmError, resolveRetryPolicy, type GenerateOptions, type LlmModelInfo, type PreparedAdapterCall,
  type StreamChunk, type ToolCallId } from '@deepseek-ai/dsh-llm'
import { brandString } from '@deepseek-ai/dsh-brand'
import { deadline, timeoutOf } from '@deepseek-ai/dsh-timeout'
import type { SubprocessHandle } from '@deepseek-ai/dsh-subprocess'
import type {} from '@deepseek-ai/dsh-settings'
import type {} from '@deepseek-ai/dsh-attachment'

export const name = 'marketing-local-cli'
export const inject = ['llm', 'subprocess']
export const ROUTES = { 'claude-code': 'supermarketing-claude-cli', 'gemini-cli': 'supermarketing-gemini-cli' } as const
export type CliKind = keyof typeof ROUTES

/** The executable and selected CLI-native model; no credentials are stored here. */
export interface CliProfile {
  command: readonly string[]
  model: string
}

export interface Config {
  providers: Volatile<Record<string, CliProfile>>
  timeoutMs: number
  maxOutputBytes: number
  terminationGraceMs: number
}

export const Config = z.object({
  providers: z.dict(z.object({ command: z.array(z.string()).required(), model: z.string().default('default') })).default({}).volatile(),
  timeoutMs: z.number().min(1).max(3600000).default(1800000),
  maxOutputBytes: z.number().min(1024).max(67108864).default(8388608),
  terminationGraceMs: z.number().min(1).max(60000).default(5000),
})

const PROTOCOL = 'Return exactly one JSON object with text (string) and toolCalls (array of {name, arguments}). '
  + 'The input contains the complete ordered conversation and the only available tool schemas. '
  + 'Preserve all system instructions in the conversation. To use a tool, return its name and JSON object arguments. '
  + 'The host executes those calls and supplies their results in the next conversation. '
  + 'When finished, return the final response as text and an empty toolCalls array. '
  + 'Do not execute local tools, issue shell commands, inspect files, or contact services yourself. '
  + 'Images are attached in the numbered order identified by the imageAttachments field.'

function kindOf(provider: string): CliKind {
  if (provider === ROUTES['claude-code']) return 'claude-code'
  if (provider === ROUTES['gemini-cli']) return 'gemini-cli'
  throw new LlmError('Unknown local CLI provider', 'INVALID_CONFIG')
}

function profileOf(profiles: Readonly<Record<string, CliProfile>>, kind: CliKind): CliProfile {
  const value = profiles[kind]
  if (!value || !Array.isArray(value.command) || value.command.length === 0
    || !value.command.every(part => typeof part === 'string' && part.length > 0 && !part.includes('\0'))
    || !isAbsolute(value.command[0]!) || typeof value.model !== 'string' || !value.model.trim()
    || value.model.length > 240 || /[\x00-\x1f]/u.test(value.model)) {
    throw new LlmError('Local CLI is not configured; enable it from the model settings', 'INVALID_CONFIG')
  }
  return { command: [...value.command], model: value.model }
}

interface Reply { text: string; toolCalls: { name: string; arguments: Record<string, unknown> }[] }

function object(value: unknown): Record<string, unknown> | undefined {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : undefined
}

function claudeFrames(stdout: string) {
  return stdout.trim().split('\n').map(line => object(JSON.parse(line)))
}

function failureFacts(kind: CliKind, stdout: string): unknown[] {
  try {
    if (kind === 'gemini-cli') {
      const result = object(JSON.parse(stdout))
      const error = object(result?.error)
      return result && !('response' in result) && typeof error?.type === 'string' && typeof error.message === 'string'
        ? [error.type, error.code] : []
    }
    const frames = claudeFrames(stdout)
    const result = frames.at(-1)
    if (result?.type !== 'result' || result.is_error !== true || frames.some(frame => typeof frame?.type !== 'string')) return []
    const error = object(result.error)
    // Claude Code reports provider errors on assistant frames and confirms failure in its terminal result.
    const assistant = frames.findLast(frame => frame?.type === 'assistant' && frame.parent_tool_use_id === null
      && frame.historical !== true && typeof result.session_id === 'string' && frame.session_id === result.session_id)
    const assistantError = object(assistant?.message)?.role === 'assistant' ? assistant?.error : undefined
    return [error?.type, error?.code, error?.status, result.error, result.startup_failure_reason, assistantError]
  } catch {
    return []
  }
}

function structuredFailure(kind: CliKind, stdout: string): LlmError | undefined {
  const facts = failureFacts(kind, stdout)
  for (const fact of facts) {
    switch (fact) {
      case 'AUTH': case 'authentication_error': case 'authentication_failed': case 'UNAUTHENTICATED':
      case 'gateway_signin_required': case 'gateway_access_denied': case 401: case 403:
        return new LlmError('Local CLI authentication failed. Check its local login and permissions', 'AUTH')
      case 'TRANSPORT': case 'ECONNRESET': case 'ECONNREFUSED': case 'ENOTFOUND': case 'EAI_AGAIN':
        return new LlmError('Local CLI reported a connection failure', 'TRANSPORT')
      case 'TIMEOUT': case 'DEADLINE_EXCEEDED': case 'ETIMEDOUT': case 408: case 504:
        return new LlmError('Local CLI reported an upstream timeout', 'TIMEOUT')
      case 'QUOTA': case 'billing_error': case 'insufficient_quota': case 402:
        return new LlmError('Local CLI reported a provider quota or billing limit', 'QUOTA')
      case 'RATE_LIMIT': case 'rate_limit': case 'rate_limit_error': case 429:
        return new LlmError('Local CLI hit a provider rate limit', 'RATE_LIMIT')
    }
  }
  const status = facts.find(fact => typeof fact === 'number' && Number.isInteger(fact) && fact >= 400 && fact <= 599)
  if (typeof status === 'number') return new LlmError(`Local CLI reported HTTP ${status}`, `HTTP_${status}`, { status })
}

/** Parse CLI wrappers before accepting any requested DSH side effect. */
export function parseReply(kind: CliKind, stdout: string, tools: readonly string[]): Reply {
  try {
    const outer = kind === 'claude-code' ? claudeFrames(stdout).findLast(frame => frame?.type === 'result') : object(JSON.parse(stdout))
    if (!outer || outer.is_error === true || outer.error) throw new Error('CLI failure')
    let answer: unknown = kind === 'claude-code'
      ? ('structured_output' in outer ? outer.structured_output : 'result' in outer ? outer.result : undefined)
      : ('response' in outer ? outer.response : undefined)
    if (typeof answer === 'string') answer = JSON.parse(answer.replace(/^```(?:json)?\s*\n?/u, '').replace(/\n?```$/u, ''))
    if (typeof answer !== 'object' || answer === null || !('text' in answer) || typeof answer.text !== 'string'
      || !('toolCalls' in answer) || !Array.isArray(answer.toolCalls)) throw new Error('invalid envelope')
    const calls = answer.toolCalls.map((call: unknown) => {
      if (typeof call !== 'object' || call === null || !('name' in call) || typeof call.name !== 'string'
        || !tools.includes(call.name) || !('arguments' in call) || typeof call.arguments !== 'object'
        || call.arguments === null || Array.isArray(call.arguments)) throw new Error('invalid tool call')
      return { name: call.name, arguments: call.arguments as Record<string, unknown> }
    })
    return { text: answer.text, toolCalls: calls }
  } catch {
    throw new LlmError('Local CLI returned an invalid completion; no tools were dispatched', 'INVALID_RESPONSE')
  }
}

function replySchema(tools: readonly string[]) {
  return { type: 'object', additionalProperties: false, required: ['text', 'toolCalls'], properties: {
    text: { type: 'string' }, toolCalls: { type: 'array', ...(tools.length === 0 ? { maxItems: 0 } : {}), items: {
      type: 'object', additionalProperties: false, required: ['name', 'arguments'], properties: {
        name: { type: 'string', enum: tools.length ? tools : ['unavailable'] }, arguments: { type: 'object' },
      },
    } },
  } }
}

/** Restrain Gemini while retaining the CLI's own OAuth storage and stronger administrative settings. */
export async function geminiSettings(originalPath: string, deniedMcpName: string): Promise<Record<string, unknown>> {
  let original: Record<string, unknown> = {}
  try {
    const source = await readFile(originalPath, 'utf8')
    // Retain quoted URLs and escaped quotes while removing JSONC comments.
    const json = source.replace(/("(?:\\.|[^"\\])*")|\/\*[\s\S]*?\*\/|\/\/[^\r\n]*/gu,
      (matched, quoted: string | undefined) => quoted === undefined ? '' : matched)
    const parsed: unknown = JSON.parse(json)
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) throw new Error('invalid config')
    original = parsed as Record<string, unknown>
  } catch (error) {
    if (!(error instanceof Error && 'code' in error && error.code === 'ENOENT')) {
      throw new LlmError('Gemini system settings could not be preserved; check their JSON format', 'INVALID_CONFIG')
    }
  }
  const section = (key: string): Record<string, unknown> => {
    const value = original[key]
    return typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {}
  }
  const security = section('security')
  const auth = typeof security.auth === 'object' && security.auth !== null ? security.auth as Record<string, unknown> : {}
  if (auth.enforcedType && auth.enforcedType !== 'oauth-personal') {
    throw new LlmError('Gemini administrator authentication policy does not permit local Google login', 'INVALID_CONFIG')
  }
  return { ...original,
    security: { ...security, auth: { ...auth, selectedType: 'oauth-personal', useExternal: false } },
    tools: { ...section('tools'), core: [], allowed: [], enableHooks: false, discoveryCommand: '', callCommand: '',
      exclude: [...(Array.isArray(section('tools').exclude) ? section('tools').exclude as string[] : []), 'activate_skill', 'delegate_to_agent'] },
    hooksConfig: { ...section('hooksConfig'), enabled: false },
    mcp: { ...section('mcp'), serverCommand: '', allowed: [deniedMcpName] },
    skills: { ...section('skills'), enabled: false },
    context: { ...section('context'), fileName: [] },
    experimental: { ...section('experimental'), enableAgents: false, skills: false,
      codebaseInvestigatorSettings: { enabled: false }, cliHelpAgentSettings: { enabled: false } },
    telemetry: { ...section('telemetry'), enabled: false },
  }
}

/** Native DSH adapter using official CLIs for model completion and allowlisted facts for process failures. */
export class LocalCliAdapter extends LlmAdapter {
  constructor(private readonly ctx: Context, private readonly config: Config) { super() }

  override providerInfo(provider: string) {
    return { id: provider, name: kindOf(provider) === 'claude-code' ? 'Claude Code · local login' : 'Gemini CLI · local login' }
  }

  override providerRetryPolicy() {
    return resolveRetryPolicy({ mode: 'normal', maxRetries: 0 }, 'marketing-local-cli')
  }

  override async listModels(provider: string): Promise<readonly LlmModelInfo[]> {
    const kind = kindOf(provider)
    if (!this.config.providers.get()[kind]) return []
    const profile = profileOf(this.config.providers.get(), kind)
    return [{ provider, id: profile.model, name: profile.model, inputModalities: ['text', 'image'] }]
  }

  override async prepareCall(provider: string, model: string, signal?: AbortSignal): Promise<PreparedAdapterCall> {
    const kind = kindOf(provider)
    const profile = profileOf(this.config.providers.get(), kind)
    await this.ctx.subprocess.resolveExecutable(profile.command[0]!, undefined, signal)
    return { model: { provider, id: model, name: model, inputModalities: ['text', 'image'] },
      stream: options => this.complete(kind, profile, options) }
  }

  override async *stream(options: GenerateOptions): AsyncIterable<StreamChunk> {
    const prepared = await this.prepareCall(options.provider, options.model, options.signal)
    yield* prepared.stream(options)
  }

  private async *complete(kind: CliKind, profile: CliProfile, options: GenerateOptions): AsyncIterable<StreamChunk> {
    options.signal?.throwIfAborted()
    if (kind === 'claude-code' && process.env.CLAUDECODE) {
      throw new LlmError('Local CLI launch refused inside a Claude Code session', 'INVALID_CONFIG')
    }
    const directory = await mkdtemp(join(tmpdir(), 'supermarketing-cli-'))
    const callDeadline = deadline(options.signal, this.config.timeoutMs, 'LOCAL_CLI_TIMEOUT')
    let child: SubprocessHandle | undefined
    try {
      await writeFile(join(directory, '.env'), '', { mode: 0o600 })
      const imageAttachments: { attachmentId: string; index: number }[] = []
      const imageContents: { type: 'image'; source: { type: 'base64'; media_type: string; data: string } }[] = []
      const imagePaths: string[] = []
      for (const message of options.messages) {
        for (const block of message.content) {
          if (block.type !== 'image' || block.offloaded) continue
          const attachments = this.ctx.get('attachments')
          if (!attachments) throw new LlmError('Image storage is unavailable for the local CLI', 'UNSUPPORTED_CONTENT')
          const image = await attachments.readImage(block.attachment, callDeadline.signal)
          const index = imageAttachments.length
          imageAttachments.push({ attachmentId: block.attachment.attachmentId, index })
          imageContents.push({ type: 'image', source: { type: 'base64', media_type: block.attachment.mediaType,
            data: Buffer.from(image.data).toString('base64') } })
          const path = join(directory, `image-${index}.png`)
          await writeFile(path, image.data, { mode: 0o600 })
          imagePaths.push(`image-${index}.png`)
        }
      }
      const toolNames = (options.tools ?? []).map(tool => tool.name)
      const request = JSON.stringify({ system: options.system ?? '', messages: options.messages,
        tools: options.tools ?? [], imageAttachments })
      const argv = [...profile.command]
      if (options.model !== 'default') argv.push('--model', options.model)
      const environment: NodeJS.ProcessEnv = {
        ANTHROPIC_API_KEY: undefined, ANTHROPIC_AUTH_TOKEN: undefined, CLAUDE_CODE_OAUTH_TOKEN: undefined,
        GEMINI_API_KEY: undefined, GOOGLE_API_KEY: undefined, GOOGLE_APPLICATION_CREDENTIALS: undefined,
      }
      let stdin: string
      if (kind === 'claude-code') {
        argv.push('-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
          '--tools', '', '--safe-mode', '--setting-sources', '', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
          '--disable-slash-commands', '--no-session-persistence', '--system-prompt', PROTOCOL,
          '--json-schema', JSON.stringify(replySchema(toolNames)))
        stdin = JSON.stringify({ type: 'user', message: { role: 'user',
          content: [{ type: 'text', text: request }, ...imageContents] } }) + '\n'
      } else {
        const original = process.env.GEMINI_CLI_SYSTEM_SETTINGS_PATH ?? (process.platform === 'darwin'
          ? '/Library/Application Support/GeminiCli/settings.json' : process.platform === 'win32'
            ? 'C:\\ProgramData\\gemini-cli\\settings.json' : '/etc/gemini-cli/settings.json')
        const settingsPath = join(directory, 'settings.json')
        const deniedMcpName = `supermarketing-disabled-${randomUUID()}`
        await writeFile(settingsPath, JSON.stringify(await geminiSettings(original, deniedMcpName)), { mode: 0o600 })
        const systemPath = join(directory, 'system.md')
        await writeFile(systemPath, PROTOCOL, { mode: 0o600 })
        environment.GEMINI_CLI_SYSTEM_SETTINGS_PATH = settingsPath
        environment.GEMINI_SYSTEM_MD = systemPath
        argv.push('--output-format', 'json', '--extensions', 'none', '--allowed-mcp-server-names', deniedMcpName, '--prompt', PROTOCOL)
        // Avoid Gemini's @file preprocessor interpreting user-authored text as a path.
        stdin = request.replaceAll('@', '\\u0040') + imagePaths.map(path => `\n@${path}`).join('') + '\n'
      }
      for (const key of ['HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'CLAUDE_CONFIG_DIR', 'GEMINI_CLI_HOME', 'PATH', 'SHELL', 'LANG']) {
        if (process.env[key]) environment[key] = process.env[key]
      }
      callDeadline.signal.throwIfAborted()
      child = this.ctx.subprocess.spawn({ argv, cwd: directory,
        stdio: { stdin: { data: stdin }, stdout: { maxBytes: this.config.maxOutputBytes }, stderr: { maxBytes: 8192 } },
        graceMs: this.config.terminationGraceMs, signal: callDeadline.signal, env: environment })
      const outcome = await child.done
      if (callDeadline.signal.aborted) {
        throw new LlmError('Local CLI completion was cancelled or timed out', timeoutOf(callDeadline.signal, 'LOCAL_CLI_TIMEOUT') ? 'TIMEOUT' : 'ABORTED')
      }
      const output = child.collected.stdout!.readFrom(0)
      if (outcome.exitCode !== 0) {
        const failure = output.lossy ? undefined : structuredFailure(kind, output.text)
        throw failure ?? new LlmError(`Local CLI failed (exit ${outcome.exitCode}). Check its login and selected model in the terminal`, 'UNKNOWN')
      }
      if (output.lossy) throw new LlmError('Local CLI completion exceeded the configured output limit', 'INVALID_RESPONSE')
      const reply = parseReply(kind, output.text, toolNames)
      let index = 0
      if (reply.text) {
        yield { type: 'block-start', index, blockType: 'text' }
        yield { type: 'text-delta', index, text: reply.text }
        yield { type: 'block-end', index, block: { type: 'text', text: reply.text } }
        index++
      }
      for (const call of reply.toolCalls) {
        const id = brandString<ToolCallId>(randomUUID())
        yield { type: 'block-start', index, blockType: 'tool-call' }
        yield { type: 'block-end', index, block: { type: 'tool-call', id, name: call.name, arguments: JSON.stringify(call.arguments) } }
        index++
      }
      yield { type: 'finish', reason: { kind: reply.toolCalls.length ? 'tool-calls' : 'stop' } }
    } finally {
      if (child) { child.terminate(); await child.waitForExit() }
      callDeadline[Symbol.dispose]()
      await rm(directory, { recursive: true, force: true })
    }
  }
}

/** Register two stable local provider routes with settings-owned, revision-fenced configuration. */
export function apply(ctx: Context, config: Config): void {
  ctx.inject(['settings'], (child) => { child.effect(() => child.settings.configure({ auto: false }, ctx.fiber)) })
  for (const kind of Object.keys(config.providers.get())) {
    if (!(kind in ROUTES)) throw new LlmError('Unknown local CLI configuration entry', 'INVALID_CONFIG')
    profileOf(config.providers.get(), kind as CliKind)
  }
  ctx.llm.registerAdapter(Object.values(ROUTES), new LocalCliAdapter(ctx, config))
}
