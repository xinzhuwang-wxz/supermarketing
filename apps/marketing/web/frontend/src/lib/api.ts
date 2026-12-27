// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { parsePersonas } from './personas';
import { pendingCommandKey, readPendingCommand, storePendingCommand } from './pendingCommand';

function getBasePath(): string {
  const path = window.location.pathname;
  const cleaned = path.replace(/\/index\.html$/, '').replace(/\/$/, '');
  return cleaned;
}

const BASE = getBasePath();
const bindingChangeEvent = 'marketing-account-binding-changed';
const bindingChangeKey = 'sm_account_binding_changed';
const selectionChangeEvent = 'marketing-account-selected';
const selectionChangeKey = 'sm_account_selection_changed';

const directoryChangeEvent = 'marketing-account-directory-changed';
const directoryChangeKey = 'sm_account_directory_changed';

/** Labels may change without a selection or permission change. Keep names out of browser broadcasts. */
export function notifyAccountDirectoryChange(commandId: string) {
  window.dispatchEvent(new Event(directoryChangeEvent));
  try { localStorage.setItem(directoryChangeKey, commandId); } catch { /* Same-tab refresh still works. */ }
}

export function onAccountDirectoryChange(listener: () => void, includeSameTab = true) {
  const otherTab = (event: StorageEvent) => {
    if (event.key === directoryChangeKey && event.newValue) listener();
  };
  if (includeSameTab) window.addEventListener(directoryChangeEvent, listener);
  window.addEventListener('storage', otherTab);
  return () => {
    window.removeEventListener(directoryChangeEvent, listener);
    window.removeEventListener('storage', otherTab);
  };
}

/** Refresh account-scoped data after a confirmed selection in this tab or another tab. */
export function onAccountSelectionChange(listener: () => void, includeSameTab = true) {
  const otherTab = (event: StorageEvent) => {
    if (event.key === selectionChangeKey && event.newValue) listener();
  };
  if (includeSameTab) window.addEventListener(selectionChangeEvent, listener);
  window.addEventListener('storage', otherTab);
  return () => {
    window.removeEventListener(selectionChangeEvent, listener);
    window.removeEventListener('storage', otherTab);
  };
}

export function onAccountBindingChange(listener: (accountId: string) => void, includeSameTab = true) {
  const sameTab = (event: Event) => listener((event as CustomEvent<string>).detail);
  const otherTab = (event: StorageEvent) => {
    if (event.key === bindingChangeKey && event.newValue) listener(event.newValue.split(':', 1)[0]);
  };
  if (includeSameTab) window.addEventListener(bindingChangeEvent, sameTab);
  window.addEventListener('storage', otherTab);
  return () => {
    window.removeEventListener(bindingChangeEvent, sameTab);
    window.removeEventListener('storage', otherTab);
  };
}

export function notifyAccountBindingChange(accountId: string, commandId: string) {
  window.dispatchEvent(new CustomEvent(bindingChangeEvent, { detail: accountId }));
  try {
    localStorage.setItem(bindingChangeKey, `${accountId}:${commandId}`);
  } catch {
    // The binding command already succeeded even if cross-tab storage is unavailable.
  }
}

export class ApiError extends Error {
  readonly status: number;

  readonly artState?: string;

  declare readonly detail?: unknown;

  declare readonly code?: unknown;

  constructor(message: string, status: number, artState?: string, detail?: unknown, code?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.artState = artState;
    // Raw validation input may be private. Keep machine fields available but out of serialized UI state.
    Object.defineProperties(this, { detail: { value: detail }, code: { value: code } });
  }
}

const formFields: Record<string, string> = {
  model: '模型', baseUrl: '服务地址', maxCalls: '调用次数', timeoutMs: '超时时间', provider: '服务商',
  title: '标题', body: '正文', tags: '话题', note: '备注', media: '素材', date: '日期', time: '时间',
  displayName: '账号名称', accountId: '经营账号', platform: '平台', url: '链接', opencliProfile: '浏览器配置',
  coverTitle: '封面短句', accent: '强调词', skill: '技能', style: '风格补充', name: '名称',
};

function validationMessage(issues: unknown[]): string {
  const messages = new Set<string>();
  for (const issue of issues) {
    if (!issue || typeof issue !== 'object' || !('loc' in issue) || !Array.isArray(issue.loc)) continue;
    const field = issue.loc.at(-1);
    const label = typeof field === 'string' && Object.hasOwn(formFields, field) ? formFields[field] : '输入内容';
    const context = 'ctx' in issue ? issue.ctx : undefined;
    if ('type' in issue && issue.type === 'missing') messages.add(`请填写${label}`);
    else if (context && typeof context === 'object' && 'max_length' in context && typeof context.max_length === 'number') {
      messages.add(`${label}最多允许 ${context.max_length} ${field === 'media' ? '项' : '个字符'}`);
    } else messages.add(`请检查${label}的格式`);
  }
  return [...messages].slice(0, 3).join('。') || '请检查填写的内容后重试';
}

/** Apply only to error messages, never to a successful response, model output or form content. */
export function serviceMessage(value: unknown, fallback: string) {
  if (typeof value !== 'string') return fallback;
  const text = value.trim();
  if (!text || text.length > 240 || !/\p{Script=Han}/u.test(text)) return fallback;
  if (/[<>\n\r{}]|\[object Object\]|\b(?:Traceback|Exception|Error|HTTP|localhost)\b|\b\w+Error:/i.test(text)) return fallback;
  if (/https?:\/\/|[a-z]:[\\/]|\/[\w.-]+\/|\b\S+\.(?:tsx?|py|jsx?|sqlite3?|log)\b|\.env\b/i.test(text)) return fallback;
  if (/\b(?:Bearer|password|authorization|api[_-]?key)\s*[:= ]|\b(?:sk-|ghp_)\S+|[a-z0-9_-]{32,}/i.test(text)) return fallback;
  if (/\b(?:body|query|path)\.[a-z]|\b[a-z]+(?:[A-Z][a-z]+)+(?:Id|Key|Name|At)?\s*[:=]|\b[a-z]+_\w+/.test(text)) return fallback;
  if (/\b(?:baseUrl|bindingGeneration|accountId|requestId|flowId|operationId|status_code|ValidationError)\b/.test(text)) return fallback;
  if (/\b(?:npm|pnpm|pip|supermarketing|python3?|sudo)\s+[a-z-]|\/[\w-]+\.(?:json|yaml|toml|conf|txt)\b/i.test(text)) return fallback;
  return text;
}

function failureMessage(status: number, write: boolean) {
  if (write && (!status || status === 408 || status >= 500)) return '提交结果尚未确认，请先核对原记录，避免重复提交';
  if (status === 401 || status === 403) return '请核对当前账号和访问权限后再试';
  if (status === 404) return '找不到这条记录，请刷新列表后重新打开';
  if (status === 409 || status === 412) return '记录已有变化，请重新读取后核对';
  if (status === 400 || status === 422) return '请检查填写的内容后再试';
  if (status === 429) return '操作过于频繁，请稍后再试';
  return '服务暂时无法响应，请检查连接后重试';
}

export async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const write = !['GET', 'HEAD', 'OPTIONS'].includes((options?.method || 'GET').toUpperCase());
  let res: Response;
  try {
    res = await fetch(`${BASE}${url}`, { cache: 'no-store', ...options });
  } catch (error) {
    if (error instanceof Error && error.name === 'TimeoutError') {
      throw new DOMException(write ? failureMessage(408, true) : '连接超时，请检查网络后重试', 'TimeoutError');
    }
    if (options?.signal?.aborted || !(error instanceof TypeError)) throw error;
    throw new TypeError(failureMessage(0, write), { cause: error });
  }
  if (!res.ok) {
    let payload;
    try {
      payload = await res.json();
    } catch { /* A proxy may return a non-JSON response. */ }
    const detail = payload?.detail ?? payload?.message;
    const reason = Array.isArray(detail) && res.status < 500 ? validationMessage(detail)
      : typeof detail === 'string' ? detail : detail?.message;
    const fallback = failureMessage(res.status, write);
    const message = serviceMessage(reason, fallback);
    throw new ApiError(message, res.status, res.headers?.get?.('X-Art-State') ?? undefined,
      detail, payload?.code ?? detail?.code);
  }
  if (options?.method === 'POST' && /^\/api\/operating-accounts\/(?:[^/]+\/select|clear-selection)$/.test(url)) {
    window.dispatchEvent(new Event(selectionChangeEvent));
    try {
      localStorage.setItem(selectionChangeKey, crypto.randomUUID());
    } catch {
      // The selection is already confirmed when cross-tab storage is unavailable.
    }
  }
  try {
    return await res.json() as T;
  } catch (error) {
    if (options?.signal?.aborted) throw error;
    const message = failureMessage(0, write);
    if (error instanceof SyntaxError) throw new SyntaxError(message, { cause: error });
    if (error instanceof TypeError) throw new TypeError(message, { cause: error });
    throw error;
  }
}

