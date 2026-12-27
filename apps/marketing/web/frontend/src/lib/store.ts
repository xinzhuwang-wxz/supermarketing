// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import type { UploadedFile, ChatQuestion, GenerationSelection } from './api';

export interface ChatMessage {
  turnId?: string;
  uncertain?: boolean;
  stopReviewPending?: boolean;
  failedRetryTurnId?: string;
  generationTurnId?: string;
  generation?: GenerationSelection;
  role: 'user' | 'assistant';
  content: string;
  taskPresented?: boolean; // The user message already separates authored text from skill materials.
  agentContent?: string; // 仅发给 Agent 的增强消息（如附件路径），不在对话页面展示
  ideaId?: string; // 仅此条选题消息的来源；重试时由服务端重新读取记录
  ideaSnapshot?: { title: string; note: string }; // 原始展示版本；变更时拒绝重试
  attachments?: UploadedFile[]; // 结构化附件引用；仅用于请求/重试，不在消息气泡展示
  thinking?: string;   // 模型思考过程（隐思考），流式结束后持久保留
  activity?: string;   // 工具/执行活动步骤（换行分隔），持久保留
  questions?: ChatQuestion[];
}

export interface ChatSession {
  object?: import('./chatObject').ChatObject;
  id: string;
  title: string;
  messages: ChatMessage[];
  persona?: string;
  created: number;
  sessionKey?: string;  // OpenClaw 的 session key，用于后端删除
  pendingTurnId?: string; // 进行中的可重连 job；浏览器重开后继续按 eventId 续流
  retryBackup?: { index: number; messages: ChatMessage[]; title: string }; // 失败时恢复被替换的消息
  archived?: boolean;   // 归档：从 History 主列表移到「已归档」区
}

/** 进行中的流式状态（存于 App，不随页面切换/ChatPage 卸载而丢失）。 */
export interface StreamState {
  content: string;
  thinking: string;
  activity: string;
  recoveryNotice?: string;
  stillWorking?: string;   // 防呆心跳提示（未卡住）；独立于 activity，不覆盖真实状态
  questions: ChatQuestion[];   // ask_user 问答题卡片（进行中）
}

/** 发布中心草稿：持久化到 localStorage，切页/刷新都不丢。 */
export interface PublishDraft {
  title: string;
  body: string;
  platforms: string[];
  overrides: Record<string, string>;
  manualMedia?: string[];
  manualAccounts?: Record<string, string>;
  manualBindings?: Record<string, { accountId: string; bindingGeneration: number }>;
  // Separate drafts for the exact workflow, account, binding generation and source.
  // Approval remains in the current editor only.
  accountCopies?: Record<string, { body: string; title?: string; tags?: string; media?: string[] }>;
  manualDraftSource?: { id: string; revision: string; platform: string; accountId: string; bindingGeneration?: number };
  automaticMedia?: string[];
  douyinTarget?: { accountId: string; bindingGeneration: number } | null;
  tags: string;   // 话题标签，逗号分隔（小红书绑话题；其它平台按需写入）
}
export const PUBLISH_KEY = 'easel_publish_draft';
const TAB_PUBLISH_KEY = 'sm:publish-edit';
const PREVIOUS_BRAND = ['post', 'craft'].join('');
const damagedRecords = new Map<string, string>();

function storageFailure(): void {
  if (typeof window !== 'undefined') queueMicrotask(() => window.dispatchEvent(new Event('easel-session-save-error')));
}

export function hasStorageRecovery(): boolean {
  return damagedRecords.size > 0;
}

export function preserveStorageRecovery(): boolean {
  try {
    for (const [key, raw] of damagedRecords) {
      const backup = key.startsWith(SESSION_RECORD_PREFIX)
        ? `easel_recovery:${Date.now()}:${key}` : `${key}_recovery_${Date.now()}`;
      localStorage.setItem(backup, raw);
    }
    for (const [key, raw] of damagedRecords) {
      if (localStorage.getItem(key) === raw) localStorage.removeItem(key);
    }
    damagedRecords.clear();
    return true;
  } catch {
    storageFailure();
    return false;
  }
}

function readMigratedLocalValue(key: string, suffix: string): string | null {
  const current = localStorage.getItem(key);
  if (current !== null) return current;
  const previousKey = `${PREVIOUS_BRAND}_${suffix}`;
  const previous = localStorage.getItem(previousKey);
  if (previous !== null) {
    localStorage.setItem(key, previous);
    localStorage.removeItem(previousKey);
  }
  return previous;
}

