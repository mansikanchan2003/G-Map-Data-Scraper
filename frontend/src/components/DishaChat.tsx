/**
 * Chat with DISHA: the gradient "Chat with DISHA" pill in the top bar of every screen (ChatLauncher)
 * and the floating panel it opens just under the top bar (a full-screen sheet on phones). Ctrl+/
 * (⌘/ on a Mac) opens and closes it, Esc closes it.
 *
 * Answers come from DISHA's own project index in milliseconds (tables, agents, workers, files,
 * functions, routes, screens) and are drawn as cards (chat/ChatCards); a question the index cannot
 * settle goes to Claude through the server's Claude bridge, within the chat's daily Claude budget.
 * An admin can switch agents on or off from here after confirming ("Haan"); every other change is
 * a link to its own screen. A question can be spoken (chat/useVoice): it goes the same way as a
 * typed one. History stays in this browser tab only (sessionStorage).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import type { NavTab } from './Header';
import { askDisha, cachedSummary, chatQuestion, chatSummary, confirmSwitch } from '../api/chat';
import type { ChatCard, ChatSummary } from '../api/chat';
import { AnswerBody, Icon, Text } from './chat/ChatCards';
import { useVoice } from './chat/useVoice';

interface Msg {
  id: string;
  from: 'me' | 'disha';
  text: string;
  card?: ChatCard;
  /** Claude is still answering this one. */
  pending?: string;
  /** When Claude was asked (ms), for the progress state. */
  startedAt?: number;
  /** The switch was confirmed or cancelled here. */
  done?: 'confirmed' | 'cancelled';
  error?: boolean;
  /** The question to ask again from an error card. */
  retry?: string;
  voice?: boolean;
}

const STORE = 'disha-chat-history';
const SEEN = `${STORE}-seen`;
const DEFAULT_SUGGESTIONS = ['Kitne agents hain?', 'Leads kaunsi table mein hain?', 'Template Writer band karo', 'Worker agents dikhao'];
const SUGGESTION_ICON = ['smart_toy', 'table_chart', 'toggle_off', 'engineering', 'database', 'travel_explore'];
const newId = () => Math.random().toString(36).slice(2, 10);
const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);
const isPhone = () => typeof window !== 'undefined' && window.matchMedia('(max-width: 639px)').matches;

function load(): Msg[] {
  try {
    const raw = sessionStorage.getItem(STORE);
    return raw ? (JSON.parse(raw) as Msg[]).slice(-60).map(m => (m.pending ? { ...m, startedAt: m.startedAt || Date.now() } : m)) : [];
  } catch {
    return [];
  }
}

/** DISHA's face: the gradient orb with a sparkle. */
export function DishaAvatar({ size = 'h-8 w-8', icon = 'text-[17px]', ring = false }: { size?: string; icon?: string; ring?: boolean }) {
  return (
    <span className={`${size} shrink-0 rounded-full disha-orb flex items-center justify-center text-white ${ring ? 'disha-ring' : ''}`}>
      <Icon name="auto_awesome" className={icon} />
    </span>
  );
}

