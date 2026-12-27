import type { ChatMessage, ChatSession } from './store';

const FORMAT = 'supermarketing-chat-recovery';
const VERSION = 1;
export const CHAT_RECOVERY_MAX_BYTES = 2 * 1024 * 1024;

const invalidFile = '聊天恢复文件格式无效';
const activeSession = '请等待当前对话和重试结束后再导出或恢复';
const isString = (value: unknown): value is string => typeof value === 'string';
const isBoolean = (value: unknown): value is boolean => typeof value === 'boolean';
const isTimestamp = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0;

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function optional(value: unknown, validate: (value: unknown) => boolean): boolean {
  return value === undefined || validate(value);
}

function every(value: unknown, validate: (value: unknown) => boolean): boolean {
  return Array.isArray(value) && value.every(validate);
}

function isQuestionOption(value: unknown): boolean {
  return isRecord(value) && isString(value.label) && optional(value.description, isString);
}

function isQuestionItem(value: unknown): boolean {
  return isRecord(value) && isString(value.questionId) && isString(value.question)
    && optional(value.header, isString) && optional(value.multiSelect, isBoolean)
    && optional(value.options, options => every(options, isQuestionOption));
}

function isQuestion(value: unknown): boolean {
  return isRecord(value) && isString(value.id) && every(value.questions, isQuestionItem)
    && optional(value.status, isString) && optional(value.continued, isBoolean)
    && optional(value.retryable, isBoolean)
    // The gateway emits null when a question's deadline is unavailable.
    && (value.expiresAtMs === null || optional(value.expiresAtMs, isTimestamp))
    && optional(value.createdAtMs, isTimestamp);
}

function isAttachment(value: unknown): boolean {
  return isRecord(value) && isString(value.id) && isString(value.name) && isString(value.path)
    && optional(value.sha256, digest => isString(digest) && /^[a-f0-9]{64}$/.test(digest));
}

function isIdeaSnapshot(value: unknown): boolean {
  return isRecord(value) && isString(value.title) && isString(value.note);
}

function isChatMessage(value: unknown): value is ChatMessage {
  return isRecord(value) && (value.role === 'user' || value.role === 'assistant')
    && isString(value.content) && optional(value.agentContent, isString)
    && optional(value.uncertain, isBoolean)
    && optional(value.stopReviewPending, isBoolean)
    && optional(value.failedRetryTurnId, isSessionId)
    && optional(value.turnId, isSessionId)
    && optional(value.generationTurnId, isSessionId)
    && optional(value.generation, generation => isRecord(generation)
      && optional(generation.skill, isString)
      && optional(generation.expectedDigest, value => isString(value) && /^[a-f0-9]{64}$/.test(value))
      && optional(generation.retryTurnId, isSessionId))
    && optional(value.ideaId, isString) && optional(value.ideaSnapshot, isIdeaSnapshot)
    && optional(value.thinking, isString) && optional(value.activity, isString)
    && optional(value.attachments, attachments => every(attachments, isAttachment))
    && optional(value.questions, questions => every(questions, isQuestion));
}

function isSessionId(value: unknown): value is string {
  return isString(value) && value.length > 0 && value.length <= 128 && !/[^a-z0-9_-]/i.test(value)
    && !Object.hasOwn(Object.prototype, value);
}

function isChatObject(value: unknown, session: string) {
  if (!isRecord(value) || !isRecord(value.ref) || !isString(value.title) ||
    !isString(value.target) || !value.target.startsWith('#/') || !isString(value.inbox) ||
    !value.inbox.startsWith('#/tasks/detail?')) return false;
  const ref = value.ref;
  if (!['kind', 'id', 'reference', 'revision', 'operationId', 'requestId', 'status', 'at']
    .every(key => isString(ref[key]))) return false;
  if (!isString(ref.accountId) || (ref.accountId && typeof ref.bindingGeneration !== 'number')) return false;
  const scope = ref.accountId ? ref.accountId + '_' + ref.bindingGeneration : 'local';
  return session.startsWith('smc_' + scope + '_') && !session.slice(scope.length + 5).includes('_')
    && (ref.accountId ? Number.isSafeInteger(ref.bindingGeneration) : ref.bindingGeneration === null);
}

function validateSession(value: unknown): asserts value is ChatSession {
  if (!isRecord(value)) throw new Error(invalidFile);
  if (value.pendingTurnId !== undefined || value.retryBackup !== undefined) {
    throw new Error(activeSession);
  }
  if (!isSessionId(value.id) || !isString(value.title) || !isTimestamp(value.created)
    || !Array.isArray(value.messages) || value.messages.length === 0 || !value.messages.every(isChatMessage)
    || !optional(value.persona, isString) || !optional(value.sessionKey, isString)
    || !optional(value.archived, isBoolean)
    || (value.object !== undefined && !isChatObject(value.object, value.id))) {
    throw new Error(invalidFile);
  }
}

function checkSize(text: string): void {
  if (text.length > CHAT_RECOVERY_MAX_BYTES || new TextEncoder().encode(text).length > CHAT_RECOVERY_MAX_BYTES) {
    throw new Error('聊天恢复文件超过 2 MB');
  }
}

export function encodeChatRecovery(session: ChatSession, lastTurnId: string): string {
  validateSession(session);
  if (!isSessionId(lastTurnId)) throw new Error('未找到已完成的原请求。');
  const text = JSON.stringify({ format: FORMAT, version: VERSION, lastTurnId, session });
  checkSize(text);
  return text;
}

export function decodeChatRecovery(text: string): { session: ChatSession; lastTurnId: string } {
  checkSize(text);
  let file: unknown;
  try {
    // Parsing with a reviver also rejects deeply nested JSON beyond the engine's traversal limit.
    file = JSON.parse(text, (key, value: unknown) => {
      if (key === '__proto__') throw new Error(invalidFile);
      return value;
    });
  } catch {
    throw new Error(invalidFile);
  }
  if (!isRecord(file) || file.format !== FORMAT) throw new Error(invalidFile);
  if (file.version !== VERSION) throw new Error('不支持此版本的聊天恢复文件');
  if (!isSessionId(file.lastTurnId)) throw new Error(invalidFile);
  validateSession(file.session);
  return { session: file.session, lastTurnId: file.lastTurnId };
}
