import { useEffect, useRef, useState, type FormEvent } from 'react';
import { request } from '../lib/api';
import { IconSearch } from './icons';
import './SourceAccounts.css';

type CommentRow = {
  id: string | number | null;
  author: string;
  content: string;
};
const previewLength = 90;
type ArticleComments = {
  accountId: string;
  bindingGeneration: number;
  articleId: string;
  sourceUrl: string;
  observedAt: string;
  comments: CommentRow[];
  readId: string;
  publications: { publicationId: string; actualTitle: string }[];
};

type Props = {
  accountId: string;
  generation: number;
  allowed: boolean;
}
export default function ZhihuArticleComments(props: Props) {
  return <CommentReader key={JSON.stringify([props.accountId, props.generation, props.allowed])} {...props} />
}
function CommentReader({ accountId, generation, allowed }: Props) {
  const [articleUrl, setArticleUrl] = useState('');
  const [result, setResult] = useState<ArticleComments | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [publicationId, setPublicationId] = useState('');
  const [savingComment, setSavingComment] = useState<string | null>(null);
  const [savedQuestions, setSavedQuestions] = useState<Record<string, boolean>>({});
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(10);
  const active = useRef<AbortController | null>(null);

  useEffect(() => () => active.current?.abort(), []);

  async function read(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!allowed || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError('');
    setResult(null);
    setPublicationId('');
    setQuery('');
    setLimit(10);
    setSavedQuestions({});
    try {
      const route = `/api/operating-accounts/${encodeURIComponent(accountId)}/auth/${generation}/comments/zhihu`;
      const response = await request<ArticleComments>(route, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ articleUrl: articleUrl.trim() }),
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      if (response.accountId !== accountId || response.bindingGeneration !== generation) {
        throw new Error('评论来源与当前经营账号不一致，请重新核对。');
      }
      setResult(response);
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : '读取评论失败。');
    } finally {
      if (active.current === controller) active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function saveQuestion(comment: CommentRow) {
    if (!allowed || !result || !publicationId || comment.id === null || active.current) return;
    const id = String(comment.id);
    const controller = new AbortController();
    active.current = controller;
    setSavingComment(id);
    setError('');
    try {
      await request('/api/feedback/zhihu-questions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ readId: result.readId, publicationId, commentId: id, text: comment.content }),
        signal: controller.signal,
      });
      if (!controller.signal.aborted) setSavedQuestions(current => ({ ...current, [id]: true }));
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : '无法记录读者问题。');
    } finally {
      if (active.current === controller) active.current = null;
      if (!controller.signal.aborted) setSavingComment(null);
    }
  }

  function download() {
    if (!allowed || !result) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(result.comments, null, 2) + '\n'], {
      type: 'application/json;charset=utf-8',
    }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `zhihu-${result.articleId}-comments.json`;
    try { link.click(); }
    finally { window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
  }

  const matches = result?.comments.filter(comment =>
    [comment.author, comment.content].some(text => text.toLowerCase().includes(query.trim().toLowerCase())),
  ) ?? [];
  const snapshot = result?.publications.find(p => p.publicationId === publicationId);
  return <section className="acct-tools acct-comments" aria-labelledby="zhihu-article-comments">
    <h3 className="sm-section-title" id="zhihu-article-comments">知乎文章评论</h3>
    {allowed ? <>
      <p>仅核对本号获授权的文章，每次最多读取 100 条根评论。</p>
      <form onSubmit={read}>
        <label>知乎文章链接
          <input className="sm-field" type="url" value={articleUrl} required disabled={busy || savingComment !== null}
            placeholder="https://zhuanlan.zhihu.com/p/…" maxLength={2048}
            onChange={event => { setArticleUrl(event.target.value); setResult(null); setError(''); }} />
        </label>
        <button type="submit" className="sm-btn sm-btn--primary" disabled={busy || savingComment !== null}>
          {busy ? '正在读取…' : '读取评论'}
        </button>
      </form>
    </> : <div className="acct-decision">
      <span className="acct-state" data-tone="warn">缺少读取权限</span>
      <p>当前绑定没有指定知乎文章的评论读取授权。请核对本号的真实认证授权和获准文章范围。</p>
    </div>}
    {error && allowed && <p role="alert">{error}</p>}
    {result && allowed && <>
      <div className="sm-actions acct-head">
        <div role="status">读取到 {result.comments.length} 条根评论
          <p>文章 {result.articleId} · <time dateTime={result.observedAt}>{new Date(result.observedAt).toLocaleString('zh-CN')}</time></p>
        </div>
        <button type="button" className="sm-btn" onClick={download}>下载评论 JSON</button>
      </div>
      {!result.comments.length ? <p>这次没有读到根评论。请核对文章链接或稍后再试。</p> :
        result.publications.length ? <>
          <label>关联实际作品
            <select className="sm-field" value={publicationId} disabled={savingComment !== null}
              onChange={event => { setPublicationId(event.target.value); setSavedQuestions({}); setError(''); }}>
              <option value="">请选择对应的作品快照</option>
              {result.publications.map(publication => <option key={publication.publicationId} value={publication.publicationId}>
                {publication.actualTitle || '未提供标题'}
                {result.publications.some(p => p !== publication && p.actualTitle === publication.actualTitle) &&
                  ' · ' + publication.publicationId.slice(0, 8)}
              </option>)}
            </select>
          </label>
          <p>{snapshot ? '问题将记入「' + snapshot.actualTitle + '」的作品反馈。' : '选择作品后，可将下方评论记为读者问题。'}</p>
        </> : <p className="acct-warning">请先在作品反馈中登记此文章的实际作品快照，再关联读者问题。</p>}
      {result.comments.length > 0 && <label className="acct-search"><IconSearch size={15}/>
        <input type="search" className="sm-field" aria-label="查找评论" placeholder="搜索评论内容或作者"
          value={query} onChange={e => {setQuery(e.target.value); setLimit(10)}}/>
      </label>}
      {query && !matches.length && <p>没有匹配的评论。请更换关键词或清除搜索。</p>}
      <ul>
        {matches.slice(0, limit).map((comment, index) => {
          const content = Array.from(comment.content);
          const unavailable = comment.id === null ? '缺少评论编号' : !comment.content.trim() ? '评论内容为空'
            : content.length > 2000 ? '评论超过 2,000 字' : '';
          return <li key={comment.id ?? index}>
            <div className="sm-actions acct-head">
              <strong>{comment.author || '作者未提供'}</strong>
              {!!result.publications.length && (unavailable ? <small>{unavailable}，无法登记</small> :
                <button type="button" className="sm-btn sm-btn--ghost"
                  disabled={!publicationId || savingComment !== null || Boolean(savedQuestions[String(comment.id)])}
                  onClick={() => void saveQuestion(comment)}>
                  {savingComment === String(comment.id) ? '正在记录…' :
                    savedQuestions[String(comment.id)] ? '已记为读者问题' : '记为读者问题'}
                </button>)}
            </div>
            <div className="acct-comment-text">{content.slice(0, previewLength).join('')}{content.length > previewLength && <details>
              <summary>展开剩余 {content.length - previewLength} 字</summary>
              {content.slice(previewLength).join('')}
            </details>}</div>
          </li>
        })}
      </ul>
      {matches.length > limit && <button className="sm-btn" type="button" onClick={() => setLimit(limit + 10)}>
        更多评论 · 还有 {matches.length - limit} 条
      </button>}
    </>}
  </section>;
}
