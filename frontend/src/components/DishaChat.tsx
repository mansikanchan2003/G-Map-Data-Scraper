/**
 * Chat with DISHA: the round chat button at the bottom right of every screen, and the chat window
 * it opens. Answers come from DISHA's own project index in milliseconds (tables, agents, workers,
 * files, functions, routes, screens); a question the index cannot settle goes to Claude through
 * the server's Claude bridge, within the chat's daily Claude budget. An admin can switch agents on
 * or off from here after confirming; every other change is a link to its own screen.
 * History stays in this browser tab only (sessionStorage).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import type { NavTab } from './Header';
import { askDisha, chatQuestion, chatSummary, confirmSwitch } from '../api/chat';
import type { ChatCard, ChatSummary, SwitchAction } from '../api/chat';

interface Msg {
  id: string;
  from: 'me' | 'disha';
  text: string;
  card?: ChatCard;
  /** Claude is still answering this one. */
  pending?: string;
  /** The switch was confirmed or cancelled here. */
  done?: 'confirmed' | 'cancelled';
  error?: boolean;
}

const STORE = 'disha-chat-history';
const DEFAULT_SUGGESTIONS = ['Kitne agents hain?', 'Leads kaunsi table mein hain?', 'Template Writer band karo', 'Worker agents dikhao'];
const newId = () => Math.random().toString(36).slice(2, 10);

function load(): Msg[] {
  try {
    const raw = sessionStorage.getItem(STORE);
    return raw ? (JSON.parse(raw) as Msg[]).slice(-60) : [];
  } catch {
    return [];
  }
}

