import { directlyReviewed } from './approval'
import { matchesTaskOwner } from './manuscriptFocus'
import { request } from './api';
import { adaptPreview } from './manuscriptAdaptation';
import { generationStatus, type GenerationResult, type GenerationReview } from './generationContract';

export const channels = {
  'wechat-oa': { label: '公众号', url: 'https://mp.weixin.qq.com/', formats: ['article', 'video'] },
  xiaohongshu: { label: '小红书', url: 'https://creator.xiaohongshu.com/publish/publish?source=official', formats: ['image', 'text'] },
  douyin: { label: '抖音', url: 'https://creator.douyin.com/', formats: ['image', 'text'] },
  kuaishou: { label: '快手', url: 'https://cp.kuaishou.com/article/publish/video', formats: ['image', 'video'] },
  'weixin-channels': { label: '视频号', url: 'https://channels.weixin.qq.com/platform/post/create', formats: ['video'] },
  bilibili: { label: 'B站', url: 'https://member.bilibili.com/', formats: ['video'] },
  zhihu: { label: '知乎', url: 'https://zhuanlan.zhihu.com/write', formats: ['article'] },
  juejin: { label: '掘金', url: 'https://juejin.cn/editor/drafts/new?v=2', formats: ['article'] },
  toutiao: { label: '今日头条', url: 'https://mp.toutiao.com/profile_v4/graphic/publish', formats: ['article'] },
  'twitter-x': { label: '推特 X', url: 'https://x.com/compose/post', formats: ['text'] },
} as const;
export const formats = { article: '文章', image: '图文', text: '文字', script: '口播脚本', video: '视频' };
export const modes = { style: '风格迁移', original: '原文直发', rewrite: '平台重写', skill: '指定技能' };
export const states = { draft: '待审核', reviewed: '已审核', scheduled: '已排期', handed_off: '已交接', published: '已回填' };
export type Channel = keyof typeof channels;
export type TextMedia = { title: string; body: string; media: string[] };
export type VisualReview = { kind: 'source' | 'chart' | 'illustration' | 'none'; reason: string };
export type ImageEvidence = { source: string; license: string };
export type Draft = TextMedia & {
  summary?: string;
  imageEvidence?: Record<string, ImageEvidence>;
  visualReview?: VisualReview | null;
  sourceGenerationId?: string;
  placements?: Record<string, number>;
  captions?: Record<string, string>;
  coverMissing?: boolean;
  platform: Channel; tags: string; accountId: string; mode: keyof typeof modes;
  skill: string; format: keyof typeof formats; requestOnly: boolean;
};
export type Variant = Draft & GenerationResult & {
  id: string; revision: number; status: keyof typeof states; date?: string; time?: string;
  calendarStamp?: string; packagePath?: string; url?: string;
  mediaHashes?: string[];
  generationNeedsRevision?: boolean;
  ownerEpoch?: number;
  creationAccountId?: string; editorialGeneration?: number | null;
  manualOnly?: boolean; publishTargetChosen?: boolean; publishTargetGeneration?: number | null; receiptSource?: string;
};
export type Manuscript = TextMedia & GenerationResult & {
  creationReceipt?: { accountId?: string; bindingGeneration?: number | null; platform?: string }
  id: string; variants: Variant[]; source: string; sourceId: string; sourceVersion: string; metadata?: Record<string, unknown>;
  createdAt: string; updatedAt: string; latestId?: string; changedVariantId?: string; sourceBlock?: string;
  mediaHashes?: string[]; originalMediaHasCover?: boolean;
  manualPublication?: { date: string };
};
export type Action = 'review' | 'schedule' | 'handoff' | 'record';
export type Account = { accountId: string; platform: string; displayName: string; bindingGeneration?: number };
export type PublishTarget = Account & { subject?: string | null; bindingGeneration: number; browserDraft?: boolean; draftPreparation: boolean };

export function isChannel(value: unknown): value is Channel {
  return typeof value === 'string' && Object.hasOwn(channels, value);
}

