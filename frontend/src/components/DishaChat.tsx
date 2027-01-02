/**
 * Chat with DISHA: the gradient "Chat with DISHA" pill in the top bar of every screen (ChatLauncher)
 * and the glassy floating panel it opens just under the top bar (a full-screen sheet on phones).
 * Ctrl+/ (⌘/ on a Mac) opens and closes it, Esc closes it.
 *
 * Answers come from DISHA's own project index in milliseconds ("Instant": tables, agents, workers,
 * files, functions, routes, screens) and are drawn as cards (chat/ChatCards); a question the index
 * cannot settle goes to Claude through the server's Claude bridge, within the chat's daily Claude
 * budget, and the panel polls /questions/{id} until the answer is in (the wait can be cancelled).
 * An admin can switch agents on or off from here after confirming; every other change is a link to
 * its own screen. A question can be spoken (chat/useVoice): it goes the same way as a typed one.
 * History stays in this browser tab only (sessionStorage).
 *
 * 2 Jan 2027, DISHA's avatar (avatar/): the launcher is DISHA herself, a 3D bubble at the bottom of the screen that
 * can be dragged anywhere (its place is remembered; a click without a drag opens the chat). In the chat's header she
 * mirrors the chat: listening while the mic records, thinking while an answer is on its way (Claude too), speaking
 * while her voice reads an answer, happy after praise. Praise and thanks get her own cute reply on this device, with
 * no server call; every other question goes the one way below (askDisha: the live data, the project index, the
 * knowledge packs, Claude and its saved answers), so the avatar has no brain of her own. Tapping her face in the
 * header gives a little "bonk".
 *
 * 25 Dec 2026 redesign (Mansi: "doesn't look premium; make it easier to understand"): a welcome
 * screen that says in one line what the chat does, with grouped example questions; one live status
 * pill; a source label ("Instant" / "Claude") and time on every answer; copy; quick replies;
 * markdown; a Claude progress bar with seconds and Cancel; and a plain note of what still works
 * when Claude is offline or the day's limit is used.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import type { NavTab } from './Header';
import { askDisha, cachedSummary, chatQuestion, chatSummary, confirmSwitch, decideChange, summaryAge, undoChange, uploadToChat } from '../api/chat';
import type { ChatCard, ChatSummary, ClaudeState } from '../api/chat';
import { AnswerBody, FollowUps, Icon, Text } from './chat/ChatCards';
import { useVoice, VOICE_BROWSERS } from './chat/useVoice';
import { DishaAvatar3D } from './avatar/DishaAvatar3D';
import { FeedbackButtons, LessonsPanel } from './chat/Lessons';
import { avatarBus, compliment, POKE_LINES, TICKLE_LINES, warmVoiceOnce, type AvatarState } from './avatar/speech';

/** Answers that are not knowledge to correct: praise and thanks replies, feedback thank-yous, change cards. */
const NO_FEEDBACK = new Set(['praise', 'thanks', 'feedback', 'help']);

/** The question and answer before this one ("Q: ...\nA: ..."), cut short; none when there is no answered pair. */
function lastExchange(ms: Msg[]): string | undefined {
  for (let i = ms.length - 1; i > 0; i--) {
    const a = ms[i], q = ms[i - 1];
    if (a.from === 'disha' && !a.pending && q.from === 'me' && a.text) {
      return `Q: ${q.text.slice(0, 200)}\nA: ${a.text.replace(/\s+/g, ' ').slice(0, 380)}`;
    }
  }
  return undefined;
}

interface Msg {
  id: string;
  from: 'me' | 'disha';
  text: string;
  /** When it was sent or answered (ms). Older history has none. */
  at?: number;
  card?: ChatCard;
  /** Claude is still answering this one. */
  pending?: string;
  /** When Claude was asked (ms), for the progress state. */
  startedAt?: number;
  /** The person stopped waiting for Claude. */
  cancelled?: boolean;
  /** The switch was confirmed or cancelled here. */
  done?: 'confirmed' | 'cancelled';
  error?: boolean;
  /** The question to ask again (error, cancelled, or the one Claude is answering). */
  retry?: string;
  voice?: boolean;
}

const STORE = 'disha-chat-history';
const SEEN = `${STORE}-seen`;
const UNREAD = `${STORE}-unread`;
const UNREAD_EVENT = 'disha-chat-unread';
const newId = () => Math.random().toString(36).slice(2, 10);
const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);
const isPhone = () => typeof window !== 'undefined' && window.matchMedia('(max-width: 639px)').matches;
const clock = (ms?: number) => (ms ? new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '');

/** The example questions on the welcome screen, in the three kinds of thing the chat answers. */
/** Eko and its offers, from kiosk.eko.in (30 Dec 2026). */
const EKO_EXAMPLES = { title: 'About Eko', icon: 'account_balance', tint: 'disha-grp-amber', qs: ['What is Eko?', 'ESAF registration fee?', 'Documents for SBI kiosk operator'] };

const EXAMPLES: { title: string; icon: string; tint: string; qs: string[] }[] = [
  { title: 'Numbers today', icon: 'monitoring', tint: 'disha-grp-sky', qs: ['How many leads today?', 'How many documents were submitted today?', 'How did the last campaign do?', 'How many replies did we get on WhatsApp today?'] },
  { title: 'How do I…', icon: 'school', tint: 'disha-grp-violet', qs: ['How do I start a campaign?', 'How can I see a lead\'s documents?', 'How do I teach the bot a new FAQ?'] },
  { title: 'Where, why & what…', icon: 'travel_explore', tint: 'disha-grp-emerald', qs: ['Where is the growth plan?', 'Why are leads not showing?', 'What is a qualified lead?'] },
];

function load(): Msg[] {
  try {
    const raw = sessionStorage.getItem(STORE);
    return raw ? (JSON.parse(raw) as Msg[]).slice(-60).map(m => (m.pending ? { ...m, startedAt: m.startedAt || Date.now() } : m)) : [];
  } catch {
    return [];
  }
}

function setUnread(n: number) {
  try { sessionStorage.setItem(UNREAD, String(n)); } catch { /* full */ }
  window.dispatchEvent(new CustomEvent(UNREAD_EVENT, { detail: n }));
}