export interface StatusResponse {
  gateway: boolean;
  transport?: string;
  runtime?: string;
  skills: SkillItem[];
  personas: PersonaItem[];
}

export interface HarnessSettingsResponse {
  runtime: string;
  models: Record<string, string>;
  sandbox: string;
  codex_auto_approve: boolean;
  locked: boolean;
  agents: { id: string; label: string; protocol: string; installed: boolean; install_hint: string }[];
}

export interface DshToolBudgetLimits { maxCalls: number; timeoutMs: number }
export interface DshToolBudgetStatus {
  verification?: 'unknown' | 'unsafe' | 'blocked';
  issue?: string;
  configured: DshToolBudgetLimits | null;
  active: DshToolBudgetLimits | null;
  locked: boolean;
  restartRequired: boolean;
}
export function fetchDshToolBudget(): Promise<DshToolBudgetStatus> {
  return request('/api/settings/dsh/tool-budget');
}
export function saveDshToolBudget(limits: DshToolBudgetLimits | null): Promise<DshToolBudgetStatus> {
  return request('/api/settings/dsh/tool-budget', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(limits ? { enabled: true, ...limits } : { enabled: false }),
  });
}

export function fetchHarnessSettings(): Promise<HarnessSettingsResponse> {
  return request('/api/settings/harness');
}

export interface HarnessModel {
  id: string;
  label: string;
  default: boolean;
}

export function fetchHarnessModels(runtime: string): Promise<{ runtime: string; models: HarnessModel[] }> {
  return request(`/api/settings/harness/models/${encodeURIComponent(runtime)}`, { method: 'POST' });
}

export function saveHarnessSettings(runtime: string, model: string, sandbox: string, codexAutoApprove?: boolean): Promise<HarnessSettingsResponse> {
  return request('/api/settings/harness', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ runtime, model, sandbox, codex_auto_approve: codexAutoApprove }),
  });
}

export interface PersonaItem {
  name: string;
  description: string;
}

export interface PersonaDetail {
  name: string;
  content: string;
}

export interface SkillItem {
  name: string;
  description: string;
  layer: string;
  needsApi: boolean;
  apiConfigured: boolean;
}

export interface ApiKeySpec {
  env: string;
  label: string;
  required: boolean;
  secret: boolean;
  configured: boolean;
  masked: string;   // 脱敏值或非 secret 明文
  choices: string[];
}

export interface ApiProviderSpec {
  id: string;
  name: string;
  keys: ApiKeySpec[];
}

export interface ApiSpec {
  label: string;
  settings: ApiKeySpec[];
  providers: ApiProviderSpec[];
}

export interface SkillDetail {
  name: string;
  layer: string;
  description: string;
  body: string;
  needsApi: boolean;
  apiConfigured: boolean;
  apiSpec: ApiSpec | null;
}

export type FileKind = 'text' | 'image' | 'video' | 'audio' | 'binary';

/** 顶层项目目录的 .easel.json 展示头（供内容库富展示）。 */
export interface OutputMeta {
  title?: string;
  summary?: string;
  platform?: string;
  kind?: string;             // article|xhs-note|video|cards|poster|audio|other
  status?: string;           // draft|ready|published
  tags?: string[];
  cover?: string;            // outputs 下相对路径（后端已解析存在性）
  deliverables?: string[];   // 成品文件名（项目根相对）
  deliverablePaths?: string[];  // 成品的 outputs 相对路径（后端已解析存在性）
}

/** 产物树节点：文件或目录（目录带 children，可无限嵌套点开）。 */
export interface OutputNode {
  deleteRevision?: string;
  hiddenEntries?: number;
  tags?: string[];
  name: string;
  type: 'dir' | 'file';
  path: string;              // outputs 下的相对路径，如 "short-drama/监控诡影/episodes/ep01"
  mtime?: number;
  kind?: FileKind;           // 仅 file
  size?: number;             // 仅 file
  children?: OutputNode[];   // 仅 dir
  fileCount?: number;        // 仅 dir：递归文件数
  meta?: OutputMeta;         // 仅顶层项目 dir
}

export interface OutputContent {
  path: string;
  content: string;
  kind: FileKind;
  isBinary: boolean;
}

export type GenerationSelection = { skill?: string; expectedDigest?: string; retryTurnId?: string }

export interface SkillResponse {
  response: string;
  generationTurnId?: string;
  sessionKey?: string;
}

export interface ProfileBuildResponse {
  created: boolean;
  name: string;
  async?: boolean;
  status?: string;
  log?: string;
}

export interface ProfileBuildStatus {
  buildId?: string;
  state: 'running' | 'done' | 'failed' | 'unknown';
  source?: 'form';
  log: string;
}

export function fetchStatus(): Promise<StatusResponse> {
  return request<StatusResponse>('/api/status');
}

export function fetchPersonas(): Promise<PersonaItem[]> {
  return request<unknown>('/api/personas').then(parsePersonas);
}

export function fetchPersonaDetail(name: string): Promise<PersonaDetail> {
  return request<PersonaDetail>(`/api/persona/${encodeURIComponent(name)}`);
}

export interface PersonaFile {
  filename: string;
  revision: string;
  content: string;
}

export function fetchPersonaFiles(name: string): Promise<{ name: string; files: PersonaFile[] }> {
  return request(`/api/persona/${encodeURIComponent(name)}/files`);
}

export function savePersonaFile(name: string, filename: string, content: string, expectedRevision: string): Promise<{ ok: boolean; revision: string }> {
  return request(`/api/persona/${encodeURIComponent(name)}/file`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename, content, expectedRevision }),
  });
}

export function deletePersona(name: string, files: PersonaFile[]): Promise<{ ok: boolean; deleted: string }> {
  const expectedRevisions = Object.fromEntries(files.map(file => [file.filename, file.revision]));
  return request(`/api/persona/${encodeURIComponent(name)}?conditional=true`, {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ expectedRevisions }),
  });
}

// ---- 热点雷达 ----
import { parseTrends, parseTrendSources, parseTrendManagement } from './trendValidation';

async function trendRequest(url: string, options: RequestInit = {}, timeout = 10000): Promise<unknown> {
  try {
    const response = await fetch(`${BASE}${url}`, { cache: 'no-store', ...options, signal: AbortSignal.timeout(timeout) });
    if (!response.body) throw new Error('热点接口未返回数据。');
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let size = 0;
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > 4 * 1024 * 1024) { await reader.cancel(); throw new Error('热点接口响应过大，已停止加载。'); }
        chunks.push(value);
      }
    } finally { reader.releaseLock(); }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    let data: unknown;
    try {
      const raw = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
      let depth = 0, quoted = false, escaped = false;
      for (const char of raw) {
        if (quoted) {
          if (escaped) escaped = false;
          else if (char === '\\') escaped = true;
          else if (char === '"') quoted = false;
        } else if (char === '"') quoted = true;
        else if (char === '{' || char === '[') { if (++depth > 24) throw new Error(); }
        else if (char === '}' || char === ']') depth--;
      }
      data = JSON.parse(raw);
    } catch { throw new Error('热点接口响应格式异常，请稍后重试。'); }
    if (!response.ok) {
      const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : null;
      const fallback = failureMessage(response.status, !!options.method && options.method !== 'GET');
      throw new ApiError(serviceMessage(detail, fallback), response.status);
    }
    return data;
  } catch (error: unknown) {
    if (error instanceof DOMException && ['TimeoutError', 'AbortError'].includes(error.name)) throw new Error('热点请求超时，请稍后重试。');
    throw error instanceof Error ? error : new Error('热点请求失败，请稍后重试。');
  }
}
export interface TrendItem {
  id: string; title: string; hot: string; url: string; published_at: string | null;
  heat: { value: number | null; text: string; unit: string };
}
export interface TrendGroup {
  platform: string; label: string; items: TrendItem[]; ok: boolean;
  status: 'fresh' | 'stale' | 'error'; stale: boolean; fetched_at: string | null;
  last_attempt_at: number; error: { code: string; message: string } | null;
}
export interface TrendSource {
  id: string; label: string; type: 'python' | 'http' | 'rss'; default: boolean; refresh_seconds: number;
}
export function fetchTrendSources() {
  return trendRequest('/api/trends/sources').then(parseTrendSources);
}
export function fetchTrends(platforms?: string, limit = 12) {
  return trendRequest(`/api/trends?limit=${limit}${platforms === undefined ? '' : `&platforms=${encodeURIComponent(platforms)}`}`, {}, 130000).then(parseTrends);
}
/** Write-only editor metadata returned for a valid custom trend source. */
export interface TrendSourceEdit {
  revision: string;
  refresh_seconds: number;
  endpoint_origin?: string;
  method?: 'GET' | 'POST';
  has_headers: boolean;
  has_body: boolean;
  script_replaceable?: boolean;
  script_name?: string;
}