export function sourceChannel(source: Manuscript): Channel | undefined {
  const key = source.metadata?.platform;
  if (isChannel(key)) return key;
}

export function sourceField(source: Manuscript, key: string): string {
  const value = source.metadata?.[key];
  return typeof value === 'string' ? value : '';
}

export function editionDay(item: Manuscript) {
  const created = new Date(item.createdAt);
  if (!Number.isFinite(created.getTime())) return '';
  return new Date(created.getTime() - created.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

export function filterLibrary(items: Manuscript[], source: string, day: string, query: string) {
  const term = query.toLowerCase().trim();
  return items.filter(item => (!source || item.source === source) && (!day || editionDay(item) === day)
    && [item.title, item.body, item.source, sourceField(item, 'edition')].some(value => value.toLowerCase().includes(term)));
}

function originalImage(item: Manuscript, index: number): Record<string, unknown> {
  const images = item.metadata?.images;
  const value = Array.isArray(images) ? images[index] : undefined;
  return value && typeof value === 'object' ? value : {};
}

export function missingSourceCover(item: Manuscript, media = item.media) {
  if (item.originalMediaHasCover === undefined) return false;
  return !media[0] || (!item.originalMediaHasCover && item.media.includes(media[0]));
}

export type OriginalImage = {path: string; index: number; cover: boolean; caption: string; after: number};

export function readingOrder(item: Manuscript) {
  const paragraphs = item.body.trim().split(/\r?\n(?:[ \t]*\r?\n)+/).filter(Boolean);
  const images: OriginalImage[] = [];
  item.media.forEach((path, index) => {
    if (isVideo(path)) return;
    const info = originalImage(item, index);
    const cover = info.role === 'cover' || (item.originalMediaHasCover === undefined && !index && !info.role);
    const caption = typeof info.caption === 'string' ? info.caption : typeof info.alt === 'string' ? info.alt : '';
    const after = typeof info.after === 'number' && Number.isInteger(info.after)
      && info.after > 0 && info.after <= paragraphs.length ? info.after : paragraphs.length;
    images.push({path, index, cover, caption, after: cover ? 0 : after});
  });
  return {paragraphs, images};
}

export function isHistory(version: Pick<Variant, 'platform' | 'format'>) {
  return !channels[version.platform]?.formats.some(format => format === version.format);
}

export function belongsToAccount(row: Variant, account?: Account) {
  const owners = [row.accountId, row.creationAccountId, row.generationContract?.accountId].filter(Boolean)
  return !owners.length || owners.every(id => id === account?.accountId)
}

export function preferredVersion(versions: Variant[], id?: string, account?: Account) {
  if (id === 'new') return undefined
  const visible = versions.filter(v => belongsToAccount(v, account))
  if (id) return visible.find(v => v.id === id)
  const active = visible.filter(v => !isHistory(v))
  const own = active.filter(v => account && v.accountId === account.accountId && !v.generationUnavailable)
  const bound = own.filter(v => v.publishTargetChosen && !v.manualOnly && v.publishTargetGeneration === account?.bindingGeneration)
  const article = (v: Variant) => v.platform === 'wechat-oa' && v.format === 'article' && !v.requestOnly
  const latest = bound.findLast(article)
  // Older imports may have created a second copy which was bound later. Never reorder distinct edits.
  if (latest?.status === 'draft' && !latest.summary?.trim()) {
    const complete = bound.findLast(row => article(row) && (row.status === 'draft' || row.status === 'reviewed') &&
      !!row.summary?.trim() &&
      row.title === latest.title && row.body === latest.body && !row.generationNeedsRevision && !row.coverMissing &&
      matchesTaskOwner(row, account) && (directlyReviewed(row) || row.status === 'reviewed' && generationStatus(row) === 'passed'))
    if (complete) return complete
  }
  return latest ?? own.findLast(article) ?? active.findLast(article) ??
    own.findLast(v => v.format === 'image') ?? active.findLast(v => v.format === 'image') ?? own.at(-1) ?? active.at(-1)
}

export const isVideo = (path: string) => /\.(mp4|m4v|mov|webm|mkv|avi)$/i.test(path);

export function sourceMediaFor(media: string[], format: Draft['format']) {
  if (format === 'text') return [];
  return format === 'image' || format === 'article' ? media.filter(path => !isVideo(path)) : media;
}

export function channelHint(platform: Channel, format: Draft['format']) {
  switch (platform) {
    case 'kuaishou': return format === 'image' ? '快手图文 · 核对图片顺序和封面，再到快手创作者服务平台提交。' : '快手视频 · 核对成片、标题和描述。';
    case 'weixin-channels': return '视频号 · 正文用作视频描述，上传成片后核对话题。';
    case 'bilibili': return 'B站 · 正文用作视频简介，投稿时请核对分区、封面和标签。';
    case 'zhihu': return '知乎文章 · 在专栏编辑器中核对正文、配图位置和引用。';
    case 'juejin': return '掘金文章 · 保留 Markdown 和代码块，交接后请在编辑器选择分类和标签。';
    case 'toutiao': return '今日头条文章 · 在头条号后台插入配图，核对标题与话题。';
    case 'twitter-x': return '推特 X · 标题、正文和话题合并后建议不超过 280 字。文字稿不含附件，长度以平台校验为准。';
    default: return '';
  }
}

export function reviewMediaIssue({ platform, format, media }: Pick<Draft, 'platform' | 'format' | 'media'>) {
  if (format === 'video' && (media.length !== 1 || !/\.(mp4|m4v|mov|webm)$/i.test(media[0]))) {
    return channels[platform].label + '视频稿可先保存。审核前请仅保留一条成片。';
  }
  if (platform === 'kuaishou' && format === 'image' && (!media.length || media.some(path => !/\.(png|jpe?g|bmp|webp|gif|avif|svg)$/i.test(path)))) {
    return '快手图文可先保存。审核前请添加至少一张图片。';
  }
  return '';
}

export function moveToCover(media: string[], index: number) {
  if (index <= 0 || index >= media.length) return media;
  return [media[index], ...media.slice(0, index), ...media.slice(index + 1)];
}

export function imageEvidenceFor(source: Manuscript, draft: Draft, path: string): ImageEvidence {
  if (draft.imageEvidence?.[path]) return draft.imageEvidence[path];
  const image = originalImage(source, source.media.indexOf(path));
  return {
    source: typeof image.source === 'string' ? image.source : '',
    license: typeof image.license === 'string' ? image.license : '',
  };
}

export function draftFrom(source: Manuscript, platform: Channel, version?: Variant, active?: Account): Draft {
  const { title, body, media } = version ?? source;
  const sameChannel = sourceChannel(source) === platform;
  const creator = source.source === 'manual' && active?.platform === platform && !sourceField(source, 'accountId')
    ? active.accountId : '';
  const format = version?.format ?? channels[platform].formats[0];
  return { platform, title, body, sourceGenerationId: undefined,
    summary: version?.summary ?? (sourceField(source, 'summary') || undefined), imageEvidence: version?.imageEvidence, visualReview: version?.visualReview,
    placements: version?.placements ?? undefined,
    captions: version?.captions ?? undefined, coverMissing: version?.coverMissing, media: version ? media : sourceMediaFor(media, format), tags: version?.tags ?? (sameChannel ? sourceField(source, 'tags') : ''),
    accountId: version?.accountId ?? ((sameChannel ? sourceField(source, 'accountId') : '') || creator),
    mode: version?.mode ?? 'style', skill: version?.skill ?? '', format,
    requestOnly: version?.requestOnly ?? false };
}

export function textWithTags({ body, tags }: Pick<Draft, 'body' | 'tags'>): string {
  const extra = tags.split(/[,，]/).map(tag => tag.trim().replace(/^#+/, '')).filter(tag => tag && !body.includes('#' + tag));
  return extra.length ? body + '\n\n' + [...new Set(extra)].map(tag => '#' + tag).join(' ') : body;
}

export function publicationCopy(draft: Draft) {
  const body = textWithTags(draft);
  return draft.platform === 'twitter-x' ? [draft.title, body].filter(Boolean).join('\n') : body;
}

const write = <T>(url: string, data: object, method = 'POST', signal?: AbortSignal) =>
  request<T>(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data), signal });
const root = '/api/manuscripts';
const versions = (id: string) => root + '/' + encodeURIComponent(id) + '/variants';

export const manuscripts = {
  list: () => request<{ items: Manuscript[] }>(root),
  get: (id: string, signal?: AbortSignal) =>
    request<Manuscript>(root + '/' + encodeURIComponent(id), { signal }),
  create: (source: TextMedia, seed?: { accountId?: string; sourceGenerationId?: string; platform?: string; tags?: string; metadata?: Record<string, unknown>; nonce: number }) =>
    write<Manuscript>(root, seed ? { ...source, sourceGenerationId: seed.sourceGenerationId, source: '账号创作', sourceId: [seed.accountId, seed.nonce].join(':'),
      metadata: { ...seed.metadata, accountId: seed.accountId, platform: seed.platform, tags: seed.tags } } : source),
  save: (id: string, draft: Draft, version?: Variant) => write<Manuscript>(versions(id), {
    ...draft, skill: draft.mode === 'skill' ? draft.skill : '', id: version?.id, revision: version?.revision,
    imageEvidence: draft.imageEvidence && Object.fromEntries(Object.entries(draft.imageEvidence)
      .filter(([path]) => draft.media.includes(path) && draft.placements?.[path] != null)),
  }, 'PUT'),
  bodyPath: (id: string, version: Pick<Variant, 'id' | 'revision'>) =>
    versions(id) + '/' + encodeURIComponent(version.id) + '/body.md?revision=' + version.revision,
  checkGeneration: (id: string, version: Variant, generationReview?: GenerationReview) =>
    write<GenerationResult>(versions(id) + '/' + encodeURIComponent(version.id) + '/generation-check',
      { revision: version.revision, generationReview }),
  publishTargets: (signal?: AbortSignal) =>
    request<{ accounts: PublishTarget[] }>(root + '/publish-targets', { signal }),
  setPublishTarget: (id: string, version: Variant, accountId: string, bindingGeneration?: number) =>
    write<Manuscript>(versions(id) + '/' + encodeURIComponent(version.id) + '/target-account',
      { revision: version.revision, accountId, bindingGeneration, confirmed: true }, 'PUT'),
  finalizeWeChat: (id: string, version: Variant, accountId: string, bindingGeneration: number) =>
    write<{ item: Manuscript; draft: { receipt?: { draft?: boolean; media_id?: string } } | null; message: string }>(
      versions(id) + '/' + encodeURIComponent(version.id) + '/finalize-wechat',
      { revision: version.revision, accountId, bindingGeneration, confirmed: true }),
  action: (id: string, version: Variant, action: Action, fields: { date?: string; time?: string; url?: string }) =>
    write<Manuscript>(versions(id) + '/' + encodeURIComponent(version.id) + '/' + action,
      { ...fields,
        revision: version.revision, calendarStamp: version.calendarStamp, confirmed: true }),
  adapt: (source: Manuscript, draft: Draft, persona: string, style: string, signal: AbortSignal,
    context?: { basis?: Variant; version?: Variant; bindingGeneration?: number }) =>
    adaptPreview({
      manuscriptId: source.id, sourceVersion: source.sourceVersion,
      basisId: context?.basis?.id, basisRevision: context?.basis?.revision,
      targetId: context?.version?.id, targetRevision: context?.version?.revision,
      title: source.title, body: source.body, media: draft.media, mode: draft.mode, platform: draft.platform,
      format: draft.format, targetAccountId: draft.accountId, bindingGeneration: context?.bindingGeneration,
      persona, style, tags: draft.tags, skill: draft.mode === 'skill' ? draft.skill : undefined,
    }, signal),
};
