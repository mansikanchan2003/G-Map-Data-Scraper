import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ATTENTION_CHANGED, fetchAttentionAlerts, setAttention, type AttentionAlert } from '../api/inbox';

/**
 * The tickets icon in the top bar (3 Dec 2026): its badge counts the open tickets; hovering says
 * "Tickets"; a click lists every active ticket, each opened in its chat or closed from here.
 * Closing is what "Question resolved" does in the chat: the ticket is solved, the chat stays.
 */

const POLL_MS = 20_000;

const ago = (iso: string | null) => {
  if (!iso) return '';
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  return hours < 24 ? `${hours} h ago` : `${Math.round(hours / 24)} d ago`;
};

/** Closes a ticket from anywhere in the app, after asking. */
export const closeTicket = async (a: AttentionAlert): Promise<boolean> => {
  if (!confirm(`Close ticket${a.ticket_id ? ` ${a.ticket_id}` : ''} for ${a.name || a.phone}?\n\nThe chat stays as it is; it just stops asking for attention.`)) return false;
  try {
    await setAttention(a.phone, false);
    window.dispatchEvent(new Event(ATTENTION_CHANGED));
    return true;
  } catch (e: any) {
    alert(e.message || 'Could not close the ticket');
    return false;
  }
};

export const TicketsButton: React.FC = () => {
  const [tickets, setTickets] = useState<AttentionAlert[]>([]);
  const [open, setOpen] = useState(false);
  const [closing, setClosing] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  const load = useCallback(() => { fetchAttentionAlerts().then(setTickets).catch(() => { /* keep what is shown */ }); }, []);
  useEffect(() => {
    load();
    const poll = setInterval(load, POLL_MS);
    window.addEventListener(ATTENTION_CHANGED, load);
    return () => { clearInterval(poll); window.removeEventListener(ATTENTION_CHANGED, load); };
  }, [load]);
  // A click anywhere else, or Escape, closes the list.
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc); };
  }, [open]);

  const close = async (a: AttentionAlert) => {
    setClosing(a.phone);
    if (await closeTicket(a)) setTickets(t => t.filter(x => x.phone !== a.phone));
    setClosing(null);
  };
  const n = tickets.length;

  return (
    <div ref={box} className="relative">
      <button onClick={() => setOpen(o => !o)} aria-label="Tickets" aria-expanded={open}
        className={`group relative w-8 h-8 flex items-center justify-center rounded transition-colors cursor-pointer ${open
          ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:text-slate-100 hover:bg-slate-800'}`}>
        <span className="material-symbols-outlined text-[19px]">confirmation_number</span>
        {n > 0 && (
          <span className="absolute -top-1 -right-1 min-w-[17px] h-[17px] px-1 rounded-full bg-rose-600 text-white text-[10px] font-bold leading-[17px] text-center ring-2 ring-slate-950">
            {n > 99 ? '99+' : n}
          </span>
        )}
        {/* "Tickets" on hover */}
        {!open && (
          <span className="pointer-events-none absolute top-full mt-2 left-1/2 -translate-x-1/2 whitespace-nowrap rounded-md bg-slate-800 border border-slate-700 px-2 py-1 text-[11px] font-semibold text-slate-100 shadow-lg opacity-0 group-hover:opacity-100 transition-opacity z-50">
            Tickets{n ? ` · ${n} open` : ''}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute right-0 top-full mt-2 z-50 w-[min(380px,calc(100vw-1.5rem))] rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden">
          <div className="px-4 py-3 bg-gradient-to-r from-rose-600 to-rose-500 text-white flex items-center gap-2">
            <span className="material-symbols-outlined text-[20px]">confirmation_number</span>
            <div className="flex-1">
              <div className="text-sm font-semibold leading-tight">Active tickets</div>
              <div className="text-[11px] text-white/80">{n ? `${n} waiting for the team` : 'Nothing waiting'}</div>
            </div>
            <a href="#inbox/attention" onClick={() => setOpen(false)}
              className="text-[11.5px] font-semibold bg-white/15 hover:bg-white/25 rounded-lg px-2.5 py-1">All in Inbox</a>
          </div>
          <div className="max-h-[60vh] overflow-y-auto divide-y divide-slate-800">
            {!n && (
              <div className="px-4 py-8 text-center">
                <span className="material-symbols-outlined text-[34px] text-emerald-400">task_alt</span>
                <div className="text-sm text-slate-300 mt-1">No open tickets</div>
                <div className="text-[11.5px] text-slate-500">Every question has been answered.</div>
              </div>
            )}
            {tickets.map(a => (
              <div key={a.phone} className="px-4 py-3 hover:bg-slate-800/40">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold text-slate-100 truncate flex-1">{a.name || a.phone}</span>
                  <span className="text-[10.5px] text-slate-500 whitespace-nowrap">{ago(a.at)}</span>
                </div>
                {a.ticket_id && (
                  <div className="mt-1 inline-flex items-center gap-1 text-[10.5px] font-semibold px-1.5 py-0.5 rounded bg-rose-950 text-rose-300 border border-rose-800/60">
                    <span className="material-symbols-outlined text-[13px]">confirmation_number</span>{a.ticket_id}
                  </div>
                )}
                <div className="text-[12px] text-slate-300 mt-1 line-clamp-2 break-words">{a.reason || 'Needs a reply'}</div>
                <div className="mt-2 flex gap-2">
                  <a href={`#inbox/${a.phone.replace(/\D/g, '')}`} onClick={() => setOpen(false)}
                    className="h-7 px-2.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-[11.5px] font-semibold inline-flex items-center gap-1">
                    <span className="material-symbols-outlined text-[15px]">chat</span>Open chat
                  </a>
                  <button onClick={() => close(a)} disabled={closing === a.phone}
                    className="h-7 px-2.5 rounded-lg border border-slate-700 text-slate-300 hover:border-emerald-500 hover:text-emerald-300 text-[11.5px] font-semibold inline-flex items-center gap-1 disabled:opacity-50 cursor-pointer">
                    <span className="material-symbols-outlined text-[15px]">check_circle</span>{closing === a.phone ? 'Closing…' : 'Close'}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
