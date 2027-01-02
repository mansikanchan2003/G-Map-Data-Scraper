/**
 * Feedback on DISHA's answers and the "Lessons learned" view (2 Jan 2027; services/disha_chat_feedback).
 *
 * - FeedbackButtons: 👍 / 👎 under an answer; a 👎 opens a one-line "what should she have said?" box. Typed feedback
 *   in the chat ("galat hai", "aise bolo…") is caught by the server too.
 * - LessonsPanel: what feedback she got, what she learned from it (through the Claude bridge), her answer to the same
 *   question before and after, and whether she made the mistake again; admins and managers approve or turn off a
 *   lesson. Banner, stat tiles and cards, in both themes.
 */
import { useCallback, useEffect, useState } from 'react';
import { chatLessons, decideLesson, sendFeedback } from '../../api/chat';
import type { LessonItem, LessonsView } from '../../api/chat';
import { Icon, Text } from './ChatCards';

export function FeedbackButtons({ question, answer, lang }: { question: string; answer: string; lang?: string }) {
  const [vote, setVote] = useState<'up' | 'down' | null>(null);
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState('');
  const [said, setSaid] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const send = async (v: 'up' | 'down', text = '') => {
    setBusy(true);
    try {
      const r = await sendFeedback({ vote: v, question, answer, text, lang: lang && ['en', 'hinglish', 'hi'].includes(lang) ? lang : undefined });
      setVote(v);
      setSaid(r.message);
      setOpen(false);
    } catch (e) {
      setSaid(`Could not save the feedback (${(e as Error).message}).`);
    } finally {
      setBusy(false);
    }
  };
  if (said) {
    return <span className="disha-fb-said inline-flex items-center gap-1 text-[10.5px] font-semibold text-emerald-400" role="status">
      <Icon name={vote === 'down' ? 'school' : 'favorite'} className="text-[13px]" />{said}
    </span>;
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-0.5">
      <button disabled={busy} onClick={() => send('up')} title="Good answer" aria-label="Good answer"
        className="disha-fb-btn inline-flex items-center rounded-md px-1.5 py-0.5 text-slate-500 hover:text-emerald-400 hover:bg-slate-800/70 cursor-pointer">
        <Icon name="thumb_up" className="text-[13px]" />
      </button>
      <button disabled={busy} onClick={() => setOpen(o => !o)} title="Not right: teach DISHA" aria-label="Not right: teach DISHA" aria-expanded={open}
        className={`disha-fb-btn inline-flex items-center rounded-md px-1.5 py-0.5 cursor-pointer ${open ? 'text-rose-400 bg-slate-800/70' : 'text-slate-500 hover:text-rose-400 hover:bg-slate-800/70'}`}>
        <Icon name="thumb_down" className="text-[13px]" />
      </button>
      {open && (
        <form className="mt-1.5 flex w-full items-center gap-1.5" onSubmit={e => { e.preventDefault(); send('down', note.trim()); }}>
          <input autoFocus value={note} maxLength={500} onChange={e => setNote(e.target.value)}
            placeholder="What should she have said? (optional)" aria-label="What should DISHA have said"
            className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-[11.5px] text-slate-200 placeholder:text-slate-500 focus:border-rose-500/60 focus:outline-none" />
          <button type="submit" disabled={busy}
            className="disha-fb-send rounded-lg px-2.5 py-1 text-[11px] font-bold text-white cursor-pointer disabled:opacity-60">Send</button>
        </form>
      )}
    </span>
  );
}

const STATUS: Record<LessonItem['status'], { label: string; cls: string; icon: string }> = {
  pending: { label: 'Waiting to learn', cls: 'disha-ls-amber', icon: 'hourglass_top' },
  learning: { label: 'Learning now', cls: 'disha-ls-sky', icon: 'psychology' },
  learned: { label: 'Learned', cls: 'disha-ls-green', icon: 'school' },
  rejected: { label: 'Rejected: broke a rule', cls: 'disha-ls-rose', icon: 'gpp_bad' },
  disabled: { label: 'Turned off', cls: 'disha-ls-slate', icon: 'block' },
  replaced: { label: 'Replaced by a newer lesson', cls: 'disha-ls-slate', icon: 'history' },
  noted: { label: 'Noted (no change needed)', cls: 'disha-ls-slate', icon: 'sticky_note_2' },
  failed: { label: 'Could not learn', cls: 'disha-ls-rose', icon: 'error' },
  praised: { label: 'Praised', cls: 'disha-ls-pink', icon: 'favorite' },
};

function Tile({ icon, value, label, tone }: { icon: string; value: string | number; label: string; tone: string }) {
  return (
    <div className={`disha-ls-tile ${tone} rounded-xl p-2.5`}>
      <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider opacity-80"><Icon name={icon} className="text-[14px]" />{label}</div>
      <div className="mt-1 text-[22px] font-bold leading-none tabular-nums font-heading">{value}</div>
    </div>
  );
}