export interface TrendManagedSource {
  id: string; label: string; type: TrendSource['type'] | 'unknown'; enabled: boolean; default: boolean; builtin: boolean;
  edit?: TrendSourceEdit;
}
export function fetchTrendManagement() {
  return trendRequest('/api/trends/manage').then(parseTrendManagement);
}
export async function updateTrendSource(value: Record<string, unknown>): Promise<{ id: string }> {
  const result = await trendRequest('/api/trends/manage', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }, 15000);
  if (!result || typeof result !== 'object' || !('ok' in result) || result.ok !== true || !('id' in result) || typeof result.id !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(result.id)) throw new Error('保存结果异常，请刷新数据源列表确认。');
  return { id: result.id };
}

// ---- 内容排期 ----
export interface PlanningLinks { accountId?: string; campaignId?: string; workId?: string }
export interface ScheduleItem extends PlanningLinks {
  timeZone?: string;
  scheduledUtc?: string;
  bindingGeneration?: number;
  operation_id?: string;
  ideaId?: string;
  id: string; title: string; date: string; platform: string;
  time: string; status: string; note: string;
  kind?: string;          // content（内容/发布）| event（平台活动/节日/特殊日期）
  url?: string;           // 已发布链接
  source?: string;        // manual | publish-page | chat | scheduler
  event_type?: string;    // event 专属：节日/电商/平台活动/行业
  end_date?: string;      // event 专属：活动区间结束日
  manuscriptId?: string;
  manuscriptVariantId?: string;
  manuscriptPublicationVariantId?: string;
  manuscriptRevision?: number | null;
  manuscriptReviewPassed?: boolean;
  manuscriptVersions?: {
    id: string; title: string; platform: string; accountId: string; revision: number;
    reviewed: boolean; status: 'draft' | 'published'; date: string; url?: string; editable: boolean;
  }[];
  manuscriptStatusEditable?: boolean;
  sourceBlock?: string;
  manualDraftKey?: string;
  manualDraft?: { platform: string; tags: string; media: string[] };
}
export type ScheduleInput = Omit<ScheduleItem, 'id'>;
export interface ScheduleContext {
  today?: string; window_days?: number; published_recent?: number;
  per_platform?: { platform: string; recent_count: number; last_date: string | null; days_since_last: number | null }[];
  upcoming_schedules?: ScheduleItem[];
  upcoming_events?: ScheduleItem[];
  suggestions?: string[];
}
export function fetchSchedule(includeManuscripts = false): Promise<ScheduleItem[]> {
  return request(includeManuscripts ? '/api/schedule?includeManuscripts=true' : '/api/schedule');
}
export function fetchScheduleHandoff(since: string, until: string, accountId = ''): Promise<{ markdown: string }> {
  const dates = new URLSearchParams({ since, until });
  if (accountId) dates.set('accountId', accountId);
  return request(`/api/schedule/handoff?${dates}`);
}
export function fetchScheduleContext(days = 14, accountId = ''): Promise<ScheduleContext> {
  const params = new URLSearchParams({ days: String(days) });
  if (accountId) params.set('accountId', accountId);
  return request(`/api/schedule/context?${params}`);
}
export function createSchedule(item: ScheduleInput): Promise<ScheduleItem> {
  return request('/api/schedule', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item),
  });
}
const pendingIdeaSchedules = new Map<string, string>();

/** Keep a receipt per idea, snapshot and slot. The calendar server serializes competing tabs. */
export async function createIdeaSchedule(idea: Idea, date: string, time: string, active: () => boolean, timeZone?: string): Promise<ScheduleItem> {
  const item = {
    ...(time && timeZone ? { timeZone } : {}),
    ideaId: idea.id, ideaRevision: idea.revision, bindingGeneration: idea.bindingGeneration, accountId: idea.accountId || '', campaignId: idea.campaignId || '',
    workId: idea.workId || '', title: idea.title, note: idea.note || '', date, time, platform: '', status: 'idea',
  };
  const key = await pendingCommandKey('sm_pending_idea_schedule', [BASE, item]);
  if (!active()) throw new Error('选题已关闭');
  const previous = pendingIdeaSchedules.get(key) ?? readPendingCommand(key);
  const requestId = previous || crypto.randomUUID();
  const forget = () => {
    if (pendingIdeaSchedules.get(key) === requestId) pendingIdeaSchedules.delete(key);
    if (readPendingCommand(key) === requestId) storePendingCommand(key, null);
  };
  const confirm = (row: ScheduleItem) => {
    if (!row?.id || row.ideaId !== item.ideaId || (row.accountId || '') !== item.accountId ||
        (row.campaignId || '') !== item.campaignId || (row.workId || '') !== item.workId) {
      throw new Error('排期回执与选题归属不一致，请在日历核对');
    }
    forget();
    return row;
  };
  if (previous) {
    const rows = await request<ScheduleItem[]>('/api/schedule?requestId=' + encodeURIComponent(previous));
    if (rows.length === 1) return confirm(rows[0]);
    if (rows.length !== 0) throw new Error('排期回执异常，请在日历核对');
    // An acknowledged deletion must not be undone by a lookup.
    forget();
    throw new ApiError('未查到原排期，可能已删除。请核对日历后再加入', 409);
  }
  pendingIdeaSchedules.set(key, requestId);
  storePendingCommand(key, requestId);
  try {
    return confirm(await request<ScheduleItem>('/api/schedule', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...item, requestId }),
    }));
  } catch (error) {
    if (error instanceof ApiError && error.status < 500 && error.status !== 408) { forget(); throw error; }
    throw new Error('暂时无法确认排期结果，请查回本次排期', { cause: error });
  }
}

