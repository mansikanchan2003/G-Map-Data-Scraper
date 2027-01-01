import { AICallsCard } from '../components/AICalls';
import { InterestChip } from '../components/InterestChip';
import { SourceChip, sourceStyle } from '../components/SourceChip';
import { CallRecordingsCard } from '../components/CallRecordings';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ATTENTION_CHANGED, fetchBotSettings, fetchFaqAnswers, teachTheBot, type FaqAnswer, fetchChatSummary, fetchTickets, fetchConversation, fetchConversations, markConversationRead, setAttention, sendInboxMedia,
  saveBotSettings, sendInboxMessage, sendClaudeDraft, discardClaudeDraft, documentUrl, mediaUrl, putOnOptOut, takeOffOptOut, blockNumber, erasePerson,
  fetchUncertainInboundTasks, fetchUncertainOutboundIntents, reviewUncertainInboundTask, fileChatDocument,
  type ChatDocumentMark, type DocumentRow,
  type UncertainInboundTask, type UncertainOutboundIntent, type InboundReviewAction,
  type BotSettings, type ChatSummary, type ConversationDetail, type Ticket, type ConversationSummary, type ThreadMessage,
} from '../api/inbox';
import { DispositionChip, DispositionDialog, HandoverBar, useDispositionOptions } from '../components/Handover';
import { JourneyTimeline } from '../components/LeadJourney';
import { BankBadge } from '../components/PartnerPicker';

/**
 * Every conversation with the business number, and the place to answer it.
 *
 * A thread shows what the person sent, what the onboarding bot and the team
 * replied, and the campaign messages that reached the same number, so a
 * reply is read under what it answers. Typing back is possible only inside
 * Meta's 24-hour window, and the page says so rather than offering a box
 * that would be refused.
 */

const LIST_POLL_MS = 8000;
const THREAD_POLL_MS = 5000;

// Steps where the bot is still waiting for an answer, so it may reply on its
// own; at any other step the conversation is a person's to handle.
const BOT_WAITING = ['CHOOSE_LANG', 'AWAIT_PIN', 'AWAIT_EDUCATION', 'AWAIT_FRANCHISE', 'AWAIT_INVEST', 'AWAIT_DOCS', 'AWAIT_UPLOAD', 'AWAIT_WEBINAR', 'AWAIT_AVAILABILITY', 'GUIDANCE_QA'];

const LANGUAGE_NAMES: Record<string, string> = {
  en: 'English', hi: 'Hindi', mr: 'Marathi', pa: 'Punjabi', gu: 'Gujarati', bn: 'Bengali',
  ta: 'Tamil', te: 'Telugu', kn: 'Kannada', ml: 'Malayalam', or: 'Odia',
};

const errMsg = (e: unknown) => (e as { message?: string })?.message || 'Something went wrong';

const since = (iso: string | null) => {
  if (!iso) return '';
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'now';
  if (mins < 60) return `${mins}m`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  return new Date(iso).toLocaleDateString(undefined, { day: '2-digit', month: 'short' });
};

const clock = (iso: string) =>
  new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });

const dayLabel = (iso: string) => {
  const d = new Date(iso);
  const today = new Date();
  const yesterday = new Date(); yesterday.setDate(today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return 'Today';
  if (d.toDateString() === yesterday.toDateString()) return 'Yesterday';
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
};

/** Time left to send a typed message, or null once the window has closed. */
const windowLeft = (iso: string | null) => {
  if (!iso) return null;
  const mins = Math.floor((new Date(iso).getTime() - Date.now()) / 60000);
  if (mins <= 0) return null;
  if (mins < 60) return `${mins}m left`;
  return `${Math.floor(mins / 60)}h ${mins % 60}m left`;
};

const sizeLabel = (bytes: number) =>
  bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

const initials = (name: string | null, phone: string) => {
  const src = (name || '').trim();
  if (!src) return phone.slice(-2);
  return src.split(/\s+/).slice(0, 2).map(w => w[0]?.toUpperCase()).join('');
};

// --- Small pieces ------------------------------------------------------------

const BotChip: React.FC<{ step: string | null; label: string | null; paused: boolean }> = ({ step, label, paused }) => {
  if (!step) return null;
  const waiting = BOT_WAITING.includes(step);
  const cls = paused
    ? 'border-slate-700 bg-slate-800 text-slate-400'
    : step === 'SUBMITTED'
      ? 'border-emerald-800 bg-emerald-950 text-emerald-300'
      : step === 'HANDOVER'
        ? 'border-amber-800 bg-amber-950 text-amber-300'
        : waiting
          ? 'border-sky-800 bg-sky-950 text-sky-300'
          : 'border-slate-700 bg-slate-800 text-slate-300';
  return (
    <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[10px] font-semibold whitespace-nowrap ${cls}`}>
      <span className="material-symbols-outlined text-[12px]">{paused ? 'pause' : 'smart_toy'}</span>
      {paused ? 'Bot paused' : label || step}
    </span>
  );
};

const Ticks: React.FC<{ status: string | null }> = ({ status }) => {
  if (!status) return null;
  if (status === 'FAILED') return <span className="material-symbols-outlined text-[14px] text-rose-400" title="Not delivered">error</span>;
  const read = status === 'READ';
  const double = status === 'DELIVERED' || read;
  return (
    <span className={`material-symbols-outlined text-[14px] ${read ? 'text-sky-400' : 'text-slate-500'}`}
      title={status.charAt(0) + status.slice(1).toLowerCase()}>
      {double ? 'done_all' : 'done'}
    </span>
  );
};

/** WhatsApp's *bold* and _italic_, so a message reads here as it does on the phone. */
const formatted = (text: string): React.ReactNode[] =>
  text.split(/(\*[^*\n]+\*|_[^_\n]+_)/g).map((part, i) => {
    if (/^\*[^*\n]+\*$/.test(part)) return <strong key={i}>{part.slice(1, -1)}</strong>;
    if (/^_[^_\n]+_$/.test(part)) return <em key={i}>{part.slice(1, -1)}</em>;
    return part;
  });

const MEDIA_KINDS = ['image', 'video', 'audio', 'document', 'sticker'];

// The emoji most used in these chats; enough to reply warmly without a library.
const EMOJIS = [
  '😊', '🙏', '👍', '🙂', '😀', '😃', '😄', '😁', '😅', '😂',
  '🤝', '👏', '🙌', '💪', '👌', '✌️', '👋', '🤗', '😇', '🥳',
  '✅', '❌', '⭐', '🎉', '🔥', '💯', '📌', '📍', '📞', '📱',
  '💰', '💵', '🏦', '🏪', '📝', '📄', '📎', '📅', '⏰', '⌛',
  '❤️', '💙', '💚', '🧡', '🤔', '😔', '😢', '🙃', '👉', '➡️',
];

/** A file someone sent, shown the way WhatsApp would show it. */
const Media: React.FC<{ m: ThreadMessage }> = ({ m }) => {
  const [failed, setFailed] = useState(false);
  const p = m.payload || {};
  const src = mediaUrl(m.id);
  const label = (m.body || '').match(/^\[([^\]]+)\]/)?.[1] || 'File';

  if (p.blocked) {
    // A file that can carry malware: never fetched, opened or downloaded here.
    return (
      <div className="flex items-start gap-2 rounded-md border border-rose-800/60 bg-rose-950 px-2.5 py-2 w-64 max-w-full">
        <span className="material-symbols-outlined text-[20px] text-rose-300">gpp_bad</span>
        <div className="min-w-0 text-xs">
          <div className="font-semibold text-rose-200 truncate">{p.filename || label}: blocked as unsafe</div>
          <div className="text-rose-300/90 mt-0.5">{p.blocked}. It cannot be opened or downloaded. Do not ask them to send it again.</div>
        </div>
      </div>
    );
  }
  if (failed || p.fetch_error && !p.available) {
    return (
      <div className="flex items-center gap-2 text-xs text-slate-400">
        <span className="material-symbols-outlined text-[18px]">broken_image</span>
        <span>{label} could not be loaded from WhatsApp{p.fetch_error ? `: ${p.fetch_error}` : '.'}</span>
      </div>
    );
  }
  if (m.kind === 'image' || m.kind === 'sticker') {
    return (
      <a href={src} target="_blank" rel="noreferrer" className="block">
        <img src={src} alt={label} loading="lazy" onError={() => setFailed(true)}
          className={`rounded-md bg-slate-800 ${m.kind === 'sticker' ? 'w-32 h-32 object-contain bg-transparent' : 'max-h-80 w-auto max-w-full object-contain'}`} />
      </a>
    );
  }
  if (m.kind === 'video') {
    return <video src={src} controls preload="metadata" onError={() => setFailed(true)} className="rounded-md max-h-80 w-full bg-black" />;
  }
  if (m.kind === 'audio') {
    return <audio src={src} controls preload="metadata" onError={() => setFailed(true)} className="w-64 max-w-full" />;
  }
  const name = p.filename || 'Document';
  return (
    <div className="flex items-center gap-2 rounded-md border border-slate-700 bg-slate-950/60 px-2.5 py-2 w-60 max-w-full">
      <span className="material-symbols-outlined text-[22px] text-slate-400">
        {(p.mime_type || '').includes('pdf') ? 'picture_as_pdf' : 'description'}
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-sm text-slate-100 truncate">{name}</div>
        {p.size && <div className="text-[10px] text-slate-500">{sizeLabel(p.size)}</div>}
      </div>
      <a href={src} target="_blank" rel="noreferrer" title="Open" className="text-sky-400 hover:text-sky-300 shrink-0">
        <span className="material-symbols-outlined text-[18px]">open_in_new</span>
      </a>
      <a href={mediaUrl(m.id, true)} title="Download" className="text-sky-400 hover:text-sky-300 shrink-0">
        <span className="material-symbols-outlined text-[18px]">download</span>
      </a>
    </div>
  );
};

/** What a photo or PDF's chip needs: whose chat, their document rows, and who is looking. */
interface DocContext {
  phone: string;
  rows: DocumentRow[];
  readOnly: boolean;
  onFiled: (label: string) => void;
}

/**
 * Under a photo or PDF a campaign contact sent: what the document reader made
 * of it, and "File as…" for a team member when it could not place it (25 Dec 2026).
 */
const DocumentChip: React.FC<{ m: ThreadMessage; ctx: DocContext }> = ({ m, ctx }) => {
  const p = m.payload || {};
  const mark: ChatDocumentMark | undefined = p.document || undefined;
  const [open, setOpen] = useState(false);
  const [upward, setUpward] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc); };
  }, [open]);

  if (m.direction !== 'IN' || !['image', 'document'].includes(m.kind) || p.blocked) return null;
  const filed = !!(mark?.key && mark.kept);
  const canFile = !ctx.readOnly && !!p.available && !filed && ctx.rows.length > 0;
  if (!mark && !canFile) return null;

  const toggle = (e: React.MouseEvent<HTMLButtonElement>) => {
    // Open towards the side with room: the newest messages sit at the bottom of the thread.
    setUpward(e.currentTarget.getBoundingClientRect().top > 340);
    setError(null);
    setOpen(o => !o);
  };

  const file = async (row: DocumentRow) => {
    setBusy(row.key);
    setError(null);
    try {
      const res = await fileChatDocument(ctx.phone, m.id, row.key);
      setOpen(false);
      ctx.onFiled(res.document.label || row.label);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(null);
    }
  };

  const pill = 'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold shadow-sm';
  let status: React.ReactNode = null;
  if (filed) {
    status = (
      <span title={mark?.by_hand ? `Filed by hand${mark.by ? ` by ${mark.by}` : ''}` : 'Recognised and filed by the document reader'}
        className={`${pill} border-emerald-800 bg-gradient-to-r from-emerald-950 to-emerald-900/70 text-emerald-300`}>
        <span className="material-symbols-outlined text-[14px]">task_alt</span>
        Filed as {mark?.label || mark?.key}
        {mark?.by_hand && <span className="font-normal text-emerald-400/90">· by hand</span>}
      </span>
    );
  } else if (mark?.key) {
    status = (
      <span title="The reader recognised it, but this document was already on file: the first one stays."
        className={`${pill} border-slate-700 bg-slate-800/70 text-slate-300`}>
        <span className="material-symbols-outlined text-[14px]">library_add_check</span>
        {mark.label || mark.key} already on file
      </span>
    );
  } else if (mark) {
    status = (
      <span className={`${pill} border-amber-800 bg-gradient-to-r from-amber-950 to-amber-900/70 text-amber-300`}>
        <span className="material-symbols-outlined text-[14px]">{mark.error ? 'report' : 'help'}</span>
        {mark.error ? 'Couldn’t read this file' : 'Not recognised as a document'}
      </span>
    );
  }

  return (
    <div ref={box} className="relative flex flex-wrap items-center gap-1.5 mt-0.5">
      {status}
      {canFile && (
        <button type="button" onClick={toggle} aria-haspopup="menu" aria-expanded={open}
          className={mark
            ? `${pill} border-sky-800 bg-sky-950/70 text-sky-300 hover:bg-sky-900/70 transition-colors`
            : 'inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[11px] text-slate-500 hover:text-sky-300 hover:bg-sky-950/60 transition-colors'}>
          <span className="material-symbols-outlined text-[14px]">note_add</span>File as…
        </button>
      )}
      {open && (
        <div role="menu"
          className={`absolute left-0 z-30 w-72 max-w-[80vw] rounded-xl border border-slate-700 bg-slate-900 shadow-2xl overflow-hidden ${upward ? 'bottom-full mb-1.5' : 'top-full mt-1.5'}`}>
          <div className="flex items-center gap-2 px-3 py-2 border-b border-slate-800 bg-gradient-to-r from-sky-950 to-slate-900">
            <span className="material-symbols-outlined text-[18px] text-sky-400">folder_shared</span>
            <div className="min-w-0">
              <div className="text-xs font-semibold text-slate-100">File this {m.kind === 'image' ? 'photo' : 'file'} as</div>
              <div className="text-[10px] text-slate-500">It joins their documents, like an upload</div>
            </div>
          </div>
          <div className="max-h-64 overflow-y-auto py-1">
            {ctx.rows.map(row => (
              <button key={row.key} type="button" role="menuitem" disabled={row.done || !!busy}
                onClick={() => file(row)}
                title={row.done ? 'Already on file' : row.label}
                className={`w-full flex items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors ${
                  row.done ? 'text-slate-500 cursor-not-allowed' : 'text-slate-200 hover:bg-sky-950/70 hover:text-sky-200'}`}>
                <span className={`material-symbols-outlined text-[16px] ${row.done ? 'text-emerald-400' : 'text-slate-500'}`}>
                  {busy === row.key ? 'progress_activity' : row.done ? 'check_circle' : 'radio_button_unchecked'}
                </span>
                <span className="min-w-0 flex-1 truncate">{row.label}</span>
                {row.required && !row.done && (
                  <span className="shrink-0 rounded-full border border-amber-800 bg-amber-950 px-1.5 text-[9px] font-bold uppercase tracking-wide text-amber-300">Required</span>
                )}
                {row.done && <span className="shrink-0 text-[10px] text-emerald-400">On file</span>}
              </button>
            ))}
          </div>
          {error && (
            <div className="flex items-start gap-1.5 px-3 py-2 border-t border-rose-900 bg-rose-950/70 text-[11px] text-rose-300">
              <span className="material-symbols-outlined text-[14px]">error</span>{error}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

const Bubble: React.FC<{ m: ThreadMessage; doc?: DocContext }> = ({ m, doc }) => {
  const out = m.direction === 'OUT';
  const tapped = m.direction === 'IN' && (m.kind === 'button' || m.kind === 'interactive');

  let who: React.ReactNode = null;
  if (out) {
    if (m.kind === 'campaign') {
      who = <><span className="material-symbols-outlined text-[12px]">campaign</span>Campaign · {m.campaign}</>;
    } else if (m.sent_by === 'bot') {
      who = <><span className="material-symbols-outlined text-[12px]">smart_toy</span>Bot</>;
    } else if (m.sent_by) {
      who = <><span className="material-symbols-outlined text-[12px]">person</span>{m.sent_by}</>;
    }
  } else if (m.payload?.auto_reply) {
    // Their shop's own WhatsApp bot answered; the bot greeted them after it.
    who = <span title="Their shop's own WhatsApp bot answered, not a person. Not counted as a reply in Campaign insights."
      className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 text-amber-300 px-1.5 py-px">
      <span className="material-symbols-outlined text-[12px]">smart_toy</span>Their auto-reply</span>;
  }

  const buttons: string[] =
    m.kind === 'buttons' && Array.isArray(m.payload) ? m.payload.map((b: any) => b.title)
      : m.kind === 'campaign' && Array.isArray(m.payload) ? m.payload
        : [];

  return (
    <div className={`flex ${out ? 'justify-end' : 'justify-start'}`}>
      <div className={`max-w-[85%] sm:max-w-[70%] rounded-lg px-3 py-2 border shadow-sm ${
        out
          ? m.status === 'FAILED'
            ? 'bg-rose-950/60 border-rose-900'
            : m.kind === 'campaign' ? 'bg-slate-800/70 border-slate-700' : 'bg-emerald-950 border-emerald-900'
          : 'bg-slate-900 border-slate-800'
      }`}>
        {who && (
          <div className="flex items-center gap-1 text-[10px] font-semibold text-slate-400 mb-1 truncate">{who}</div>
        )}
        {tapped ? (
          <div className="flex items-center gap-1.5 text-sm text-amber-300">
            <span className="material-symbols-outlined text-[16px]">touch_app</span>
            Tapped “{m.body}”
          </div>
        ) : MEDIA_KINDS.includes(m.kind) ? (
          <div className="flex flex-col gap-1.5">
            <Media m={m} />
            {doc && <DocumentChip m={m} ctx={doc} />}
            {m.kind === 'audio' && m.payload?.transcript && (
              <div className="text-sm text-slate-200 whitespace-pre-wrap break-words select-text border-l-2 border-sky-700 pl-2">
                <span className="block text-[10px] text-sky-400 font-semibold mb-0.5">
                  Machine transcript{m.payload.language ? ` · ${LANGUAGE_NAMES[m.payload.language] || m.payload.language}` : ''} · may be wrong, listen to be sure
                </span>
                {m.payload.transcript}
              </div>
            )}
            {m.kind === 'audio' && !m.payload?.transcript && m.payload?.transcript_error && (
              <div className="text-[11px] text-slate-500">Could not transcribe: {m.payload.transcript_error}</div>
            )}
            {/* The caption, without the "[Photo]" label the list preview uses. */}
            {(m.body || '').replace(/^\[[^\]]+\]\s*/, '') && m.kind !== 'document' && (
              <div className="text-sm text-slate-100 whitespace-pre-wrap break-words select-text">
                {formatted((m.body || '').replace(/^\[[^\]]+\]\s*/, ''))}
              </div>
            )}
          </div>
        ) : (
          <div className="text-sm text-slate-100 whitespace-pre-wrap break-words select-text">
            {m.body ? formatted(m.body) : (m.kind === 'campaign' ? 'Template message' : '')}
          </div>
        )}
        {buttons.length > 0 && (
          <div className="flex flex-wrap gap-1 mt-2">
            {buttons.map(b => (
              <span key={b} className="text-[11px] px-2 py-0.5 rounded-full border border-sky-800 text-sky-300 bg-sky-950/60">{b}</span>
            ))}
          </div>
        )}
        {m.kind === 'link' && m.payload?.url && (
          <a href={m.payload.url} target="_blank" rel="noreferrer"
            className="mt-2 flex items-center justify-center gap-1 text-[12px] font-semibold px-2 py-1 rounded border border-sky-800 text-sky-300 bg-sky-950/60 hover:bg-sky-900/60">
            <span className="material-symbols-outlined text-[14px]">open_in_new</span>{m.payload.text}
          </a>
        )}
        {m.status === 'FAILED' && m.error_reason && (
          <div className="text-[11px] text-rose-300 mt-1.5">{m.error_reason}</div>
        )}
        <div className="flex items-center justify-end gap-1 mt-1 text-[10px] text-slate-500">
          {clock(m.created_at)}
          {out && <Ticks status={m.status} />}
        </div>
      </div>
    </div>
  );
};

// --- Bot settings ------------------------------------------------------------

const BotSettingsPanel: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const [settings, setSettings] = useState<BotSettings | null>(null);
  const [enabled, setEnabled] = useState(true);
  const [triggers, setTriggers] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    fetchBotSettings().then(s => {
      setSettings(s);
      setEnabled(s.enabled);
      setTriggers(s.triggers.join(', '));
    }).catch(e => setError(errMsg(e)));
  }, []);

  const save = async () => {
    setSaving(true); setError(null); setSaved(false);
    try {
      const s = await saveBotSettings(enabled, triggers.split(',').map(t => t.trim()).filter(Boolean));
      setSettings(s);
      setSaved(true);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" onClick={onClose}>
      <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto bg-slate-900 border border-slate-700 rounded-lg p-5 shadow-xl select-text"
        onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
            <span className="material-symbols-outlined text-[18px] text-sky-400">smart_toy</span>Onboarding bot
          </h2>
          <button onClick={onClose} className="text-slate-500 hover:text-slate-200 cursor-pointer" aria-label="Close">
            <span className="material-symbols-outlined text-[20px]">close</span>
          </button>
        </div>

        {!settings && !error && <div className="text-xs text-slate-500">Loading…</div>}
        {settings && (
          <div className="flex flex-col gap-4 text-xs">
            <label className="flex items-start gap-3 cursor-pointer" data-edit>
              <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} className="mt-0.5 accent-sky-500" />
              <span>
                <span className="block text-slate-100 font-semibold">Answer automatically</span>
                <span className="text-slate-400">When off, nothing is sent on its own; every conversation waits for a person.</span>
              </span>
            </label>

            <div data-edit>
              <label className="block text-slate-300 font-semibold mb-1" htmlFor="bot-triggers">Buttons that start it</label>
              <input id="bot-triggers" value={triggers} onChange={e => setTriggers(e.target.value)}
                placeholder="Interested"
                className="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-2 text-slate-100 focus:outline-none focus:border-sky-500" />
              <p className="text-slate-500 mt-1">Quick-reply button labels on a campaign, separated by commas. Case and punctuation are ignored, so “Interested?” matches.</p>
            </div>

            <div className="rounded border border-slate-800 bg-slate-950 p-3 text-slate-400 leading-relaxed">
              <div className="text-slate-300 font-semibold mb-1">What it does</div>
              <p className="mb-1.5">
                It answers only people an DISHA campaign reached. Everyone else who writes to this
                shared number is shown here but left for a person.
              </p>
              <ol className="list-decimal pl-4 space-y-0.5">
                <li>Asks them to choose English, Hindi or their campaign's language, and speaks it from then on.</li>
                <li>Asks for their PIN code.</li>
                <li>Checks it is one of our PINs or within {settings.radius_km} km of one.</li>
                <li>Asks how far they have studied: 12th/Diploma, Graduate/Post-Grad or Other. Other is told politely that at least 12th or a Diploma is needed, and the flow ends.</li>
                <li>Asks once whether they can invest 5 lakh rupees to set up a franchise business, with a note on what a franchise background is — Yes / No.</li>
                <li>Lists the documents needed and asks if they have them — Yes / No.</li>
                <li>Sends the upload link; after they submit, thanks them.</li>
              </ol>
              <p className="mt-1.5">
                Someone who stops answering gets one polite reminder an hour later, in their language, with the
                question they left. A question the bot cannot answer is marked <span className="text-rose-300">Needs attention</span> until
                you press Question resolved. Voice notes are transcribed and answered in the language spoken.
              </p>
              <p className="mt-1.5">
                The <span className="text-slate-300">Personal Guidance</span> button instead asks if they can join a
                personal guidance session tomorrow; a yes, or the time they suggest, is emailed to you so the link can be sent.
              </p>
              <div className="text-slate-300 font-semibold mt-3 mb-1">Documents asked for</div>
              <ul className="list-disc pl-4 space-y-0.5">
                {settings.documents.map(d => (
                  <li key={d.key}>
                    {d.label}
                    <span className={d.required ? 'text-rose-400 ml-1' : 'text-slate-500 ml-1'}>
                      · {d.required ? 'required' : 'optional'}
                    </span>
                  </li>
                ))}
              </ul>
            </div>

            {!settings.public_base_url_set && (
              <div className="rounded border border-amber-800 bg-amber-950/60 text-amber-300 p-2.5">
                PUBLIC_BASE_URL is not set, so upload links point at localhost and will not open on a phone.
              </div>
            )}
            <div className="rounded border p-2.5 border-emerald-900 bg-emerald-950/50 text-emerald-300">
              Submitted documents stay on DISHA's own server and open only after signing in here. They are never copied to Google Drive.
            </div>

            {error && <div className="text-rose-400">{error}</div>}
            <div className="flex items-center justify-end gap-2" data-edit>
              {saved && <span className="text-emerald-400 mr-auto">Saved</span>}
              <button onClick={onClose} className="px-3 py-1.5 rounded border border-slate-700 text-slate-300 hover:bg-slate-800 cursor-pointer">Close</button>
              <button onClick={save} disabled={saving}
                className="px-3 py-1.5 rounded bg-sky-600 text-white font-semibold hover:bg-sky-500 disabled:opacity-50 cursor-pointer">
                {saving ? 'Saving…' : 'Save'}
              </button>
            </div>
          </div>
        )}
        {!settings && error && <div className="text-xs text-rose-400">{error}</div>}
      </div>
    </div>
  );
};

// --- Tickets: every conversation left for a person -----------------------------

const TicketsPanel: React.FC<{ initial: 'open' | 'resolved'; onClose: () => void }> = ({ initial, onClose }) => {
  const [view, setView] = useState<'open' | 'resolved' | 'all'>(initial);
  const [rows, setRows] = useState<Ticket[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setRows(null); setError(null);
    fetchTickets(view === 'all' ? undefined : view).then(setRows).catch(e => setError(errMsg(e)));
  }, [view]);
  const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('en-IN', {
    day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit',
  }) : '—');
  const open = (t: Ticket) => { onClose(); window.location.hash = `inbox/${t.phone.replace(/\D/g, '')}`; };
  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-3" onClick={onClose}>
      <div className="w-full max-w-5xl max-h-[85vh] flex flex-col rounded-xl border border-slate-800 bg-slate-900 shadow-2xl"
        onClick={e => e.stopPropagation()}>
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-slate-800">
          <div className="flex items-center gap-2">
            <span className="material-symbols-outlined text-[22px] text-rose-300">confirmation_number</span>
            <h2 className="text-base font-semibold text-slate-100">Tickets</h2>
          </div>
          <div className="flex items-center gap-1 rounded-lg bg-slate-950 p-1">
            {([['open', 'Raised (open)'], ['resolved', 'Solved'], ['all', 'All']] as const).map(([k, label]) => (
              <button key={k} onClick={() => setView(k)}
                className={`px-3 py-1.5 rounded-md text-xs font-semibold cursor-pointer ${view === k ? 'bg-slate-900 text-slate-100 shadow-sm' : 'text-slate-500 hover:text-slate-300'}`}>
                {label}
              </button>
            ))}
          </div>
          <button onClick={onClose} className="h-8 w-8 rounded-full text-slate-400 hover:bg-slate-800 flex items-center justify-center cursor-pointer" title="Close">
            <span className="material-symbols-outlined text-[20px]">close</span>
          </button>
        </div>
        <div className="overflow-auto flex-1">
          {error && <div className="p-4 text-sm text-rose-400">{error}</div>}
          {!rows && !error && <div className="p-6 text-sm text-slate-500">Loading tickets…</div>}
          {rows && rows.length === 0 && <div className="p-8 text-center text-sm text-slate-500">No tickets here.</div>}
          {rows && rows.length > 0 && (
            <table className="w-full text-xs select-text">
              <thead className="bg-slate-950 text-[10.5px] uppercase tracking-wider text-slate-500 sticky top-0">
                <tr>{['Ticket ID', 'Raised by', 'Phone', 'Status', 'Raised', 'Solved', 'Question'].map(h =>
                  <th key={h} className="px-3 py-2 text-left font-semibold whitespace-nowrap">{h}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {rows.map(t => (
                  <tr key={t.ticket_id} onClick={() => open(t)} className="align-top hover:bg-slate-950/60 cursor-pointer" title="Open the chat">
                    <td className="px-3 py-2.5 font-mono font-semibold text-slate-100 whitespace-nowrap">{t.ticket_id}</td>
                    <td className="px-3 py-2.5 text-slate-200">{t.raised_by || '—'}
                      {t.raised_via !== 'bot' && <div className="text-[10.5px] text-slate-500">marked by {t.raised_via.split('@')[0]}</div>}</td>
                    <td className="px-3 py-2.5 font-mono text-slate-300 whitespace-nowrap">{t.phone}</td>
                    <td className="px-3 py-2.5 whitespace-nowrap">
                      <span className={`px-2 py-0.5 rounded-full border text-[10.5px] font-semibold ${t.status === 'Resolved'
                        ? 'bg-emerald-950 text-emerald-300 border-emerald-800/60' : 'bg-rose-950 text-rose-300 border-rose-800/60'}`}>{t.status}</span>
                    </td>
                    <td className="px-3 py-2.5 text-slate-300 whitespace-nowrap">{when(t.raised_at)}</td>
                    <td className="px-3 py-2.5 text-slate-300 whitespace-nowrap">{when(t.resolved_at)}
                      {t.resolved_by_claude
                        ? <div className="mt-0.5 inline-flex items-center gap-1 px-1.5 py-0.5 rounded border border-orange-700/60 bg-orange-950 text-orange-300 text-[10.5px] font-semibold">
                            <span className="material-symbols-outlined text-[12px]">auto_awesome</span>Solved by Claude CLI</div>
                        : t.resolved_by_bot
                        ? <div className="mt-0.5 inline-flex items-center gap-1 px-1.5 py-0.5 rounded border border-sky-800/60 bg-sky-950 text-sky-300 text-[10.5px] font-semibold">
                            <span className="material-symbols-outlined text-[12px]">smart_toy</span>Resolved by bot</div>
                        : t.resolved_by && <div className="text-[10.5px] text-slate-500">by {t.resolved_by.split('@')[0]}</div>}</td>
                    <td className="px-3 py-2.5 text-slate-200 min-w-[240px]">{t.question || '—'}
                      {t.latest_question && <div className="text-[11px] text-slate-400 mt-0.5">Then: {t.latest_question}
                        {t.questions_count > 2 ? ` (+${t.questions_count - 2} more)` : ''}</div>}
                      {t.bot_answer && <div className="mt-1.5 px-2 py-1.5 rounded border border-sky-800/50 bg-sky-950/60 text-[11.5px] text-sky-100 whitespace-pre-wrap">
                        <b className="text-sky-300 font-semibold">Bot's answer:</b> {t.bot_answer}</div>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
};

// --- Summary: the conversation at a glance ------------------------------------

/**
 * Who they are, how far they got, what they asked (with the FAQ's answers),
 * what else they wrote, and what to send next, so nobody has to read the
 * whole chat first. Built on the server from the chat itself.
 */
/**
 * "Teach the bot": tie a question the bot did not recognise to the answer
 * that covers it, so it answers that question (and ones like it) itself next
 * time. The answer comes back in the person's language, ready to send.
 */
let faqCache: FaqAnswer[] | null = null;
const TeachTheBot: React.FC<{ phone: string; question: string; onUseReply?: (text: string) => void }> = ({ phone, question, onUseReply }) => {
  const [open, setOpen] = useState(false);
  const [faqs, setFaqs] = useState<FaqAnswer[]>(faqCache || []);
  const [pick, setPick] = useState('');
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!open || faqCache) return;
    fetchFaqAnswers().then(f => { faqCache = f; setFaqs(f); }).catch(e => setError(errMsg(e)));
  }, [open]);
  const save = async () => {
    if (!pick) return;
    setError(null);
    try { const r = await teachTheBot(pick, question, phone); setDone(r.answer); faqCache = null; }
    catch (e) { setError(errMsg(e)); }
  };
  if (done) return (
    <div className="mt-1.5 text-[12px] text-emerald-300">
      <span className="material-symbols-outlined text-[14px] align-[-2px]">school</span> Taught: the bot answers this itself from now on.
      {onUseReply && <button onClick={() => onUseReply(done)} className="ml-1 text-sky-300 font-semibold hover:underline cursor-pointer">Send them the answer</button>}
    </div>
  );
  if (!open) return (
    <button data-edit onClick={() => setOpen(true)} className="mt-1 inline-flex items-center gap-1 text-[11.5px] text-sky-300 hover:underline cursor-pointer">
      <span className="material-symbols-outlined text-[14px]">school</span>Teach the bot this question
    </button>
  );
  return (
    <div className="mt-1.5 rounded-md border border-slate-700 bg-slate-900 p-2 space-y-1.5">
      <div className="text-[11.5px] text-slate-400">Which of Eko's answers covers it?</div>
      <select value={pick} onChange={e => setPick(e.target.value)}
        className="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-200 outline-none focus:border-sky-500">
        <option value="">Choose an answer…</option>
        {faqs.map(f => <option key={f.id} value={f.id}>{f.question}</option>)}
      </select>
      {pick && <div className="text-[11.5px] text-slate-400 max-h-20 overflow-y-auto">{faqs.find(f => f.id === pick)?.answer}</div>}
      {error && <div className="text-[11.5px] text-rose-300">{error}</div>}
      <div className="flex justify-end gap-2">
        <button onClick={() => setOpen(false)} className="text-[11.5px] text-slate-400 hover:text-slate-200 cursor-pointer">Cancel</button>
        <button onClick={save} disabled={!pick}
          className="px-2.5 py-1 rounded bg-emerald-500 text-white text-[11.5px] font-semibold disabled:opacity-40 cursor-pointer">Teach</button>
      </div>
    </div>
  );
};

const SummaryCard: React.FC<{
  phone: string;
  version: string;
  onUseReply?: (text: string) => void;
  compact?: boolean;
}> = ({ phone, version, onUseReply, compact }) => {
  const [s, setS] = useState<ChatSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  useEffect(() => {
    let live = true;
    setError(null);
    fetchChatSummary(phone).then(r => { if (live) setS(r); }).catch(e => { if (live) setError(errMsg(e)); });
    return () => { live = false; };
  }, [phone, version]);

  if (error) return <div className="text-xs text-rose-400">Summary: {error}</div>;
  if (!s) return <div className="text-xs text-slate-500">Chat ka summary ban raha hai…</div>;
  const p = s.person;
  const place = [p.pincode && `PIN ${p.pincode}`, p.tehsil, p.district, p.state].filter(Boolean).join(', ');
  // The latest steps first in view; the rest one tap away.
  const steps = showAll || compact ? s.timeline : s.timeline.slice(-8);
  const hidden = s.timeline.length - steps.length + s.timeline_earlier;
  const ready = s.questions.filter(q => !q.answered_by_bot && q.answers.length);
  const mark: Record<string, { icon: string; cls: string }> = {
    event: { icon: 'campaign', cls: 'bg-sky-950 text-sky-300' },
    said: { icon: 'person', cls: 'bg-slate-800 text-slate-300' },
    answered: { icon: 'check', cls: 'bg-emerald-950 text-emerald-300' },
    waiting: { icon: 'priority_high', cls: 'bg-rose-950 text-rose-300' },
    team: { icon: 'support_agent', cls: 'bg-violet-950 text-violet-300' },
  };
  const Heading = ({ children }: { children: React.ReactNode }) => (
    <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-500 mb-2">{children}</div>
  );

  return (
    <div className="flex flex-col gap-4 text-[13px] select-text">
      <div className="rounded-lg border border-sky-800/60 bg-sky-950 p-3">
        <div className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider font-semibold text-sky-300">
          <span className="material-symbols-outlined text-[16px]">summarize</span>Short mein
        </div>
        <p className="text-slate-100 mt-1.5 leading-relaxed">{s.in_short}</p>
        {s.interest && <div className="mt-2"><InterestChip interest={s.interest} withReason /></div>}
        {place && <p className="text-[11.5px] text-slate-400 mt-1.5">{place}{p.category ? ` · ${p.category}` : ''}</p>}
      </div>

      <div>
        <Heading>Ab tak ki baatcheet</Heading>
        {hidden > 0 && !compact && (
          <button onClick={() => setShowAll(true)} className="text-[11.5px] text-sky-300 hover:underline mb-2 cursor-pointer">
            {hidden} pehle ke steps dikhaiye
          </button>
        )}
        <ol className="relative border-l border-slate-800 ml-2.5 space-y-2.5">
          {steps.map((t, i) => (
            <li key={i} className="pl-4 relative">
              <span className={`absolute -left-[11px] top-0 h-5 w-5 rounded-full flex items-center justify-center ${(mark[t.kind] || mark.said).cls}`}>
                <span className="material-symbols-outlined text-[13px]">{(mark[t.kind] || mark.said).icon}</span>
              </span>
              {t.when && <div className="text-[10.5px] text-slate-500">{t.when}</div>}
              <div className={t.kind === 'waiting' ? 'text-rose-200 font-medium' : 'text-slate-200'}>{t.text}</div>
            </li>
          ))}
          {steps.length === 0 && <li className="pl-4 text-slate-500">Abhi kuch nahi.</li>}
        </ol>
      </div>

      {s.waiting_questions.length > 0 && (
        <div className="rounded-lg border border-rose-800/60 bg-rose-950 p-3">
          <div className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider font-semibold text-rose-300 mb-1.5">
            <span className="material-symbols-outlined text-[16px]">priority_high</span>
            Aapke reply ka wait
          </div>
          <ul className="space-y-2">
            {s.waiting_questions.map((q, i) => {
              const answer = ready.find(r => r.text === q.text)?.answers[0]?.answer;
              return (
                <li key={i}>
                  <div className="text-slate-100">“{q.text}”</div>
                  {answer ? (
                    <div className="text-[12px] text-slate-300 mt-0.5">
                      Ready jawab: {answer}
                      {onUseReply && <button onClick={() => onUseReply(answer)} className="ml-1 text-sky-300 font-semibold hover:underline cursor-pointer">Use karein</button>}
                    </div>
                  ) : <div className="text-[12px] text-amber-300 mt-0.5">Koi ready jawab nahi: khud reply kijiye, ya agar Eko ka koi jawab fit hota hai to bot ko sikhaiye.</div>}
                  {!answer && onUseReply && <TeachTheBot phone={phone} question={q.text} onUseReply={onUseReply} />}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="rounded-lg border border-emerald-800/60 bg-emerald-950 p-3">
        <div className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider font-semibold text-emerald-300 mb-1.5">
          <span className="material-symbols-outlined text-[16px]">lightbulb</span>Aage kya karein
        </div>
        <p className="text-slate-200 leading-relaxed">{s.next.action}</p>
        {s.next.reply && (
          <div className="mt-2">
            <div className="rounded-md bg-slate-900 border border-slate-800 p-2 text-[12.5px] text-slate-200 whitespace-pre-wrap max-h-40 overflow-y-auto">{s.next.reply}</div>
            <div className="flex items-center justify-between mt-1.5">
              <span className="text-[10.5px] text-slate-500">{s.next.reply_language} mein</span>
              {onUseReply && (
                <button onClick={() => onUseReply(s.next.reply!)}
                  className="inline-flex items-center gap-1 text-[11.5px] font-semibold px-2.5 py-1 rounded bg-emerald-500 text-white hover:opacity-90 cursor-pointer">
                  <span className="material-symbols-outlined text-[15px]">edit_note</span>Yeh reply use karein
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

// --- Claude's drafted answer (11 Dec 2026, SBI audit AGM-F07) ------------------
// Claude never writes to anyone: its answer waits here until a person reads it,
// edits it if needed, and sends it. What they send is what the bot learns.

// Where the question came from (claude_answers.SOURCES), when not the bot's own flow.
const CLAUDE_SOURCE: Record<string, string> = {
  bot_paused: 'Asked while the bot was paused',
  not_campaign: 'Chat not from a campaign · programme unknown',
  website: "Kiosk-website lead's question",
  website_paused: 'Kiosk-website lead · bot paused',
  website_team: 'Kiosk-website lead asked for the team',
  website_upset: 'Kiosk-website lead had a problem',
};

const ClaudeDraftCard: React.FC<{ conv: ConversationDetail; onChanged: () => void }> = ({ conv, onChanged }) => {
  const ask = conv.bot_data?.claude_ask;
  const [text, setText] = useState<string>(ask?.answer || '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { setText(ask?.answer || ''); setError(null); }, [ask?.id, ask?.answer]);
  if (!ask || ask.state !== 'draft') return null;
  const edited = text.trim() !== (ask.answer || '').trim();
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true); setError(null);
    try { await fn(); onChanged(); } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };
  return (
    <div className="border-b border-violet-900/70 bg-gradient-to-r from-violet-950/80 via-slate-950 to-sky-950/50 px-3 py-2.5 text-xs" data-edit>
      <div className="flex items-center gap-2 mb-1.5">
        <span className="h-6 w-6 rounded-full bg-violet-900/80 text-violet-200 flex items-center justify-center">
          <span className="material-symbols-outlined text-[15px]">auto_awesome</span>
        </span>
        <span className="font-semibold text-violet-200">Claude's suggested answer</span>
        <span className="px-1.5 py-0.5 rounded bg-amber-950 text-amber-300 text-[10px] font-semibold">Not sent · needs your OK</span>
        {ask.drafted_at && <span className="text-slate-500 ml-auto">{since(ask.drafted_at)} ago</span>}
      </div>
      {ask.question && <div className="text-slate-400 mb-1.5 break-words">They asked: <span className="text-slate-300">“{ask.question}”</span></div>}
      {ask.source && ask.source !== 'bot' && CLAUDE_SOURCE[ask.source] && (
        <div className="mb-1.5 inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-violet-950/70 text-violet-300 text-[10.5px]">
          <span className="material-symbols-outlined text-[13px]">alt_route</span>{CLAUDE_SOURCE[ask.source]}
        </div>
      )}
      <textarea value={text} onChange={e => setText(e.target.value)} rows={3} maxLength={900}
        className="w-full rounded-lg border border-violet-800/70 bg-slate-950 px-2.5 py-1.5 text-[13px] text-slate-100 outline-none focus:border-violet-500" />
      <div className="flex items-center gap-2 mt-1.5">
        <button onClick={() => act(() => sendClaudeDraft(conv.phone, text))} disabled={busy || !text.trim()}
          className="inline-flex items-center gap-1 h-8 px-3 rounded-lg bg-violet-600 hover:bg-violet-500 text-white font-semibold disabled:opacity-50">
          <span className="material-symbols-outlined text-[16px]">send</span>{edited ? 'Send my edit' : 'Send as it is'}
        </button>
        <button onClick={() => act(() => discardClaudeDraft(conv.phone))} disabled={busy}
          className="inline-flex items-center gap-1 h-8 px-3 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-900 disabled:opacity-50">
          <span className="material-symbols-outlined text-[16px]">delete</span>Discard
        </button>
        <span className="text-[11px] text-slate-500 ml-auto">What you send, the bot learns for next time.</span>
      </div>
      {error && <div className="text-rose-400 mt-1.5">{error}</div>}
    </div>
  );
};

// --- Details: who, the bot, documents ----------------------------------------

const Details: React.FC<{
  conv: ConversationDetail;
  onChanged: () => void;
}> = ({ conv }) => {
  const coverage = conv.bot_data?.coverage;

  const Row = ({ label, value }: { label: string; value: React.ReactNode }) => (
    <div className="flex justify-between gap-3 py-1">
      <span className="text-slate-500">{label}</span>
      <span className="text-slate-200 text-right break-words min-w-0">{value}</span>
    </div>
  );

  return (
    <div className="flex flex-col gap-4 text-xs select-text">
      <section>
        <h3 className="text-[10px] font-mono-code uppercase tracking-wider text-slate-500 mb-1.5">Contact</h3>
        <Row label="Phone" value={<span className="font-mono-code">{conv.phone}</span>} />
        {conv.source && <Row label="Source" value={
          <span className="inline-flex flex-col items-end gap-0.5">
            <SourceChip source={conv.source} large />
            {conv.source.detail && <span className="text-[10.5px] text-slate-500 leading-snug">{conv.source.detail}</span>}
          </span>} />}
        {conv.category && <Row label="Category" value={conv.category} />}
        {(conv.district || conv.state) && <Row label="Area" value={[conv.district, conv.state].filter(Boolean).join(', ')} />}
        <a href={`https://wa.me/${conv.phone.replace(/\D/g, '')}`} target="_blank" rel="noreferrer"
          className="inline-flex items-center gap-1 mt-1 text-sky-400 hover:text-sky-300">
          <span className="material-symbols-outlined text-[14px]">open_in_new</span>Open in WhatsApp
        </a>
      </section>

      <section>
        <h3 className="text-[10px] font-mono-code uppercase tracking-wider text-slate-500 mb-1.5">Onboarding bot</h3>
        {!conv.from_campaign ? (
          <p className="text-slate-500">
            Not from an DISHA campaign, so the bot does not reply. This number is shared with
            other teams; reply here by hand if it is ours to answer.
          </p>
        ) : conv.bot_step ? (
          <>
            <Row label="Step" value={<BotChip step={conv.bot_step} label={conv.bot_step_label} paused={false} />} />
            {/* The lead's bank, as onboarding_bot.partner_of reads it (29 Dec 2026). */}
            <Row label="Bank" value={<BankBadge programme={conv.bot_data?.esaf === true || conv.bot_data?.partner === 'esaf' ? 'esaf' : conv.bot_data?.partner === 'hdfc' ? 'hdfc' : 'sbi'} />} />
            {conv.bot_data?.lang && <Row label="Language" value={LANGUAGE_NAMES[conv.bot_data.lang] || conv.bot_data.lang} />}
            {conv.bot_data?.webinar && (
              <Row label="Personal guidance" value={conv.bot_data.webinar.answer === 'yes'
                ? 'Coming tomorrow'
                : `Available: ${conv.bot_data.webinar.availability || '—'}`} />
            )}
            {coverage?.pincode && <Row label="PIN code" value={<span className="font-mono-code">{coverage.pincode}</span>} />}
            {coverage?.nearest_pincode && coverage.nearest_pincode !== coverage.pincode && (
              <Row label="Nearest of ours" value={`${coverage.nearest_pincode} · ${coverage.distance_km} km`} />
            )}
            {coverage?.place && <Row label="Area" value={coverage.place} />}
            {conv.bot_data?.education && (
              <Row label="Education" value={({ '10': '10th/11th', '12': '12th/Diploma', grad: 'Graduate/Post-Grad', other: 'Below 10th/12th' } as Record<string, string>)[conv.bot_data.education] || conv.bot_data.education} />
            )}
            {conv.bot_data?.franchise !== undefined && (
              <Row label="Franchise background" value={conv.bot_data.franchise ? 'Yes' : 'No'} />
            )}
            {conv.bot_data?.can_invest !== undefined && (
              <Row label="Can invest ₹5L" value={conv.bot_data.can_invest ? 'Yes' : 'No'} />
            )}
            {conv.upload_url && !conv.documents_submitted_at && (
              <Row label="Upload link" value={
                <a href={conv.upload_url} target="_blank" rel="noreferrer" className="text-sky-400 hover:text-sky-300">open</a>
              } />
            )}
          </>
        ) : (
          <p className="text-slate-500">Not started. It starts when they tap a trigger button on a campaign.</p>
        )}
        {conv.from_campaign && (
          <p className="text-slate-500 mt-2">
            Use <b className="text-slate-300">Take over</b> above the chat, or just reply, to answer by hand; the bot
            stays quiet until you <b className="text-slate-300">hand it back</b>.
          </p>
        )}
      </section>

      <section>
        <div className="flex items-center justify-between mb-1.5">
          <h3 className="text-[10px] font-mono-code uppercase tracking-wider text-slate-500">
            Documents {conv.document_files.length > 0 && `(${conv.document_files.length})`}
          </h3>
        </div>
        {conv.documents_submitted_at && (
          <p className="text-emerald-400 mb-1.5">Submitted {since(conv.documents_submitted_at)} ago</p>
        )}
        {conv.document_files.length === 0 ? (
          <p className="text-slate-500">None uploaded.</p>
        ) : (
          <ul className="flex flex-col gap-1.5">
            {conv.document_files.map(d => (
              <li key={d.document_id} className="flex items-center gap-2 rounded border border-slate-800 bg-slate-950 px-2 py-1.5">
                <span className="material-symbols-outlined text-[18px] text-slate-500">
                  {d.content_type === 'application/pdf' ? 'picture_as_pdf' : 'image'}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="text-slate-200 truncate">{d.label}</div>
                  <div className="text-[10px] text-slate-500 truncate">{d.original_name} · {sizeLabel(d.size_bytes)}</div>
                </div>
                {d.drive_url ? (
                  <span title="Its only copy was in Google Drive and was removed there. Ask them to upload it again."
                    className="text-[10px] font-semibold text-amber-400 shrink-0">Removed</span>
                ) : (
                  <>
                    <a href={documentUrl(d.document_id)} target="_blank" rel="noreferrer" title="View"
                      className="text-sky-400 hover:text-sky-300 shrink-0">
                      <span className="material-symbols-outlined text-[18px]">visibility</span>
                    </a>
                    <a href={documentUrl(d.document_id, true)} title="Download"
                      className="text-sky-400 hover:text-sky-300 shrink-0">
                      <span className="material-symbols-outlined text-[18px]">download</span>
                    </a>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
};

// --- The view ----------------------------------------------------------------

const UncertainInboundReview: React.FC<{ phone: string }> = ({ phone }) => {
  const [tasks, setTasks] = useState<UncertainInboundTask[]>([]);
  const [outboundIntents, setOutboundIntents] = useState<UncertainOutboundIntent[]>([]);
  const [reason, setReason] = useState<Record<number, string>>({});
  const [evidenceRefs, setEvidenceRefs] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<number | null>(null);
  const [confirmRelease, setConfirmRelease] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const [nextTasks, nextIntents] = await Promise.all([
        fetchUncertainInboundTasks(phone), fetchUncertainOutboundIntents(phone),
      ]);
      setTasks(nextTasks);
      setOutboundIntents(nextIntents);
      setError(null);
    }
    catch (e) { setError(errMsg(e)); }
  }, [phone]);
  useEffect(() => {
    load();
    const timer = setInterval(load, THREAD_POLL_MS);
    return () => clearInterval(timer);
  }, [load]);
  if (!tasks.length && !outboundIntents.length && !error && !notice) return null;
  const submit = async (task: UncertainInboundTask, action: InboundReviewAction) => {
    setBusy(task.task_id);
    try {
      const refs = (evidenceRefs[task.task_id] || '').split(',').map(x => x.trim()).filter(Boolean);
      await reviewUncertainInboundTask(phone, task.task_id, task.reconciliation_version, reason[task.task_id] || '', refs, action);
      setReason(current => ({ ...current, [task.task_id]: '' }));
      setConfirmRelease(null);
      setNotice(action === 'RELEASE'
        ? 'Bot phir chalu: that message was skipped and the bot will answer the next ones.'
        : null);
      await load();
    } catch (e) { setError(errMsg(e)); }
    finally { setBusy(null); }
  };
  return (
    <section className="border-b border-amber-800 bg-gradient-to-r from-amber-950/70 via-amber-950/40 to-transparent px-3 py-3 text-xs text-amber-100" aria-label="Uncertain inbound message review">
      <div className="flex items-center gap-2 font-semibold text-sm text-amber-300">
        <span aria-hidden className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-amber-500/20 ring-1 ring-amber-500/40">⚠</span>
        Bot paused for this chat: outcome unknown
        <span className="ml-auto rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] text-amber-300">
          {tasks.length + outboundIntents.length} to check
        </span>
      </div>
      <p className="mt-1 text-amber-200">A reply or CRM action may already have happened. Nothing is ever replayed. Keep it quarantined while you check, or release it so the bot skips that message and answers the person's next ones. Uncertain outbound intents have no retry or unblock action.</p>
      {error && <p className="mt-2 text-rose-300">{error}</p>}
      {notice && <p role="status" className="mt-2 flex items-center gap-2 rounded-lg border border-emerald-700/60 bg-emerald-950/50 px-2 py-1.5 text-emerald-200">
        <span aria-hidden>✓</span>{notice}
        <button type="button" onClick={() => setNotice(null)} className="ml-auto text-emerald-300/80 hover:text-emerald-200" aria-label="Dismiss">×</button>
      </p>}
      {outboundIntents.length > 0 && <div className="mt-3 rounded border border-amber-800/70 p-2">
        <div className="font-semibold">Uncertain outbound intents · read-only</div>
        {outboundIntents.map(intent => <div key={intent.intent_id} className="mt-2 rounded bg-slate-900/70 p-2">
          <div className="font-mono">Intent {intent.intent_id} · inbound task {intent.task_id} · {intent.state}</div>
          <div>Created {new Date(intent.created_at).toLocaleString()}
            {intent.sending_at ? ` · dispatch started ${new Date(intent.sending_at).toLocaleString()}` : ''}
            {intent.provider_status ? ` · provider status ${intent.provider_status}` : ''}
            {intent.error_code ? ` · ${intent.error_code}` : ''}</div>
          {intent.provider_account_id && <div>Provider routing ID: <span className="font-mono">{intent.provider_account_id}</span></div>}
          {intent.provider_ack_id && <div>Provider acknowledgement: <span className="font-mono">{intent.provider_ack_id}</span></div>}
          <div>{intent.resolution}</div>
        </div>)}
      </div>}
      {tasks.map(task => (
        <div key={task.task_id} className="mt-3 rounded border border-amber-800/70 p-2">
          <div className="font-mono">Task {task.task_id} · attempt {task.attempt_count} · fence {task.fencing_token}</div>
          <div className="mt-1">Enqueued {new Date(task.enqueued_at).toLocaleString()} · uncertain {task.uncertain_at ? new Date(task.uncertain_at).toLocaleString() : 'time unavailable'} · {task.error_code || 'no error code'}</div>
          <div className="mt-1">Uncorrelated context since processing began: {task.side_effect_context.outbound_messages} outbound messages, {task.side_effect_context.chat_activities} CRM activities, {task.side_effect_context.followups} follow-ups. These counts do not establish causation.</div>
          {task.correlated_effects.map(effect => <div key={effect.effect_id} className="mt-2 rounded bg-slate-900/70 p-2">
            <div className="font-semibold">Correlated {effect.effect_type}: {effect.state}</div>
            <div>{new Date(effect.created_at).toLocaleString()} · attempt {effect.attempt_count} · fence {effect.fencing_token}
              {effect.provider_status ? ` · provider status ${effect.provider_status}` : ''}</div>
            {effect.provider_ack_id && <div>Provider acknowledgement: <span className="font-mono">{effect.provider_ack_id}</span></div>}
            <div className="text-amber-200">{effect.limit}</div>
          </div>)}
          {task.correlated_outbox_intents.map(intent => <div key={intent.intent_id} className="mt-2 rounded bg-slate-900/70 p-2">
            <div className="font-semibold">Outbox intent {intent.intent_id}: {intent.state}
              {intent.terminal ? ' · terminal' : intent.uncertain ? ' · uncertain' : ' · non-terminal'}</div>
            <div>Created {new Date(intent.created_at).toLocaleString()}
              {intent.sending_at ? ` · dispatch started ${new Date(intent.sending_at).toLocaleString()}` : ''}
              {intent.completed_at ? ` · completed ${new Date(intent.completed_at).toLocaleString()}` : ''}
              {intent.provider_status ? ` · provider status ${intent.provider_status}` : ''}</div>
            {intent.provider_account_id && <div>Provider routing ID: <span className="font-mono">{intent.provider_account_id}</span></div>}
            {intent.provider_ack_id && <div>Provider acknowledgement: <span className="font-mono">{intent.provider_ack_id}</span></div>}
            {intent.error_code && <div>Outcome code: {intent.error_code}</div>}
            <div>Attempt {intent.attempt_count} · fence {intent.fencing_token}; provider acknowledgement does not establish delivery.</div>
          </div>)}
          {task.reviews.map(review => <p key={review.version} className="mt-2 border-t border-amber-900 pt-1">Review v{review.version} by {review.operator_email}: {review.reason}</p>)}
          <label className="mt-2 block">Reason (who checked what; at least 10 characters)
            <textarea className="mt-1 w-full rounded bg-slate-900 p-2 text-slate-100" minLength={10} maxLength={500}
              value={reason[task.task_id] || ''} onChange={e => setReason(v => ({ ...v, [task.task_id]: e.target.value }))} />
          </label>
          <label className="mt-2 block">Evidence reference IDs (comma separated; no secrets or raw message text)
            <input className="mt-1 w-full rounded bg-slate-900 p-2 text-slate-100" maxLength={1000}
              value={evidenceRefs[task.task_id] || ''} onChange={e => setEvidenceRefs(v => ({ ...v, [task.task_id]: e.target.value }))} />
          </label>
          {(() => {
            const blocked = busy === task.task_id || (reason[task.task_id] || '').trim().length < 10;
            if (confirmRelease === task.task_id) return (
              <div role="alertdialog" aria-label="Confirm release" className="mt-3 rounded-lg border border-emerald-600/60 bg-gradient-to-br from-emerald-950/80 via-slate-900/80 to-slate-900/60 p-3 shadow-lg shadow-emerald-950/40">
                <div className="flex items-center gap-2 text-sm font-semibold text-emerald-200">
                  <span aria-hidden className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-emerald-500/20 ring-1 ring-emerald-500/40">▶</span>
                  Bot ko phir chalu karein?
                </div>
                <ul className="mt-2 list-disc space-y-0.5 pl-5 text-emerald-100/90">
                  <li>This uncertain message is <b>skipped for good</b>: the bot will not answer it, and nothing is resent on WhatsApp.</li>
                  <li>The bot answers the person's <b>next messages</b> normally; any already waiting are handled in order.</li>
                  <li>If the person still needs an answer to this message, reply by hand.</li>
                </ul>
                <div className="mt-3 flex flex-wrap gap-2">
                  <button type="button" disabled={blocked} onClick={() => submit(task, 'RELEASE')}
                    className="rounded-lg bg-gradient-to-r from-emerald-500 to-teal-500 px-3 py-1.5 font-semibold text-white shadow-md shadow-emerald-900/40 hover:from-emerald-400 hover:to-teal-400 disabled:opacity-50">
                    {busy === task.task_id ? 'Releasing…' : 'Haan, release karo'}
                  </button>
                  <button type="button" onClick={() => setConfirmRelease(null)}
                    className="rounded-lg border border-slate-600 px-3 py-1.5 text-slate-200 hover:bg-slate-800">Cancel</button>
                </div>
              </div>
            );
            return (
              <div className="mt-3 flex flex-wrap items-stretch gap-2">
                <button type="button" disabled={blocked} onClick={() => setConfirmRelease(task.task_id)}
                  title={blocked ? 'Write a reason first (at least 10 characters)' : undefined}
                  className="flex flex-col items-start rounded-lg bg-gradient-to-r from-emerald-500 to-teal-500 px-3 py-1.5 text-left text-white shadow-md shadow-emerald-900/40 transition hover:from-emerald-400 hover:to-teal-400 disabled:opacity-50">
                  <span className="font-semibold">Bot ko phir chalu karo</span>
                  <span className="text-[11px] text-emerald-50/90">Release · bot continues</span>
                </button>
                <button type="button" disabled={blocked} onClick={() => submit(task, 'KEEP_UNCERTAIN')}
                  className="flex flex-col items-start rounded-lg border border-amber-700 bg-amber-950/40 px-3 py-1.5 text-left hover:bg-amber-900/40 disabled:opacity-50">
                  <span className="font-semibold">{busy === task.task_id ? 'Saving…' : 'Keep quarantined'}</span>
                  <span className="text-[11px] text-amber-300/90">Record review · bot stays paused</span>
                </button>
              </div>
            );
          })()}
        </div>
      ))}
    </section>
  );
};

export const InboxView: React.FC<{ readOnly?: boolean; scope?: 'autogmap' | 'not_autogmap' | null; isAdmin?: boolean; canReviewUncertain?: boolean }> = ({ readOnly = false, scope = null, isAdmin = false, canReviewUncertain = false }) => {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [listError, setListError] = useState<string | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [query, setQuery] = useState('');
  // #inbox/attention (the alert's "and N more" link) opens the Needs attention list.
  const [filter, setFilter] = useState<'all' | 'attention' | 'autogmap' | 'unread' | 'bot' | 'docs'>(
    () => window.location.hash.startsWith('#inbox/attention') ? 'attention' : 'all');
  // Where the lead came from: a source key, 'none' (not a lead) or 'all'.
  const [sourceFilter, setSourceFilter] = useState<string>('all');
  const [selected, setSelected] = useState<string | null>(() => {
    // A link such as #inbox/919876543210 opens that conversation.
    const m = window.location.hash.match(/^#inbox\/(\d+)/);
    return m ? `+${m[1]}` : null;
  });
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [threadError, setThreadError] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  // The summary above the chat on smaller screens; open unless closed before.
  const [summaryOpen, setSummaryOpen] = useState(() => {
    try { return localStorage.getItem('inbox-summary-open') !== '0'; } catch { return true; }
  });
  useEffect(() => { try { localStorage.setItem('inbox-summary-open', summaryOpen ? '1' : '0'); } catch { /* private window */ } }, [summaryOpen]);
  // A suggested reply goes into the box to be read and sent, never sent by itself.
  // The ready reply as offered, so what is changed in it before sending is recorded (Agent quality).
  const [suggested, setSuggested] = useState<string | null>(null);
  const putReply = (text: string) => {
    setDraft(text);
    setSuggested(text);
    setTimeout(() => textBox.current?.focus(), 0);
  };
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [ticketsView, setTicketsView] = useState<'open' | 'resolved' | null>(null);
  const [showDetails, setShowDetails] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const textBox = useRef<HTMLTextAreaElement>(null);
  const [attachment, setAttachment] = useState<File | null>(null);
  const [showEmoji, setShowEmoji] = useState(false);
  const [attentionBusy, setAttentionBusy] = useState(false);
  // "Question resolved" first asks how the chat stands, so every chat has an outcome.
  const [resolving, setResolving] = useState(false);
  const dispositionOptions = useDispositionOptions();
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const lastCount = useRef(0);
  const [, setTick] = useState(0);

  const loadList = useCallback(async () => {
    try {
      setConversations(await fetchConversations(query));
      setListError(null);
    } catch (e) {
      setListError(errMsg(e));
    } finally {
      setLoadingList(false);
    }
  }, [query]);

  const loadThread = useCallback(async (phone: string) => {
    try {
      const d = await fetchConversation(phone);
      // A slow answer for a conversation since closed must not replace the open one.
      if (phone !== selectedRef.current) return;
      setDetail(d);
      setThreadError(null);
      // Reading it here is reading it; a member's view-only account cannot
      // record that, and need not.
      if (d.unread > 0 && !readOnly) {
        markConversationRead(phone).then(loadList).catch(() => {});
      }
    } catch (e) {
      setThreadError(errMsg(e));
    }
  }, [readOnly, loadList]);

  // The list, refreshed while the tab is open; the query is debounced.
  useEffect(() => {
    const t = setTimeout(loadList, 250);
    const i = setInterval(loadList, LIST_POLL_MS);
    return () => { clearTimeout(t); clearInterval(i); };
  }, [loadList]);

  // The open thread, refreshed more often.
  useEffect(() => {
    setDetail(null);
    setSendError(null);
    lastCount.current = 0;
    if (!selected) return;
    loadThread(selected);
    const i = setInterval(() => loadThread(selected), THREAD_POLL_MS);
    return () => clearInterval(i);
  }, [selected, loadThread]);

  // Following a link to another conversation while the inbox is open.
  useEffect(() => {
    const onHash = () => {
      const m = window.location.hash.match(/^#inbox\/(\d+)/);
      if (m) setSelected(`+${m[1]}`);
      if (window.location.hash.startsWith('#inbox/attention')) setFilter('attention');
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  // The countdown on the reply window moves without a refetch.
  useEffect(() => {
    const i = setInterval(() => setTick(t => t + 1), 30000);
    return () => clearInterval(i);
  }, []);

  // Keep the newest message in view when one arrives, unless the reader has
  // scrolled up to read something older.
  useEffect(() => {
    const el = scroller.current;
    const count = detail?.messages.length ?? 0;
    if (!el || count === lastCount.current) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 160;
    if (lastCount.current === 0 || nearBottom) el.scrollTop = el.scrollHeight;
    lastCount.current = count;
  }, [detail?.messages.length]);

  const changeAttention = async (needed: boolean, disposition?: string, note?: string, at?: string | null) => {
    if (!selected) return;
    setAttentionBusy(true);
    try {
      await setAttention(selected, needed, disposition, note, at);
      // The alerts shown on every page follow at once.
      window.dispatchEvent(new Event(ATTENTION_CHANGED));
      await loadThread(selected);
      loadList();
    } catch (e) {
      setSendError(errMsg(e));
    } finally {
      setAttentionBusy(false);
    }
  };

  /** Puts an emoji where the cursor is, not always at the end. */
  const insertEmoji = (emoji: string) => {
    const box = textBox.current;
    const at = box ? box.selectionStart ?? draft.length : draft.length;
    const end = box ? box.selectionEnd ?? at : at;
    setDraft(d => d.slice(0, at) + emoji + d.slice(end));
    requestAnimationFrame(() => {
      box?.focus();
      box?.setSelectionRange(at + emoji.length, at + emoji.length);
    });
  };

  const open = (phone: string) => {
    setSelected(phone);
    setShowDetails(false);
    window.history.replaceState(null, '', `#inbox/${phone.replace(/\D/g, '')}`);
  };

  const close = () => {
    setSelected(null);
    window.history.replaceState(null, '', '#inbox');
  };

  const send = async () => {
    const body = draft.trim();
    if ((!body && !attachment) || !selected || sending) return;
    setSending(true);
    setSendError(null);
    try {
      if (attachment) {
        await sendInboxMedia(selected, attachment, body);
        setAttachment(null);
      } else {
        await sendInboxMessage(selected, body, suggested || undefined);
      }
      setShowEmoji(false);
      setDraft('');
      setSuggested(null);
      await loadThread(selected);
      loadList();
    } catch (e) {
      setSendError(errMsg(e));
      // A refused send is still recorded, so the thread shows it marked failed.
      loadThread(selected);
    } finally {
      setSending(false);
    }
  };

  const shown = useMemo(() => conversations.filter(c =>
    (sourceFilter === 'all' || (sourceFilter === 'none' ? !c.source : c.source?.key === sourceFilter)) && (
    filter === 'attention' ? c.needs_attention
    : filter === 'autogmap' ? c.from_campaign
    : filter === 'unread' ? c.unread > 0
      : filter === 'bot' ? !!c.bot_step && BOT_WAITING.includes(c.bot_step) && !c.bot_paused
        : filter === 'docs' ? c.documents > 0
          : true),
  ), [conversations, filter, sourceFilter]);
  // The sources present, most leads first, for the source filter (29 Dec 2026).
  const sourceCounts = useMemo(() => {
    const m = new Map<string, { label: string; n: number }>();
    conversations.forEach(c => {
      if (!c.source) return;
      const e = m.get(c.source.key) || { label: c.source.label, n: 0 };
      e.n += 1; m.set(c.source.key, e);
    });
    return [...m.entries()].sort((a, b) => b[1].n - a[1].n);
  }, [conversations]);

  const unreadTotal = conversations.filter(c => c.unread > 0).length;
  const attentionTotal = conversations.filter(c => c.needs_attention).length;
  const left = detail ? windowLeft(detail.window_expires_at) : null;
  const botActive = !!detail?.bot_step && BOT_WAITING.includes(detail.bot_step) && !detail.bot_paused;

  // Messages grouped under a date line.
  const grouped = useMemo(() => {
    const out: { day: string; items: ThreadMessage[] }[] = [];
    for (const m of detail?.messages ?? []) {
      const day = dayLabel(m.created_at);
      if (!out.length || out[out.length - 1].day !== day) out.push({ day, items: [] });
      out[out.length - 1].items.push(m);
    }
    return out;
  }, [detail?.messages]);

  // "File as…" under a campaign contact's photos and PDFs; a short success toast after.
  const [docToast, setDocToast] = useState<string | null>(null);
  useEffect(() => {
    if (!docToast) return;
    const t = setTimeout(() => setDocToast(null), 3500);
    return () => clearTimeout(t);
  }, [docToast]);
  const docContext = useMemo<DocContext | undefined>(() => {
    if (!detail || !selected || !(detail.campaign_contact ?? detail.bot_data?.campaign)) return undefined;
    return {
      phone: selected,
      rows: detail.document_rows ?? [],
      readOnly,
      onFiled: (label: string) => {
        setDocToast(`Filed as ${label}`);
        loadThread(selected);
        loadList();
      },
    };
  }, [detail, selected, readOnly, loadThread, loadList]);

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden">
      {docToast && (
        <div role="status" aria-live="polite"
          className="fixed bottom-6 right-6 z-50 flex items-center gap-2.5 rounded-xl border border-emerald-800 bg-gradient-to-r from-emerald-950 to-slate-900 px-4 py-3 shadow-2xl">
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-emerald-900 text-emerald-300">
            <span className="material-symbols-outlined text-[20px]">task_alt</span>
          </span>
          <div className="min-w-0">
            <div className="text-sm font-semibold text-emerald-200">{docToast}</div>
            <div className="text-[11px] text-slate-400">Added to their documents</div>
          </div>
          <button type="button" onClick={() => setDocToast(null)} aria-label="Dismiss"
            className="ml-1 text-slate-500 hover:text-slate-300">
            <span className="material-symbols-outlined text-[18px]">close</span>
          </button>
        </div>
      )}
      {/* Conversation list */}
      <aside className={`${selected ? 'hidden md:flex' : 'flex'} w-full md:w-80 lg:w-96 shrink-0 flex-col border-r border-slate-800 bg-slate-900/40 min-h-0`}>
        <div className="p-3 border-b border-slate-800 flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <h1 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
              Inbox
              {unreadTotal > 0 && (
                <span className="text-[10px] font-bold px-1.5 py-0.5 rounded-full bg-emerald-500 text-slate-950">{unreadTotal}</span>
              )}
            </h1>
            <button onClick={() => setShowSettings(true)} title="Onboarding bot settings"
              className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-slate-200 px-2 py-1 rounded hover:bg-slate-800 cursor-pointer">
              <span className="material-symbols-outlined text-[16px]">smart_toy</span>Bot
            </button>
            <button onClick={() => setTicketsView('open')} title="Tickets raised and not yet resolved"
              className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-slate-200 px-2 py-1 rounded hover:bg-slate-800 cursor-pointer">
              <span className="material-symbols-outlined text-[16px]">confirmation_number</span>Raised
            </button>
            <button onClick={() => setTicketsView('resolved')} title="Tickets solved"
              className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-slate-200 px-2 py-1 rounded hover:bg-slate-800 cursor-pointer">
              <span className="material-symbols-outlined text-[16px]">task_alt</span>Solved
            </button>
          </div>
          <div className="relative">
            <span className="material-symbols-outlined text-[16px] text-slate-500 absolute left-2 top-1/2 -translate-y-1/2">search</span>
            <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search name or number"
              className="w-full bg-slate-950 border border-slate-800 rounded pl-8 pr-2 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-sky-600" />
          </div>
          {/* Wrapped onto a second line rather than scrolled: a scroll bar
              under five chips looked out of place. */}
          <div className="flex flex-wrap gap-1">
            {([['all', 'All'], ['attention', `Needs attention${attentionTotal ? ` (${attentionTotal})` : ''}`], ['autogmap', 'From DISHA'], ['unread', 'Unread'], ['bot', 'With bot'], ['docs', 'Documents']] as const)
              // An inbox without DISHA's chats has no campaign, bot or attention filters to offer.
              .filter(([k]) => scope !== 'not_autogmap' || k === 'all' || k === 'unread').map(([k, label]) => (
              <button key={k} onClick={() => setFilter(k)}
                className={`text-[11px] px-2 py-1 rounded-full border whitespace-nowrap cursor-pointer ${
                  filter === k ? 'border-sky-600 bg-sky-950 text-sky-300' : 'border-slate-800 text-slate-400 hover:text-slate-200'}`}>
                {label}
              </button>
            ))}
          </div>
          {sourceCounts.length > 0 && (
            <div className="flex flex-wrap items-center gap-1" aria-label="Lead source">
              <span className="text-[10px] font-mono-code uppercase tracking-wider text-slate-500 mr-0.5">Source</span>
              {sourceCounts.map(([key, { label, n }]) => {
                const on = sourceFilter === key;
                return (
                  <button key={key} onClick={() => setSourceFilter(on ? 'all' : key)} title={on ? 'Show every source' : `Only ${label} leads`}
                    className={`inline-flex items-center gap-0.5 text-[10.5px] px-1.5 py-0.5 rounded-full border whitespace-nowrap cursor-pointer transition ${
                      on ? `${sourceStyle(key).chip} ring-1 ring-current` : 'border-slate-800 text-slate-400 hover:text-slate-200'}`}>
                    <span className="material-symbols-outlined text-[12px]" aria-hidden="true">{sourceStyle(key).icon}</span>
                    {label}<span className="opacity-70">{n}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="flex-1 overflow-y-auto min-h-0">
          {loadingList && <div className="p-4 text-xs text-slate-500">Loading…</div>}
          {listError && <div className="p-4 text-xs text-rose-400">{listError}</div>}
          {!loadingList && !listError && shown.length === 0 && (
            <div className="p-6 text-center text-xs text-slate-500 leading-relaxed">
              <span className="material-symbols-outlined text-[32px] text-slate-700 block mb-2">forum</span>
              {conversations.length === 0
                ? 'No messages yet. When someone writes to the business number or taps a quick-reply button, the conversation appears here.'
                : 'Nothing matches this filter.'}
            </div>
          )}
          <ul>
            {shown.map(c => {
              const active = c.phone === selected;
              return (
                <li key={c.phone}>
                  <button onClick={() => open(c.phone)}
                    className={`w-full text-left flex gap-3 px-3 py-2.5 border-b border-slate-800/70 cursor-pointer ${
                      active ? 'bg-sky-950/50' : 'hover:bg-slate-800/50'}`}>
                    <span className="w-9 h-9 shrink-0 rounded-full bg-slate-800 text-slate-300 text-xs font-bold flex items-center justify-center">
                      {initials(c.name, c.phone)}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center justify-between gap-2">
                        <span className={`text-sm truncate ${c.unread ? 'font-semibold text-slate-100' : 'text-slate-200'}`}>
                          {c.name || c.phone}
                        </span>
                        <span className={`text-[10px] shrink-0 ${c.unread ? 'text-emerald-400' : 'text-slate-500'}`}>{since(c.last_message_at)}</span>
                      </span>
                      <span className="flex items-center justify-between gap-2 mt-0.5">
                        <span className="text-xs text-slate-400 truncate">
                          {c.last_direction === 'OUT' && <span className="text-slate-500">You: </span>}
                          {c.last_message || '—'}
                        </span>
                        {c.unread > 0 && (
                          <span className="text-[10px] font-bold min-w-[18px] h-[18px] px-1 rounded-full bg-emerald-500 text-slate-950 flex items-center justify-center shrink-0">
                            {c.unread}
                          </span>
                        )}
                      </span>
                      {(c.from_campaign || c.source || c.bot_step || c.documents > 0) && (
                        <span className="flex items-center gap-1.5 mt-1 flex-wrap">
                          {c.needs_attention && (
                            <span title={c.attention_reason || 'Needs attention'}
                              className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded border border-rose-700 bg-rose-950/70 text-rose-300 text-[10px] font-semibold whitespace-nowrap">
                              <span className="material-symbols-outlined text-[12px]">priority_high</span>Attention
                            </span>
                          )}
                          {c.source ? <SourceChip source={c.source} /> : c.from_campaign && (
                            <span title="Reached by an DISHA campaign"
                              className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded border border-amber-800 bg-amber-950/60 text-amber-300 text-[10px] font-semibold whitespace-nowrap">
                              <span className="material-symbols-outlined text-[12px]">campaign</span>DISHA
                            </span>
                          )}
                          <BotChip step={c.bot_step} label={c.bot_step_label} paused={c.bot_paused} />
                          {c.disposition?.source === 'team' && <DispositionChip d={c.disposition} opts={dispositionOptions} compact />}
                          {c.documents > 0 && (
                            <span className="inline-flex items-center gap-0.5 text-[10px] text-slate-400">
                              <span className="material-symbols-outlined text-[12px]">attach_file</span>{c.documents}
                            </span>
                          )}
                        </span>
                      )}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      </aside>

      {/* Thread */}
      <section className={`${selected ? 'flex' : 'hidden md:flex'} flex-1 flex-col min-w-0 min-h-0`}>
        {!selected ? (
          <div className="flex-1 flex items-center justify-center text-xs text-slate-500 p-6 text-center">
            <div>
              <span className="material-symbols-outlined text-[40px] text-slate-700 block mb-2">chat</span>
              Pick a conversation to read it and reply.
            </div>
          </div>
        ) : (
          <>
            <header className="flex items-center gap-3 px-3 py-2 border-b border-slate-800 bg-slate-900/60">
              <button onClick={close} className="md:hidden text-slate-400 hover:text-slate-100 cursor-pointer" aria-label="Back to conversations">
                <span className="material-symbols-outlined text-[22px]">arrow_back</span>
              </button>
              <span className="w-9 h-9 shrink-0 rounded-full bg-slate-800 text-slate-300 text-xs font-bold flex items-center justify-center">
                {initials(detail?.name ?? null, selected)}
              </span>
              <div className="min-w-0 flex-1">
                <div className="text-sm font-semibold text-slate-100 truncate">{detail?.name || selected}</div>
                <div className="flex items-center gap-2 text-[11px] text-slate-400">
                  <span className="font-mono-code">{selected}</span>
                  {detail && <BotChip step={detail.bot_step} label={detail.bot_step_label} paused={detail.bot_paused} />}
                </div>
              </div>
              {detail?.from_campaign && !readOnly && (
                detail.needs_attention ? (
                  <button onClick={() => setResolving(true)} disabled={attentionBusy}
                    title="Clears the attention mark; press it once the question has been answered"
                    className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-1 rounded border border-emerald-700 bg-emerald-950 text-emerald-300 hover:bg-emerald-900 cursor-pointer disabled:opacity-50 whitespace-nowrap">
                    <span className="material-symbols-outlined text-[16px]">task_alt</span>Question resolved
                  </button>
                ) : (
                  <button onClick={() => changeAttention(true)} disabled={attentionBusy}
                    title="Mark this conversation as a priority for the team"
                    className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-1 rounded border border-rose-800 text-rose-300 hover:bg-rose-950 cursor-pointer disabled:opacity-50 whitespace-nowrap">
                    <span className="material-symbols-outlined text-[16px]">priority_high</span>Attention needed
                  </button>
                )
              )}
              <button onClick={() => setShowDetails(s => !s)} title="Details and documents"
                className={`xl:hidden inline-flex items-center gap-1 text-[11px] px-2 py-1 rounded border cursor-pointer ${
                  showDetails ? 'border-sky-700 text-sky-300 bg-sky-950' : 'border-slate-700 text-slate-300 hover:bg-slate-800'}`}>
                <span className="material-symbols-outlined text-[16px]">info</span>
                {detail && detail.document_files.length > 0 && <span>{detail.document_files.length}</span>}
              </button>
            </header>

            {detail && (
              <HandoverBar conv={detail} botActive={botActive} readOnly={readOnly}
                onChanged={() => { loadThread(selected); loadList(); window.dispatchEvent(new Event(ATTENTION_CHANGED)); }} />
            )}
            {canReviewUncertain && !readOnly && selected && (
              <UncertainInboundReview phone={selected} />
            )}
            {resolving && (
              <DispositionDialog title="Question resolved" confirm="Resolve"
                hint="How does the chat stand now? The ticket is solved and the outcome recorded."
                current={detail?.disposition?.source === 'team' ? detail.disposition.key : null}
                onCancel={() => setResolving(false)}
                onConfirm={async (key, note, _resume, at) => { await changeAttention(false, key, note, at); setResolving(false); }} />
            )}

            <div className="flex-1 flex min-h-0">
              <div className="flex-1 flex flex-col min-w-0 min-h-0">
                {showDetails && detail && (
                  <div className="xl:hidden border-b border-slate-800 bg-slate-900 p-3 max-h-[55%] overflow-y-auto">
                    <Details conv={detail} onChanged={() => { loadThread(selected); loadList(); }} />
                  </div>
                )}
                {detail && (
                  <div className="panel-dark xl:hidden border-b border-slate-800 bg-slate-900">
                    <button onClick={() => setSummaryOpen(o => !o)}
                      className="w-full flex items-center justify-between px-3 py-2 text-xs font-semibold text-sky-300 cursor-pointer">
                      <span className="flex items-center gap-1.5"><span className="material-symbols-outlined text-[16px]">summarize</span>Chat summary</span>
                      <span className="material-symbols-outlined text-[18px] text-slate-500">{summaryOpen ? 'expand_less' : 'expand_more'}</span>
                    </button>
                    {summaryOpen && (
                      <div className="px-3 pb-3 max-h-[45vh] overflow-y-auto">
                        <SummaryCard phone={selected} version={`${detail.messages.length}-${detail.needs_attention}`}
                          onUseReply={readOnly ? undefined : putReply} compact />
                        <div className="mt-3"><AICallsCard phone={selected} version={`${detail.messages.length}`} /></div>
                        <div className="mt-3"><CallRecordingsCard phone={selected} version={`${detail.messages.length}`} /></div>
                      </div>
                    )}
                  </div>
                )}
                {detail && (
                  <OptOutBar conv={detail} readOnly={readOnly} isAdmin={isAdmin}
                    onChanged={() => { loadThread(selected); loadList(); }} />
                )}
                {detail && !readOnly && (
                  <ClaudeDraftCard conv={detail} onChanged={() => { loadThread(selected); loadList(); }} />
                )}
                {detail?.needs_attention && (
                  <div className="flex items-start gap-2 px-3 py-2 border-b border-rose-900 bg-rose-950/60 text-xs text-rose-200 select-text">
                    <span className="material-symbols-outlined text-[16px] text-rose-400">priority_high</span>
                    <span className="min-w-0">
                      <span className="font-semibold">Needs attention{detail.ticket_id ? ` · Ticket ${detail.ticket_id}` : ''}{detail.attention_at ? ` · ${since(detail.attention_at)} ago` : ''}: </span>
                      <span className="break-words">{detail.attention_reason || 'Marked for the team'}</span>
                    </span>
                  </div>
                )}
                <div ref={scroller} className="flex-1 overflow-y-auto min-h-0 px-3 sm:px-5 py-4 bg-slate-950">
                  {threadError && <div className="text-xs text-rose-400 mb-3">{threadError}</div>}
                  {!detail && !threadError && <div className="text-xs text-slate-500">Loading…</div>}
                  {grouped.map(g => (
                    <div key={g.day} className="flex flex-col gap-2 mb-3">
                      <div className="flex justify-center my-1">
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-800 text-slate-400">{g.day}</span>
                      </div>
                      {g.items.map(m => <Bubble key={m.id} m={m} doc={docContext} />)}
                    </div>
                  ))}
                </div>

                {/* Composer */}
                {!readOnly && detail && (
                  <div className="border-t border-slate-800 bg-slate-900/60 p-2.5" data-edit>
                    {left ? (
                      <>
                        {botActive && (
                          <div className="text-[11px] text-sky-300 mb-1.5 flex items-center gap-1">
                            <span className="material-symbols-outlined text-[14px]">smart_toy</span>
                            The bot is answering this person. Pause it from the details panel to take over.
                          </div>
                        )}
                        {attachment && (
                          <div className="mb-1.5 flex items-center gap-2 rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-200">
                            <span className="material-symbols-outlined text-[18px] text-slate-400">
                              {attachment.type.startsWith('image/') ? 'image' : attachment.type.startsWith('video/') ? 'movie'
                                : attachment.type.startsWith('audio/') ? 'mic' : 'description'}
                            </span>
                            <span className="truncate flex-1">{attachment.name}</span>
                            <span className="text-slate-500 shrink-0">{sizeLabel(attachment.size)}</span>
                            <button onClick={() => setAttachment(null)} aria-label="Remove the file" className="text-slate-500 hover:text-slate-200 cursor-pointer">
                              <span className="material-symbols-outlined text-[16px]">close</span>
                            </button>
                          </div>
                        )}
                        {showEmoji && (
                          <div className="mb-1.5 grid grid-cols-10 gap-0.5 rounded border border-slate-700 bg-slate-950 p-1.5 max-w-sm">
                            {EMOJIS.map(e => (
                              <button key={e} onClick={() => insertEmoji(e)} className="text-lg leading-none p-1 rounded hover:bg-slate-800 cursor-pointer">{e}</button>
                            ))}
                          </div>
                        )}
                        <div className="flex items-end gap-2">
                          <input ref={fileInput} type="file" className="hidden"
                            onChange={e => { const f = e.target.files?.[0]; if (f) setAttachment(f); e.target.value = ''; }} />
                          <button onClick={() => setShowEmoji(s => !s)} aria-label="Emoji" title="Emoji"
                            className={`w-9 h-10 shrink-0 rounded-lg flex items-center justify-center cursor-pointer ${showEmoji ? 'text-amber-300' : 'text-slate-400 hover:text-slate-200'}`}>
                            <span className="material-symbols-outlined text-[22px]">mood</span>
                          </button>
                          <button onClick={() => fileInput.current?.click()} aria-label="Attach a file"
                            title="Photo, video, audio or document"
                            className="w-9 h-10 shrink-0 rounded-lg flex items-center justify-center text-slate-400 hover:text-slate-200 cursor-pointer">
                            <span className="material-symbols-outlined text-[22px]">attach_file</span>
                          </button>
                          <textarea ref={textBox} value={draft} onChange={e => setDraft(e.target.value)}
                            onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } }}
                            rows={Math.min(5, Math.max(1, draft.split('\n').length))}
                            maxLength={4096}
                            placeholder={attachment ? 'Add a caption (optional)' : 'Type a reply'}
                            title="Enter sends; Shift+Enter starts a new line"
                            className="flex-1 resize-none bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-emerald-600 select-text" />
                          <button onClick={send} disabled={(!draft.trim() && !attachment) || sending} aria-label="Send"
                            className="w-10 h-10 shrink-0 rounded-full bg-emerald-600 hover:bg-emerald-500 text-white flex items-center justify-center disabled:opacity-40 cursor-pointer">
                            {sending
                              ? <span className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                              : <span className="material-symbols-outlined text-[20px]">send</span>}
                          </button>
                        </div>
                        <div className="flex justify-between mt-1 text-[10px] text-slate-500">
                          <span className="text-rose-400">{sendError}</span>
                          <span title="Meta allows a typed message only within 24 hours of the person's last message.">Reply window: {left}</span>
                        </div>
                      </>
                    ) : (
                      // Said plainly rather than shown as a dead box: the
                      // reason it cannot be done is the useful part.
                      <div className="text-[11px] text-slate-400 flex items-start gap-2 px-1 py-1">
                        <span className="material-symbols-outlined text-[16px] text-slate-500">schedule</span>
                        <span>
                          {detail.window_expires_at
                            ? 'The 24-hour reply window has closed. Meta allows a typed message only within 24 hours of their last message; an approved template from a campaign is the only way to reach them now.'
                            : 'They have not written to us, so a typed message cannot be sent. Reach them with a campaign template.'}
                        </span>
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Kept dark in the light theme too, on the sidebar's teal (panel-dark in index.css). */}
              {detail && (
                <div className="panel-dark hidden xl:block w-80 shrink-0 border-l border-slate-800 bg-slate-900 p-4 overflow-y-auto">
                  <SummaryCard phone={selected} version={`${detail.messages.length}-${detail.needs_attention}`}
                    onUseReply={readOnly ? undefined : putReply} />
                  <div className="mt-4"><AICallsCard phone={selected} version={`${detail.messages.length}`} /></div>
                  <div className="mt-4"><CallRecordingsCard phone={selected} version={`${detail.messages.length}`} /></div>
                  <div className="my-4 border-t border-slate-800" />
                  <details className="group">
                    <summary className="flex items-center gap-1.5 text-xs font-semibold text-violet-300 cursor-pointer list-none">
                      <span className="material-symbols-outlined text-[16px]">route</span>Lead journey
                      <span className="material-symbols-outlined text-[18px] text-slate-500 ml-auto group-open:rotate-180 transition-transform">expand_more</span>
                    </summary>
                    <div className="mt-3">
                      <JourneyTimeline phone={selected} version={`${detail.messages.length}-${detail.disposition?.key}`} stagesOnly compact />
                    </div>
                  </details>
                  <div className="my-4 border-t border-slate-800" />
                  <Details conv={detail} onChanged={() => { loadThread(selected); loadList(); }} />
                </div>
              )}
            </div>
          </>
        )}
      </section>

      {showSettings && <BotSettingsPanel onClose={() => setShowSettings(false)} />}
      {ticketsView && <TicketsPanel initial={ticketsView} onClose={() => setTicketsView(null)} />}
    </div>
  );
};


// ---------------------------------------------------------------------------
// The do-not-message list (DPDP): no campaign, reminder or follow-up reaches
// a number on it. The person says "stop", the chat is closed as not
// interested, WhatsApp says they stopped marketing messages, or the team puts
// it here (they asked on a call, say).
// ---------------------------------------------------------------------------

const OPT_OUT_ICON: Record<string, string> = {
  said_stop: 'do_not_disturb_on', disposition: 'thumb_down', meta: 'notifications_off', team: 'front_hand',
  blocked: 'block',
};

function OptOutBar({ conv, readOnly, isAdmin = false, onChanged }: { conv: ConversationDetail; readOnly: boolean; isAdmin?: boolean; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  // Which one is being asked for: the do-not-message list, or a block (12 Dec 2026: any chat, nothing goes to it).
  const [asking, setAsking] = useState<false | 'optout' | 'block'>(false);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const out = conv.opted_out;
  const erased = !!(conv.bot_data as any)?.erased;
  const erase = () => {
    const reason = window.prompt('Erase this person\'s documents and chat? This cannot be undone here; Drive files go to '
      + 'Drive\'s trash, and they stay on the do-not-message list.\n\nWhy (e.g. "Asked by email on 3 Nov"):');
    if (reason && reason.trim().length >= 3) run(() => erasePerson(conv.phone, reason.trim()));
  };
  const eraseButton = (
    <button disabled={busy} onClick={erase} title="DPDP right to erasure (admin only)"
      className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-1 rounded border border-rose-900 text-rose-300 hover:bg-rose-950 cursor-pointer disabled:opacity-50 whitespace-nowrap">
      <span className="material-symbols-outlined text-[15px]">delete_forever</span>Erase data
    </button>
  );

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      setAsking(false);
      setReason('');
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const blocked = out?.source === 'blocked';
  const blockButton = (
    <button disabled={busy} onClick={() => setAsking('block')}
      title="Nothing goes to this number from us: no bot reply, no reply from the team, no campaign or follow-up"
      className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-1 rounded border border-rose-800 text-rose-300 hover:bg-rose-950 cursor-pointer disabled:opacity-50 whitespace-nowrap">
      <span className="material-symbols-outlined text-[15px]">block</span>Block
    </button>
  );
  const askBar = (
    <div className="flex flex-wrap items-center gap-2 px-3 py-1.5 border-b border-slate-800 bg-slate-950 text-xs text-slate-400">
      <span className="material-symbols-outlined text-[16px] text-rose-400">block</span>
      <input autoFocus value={reason} onChange={e => setReason(e.target.value)} maxLength={300}
        placeholder={asking === 'block' ? 'Why block? e.g. Abusive, spam, not a lead' : 'Why? e.g. Asked on the call not to be messaged'}
        className="flex-1 min-w-[180px] bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-slate-200 placeholder:text-slate-500" />
      <button disabled={busy} onClick={() => run(() => asking === 'block'
          ? blockNumber(conv.phone, reason.trim() || undefined)
          : putOnOptOut(conv.phone, reason.trim() || undefined))}
        className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-1 rounded border border-rose-800 bg-rose-950 text-rose-200 hover:bg-rose-900 cursor-pointer disabled:opacity-50">
        {asking === 'block' ? 'Block this number' : 'Put on the list'}
      </button>
      <button disabled={busy} onClick={() => { setAsking(false); setReason(''); }}
        className="text-[11px] px-2 py-1 rounded text-slate-400 hover:text-slate-200 cursor-pointer">Cancel</button>
      {error && <span className="w-full text-rose-400">{error}</span>}
    </div>
  );
  if (asking && !readOnly) return askBar;

  if (out) {
    return (
      <div className="flex flex-wrap items-center gap-2 px-3 py-2 border-b border-rose-900/70 bg-gradient-to-r from-rose-950/70 to-slate-950 text-xs text-rose-200">
        <span className="h-7 w-7 shrink-0 rounded-full bg-rose-900/60 flex items-center justify-center">
          <span className="material-symbols-outlined text-[16px] text-rose-300">{OPT_OUT_ICON[out.source] || 'block'}</span>
        </span>
        <span className="min-w-0 flex-1">
          <span className="font-semibold">{blocked ? 'Blocked' : 'Do not message'}</span>
          <span className="text-rose-300/80"> · {out.label}{out.reason && out.reason !== out.label ? `: ${out.reason}` : ''}</span>
          <span className="block text-[11px] text-rose-300/60">
            {blocked
              ? 'Nothing goes to this number from us: no bot reply, no reply from the team, no campaign or follow-up. What they write still shows here. '
              : 'No campaign, reminder or follow-up reaches this number. '}{out.by === 'bot' ? 'Recorded by the bot' : `By ${out.by}`}
            {out.at ? ` · ${new Date(out.at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}` : ''}
          </span>
        </span>
        {erased && (
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-1 rounded border border-slate-700 text-slate-300 whitespace-nowrap">
            <span className="material-symbols-outlined text-[15px]">delete_sweep</span>Data erased
          </span>
        )}
        {isAdmin && !readOnly && !erased && eraseButton}
        {!readOnly && !blocked && blockButton}
        {!readOnly && (
          <button disabled={busy} onClick={() => {
            if (window.confirm(blocked
              ? 'Unblock this number? The bot and the team can message it again.'
              : 'Take this number off the do-not-message list? Only do this if they asked to hear from us again.')) {
              run(() => takeOffOptOut(conv.phone));
            }
          }}
            className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-1 rounded border border-rose-800 text-rose-200 hover:bg-rose-900/50 cursor-pointer disabled:opacity-50 whitespace-nowrap">
            <span className="material-symbols-outlined text-[15px]">undo</span>{blocked ? 'Unblock' : 'They want to hear from us'}
          </button>
        )}
        {error && <span className="w-full text-rose-400">{error}</span>}
      </div>
    );
  }

  // Block shows on every chat; Do not message on chats from our campaigns.
  if (readOnly) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 px-3 py-1.5 border-b border-slate-800 bg-slate-950 text-xs text-slate-400">
      <span className="ml-auto" />
      {isAdmin && conv.from_campaign && eraseButton}
      {conv.from_campaign && (
        <button onClick={() => setAsking('optout')}
          title="They asked not to be contacted: no campaign, reminder or follow-up will reach them"
          className="inline-flex items-center gap-1 text-[11px] px-2 py-1 rounded border border-slate-700 text-slate-300 hover:border-rose-800 hover:text-rose-300 cursor-pointer">
          <span className="material-symbols-outlined text-[15px]">do_not_disturb_on</span>Do not message
        </button>
      )}
      {blockButton}
      {error && <span className="w-full text-rose-400">{error}</span>}
    </div>
  );
}
