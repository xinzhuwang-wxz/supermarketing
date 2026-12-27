import { mediaUrl } from './api';
import { isVideo, missingSourceCover, readingOrder, textWithTags, type Draft, type Manuscript } from './manuscripts';
import { renderMarkdown } from './sanitize';

export type Placements = Record<string, number>;
export const paragraphs = (body: string) => body.trim().split(/\r?\n(?:[ \t]*\r?\n)+/).filter(Boolean);

export function lacksCover(source: Manuscript, draft: Pick<Draft, 'media' | 'coverMissing'>) {
  return draft.coverMissing === true || missingSourceCover(source, draft.media);
}

export function captionsFor(source: Manuscript, draft: Draft, layout: Placements) {
  const original = new Map(readingOrder(source).images.map(i => [i.path, i.caption]));
  return Object.fromEntries(Object.keys(layout).map(path => [path, draft.captions?.[path] ?? original.get(path) ?? '']));
}

export function positions(source: Manuscript, draft: Pick<Draft, 'body' | 'media' | 'placements' | 'coverMissing'>): Placements {
  const count = paragraphs(draft.body).length;
  const original = new Map(readingOrder(source).images.filter(i => !i.cover).map(i => [i.path, i.after]));
  const start = lacksCover(source, draft) ? 0 : 1;
  return Object.fromEntries(draft.media.slice(start).filter(p => !isVideo(p)).map(p => {
    const after = draft.placements?.[p] ?? original.get(p) ?? count;
    return [p, Math.max(0, Math.min(count, after))];
  }));
}

// Keep an illustration next to its paragraph when blank-line edits insert or remove blocks.
export function moveAnchors(oldBody: string, body: string, layout: Placements): Placements {
  const before = paragraphs(oldBody), after = paragraphs(body);
  const delta = after.length - before.length;
  if (body === oldBody || !Object.keys(layout).length) return layout;
  // Reordering by pasting into the plain-text editor can leave the count unchanged.
  // Match only unique paragraphs. Repeated lines have no stable identity here.
  const unique = (rows: string[]) => {
    const result = new Map<string, number>();
    rows.forEach((line, i) => result.set(line, result.has(line) ? -1 : i + 1));
    return result;
  };
  const was = unique(before), now = unique(after);
  let start = 0, end = before.length;
  while (start < before.length && before[start] === after[start]) start++;
  while (end > start && end + delta > start && before[end - 1] === after[end + delta - 1]) end--;
  return Object.fromEntries(Object.entries(layout).map(([path, n]) => {
    const line = before[n - 1];
    const match = was.get(line) === n ? now.get(line) : undefined;
    const fallback = n <= start ? n : n > end ? n + delta : Math.min(n, end + delta);
    return [path, match && match > 0 ? match : fallback];
  }));
}

async function embeddedImage(path: string) {
  const response = await fetch(mediaUrl(path));
  if (!response.ok) throw Error('正文配图没有加载成功，请检查图片后再复制');
  const blob = await response.blob();
  if (!/^image\/(png|jpe?g|webp|gif|bmp|avif)$/i.test(blob.type)) throw Error('请检查正文图片格式');
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(Error('无法读取图片'));
    reader.onabort = () => reject(Error('图片读取已取消'));
    reader.onload = () => typeof reader.result === 'string' ? resolve(reader.result) : reject(Error('无法读取图片'));
    reader.readAsDataURL(blob);
  });
}

export async function articleHtml(source: Manuscript, draft: Draft, layout: Placements) {
  const section = document.createElement('section');
  section.style.cssText = 'font-size:16px;line-height:1.85;color:#242424;overflow-wrap:anywhere';
  const captions = captionsFor(source, draft, layout);
  const blocks = paragraphs(textWithTags(draft));
  for (let i = 0; i <= blocks.length; i++) {
    if (i) {
      const block = document.createElement('section');
      block.innerHTML = renderMarkdown(blocks[i - 1], true);
      block.style.margin = '0 0 18px';
      section.append(block);
    }
    for (const path of draft.media.filter(path => layout[path] === i)) {
      const image = document.createElement('img');
      image.src = await embeddedImage(path);
      await image.decode();
      image.alt = captions[path] || '';
      image.style.cssText = 'display:block;width:100%;height:auto;margin:16px auto 6px';
      section.append(image);
      if (image.alt) {
        const caption = document.createElement('p');
        caption.style.cssText = 'font-size:13px;color:#777;line-height:1.6;margin:0 0 18px';
        caption.textContent = image.alt;
        section.append(caption);
      }
    }
  }
  return new Blob([section.outerHTML], {type:'text/html'});
}