/** Save the current manual publishing draft to the local calendar. */
export function saveManualPublishDraft(platform: string, item: {
  title: string; body: string; tags: string; media: string[]; date: string; accountId?: string;
  draftId?: string; draftRevision?: string; bindingGeneration?: number;
}): Promise<ScheduleItem> {
  return request(`/api/manual-publish/${encodeURIComponent(platform)}/draft`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item),
  });
}
export function recordManualPublication(platform: string, item: {
  title: string; body: string; date: string; url: string; reviewed: boolean; accountId?: string; bindingGeneration?: number;
}): Promise<ScheduleItem> {
  return request(`/api/manual-publish/${encodeURIComponent(platform)}/record`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item),
  });
}
export function updateSchedule(id: string, item: ScheduleInput, expectedSchedule?: ScheduleItem): Promise<ScheduleItem> {
  return request(`/api/schedule/${encodeURIComponent(id)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...item, expectedSchedule }),
  });
}
export function attachScheduleIdea(id: string, ideaId: string): Promise<ScheduleItem> {
  return request(`/api/schedule/${encodeURIComponent(id)}/source-idea`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ideaId }),
  });
}
export function deleteSchedule(id: string, expectedSchedule?: ScheduleItem): Promise<{ ok: boolean }> {
  const url = `/api/schedule/${encodeURIComponent(id)}`;
  if (!expectedSchedule) return request(url, { method: 'DELETE' });
  // Require the condition even if a proxy strips the DELETE body.
  return request(url + '?conditional=true', {
    method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ expectedSchedule }),
  });
}

// ---- 选题库 ----
export interface Idea extends PlanningLinks {
  chatSource?: import('./chatObject').Discussion;
  bindingGeneration?: number;
  revision: number;
  id: string; title: string; note: string; source: string; status: string; created: number;
  feedbackSource?: { reportId: string; publicationId: string; inputManifestSha256: string;
    workLink: string; windowStart: string; windowEnd: string };
}
export type IdeaInput = PlanningLinks & {
  fromDiscussion?: import('./chatObject').Discussion & { confirmed: true };
  bindingGeneration?: number; revision?: number; title: string; note?: string; source?: string; status?: string };
export function fetchIdeas(): Promise<Idea[]> { return request('/api/ideas'); }
const pendingIdeas = new Map<string, string>();
type IdeaAction = 'create' | 'update' | 'delete';
type IdeaReceipt = {
  requestId: string; accountId: string; bindingGeneration: number | null;
  state: 'missing' | 'incomplete' | 'applied' | 'deleted';
  action?: IdeaAction; id?: string; appliedRevision?: number; idea?: Idea; outsideCut?: boolean;
};

/** The first repeat is always a read. Keep the original key even when no record has arrived yet. */
async function ideaCommand<T>(action: IdeaAction, key: string, id: string, account: string,
  generation: number | undefined, send: (requestId: string) => Promise<T>, confirm: (receipt: IdeaReceipt) => T): Promise<T> {
  const saved = pendingIdeas.get(key) ?? readPendingCommand(key);
  const retry = saved?.startsWith('retry:');
  const requestId = (retry ? saved?.slice(6) : saved) || crypto.randomUUID();
  const remember = (value: string) => {
    pendingIdeas.set(key, value);
    storePendingCommand(key, value);
  };
  const forget = () => {
    const mine = (value?: string | null) => value === requestId || value === 'retry:' + requestId;
    if (mine(pendingIdeas.get(key))) pendingIdeas.delete(key);
    if (mine(readPendingCommand(key))) storePendingCommand(key, null);
  };
  if (saved && !retry) {
    const query = '?accountId=' + encodeURIComponent(account) +
      (generation === undefined ? '' : '&bindingGeneration=' + generation);
    let receipt: IdeaReceipt;
    try {
      receipt = await request<IdeaReceipt>('/api/ideas/requests/' + encodeURIComponent(requestId) + query);
    } catch (error) {
      if (error instanceof ApiError && [401, 403, 409].includes(error.status)) throw error;
      throw new Error('暂时查不到选题回执，请稍后再核对原操作。', { cause: error });
    }
    if (!receipt || receipt.requestId !== requestId || receipt.accountId !== account ||
        receipt.bindingGeneration !== (generation ?? null)) {
      throw new Error('回执与原操作或账号不符，请回到选题库核对。');
    }
    if (receipt.outsideCut) {
      throw new Error('该操作发生在当前恢复版本之后。请核对后续备份中的选题记录，原请求已停止重试。');
    }
    if (receipt.state === 'missing' || receipt.state === 'incomplete' && action === 'delete' &&
        receipt.action === action && receipt.id === id) {
      remember('retry:' + requestId);
      throw new Error('未查到已完成的操作。请核对选题库，确认后可用原编号重试。');
    }
    if (receipt.action !== action || !receipt.id || id && receipt.id !== id) {
      throw new Error('查回的内容与原选题不符，请核对选题库。');
    }
    if (action !== 'delete' && receipt.state === 'deleted') {
      forget();
      throw new ApiError('原选题已删除，未重新保存。', 409);
    }
    try {
      const result = confirm(receipt);
      forget();
      return result;
    } catch (error) {
      // A newer, confirmed revision moves the form to conflict resolution.
      if (error instanceof ApiError && error.status === 409) forget();
      throw error;
    }
  }
  remember(requestId);
  try {
    const result = await send(requestId);
    forget();
    return result;
  } catch (error) {
    if (error instanceof ApiError && error.status < 500 && error.status !== 408) {
      forget();
      throw error;
    }
    throw new Error('暂时无法确认结果。再次执行同一操作会先查回原选题。', { cause: error });
  }
}

async function saveIdea(id: string, item: IdeaInput) {
  const account = item.accountId?.trim() || '';
  const fields = [account, ...(item.bindingGeneration ? [item.bindingGeneration] : []),
    item.campaignId?.trim() || '', item.workId?.trim() || '', item.title.trim(), item.note || '',
    item.source || '', item.status || 'pending',
    ...(item.fromDiscussion ? [item.fromDiscussion.sessionId, item.fromDiscussion.turnId] : [])];
  // Keep existing creation tokens readable on the original local workspace after an upgrade.
  const key = await pendingCommandKey(id ? 'sm_pending_idea_update' : 'sm_pending_idea',
    id ? [BASE, id, item.revision, ...fields] : BASE ? [BASE, ...fields] : fields);
  function validate(idea?: Idea) {
    if (!idea?.id || id && idea.id !== id || (idea.accountId || '') !== account || !Number.isInteger(idea.revision)) {
      throw new Error('保存回执与当前选题或账号不一致。');
    }
    if (id && idea.revision !== (item.revision ?? 0) + 1) {
      throw new ApiError('原操作后又有新的修改，请比较两个版本。', 409);
    }
    return idea;
  }
  return ideaCommand(id ? 'update' : 'create', key, id, account, item.bindingGeneration,
    async requestId => validate(await request<Idea>(id ? '/api/ideas/' + encodeURIComponent(id) : '/api/ideas', {
      method: id ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...item, requestId }),
    })), receipt => {
      if (receipt.state !== 'applied' || receipt.idea?.id !== receipt.id ||
          receipt.appliedRevision !== (id ? (item.revision ?? 0) + 1 : 1)) {
        throw new Error('无法确认原操作的版本，请回到选题库核对。');
      }
      return validate(receipt.idea);
    });
}

export function createIdea(item: IdeaInput): Promise<Idea> {
  return saveIdea('', item);
}
export function updateIdea(id: string, item: IdeaInput): Promise<Idea> {
  return saveIdea(id, item);
}
export function attachIdeaFeedback(id: string, reportId: string, publicationId: string): Promise<Idea> {
  return request(`/api/ideas/${encodeURIComponent(id)}/feedback-source`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reportId, publicationId }),
  });
}
export async function deleteIdea(id: string, revision: number, bindingGeneration?: number, account = ''): Promise<{ ok: boolean }> {
  const key = await pendingCommandKey('sm_pending_idea_delete', [BASE, id, revision, account, bindingGeneration]);
  return ideaCommand('delete', key, id, account, bindingGeneration, async requestId => {
    const url = '/api/ideas/' + encodeURIComponent(id) + '?revision=' + revision + '&requestId=' + requestId +
      (bindingGeneration != null ? '&bindingGeneration=' + bindingGeneration : '');
    const result = await request<{ok:boolean; deleted:string}>(url, { method:'DELETE' });
    if (!result?.ok || result.deleted !== id) throw new Error('删除回执与选题不符。');
    return result;
  }, receipt => {
    if (receipt.state !== 'deleted' || receipt.appliedRevision !== revision) throw new Error('无法确认删除结果，请核对选题库。');
    return {ok:true, deleted:id};
  });
}

export function fetchSkills(): Promise<SkillItem[]> {
  return request<SkillItem[]>('/api/skills');
}

export function fetchSkillDetail(name: string): Promise<SkillDetail> {
  return request<SkillDetail>(`/api/skill/${encodeURIComponent(name)}`);
}

/** 保存 API key 到项目根 .env（仅注册表内变量）。返回各需 API 的 skill 是否已就绪。 */
export function saveEnv(updates: Record<string, string>): Promise<{ ok: boolean; skills: Record<string, boolean> }> {
  return request('/api/env', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates }),
  });
}

export function executeSkill(skill: string, input: string, persona?: string, generation?: GenerationSelection): Promise<SkillResponse> {
  return request<SkillResponse>('/api/skill', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ skill, input, persona: persona || undefined, generation }),
  });
}

/** 一次性 agent 任务（返回整段 markdown）——用于一稿多改 / 爆款拆解 / 发布预检等工具型调用。 */
export function savePublishReviewReport(report: string): Promise<{ path: string }> {
  return request('/api/publish/review-report', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ report }),
  });
}

export function runAgent(message: string, persona?: string, scope?: string): Promise<{ response: string }> {
  if (scope === '') return Promise.reject(new Error('请先核对当前经营账号'))
  const sessionId = scope ? 'smc_' + scope + '_' + crypto.randomUUID().replaceAll('-', '') : undefined
  return request('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, persona: persona || undefined, sessionId }),
  });
}

/** 从表单构建画像（首次引导）。后端写基线 + agent 分析社媒链接增强。 */
export function buildProfile(name: string, form: Record<string, unknown>): Promise<ProfileBuildResponse> {
  return request<ProfileBuildResponse>('/api/profile/build', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, form }),
  });
}

/** 轮询画像 AI 增强进度（构建异步化后用）。 */
export function profileBuildStatus(name: string): Promise<ProfileBuildStatus> {
  return request<ProfileBuildStatus>(`/api/profile/build/status/${encodeURIComponent(name)}`);
}

export function fetchOutputs(revisions = false): Promise<OutputNode[]> {
  return request<OutputNode[]>(revisions ? '/api/outputs?revisions=true' : '/api/outputs');
}

export async function fetchPublishMedia(): Promise<OutputNode[]> {
  const roots = await fetchOutputs();
  const files: OutputNode[] = [];
  function visit(node: OutputNode) {
    if (node.type === 'file') {
      if (node.kind === 'image' || node.kind === 'video') files.push(node);
    } else {
      node.children?.forEach(visit);
    }
  }
  roots.forEach(visit);
  return files.sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
}

export function fetchArtifactArchive(path: string, signal?: AbortSignal): Promise<{ paths: string[] }> {
  return request<{ paths: string[] }>(`/api/artifacts/archive?path=${encodeURIComponent(path)}`, { signal });
}

export function fetchOutputContent(path: string): Promise<OutputContent> {
  return request<OutputContent>(`/api/output/${path.split('/').map(encodeURIComponent).join('/')}`);
}

export interface EditableOutput { path: string; content: string; sha256: string }
export function fetchEditableOutput(path: string): Promise<EditableOutput> {
  return request(`/api/output-edit?path=${encodeURIComponent(path)}`);
}
export function saveOutputCopy(path: string, sha256: string, content: string, workspaceScope?: string): Promise<{ path: string; sha256: string }> {
  return request('/api/output-edit-copy', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path, sha256, content, workspaceScope }),
  });
}

/** 媒体文件（图片/视频/音频/HTML/PDF）的原样 URL，用于 <img>/<video>/iframe/下载。 */
export function authQrUrl(prefix: string, platform: string, mp: boolean, nonce: number): string {
  if (prefix === '/api') {
    if (mp && platform === 'wechat-oa') return `${BASE}/api/accounts/wechat-oa/mp-login/qr?v=${nonce}`;
    return `${mediaUrl('_login/' + platform + '.png')}?v=${nonce}`;
  }
  return `${BASE}${prefix}/qr/${encodeURIComponent(platform)}?mp=${mp}&v=${nonce}`;
}

export function mediaTaskFileUrl(id: string, index: number): string {
  return `${BASE}/api/media-tasks/${encodeURIComponent(id)}/files/${index}`;
}

export function creativeVersionFileUrl(versionId: string, key: string): string {
  return `${BASE}/api/creatives/versions/${encodeURIComponent(versionId)}/files/${encodeURIComponent(key)}`;
}

export function publicationPreviewUrl(path: string, digest: string): string {
  return `${BASE}/api/publish-media/preview/${digest}/${path.split('/').map(encodeURIComponent).join('/')}`;
}

export function mediaUrl(path: string): string {
  return `${BASE}/api/media/${path.split('/').map(encodeURIComponent).join('/')}`;
}

/** 删除内容库里的文件或整个项目目录（系统数据受保护，后端会拒）。 */
export function deleteOutput(path: string, revision: string): Promise<{ ok: boolean; deleted: string }> {
  return request(`/api/output/${path.split('/').map(encodeURIComponent).join('/')}?revision=${encodeURIComponent(revision)}`, { method: 'DELETE' });
}

export interface UploadedFile { id: string; name: string; path: string; sha256?: string; }

/** OpenClaw ask_user 问答题（SSE question 事件 payload）。 */
export interface ChatQuestionOption { label: string; description?: string; }
export interface ChatQuestionItem {
  questionId: string;
  header?: string;
  question: string;
  options?: ChatQuestionOption[];
  multiSelect?: boolean;
}
export interface ChatQuestion {
  id: string;              // gateway question record id (ask_...)
  questions: ChatQuestionItem[];
  expiresAtMs?: number;
  status?: string;
  continued?: boolean;
  retryable?: boolean;
}
export interface ChatQuestionClosed { id: string; status: string; }
export interface ChatQuestionStatus { status: string; resumeTurnId?: string; }
export async function answerQuestion(
  payload: { questionId: string; answers: Record<string, string[]>; resolvedBy?: string },
): Promise<{ ok: boolean; error?: string; status?: string; expired?: boolean; resumeTurnId?: string }> {
  const res = await fetch(`${BASE}/api/chat/question/answer`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({})) as {
    ok?: boolean; error?: string; detail?: string; status?: string; expired?: boolean; resumeTurnId?: string;
  };
  const error = typeof data.error === 'string' ? data.error
    : typeof data.detail === 'string' ? data.detail : undefined;
  return { ok: data.ok === true, error: error && serviceMessage(error, '回答结果待确认，请先查回本轮对话'),
    status: data.status, expired: data.expired,
    resumeTurnId: typeof data.resumeTurnId === 'string' && data.resumeTurnId ? data.resumeTurnId : undefined };
}

/** 批量查 question 状态：过滤重放中已解决/已过期的旧题。 */
export async function questionStatus(
  questionIds: string[],
): Promise<Record<string, ChatQuestionStatus>> {
  if (!questionIds.length) return {};
  try {
    const res = await fetch(`${BASE}/api/chat/question/status`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ questionIds }),
    });
    const data = await res.json().catch(() => ({})) as { questions?: Record<string, ChatQuestionStatus> } | null;
    const states: [string, ChatQuestionStatus][] = [];
    for (const id of questionIds) {
      const state = data?.questions?.[id];
      if (typeof state?.status !== 'string') continue;
      const result: ChatQuestionStatus = { status: state.status };
      if (typeof state.resumeTurnId === 'string' && state.resumeTurnId.trim()) {
        result.resumeTurnId = state.resumeTurnId;
      }
      states.push([id, result]);
    }
    return Object.fromEntries(states);
  } catch {
    return {};
  }
}
/** Stream the original attachment directly to the browser download manager. */
export function downloadAttachment(sessionId: string, attachment: UploadedFile) {
  const form = document.createElement('form');
  form.method = 'POST';
  form.action = BASE + '/api/attachments/download';
  form.target = '_blank';
  form.rel = 'noopener';
  const fields = { sessionId, attachmentId: attachment.id, path: attachment.path, sha256: attachment.sha256 || '' };
  for (const [name, value] of Object.entries(fields)) {
    const input = document.createElement('input');
    input.type = 'hidden';
    input.name = name;
    input.value = value;
    form.appendChild(input);
  }
  document.body.appendChild(form);
  try { form.submit(); } finally { form.remove(); }
}

/** 上传素材到当前会话的隔离 inbox，返回后端可校验的附件引用。 */
export async function uploadFiles(files: File[], sessionId: string): Promise<UploadedFile[]> {
  const fd = new FormData();
  for (const f of files) fd.append('files', f);
  fd.append('sessionId', sessionId);
  const r = await request<{ ok: boolean; files: UploadedFile[] }>('/api/upload', {
    method: 'POST', body: fd, headers: sessionId.startsWith('smc_') ? undefined : { 'X-SM-Chat-Workspace': 'local' },
  });
  return r.files;
}

/** 超限文件复制通道：返回与 uploadFiles 同构的附件引用。 */
export type AdoptedFile = UploadedFile;
export async function adoptOversize(files: File[], sessionId: string): Promise<AdoptedFile[]> {
  const fd = new FormData();
  for (const f of files) fd.append('files', f);
  fd.append('sessionId', sessionId);
  const r = await request<{ ok: boolean; files: AdoptedFile[] }>('/api/upload/local', {
    method: 'POST', body: fd, headers: sessionId.startsWith('smc_') ? undefined : { 'X-SM-Chat-Workspace': 'local' },
  });
  return r.files;
}

export function deleteSession(sessionKey: string): Promise<{ deleted: boolean; reason?: string }> {
  return request<{ deleted: boolean; reason?: string }>(`/api/session/${encodeURIComponent(sessionKey)}`, {
    method: 'DELETE', signal: AbortSignal.timeout(20000),
  });
}

// ---- 账号登录 ----
export interface AccountItem {
  platform: string;
  name: string;
  backend: string;      // xhs | web | biliup | unsupported
  supported: boolean;
  loggedIn: boolean;
  note: string;
}

export interface LoginAttempt {
  attemptId?: string;
  challengeId?: string;
  bindingGeneration?: number | null;
}

export interface LoginStart extends LoginAttempt {
  mode: 'qr' | 'terminal' | 'credentials';   // credentials = 凭证式（公众号 AppID/AppSecret）
  state?: string;       // starting | qr_ready | success | expired | error | unknown
  message?: string;
  qr?: string;          // outputs 下相对路径，用 mediaUrl() 取图
  qrTs?: number;
  configured?: boolean; // 凭证式：是否已配置
}

// ---- 凭证式账号（微信公众号 AppID/AppSecret）----
export interface CredentialStatus {
  configured: boolean;
  appIdMasked: string;
  name: string;
  author: string;
}

/** 读取凭证式平台（公众号）已配置状态（AppSecret 不回传）。 */
export function getCredentials(platform: string, prefix = '/api'): Promise<CredentialStatus> {
  return request<CredentialStatus>(`${prefix}/accounts/${encodeURIComponent(platform)}/credentials`);
}

/** 保存公众号 AppID/AppSecret（后端会调官方接口验证连通性）。 */
export function saveCredentials(
  platform: string,
  payload: { appId: string; appSecret: string; name?: string; author?: string },
  prefix = '/api',
): Promise<{ ok: boolean; message: string }> {
  return request(`${prefix}/accounts/${encodeURIComponent(platform)}/credentials`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

/** 启动「公众号后台」扫码登录（数据中心取数用，独立于 AppID 凭证）。返回二维码状态。 */
export function startMpLogin(platform: string, prefix = '/api'): Promise<LoginStatus> {
  return request<LoginStatus>(`${prefix}/accounts/${encodeURIComponent(platform)}/mp-login`, { method: 'POST' });
}

/** 轮询公众号后台扫码登录状态。 */
export function mpLoginStatus(platform: string, prefix = '/api'): Promise<LoginStatus> {
  return request<LoginStatus>(`${prefix}/accounts/${encodeURIComponent(platform)}/mp-login/status`,
    { signal: AbortSignal.timeout(8000) });
}

export interface LoginStatus extends LoginAttempt {
  mode: 'qr';
  state: string;
  message: string;
  qr: string;
  qrTs?: number;
}

export function fetchAccounts(prefix = '/api'): Promise<AccountItem[]> {
  return request<AccountItem[]>(`${prefix}/accounts`);
}

export interface AccountWhoami {
  loggedIn: boolean;
  name: string;
  avatar: string;   // 头像 URL（http）或空
}

/** 真校验某平台登录态 + 拉昵称/头像（后端起 headless 浏览器，数秒）。 */
export function accountWhoami(platform: string, force = false, prefix = '/api'): Promise<AccountWhoami> {
  return request<AccountWhoami>(`${prefix}/accounts/${encodeURIComponent(platform)}/whoami${force ? '?force=true' : ''}`);
}

/** 退出登录：删该平台持久化登录态。 */
export function logoutAccount(platform: string, prefix = '/api'): Promise<{ ok: boolean; deleted: string[] }> {
  return request(`${prefix}/logout/${encodeURIComponent(platform)}`, { method: 'POST' });
}

export interface PublishResult {
  operatingAccount?: { accountId: string; bindingGeneration: number };
  operationId?: string;
  idempotencyKey?: string;
  state?: string;
  operationState?: string;
  retryableBeforeSubmit?: boolean;
  localRecordState?: string;
  remoteSucceeded?: boolean;
  receipt?: Record<string, unknown>;
  publicationObservation?: {
    workId: string;
    status: 'published' | 'reviewing' | 'scheduled' | 'private' | 'deleted' | 'prohibited' | 'unknown';
  };
  ok?: boolean;
  message: string;
  detail?: string;
  async?: boolean;   // true = 异步发布（抖音，可能触发短信验证），需轮询 publishStatus
  pending?: boolean;
}

export interface PublishingPolicy {
  mode: 'manual' | 'automated';
  automaticSubmission: boolean;
  outputsUnavailable?: boolean;
  recoveryReadOnlyReason?: 'source_sealed' | 'writer_transferred' | 'restore_frozen' | 'unavailable';
}

export function fetchPublishingPolicy(): Promise<PublishingPolicy> {
  return request('/api/publishing-policy');
}

/** Create a local export only; no social platform is contacted. */
export function exportManualPackage(platform: string, payload: {
  title: string; body: string; tags: string; media: string[]; reviewed: boolean; accountId?: string;
  bindingGeneration?: number; operationId?: string;
}): Promise<{ path: string; filename: string; published: false }> {
  return request(`/api/manual-publish/${encodeURIComponent(platform)}/export`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  });
}

/** 一键发布到某平台（真发布，--exec）。media 为 outputs 相对路径数组。
 * 抖音返回 {async:true}，需轮询 publishStatus；其他平台同步返回结果。
 * draft=true 表示存草稿（公众号固定存草稿，今日头条可选）。 */
export function publishNow(
  platform: string,
  payload: { title: string; body: string; media: string[]; mediaHashes?: string[]; tags?: string; draft?: boolean; persona?: string; idempotencyKey?: string; accountId?: string; bindingGeneration?: number;
    placements?: Record<string, number>; captions?: Record<string, string> },
): Promise<PublishResult> {
  return request<PublishResult>(`/api/publish/${encodeURIComponent(platform)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export interface PublishStatus extends PublishResult {
  mode: 'publish';
  challengeId?: string;
  state: string;     // starting | sms_required | verifying | success | error | unknown
  message: string;
}

/** 轮询异步发布状态（抖音）。 */
export function publishStatus(platform: string, operationId?: string, idempotencyKey?: string, refreshWork = false): Promise<PublishStatus> {
  const query = new URLSearchParams();
  if (operationId) query.set('operationId', operationId);
  else if (idempotencyKey) query.set('idempotencyKey', idempotencyKey);
  if (refreshWork) query.set('refreshWork', 'true');
  return request<PublishStatus>(`/api/publish/${encodeURIComponent(platform)}/status?${query}`);
}

/** 发布触发短信墙时回填验证码。 */
export function submitPublishSms(platform: string, code: string, operationId?: string, challengeId?: string): Promise<{ ok: boolean }> {
  const query = operationId ? `?operationId=${encodeURIComponent(operationId)}` : '';
  return request(`/api/publish/${encodeURIComponent(platform)}/sms${query}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code, challengeId }),
  });
}

export function retryPublishRecord(platform: string, operationId: string): Promise<PublishResult> {
  return request(`/api/publish/${encodeURIComponent(platform)}/operations/${encodeURIComponent(operationId)}/record`, {
    method: 'POST',
  });
}

export function startLogin(platform: string, prefix = '/api'): Promise<LoginStart> {
  return request<LoginStart>(`${prefix}/login/${encodeURIComponent(platform)}?restart=true`, { method: 'POST' });
}

export function loginStatus(platform: string, prefix = '/api'): Promise<LoginStatus> {
  return request<LoginStatus>(`${prefix}/login/${encodeURIComponent(platform)}/status`,
    { signal: AbortSignal.timeout(8000) });
}

// ---- 归因层：账号创作数据 ----
export interface AnalyticsPlatform {
  platform: string;
  name: string;
  loggedIn: boolean;
}

export type WechatWindow = 'day' | 'week' | 'month' | 'year';
export type WechatCount = 'read_uv' | 'share_uv' | 'read_pv' | 'share_pv';
export interface WechatPeriod {
  start: string; end: string; days: number; observed: number; complete: boolean;
}
export interface WechatMetric {
  key: WechatCount | 'days'; label: string; value: number | null; observed?: number; subtotal?: number | null;
}
export interface AnalyticsArticle {
  title: string; url: string; cover?: string; stat?: string; publishedOn?: string | null;
  articleId?: string; messageId?: string; index?: string;
}

export interface AccountAnalytics {
  platform: string;
  name: string;
  nickname: string;
  loggedIn: boolean;
  followers: number | null;
  likes: number | null;
  following: number | null;
  posts: number | null;
  metrics: { label: string; value: string | number | null; vs: string }[];
  notes: AnalyticsArticle[];
  reads?: number | null;
  publish_metrics?: { label: string; value: number | null }[];
  periods?: Record<WechatWindow, WechatPeriod>;
  period_metrics?: Record<WechatWindow, WechatMetric[]>;
  daily?: ({date: string} & Record<WechatCount, number | null>)[];
  unmatched_articles?: AnalyticsArticle[];
  growth: Record<'last' | 'day' | 'week' | 'month' | 'year',
    { followers: number | null; likes: number | null; posts: number | null; since_days: number | null } | null>;
  fetched_at: number;
  warning?: string;
}

/** 支持抓数据的平台 + 各自登录态。 */
export function fetchAnalyticsPlatforms(): Promise<AnalyticsPlatform[]> {
  return request<AnalyticsPlatform[]>('/api/analytics/platforms');
}

/** 抓某平台已登录账号的创作数据，客户端等待时限略长于后端。 */
export function fetchAccountAnalytics(platform: string): Promise<AccountAnalytics> {
  return request<AccountAnalytics>(`/api/analytics/${encodeURIComponent(platform)}`,
    { signal: AbortSignal.timeout(platform === 'wechat-oa' ? 195000 : 105000) });
}

/** 回填短信验证码（登录风控短信墙）：提交后 runner 读走填码继续登录。 */
export function submitLoginSms(platform: string, code: string, challenge: {
  attemptId: string; challengeId: string; bindingGeneration: number | null;
}, prefix = '/api'): Promise<{ ok: boolean }> {
  return request(`${prefix}/login/${encodeURIComponent(platform)}/sms`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code, ...challenge }),
  });
}

/** 用户显式停止：终止后端正在跑的对话 agent，释放会话锁，令下一句能立刻发。 */
export function stopChat(sessionId: string, turnId?: string): Promise<{ stopped: boolean; turnEnded?: boolean; processRangeConfirmed?: boolean; status?: string }> {
  return request('/api/chat/stop', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    signal: AbortSignal.timeout(20000),
    body: JSON.stringify({ sessionId, turnId }),
  });
}

export function streamChat(
  message: string,
  persona: string | undefined,
  sessionId: string,
  onToken: (chunk: string) => void,
  onDone: (sessionKey?: string, generationTurnId?: string) => void,
  onError: (err: Error) => void,
  onThinking?: (chunk: string) => void,
  onActivity?: (status: string) => void,
  onInterrupted?: () => void,
  turnId?: string,
  resumeOnly = false,
  onRecoveryUnavailable?: () => void,
  attachments: UploadedFile[] = [],
  onQuestion?: (q: ChatQuestion) => void,
  onHeartbeat?: (note: string) => void,
  onQuestionClosed?: (q: ChatQuestionClosed) => void,
  onReplace?: (text: string) => void,
  onThinkingReplace?: (text: string) => void,
  ideaId?: string,
  ideaSnapshot?: { title: string; note: string },
  generation?: GenerationSelection,
  legacyLocal = false,
  objectRef?: import('./chatObject').ObjectRef,
): AbortController {
  const controller = new AbortController();
  let lastEventId = 0;

  const consume = async (res: Response): Promise<boolean> => {
      if (!res.ok) {
        let detail = '暂时无法读取对话，请先核对本轮结果';
        try {
          const payload = await res.json() as { detail?: string };
          if (payload.detail) detail = serviceMessage(payload.detail, detail);
        } catch { /* non-JSON error */ }
        const error = new Error(detail) as Error & { status?: number };
        error.status = res.status;
        throw error;
      }
      const reader = res.body?.getReader();
      if (!reader) throw new Error('暂时无法读取回复，请查回本轮结果');

      const decoder = new TextDecoder();
      let buffer = '';
      let currentEvent = '';
      let currentId = 0;
      let dataLines: string[] = [];

      const dispatch = () => {
        if (controller.signal.aborted) return true;
        if (!currentEvent || dataLines.length === 0) return false;
        if (currentId > lastEventId) lastEventId = currentId;
        const data = dataLines.join('\n');
        if (currentEvent === 'token') {
          try { onToken(JSON.parse(data) as string); } catch { onToken(data); }
        } else if (currentEvent === 'thinking' && onThinking) {
          try { onThinking(JSON.parse(data) as string); } catch { onThinking(data); }
        } else if (currentEvent === 'replace' || currentEvent === 'thinking_replace') {
          const replace = currentEvent === 'replace' ? onReplace : onThinkingReplace;
          if (replace) {
            try { const value: unknown = JSON.parse(data); if (typeof value === 'string') replace(value); } catch { /* Invalid replacement is not applied. */ }
          }
        } else if (currentEvent === 'activity' && onActivity) {
          try { onActivity(JSON.parse(data) as string); } catch { onActivity(data); }
        } else if (currentEvent === 'question' && onQuestion) {
          // 防御：question 事件负载必须是对象且带 questions 数组。旧后端重放流曾把
          // question 双层序列化（JSON.parse 后得到字符串），透传会渲染出无法作答的
          // 空壳卡片——宁可不显示，交给用户手动追问。
          try {
            const q = JSON.parse(data) as ChatQuestion;
            if (q && typeof q === 'object' && Array.isArray(q.questions)) onQuestion(q);
          } catch { /* 解析失败忽略 */ }
        } else if (currentEvent === 'question_closed' && onQuestionClosed) {
          try {
            const closed = JSON.parse(data) as ChatQuestionClosed;
            if (closed && typeof closed.id === 'string' && typeof closed.status === 'string') onQuestionClosed(closed);
          } catch {}
        } else if (currentEvent === 'heartbeat') {
          // 防呆心跳：独立于 activity/thinking，仅作「未卡住」提示，不覆盖真实状态。
          if (onHeartbeat) { try { onHeartbeat(JSON.parse(data) as string); } catch { onHeartbeat(data); } }
        } else if (currentEvent === 'error') {
          let msg = '执行失败';
          try { msg = JSON.parse(data) as string; } catch { msg = data; }
          onError(new Error(msg));
          return true;
        } else if (currentEvent === 'done') {
          let end: { sessionKey?: string; generationTurnId?: string } = {};
          try { end = JSON.parse(data) ?? {}; } catch { /* Legacy empty terminal frame. */ }
          onDone(end.sessionKey, end.generationTurnId);
          return true;
        }
        return false;
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() || '';

        for (const line of lines) {
          if (line === '') {
            if (dispatch()) return true;
            currentEvent = ''; currentId = 0; dataLines = [];
          } else if (line.startsWith('id:')) currentId = Number(line.slice(3).trim()) || 0;
          else if (line.startsWith('event:')) currentEvent = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
        }
      }
      buffer += decoder.decode();
      if (buffer) {
        for (const line of buffer.split(/\r?\n/)) {
          if (line.startsWith('id:')) currentId = Number(line.slice(3).trim()) || 0;
          else if (line.startsWith('event:')) currentEvent = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
        }
      }
      return dispatch();
  };

  void (async () => {
    const started = Date.now();
    let first = !resumeOnly;
    while (!controller.signal.aborted) {
      try {
        const res = first
          ? await fetch(`${BASE}/api/chat/stream`, {
              method: 'POST', headers: { 'Content-Type': 'application/json',
                ...(legacyLocal ? { 'X-SM-Chat-Workspace': 'local' } : {}) },
              body: JSON.stringify({ message, persona: persona || undefined, sessionId, turnId, attachments, ideaId, ideaSnapshot, generation, objectRef }),
              signal: controller.signal,
            })
          : await fetch(`${BASE}/api/chat/jobs/${encodeURIComponent(turnId || '')}/stream?after=${lastEventId}&sessionId=${encodeURIComponent(sessionId)}`, {
              signal: controller.signal,
            });
        if (controller.signal.aborted) return;
        // Replay failures say nothing about whether the original POST was admitted.
        if (!first && res.status >= 400 && res.status < 500) {
          if (onRecoveryUnavailable) onRecoveryUnavailable();
          else onError(new Error('任务记录不存在或已失效，请核对原请求'));
          return;
        }
        if (await consume(res)) return;
      } catch (err: unknown) {
        if (controller.signal.aborted) return;
        const status = (err as Error & { status?: number })?.status;
        if (first && status && status >= 400 && status < 500 && status !== 408 && status !== 499) {
          onError(err instanceof Error ? err : new Error('请求失败'));
          return;
        }
      }
      first = false;
      // Backend chat runs may spend 5 minutes waiting for a session lock and then
      // run for 2 hours. Keep reconnecting for the same end-to-end budget.
      if (!turnId || Date.now() - started >= 130 * 60 * 1000) {
        if (turnId && onRecoveryUnavailable) onRecoveryUnavailable();
        else onError(new Error('连接中断，自动重连超时'));
        return;
      }
      onInterrupted?.();
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  })();

  return controller;
}

/** 取某会话最近一轮的完整结果（SSE 断线后据此取回）。 */
export function fetchLastTurn(sessionId: string, turnId?: string): Promise<{
  status: string; text: string; turn_id?: string; generationTurnId?: string; stop_reason?: string; turnEnded?: boolean;
  clean_end?: boolean; processRangeConfirmed?: boolean;
  stopReview?: { turnId: string; sessionId: string; requestId: string; status: string };
}> {
  const query = turnId ? `?turn_id=${encodeURIComponent(turnId)}` : '';
  return request(`/api/chat/last/${encodeURIComponent(sessionId)}${query}`, { signal: AbortSignal.timeout(20000) });
}

export function checkChatRecovery(sessionId: string, turnId: string, attachments: UploadedFile[]): Promise<{ok: boolean}> {
  return request('/api/chat/recovery/check', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId, turnId, attachments }),
  });
}

// ═══ 设置面板 · 环境安装（install_tool 引擎桥） ═══

export interface EnvTool {
  id: string;
  state: 'ok' | 'missing' | 'no_dir' | 'fail';
  version: string | null;
  detail: string | null;
  name: string;
  group: string;
  group_name?: string;
  desc: string;
  big?: boolean;
}

export interface EnvToolsResponse {
  python: string;
  tools: EnvTool[];
  cachedAt?: number;
}

export function fetchEnvTools(refresh = false): Promise<EnvToolsResponse> {
  return request(`/api/env/tools${refresh ? '?refresh=1' : ''}`);
}

export interface EnvJobResult {
  id: string;
  state: 'ok' | 'fail';
  version?: string | null;
  strategy?: string | null;
  detail?: string | null;
}

export interface EnvJob {
  jobId: string;
  id: string;
  state: 'running' | 'ok' | 'fail' | 'unknown';
  lines: string[];
  result: EnvJobResult | null;
  started: number;
  ended: number | null;
}

export function startEnvInstall(id: string, jobId?: string): Promise<{ jobId: string; id: string; state: string }> {
  return request('/api/env/install', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, jobId }), signal: AbortSignal.timeout(45000),
  });
}

export function fetchEnvJob(jobId: string): Promise<EnvJob> {
  return request(`/api/env/job/${encodeURIComponent(jobId)}`, { signal: AbortSignal.timeout(15000) });
}

// ═══ 设置面板 · 模型通道（只读 + 真自测） ═══

export interface ModelRow {
  slot?: string;
  order: number;
  name: string;
  sub: string;
  type: string;
  model: string;
  baseUrl: string;
  keyMasked: string;
  localKeyless?: boolean;
  role: string;
  result: string;
  protocol?: string;
  thinking?: boolean;
  thinkingFormat?: string;
  imageInput?: boolean | null;
  keyNew?: string;
  keyNew2?: string;
  key2Label?: string;
  key2Masked?: string;
  modelEditable?: boolean;
  modelOptional?: boolean;
  baseEditable?: boolean;
  baseOptional?: boolean;
  adv?: boolean;
  deletable?: boolean;
}

export interface ModelSaveRow {
  slot: string;
  name?: string;
  model: string;
  baseUrl: string;
  key: string;
  key2?: string;
  primary?: boolean;
  /** 自定义供应商上游协议：openai（默认）| anthropic */
  protocol?: string;
  thinking?: boolean;
  thinkingFormat?: string;
  imageInput?: boolean | null;
}

export interface ModelSaveResponse extends ModelChannelsResponse {
  ok: boolean;
  note?: string;
}

export function saveModelConfig(channel: string, rows: ModelSaveRow[], narratorVoiceId?: string, expectedRevision?: string): Promise<ModelSaveResponse> {
  return request('/api/settings/models/save', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ channel, rows, narratorVoiceId, expectedRevision }),
  });
}

export interface ModelChannelRows { rows: ModelRow[] }

export interface ModelChannelsResponse {
  transport?: 'api' | 'openclaw' | 'dsh';
  chatRevision?: string;
  channels: {
    chat: ModelChannelRows;
    transcribe: ModelChannelRows;
    image?: ModelChannelRows;
    video?: ModelChannelRows;
    music?: ModelChannelRows;
    speech?: ModelChannelRows & { narratorVoiceId?: string; narratorVoiceLocked?: boolean };
  };
  primary: string;
}

export function fetchModelChannels(runtime?: string): Promise<ModelChannelsResponse> {
  return request(`/api/settings/models${runtime ? `?runtime=${encodeURIComponent(runtime)}` : ''}`);
}

export function saveChatTransport(transport: 'api' | 'openclaw'): Promise<ModelChannelsResponse> {
  return request('/api/settings/chat/transport', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ transport }),
  });
}

// ── 网络代理设置（EASEL_PROXY；更多设置页） ─────────────────────────

export interface ProxySettings {
  proxy: string;                       // 生效中的代理地址，空串=未配置
  source: 'env' | 'envfile' | 'none';  // env=启动环境固定（只读）；envfile=.env 持久化
}

export function fetchProxySettings(): Promise<ProxySettings> {
  return request('/api/settings/proxy');
}

export interface LoopbackProxyEndpoint {
  address: string;
  reachable: boolean;
}

export function checkLoopbackProxy(): Promise<{ endpoints: LoopbackProxyEndpoint[] }> {
  return request('/api/settings/proxy/check');
}

/** Ask the owning launcher to restart the local DSH gateway; the page must refresh afterwards. */
export interface GatewayRestartResult { ok: boolean; pending?: boolean; note?: string }
export function restartGateway(): Promise<GatewayRestartResult> {
  return request<GatewayRestartResult>('/api/gateway/restart', { method: 'POST' });
}

export function saveProxySettings(proxy: string): Promise<{ ok: boolean; proxy: string; source: string }> {
  return request('/api/settings/proxy', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ proxy }),
  });
}

// （保存接口见上方 saveModelConfig）

export interface SelftestResult { baseUrl: string; ok: boolean; ms: number; detail?: string }

export function runChannelSelftest(channel: string): Promise<{ channel: string; results: SelftestResult[]; testedAt: number }> {
  return request('/api/settings/models/selftest', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ channel }),
  });
}

export interface LocalAgentModel {
  id: string;
  name: string;
  contextWindow?: number | null;
}

export interface LocalAgentInfo {
  id: string;
  label: string;
  installed: boolean;
  command: string;
  path: string;
  openclawProvider: string | null;
  configProvider?: string | null;
  supported: boolean;
  configured: boolean;
  selected?: boolean;
  selectedModel?: string;
  startupStatus?: 'ready' | 'reapply' | 'unavailable';
  usableWithoutKey: boolean;
  loginHint: string;
  models?: LocalAgentModel[];
}

export function fetchLocalAgents(): Promise<{
  agents: LocalAgentInfo[];
  installedCount: number;
  usableWithoutKeyCount: number;
  usableWithoutKey: string[];
}> {
  return request('/api/settings/local-agents');
}

export function enableLocalAgent(id: string, model = ''): Promise<{ ok: boolean; note: string; agent: LocalAgentInfo }> {
  return request('/api/settings/local-agents/enable', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, model }),
  });
}

export interface ModelsFetchResponse { baseUrl: string; models: string[]; fetchedAt: number }

/**
 * 拉取某供应商的模型列表（自定义供应商免手打模型名）。
 * key 留空时后端按 slot 从已存配置里取（用户不用为了拉列表重贴一遍 Key）。
 */
export function fetchAvailableModels(
  baseUrl: string, key: string, protocol: string, slot = '',
  name = '', channel = '',
): Promise<ModelsFetchResponse> {
  return request('/api/settings/models/available', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ baseUrl, key, protocol, slot, name, channel }),
  });
}

export function sendSignal<T>(path: string, body: object): Promise<T> {
  return request('/api/marketing-signals' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}