/** One status for the header pill, and what still works when Claude cannot answer. */
type Status = { key: 'checking' | 'online' | 'offline' | 'off' | 'capped' | 'down'; label: string; tone: string; note?: string; title: string };
function statusOf(claude: ClaudeState | undefined, down: boolean): Status {
  const still = 'Instant answers still work: counts, tables, agents, workers, screens and where things are.';
  if (down) return { key: 'down', label: 'Can’t reach DISHA', tone: 'rose', title: 'The chat server did not answer.', note: 'DISHA’s server is not answering right now. Check your connection, then tap Retry on a question.' };
  if (!claude) return { key: 'checking', label: 'Instant ready', tone: 'emerald', title: 'Instant answers from the project index are ready.' };
  if (!claude.enabled) return { key: 'off', label: 'Instant only', tone: 'slate', title: 'Claude answers are switched off.', note: `Claude answers are switched off. ${still}` };
  if (!claude.bridge_alive) return { key: 'offline', label: 'Claude offline', tone: 'amber', title: 'Claude is offline; instant answers work.', note: `Claude is offline right now, so harder questions can’t be answered. ${still}` };
  if (claude.left_today <= 0) return { key: 'capped', label: 'Daily limit reached', tone: 'amber', title: `All ${claude.cap_today} Claude answers for today are used.`, note: `Today’s ${claude.cap_today} Claude answers are used up; Claude is back tomorrow. ${still}` };
  return { key: 'online', label: 'Claude online', tone: 'emerald', title: `${claude.left_today} of ${claude.cap_today} Claude answers left today.` };
}

/** DISHA's face: the gradient orb with a sparkle, and a status dot when asked. */
export function DishaAvatar({ size = 'h-8 w-8', icon = 'text-[17px]', ring = false, live }: { size?: string; icon?: string; ring?: boolean; live?: string }) {
  return (
    <span className={`relative ${size} shrink-0 rounded-full disha-orb flex items-center justify-center text-white ${ring ? 'disha-ring' : ''}`}>
      <Icon name="auto_awesome" className={icon} />
      {live && <span className={`absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full ring-2 ring-[#0c2531] disha-tone-dot-${live}`} />}
    </span>
  );
}

const POS_KEY = 'disha-avatar-pos';
const BUBBLE = 76;
type Pos = { x: number; y: number };
const clampPos = (p: Pos): Pos => ({
  x: Math.round(Math.min(Math.max(8, p.x), Math.max(8, window.innerWidth - BUBBLE - 8))),
  y: Math.round(Math.min(Math.max(8, p.y), Math.max(8, window.innerHeight - BUBBLE - 8))),
});
const defaultPos = (): Pos => ({ x: window.innerWidth - BUBBLE - 20, y: window.innerHeight - BUBBLE - 20 });
function loadPos(): Pos {
  try {
    const p = JSON.parse(localStorage.getItem(POS_KEY) || 'null') as Pos | null;
    if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) return clampPos(p);
  } catch { /* none */ }
  return clampPos(defaultPos());
}

/** DISHA's avatar bubble that opens the chat: at the bottom of every screen, draggable anywhere (its place is
 * kept in localStorage and inside the window); a click or tap without a drag opens the chat. It glows until the
 * chat is first opened, and shows a count when an answer arrived while the panel was closed. */
export function ChatLauncher({ open, onToggle, state }: { open: boolean; onToggle: () => void; state: AvatarState }) {
  // The bubble is hidden while the panel is open, so the panel marks the chat seen (DishaChat, below).
  const seen = sessionStorage.getItem(SEEN) === '1';
  const [unread, setUnreadState] = useState(() => Number(sessionStorage.getItem(UNREAD) || 0));
  const [pos, setPos] = useState<Pos>(loadPos);
  const [dragging, setDragging] = useState(false);
  const drag = useRef<{ id: number; sx: number; sy: number; ox: number; oy: number; moved: boolean } | null>(null);
  const dragged = useRef(false);
  useEffect(() => {
    const on = (e: Event) => setUnreadState(Number((e as CustomEvent<number>).detail) || 0);
    window.addEventListener(UNREAD_EVENT, on);
    const fit = () => setPos(p => clampPos(p));
    window.addEventListener('resize', fit);
    return () => { window.removeEventListener(UNREAD_EVENT, on); window.removeEventListener('resize', fit); };
  }, []);
  const dot = !open && (unread > 0 || !seen);
  return (
    <button
      type="button"
      onPointerDown={e => {
        if (e.button !== 0) return;
        drag.current = { id: e.pointerId, sx: e.clientX, sy: e.clientY, ox: pos.x, oy: pos.y, moved: false };
        dragged.current = false;
        // Captured from the start, so a quick flick that leaves the bubble still drags it.
        try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* not capturable */ }
      }}
      onPointerMove={e => {
        const d = drag.current;
        if (!d || d.id !== e.pointerId) return;
        if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) < 6) return;
        if (!d.moved) { d.moved = true; setDragging(true); }
        setPos(clampPos({ x: d.ox + e.clientX - d.sx, y: d.oy + e.clientY - d.sy }));
      }}
      onPointerUp={e => {
        const d = drag.current;
        drag.current = null;
        if (!d || d.id !== e.pointerId) return;
        if (d.moved) {
          dragged.current = true;
          setDragging(false);
          const p = clampPos({ x: d.ox + e.clientX - d.sx, y: d.oy + e.clientY - d.sy });
          setPos(p);
          try { localStorage.setItem(POS_KEY, JSON.stringify(p)); } catch { /* full */ }
        }
      }}
      onPointerCancel={() => { drag.current = null; setDragging(false); }}
      onClick={() => { if (dragged.current) { dragged.current = false; return; } onToggle(); }}
      aria-label={unread ? `Chat with DISHA, ${unread} new answer${unread === 1 ? '' : 's'}` : 'Chat with DISHA'}
      aria-expanded={open}
      title={`Chat with DISHA (${isMac ? '⌘' : 'Ctrl'} + /) · drag to move me`}
      style={{ left: pos.x, top: pos.y, width: BUBBLE, height: BUBBLE, touchAction: 'none' }}
      className={`disha-avatar-launcher fixed z-[58] rounded-full select-none ${dragging ? 'cursor-grabbing disha-avatar-launcher-drag' : 'cursor-pointer'} ${dot ? 'disha-launcher-pulse' : ''}`}>
      <DishaAvatar3D state={state} framing="bust" className="h-full w-full rounded-full overflow-hidden pointer-events-none" />
      {dot && (
        <span className={`absolute top-0.5 right-0.5 h-4 rounded-full text-[9.5px] font-bold leading-4 text-center ring-2 ring-white/90 ${unread ? 'min-w-[16px] px-1 bg-rose-500 text-white' : 'w-3 h-3 bg-amber-400'}`}>
          {unread ? unread : ''}
        </span>
      )}
    </button>
  );
}