const PUBLISH_DEFAULT: PublishDraft = {
  title: '', body: '', platforms: ['xiaohongshu', 'douyin'], overrides: {}, tags: '',
};
function parsePublishDraft(value: Partial<PublishDraft> | null): PublishDraft {
  if (!value || typeof value !== 'object' || Array.isArray(value)
    || ['title', 'body', 'tags'].some(key => key in value && typeof value[key as keyof PublishDraft] !== 'string')
    || (['manualMedia', 'automaticMedia'] as const).some(key => value[key] !== undefined
      && (!Array.isArray(value[key]) || value[key].some(path => typeof path !== 'string')))
    || (value.manualAccounts !== undefined && (!value.manualAccounts || typeof value.manualAccounts !== 'object'
      || Array.isArray(value.manualAccounts) || Object.values(value.manualAccounts).some(id => typeof id !== 'string')))
    || (value.manualBindings !== undefined && (!value.manualBindings || typeof value.manualBindings !== 'object'
      || Array.isArray(value.manualBindings) || Object.values(value.manualBindings).some(binding =>
        !binding || typeof binding.accountId !== 'string' || !binding.accountId
        || !Number.isSafeInteger(binding.bindingGeneration) || binding.bindingGeneration < 0)))
    || (value.accountCopies !== undefined && (!value.accountCopies || typeof value.accountCopies !== 'object'
      || Array.isArray(value.accountCopies) || Object.values(value.accountCopies).some(copy =>
        !copy || typeof copy.body !== 'string' || (copy.title !== undefined && typeof copy.title !== 'string')
        || (copy.tags !== undefined && typeof copy.tags !== 'string')
        || (copy.media !== undefined && (!Array.isArray(copy.media) || copy.media.some(p => typeof p !== 'string'))))))
    || (value.manualDraftSource !== undefined && (!value.manualDraftSource
      || !/^[0-9a-f]{12}$/.test(value.manualDraftSource.id) || !/^[0-9a-f]{64}$/.test(value.manualDraftSource.revision)
      || (value.manualDraftSource.bindingGeneration !== undefined &&
          (!Number.isSafeInteger(value.manualDraftSource.bindingGeneration) || value.manualDraftSource.bindingGeneration < 0))
      || typeof value.manualDraftSource.platform !== 'string' || typeof value.manualDraftSource.accountId !== 'string'))
    || (value.douyinTarget != null && (typeof value.douyinTarget.accountId !== 'string'
      || !Number.isSafeInteger(value.douyinTarget.bindingGeneration) || value.douyinTarget.bindingGeneration < 0))
    || (value.platforms !== undefined && (!Array.isArray(value.platforms) || value.platforms.some(v => typeof v !== 'string')))
    || (value.overrides !== undefined && (!value.overrides || typeof value.overrides !== 'object'
      || Array.isArray(value.overrides) || Object.values(value.overrides).some(v => typeof v !== 'string')))) throw new Error('Invalid draft');
  return { ...PUBLISH_DEFAULT, ...value };
}

const unavailable = '草稿存储不可用，请保留当前页面并检查浏览器存储权限或可用空间。';

const tabDraftKey = (key: string) => TAB_PUBLISH_KEY + key.slice(PUBLISH_KEY.length);

function sharedPublishDraft(key = PUBLISH_KEY): PublishDraft {
  let raw: string | null = null;
  try {
    raw = key === PUBLISH_KEY ? readMigratedLocalValue(key, 'publish_draft') : localStorage.getItem(key);
    return raw === null ? { ...PUBLISH_DEFAULT } : parsePublishDraft(JSON.parse(raw));
  } catch {
    if (raw !== null) damagedRecords.set(key, raw);
    storageFailure();
    throw Error(raw === null ? unavailable : '浏览器草稿损坏，原记录已保留，请先恢复数据。');
  }
}

export type PublishEdit = { base: PublishDraft; draft: PublishDraft; touched?: (keyof PublishDraft)[] };

export function readPublishEdit(key = PUBLISH_KEY): PublishEdit {
  const raw = sessionStorage.getItem(tabDraftKey(key));
  if (raw !== null) {
    const saved = JSON.parse(raw);
    if (saved.touched && (!Array.isArray(saved.touched) || saved.touched.some((key: unknown) => typeof key !== 'string'))) throw Error(unavailable);
    return { base: parsePublishDraft(saved.base), draft: parsePublishDraft(saved.draft), touched: saved.touched };
  }
  const base = sharedPublishDraft(key);
  return { base, draft: base };
}

