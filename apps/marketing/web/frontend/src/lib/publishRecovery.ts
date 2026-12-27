/** Persist a request identity before any publication request leaves the browser. */
import { pendingCommandKey } from './pendingCommand';

export interface PendingPublication {
  platform: string;
  fingerprint: string;
  idempotencyKey: string;
  operationId?: string;
  completed?: true;
}

const STORAGE_KEY = 'supermarketing_pending_publications';

const damaged = '发布恢复记录无法读取，请保留浏览器数据并核对平台结果。';

function canonical(payload: object) {
  // The channel payload is a flat record. Media order matters.
  return JSON.stringify(Object.fromEntries(Object.entries(payload).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)));
}

function readLedger(): PendingPublication[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw === null) return [];
    const rows: unknown = JSON.parse(raw);
    if (!Array.isArray(rows)) throw Error();
    const keys = new Set<string>();
    for (const row of rows) {
      if (!row || typeof row.platform !== 'string' || !row.platform.trim()
        || typeof row.fingerprint !== 'string' || typeof row.idempotencyKey !== 'string'
        || !row.idempotencyKey.trim() || keys.has(row.idempotencyKey)
        || (row.operationId !== undefined && (typeof row.operationId !== 'string' || !row.operationId))
        || (row.completed !== undefined && row.completed !== true)) throw Error();
      if (row.completed) {
        if (!/^sent:[a-f0-9]{64}$/.test(row.fingerprint)) throw Error();
      } else {
        const input = JSON.parse(row.fingerprint);
        if (!input || typeof input !== 'object' || Array.isArray(input)) throw Error();
      }
      keys.add(row.idempotencyKey);
    }
    return rows;
  } catch {
    throw Error(damaged);
  }
}

export function pendingPublications(): PendingPublication[] {
  return readLedger().filter(row => !row.completed);
}

export type PublicationReader = { accountId: string; bindingGeneration: number; platform: string };

export function pendingForReader(reader: PublicationReader | null | undefined): PendingPublication[] {
  if (reader === undefined) return [];
  return pendingPublications().filter(row => {
    const origin = JSON.parse(row.fingerprint);
    if (reader === null) return origin.accountId == null && origin.bindingGeneration == null;
    return row.platform === reader.platform && reader.accountId === origin.accountId
      && reader.bindingGeneration === origin.bindingGeneration;
  });
}

export function checkPublicationStorage() {
  if (!globalThis.navigator?.locks?.request || !globalThis.crypto?.subtle) {
    throw Error('浏览器无法协调多窗口发布，请在本机 Chrome 中打开，或改用人工交接。');
  }
  readLedger();
}

function writeLedger(rows: PendingPublication[]) {
  const next = JSON.stringify(rows);
  try {
    localStorage.setItem(STORAGE_KEY, next);
    if (localStorage.getItem(STORAGE_KEY) !== next) throw Error();
  } catch {
    throw Error('浏览器无法保存发布记录，请检查存储空间和权限。');
  }
}

export function pendingPublicationTitle(request: PendingPublication): string | undefined {
  try {
    const payload: unknown = JSON.parse(request.fingerprint);
    if (payload && typeof payload === 'object' && 'title' in payload && typeof payload.title === 'string') {
      return payload.title;
    }
  } catch { /* An unreadable fingerprint can still be recovered using its request key. */ }
  return undefined;
}

