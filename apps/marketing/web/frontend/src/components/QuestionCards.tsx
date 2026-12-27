// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { ChatQuestion, ChatQuestionItem } from '../lib/api';
import { answerQuestion, questionStatus } from '../lib/api';

/**
 * ask_user 问答题卡片。
 *
 * OpenClaw 的 ask_user 一次可带 1-3 个问题（question.questions[]）。gateway 的
 * question.resolve 要求 answers 里**每个问题都有答案**（单个缺失即报
 * QUESTION_INVALID_ANSWER: "question 'xxx' requires an answer"）。
 * 多问题时保留每项选择，全部选齐后由用户确认提交。
 *
 * 多选：问题对象带 multiSelect: true 时，answers[qid] 可携带多个 label
 * （gateway 对 multiSelect=false 的多值直接报 "does not allow multiple answers"，
 * 前端只按数据渲染，不绕过校验）。
 */
function QuestionCard({ question, onAnswered, onClosed }: { question: ChatQuestion; onAnswered: (resumeTurnId?: string) => void;
  onClosed?: (status: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<Record<string, string[]>>({});
  const [custom, setCustom] = useState<Record<string, string>>({});
  const [customVals, setCustomVals] = useState<Record<string, string[]>>({});
  const [showCustom, setShowCustom] = useState<Record<string, boolean>>({});
  const [now, setNow] = useState(() => Date.now());
  const [closed, setClosed] = useState('');
  const deadlineReached = !question.continued && typeof question.expiresAtMs === 'number' && now >= question.expiresAtMs;
  const status = closed || question.status || 'pending';
  const expired = deadlineReached || (status !== 'pending' && status !== 'unknown');
  const locked = busy || expired;
  const submitting = useRef(false);
  const completed = useRef(false);
  const closedCallback = useRef(onClosed);
  const answeredCallback = useRef(onAnswered);
  useLayoutEffect(() => {
    closedCallback.current = onClosed;
    answeredCallback.current = (turnId) => {
      if (completed.current) return;
      completed.current = true;
      onAnswered(turnId);
    };
  }, [onAnswered, onClosed]);

  const continued = !!question.continued && question.status === 'pending';
  const [wasContinued, setWasContinued] = useState(continued);
  if (wasContinued !== continued) {
    setWasContinued(continued);
    if (continued) {
      setClosed('');
      setError('');
    }
  }
  useLayoutEffect(() => {
    if (continued) completed.current = false;
  }, [continued]);

  useEffect(() => {
    if (status !== 'pending' || deadlineReached) return;
    let active = true;
    let polling = false;
    const tick = () => {
      if (!active) return;
      if (polling) return;
      polling = true;
      void questionStatus([question.id]).then(states => {
        polling = false;
        if (!active) return;
        const next = states[question.id];
        if (next?.resumeTurnId) {
          active = false;
          answeredCallback.current(next.resumeTurnId);
        } else if (next?.status && next.status !== 'pending' && next.status !== 'unknown') {
          active = false;
          setClosed(next.status);
          closedCallback.current?.(next.status);
        }
      });
    };
    tick();
    const timer = setInterval(() => {
      setNow(Date.now());
      tick();
    }, 5000);
    return () => { active = false; clearInterval(timer); };
  }, [question.id, question.continued, status, deadlineReached]);

  const items: ChatQuestionItem[] = question.questions || [];
  const valsOf = (it: ChatQuestionItem): string[] => selected[it.questionId] || [];
  const allAnswered = items.length > 0 && items.every((it) => valsOf(it).length > 0);

  const pick = (it: ChatQuestionItem, label: string) => {
    setSelected((s) => {
      const cur = s[it.questionId] || [];
      const next = it.multiSelect
        ? (cur.includes(label) ? cur.filter((v) => v !== label) : [...cur, label])
        : [label];
      return { ...s, [it.questionId]: next };
    });
  };

  const fillCustom = (it: ChatQuestionItem) => {
    const v = (custom[it.questionId] || '').trim();
    if (!v) return;
    setSelected((s) => {
      const cur = s[it.questionId] || [];
      return { ...s, [it.questionId]: it.multiSelect ? (cur.includes(v) ? cur : [...cur, v]) : [v] };
    });
    setCustomVals((c) => {
      const cur = c[it.questionId] || [];
      return { ...c, [it.questionId]: cur.includes(v) ? cur : [...cur, v] };
    });
  };

  const removeCustom = (it: ChatQuestionItem, v: string) => {
    setSelected((s) => ({ ...s, [it.questionId]: (s[it.questionId] || []).filter((x) => x !== v) }));
    setCustomVals((c) => ({ ...c, [it.questionId]: (c[it.questionId] || []).filter((x) => x !== v) }));
  };

  const submit = async () => {
    if (!question.continued && typeof question.expiresAtMs === 'number' && Date.now() >= question.expiresAtMs) {
      setNow(Date.now());
      return;
    }
    if (locked || !allAnswered || completed.current || submitting.current) return;
    submitting.current = true;
    setBusy(true); setError('');
    const answers: Record<string, string[]> = {};
    for (const it of items) answers[it.questionId] = valsOf(it);
    try {
      const res = await answerQuestion({ questionId: question.id, answers });
      if (completed.current) return;
      if (!res.ok && (res.expired || (res.status && res.status !== 'pending'))) {
        setClosed(res.status || 'expired');
        onClosed?.(res.status || 'expired');
        setError('该问题已过期或关闭。若仍需补充，请在聊天输入框发送答复。');
      } else if (!res.ok) setError(res.error || '提交失败');
      else answeredCallback.current(res.resumeTurnId);
    } catch (e) {
      if (!completed.current) setError(String(e));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };

  return (
    <div className="message-row assistant">
      <div className="msg-col assistant">
        <div className="question-card" tabIndex={-1} data-awaiting-answer={!expired} role="group" aria-label="答复问题">
          <div className="question-progress">
            <span>{expired?'已关闭':busy?'提交中':'等待答复'}</span>
            {items.length>1&&<span aria-live="polite">已选 {items.filter(it=>valsOf(it).length>0).length} / {items.length} 项</span>}
          </div>
          {expired ? <div className="question-card__hint">该问题已过期或关闭，无法再提交。请在聊天输入框发送补充答复。</div>
            : question.continued ? <div className="question-card__hint">
              等待时间已到，仍可提交答案。
            </div> : typeof question.expiresAtMs === 'number' && <div className="question-card__hint">
              预计截止 {new Date(question.expiresAtMs).toLocaleTimeString('zh-CN', { hour12: false })} · 剩余约 {Math.max(0, Math.ceil((question.expiresAtMs - now) / 60000))} 分钟
            </div>}
          {items.map((it, idx) => {
            const options: { label: string; description?: string }[] = it.options || [];
            const vals = valsOf(it);
            const ctl = showCustom[it.questionId];
            const cvals = customVals[it.questionId] || [];
            return (
              <div key={it.questionId} className="question-card__item">
                {idx > 0 && <div className="question-card__divider" />}
                {it.header && <div className="question-card__chip">{it.header}</div>}
                <div className="question-card__title">
                  {it.question || '请选择'}
                  {it.multiSelect && <span className="question-card__multi">可多选</span>}
                </div>
                <div className="question-card__options">
                  {options.map((opt) => (
                    <button key={opt.label} aria-pressed={vals.includes(opt.label)}
                      className={`question-card__option${vals.includes(opt.label) ? ' question-card__option--selected' : ''}`}
                      disabled={locked}
                      onClick={() => pick(it, opt.label)}>
                      <strong>{opt.label}</strong>
                      {opt.description && <span>{opt.description}</span>}
                    </button>
                  ))}
                  {cvals.map((v) => (
                    <button key={`custom-${v}`}
                      className={`question-card__option${vals.includes(v) ? ' question-card__option--selected' : ''}`}
                      disabled={locked}
                      title="点击移除" aria-pressed={vals.includes(v)}
                      onClick={() => removeCustom(it, v)}>
                      <strong>{v}</strong>
                      <span>自定义 · 点击移除</span>
                    </button>
                  ))}
                  <button className="question-card__other" disabled={locked}
                    aria-expanded={!!ctl} onClick={() => setShowCustom((s) => ({ ...s, [it.questionId]: !s[it.questionId] }))}>
                    {ctl ? '收起自定义输入' : '自行输入…'}
                  </button>
                </div>
                {ctl && (
                  <div className="question-card__custom">
                    <input
                      type="text" className="sm-field"
                      onKeyDown={event=>{
                        if(event.key==='Enter'&&!event.nativeEvent.isComposing&&event.nativeEvent.keyCode!==229){
                          event.preventDefault();fillCustom(it)
                        }
                      }}
                      disabled={locked}
                      value={custom[it.questionId] || ''}
                      aria-label={it.question || `问题 ${idx + 1} 的自定义答案`} placeholder="输入你的答案"
                      onChange={(e) => setCustom((c) => ({ ...c, [it.questionId]: e.target.value }))}
                    />
                    <button disabled={locked || !(custom[it.questionId] || '').trim()}
                      onClick={() => fillCustom(it)}>
                      填入
                    </button>
                  </div>
                )}
              </div>
            );
          })}

          {/* 单选题：选完点提交；多题：全部选齐后提交（单选/多选同一规则） */}
          {items.length === 1 ? (
            <div className="question-card__actions">
              <button className="question-card__submit" disabled={locked || !allAnswered}
                onClick={() => void submit()}>
                提交
              </button>
            </div>
          ) : (
            !expired && (
              <div className="question-card__actions">
                <button className="question-card__submit" disabled={locked||!allAnswered} onClick={() => void submit()}>
                  {allAnswered?'全部已选，提交':'请先选择全部答案'}
                </button>
              </div>
            )
          )}
          {busy && <div className="question-card__hint">正在提交答案…</div>}
          {error && <div role="alert" className="question-card__hint question-card__error">{error}</div>}
        </div>
      </div>
    </div>
  );
}

/** 流式中的 ask_user 问答题列表（一次性卡片，答完即从当前流移除）。 */
export default function QuestionCards({ questions, onDone, onClosed }: { questions: ChatQuestion[];
  onDone?: (questionId: string, resumeTurnId?: string) => void; onClosed?: (id: string, status: string) => void }) {
  const [answered, setAnswered] = useState<Record<string, ChatQuestion>>({});
  const visible = useMemo(
    () => questions.filter((q) => (!answered[q.id] || (q.continued&&q.retryable&&answered[q.id]!==q)) && q.status !== 'answered' && q.status !== 'resolved'),
    [questions, answered],
  );
  if (!visible.length) return null;
  return (
    <>
      {visible.map((q) => (
        <QuestionCard key={q.id} question={q} onClosed={status => onClosed?.(q.id, status)} onAnswered={(resumeTurnId) => {
          setAnswered((a) => ({ ...a, [q.id]: q }));
          onDone?.(q.id, resumeTurnId);   // 通知 App：此题已答，重放/恢复不再出现
        }} />
      ))}
    </>
  );
}