export function loadPublishDraft(key = PUBLISH_KEY): PublishDraft {
  try { return readPublishEdit(key).draft; }
  catch { return { ...PUBLISH_DEFAULT }; }
}

export function publishDraftIsCurrent(draft: PublishDraft, key = PUBLISH_KEY): boolean {
  try {
    return !damagedRecords.has(key) && sessionStorage.getItem(tabDraftKey(key)) === null
      && same(sharedPublishDraft(key), draft);
  } catch { return false; }
}

// Absence matters: an explicitly saved empty or unassigned draft is a user choice.
export function unusedPublishDraft(key: string, draft: PublishDraft) {
  try {
    return same(draft, PUBLISH_DEFAULT) && !damagedRecords.has(key)
      && sessionStorage.getItem(tabDraftKey(key)) === null && localStorage.getItem(key) === null;
  } catch { return false; }
}

function same(a: unknown, b: unknown) {
  return JSON.stringify(a) === JSON.stringify(b);
}

/** Merge only fields edited since the displayed baseline. Account and calendar changes
 * must never silently redirect edits made for a different recipient. */
function mergeDraft({ base, draft, touched = [] }: PublishEdit, shared: PublishDraft) {
  if (same(base, shared) || same(draft, shared)) return draft;
  if (touched.some(key => key !== 'accountCopies' && !same(shared[key], base[key]) && !same(shared[key], draft[key]))) return;
  if (!touched.length && same(base, draft)) return shared;
  const target = (row: PublishDraft) => [row.manualDraftSource, row.manualAccounts, row.manualBindings, row.douyinTarget];
  if (!same(target(shared), target(base)) || !same(target(draft), target(base))) return;
  const merged = { ...shared };
  for (const key of Object.keys(draft) as (keyof PublishDraft)[]) {
    if (same(base[key], draft[key])) continue;
    if (key === 'accountCopies') {
      const copies = { ...shared.accountCopies };
      const ids = new Set([...Object.keys(base.accountCopies ?? {}), ...Object.keys(draft.accountCopies ?? {})]);
      for (const id of ids) {
        const old = base.accountCopies?.[id], next = draft.accountCopies?.[id];
        if (same(old, next)) continue;
        if (!same(old, copies[id]) && !same(next, copies[id])) return;
        if (next) copies[id] = next;
        else delete copies[id];
      }
      merged.accountCopies = copies;
      continue;
    }
    if (!same(base[key], shared[key]) && !same(shared[key], draft[key])) return;
    Object.assign(merged, { [key]: draft[key] });
  }
  return merged;
}

export type DraftResult = { saved: PublishDraft } | { conflict: PublishDraft } | { error: string };

/** A tab-local copy survives reload while a lock is queued or a conflict is unresolved. */
export async function savePublishDraft(edit: PublishEdit, current: () => boolean,
  resolve?: { against: PublishDraft; keepMine: boolean }, key = PUBLISH_KEY): Promise<DraftResult | undefined> {
  try {
    const { base, draft } = edit;
    if (!same(base, draft)) sessionStorage.setItem(tabDraftKey(key), JSON.stringify(edit));
    if (!globalThis.navigator?.locks?.request) {
      return { error: '当前浏览器无法同步多窗口草稿。请保留本页，使用本机 Chrome 继续发布。' };
    }
    return await navigator.locks.request(key, () => {
      if (!current()) return;
      const shared = sharedPublishDraft(key);
      if (damagedRecords.has(key)) throw Error(unavailable);
      if (resolve && !same(resolve.against, shared)) return { conflict: shared };
      const merged = resolve ? (resolve.keepMine ? draft : shared) : mergeDraft(edit, shared);
      if (!merged) {
        sessionStorage.setItem(tabDraftKey(key), JSON.stringify(edit));
        return { conflict: shared };
      }
      if (!same(merged, shared)) {
        const raw = JSON.stringify(merged);
        parsePublishDraft(merged);
        localStorage.setItem(key, raw);
        if (localStorage.getItem(key) !== raw) throw Error(unavailable);
      }
      sessionStorage.removeItem(tabDraftKey(key));
      return { saved: merged };
    });
  } catch {
    return { error: damagedRecords.has(key) ? '浏览器草稿损坏，原记录已保留，请先恢复数据。' : unavailable };
  }
}