/** Claude is answering: a progress bar, the seconds gone, where it is, and Cancel. */
function ClaudeProgress({ startedAt, now, onCancel }: { startedAt: number; now: number; onCancel: () => void }) {
  const s = Math.max(0, Math.floor((now - startedAt) / 1000));
  const steps = ['Read the project index', 'Asked Claude', 'Writing the answer'];
  const at = s < 2 ? 1 : s < 6 ? 2 : 3;
  // Most answers take 10–30 s: the bar eases towards the end and never claims to be done.
  const pct = Math.min(95, Math.round((1 - Math.exp(-s / 14)) * 100));
  return (
    <div className="disha-shimmer disha-claude-wait rounded-2xl rounded-tl-md border border-violet-700/50 p-3" role="status">
      <div className="flex items-center gap-2">
        <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-bold text-white disha-claude-badge">
          <Icon name="auto_awesome" className="text-[12px] disha-spin-slow" />Claude
        </span>
        <span className="text-[12.5px] font-semibold text-slate-100">is thinking…</span>
        <span className="ml-auto rounded-full bg-slate-950/60 px-2 py-0.5 text-[11px] font-semibold tabular-nums text-violet-300" aria-label={`${s} seconds`}>{s}s</span>
      </div>
      <div className="mt-2.5 h-1.5 rounded-full bg-slate-800 overflow-hidden" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label="Claude's progress">
        <div className="h-full rounded-full disha-progress transition-[width] duration-1000 ease-out" style={{ width: `${Math.max(pct, 4)}%` }} />
      </div>
      <ol className="mt-2.5 space-y-1">
        {steps.map((t, i) => (
          <li key={t} className={`flex items-center gap-1.5 text-[12px] ${i < at ? 'text-slate-200' : 'text-slate-500'}`}>
            <Icon name={i < at - 1 ? 'check_circle' : i === at - 1 ? 'progress_activity' : 'radio_button_unchecked'}
              className={`text-[15px] ${i < at - 1 ? 'text-emerald-400' : i === at - 1 ? 'text-violet-300 disha-spin' : ''}`} />
            {t}
          </li>
        ))}
      </ol>
      <div className="mt-2.5 flex items-center gap-2">
        <p className="flex-1 text-[11px] text-slate-400">{s >= 25 ? 'A long one: the answer will appear here as soon as it’s ready.' : 'Usually 10–30 seconds. You can keep using the app.'}</p>
        <button onClick={onCancel}
          className="shrink-0 inline-flex items-center gap-1 rounded-lg border border-slate-600 px-2.5 py-1 text-[11.5px] font-semibold text-slate-300 hover:bg-slate-800 hover:text-slate-100 cursor-pointer">
          <Icon name="close" className="text-[14px]" />Cancel
        </button>
      </div>
    </div>
  );
}