/** **bold** and `code`, nothing else: answers are shown as text, never as HTML. */
function Inline({ text }: { text: string }) {
  return (
    <>
      {text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean).map((part, i) => {
        if (part.startsWith('**') && part.endsWith('**'))
          return <strong key={i} className="font-semibold text-slate-50">{part.slice(2, -2)}</strong>;
        if (part.startsWith('`') && part.endsWith('`'))
          return <code key={i} className="px-1 py-0.5 rounded bg-slate-800 text-sky-300 text-[11px]">{part.slice(1, -1)}</code>;
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}

function Text({ text }: { text: string }) {
  return (
    <div className="space-y-1.5 leading-relaxed">
      {text.split('\n').filter(l => l.trim()).map((line, i) =>
        /^\s*[-•]\s+/.test(line)
          ? <div key={i} className="flex gap-1.5"><span className="text-sky-400">•</span><span><Inline text={line.replace(/^\s*[-•]\s+/, '')} /></span></div>
          : <p key={i}><Inline text={line} /></p>)}
    </div>
  );
}

function TierBadge({ card }: { card: ChatCard }) {
  const claude = card.tier === 'claude';
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold tracking-wide ${
      claude ? 'bg-violet-500/15 text-violet-300 border border-violet-500/30' : 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'}`}>
      <span className="material-symbols-outlined text-[12px]">{claude ? 'auto_awesome' : 'bolt'}</span>
      {claude ? (card.cached ? 'Claude · saved' : 'Claude') : 'Instant'}
      {!claude && typeof card.ms === 'number' && <span className="opacity-70 font-normal">{card.ms < 1 ? '<1' : Math.round(card.ms)} ms</span>}
    </span>
  );
}

function Table({ table }: { table: NonNullable<ChatCard['table']> }) {
  const [all, setAll] = useState(false);
  const rows = all ? table.rows : table.rows.slice(0, 8);
  return (
    <div className="mt-2 rounded-xl border border-slate-700/70 bg-slate-900/60 overflow-hidden">
      <div className="max-h-64 overflow-auto">
        <table className="w-full text-[11px]">
          <thead className="sticky top-0 bg-slate-800/95 text-slate-300">
            <tr>{table.columns.map(c => <th key={c} className="text-left font-semibold px-2 py-1.5 whitespace-nowrap">{c}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-slate-800 align-top">
                {r.map((v, j) => {
                  const s = String(v);
                  const badge = s === 'ON' || s === 'OFF';
                  return (
                    <td key={j} className={`px-2 py-1.5 ${j === 0 ? 'text-slate-100 font-medium' : 'text-slate-400'} ${j === r.length - 1 && s.length > 40 ? 'min-w-[160px]' : 'whitespace-nowrap'}`}>
                      {badge
                        ? <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${s === 'ON' ? 'bg-emerald-500/15 text-emerald-300' : 'bg-rose-500/15 text-rose-300'}`}>{s}</span>
                        : s}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {table.rows.length > 8 && (
        <button onClick={() => setAll(!all)} className="w-full text-[11px] py-1.5 text-sky-300 hover:bg-slate-800/60 border-t border-slate-800">
          {all ? 'Kam dikhao' : `Sab ${table.rows.length} dikhao`}
        </button>
      )}
    </div>
  );
}

function SwitchCard({ action, done, onConfirm, onCancel, busy }: {
  action: SwitchAction; done?: Msg['done']; busy: boolean; onConfirm: () => void; onCancel: () => void;
}) {
  const turningOn = action.to;
  return (
    <div className={`mt-2 rounded-xl border p-3 ${turningOn ? 'border-emerald-500/40 bg-emerald-500/5' : 'border-amber-500/40 bg-amber-500/5'}`}>
      <div className="flex items-center gap-2">
        <span className={`material-symbols-outlined text-[18px] ${turningOn ? 'text-emerald-300' : 'text-amber-300'}`}>
          {turningOn ? 'toggle_on' : 'toggle_off'}
        </span>
        <span className="text-[12px] font-semibold text-slate-100">{action.label}</span>
        <span className="ml-auto text-[10px] text-slate-400">
          {action.current ? 'ON' : 'OFF'} → <b className={turningOn ? 'text-emerald-300' : 'text-amber-300'}>{turningOn ? 'ON' : 'OFF'}</b>
        </span>
      </div>
      <p className="mt-1.5 text-[11px] text-slate-400 leading-snug">{action.change}</p>
      {done ? (
        <p className={`mt-2 text-[11px] font-semibold ${done === 'confirmed' ? 'text-emerald-300' : 'text-slate-400'}`}>
          {done === 'confirmed' ? '✓ Ho gaya. Agent quality → Controls mein bhi dikhega.' : 'Cancel kiya. Kuch nahi badla.'}
        </p>
      ) : action.allowed ? (
        <div className="mt-2.5 flex gap-2">
          <button disabled={busy} onClick={onConfirm}
            className={`flex-1 rounded-lg py-1.5 text-[12px] font-semibold text-white shadow disabled:opacity-60 ${turningOn ? 'bg-emerald-600 hover:bg-emerald-500' : 'bg-amber-600 hover:bg-amber-500'}`}>
            {busy ? '…' : `Haan, ${turningOn ? 'ON' : 'OFF'} karo`}
          </button>
          <button disabled={busy} onClick={onCancel}
            className="flex-1 rounded-lg py-1.5 text-[12px] font-semibold border border-slate-600 text-slate-300 hover:bg-slate-800">
            Cancel
          </button>
        </div>
      ) : (
        <p className="mt-2 flex items-start gap-1.5 text-[11px] text-slate-400">
          <span className="material-symbols-outlined text-[14px] text-slate-500">lock</span>{action.why}
        </p>
      )}
    </div>
  );
}

function Answer({ msg, busy, onNavigate, onAsk, onConfirm, onCancel }: {
  msg: Msg; busy: boolean; onNavigate: (tab: NavTab) => void; onAsk: (q: string) => void;
  onConfirm: (m: Msg) => void; onCancel: (m: Msg) => void;
}) {
  const card = msg.card;
  if (msg.pending) {
    return (
      <div className="flex items-center gap-2 text-[12px] text-violet-200">
        <span className="flex gap-1">
          {[0, 1, 2].map(i => <span key={i} className="disha-dot h-1.5 w-1.5 rounded-full bg-violet-300" style={{ animationDelay: `${i * 160}ms` }} />)}
        </span>
        {msg.text}
      </div>
    );
  }
  if (!card) return <Text text={msg.text} />;
  const action = card.action && !card.action.noop ? card.action : null;
  const files = (card.items || []).filter(i => i.file);
  return (
    <div>
      <div className="mb-1.5"><TierBadge card={card} /></div>
      <Text text={card.text} />
      {card.table && card.table.rows.length > 0 && <Table table={card.table} />}
      {card.items && card.items.length > 0 && (
        <ul className="mt-2 space-y-1.5">
          {card.items.map((it, i) => (
            <li key={i} className="rounded-lg border border-slate-700/60 bg-slate-900/50 px-2.5 py-1.5">
              <div className="flex items-center gap-1.5">
                <span className="text-[12px] font-medium text-slate-100 break-all">{it.title}</span>
                {it.kind && <span className="ml-auto shrink-0 text-[9px] uppercase tracking-wider text-slate-500">{it.kind}</span>}
              </div>
              {it.sub && <p className="text-[11px] text-slate-400 leading-snug mt-0.5">{it.sub}</p>}
            </li>
          ))}
        </ul>
      )}
      {action && <SwitchCard action={action} done={msg.done} busy={busy} onConfirm={() => onConfirm(msg)} onCancel={() => onCancel(msg)} />}
      {card.links && card.links.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {card.links.map(l => (
            <button key={l.tab} onClick={() => onNavigate(l.tab)}
              className="inline-flex items-center gap-1 rounded-full bg-sky-500/15 border border-sky-500/30 px-2.5 py-1 text-[11px] font-medium text-sky-200 hover:bg-sky-500/25">
              <span className="material-symbols-outlined text-[14px]">{l.icon || 'open_in_new'}</span>{l.label} kholo
            </button>
          ))}
        </div>
      )}
      {files.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {Array.from(new Set(files.map(f => f.file as string))).slice(0, 4).map(f => (
            <span key={f} title={f} className="inline-flex items-center gap-1 max-w-full truncate rounded-md bg-slate-800/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
              <span className="material-symbols-outlined text-[12px]">description</span>{f}
            </span>
          ))}
        </div>
      )}
      {card.suggestions && card.suggestions.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {card.suggestions.map(s => (
            <button key={s} onClick={() => onAsk(s)}
              className="rounded-full border border-slate-600 px-2.5 py-1 text-[11px] text-slate-300 hover:border-sky-500/60 hover:text-sky-200">{s}</button>
          ))}
        </div>
      )}
    </div>
  );
}

export function DishaChat({ onNavigate }: { onNavigate: (tab: NavTab) => void }) {
  const [open, setOpen] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>(load);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [summary, setSummary] = useState<ChatSummary | null>(null);
  const [seen, setSeen] = useState(() => sessionStorage.getItem(`${STORE}-seen`) === '1');
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    try { sessionStorage.setItem(STORE, JSON.stringify(msgs.slice(-60))); } catch { /* full */ }
  }, [msgs]);

  const refreshSummary = useCallback(() => { chatSummary().then(setSummary).catch(() => undefined); }, []);

  useEffect(() => {
    if (!open) return;
    refreshSummary();
    if (!seen) { setSeen(true); sessionStorage.setItem(`${STORE}-seen`, '1'); }
    const t = setTimeout(() => inputRef.current?.focus(), 120);
    const onKey = (e: globalThis.KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => { clearTimeout(t); window.removeEventListener('keydown', onKey); };
  }, [open, seen, refreshSummary]);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: 'smooth' });
  }, [msgs, open]);

  // Questions with Claude: ask every 1.5 s until the answer is in.
  const waiting = msgs.filter(m => m.pending).map(m => m.pending as string);
  const waitingKey = waiting.join(',');
  useEffect(() => {
    if (!waitingKey) return;
    const t = setInterval(async () => {
      for (const qid of waitingKey.split(',')) {
        try {
          const r = await chatQuestion(qid);
          if (r.card) {
            setMsgs(ms => ms.map(m => m.pending === qid ? { ...m, pending: undefined, text: r.card!.text, card: r.card } : m));
            refreshSummary();
          }
        } catch {
          setMsgs(ms => ms.map(m => m.pending === qid
            ? { ...m, pending: undefined, error: true, text: 'Claude ka jawab nahi mila. Dobara poochiye.' } : m));
        }
      }
    }, 1500);
    return () => clearInterval(t);
  }, [waitingKey, refreshSummary]);

  const ask = useCallback(async (q: string) => {
    const question = q.trim();
    if (!question || sending) return;
    setInput('');
    setSending(true);
    setMsgs(ms => [...ms, { id: newId(), from: 'me', text: question }]);
    try {
      const card = await askDisha(question);
      setMsgs(ms => [...ms, card.pending
        ? { id: newId(), from: 'disha', text: card.text, pending: card.pending }
        : { id: newId(), from: 'disha', text: card.text, card }]);
      if (card.claude) setSummary(s => (s ? { ...s, claude: card.claude! } : s));
    } catch (e) {
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', error: true, text: `Abhi jawab nahi de paayi (${(e as Error).message}).` }]);
    } finally {
      setSending(false);
      inputRef.current?.focus();
    }
  }, [sending]);

  const confirm = async (m: Msg) => {
    const a = m.card?.action;
    if (!a) return;
    setBusyId(m.id);
    try {
      const r = await confirmSwitch(a.kind, a.key, a.to);
      setMsgs(ms => [...ms.map(x => x.id === m.id ? { ...x, done: 'confirmed' as const } : x),
        { id: newId(), from: 'disha', text: `**${r.label}** ab **${r.on ? 'ON' : 'OFF'}** hai. ${r.change}` }]);
    } catch (e) {
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', error: true, text: `Switch nahi hua: ${(e as Error).message}` }]);
    } finally {
      setBusyId(null);
    }
  };
  const cancel = (m: Msg) => setMsgs(ms => ms.map(x => x.id === m.id ? { ...x, done: 'cancelled' as const } : x));

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(input); }
  };

  const claude = summary?.claude;
  const claudeLine = !claude ? 'Instant + Claude'
    : !claude.enabled ? 'Instant · Claude band hai'
    : !claude.bridge_alive ? 'Instant · Claude offline'
    : `Instant + Claude · ${claude.left_today}/${claude.cap_today} aaj`;
  const suggestions = summary?.suggestions?.length ? summary.suggestions.slice(0, 4) : DEFAULT_SUGGESTIONS;

  const avatar = (size: string): ReactNode => (
    <span className={`${size} shrink-0 rounded-full disha-orb flex items-center justify-center text-white shadow-lg`}>
      <span className="material-symbols-outlined text-[18px]">smart_toy</span>
    </span>
  );

  return (
    <div className="disha-chat select-text">
      {/* The window */}
      <div
        role="dialog"
        aria-label="Chat with DISHA"
        aria-hidden={!open}
        className={`fixed z-[60] flex flex-col overflow-hidden bg-slate-950 border-slate-700/80 shadow-2xl transition-all duration-200 ease-out
          inset-0 sm:inset-auto sm:bottom-24 sm:right-5 sm:w-[400px] sm:h-[600px] sm:max-h-[calc(100vh-8rem)] sm:rounded-2xl sm:border
          origin-bottom-right ${open ? 'opacity-100 translate-y-0 scale-100' : 'opacity-0 translate-y-4 scale-95 pointer-events-none'}`}>
        <header className="disha-chat-head relative flex items-center gap-3 px-4 py-3 border-b border-slate-700/70">
          {avatar('h-9 w-9')}
          <div className="min-w-0">
            <h2 className="text-[14px] font-bold text-slate-50 leading-tight">Chat with DISHA</h2>
            <p className="flex items-center gap-1.5 text-[11px] text-slate-400">
              <span className={`h-1.5 w-1.5 rounded-full ${claude && !claude.available ? 'bg-amber-400' : 'bg-emerald-400'}`} />
              {claudeLine}
            </p>
          </div>
          <div className="ml-auto flex items-center gap-1">
            {msgs.length > 0 && (
              <button title="Nayi chat" onClick={() => setMsgs([])}
                className="h-8 w-8 rounded-lg text-slate-400 hover:text-slate-100 hover:bg-slate-800 flex items-center justify-center">
                <span className="material-symbols-outlined text-[18px]">restart_alt</span>
              </button>
            )}
            <button title="Chhota karo" onClick={() => setOpen(false)}
              className="h-8 w-8 rounded-lg text-slate-400 hover:text-slate-100 hover:bg-slate-800 flex items-center justify-center">
              <span className="material-symbols-outlined text-[20px]">remove</span>
            </button>
            <button title="Band karo (Esc)" onClick={() => setOpen(false)}
              className="h-8 w-8 rounded-lg text-slate-400 hover:text-slate-100 hover:bg-slate-800 flex items-center justify-center">
              <span className="material-symbols-outlined text-[20px]">close</span>
            </button>
          </div>
        </header>

        <div ref={listRef} className="flex-1 overflow-y-auto px-3 py-4 space-y-3">
          {msgs.length === 0 && (
            <div className="px-1 pt-2">
              <div className="rounded-2xl border border-slate-700/70 bg-slate-900/70 p-4">
                <div className="flex items-center gap-2.5">
                  {avatar('h-8 w-8')}
                  <p className="text-[13px] font-semibold text-slate-100">Namaste! Main DISHA hoon.</p>
                </div>
                <p className="mt-2 text-[12px] text-slate-400 leading-relaxed">
                  Project ka poora naksha mere paas hai: kaunsa feature kahan hai, kaunsi table mein kya hai, kitne agents aur
                  workers hain, aur kaunsa function kya karta hai. Admin yahin se agents on/off bhi kar sakte hain.
                </p>
                {summary && (
                  <div className="mt-3 grid grid-cols-4 gap-1.5 text-center">
                    {([['tables', 'Tables'], ['agents', 'Agents'], ['workers', 'Workers'], ['routes', 'APIs']] as const).map(([k, label]) => (
                      <div key={k} className="rounded-lg bg-slate-800/70 py-1.5">
                        <div className="text-[15px] font-bold text-sky-300">{summary.counts[k] ?? '–'}</div>
                        <div className="text-[9px] uppercase tracking-wider text-slate-500">{label}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5">
                {suggestions.map(s => (
                  <button key={s} onClick={() => ask(s)}
                    className="rounded-full border border-sky-500/30 bg-sky-500/10 px-3 py-1.5 text-[12px] text-sky-200 hover:bg-sky-500/20">{s}</button>
                ))}
              </div>
            </div>
          )}
          {msgs.map(m => m.from === 'me' ? (
            <div key={m.id} className="flex justify-end">
              <div className="max-w-[85%] rounded-2xl rounded-br-md bg-gradient-to-br from-sky-600 to-indigo-600 px-3 py-2 text-[13px] text-white shadow">{m.text}</div>
            </div>
          ) : (
            <div key={m.id} className="flex gap-2">
              {avatar('h-7 w-7')}
              <div className={`min-w-0 flex-1 rounded-2xl rounded-tl-md border px-3 py-2 text-[13px] text-slate-200 ${
                m.error ? 'border-rose-500/40 bg-rose-500/5' : 'border-slate-700/70 bg-slate-900/80'}`}>
                <Answer msg={m} busy={busyId === m.id} onNavigate={onNavigate} onAsk={ask} onConfirm={confirm} onCancel={cancel} />
              </div>
            </div>
          ))}
          {sending && (
            <div className="flex gap-2 items-center text-[12px] text-slate-500 pl-9">
              <span className="flex gap-1">{[0, 1, 2].map(i => <span key={i} className="disha-dot h-1.5 w-1.5 rounded-full bg-slate-400" style={{ animationDelay: `${i * 160}ms` }} />)}</span>
            </div>
          )}
        </div>

        <div className="border-t border-slate-700/70 p-3">
          <div className="flex items-end gap-2 rounded-2xl border border-slate-700 bg-slate-900 px-3 py-2 focus-within:border-sky-500/60">
            <textarea
              ref={inputRef}
              rows={1}
              maxLength={500}
              value={input}
              onChange={e => setInput(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="Kuch bhi poochiye… (Hinglish, हिंदी, English)"
              className="flex-1 resize-none bg-transparent text-[13px] text-slate-100 placeholder:text-slate-500 outline-none max-h-28"
            />
            <button onClick={() => ask(input)} disabled={!input.trim() || sending} title="Bhejo"
              className="h-8 w-8 shrink-0 rounded-full disha-orb text-white flex items-center justify-center disabled:opacity-40">
              <span className="material-symbols-outlined text-[18px]">send</span>
            </button>
          </div>
          <p className="mt-1.5 text-center text-[10px] text-slate-500">
            <span className="text-emerald-400">⚡ Instant</span> project index se · <span className="text-violet-300">✦ Claude</span> baaki sawaalon ke liye
          </p>
        </div>
      </div>

      {/* The button */}
      <button
        onClick={() => setOpen(o => !o)}
        aria-label={open ? 'Close Chat with DISHA' : 'Chat with DISHA'}
        className={`group fixed bottom-5 right-5 z-[61] h-14 w-14 rounded-full disha-orb text-white shadow-xl flex items-center justify-center
          transition-transform duration-200 hover:scale-105 active:scale-95 ${open ? 'max-sm:hidden' : 'disha-pulse'}`}>
        <span className={`material-symbols-outlined text-[28px] transition-transform duration-200 ${open ? 'rotate-90' : ''}`}>
          {open ? 'close' : 'forum'}
        </span>
        {!open && !seen && <span className="absolute top-0.5 right-0.5 h-3 w-3 rounded-full bg-rose-500 ring-2 ring-slate-950" />}
        {!open && (
          <span className="pointer-events-none absolute right-16 whitespace-nowrap rounded-lg bg-slate-900 border border-slate-700 px-2.5 py-1 text-[12px] font-medium text-slate-100 opacity-0 translate-x-1 transition-all group-hover:opacity-100 group-hover:translate-x-0 shadow-lg">
            Chat with DISHA
          </span>
        )}
      </button>
    </div>
  );
}
