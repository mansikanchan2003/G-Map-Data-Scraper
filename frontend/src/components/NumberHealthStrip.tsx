import React, { useEffect, useState } from 'react';
import { fetchNumberHealth, refreshNumberHealth, type NumberHealth } from '../api';
import { formatDateTime } from '../utils/datetime';

const Icon: React.FC<{ name: string; className?: string }> = ({ name, className = '' }) => (
  <span className={`material-symbols-outlined ${className}`} aria-hidden="true">{name}</span>
);

// Per level: the card's wash, its accent and what the sender is doing.
const LOOK: Record<NumberHealth['level'], { wash: string; ring: string; accent: string; icon: string; verdict: string }> = {
  ok:      { wash: 'from-emerald-500/15 via-slate-900 to-slate-900', ring: 'border-emerald-500/30', accent: 'text-emerald-300', icon: 'verified_user', verdict: 'Campaigns send normally' },
  slow:    { wash: 'from-amber-500/20 via-slate-900 to-slate-900',   ring: 'border-amber-500/40',   accent: 'text-amber-300',   icon: 'speed',         verdict: 'Campaigns send slowly' },
  stop:    { wash: 'from-rose-600/25 via-slate-900 to-slate-900',    ring: 'border-rose-500/50',    accent: 'text-rose-300',    icon: 'gpp_bad',       verdict: 'Campaigns are paused' },
  unknown: { wash: 'from-slate-600/20 via-slate-900 to-slate-900',   ring: 'border-slate-600/50',   accent: 'text-slate-300',   icon: 'help',          verdict: 'Rating not read; sending as before' },
  off:     { wash: 'from-slate-600/20 via-slate-900 to-slate-900',   ring: 'border-slate-600/50',   accent: 'text-slate-300',   icon: 'shield',        verdict: 'Guard turned off' },
};
const QUALITY_DOT: Record<string, string> = { GREEN: 'bg-emerald-400', YELLOW: 'bg-amber-400', RED: 'bg-rose-500' };
const TIER: Record<string, string> = { TIER_50: '50', TIER_250: '250', TIER_1K: '1,000', TIER_2K: '2,000', TIER_10K: '10,000', TIER_100K: '1,00,000', TIER_UNLIMITED: 'Unlimited' };

/**
 * The number guard, where campaigns are made and watched: Meta's quality
 * rating of the shared WhatsApp number, how much of its daily limit the last
 * 24 hours used (DISHA and the other apps on it), and whether campaigns send,
 * send slowly or wait. Hidden if the API refuses.
 */