function Typing() {
  return (
    <div className="flex gap-2 items-end disha-msg-in" aria-label="DISHA is typing">
      <DishaAvatar size="h-7 w-7" icon="text-[15px]" />
      <div className="disha-bubble rounded-2xl rounded-tl-md border border-slate-700/60 px-3.5 py-3">
        <span className="flex gap-1">
          {[0, 1, 2].map(i => <span key={i} className="disha-dot h-2 w-2 rounded-full" style={{ animationDelay: `${i * 150}ms` }} />)}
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

/** Where an answer came from: Instant (the project index) or Claude. */
function SourceLabel({ card }: { card?: ChatCard }) {
  if (card?.tier === 'claude') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold tracking-wide text-white disha-claude-badge" title="Answered by Claude">
        <Icon name="auto_awesome" className="text-[11px]" />{card.cached ? 'Claude · saved answer' : 'Claude'}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold tracking-wide bg-emerald-950 text-emerald-300 border border-emerald-800/60" title="Answered instantly from DISHA's project index">
      <Icon name="bolt" className="text-[11px]" />Instant
      {typeof card?.ms === 'number' && <span className="font-medium opacity-80">· {card.ms < 1 ? '<1' : Math.round(card.ms)} ms</span>}
    </span>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => navigator.clipboard?.writeText(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1400); }).catch(() => undefined);
  return (
    <button onClick={copy} title={copied ? 'Copied' : 'Copy answer'} aria-label={copied ? 'Copied' : 'Copy answer'}
      className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10.5px] font-semibold cursor-pointer transition-colors ${copied ? 'text-emerald-400' : 'text-slate-500 hover:text-slate-200 hover:bg-slate-800/70'}`}>
      <Icon name={copied ? 'check' : 'content_copy'} className="text-[13px]" />{copied ? 'Copied' : 'Copy'}
    </button>
  );
}

function RetryButton({ label, onClick, tone }: { label: string; onClick: () => void; tone?: 'rose' }) {
  return (
    <button onClick={onClick}
      className={`mt-2 inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11.5px] font-semibold cursor-pointer ${
        tone === 'rose' ? 'border-rose-700/60 text-rose-200 hover:bg-rose-900/60' : 'border-slate-600 text-slate-200 hover:bg-slate-800'}`}>
      <Icon name="refresh" className="text-[14px]" />{label}
    </button>
  );
}

/** What still works when Claude can't answer (or the server can't be reached). */
function StatusNote({ status, compact }: { status: Status; compact?: boolean }) {
  const icon = status.key === 'down' ? 'cloud_off' : status.key === 'capped' ? 'hourglass_disabled' : status.key === 'off' ? 'toggle_off' : 'wifi_off';
  const rose = status.key === 'down';
  return (
    <div role="status"
      className={`${compact ? 'mb-2 px-2.5 py-1.5 text-[11.5px]' : 'px-3 py-2.5 text-[12px]'} flex items-start gap-2 rounded-xl leading-snug ${
        rose ? 'bg-rose-950 text-rose-200 ring-1 ring-rose-800/60' : 'bg-amber-950 text-amber-200 ring-1 ring-amber-800/60'}`}>
      <Icon name={icon} className={`text-[16px] ${rose ? 'text-rose-400' : 'text-amber-400'}`} />
      <span>{status.note}</span>
    </div>
  );
}

/** Header pill colours are fixed in CSS (disha-pill-*): the header is dark in both themes. */
const TONE_PILL: Record<string, string> = { emerald: 'disha-pill-emerald', amber: 'disha-pill-amber', rose: 'disha-pill-rose', slate: 'disha-pill-slate' };

export function DishaChat({ open, onOpenChange, onNavigate, canOpen }: {
  open: boolean; onOpenChange: (open: boolean) => void; onNavigate: (tab: NavTab) => void;
  /** Whether this account may open a tab; a tab it may not open gets a note, never a silent nothing. */
  canOpen?: (tab: NavTab) => boolean;
}) {
  const [msgs, setMsgs] = useState<Msg[]>(load);
  // The last exchange, sent with the next question so a follow-up ("I am asking about the amount") is understood.
  const msgsRef = useRef<Msg[]>(msgs);
  msgsRef.current = msgs;
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [summary, setSummary] = useState<ChatSummary | null>(cachedSummary);
  const [down, setDown] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const sendingRef = useRef(false);
  const openRef = useRef(open);
  const downRef = useRef(down);
  const unreadRef = useRef(Number(sessionStorage.getItem(UNREAD) || 0));
  useEffect(() => { openRef.current = open; downRef.current = down; }, [open, down]);
  // The avatar: an answer waiting for her voice to start, a short happy spell after praise, a line she is saying.
  const [revealing, setRevealing] = useState(false);
  /** The Lessons learned view in place of the conversation (2 Jan 2027). */
  const [showLessons, setShowLessons] = useState(false);
  const [happy, setHappy] = useState(false);
  const [quip, setQuip] = useState<string | null>(null);
  const revealingQids = useRef(new Set<string>());
  const happyTimer = useRef<number | undefined>(undefined);
  const beHappy = useCallback((ms: number) => {
    setHappy(true);
    window.clearTimeout(happyTimer.current);
    happyTimer.current = window.setTimeout(() => setHappy(false), ms);
  }, []);
  useEffect(() => { warmVoiceOnce(); return () => window.clearTimeout(happyTimer.current); }, []);
  useEffect(() => { if (open) sessionStorage.setItem(SEEN, '1'); }, [open]);

  useEffect(() => {
    try { sessionStorage.setItem(STORE, JSON.stringify(msgs.slice(-60))); } catch { /* full */ }
  }, [msgs]);

  // Opening the panel clears the unread count.
  useEffect(() => { if (open && unreadRef.current) { unreadRef.current = 0; setUnread(0); } }, [open]);
  const bumpUnread = useCallback(() => {
    if (openRef.current) return;
    unreadRef.current += 1;
    setUnread(unreadRef.current);
  }, []);

  const gotSummary = useCallback((s: ChatSummary) => { setSummary(s); setDown(false); }, []);
  // The figures are fetched when the app is idle after loading, so the panel opens with them.
  useEffect(() => {
    const w = window as unknown as { requestIdleCallback?: (cb: () => void) => number; cancelIdleCallback?: (id: number) => void };
    const go = () => { chatSummary().then(gotSummary).catch(() => setDown(true)); };
    if (w.requestIdleCallback) {
      const id = w.requestIdleCallback(go);
      return () => w.cancelIdleCallback?.(id);
    }
    const t = setTimeout(go, 800);
    return () => clearTimeout(t);
  }, [gotSummary]);
  const refreshSummary = useCallback(() => { chatSummary(true).then(gotSummary).catch(() => setDown(true)); }, [gotSummary]);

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
    if (!open) {
      // Closing: give focus back to the launcher rather than leave it inside a hidden panel.
      if (panelRef.current?.contains(document.activeElement)) setTimeout(() => document.querySelector<HTMLElement>('.disha-avatar-launcher')?.focus(), 0);
      return;
    }
    if (!cachedSummary() || downRef.current || summaryAge() > 60_000) refreshSummary();
    const t = setTimeout(() => { if (!isPhone()) inputRef.current?.focus(); }, 60);
    return () => clearTimeout(t);
  }, [open, refreshSummary]);

  // New message: to the bottom, unless DISHA's answer is taller than the window; then to its start.
  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    // The welcome screen starts at its top.
    if (!msgs.length) { el.scrollTop = 0; return; }
    requestAnimationFrame(() => {
      const all = el.querySelectorAll<HTMLElement>('[data-msg]');
      const last = sending ? undefined : all[all.length - 1];
      const tall = last?.dataset.msg === 'disha' && last.offsetHeight > el.clientHeight - 24;
      const top = tall ? last!.offsetTop - 12 : el.scrollHeight - el.clientHeight;
      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      el.scrollTo({ top, behavior: reduce || Math.abs(top - el.scrollTop) > el.clientHeight * 2 ? 'auto' : 'smooth' });
    });
  }, [msgs, open, sending]);
  // While Claude answers, keep its progress card in view if the reader is at the bottom.
  useEffect(() => {
    const el = listRef.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [now]);

  // The composer grows with what is typed, up to about five lines.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 128)}px`;
  }, [input, open]);

  // Questions with Claude: ask every 1.5 s until the answer is in; the seconds tick meanwhile.
  const waitingKey = msgs.filter(m => m.pending).map(m => m.pending as string).join(',');
  const voiceRef = useRef<ReturnType<typeof useVoice> | null>(null);
  const goRef = useRef<(tab: NavTab) => void>(() => {});
  useEffect(() => {
    if (!waitingKey) return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const t = setInterval(async () => {
      for (const qid of waitingKey.split(',')) {
        if (revealingQids.current.has(qid)) continue;
        try {
          const r = await chatQuestion(qid);
          if (r.card) {
            const card = r.card;
            // The answer appears when her voice starts saying it (at once with the speaker off).
            revealingQids.current.add(qid);
            const reveal = () => {
              revealingQids.current.delete(qid);
              setMsgs(ms => ms.map(m => m.pending === qid ? { ...m, pending: undefined, at: Date.now(), text: card.text, card } : m));
            };
            if (voiceRef.current) voiceRef.current.say(card.text, { onShow: reveal }); else reveal();
            // Claude's "Opening Applications" opens it, as an instant answer does.
            if (card.intent === 'open' && card.links?.[0]) goRef.current(card.links[0].tab);
            bumpUnread();
            refreshSummary();
          } else if (r.status === 'failed') {
            setMsgs(ms => ms.map(m => m.pending === qid
              ? { ...m, pending: undefined, error: true, at: Date.now(), text: 'Claude couldn’t finish this answer.' } : m));
            refreshSummary();
          }
        } catch {
          setMsgs(ms => ms.map(m => m.pending === qid
            ? { ...m, pending: undefined, error: true, at: Date.now(), text: 'Lost touch with Claude while it was answering.' } : m));
        }
      }
    }, 1500);
    return () => { clearInterval(t); clearInterval(tick); };
  }, [waitingKey, refreshSummary, bumpUnread]);

  const go = useCallback((tab: NavTab) => {
    if (canOpen && !canOpen(tab)) {
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', at: Date.now(),
        text: 'Your account does not open this screen, so I cannot take you there. An admin can give you access to it.' }]);
      return;
    }
    onNavigate(tab);
    if (isPhone()) onOpenChange(false);
  }, [onNavigate, onOpenChange, canOpen]);
  useEffect(() => { goRef.current = go; }, [go]);

  /** The one way a question is sent: typed, tapped or spoken. */
  const ask = useCallback(async (q: string, voice = false) => {
    const question = q.trim();
    if (!question || sendingRef.current) return;
    // Praise or thanks: her own cute reply on this device, no server call (the prototype's compliment reaction).
    const sweet = compliment(question);
    if (sweet) {
      setInput('');
      setMsgs(ms => [...ms, { id: newId(), from: 'me', text: question, voice, at: Date.now() }]);
      if (sweet.kind === 'praise') { avatarBus.emit({ type: 'shy' }); beHappy(2600); } else beHappy(1800);
      const card: ChatCard = { tier: 'instant', lang: sweet.lang === 'hi-IN' ? 'hi' : 'en', text: sweet.reply, intent: sweet.kind, ms: 0 };
      const show = () => { setRevealing(false); setMsgs(ms => [...ms, { id: newId(), from: 'disha', text: card.text, card, at: Date.now() }]); };
      setRevealing(true);
      window.setTimeout(() => voiceRef.current ? voiceRef.current.sayLine(sweet.reply, sweet.lang, {
        onShow: show,
        onEnd: () => { if (sweet.kind === 'praise') { avatarBus.emit({ type: 'hearts' }); beHappy(1500); } },
      }) : show(), sweet.kind === 'praise' ? 1100 : 500);
      return;
    }
    sendingRef.current = true;
    setInput('');
    setSending(true);
    setMsgs(ms => [...ms, { id: newId(), from: 'me', text: question, voice, at: Date.now() }]);
    try {
      const card = await askDisha(question, lastExchange(msgsRef.current));
      setDown(false);
      if (card.pending) {
        setNow(Date.now());
        setMsgs(ms => [...ms, { id: newId(), from: 'disha', text: card.text, pending: card.pending, startedAt: Date.now(), retry: question }]);
      } else {
        // The answer appears when her voice starts saying it (at once with the speaker off).
        const show = () => { setRevealing(false); setMsgs(ms => [...ms, { id: newId(), from: 'disha', text: card.text, card, at: Date.now() }]); };
        if (voiceRef.current?.speak) { setRevealing(true); voiceRef.current.say(card.text, { onShow: show }); } else show();
        // A typed "yes" or "undo" applied or took back a change: the page it lives on refreshes.
        if (card.change?.status === 'applied' || card.change?.status === 'undone') {
          window.dispatchEvent(new CustomEvent('disha-chat-changed', { detail: card.change }));
        }
        // "Open the inbox": the answer says it is opening, so it opens.
        if (card.intent === 'open' && card.links?.[0]) go(card.links[0].tab);
      }
      if (card.claude) setSummary(s => (s ? { ...s, claude: card.claude! } : s));
    } catch (e) {
      const msg = (e as Error).message || '';
      const offline = /fetch|network|load failed/i.test(msg) || (typeof navigator !== 'undefined' && !navigator.onLine);
      if (offline) setDown(true);
      setMsgs(ms => [...ms, {
        id: newId(), from: 'disha', error: true, retry: question, at: Date.now(),
        text: offline ? 'I couldn’t reach DISHA’s server. Check your connection and try again.' : `Something went wrong on my side (${msg}).`,
      }]);
    } finally {
      sendingRef.current = false;
      setSending(false);
      if (!isPhone()) inputRef.current?.focus();
    }
  }, [go, beHappy]);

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
        { id: newId(), from: 'disha', at: Date.now(), text: `**${r.label}** is now **${r.on ? 'ON' : 'OFF'}**. ${r.change}` }]);
    } catch (e) {
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', error: true, at: Date.now(), text: `The switch didn’t change: ${(e as Error).message}` }]);
    } finally {
      setBusyId(null);
    }
  };
  // Change it by chat (1 Jan 2027): Apply / Skip and Undo call the server, which checks the person's rights
  // again; its answer replaces the card, so the card always shows what was saved.
  const decide = async (m: Msg, id: string, decision: 'apply' | 'skip') => {
    try {
      const r = await decideChange(id, decision);
      window.dispatchEvent(new CustomEvent('disha-chat-changed', { detail: r.change }));
      setMsgs(ms => ms.map(x => x.id === m.id ? { ...x, card: r.card, text: r.card.text } : x));
    } catch (e) {
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', error: true, at: Date.now(), text: `Nothing was changed: ${(e as Error).message}` }]);
    }
  };
  const undoIt = async (m: Msg, id: string) => {
    try {
      const r = await undoChange(id);
      window.dispatchEvent(new CustomEvent('disha-chat-changed', { detail: r.change }));
      setMsgs(ms => ms.map(x => x.id === m.id ? { ...x, card: r.card, text: r.card.text } : x));
    } catch (e) {
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', error: true, at: Date.now(), text: `It couldn’t be undone: ${(e as Error).message}` }]);
    }
  };
  // A rulebook or FAQ sheet dropped into the chat: DISHA reads it and proposes what it sets.
  const fileRef = useRef<HTMLInputElement>(null);
  const sendFile = async (file: File) => {
    if (sendingRef.current) return;
    sendingRef.current = true;
    setSending(true);
    setMsgs(ms => [...ms, { id: newId(), from: 'me', text: `📎 ${file.name}`, at: Date.now() }]);
    try {
      const card = await uploadToChat(file);
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', text: card.text, card, at: Date.now() }]);
    } catch (e) {
      setMsgs(ms => [...ms, { id: newId(), from: 'disha', error: true, at: Date.now(), text: `DISHA couldn’t read that file (${(e as Error).message}).` }]);
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };
  // Other pages ask through the chat (the Bot Rules page's "Change these by chat"): open it and ask.
  useEffect(() => {
    const onAsk = (e: Event) => {
      const q = (e as CustomEvent<string>).detail;
      if (typeof q !== 'string' || !q.trim()) return;
      onOpenChange(true);
      ask(q);
    };
    window.addEventListener('disha-chat-ask', onAsk);
    return () => window.removeEventListener('disha-chat-ask', onAsk);
  }, [ask, onOpenChange]);
  const cancel = (m: Msg) => setMsgs(ms => ms.map(x => x.id === m.id ? { ...x, done: 'cancelled' as const } : x));
  const stopWaiting = (m: Msg) => setMsgs(ms => ms.map(x => x.id === m.id ? { ...x, pending: undefined, cancelled: true, at: Date.now() } : x));

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); ask(input); }
  };

  const avatarState: AvatarState = voice.listening ? 'listening' : voice.speaking ? 'speaking'
    : (sending || revealing || !!waitingKey) ? 'thinking' : happy ? 'happy' : 'idle';
  /** A tap on her face: a little bonk and a line; on her body: a giggle. */
  const onPoke = (onHead: boolean, count: number) => {
    const line = onHead ? POKE_LINES[Math.min(count, POKE_LINES.length) - 1] : TICKLE_LINES[count % TICKLE_LINES.length];
    if (!onHead) beHappy(1400);
    voice.sayLine(line, 'hi-IN', { onShow: () => setQuip(line), onEnd: () => setTimeout(() => setQuip(q => (q === line ? null : q)), 400) },
      { rate: 1.1, pitch: onHead ? 1.3 : 1.35 });
  };

  const claude = summary?.claude;
  const status = statusOf(claude, down);
  const shown = voice.listening ? (voice.interim || '') : input;
  const lastDisha = [...msgs].reverse().find(m => m.from === 'disha')?.id;
  const limited = status.key === 'offline' || status.key === 'capped' || status.key === 'off';

  return (
    <div className="disha-chat select-text">
      {!open && <ChatLauncher open={open} onToggle={() => onOpenChange(true)} state={avatarState} />}
      {/* Phones: a dim layer behind the sheet. */}
      <div onClick={() => onOpenChange(false)} aria-hidden="true"
        className={`sm:hidden fixed inset-0 z-[59] bg-black/50 transition-opacity duration-200 ${open ? 'opacity-100' : 'opacity-0 pointer-events-none'}`} />
      <div
        ref={panelRef}
        role="dialog"
        aria-label="Chat with DISHA"
        aria-hidden={!open}
        className={`disha-panel fixed z-[60] flex flex-col overflow-hidden
          inset-0 sm:inset-auto sm:top-[4.1rem] sm:right-4 sm:w-[460px] sm:h-[min(740px,calc(100vh-5.25rem))] sm:rounded-3xl
          ${open ? 'disha-panel-open' : 'disha-panel-closed pointer-events-none'}`}>

        {/* Header: always the dark teal-to-indigo gradient, white text, in both themes. */}
        <div className="disha-chat-head relative shrink-0 px-4 pt-3.5 pb-3 text-white">
          <div className="relative flex items-center gap-3">
            <span className="relative h-16 w-16 shrink-0">
              <DishaAvatar3D state={avatarState} framing="bust" pokeable onPoke={onPoke}
                className="disha-head-avatar h-16 w-16 rounded-2xl overflow-hidden cursor-pointer" />
              <span className={`absolute bottom-0.5 right-0.5 h-3 w-3 rounded-full ring-2 ring-[#0c2531] disha-tone-dot-${status.tone}`} aria-hidden="true" />
              {quip && (
                <span role="status" className="disha-quip absolute left-1 top-[calc(100%+6px)] z-10 whitespace-nowrap rounded-xl px-2.5 py-1 text-[12px] font-semibold">
                  {quip}
                </span>
              )}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5">
                <h2 className="text-[16px] font-bold leading-tight font-heading tracking-tight">DISHA</h2>
                <span className="rounded-full bg-white/15 px-1.5 py-px text-[9.5px] font-bold uppercase tracking-wider">Acquisition assistant</span>
              </div>
              <p className="text-[11.5px] text-white/70 leading-tight truncate">
                {avatarState === 'listening' ? 'Listening…' : avatarState === 'thinking' ? 'Thinking…' : avatarState === 'speaking' ? 'Speaking…' : 'Ask me anything · tap my face, I dare you'}
              </p>
              <span title={status.title}
                className={`mt-1 inline-flex items-center gap-1.5 rounded-full border px-2 py-[2px] text-[10.5px] font-semibold ${TONE_PILL[status.tone]}`}>
                <span className={`h-1.5 w-1.5 rounded-full disha-tone-dot-${status.tone} ${status.key === 'online' || status.key === 'checking' ? 'disha-live' : ''}`} />
                {status.label}
                {status.key === 'online' && claude && <span className="font-medium text-white/70 tabular-nums">· {claude.left_today}/{claude.cap_today} left today</span>}
              </span>
            </div>
            <div className="flex items-center gap-0.5 self-start">
              {voice.canSpeak && (
                <button title={voice.speak ? 'Stop reading answers aloud' : 'Read answers aloud'} aria-label={voice.speak ? 'Stop reading answers aloud' : 'Read answers aloud'} aria-pressed={voice.speak}
                  onClick={() => voice.setSpeak(!voice.speak)}
                  className={`disha-head-btn h-8 w-8 rounded-lg flex items-center justify-center cursor-pointer ${voice.speak ? 'bg-white/20 text-white' : 'text-white/70 hover:text-white hover:bg-white/10'}`}>
                  <Icon name={voice.speak ? 'volume_up' : 'volume_off'} className="text-[18px]" />
                </button>
              )}
              <button title={showLessons ? 'Back to the chat' : 'Lessons learned: feedback and what DISHA learned'}
                aria-label={showLessons ? 'Back to the chat' : 'Lessons learned'} aria-pressed={showLessons}
                onClick={() => setShowLessons(v => !v)}
                className={`disha-head-btn h-8 w-8 rounded-lg flex items-center justify-center cursor-pointer ${showLessons ? 'bg-white/20 text-white' : 'text-white/70 hover:text-white hover:bg-white/10'}`}>
                <Icon name="school" className="text-[18px]" />
              </button>
              {msgs.length > 0 && (
                <button title="New chat" aria-label="Start a new chat" onClick={() => setMsgs([])}
                  className="disha-head-btn h-8 w-8 rounded-lg text-white/70 hover:text-white hover:bg-white/10 flex items-center justify-center cursor-pointer">
                  <Icon name="edit_square" className="text-[18px]" />
                </button>
              )}
              <button title="Close (Esc)" aria-label="Close chat" onClick={() => onOpenChange(false)}
                className="disha-head-btn h-8 w-8 rounded-lg text-white/70 hover:text-white hover:bg-white/10 flex items-center justify-center cursor-pointer">
                <Icon name="close" className="text-[20px]" />
              </button>
            </div>
          </div>
        </div>

        <div ref={listRef} role="log" aria-live="polite" aria-label="Conversation"
          className="disha-chat-body relative flex-1 overflow-y-auto overscroll-contain px-3.5 py-4 space-y-4">
          {showLessons ? <LessonsPanel onClose={() => setShowLessons(false)} /> : <>
          {msgs.length === 0 && (
            <div className="disha-msg-in space-y-4">
              {/* Hero: what the chat does, in one line, and how answers come. */}
              <div className="disha-hero relative overflow-hidden rounded-2xl p-4 text-white" style={{ backgroundImage: 'linear-gradient(135deg, #0a3543 0%, #1e3a8a 55%, #6d28d9 100%)' }}>
                <span className="disha-hero-glow" aria-hidden="true" />
                <div className="relative flex items-center gap-3">
                  <DishaAvatar size="h-12 w-12" icon="text-[24px]" ring />
                  <div className="min-w-0">
                    <p className="text-[17px] font-bold font-heading leading-tight">Hi, I’m DISHA</p>
                    <p className="mt-0.5 text-[12.5px] text-white/85 leading-snug">Ask me about this project: numbers, how to do things, and where things are.</p>
                  </div>
                </div>
                <div className="relative mt-3.5 grid grid-cols-2 gap-2">
                  <div className="rounded-xl bg-white/10 ring-1 ring-white/15 px-2.5 py-2">
                    <div className="flex items-center gap-1 text-[11.5px] font-bold"><Icon name="bolt" className="text-[15px] disha-hero-bolt" />Instant</div>
                    <div className="text-[10.5px] text-white/70 leading-snug">From the project index, in milliseconds</div>
                  </div>
                  <div className="rounded-xl bg-white/10 ring-1 ring-white/15 px-2.5 py-2">
                    <div className="flex items-center gap-1 text-[11.5px] font-bold"><Icon name="auto_awesome" className="text-[15px] text-fuchsia-300" />Claude</div>
                    <div className="text-[10.5px] text-white/70 leading-snug">
                      {status.key === 'online' && claude ? `Harder questions · ${claude.left_today} left today` : status.key === 'checking' ? 'Harder questions, in 10–30 s' : status.label}
                    </div>
                  </div>
                </div>
                <div className="relative mt-2.5 mb-1 flex items-center gap-1.5 text-[9.5px] font-semibold uppercase tracking-wider text-white/60">
                  <Icon name="today" className="text-[12px]" />Today (IST) · tap a number to ask
                </div>
                <div className="relative grid grid-cols-4 gap-1.5">
                  {([['leads', 'Leads', 'person_add', 'How many leads today?'],
                     ['replied', 'Replied', 'forum', 'How many people replied on WhatsApp today?'],
                     ['sent', 'Sent', 'send', 'How many messages were sent today?'],
                     ['attention', 'Need you', 'support_agent', 'Which chats need attention?']] as const).map(([k, label, icon, q]) => {
                    const v = summary?.today?.[k];
                    const yday = k === 'attention' ? undefined : summary?.today?.[`${k}_yesterday` as const];
                    const hidden = summary?.today && v === null;
                    return (
                      <button key={k} type="button" onClick={() => ask(q)} disabled={hidden || undefined}
                        title={hidden ? 'Your account does not open this screen' : q}
                        className={`rounded-lg py-1.5 text-center transition ${hidden ? 'bg-black/15 opacity-60 cursor-not-allowed' : 'bg-black/20 hover:bg-black/30 hover:-translate-y-px active:translate-y-0'} ${k === 'attention' && v ? 'ring-1 ring-amber-300/70' : ''}`}>
                        <div className="flex items-center justify-center gap-1">
                          <Icon name={icon} className={`text-[13px] ${k === 'attention' && v ? 'text-amber-200' : 'text-cyan-200'}`} />
                          <span className="text-[15px] font-bold tabular-nums leading-tight">
                            {summary ? (typeof v === 'number' ? v.toLocaleString('en-IN') : '–') : down ? '–' : <span className="inline-block h-3.5 w-5 rounded bg-white/20 animate-pulse align-middle" />}
                          </span>
                        </div>
                        <div className="text-[9px] uppercase tracking-wider text-white/65">{label}</div>
                        <div className="text-[9px] text-white/50 tabular-nums">
                          {k === 'attention' ? 'right now' : typeof yday === 'number' ? `${yday.toLocaleString('en-IN')} yesterday` : '\u00a0'}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>

              {status.note && <StatusNote status={status} />}

              {/* Example questions, grouped by what they ask. */}
              <div className="space-y-3">
                <p className="px-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500">Try asking</p>
                {(summary?.eko ? [...EXAMPLES, EKO_EXAMPLES] : EXAMPLES).map(g => (
                  <div key={g.title}>
                    <div className="mb-1.5 flex items-center gap-1.5 px-1">
                      <span className={`h-5 w-5 rounded-md flex items-center justify-center text-white ${g.tint}`}><Icon name={g.icon} className="text-[13px]" /></span>
                      <span className="text-[12px] font-semibold text-slate-200">{g.title}</span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {g.qs.map(q => (
                        <button key={q} onClick={() => ask(q)} className="disha-chip inline-flex items-center gap-1 rounded-full px-3 py-1.5 text-[12px] font-medium cursor-pointer">
                          {q}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
              <p className="flex items-center justify-center gap-1.5 text-[11.5px] text-slate-500">
                {voice.supported
                  ? <><Icon name="mic" className="text-[15px] text-rose-400" />Tap the mic to speak: हिंदी, Hinglish or English</>
                  : <span title={VOICE_BROWSERS} className="inline-flex items-center gap-1.5"><Icon name="translate" className="text-[15px] text-sky-400" />Type in हिंदी, Hinglish or English · {VOICE_BROWSERS}</span>}
              </p>
            </div>
          )}

          {msgs.map((m, i) => m.from === 'me' ? (
            <div key={m.id} data-msg="me" className="flex flex-col items-end disha-msg-in">
              <div className="max-w-[85%] rounded-2xl rounded-br-md px-3.5 py-2 text-[13px] leading-relaxed text-white disha-me whitespace-pre-wrap break-words">{m.text}</div>
              <span className="mt-1 mr-1 inline-flex items-center gap-1 text-[10px] text-slate-500">
                {m.voice && <><Icon name="mic" className="text-[11px]" />spoken ·</>}{clock(m.at) || 'You'}
              </span>
            </div>
          ) : (
            <div key={m.id} data-msg="disha" className="flex gap-2 items-start disha-msg-in">
              <DishaAvatar size="h-7 w-7" icon="text-[15px]" />
              <div className="min-w-0 flex-1">
                {!m.pending && (
                  <div className="mb-1 flex items-center gap-1.5 text-[10.5px] text-slate-500">
                    <span className="font-semibold text-slate-300">DISHA</span>
                    {m.card ? <SourceLabel card={m.card} /> : !m.error && !m.cancelled ? <SourceLabel /> : null}
                    {m.at && <span className="tabular-nums">{clock(m.at)}</span>}
                  </div>
                )}
                {m.pending ? (
                  <ClaudeProgress startedAt={m.startedAt || now} now={now} onCancel={() => stopWaiting(m)} />
                ) : m.cancelled ? (
                  <div className="disha-bubble rounded-2xl rounded-tl-md border border-slate-700/60 px-3.5 py-2.5 text-[12.5px] text-slate-300">
                    <div className="flex items-start gap-2">
                      <Icon name="do_not_disturb_on" className="text-[17px] text-slate-500" />
                      <span>You stopped waiting. Claude may still finish; ask again in a minute to get the saved answer.</span>
                    </div>
                    {m.retry && <RetryButton label="Ask again" onClick={() => ask(m.retry!)} />}
                  </div>
                ) : m.error ? (
                  <div className="rounded-2xl rounded-tl-md border border-rose-800/60 bg-rose-950 px-3.5 py-2.5 text-[12.5px] text-rose-200">
                    <div className="flex items-start gap-2"><Icon name="cloud_off" className="text-[17px] text-rose-400" /><div className="min-w-0"><Text text={m.text} /></div></div>
                    {limited && <p className="mt-1.5 text-[11.5px] text-rose-300">{status.note}</p>}
                    {m.retry && <RetryButton label="Retry" onClick={() => ask(m.retry!)} tone="rose" />}
                  </div>
                ) : (
                  <div className={`disha-bubble rounded-2xl rounded-tl-md border px-3.5 py-2.5 text-[13px] text-slate-200 ${m.card?.tier === 'claude' ? 'border-violet-700/50 disha-claude-card' : 'border-slate-700/60'}`}>
                    {m.card
                      ? <AnswerBody card={m.card} done={m.done} busy={busyId === m.id} onNavigate={go} onAsk={q => ask(q)}
                          onConfirm={() => confirm(m)} onCancel={() => cancel(m)}
                          onDecide={(id, d) => decide(m, id, d)} onUndo={id => undoIt(m, id)} />
                      : <Text text={m.text} />}
                    <div className="mt-1.5 -mb-1 flex flex-wrap items-center justify-end gap-1">
                      {m.card && !NO_FEEDBACK.has(m.card.intent || '') && i > 0 && msgs[i - 1].from === 'me' && (
                        <FeedbackButtons question={msgs[i - 1].text} answer={m.card.text || m.text} lang={m.card.lang} />
                      )}
                      <CopyButton text={m.card?.text || m.text} />
                    </div>
                  </div>
                )}
                {m.id === lastDisha && !sending && m.card?.suggestions && m.card.suggestions.length > 0 && (
                  <FollowUps items={m.card.suggestions} onAsk={q => ask(q)} />
                )}
              </div>
            </div>
          ))}
          {(sending || revealing) && <Typing />}
          </>}
        </div>

        {/* Composer */}
        <div className="disha-composer-wrap shrink-0 border-t border-slate-800/80 px-3 pt-2.5 pb-3">
          {msgs.length > 0 && status.note && <StatusNote status={status} compact />}
          {voice.error && (
            <div className="mb-2 flex items-start gap-1.5 rounded-lg border border-amber-800/60 bg-amber-950 px-2.5 py-1.5 text-[11.5px] text-amber-200">
              <Icon name="mic_off" className="text-[15px]" /><span className="flex-1">{voice.error}</span>
              <button onClick={() => voice.setError(null)} className="cursor-pointer text-amber-300" aria-label="Dismiss"><Icon name="close" className="text-[14px]" /></button>
            </div>
          )}
          <div className={`disha-composer flex items-end gap-1.5 rounded-2xl border pl-3 pr-1.5 py-1.5 transition-colors ${
            voice.listening ? 'border-rose-500/60' : 'border-slate-700 focus-within:border-sky-500/70'}`}>
            {voice.listening && !shown && (
              <span className="flex-1 flex items-center gap-2 py-1.5 text-[13px] text-rose-300"><Wave />Listening… speak now</span>
            )}
            <textarea
              ref={inputRef}
              rows={1}
              maxLength={500}
              value={shown}
              readOnly={voice.listening}
              onChange={e => setInput(e.target.value)}
              onKeyDown={onKeyDown}
              aria-label="Your question"
              placeholder={limited ? 'Ask an instant question…' : 'Ask DISHA anything…'}
              className={`flex-1 resize-none bg-transparent py-1.5 text-[13.5px] text-slate-100 placeholder:text-slate-500 outline-none max-h-32 ${voice.listening && !shown ? 'hidden' : ''} ${voice.listening ? 'italic text-rose-200' : ''}`}
            />
            <input ref={fileRef} type="file" className="hidden" aria-hidden="true" tabIndex={-1}
              accept=".md,.txt,.docx,.pdf,.html,.htm,.csv,.xlsx,.xls,.json"
              onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) sendFile(f); }} />
            {!voice.listening && (
              <button onClick={() => fileRef.current?.click()} disabled={sending}
                title="Drop in a rulebook or FAQ sheet: DISHA reads it and shows the change before anything is saved"
                aria-label="Attach a rulebook or FAQ file"
                className="h-9 w-9 shrink-0 rounded-full flex items-center justify-center text-slate-400 hover:text-slate-100 hover:bg-slate-800 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
                <Icon name="attach_file" className="text-[19px]" />
              </button>
            )}
            {voice.supported && !voice.listening && (
              <button onClick={() => voice.setLang(voice.lang === 'hi-IN' ? 'en-IN' : 'hi-IN')}
                title={`Speaking language: ${voice.lang === 'hi-IN' ? 'हिंदी (hi-IN)' : 'English (en-IN)'}. Tap to switch.`}
                aria-label={`Speaking language ${voice.lang === 'hi-IN' ? 'Hindi' : 'English'}; tap to switch`}
                className="h-8 shrink-0 rounded-lg px-1.5 text-[11px] font-bold text-slate-400 hover:text-slate-100 hover:bg-slate-800 cursor-pointer">
                {voice.lang === 'hi-IN' ? 'हिं' : 'EN'}
              </button>
            )}
            <button
              onClick={() => (voice.listening ? voice.stop() : voice.start())}
              disabled={!voice.supported || sending}
              title={!voice.supported ? VOICE_BROWSERS
                : voice.listening ? 'Stop' : `Speak (${voice.lang === 'hi-IN' ? 'हिंदी' : 'English'})`}
              aria-label={voice.listening ? 'Stop listening' : 'Speak your question'}
              className={`relative h-9 w-9 shrink-0 rounded-full flex items-center justify-center cursor-pointer disabled:cursor-not-allowed disabled:opacity-40 transition-colors ${
                voice.listening ? 'bg-rose-600 text-white disha-mic-on' : 'text-slate-400 hover:text-slate-100 hover:bg-slate-800'}`}>
              <Icon name={voice.listening ? 'stop' : voice.supported ? 'mic' : 'mic_off'} className="text-[20px]" />
            </button>
            <button onClick={() => ask(input)} disabled={!input.trim() || sending || voice.listening} title="Send (Enter)" aria-label="Send"
              className="disha-send h-9 w-9 shrink-0 rounded-full disha-orb text-white flex items-center justify-center disabled:opacity-35 cursor-pointer disabled:cursor-default transition-[opacity,transform] active:scale-90">
              <Icon name="arrow_upward" className="text-[19px]" />
            </button>
          </div>
          <p className="mt-1.5 hidden sm:flex items-center justify-center gap-2.5 text-[10.5px] text-slate-500">
            <span><kbd className="disha-kbd">Enter</kbd> send</span>
            <span><kbd className="disha-kbd">Shift</kbd> + <kbd className="disha-kbd">Enter</kbd> new line</span>
            <span><kbd className="disha-kbd">Esc</kbd> close</span>
          </p>
        </div>
      </div>
    </div>
  );
}