export async function downloadImages(source: Manuscript, draft: Draft, layout: Placements) {
  const media = draft.media.filter(p => !isVideo(p));
  const hasCover = draft.format !== 'article' || !lacksCover(source, draft);
  if (draft.format === 'article') media.sort((a, b) => (layout[a] ?? -1) - (layout[b] ?? -1));
  const base = location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '');
  const res = await fetch(base + '/api/manuscripts/' + encodeURIComponent(source.id) + '/images.zip', {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({media,hasCover}),
  });
  if (!res.ok) throw Error('下载失败，请核对图片是否仍在素材库中');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(await res.blob());
  link.download = (draft.title || '稿件').slice(0, 48) + '-配图.zip';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

export type ArticleBlock = { kind: 'text'; text: string } | { kind: 'image'; path: string };

// Only the editor uses a flat block list. Persist the existing Markdown and media fields.
export function articleBlocks(draft: Draft, layout: Placements): ArticleBlock[] {
  const blocks: ArticleBlock[] = [];
  const parts = paragraphs(draft.body);
  for (let i = 0; i <= parts.length; i++) {
    if (i) blocks.push({kind: 'text', text: parts[i - 1]});
    for (const path of draft.media) if (layout[path] === i) blocks.push({kind:'image', path});
  }
  return blocks;
}

export function blockPatch(blocks: ArticleBlock[], cover: string | undefined) {
  const media = cover ? [cover] : [];
  const placements: Placements = {};
  const parts: string[] = [];
  for (const block of blocks) {
    if (block.kind === 'text') parts.push(...paragraphs(block.text));
    else {
      placements[block.path] = parts.length;
      media.push(block.path);
    }
  }
  return { body:parts.join('\n\n'), media, placements, coverMissing:!cover && media.length > 0 };
}

export function moveBlock(blocks: ArticleBlock[], from: number, slot: number) {
  if (from < 0 || from >= blocks.length || slot < 0 || slot > blocks.length || slot === from || slot === from + 1) return blocks;
  const next = blocks.slice();
  const [moving] = next.splice(from, 1);
  next.splice(slot > from ? slot - 1 : slot, 0, moving);
  return next;
}

// A picture remains independently movable. Moving its paragraph includes all its pictures.
function endOfGroup(blocks: ArticleBlock[], index: number) {
  let end = index + 1;
  while (blocks[end]?.kind === 'image') end++;
  return end;
}

export function adjacentSlot(blocks: ArticleBlock[], index: number, direction: -1 | 1) {
  if (blocks[index].kind === 'image') return direction < 0 ? index - 1 : index + 2 <= blocks.length ? index + 2 : -1;
  if (direction < 0) {
    let previous = index - 1;
    while (blocks[previous]?.kind === 'image') previous--;
    return previous;
  }
  const next = endOfGroup(blocks, index);
  return next === blocks.length ? -1 : endOfGroup(blocks, next);
}

export function moveGroup(blocks: ArticleBlock[], from: number, slot: number) {
  if (blocks[from]?.kind !== 'text') return moveBlock(blocks, from, slot);
  if (slot < 0 || slot > blocks.length) return blocks;
  while (blocks[slot]?.kind === 'image') slot++;
  const end = endOfGroup(blocks, from);
  if (slot >= from && slot <= end) return blocks;
  const next = blocks.slice();
  const group = next.splice(from, end - from);
  next.splice(slot < from ? slot : slot - group.length, 0, ...group);
  return next;
}

export function restyle(blocks: ArticleBlock[], index: number, prefix: string) {
  const item = blocks[index];
  if (item?.kind !== 'text' || /[\n|]/.test(item.text)) return blocks;
  const next = blocks.slice();
  next[index] = {kind: 'text', text: prefix + item.text.replace(/^(?:#{1,6}\s+|>\s*)/, '')};
  return next;
}

export function combineParagraphs(blocks: ArticleBlock[], index: number) {
  const previous = adjacentSlot(blocks, index, -1);
  const first = blocks[previous], second = blocks[index];
  if (first?.kind !== 'text' || second?.kind !== 'text' ||
      [first.text, second.text].some(text => /^\s*(?:#|>|[-+*]\s|\d+[.)]\s)|[|]/m.test(text))) return blocks;
  const next = blocks.slice();
  next[previous] = {kind:'text', text:first.text + '\n' + second.text};
  next.splice(index, 1);
  return next;
}

export async function downloadArticle(source: Manuscript, draft: Draft, layout: Placements, active: () => boolean) {
  const html = await articleHtml(source,draft,layout);
  if (!active()) return;
  const head = document.createElement('h1');
  head.textContent = draft.title;
  const link = document.createElement('a');
  const policy = "default-src 'none'; img-src data:; style-src 'unsafe-inline'";
  const page = new Blob([
    '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
    '<meta http-equiv="Content-Security-Policy" content="'+policy+'">',
    '<main style="margin:auto;max-width:680px;overflow-wrap:anywhere">',head.outerHTML,html,'</main>',
  ],{type:'text/html'});
  link.href = URL.createObjectURL(page);
  link.download = draft.title.slice(0,48)+'-预览.html';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}