function when(iso?: string) {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(d.getTime()) ? '' : d.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

function LessonCard({ item, canDecide, onDecide, busy }: {
  item: LessonItem; canDecide: boolean; busy: boolean; onDecide: (d: 'approve' | 'disable' | 'enable') => void;
}) {
  const st = STATUS[item.status] || STATUS.pending;
  const repeats = item.repeats || 0;
  return (
    <li className="disha-ls-card rounded-2xl border border-slate-700/60 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-bold ${st.cls}`}><Icon name={st.icon} className="text-[12px]" />{st.label}</span>
        {item.approved && <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-bold disha-ls-violet"><Icon name="verified" className="text-[12px]" />Approved</span>}
        {item.lesson && item.status !== 'rejected' && (repeats > 0
          ? <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-bold disha-ls-rose" title={item.repeat_feedback || ''}><Icon name="replay" className="text-[12px]" />Repeated {repeats}×</span>
          : <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-bold disha-ls-green"><Icon name="task_alt" className="text-[12px]" />No repeat</span>)}
        {(item.confirmed || 0) > 0 && <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-bold disha-ls-pink"><Icon name="thumb_up" className="text-[12px]" />{item.confirmed}</span>}
        <span className="ml-auto text-[10px] text-slate-500 tabular-nums">{item.role} · {when(item.at)}</span>
      </div>
      {item.question && <p className="mt-2 text-[12.5px] font-semibold text-slate-100">“{item.question}”</p>}
      <div className="mt-1.5 flex items-start gap-1.5 text-[12px] text-slate-300">
        <Icon name={item.vote === 'up' ? 'thumb_up' : 'thumb_down'} className={`mt-0.5 text-[14px] ${item.vote === 'up' ? 'text-emerald-400' : 'text-rose-400'}`} />
        <span><span className="font-semibold text-slate-400">Feedback: </span>{item.feedback || (item.vote === 'up' ? 'Good answer' : 'Not right')}</span>
      </div>
      {item.lesson?.summary && (
        <div className="disha-ls-learned mt-2 rounded-xl px-2.5 py-2 text-[12px]">
          <div className="flex items-center gap-1 text-[10px] font-bold uppercase tracking-wider"><Icon name="lightbulb" className="text-[13px]" />What she learned</div>
          <p className="mt-0.5 leading-snug">{item.lesson.summary}</p>
        </div>
      )}
      {item.status === 'rejected' && item.rejected_why && (
        <p className="mt-2 text-[11.5px] text-rose-300"><b>Not used:</b> the new answer {item.rejected_why.join('; ')}.</p>
      )}
      {(item.answer || item.after) && item.vote === 'down' && (
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <div className="disha-ls-before rounded-xl p-2">
            <div className="text-[10px] font-bold uppercase tracking-wider text-rose-300">Before</div>
            <div className="mt-0.5 text-[11.5px] text-slate-300 line-clamp-6"><Text text={item.answer || '-'} /></div>
          </div>
          <div className="disha-ls-after rounded-xl p-2">
            <div className="text-[10px] font-bold uppercase tracking-wider text-emerald-300">After, same question</div>
            <div className="mt-0.5 text-[11.5px] text-slate-200 line-clamp-6">
              {item.after?.answer ? <Text text={item.after.answer} />
                : item.after ? <span className="text-slate-400">Goes to Claude with this lesson in her facts.</span>
                : item.lesson?.answer ? <Text text={item.lesson.answer} />
                : <span className="text-slate-500">Not learned yet.</span>}
            </div>
          </div>
        </div>
      )}
      {canDecide && item.lesson && item.status !== 'rejected' && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {!item.approved && item.status !== 'disabled' && (
            <button disabled={busy} onClick={() => onDecide('approve')} className="disha-ls-act inline-flex items-center gap-1 rounded-lg border border-emerald-700/60 px-2 py-1 text-[11px] font-semibold text-emerald-300 hover:bg-emerald-900/40 cursor-pointer disabled:opacity-60"><Icon name="verified" className="text-[13px]" />Approve</button>
          )}
          {item.status === 'learned' || item.status === 'replaced'
            ? <button disabled={busy} onClick={() => onDecide('disable')} className="disha-ls-act inline-flex items-center gap-1 rounded-lg border border-slate-600 px-2 py-1 text-[11px] font-semibold text-slate-300 hover:bg-slate-800 cursor-pointer disabled:opacity-60"><Icon name="block" className="text-[13px]" />Turn off</button>
            : item.status === 'disabled' && <button disabled={busy} onClick={() => onDecide('enable')} className="disha-ls-act inline-flex items-center gap-1 rounded-lg border border-sky-700/60 px-2 py-1 text-[11px] font-semibold text-sky-300 hover:bg-sky-900/40 cursor-pointer disabled:opacity-60"><Icon name="play_circle" className="text-[13px]" />Turn on</button>}
        </div>
      )}
    </li>
  );
}

type Filter = 'lessons' | 'all' | 'pending';

export function LessonsPanel({ onClose }: { onClose: () => void }) {
  const [view, setView] = useState<LessonsView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>('lessons');
  const load = useCallback(() => {
    chatLessons().then(v => { setView(v); setError(null); }).catch(e => setError((e as Error).message));
  }, []);
  useEffect(() => { load(); const t = window.setInterval(load, 20000); return () => clearInterval(t); }, [load]);
  const decide = async (id: string, d: 'approve' | 'disable' | 'enable') => {
    setBusy(id);
    try { await decideLesson(id, d); load(); } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  };
  const s = view?.stats;
  const items = (view?.items || []).filter(i => filter === 'all' ? true
    : filter === 'pending' ? ['pending', 'learning', 'failed'].includes(i.status)
    : !!i.lesson);
  return (
    <div className="disha-msg-in space-y-3" aria-label="Lessons learned">
      <div className="disha-ls-banner relative overflow-hidden rounded-2xl p-4 text-white">
        <span className="disha-hero-glow" aria-hidden="true" />
        <div className="relative flex items-start gap-3">
          <span className="disha-ls-badge grid h-11 w-11 shrink-0 place-items-center rounded-2xl"><Icon name="school" className="text-[24px]" /></span>
          <div className="min-w-0 flex-1">
            <p className="text-[16px] font-bold font-heading leading-tight">Lessons learned</p>
            <p className="mt-0.5 text-[12px] text-white/85 leading-snug">Your feedback becomes her knowledge: tap 👎 under an answer or type “galat hai…”, and Claude turns it into a better answer she uses from then on.</p>
          </div>
          <button onClick={onClose} title="Back to the chat" aria-label="Back to the chat" className="rounded-lg p-1 text-white/80 hover:bg-white/15 hover:text-white cursor-pointer"><Icon name="arrow_back" className="text-[18px]" /></button>
        </div>
        {view && !view.claude.available && (
          <p className="relative mt-2 inline-flex items-center gap-1 rounded-full bg-white/15 px-2 py-0.5 text-[10.5px] font-semibold">
            <Icon name="cloud_off" className="text-[12px]" />Claude is offline: feedback waits and is learned when it is back
          </p>
        )}
      </div>

      {error && <p className="rounded-lg border border-rose-800/60 bg-rose-950 px-2.5 py-1.5 text-[11.5px] text-rose-200">Could not load the lessons ({error}).</p>}

      {s && (
        <div className="grid grid-cols-2 gap-2">
          <Tile icon="forum" value={s.feedback} label="Feedback received" tone="disha-ls-t-sky" />
          <Tile icon="school" value={s.learned} label="Lessons learned" tone="disha-ls-t-green" />
          <Tile icon="replay" value={s.repeats} label="Repeat mistakes" tone="disha-ls-t-rose" />
          <Tile icon="verified" value={s.fixed_rate === null ? '–' : `${s.fixed_rate}%`} label="Fixed for good" tone="disha-ls-t-violet" />
        </div>
      )}
      {s && (
        <p className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-400">
          <span><b className="text-emerald-400 tabular-nums">{s.positive}</b> 👍</span>
          <span><b className="text-rose-400 tabular-nums">{s.negative}</b> 👎</span>
          <span><b className="text-amber-400 tabular-nums">{s.pending}</b> waiting to learn</span>
          <span><b className="text-slate-300 tabular-nums">{s.active}</b> in use</span>
          {s.rejected > 0 && <span><b className="text-rose-300 tabular-nums">{s.rejected}</b> rejected by the rules</span>}
        </p>
      )}

      <div className="flex gap-1.5" role="tablist">
        {(['lessons', 'pending', 'all'] as Filter[]).map(f => (
          <button key={f} role="tab" aria-selected={filter === f} onClick={() => setFilter(f)}
            className={`disha-chip rounded-full px-2.5 py-1 text-[11px] font-semibold cursor-pointer ${filter === f ? 'disha-ls-chip-on' : 'text-slate-300'}`}>
            {f === 'lessons' ? 'Lessons' : f === 'pending' ? 'Waiting' : 'All feedback'}
          </button>
        ))}
      </div>

      {view && items.length === 0 && (
        <div className="rounded-2xl border border-dashed border-slate-700 p-5 text-center text-[12px] text-slate-400">
          <Icon name="emoji_objects" className="text-[28px] text-amber-400" />
          <p className="mt-1">{filter === 'lessons' ? 'No lessons yet. Tap 👎 under an answer that was not right, and say what she should have said.' : 'Nothing here yet.'}</p>
        </div>
      )}
      <ul className="space-y-2.5">
        {items.map(i => <LessonCard key={i.id} item={i} canDecide={!!view?.can_decide} busy={busy === i.id} onDecide={d => decide(i.id, d)} />)}
      </ul>
    </div>
  );
}