export function pendingPublicationDraft(request: PendingPublication) {
  try {
    const draft = JSON.parse(request.fingerprint);
    if (!draft || typeof draft !== 'object' || Array.isArray(draft)
        || !['title', 'body', 'tags', 'persona'].every(key => typeof draft[key] === 'string')
        || !Array.isArray(draft.media) || !draft.media.every((path: unknown) => typeof path === 'string')
        || typeof draft.draft !== 'boolean') return undefined;
    if (draft.mediaHashes !== undefined && (!Array.isArray(draft.mediaHashes) ||
        draft.mediaHashes.length !== draft.media.length ||
        draft.mediaHashes.some((value: unknown) => typeof value !== 'string' || !/^[a-f0-9]{64}$/.test(value)))) return undefined;
    if (draft.accountId !== undefined || draft.bindingGeneration !== undefined) {
      if (request.platform !== 'douyin' || typeof draft.accountId !== 'string' || !draft.accountId
          || !Number.isSafeInteger(draft.bindingGeneration) || draft.bindingGeneration < 0) return undefined;
    }
    return draft as {
      title: string; body: string; media: string[]; mediaHashes?: string[]; tags: string; persona: string; draft: boolean;
      accountId?: string; bindingGeneration?: number;
    };
  } catch { return undefined; }
}

function intentKey(platform: string, fingerprint: string) {
  return pendingCommandKey('sent', [platform, canonical(JSON.parse(fingerprint))]);
}

// One lock per target and effective content covers lookup and initial submission.
// The shorter ledger lock serializes all read/modify/write operations across intents.
export async function withPublicationIntent<T>(platform: string, payload: object, action: () => Promise<T>) {
  checkPublicationStorage();
  const key = await intentKey(platform, JSON.stringify(payload));
  return navigator.locks.request(key, { ifAvailable: true }, lock => {
    if (!lock) throw Error('另一窗口正在提交同一稿件，请稍后查询原请求。');
    return action();
  });
}

export async function preparePublication(platform: string, payload: object, current: () => boolean = () => true) {
  checkPublicationStorage();
  const fingerprint = JSON.stringify(payload);
  const input = canonical(payload);
  const digest = await intentKey(platform, fingerprint);
  const legacy = 'mediaHashes' in payload
    ? canonical(Object.fromEntries(Object.entries(payload).filter(([key]) => key !== 'mediaHashes'))) : undefined;
  const legacyDigest = legacy && await intentKey(platform, legacy);
  return navigator.locks.request(STORAGE_KEY, () => {
    if (!current()) throw Error('稿件或发布账号已变化，请重新核对后提交。');
    const rows = readLedger();
    const matches = rows.filter(row => row.platform === platform && (row.completed
      ? row.fingerprint === digest || row.fingerprint === legacyDigest
      : [input, legacy].includes(canonical(JSON.parse(row.fingerprint)))));
    if (matches.length > 1) throw Error('此稿件有多条历史请求，请先逐条查回。');
    if (matches.length) {
      const row = matches[0];
      const lookupOnly = !row.completed && !!legacy && canonical(JSON.parse(row.fingerprint)) === legacy;
      return { request: row, created: false, lookupOnly };
    }
    const request: PendingPublication = { platform, fingerprint, idempotencyKey: crypto.randomUUID() };
    writeLedger([...rows, request]);
    return { request, created: true, lookupOnly: false };
  });
}

export async function rememberPublication(request: PendingPublication, operationId: string) {
  checkPublicationStorage();
  await navigator.locks.request(STORAGE_KEY, () => {
    const rows = readLedger();
    const row = rows.find(r => r.idempotencyKey === request.idempotencyKey);
    if (!row || row.completed) return;
    if (row.platform !== request.platform || row.fingerprint !== request.fingerprint ||
        (row.operationId && row.operationId !== operationId)) throw Error(damaged);
    row.operationId = operationId;
    writeLedger(rows);
  });
}

export async function completePublication(idempotencyKey: string, success = true) {
  checkPublicationStorage();
  await navigator.locks.request(STORAGE_KEY, async () => {
    const rows = readLedger();
    const row = rows.find(r => r.idempotencyKey === idempotencyKey);
    if (!row || row.completed) return;
    if (!success) {
      if (!row.operationId) writeLedger(rows.filter(r => r !== row));
      return;
    }
    // Keep a compact receipt after success. A delayed confirmation must not issue a new key.
    row.fingerprint = await intentKey(row.platform, row.fingerprint);
    row.completed = true;
    writeLedger(rows);
  });
}