const STORAGE_KEY = 'easel_sessions';
const SESSION_RECORD_PREFIX = 'easel_session_record:';
const SESSION_DELETED_PREFIX = 'easel_session_deleted:';
const sessionSnapshots = new Map<string, string>();
const ACTIVE_KEY = 'easel_active_session';
const MAX_SESSIONS = 100;
const TITLE_MAX_CHARS = 24;

function readSessionRecords(parsed: unknown): ChatSession[] {
  if (!Array.isArray(parsed)) throw new Error('Invalid sessions');
  const rows = new Map<string, ChatSession>();
  const deleted = new Set<string>();
  for (const row of parsed) rows.set(row?.id, row);
  if (typeof localStorage.key !== 'function') return parsed;
  for (let index = 0; index < localStorage.length; index++) {
    const key = localStorage.key(index);
    if (key?.startsWith(SESSION_DELETED_PREFIX)) {
      deleted.add(key.slice(SESSION_DELETED_PREFIX.length));
      continue;
    }
    if (!key?.startsWith(SESSION_RECORD_PREFIX)) continue;
    const raw = localStorage.getItem(key);
    if (raw === null) continue;
    try {
      const value = JSON.parse(raw);
      const id = key.slice(SESSION_RECORD_PREFIX.length);
      if (value?.deleted === true) deleted.add(id);
      else if (value?.session?.id === id) {
        rows.set(id, value.session);
        if (!Array.isArray(value.session.messages) || value.session.messages.some((message: ChatMessage) =>
          !message || !['user', 'assistant'].includes(message.role) || typeof message.content !== 'string')) {
          damagedRecords.set(key, raw);
          storageFailure();
        }
      }
      else throw new Error('Invalid session record');
    } catch {
      damagedRecords.set(key, raw);
      storageFailure();
    }
  }
  for (const id of deleted) rows.delete(id);
  return [...rows.values()];
}

// The ID is also sent to upload, stream and replay, including the very first request.
// The server independently checks the cookie and binding. Legacy IDs remain local.
export function chatScope(id: string | undefined, generation?: number): string | undefined {
  if (id === '') return 'local';
  if (!id || generation === undefined || !Number.isSafeInteger(generation) || generation < 0) return;
  return id + '_' + generation;
}

export function sessionScope(session: ChatSession): string {
  if (!session.id.startsWith('smc_')) return 'local';
  return session.id.match(/^smc_(local|[a-zA-Z0-9_-]+_[0-9]+)_[a-z0-9]+$/)?.[1] ?? 'invalid';
}

export function loadActiveId(scope = 'local'): string | null {
  if (scope !== 'local') {
    try { return localStorage.getItem(ACTIVE_KEY + ':' + scope); } catch { return null; }
  }
  try { return readMigratedLocalValue(ACTIVE_KEY, 'active_session'); } catch { return null; }
}
export function saveActiveId(id: string | null, scope = 'local'): void {
  const key = scope === 'local' ? ACTIVE_KEY : ACTIVE_KEY + ':' + scope;
  try {
    if (id) localStorage.setItem(key, id);
    else localStorage.removeItem(key);
  } catch { /* quota */ }
}

function generateId(): string {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
}

export function loadSessions(): ChatSession[] {
  let raw: string | null = null;
  try {
    raw = readMigratedLocalValue(STORAGE_KEY, 'sessions');
    const parsed = readSessionRecords(raw ? JSON.parse(raw) : []);
    const sessions = parsed.filter(s => s && typeof s === 'object' && typeof s.id === 'string' && s.id);
    let changed = sessions.length !== parsed.length;
    if (sessions.some(session => !Array.isArray(session.messages))) changed = true;
    // 兼容旧版本：附件内部指令曾被直接存进用户消息，加载时拆出并隐藏。
    // 防御：损坏/缺字段的会话（旧版写入或写中断）恢复成可用形态，绝不让渲染期崩。
    const result = sessions.map((session) => ({
      ...session,
      messages: Array.isArray(session.messages)
        ? session.messages.filter(message => {
            const valid = message && typeof message === 'object' && ['user', 'assistant'].includes(message.role)
              && typeof message.content === 'string';
            if (!valid) changed = true;
            return valid;
          }).map((message) => {
            if (message?.role !== 'user' || message.agentContent || !message.content?.includes('【附件素材】')) {
              return message;
            }
            const [visible = ''] = message.content.split('【附件素材】', 1);
            return {
              ...message,
              content: visible.trim(),
              agentContent: message.content,
            };
          })
        : [],
    }));
    if (changed && raw !== null) { damagedRecords.set(STORAGE_KEY, raw); storageFailure(); }
    const visible = prune(result);
    sessionSnapshots.clear();
    for (const session of visible) sessionSnapshots.set(session.id, JSON.stringify(session));
    return visible;
  } catch {
    if (raw !== null) damagedRecords.set(STORAGE_KEY, raw);
    storageFailure();
    return [];
  }
}

