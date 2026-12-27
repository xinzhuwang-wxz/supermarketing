// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { marked, Tokenizer } from 'marked';
import DOMPurify from 'dompurify';

marked.setOptions({ breaks: true, gfm: true });
marked.use({
  tokenizer: {
    url(source) {
      // A bare URL in Chinese prose ends at full-width sentence punctuation.
      // Explicit Markdown links keep their full destination.
      const token = Tokenizer.prototype.url.call(this, source);
      if (!token) return undefined;
      const boundary = token.raw.search(/[，。；！？（）【】「」]/u);
      return boundary < 0 ? token : Tokenizer.prototype.url.call(this, token.raw.slice(0, boundary));
    },
  },
});

/** 把 markdown 渲染成【已消毒】的 HTML。所有 dangerouslySetInnerHTML 都应走这里，防 XSS。 */
export function renderMarkdown(md: string, deferMedia = false): string {
  if (!md) return '';
  const raw = marked.parse(md) as string;
  return deferMedia ? DOMPurify.sanitize(raw, { FORBID_TAGS: ['img', 'picture', 'video', 'audio', 'source'] })
    : DOMPurify.sanitize(raw);
}

/** Render a channel draft locally with explicitly mapped, approved original images. */
export function renderChannelPreview(html: string, localImageUrls: ReadonlyMap<string, string | null>): string {
  const template = document.createElement('template');
  template.innerHTML = html;
  const clean = DOMPurify.sanitize(template.content, {
    RETURN_DOM_FRAGMENT: true,
    ALLOWED_TAGS: ['main', 'article', 'section', 'h1', 'h2', 'h3', 'h4', 'p', 'br', 'hr', 'blockquote',
      'strong', 'em', 'b', 'i', 'ul', 'ol', 'li', 'table', 'thead', 'tbody', 'tr', 'th', 'td',
      'figure', 'figcaption', 'img', 'pre', 'code', 'span', 'div'],
    ALLOWED_ATTR: ['alt', 'src'],
    ALLOW_DATA_ATTR: false,
    ALLOW_ARIA_ATTR: false,
    FORBID_TAGS: ['style', 'title', 'template'],
  });
  for (const image of clean.querySelectorAll('img')) {
    const local = localImageUrls.get(image.getAttribute('src') ?? '');
    if (local) {
      image.setAttribute('src', local);
    } else {
      const placeholder = clean.ownerDocument.createElement('p');
      placeholder.textContent = '此处图片无法唯一对应已审原图，请核对图片映射。';
      image.replaceWith(placeholder);
    }
  }
  const container = clean.ownerDocument.createElement('div');
  container.append(clean);
  return container.innerHTML;
}