/** The pill in the top bar that opens the chat (icon only on narrow screens). */
export function ChatLauncher({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  const [seen, setSeen] = useState(() => sessionStorage.getItem(SEEN) === '1');
  useEffect(() => { if (open && !seen) { setSeen(true); sessionStorage.setItem(SEEN, '1'); } }, [open, seen]);
  return (
    <button
      onClick={onToggle}
      aria-label={open ? 'Close Chat with DISHA' : 'Chat with DISHA'}
      aria-expanded={open}
      title={`Chat with DISHA (${isMac ? '⌘' : 'Ctrl'} + /)`}
      className={`disha-launcher relative h-8 shrink-0 inline-flex items-center gap-1.5 rounded-full pl-1 pr-1 sm:pr-3 text-white text-[12px] font-semibold cursor-pointer
        transition-transform duration-150 hover:scale-[1.03] active:scale-95 ${open ? 'disha-launcher-open' : ''}`}>
      <span className="h-6 w-6 rounded-full bg-white/20 flex items-center justify-center">
        <Icon name={open ? 'close' : 'auto_awesome'} className="text-[15px]" />
      </span>
      <span className="hidden sm:inline whitespace-nowrap">Chat with DISHA</span>
      <kbd className="hidden xl:inline-flex items-center rounded bg-white/15 px-1 text-[10px] font-mono font-medium">{isMac ? '⌘' : 'Ctrl'} /</kbd>
      {!seen && !open && <span className="absolute -top-0.5 -right-0.5 h-2.5 w-2.5 rounded-full bg-amber-400 ring-2 ring-slate-900" />}
    </button>
  );
}

/** Claude is answering: a shimmering card with the seconds gone and where it is. */
function ClaudeProgress({ startedAt, now }: { startedAt: number; now: number }) {
  const s = Math.max(0, Math.floor((now - startedAt) / 1000));
  const steps = ['Project index se context liya', 'Claude ko bheja', 'Jawab likh raha hai'];
  const at = s < 2 ? 1 : s < 6 ? 2 : 3;
  return (
    <div className="disha-shimmer rounded-xl border border-violet-800/60 bg-violet-950/60 p-3">
      <div className="flex items-center gap-2">
        <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold text-white disha-claude-badge">
          <Icon name="auto_awesome" className="text-[12px] disha-spin-slow" />Claude
        </span>
        <span className="text-[12px] font-semibold text-violet-200">soch raha hai…</span>
        <span className="ml-auto text-[11px] tabular-nums text-violet-300">{s}s</span>
      </div>
      <ol className="mt-2 space-y-1">
        {steps.map((t, i) => (
          <li key={t} className={`flex items-center gap-1.5 text-[11.5px] ${i < at ? 'text-slate-300' : 'text-slate-500'}`}>
            <Icon name={i < at - 1 ? 'check_circle' : i === at - 1 ? 'progress_activity' : 'radio_button_unchecked'}
              className={`text-[14px] ${i < at - 1 ? 'text-emerald-400' : i === at - 1 ? 'text-violet-300 animate-spin' : ''}`} />
            {t}
          </li>
        ))}
      </ol>
      {s >= 20 && <p className="mt-1.5 text-[11px] text-slate-500">Lamba sawaal hai; jawab aate hi yahin dikhega.</p>}
    </div>
  );
}

function Typing() {
  return (
    <div className="flex gap-2 items-end disha-msg-in">
      <DishaAvatar size="h-7 w-7" icon="text-[15px]" />
      <div className="rounded-2xl rounded-tl-md border border-slate-700/70 bg-slate-900 px-3.5 py-3">
        <span className="flex gap-1">
          {[0, 1, 2].map(i => <span key={i} className="disha-dot h-2 w-2 rounded-full bg-sky-400" style={{ animationDelay: `${i * 150}ms` }} />)}
        </span>
      </div>
    </div>
  );
}

/** Bars that move while the mic listens. */
function Wave() {
  return (
    <span className="inline-flex items-center gap-[3px] h-4" aria-hidden="true">
      {[0, 1, 2, 3, 4].map(i => <span key={i} className="disha-wave w-[3px] rounded-full bg-rose-400" style={{ animationDelay: `${i * 110}ms` }} />)}
    </span>
  );
}

export function DishaChat({ open, onOpenChange, onNavigate }: {
  open: boolean; onOpenChange: (open: boolean) => void; onNavigate: (tab: NavTab) => void;
}) {
  const [msgs, setMsgs] = useState<Msg[]>(load);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [summary, setSummary] = useState<ChatSummary | null>(cachedSummary);
  const [now, setNow] = useState(() => Date.now());
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const sendingRef = useRef(false);

  useEffect(() => {
    try { sessionStorage.setItem(STORE, JSON.stringify(msgs.slice(-60))); } catch { /* full */ }
  }, [msgs]);

  // The figures are fetched when the app is idle after loading, so the panel opens with them.
  useEffect(() => {
    const w = window as unknown as { requestIdleCallback?: (cb: () => void) => number; cancelIdleCallback?: (id: number) => void };
    const go = () => { chatSummary().then(setSummary).catch(() => undefined); };
    if (w.requestIdleCallback) {
      const id = w.requestIdleCallback(go);
      return () => w.cancelIdleCallback?.(id);
    }
    const t = setTimeout(go, 800);
    return () => clearTimeout(t);
  }, []);
  const refreshSummary = useCallback(() => { chatSummary(true).then(setSummary).catch(() => undefined); }, []);

  // Ctrl+/ (⌘/) anywhere opens and closes the chat; Esc closes it.
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === '/' && (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey) {
        e.preventDefault();
        onOpenChange(!open);
      } else if (e.key === 'Escape' && open) {
        onOpenChange(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onOpenChange]);

  useEffect(() => {
    if (!open) return;
    if (!cachedSummary()) refreshSummary();
    const t = setTimeout(() => { if (!isPhone()) inputRef.current?.focus(); }, 60);
    return () => clearTimeout(t);
  }, [open, refreshSummary]);

  // New message: to the bottom, unless DISHA's answer is taller than the window; then to its start.
  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    requestAnimationFrame(() => {
      const all = el.querySelectorAll<HTMLElement>('[data-msg]');
      const last = sending ? undefined : all[all.length - 1];
      const tall = last?.dataset.msg === 'disha' && last.offsetHeight > el.clientHeight - 24;
      const top = tall ? last!.offsetTop - 12 : el.scrollHeight - el.clientHeight;
      // A long way (opening the chat on old history): jump; a new message: glide.
      el.scrollTo({ top, behavior: Math.abs(top - el.scrollTop) > el.clientHeight * 2 ? 'auto' : 'smooth' });
    });
  }, [msgs, open, sending]);
  // While Claude answers, keep its progress card in view if the reader is at the bottom.
  useEffect(() => {
    const el = listRef.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [now]);

  // Questions with Claude: ask every 1.5 s until the answer is in; the seconds tick meanwhile.
  const waitingKey = msgs.filter(m => m.pending).map(m => m.pending as string).join(',');
  const voiceRef = useRef<ReturnType<typeof useVoice> | null>(null);
  useEffect(() => {
    if (!waitingKey) return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const t = setInterval(async () => {
      for (const qid of waitingKey.split(',')) {
        try {
          const r = await chatQuestion(qid);
          if (r.card) {
            setMsgs(ms => ms.map(m => m.pending === qid ? { ...m, pending: undefined, text: r.card!.text, card: r.card } : m));
            voiceRef.current?.say(r.card.text);
            refreshSummary();
          }
        } catch {
          setMsgs(ms => ms.map(m => m.pending === qid
            ? { ...m, pending: undefined, error: true, text: 'Claude ka jawab nahi mila. Dobara poochiye.' } : m));
        }
      }
    }, 1500);
    return () => { clearInterval(t); clearInterval(tick); };
  }, [waitingKey, refreshSummary]);

  const go = useCallback((tab: NavTab) => {
    onNavigate(tab);
    if (isPhone()) onOpenChange(false);
  }, [onNavigate, onOpenChange]);

  /** The one way a question is sent: typed, tapped or spoken. */
  const ask = useCallback(async (q: string, voice = false) => {
    const question = q.trim();
    if (!question || sendingRef.current) return;
    sendingRef.current = true;
    setInput('');
    setSending(true);
    setMsgs(ms => [...ms, { id: newId(), from: 'me', text: question, voice }]);
    try {
      const card = await askDisha(question);
      if (card.pending) {
        setNow(Date.now());
        setMsgs(ms => [...ms, { id: newId(), from: 'disha', text: card.text, pending: card.pending, startedAt: Date.now() }]);
      } else {
        setMsgs(ms => [...ms, { id: newId(), from: 'disha', text: card.text, card }]);
        voiceRef.current?.say(card.text);
        // "Inbox kholo": the answer says it is opening, so it opens.
        if (card.intent === 'open' && card.links?.[0]) go(card.links[0].tab);
      }
      if (card.claude) setSummary(s => (s ? { ...s, claude: card.claude! } : s));
    } catch (e) {
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', error: true, retry: question, text: `Abhi jawab nahi de paayi (${(e as Error).message}).` }]);
    } finally {
      sendingRef.current = false;
      setSending(false);
      if (!isPhone()) inputRef.current?.focus();
    }
  }, [go]);

  const voice = useVoice(text => ask(text, true));
  voiceRef.current = voice;

  // For trying the voice path without a microphone (dev server only): window.__dishaVoice('इनबॉक्स खोलो').
  useEffect(() => {
    if (!import.meta.env.DEV) return;
    const w = window as unknown as { __dishaVoice?: (t: string) => void };
    w.__dishaVoice = (t: string) => ask(t, true);
    return () => { delete w.__dishaVoice; };
  }, [ask]);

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
  const claudeState = !claude ? null
    : !claude.enabled ? { text: 'Claude band', tone: 'bg-slate-400' }
    : !claude.bridge_alive ? { text: 'Claude offline', tone: 'bg-amber-400' }
    : { text: 'Claude online', tone: 'bg-emerald-400' };
  const suggestions = summary?.suggestions?.length ? summary.suggestions.slice(0, 6) : DEFAULT_SUGGESTIONS;
  const shown = voice.listening ? (voice.interim || '') : input;

  return (
    <div className="disha-chat select-text">
      {/* Phones: a dim layer behind the sheet. */}
      <div onClick={() => onOpenChange(false)} aria-hidden="true"
        className={`sm:hidden fixed inset-0 z-[59] bg-black/50 transition-opacity duration-200 ${open ? 'opacity-100' : 'opacity-0 pointer-events-none'}`} />
      <div
        role="dialog"
        aria-label="Chat with DISHA"
        aria-hidden={!open}
        className={`disha-panel fixed z-[60] flex flex-col overflow-hidden bg-slate-950 shadow-2xl
          inset-0 sm:inset-auto sm:top-[4.1rem] sm:right-4 sm:w-[440px] sm:h-[min(720px,calc(100vh-5.25rem))] sm:rounded-2xl sm:border sm:border-slate-700/80
          ${open ? 'disha-panel-open' : 'disha-panel-closed pointer-events-none'}`}>

        {/* Header: always the dark teal gradient, white text, in both themes. */}
        <div className="disha-chat-head relative shrink-0 px-4 pt-3.5 pb-3 text-white">
          <div className="relative flex items-center gap-3">
            <DishaAvatar size="h-10 w-10" icon="text-[20px]" ring />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5">
                <h2 className="text-[15px] font-bold leading-tight font-heading">DISHA</h2>
                <span className="rounded-full bg-white/15 px-1.5 py-px text-[9.5px] font-bold uppercase tracking-wider">AI assistant</span>
              </div>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-white/75">
                <span className="inline-flex items-center gap-1"><Icon name="bolt" className="text-[13px] text-amber-300" />Instant</span>
                {claudeState && (
                  <span className="inline-flex items-center gap-1"><span className={`h-1.5 w-1.5 rounded-full ${claudeState.tone}`} />{claudeState.text}</span>
                )}
                {claude?.enabled && claude.bridge_alive && (
                  <span className="tabular-nums">{claude.left_today}/{claude.cap_today} aaj baaki</span>
                )}
              </p>
            </div>
            <div className="flex items-center gap-0.5">
              {voice.canSpeak && (
                <button title={voice.speak ? 'Jawab bolkar sunana band karo' : 'Jawab bolkar sunao'} aria-pressed={voice.speak}
                  onClick={() => voice.setSpeak(!voice.speak)}
                  className={`h-8 w-8 rounded-lg flex items-center justify-center cursor-pointer ${voice.speak ? 'bg-white/20 text-white' : 'text-white/70 hover:text-white hover:bg-white/10'}`}>
                  <Icon name={voice.speak ? 'volume_up' : 'volume_off'} className="text-[18px]" />
                </button>
              )}
              {msgs.length > 0 && (
                <button title="Nayi chat" onClick={() => setMsgs([])}
                  className="h-8 w-8 rounded-lg text-white/70 hover:text-white hover:bg-white/10 flex items-center justify-center cursor-pointer">
                  <Icon name="edit_square" className="text-[18px]" />
                </button>
              )}
              <button title="Band karo (Esc)" onClick={() => onOpenChange(false)}
                className="h-8 w-8 rounded-lg text-white/70 hover:text-white hover:bg-white/10 flex items-center justify-center cursor-pointer">
                <Icon name="close" className="text-[20px]" />
              </button>
            </div>
          </div>
        </div>

        <div ref={listRef} className="disha-chat-body relative flex-1 overflow-y-auto overscroll-contain px-3.5 py-4 space-y-3.5">
          {msgs.length === 0 && (
            <div className="disha-msg-in">
              <div className="rounded-2xl border border-slate-700/70 bg-slate-900 p-4">
                <div className="flex items-center gap-3">
                  <DishaAvatar size="h-11 w-11" icon="text-[22px]" />
                  <div>
                    <p className="text-[15px] font-bold text-slate-50 font-heading">Namaste! Main DISHA hoon.</p>
                    <p className="text-[12px] text-slate-400">Likhiye ya boliye: हिंदी, Hinglish, English.</p>
                  </div>
                </div>
                <p className="mt-3 text-[12.5px] text-slate-300 leading-relaxed">
                  Project ka poora naksha mere paas hai: kaunsa feature kahan hai, kaunsi table mein kya hai, kitne agents aur
                  workers hain, aur kaunsa function kya karta hai. Admin yahin se agents on/off bhi kar sakti hain.
                </p>
                <div className="mt-3 grid grid-cols-4 gap-1.5">
                  {([['tables', 'Tables', 'table_chart'], ['agents', 'Agents', 'smart_toy'], ['workers', 'Workers', 'engineering'], ['routes', 'APIs', 'api']] as const).map(([k, label, icon]) => (
                    <div key={k} className="rounded-xl border border-slate-700/70 bg-slate-950/70 py-2 text-center">
                      <Icon name={icon} className="text-[16px] text-sky-400" />
                      <div className="text-[17px] font-bold tabular-nums text-slate-50 leading-tight">
                        {summary ? (summary.counts[k] ?? '–') : <span className="inline-block h-4 w-6 rounded bg-slate-800 animate-pulse align-middle" />}
                      </div>
                      <div className="text-[9.5px] uppercase tracking-wider text-slate-500">{label}</div>
                    </div>
                  ))}
                </div>
              </div>
              <p className="mt-4 mb-2 px-1 text-[10.5px] font-semibold uppercase tracking-wider text-slate-500">Poochkar dekhiye</p>
              <div className="grid grid-cols-2 gap-1.5">
                {suggestions.map((s, i) => (
                  <button key={s} onClick={() => ask(s)}
                    className="text-left rounded-xl border border-slate-700/70 bg-slate-900 px-2.5 py-2 text-[12px] text-slate-200 hover:border-sky-500/60 transition-colors cursor-pointer flex items-center gap-2">
                    <Icon name={SUGGESTION_ICON[i % SUGGESTION_ICON.length]} className="text-[16px] text-sky-400" />
                    <span className="leading-snug">{s}</span>
                  </button>
                ))}
              </div>
              {voice.supported && (
                <p className="mt-3 flex items-center justify-center gap-1.5 text-[11.5px] text-slate-500">
                  <Icon name="mic" className="text-[15px] text-rose-400" />Mic dabaiye aur boliye, jaise “इनबॉक्स खोलो”
                </p>
              )}
            </div>
          )}

          {msgs.map(m => m.from === 'me' ? (
            <div key={m.id} data-msg="me" className="flex flex-col items-end disha-msg-in">
              <div className="max-w-[85%] rounded-2xl rounded-br-md px-3.5 py-2 text-[13px] text-white disha-me">{m.text}</div>
              {m.voice && <span className="mt-0.5 inline-flex items-center gap-0.5 text-[10px] text-slate-500"><Icon name="mic" className="text-[11px]" />bola gaya</span>}
            </div>
          ) : (
            <div key={m.id} data-msg="disha" className="flex gap-2 items-start disha-msg-in">
              <DishaAvatar size="h-7 w-7" icon="text-[15px]" />
              <div className="min-w-0 flex-1">
                {m.pending ? (
                  <ClaudeProgress startedAt={m.startedAt || now} now={now} />
                ) : m.error ? (
                  <div className="rounded-2xl rounded-tl-md border border-rose-800/60 bg-rose-950 px-3.5 py-2.5 text-[12.5px] text-rose-200">
                    <div className="flex items-start gap-2"><Icon name="error" className="text-[17px] text-rose-400" /><Text text={m.text} /></div>
                    {m.retry && (
                      <button onClick={() => ask(m.retry!)}
                        className="mt-2 inline-flex items-center gap-1 rounded-lg border border-rose-700/60 px-2.5 py-1 text-[11.5px] font-semibold text-rose-200 hover:bg-rose-900/60 cursor-pointer">
                        <Icon name="refresh" className="text-[14px]" />Phir poochho
                      </button>
                    )}
                  </div>
                ) : (
                  <div className={`rounded-2xl rounded-tl-md border bg-slate-900 px-3.5 py-2.5 text-[13px] text-slate-200 ${m.card?.tier === 'claude' ? 'border-violet-800/60 disha-claude-card' : 'border-slate-700/70'}`}>
                    {m.card
                      ? <AnswerBody card={m.card} done={m.done} busy={busyId === m.id} onNavigate={go} onAsk={q => ask(q)}
                          onConfirm={() => confirm(m)} onCancel={() => cancel(m)} />
                      : <Text text={m.text} />}
                  </div>
                )}
              </div>
            </div>
          ))}
          {sending && <Typing />}
        </div>

        {/* Composer */}
        <div className="shrink-0 border-t border-slate-800 bg-slate-950 px-3 pt-2.5 pb-3">
          {voice.error && (
            <div className="mb-2 flex items-start gap-1.5 rounded-lg border border-amber-800/60 bg-amber-950 px-2.5 py-1.5 text-[11.5px] text-amber-200">
              <Icon name="mic_off" className="text-[15px]" /><span className="flex-1">{voice.error}</span>
              <button onClick={() => voice.setError(null)} className="cursor-pointer text-amber-300" aria-label="Dismiss"><Icon name="close" className="text-[14px]" /></button>
            </div>
          )}
          <div className={`disha-composer flex items-end gap-1.5 rounded-2xl border bg-slate-900 pl-3 pr-1.5 py-1.5 transition-colors ${
            voice.listening ? 'border-rose-500/60' : 'border-slate-700 focus-within:border-sky-500/60'}`}>
            {voice.listening && !shown && (
              <span className="flex-1 flex items-center gap-2 py-1.5 text-[13px] text-rose-300"><Wave />Sun rahi hoon… boliye</span>
            )}
            <textarea
              ref={inputRef}
              rows={1}
              maxLength={500}
              value={shown}
              readOnly={voice.listening}
              onChange={e => setInput(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="Kuch bhi poochiye…"
              className={`flex-1 resize-none bg-transparent py-1.5 text-[13px] text-slate-100 placeholder:text-slate-500 outline-none max-h-28 ${voice.listening && !shown ? 'hidden' : ''} ${voice.listening ? 'italic text-rose-200' : ''}`}
            />
            {voice.supported && !voice.listening && (
              <button onClick={() => voice.setLang(voice.lang === 'hi-IN' ? 'en-IN' : 'hi-IN')}
                title={`Bolne ki bhasha: ${voice.lang === 'hi-IN' ? 'हिंदी (hi-IN)' : 'English (en-IN)'}. Badalne ke liye dabaiye.`}
                className="h-8 shrink-0 rounded-lg px-1.5 text-[11px] font-bold text-slate-400 hover:text-slate-100 hover:bg-slate-800 cursor-pointer">
                {voice.lang === 'hi-IN' ? 'हिं' : 'EN'}
              </button>
            )}
            <button
              onClick={() => (voice.listening ? voice.stop() : voice.start())}
              disabled={!voice.supported || sending}
              title={!voice.supported ? 'Is browser mein awaaz se poochna nahi chalta (Chrome ya Edge mein chalega)'
                : voice.listening ? 'Rok do' : `Boliye (${voice.lang === 'hi-IN' ? 'हिंदी' : 'English'})`}
              aria-label={voice.listening ? 'Stop listening' : 'Speak your question'}
              className={`relative h-9 w-9 shrink-0 rounded-full flex items-center justify-center cursor-pointer disabled:cursor-not-allowed disabled:opacity-40 transition-colors ${
                voice.listening ? 'bg-rose-600 text-white disha-mic-on' : 'text-slate-400 hover:text-slate-100 hover:bg-slate-800'}`}>
              <Icon name={voice.listening ? 'stop' : voice.supported ? 'mic' : 'mic_off'} className="text-[20px]" />
            </button>
            <button onClick={() => ask(input)} disabled={!input.trim() || sending || voice.listening} title="Bhejo (Enter)" aria-label="Send"
              className="h-9 w-9 shrink-0 rounded-full disha-orb text-white flex items-center justify-center disabled:opacity-35 cursor-pointer disabled:cursor-default transition-opacity">
              <Icon name="arrow_upward" className="text-[19px]" />
            </button>
          </div>
          <p className="mt-1.5 text-center text-[10.5px] text-slate-500">
            <span className="text-emerald-400 font-semibold">⚡ Instant</span> project index se · <span className="text-violet-300 font-semibold">✦ Claude</span> baaki sawaalon ke liye
          </p>
        </div>
      </div>
    </div>
  );
}