// Unsent drafts belong to this tab only, never to the shared transcript or its backups.
type ChatDraft = {
  generation?: GenerationSelection
  input: string
  attachments: UploadedFile[]
  taskSkill?: string
  count?: number
}
function materialCount(count: unknown) {
  return typeof count === 'number' && Number.isSafeInteger(count) && count >= 0 ? { count } : {}
}

const volatileDrafts = new Map<string, string>()

function readDraft(key: string) {
  try {
    const value = volatileDrafts.get(key) ?? sessionStorage.getItem(key)
    return value ? JSON.parse(value) : null
  } catch { return null }
}

function writeDraft(key: string, draft: unknown) {
  const raw = draft ? JSON.stringify(draft) : ''
  try {
    if (raw) sessionStorage.setItem(key, raw)
    else sessionStorage.removeItem(key)
    volatileDrafts.delete(key)
  } catch {
    volatileDrafts.set(key, raw)
  }
}

// Tab-only hand edits. Always address the original turn, never the currently selected account.
export function loadChatEdit(key: string) {
  const value = readDraft('sm:chat-edit:' + key)
  return value && typeof value.body === 'string' && typeof value.digest === 'string' &&
    Number.isSafeInteger(value.fileIndex) && value.fileIndex >= 0
    ? value as { body: string; digest: string; fileIndex: number } : undefined
}

export function saveChatEdit(key: string, value?: ReturnType<typeof loadChatEdit>) {
  writeDraft('sm:chat-edit:' + key, value)
}

export function chatDraft(id: string): ChatDraft | null {
  const draft = readDraft('sm:composer:' + id)
  if (typeof draft?.input !== 'string' || !Array.isArray(draft.attachments)) return null
  const attachments = draft.attachments.filter((file: UploadedFile) =>
    typeof file?.path === 'string' && typeof file.id === 'string' && typeof file.name === 'string')
  const generation = typeof draft.generation?.skill === 'string' && typeof draft.generation?.expectedDigest === 'string'
    ? { skill: draft.generation.skill, expectedDigest: draft.generation.expectedDigest } : undefined
  const taskSkill = typeof draft.taskSkill === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9_-]*$/.test(draft.taskSkill)
    ? draft.taskSkill : undefined
  return draft.input || attachments.length || taskSkill
    ? { input: draft.input, attachments, ...materialCount(draft.count),
      ...(generation ? { generation } : {}), ...(taskSkill ? { taskSkill } : {}) } : null
}

export function saveChatDraft(id: string, input: string, attachments: UploadedFile[],
  generation?: GenerationSelection, taskSkill?: string, count?: number) {
  writeDraft('sm:composer:' + id, input || attachments.length || taskSkill ? { input, attachments, generation, taskSkill, count } : null)
}

export function skillPreferenceDraft(key: string): unknown {
  return readDraft('sm:skill-pref:' + key)
}

export function saveSkillPreferenceDraft(key: string, value?: unknown) {
  writeDraft('sm:skill-pref:' + key, value)
}

function skillInputKey(persona: string, skill: string, scope: string) {
  return 'sm:skill:' + JSON.stringify(scope === 'local' ? [persona, skill] : [persona, skill, scope]);
}

export function skillInput(persona: string, skill: string, scope = 'local') {
  const draft = readDraft(skillInputKey(persona, skill, scope))
  return { ...materialCount(draft?.count), input: typeof draft?.input === 'string' ? draft.input : '',
    existingFootageOnly: draft?.existingFootageOnly === true }
}