export const NumberHealthStrip: React.FC = () => {
  const [h, setH] = useState<NumberHealth | null>(null);
  const [hidden, setHidden] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => {
    const load = () => fetchNumberHealth().then(setH).catch(() => setHidden(true));
    load();
    const t = setInterval(load, 5 * 60 * 1000);
    return () => clearInterval(t);
  }, []);

  if (hidden) return null;
  if (!h) return <div className="h-24 rounded-2xl bg-slate-900 border border-slate-800 animate-pulse" />;

  const look = LOOK[h.level] || LOOK.unknown;
  const limit = h.daily_limit;
  const used = h.used_24h.total;
  const pct = limit ? Math.min(100, (used / limit) * 100) : 0;
  const oursPct = limit ? Math.min(100, (h.used_24h.ours / limit) * 100) : 0;
  const stopPct = limit && h.stop_at ? (h.stop_at / limit) * 100 : null;
  const barTone = pct >= (stopPct ?? 90) ? 'from-rose-500 to-rose-400' : pct >= 70 ? 'from-amber-500 to-amber-300' : 'from-sky-500 to-emerald-400';

  const refresh = async () => {
    setBusy(true); setNote(null);
    try { setH(await refreshNumberHealth()); }
    catch (e: any) { setNote(e?.message?.includes('403') || e?.message?.includes('Viewing') ? 'Viewing only.' : 'Could not read Meta just now.'); }
    finally { setBusy(false); }
  };

  return (
    <section className={`relative overflow-hidden rounded-2xl border ${look.ring} bg-gradient-to-br ${look.wash} p-4 sm:p-5`}
             aria-label="WhatsApp number health">
      <div className="flex flex-col lg:flex-row lg:items-center gap-4">
        {/* Verdict */}
        <div className="flex items-center gap-3 min-w-0 lg:w-80 shrink-0">
          <div className={`w-11 h-11 rounded-xl bg-slate-950/60 border ${look.ring} flex items-center justify-center shrink-0`}>
            <Icon name={look.icon} className={`text-2xl ${look.accent}`} />
          </div>
          <div className="min-w-0">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">Number health</div>
            <div className={`font-semibold ${look.accent}`}>{look.verdict}</div>
            <div className="flex items-center gap-1.5 text-xs text-slate-300 mt-0.5">
              <span className={`w-2 h-2 rounded-full ${QUALITY_DOT[h.quality || ''] || 'bg-slate-500'}`} />
              Quality <b className="font-semibold">{h.quality_label}</b>
              {h.number_status && h.number_status !== 'CONNECTED' && (
                <span className="ml-1 px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-200 text-[10px] uppercase">{h.number_status.toLowerCase()}</span>
              )}
            </div>
          </div>
        </div>

        {/* Daily limit gauge */}
        <div className="flex-1 min-w-0">
          <div className="flex items-baseline justify-between text-xs text-slate-400 mb-1.5">
            <span>People messaged first, last 24 hours</span>
            <span className="text-slate-200 font-semibold tabular-nums">
              {used.toLocaleString('en-IN')}{limit ? <span className="text-slate-500 font-normal"> / {limit.toLocaleString('en-IN')}</span> : null}
            </span>
          </div>
          <div className="relative h-3 rounded-full bg-slate-800/80 overflow-hidden shadow-inner">
            {limit ? (
              <>
                <div className={`absolute inset-y-0 left-0 bg-gradient-to-r ${barTone} transition-all`} style={{ width: `${pct}%` }} />
                <div className="absolute inset-y-0 left-0 bg-white/15" style={{ width: `${oursPct}%` }} title="DISHA's share" />
                {stopPct !== null && (
                  <div className="absolute inset-y-0 w-0.5 bg-rose-300/80" style={{ left: `${stopPct}%` }} title="Campaigns pause here" />
                )}
              </>
            ) : <div className="absolute inset-0 bg-slate-700/40" />}
          </div>
          <div className="flex flex-wrap gap-x-4 gap-y-1 mt-1.5 text-[11px] text-slate-400">
            <span>DISHA <b className="text-slate-200 tabular-nums">{h.used_24h.ours.toLocaleString('en-IN')}</b></span>
            <span>Other apps <b className="text-slate-200 tabular-nums">{h.used_24h.others.toLocaleString('en-IN')}</b></span>
            <span>Daily limit <b className="text-slate-200">{h.tier ? (TIER[h.tier] || h.tier) : 'not known'}</b></span>
            {h.stop_at ? <span>Pauses at <b className="text-rose-200 tabular-nums">{h.stop_at.toLocaleString('en-IN')}</b></span> : null}
          </div>
        </div>

        {/* Read time + refresh */}
        <div className="flex lg:flex-col items-center lg:items-end gap-2 shrink-0 text-[11px] text-slate-500">
          <span>Read {h.checked_at ? formatDateTime(h.checked_at) : 'never'}</span>
          <button onClick={refresh} disabled={busy}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs disabled:opacity-50">
            <Icon name="refresh" className={`text-sm ${busy ? 'animate-spin' : ''}`} /> Check now
          </button>
          {note && <span className="text-amber-300">{note}</span>}
        </div>
      </div>

      {h.level !== 'ok' && (
        <p className="mt-3 text-xs text-slate-300 leading-relaxed border-t border-white/5 pt-2.5">{h.reason}</p>
      )}
      {h.last_event && (
        <p className="mt-1.5 text-[11px] text-slate-500">
          Meta's last change: {h.last_event.event.toLowerCase()}{h.last_event.current_limit ? ` (limit ${TIER[h.last_event.current_limit] || h.last_event.current_limit})` : ''}, {formatDateTime(h.last_event.at)}
        </p>
      )}
    </section>
  );
};