export function saveSkillInput(persona: string, skill: string, input: string, existingFootageOnly: boolean,
  scope = 'local', count?: number) {
  writeDraft(skillInputKey(persona, skill, scope), input || existingFootageOnly ? { input, existingFootageOnly, count } : null)
}

/** Never let a busy account evict another account's drafts, live jobs or last blank session. */
function prune(sessions: ChatSession[]): ChatSession[] {
  const blank = new Set<string>();
  const counts = new Map<string, number>();
  return sessions.filter(s => {
    const scope = sessionScope(s);
    if (s.pendingTurnId || s.retryBackup || chatDraft(s.id)) return true;
    if (!s.messages.length) {
      if (blank.has(scope)) return false;
      blank.add(scope);
    }
    const count = counts.get(scope) ?? 0;
    counts.set(scope, count + 1);
    return count < MAX_SESSIONS;
  });
}

export function saveSessions(sessions: ChatSession[]): boolean {
  if ([...damagedRecords.keys()].some(key => key === STORAGE_KEY || key.startsWith(SESSION_RECORD_PREFIX))) {
    storageFailure(); return false;
  }
  try {
    const raw = readMigratedLocalValue(STORAGE_KEY, 'sessions');
    const stored = readSessionRecords(raw ? JSON.parse(raw) : []);
    if ([...damagedRecords.keys()].some(key => key.startsWith(SESSION_RECORD_PREFIX))) return false;
    const merged = new Map(stored.map(session => [session.id, session]));
    const incoming = new Map(sessions.map(session => [session.id, session]));
    for (const id of sessionSnapshots.keys()) {
      if (incoming.has(id)) continue;
      localStorage.setItem(SESSION_DELETED_PREFIX + id, '1');
      localStorage.removeItem(SESSION_RECORD_PREFIX + id);
      merged.delete(id);
    }
    for (const session of sessions) {
      if (localStorage.getItem(SESSION_DELETED_PREFIX + session.id) !== null) continue;
      const previousRecord = localStorage.getItem(SESSION_RECORD_PREFIX + session.id);
      if (previousRecord && JSON.parse(previousRecord)?.deleted === true) continue;
      const snapshot = sessionSnapshots.get(session.id);
      const current = merged.get(session.id);
      if (snapshot === JSON.stringify(session) && current) continue;
      let updated = session;
      if (snapshot && current) {
        const before = JSON.parse(snapshot) as Record<string, unknown>;
        const incomingFields = session as unknown as Record<string, unknown>;
        const currentFields = current as unknown as Record<string, unknown>;
        const combined = { ...currentFields };
        for (const field of new Set([...Object.keys(before), ...Object.keys(incomingFields)])) {
          if (JSON.stringify(incomingFields[field]) === JSON.stringify(before[field])) continue;
          if (JSON.stringify(currentFields[field]) !== JSON.stringify(before[field])
            && JSON.stringify(currentFields[field]) !== JSON.stringify(incomingFields[field])) {
            storageFailure();
            return false;
          }
          if (field in incomingFields) combined[field] = incomingFields[field];
          else delete combined[field];
        }
        updated = combined as unknown as ChatSession;
      }
      localStorage.setItem(SESSION_RECORD_PREFIX + session.id, JSON.stringify({ session: updated }));
      sessionSnapshots.set(session.id, JSON.stringify(session));
      merged.set(session.id, updated);
    }
    const ordered = sessions.flatMap(session => {
      const current = merged.get(session.id);
      return current ? [current] : [];
    });
    ordered.push(...[...merged.values()].filter(session => !incoming.has(session.id)));
    const retained = prune(ordered);
    localStorage.setItem(STORAGE_KEY, JSON.stringify(retained));
    sessionSnapshots.clear();
    for (const session of sessions) sessionSnapshots.set(session.id, JSON.stringify(session));
    return true;
  } catch {
    // Keep the live conversation in memory; never throw from a React state updater.
    if (typeof window !== 'undefined') queueMicrotask(() => window.dispatchEvent(new Event('easel-session-save-error')));
    return false;
  }
}

export function createSession(persona?: string, scope?: string): ChatSession {
  return {
    id: scope ? 'smc_' + scope + '_' + generateId() : generateId(),
    title: 'New Chat',
    messages: [],
    persona,
    created: Date.now(),
  };
}

export function storeRecoveredSession(session: ChatSession): void {
  const raw = readMigratedLocalValue(STORAGE_KEY, 'sessions');
  const stored = readSessionRecords(raw ? JSON.parse(raw) : []);
  if ([...damagedRecords.keys()].some(key => key === STORAGE_KEY || key.startsWith(SESSION_RECORD_PREFIX))) {
    throw new Error('这台浏览器有待恢复的本地记录，请先保留原记录。');
  }
  if (stored.some(row => row?.id === session.id) || localStorage.getItem(SESSION_DELETED_PREFIX + session.id) !== null) {
    throw new Error('当前浏览器已有同一条对话或删除记录，原记录保持不变。');
  }
  if (stored.filter(row => row && row.id && sessionScope(row) === sessionScope(session) && Array.isArray(row.messages) && row.messages.length > 0).length >= MAX_SESSIONS) {
    throw new Error('已达到本地对话数量上限，请先整理现有对话。');
  }
  localStorage.setItem(SESSION_RECORD_PREFIX + session.id, JSON.stringify({ session }));
  sessionSnapshots.set(session.id, JSON.stringify(session));
}

type TitleIntent = 'issue' | 'create' | 'optimize' | 'publish' | 'inspect' | 'general';

function titleIntent(text: string): TitleIntent {
  // 明确请求比“有点问题”更能表达用户意图，所以 issue 放在最后。
  if (/(?:优化|改进|调整|完善|增强|多样|随机)/.test(text)) return 'optimize';
  if (/(?:发布|投稿|分发)|(?:上传.*(?:平台|账号|小红书|抖音|B站|bilibili))/i.test(text)) return 'publish';
  if (/(?:制作|生成|创建|设计|写一|做一|剪辑|合成)/.test(text)) return 'create';
  if (/(?:检查|排查|分析|看看|查看|确认|什么逻辑)/.test(text)) return 'inspect';
  if (/(?:bug|修复|解决|问题|异常|报错|失败|卡住|断开|不对|不生效|混乱|拉伸)/i.test(text)) return 'issue';
  return 'general';
}

function semanticTopic(text: string, fallback: string): string {
  if (/(?:历史)?会话.*(?:命名|标题|主题|名字)|(?:命名|标题|主题|名字).*(?:历史)?会话/.test(text)) return '历史会话标题';
  if (/(?:模型)?回答(?:完成|完).*?(?:运行|断开)|(?:运行|断开).*?(?:模型)?回答(?:完成|完)/.test(text)) return '对话完成状态';
  if (/(?:paper-explainer|paper explainer).*(?:skill|逻辑|流程)|(?:skill|逻辑|流程).*(?:paper-explainer|paper explainer)/i.test(text)) return 'paper-explainer 逻辑';
  if (/(?:论文|paper).*(?:ppt|slide).*(?:拉伸|移动|缩放|画面)|(?:拉伸|移动|缩放).*(?:ppt|slide)/i.test(text)) return '论文 PPT 画面';
  if (/(?:论文|paper).*(?:ppt|slide|幻灯|讲解)|(?:ppt|slide|幻灯).*(?:论文|paper)/i.test(text)) return '论文讲解 PPT';
  if (/(?:附件|素材).*(?:上传|重名|多个|显示|隐藏)|(?:上传|重名).*(?:附件|素材)/.test(text)) return '附件上传';
  if (/(?:小红书|xhs).*种草.*文案/i.test(text)) return '小红书种草文案';
  if (/(?:小红书|xhs).*(?:文案|笔记|卡片)/i.test(text)) return '小红书内容';
  if (/交接文档.*项目|项目.*交接文档/.test(text)) return '项目交接';
  if (/视频.*(?:横版|竖版|画幅)|(?:横版|竖版|画幅).*视频/.test(text)) return '视频画幅';
  if (/配置.*模型|模型.*配置/.test(text)) return '模型配置';

  const quoted = text.match(/[「『“"]([^」』”"]{2,24})[」』”"]/u)?.[1];
  if (quoted && /(?:围绕|关于|选题|主题|热点)/.test(text)) return quoted.trim();

  const publishTarget = text.match(/^(?:把|将)?(.{2,18}?)(?:发布|投稿|分发)(?:到|至|去|给)/)?.[1];
  if (publishTarget) return publishTarget.trim();

  return fallback
    .replace(/^(?:做|制作|生成|创建|设计|写|检查|排查|分析|优化|改进|调整|修复)(?:一个|一条|一份|个|条|份)?/, '')
    .replace(/(?:有个|出现了?|遇到)?\s*(?:bug|问题|异常|报错|有点乱).*$/i, '')
    .replace(/[，,、：:\s]+$/g, '')
    .trim() || fallback;
}

function cleanTitleClause(value: string): string {
  return value
    .replace(/^(?:(?:然后|还有|另外|对了|那个|嗯|就是|首先|先说一下|麻烦你?|请问|请你?|能不能|能否|是否可以|可不可以|你能否|你可以|我想(?:要|让你)?|想让你|帮忙|帮我|给我|先|看看|看一下|看下|查一下|查下|确认一下|确认下|我发现|我觉得)[，,、：:\s]*)+/g, '')
    .replace(/^(?:现在|目前|当前)的?/g, '')
    .replace(/[吗么呢吧啊呀哦]+[？?！!。.]?$/g, '')
    .trim();
}

function chooseFocusClause(text: string): string {
  const clauses = text.split(/[。！？?!；;\n，,]/).map(cleanTitleClause).filter(Boolean);
  if (!clauses.length) return text;
  const domain = /(?:skill|paper-explainer|会话|历史|标题|命名|附件|素材|论文|ppt|slide|视频|字幕|配音|发布|小红书|抖音|图片|模型|配置|项目|页面|前端)/i;
  const action = /(?:优化|修复|改进|调整|制作|生成|创建|发布|分析|排查|检查)/;
  return clauses.reduce((best, clause) => {
    const score = (domain.test(clause) ? 4 : 0) + (action.test(clause) ? 2 : 0)
      - (/(?:有可能|是不是|为什么|怎么回事|有点)/.test(clause) ? 1 : 0)
      - Math.max(0, Array.from(clause).length - 28) / 20;
    const bestScore = (domain.test(best) ? 4 : 0) + (action.test(best) ? 2 : 0)
      - (/(?:有可能|是不是|为什么|怎么回事|有点)/.test(best) ? 1 : 0)
      - Math.max(0, Array.from(best).length - 28) / 20;
    return score > bestScore ? clause : best;
  }, clauses[0]);
}

/** 从首条提问提取“主题对象 + 动作”；确定性生成，不请求模型或后端。 */
export function generateSessionTitle(message: string, _seed = message): string {
  const attachmentMarker = '【附件素材】';
  const [question = '', attachmentBlock = ''] = message.split(attachmentMarker, 2);
  let text = question
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();

  if (!text && attachmentBlock) {
    const path = attachmentBlock.match(/outputs\/([^\s]+)/)?.[1] || '';
    const filename = path.split('/').pop() || '上传素材';
    text = `处理附件 ${filename}`;
  }

  text = cleanTitleClause(text);
  const focusClause = chooseFocusClause(text);
  const baseTitle = focusClause
    .replace(/^(.+?)配置的?是什么模型$/i, '$1模型配置')
    .replace(/^对(.+?)进行/g, '$1')
    .replace(/然后(?:再)?(?:对)?/g, '')
    .replace(/进行|这个|一下/g, '')
    .replace(/(?:怎么|如何|怎样)(?:去)?/g, '')
    .replace(/(?:是不是|是否|是什么|有哪些|有啥)$/g, '')
    .replace(/[吗么呢吧啊呀]+$/g, '')
    .replace(/[，,、：:\s]+$/g, '')
    .trim();

  const core = Array.from(semanticTopic(text, baseTitle || '新对话'))
    .slice(0, 18).join('')
    .replace(/(?:问题排查|故障分析|异常|问题|优化|改进|分析|检查|制作|生成|发布)$/g, '')
    .trim() || '新对话';
  const intent = titleIntent(text);
  const titles: Record<TitleIntent, string> = {
    issue: `${core}问题排查`,
    create: /(?:文案|脚本|方案)$/.test(core) ? core : `${core}制作`,
    optimize: `${core}优化`,
    publish: `${core}发布`,
    inspect: `${core}分析`,
    general: core,
  };
  const title = titles[intent] || core;
  const chars = Array.from(title);
  return chars.length > TITLE_MAX_CHARS
    ? `${chars.slice(0, TITLE_MAX_CHARS).join('')}…`
    : title;
}

export function updateSessionTitle(session: ChatSession): void {
  const first = Array.isArray(session.messages) ? session.messages[0] : undefined;
  if (first && session.title === 'New Chat') {
    session.title = generateSessionTitle(first.content || '', session.id);
  }
}
