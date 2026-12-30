import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  fetchNudgePreview, fetchNudgeSummary, submitNudgeTemplates,
  type NudgeCell, type NudgeSummary, type PreviewItem,
} from '../api/websiteNudges';
import { formatDateTime } from '../utils/datetime';
import { LauncherButton, LauncherPopup } from './LauncherButton';

/**
 * Website-lead nudges (30 Dec 2026): DISHA's automatic WhatsApp reminders to people who
 * started an application on the Kiosk website and stopped (services/website_nudges.py).
 * Per source and bank: due now, sent, moved on the form after a nudge, stopped, and held
 * (template not approved, consent not recorded, bank or source without a template set);
 * the "No movement after 3 nudges" list; and a dry run of the next pass.
 */

const Icon: React.FC<{ name: string; className?: string; style?: React.CSSProperties }> = ({ name, className = '', style }) =>
  <span className={`material-symbols-outlined ${className}`} style={style} aria-hidden="true">{name}</span>;

const GRADIENT = 'linear-gradient(135deg, #0f766e 0%, #0e7490 45%, #4338ca 100%)';
const SOURCE_COLOR: Record<string, string> = {
  googleads: '#38bdf8', instagram: '#f472b6', facebook: '#60a5fa', direct: '#34d399', chatgpt: '#a78bfa',
};
const STEP_LABEL: Record<string, string> = { incomplete: 'Not finished', pending_step: 'One step left', received: 'Received' };
const OUTCOME: Record<PreviewItem['outcome'], { label: string; cls: string; icon: string }> = {
  send: { label: 'Would send', cls: 'bg-emerald-950 text-emerald-300 border-emerald-800/60', icon: 'send' },
  held: { label: 'Held', cls: 'bg-amber-950 text-amber-300 border-amber-800/60', icon: 'pause_circle' },
  deferred: { label: 'Later', cls: 'bg-sky-950 text-sky-300 border-sky-800/60', icon: 'schedule' },
  skipped: { label: 'Skipped', cls: 'bg-slate-800 text-slate-300 border-slate-700', icon: 'block' },
};
const HELD = (c: NudgeCell) => c.held_not_approved + c.held_no_consent + c.held_no_bank + c.held_no_source;

/** A ring gauge: share of a whole. */
const Ring: React.FC<{ value: number; max: number; color: string; label: string }> = ({ value, max, color, label }) => {
  const r = 22, c = 2 * Math.PI * r, share = max ? Math.min(1, value / max) : 0;
  return (
    <div className="flex items-center gap-2">
      <svg width="56" height="56" viewBox="0 0 56 56" className="shrink-0">
        <circle cx="28" cy="28" r={r} fill="none" stroke="currentColor" strokeWidth="6" className="text-slate-800" />
        <circle cx="28" cy="28" r={r} fill="none" stroke={color} strokeWidth="6" strokeLinecap="round"
          strokeDasharray={`${share * c} ${c}`} transform="rotate(-90 28 28)" />
        <text x="28" y="32" textAnchor="middle" className="fill-slate-100 text-[12px] font-bold tabular-nums">{value}</text>
      </svg>
      <div className="text-[11.5px] text-slate-400 leading-tight">{label}<div className="text-slate-500">of {max}</div></div>
    </div>
  );
};

const Tile: React.FC<{ label: string; value: number; icon: string; hint: string }> = ({ label, value, icon, hint }) => (
  <div className="rounded-lg bg-white/10 ring-1 ring-white/10 px-3 py-2" title={hint}>
    <div className="text-[10.5px] uppercase tracking-wider text-white/70 flex items-center gap-1"><Icon name={icon} className="text-[13px]" />{label}</div>
    <div className="text-lg font-bold tabular-nums" style={{ color: '#f9ab10' }}>{value}</div>
  </div>
);

const Panel: React.FC<{ summary: NudgeSummary; canAct: boolean; onReload: () => void }> = ({ summary, canAct, onReload }) => {
  const [preview, setPreview] = useState<PreviewItem[] | null>(null);
  const [showPreview, setShowPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const t = summary.totals;
  const held = HELD(t);
  const reasons = [
    { key: 'held_not_approved', label: 'Template not approved yet', color: '#f9ab10', n: t.held_not_approved },
    { key: 'held_no_consent', label: 'Consent not recorded', color: '#fb7185', n: t.held_no_consent },
    { key: 'held_no_bank', label: 'Bank has no template set', color: '#a78bfa', n: t.held_no_bank },
    { key: 'held_no_source', label: 'Source has no template set', color: '#94a3b8', n: t.held_no_source },
  ];
  const maxCell = useMemo(() => Math.max(1, ...Object.values(summary.grid).flatMap(b => Object.values(b).map(c => c.due + c.sent + HELD(c)))), [summary]);

  const openPreview = () => {
    setShowPreview(!showPreview);
    if (!preview) fetchNudgePreview().then(p => setPreview(p.items)).catch(e => setNote(String(e.message || e)));
  };
  const submit = () => {
    if (!window.confirm('Send the website-nudge templates that are not submitted yet to Meta for review?')) return;
    setBusy(true); setNote(null);
    submitNudgeTemplates()
      .then(r => { const failed = r.results.filter(x => x.status === 'FAILED').length; setNote(`${r.results.length} checked · ${failed} failed`); onReload(); })
      .catch(e => setNote(String(e.message || e)))
      .finally(() => setBusy(false));
  };

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 shadow-sm overflow-hidden">
      <div className="relative overflow-hidden text-white px-5 py-4 pr-14" style={{ background: GRADIENT }}>
        <div className="pointer-events-none absolute -right-10 -top-12 h-40 w-40 rounded-full bg-white/10 blur-2xl" />
        <div className="relative flex flex-wrap items-center gap-3">
          <span className="h-10 w-10 rounded-xl bg-white/15 ring-1 ring-white/20 flex items-center justify-center shrink-0">
            <Icon name="notifications_active" className="text-[22px]" style={{ color: '#f9ab10' }} />
          </span>
          <div className="flex-1 min-w-[220px]">
            <div className="flex items-center gap-2 flex-wrap">
              <h2 className="text-[15px] font-bold tracking-tight">Website-lead nudges</h2>
              <span className="text-[10.5px] uppercase tracking-wider font-semibold px-1.5 py-0.5 rounded bg-white/15">Rules · no AI</span>
              <span className={`text-[10.5px] uppercase tracking-wider font-semibold px-1.5 py-0.5 rounded ${summary.enabled ? 'bg-emerald-500/80' : 'bg-rose-500/80'}`}>
                {summary.enabled ? 'Sending' : 'Preview only'}</span>
            </div>
            <p className="text-[12.5px] text-white/80 mt-0.5">
              Reminders to people who started on the Kiosk website and stopped: Day 0, 2 and 5, at most 3, never {summary.quiet_hours}.
              Any movement on the form or a STOP ends them.</p>
          </div>
          {summary.last_pass && (
            <span className="text-[11px] text-white/70 flex items-center gap-1"><Icon name="schedule" className="text-[14px]" />Last pass {formatDateTime(summary.last_pass.at)}</span>
          )}
        </div>
        <div className="relative mt-3 grid gap-2 grid-cols-2 sm:grid-cols-5">
          <Tile label="Due now" value={t.due} icon="send" hint="Would go on the next pass" />
          <Tile label="Sent" value={t.sent} icon="mark_chat_read" hint="Nudges sent so far" />
          <Tile label="Moved after" value={t.moved} icon="trending_up" hint="Applications that moved on the form after a nudge" />
          <Tile label="Stopped" value={t.stopped} icon="do_not_disturb_on" hint="Asked us to stop (STOP or the button)" />
          <Tile label="Held" value={held} icon="pause_circle" hint="Not sent: see the reasons below" />
        </div>
      </div>

      <div className="p-4 space-y-3">
        {!summary.configured && (
          <div className="rounded-xl border border-amber-800/60 bg-amber-950 px-3 py-2 text-[12.5px] text-amber-300 flex items-center gap-2">
            <Icon name="link_off" className="text-[17px]" />The Kiosk form's leads API is not set up on this server, so there is nothing to nudge.</div>
        )}
        {summary.error && <div className="text-[12px] text-rose-300 flex items-center gap-1"><Icon name="error" className="text-[15px]" />{summary.error}</div>}
        {!summary.consent_field && (
          <div className="rounded-xl border border-rose-800/60 bg-rose-950 px-3 py-2 text-[12.5px] text-rose-300 flex items-start gap-2">
            <Icon name="gpp_maybe" className="text-[17px] mt-px" />
            <span>The Kiosk form does not record WhatsApp consent yet, so every lead is held as <b>Consent not recorded</b>.
              Once the form stores it, set <code className="font-mono">WEBSITE_NUDGES_CONSENT_FIELD</code> to that field.</span>
          </div>
        )}

        <div className="grid gap-3 lg:grid-cols-[1fr_260px]">
          {/* Source x bank heat grid */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3 overflow-x-auto">
            <div className="text-[11.5px] font-semibold text-slate-400 mb-2 flex items-center gap-1"><Icon name="grid_view" className="text-[15px]" />By source and bank</div>
            <table className="w-full text-[11.5px]">
              <thead>
                <tr className="text-slate-500">
                  <th className="text-left font-medium pb-1.5">Source</th>
                  {summary.banks.map(b => <th key={b.key} className="font-medium pb-1.5 text-left pl-2">{b.label}</th>)}
                </tr>
              </thead>
              <tbody>
                {summary.sources.map(s => (
                  <tr key={s.key} className="border-t border-slate-800/70">
                    <td className="py-2 pr-2 whitespace-nowrap">
                      <span className="inline-flex items-center gap-1.5 text-slate-200 font-semibold">
                        <span className="h-2.5 w-2.5 rounded-full" style={{ background: SOURCE_COLOR[s.key] }} />{s.label}</span>
                    </td>
                    {summary.banks.map(b => {
                      const c = summary.grid[s.key]?.[b.key];
                      const total = c ? c.due + c.sent + HELD(c) : 0;
                      return (
                        <td key={b.key} className="py-2 pl-2 align-top min-w-[150px]">
                          {!c || !total ? <span className="text-slate-600">—</span> : (
                            <div title={`Due ${c.due} · sent ${c.sent} · moved ${c.moved} · stopped ${c.stopped} · held ${HELD(c)}`}>
                              <div className="h-2 rounded-full bg-slate-800 overflow-hidden flex" style={{ width: `${Math.max(18, (total / maxCell) * 100)}%` }}>
                                <span style={{ width: `${(c.sent / total) * 100}%`, background: SOURCE_COLOR[s.key] }} />
                                <span style={{ width: `${(c.due / total) * 100}%`, background: '#34d399' }} />
                                <span style={{ width: `${(HELD(c) / total) * 100}%`, background: '#f9ab10' }} />
                              </div>
                              <div className="mt-1 flex flex-wrap gap-x-2 text-slate-400 tabular-nums">
                                <span><b className="text-slate-100">{c.sent}</b> sent</span>
                                {c.due > 0 && <span className="text-emerald-300">{c.due} due</span>}
                                {c.moved > 0 && <span className="text-sky-300">{c.moved} moved</span>}
                                {c.stopped > 0 && <span className="text-rose-300">{c.stopped} stop</span>}
                                {HELD(c) > 0 && <span className="text-amber-300">{HELD(c)} held</span>}
                              </div>
                            </div>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="mt-2 flex flex-wrap gap-3 text-[10.5px] text-slate-500">
              <span className="inline-flex items-center gap-1"><span className="h-2 w-3 rounded bg-sky-400" />Sent (source colour)</span>
              <span className="inline-flex items-center gap-1"><span className="h-2 w-3 rounded" style={{ background: '#34d399' }} />Due</span>
              <span className="inline-flex items-center gap-1"><span className="h-2 w-3 rounded" style={{ background: '#f9ab10' }} />Held</span>
            </div>
          </div>

          {/* Gauges and why held */}
          <div className="space-y-3">
            <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3 space-y-2">
              <Ring value={summary.templates.approved} max={summary.templates.total} color="#34d399" label="Templates approved by Meta" />
              <Ring value={t.moved} max={Math.max(t.moved, summary.no_movement.length + t.moved + t.stopped + t.replied) || 0} color="#38bdf8" label="Moved, of finished series" />
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
              <div className="text-[11.5px] font-semibold text-slate-400 mb-2 flex items-center gap-1"><Icon name="pause_circle" className="text-[15px]" />Why held</div>
              <div className="space-y-1.5">
                {reasons.map(r => (
                  <div key={r.key} className="grid grid-cols-[1fr_32px] items-center gap-2 text-[11.5px]">
                    <div>
                      <div className="text-slate-300 truncate">{r.label}</div>
                      <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden mt-0.5">
                        <div className="h-full rounded-full" style={{ width: `${held ? (r.n / held) * 100 : 0}%`, background: r.color }} />
                      </div>
                    </div>
                    <b className="tabular-nums text-slate-100 text-right">{r.n}</b>
                  </div>
                ))}
              </div>
              {summary.unknown_banks.length > 0 && (
                <div className="mt-2 text-[11px] text-slate-500">Banks without a set: {summary.unknown_banks.join(', ')}</div>
              )}
            </div>
          </div>
        </div>

        {/* No movement after 3 nudges */}
        <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
          <div className="text-[11.5px] font-semibold text-slate-400 mb-2 flex items-center gap-1">
            <Icon name="hourglass_disabled" className="text-[15px]" />No movement after 3 nudges
            <span className="ml-1 px-1.5 rounded-full bg-slate-800 text-slate-200 text-[10.5px] tabular-nums">{summary.no_movement.length}</span>
          </div>
          {!summary.no_movement.length ? (
            <div className="text-[12px] text-emerald-300 flex items-center gap-1.5"><Icon name="verified" className="text-[16px]" />Nobody yet: everyone nudged three times moved, stopped or is still in their series.</div>
          ) : (
            <ul className="divide-y divide-slate-800/70 text-[12px]">
              {summary.no_movement.slice(0, 50).map(x => (
                <li key={x.lead_id} className="py-1.5 flex items-center gap-2 flex-wrap">
                  <span className="h-2 w-2 rounded-full" style={{ background: SOURCE_COLOR[x.source] || '#94a3b8' }} />
                  {x.phone.includes('•')
                    ? <span className="text-slate-200 tabular-nums">{x.phone}</span>
                    : <a href={`#inbox/${x.phone.replace(/\D/g, '')}`} className="text-sky-300 hover:underline tabular-nums">{x.phone}</a>}
                  <span className="text-slate-500">{x.bank.toUpperCase()} · {STEP_LABEL[x.step] || x.step}</span>
                  <span className="ml-auto text-slate-500">{x.last_sent_at ? `last ${formatDateTime(x.last_sent_at)}` : ''}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Dry run and Meta */}
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={openPreview}
            className="rounded-lg border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-200 px-2.5 py-1 text-[12px] font-semibold cursor-pointer inline-flex items-center gap-1">
            <Icon name="preview" className="text-[16px]" />{showPreview ? 'Hide the next pass' : 'Preview the next pass'}</button>
          {canAct && summary.templates.approved < summary.templates.total && (
            <button onClick={submit} disabled={busy}
              className="rounded-lg bg-teal-600 hover:bg-teal-500 text-white px-2.5 py-1 text-[12px] font-semibold cursor-pointer inline-flex items-center gap-1 disabled:opacity-60">
              <Icon name={busy ? 'progress_activity' : 'upload'} className={`text-[16px] ${busy ? 'animate-spin' : ''}`} />
              Submit templates to Meta</button>
          )}
          {note && <span className="text-[11.5px] text-amber-300">{note}</span>}
        </div>
        {showPreview && (
          <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
            {!preview ? <div className="text-[12px] text-slate-400">Working it out…</div> : !preview.length ? (
              <div className="text-[12px] text-slate-400">Nothing to do on the next pass.</div>
            ) : (
              <ul className="space-y-1.5 text-[12px]">
                {preview.slice(0, 60).map(p => {
                  const o = OUTCOME[p.outcome];
                  return (
                    <li key={p.lead_id} className="flex items-center gap-2 flex-wrap">
                      <span className={`rounded-full border px-1.5 text-[10.5px] font-semibold inline-flex items-center gap-0.5 ${o.cls}`}><Icon name={o.icon} className="text-[12px]" />{o.label}</span>
                      <span className="text-slate-200 tabular-nums">{p.phone || '—'}</span>
                      <span className="text-slate-500">{(p.bank || '').toUpperCase()} · {p.source} · {STEP_LABEL[p.step || ''] || p.step} · {p.language}</span>
                      {p.reason_label && <span className="text-slate-400">· {p.reason_label}</span>}
                      {p.due_at && p.outcome === 'deferred' && <span className="text-slate-500">· {formatDateTime(p.due_at)}</span>}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        )}
        <p className="text-[11px] text-slate-500 flex items-center gap-1">
          <Icon name="shield" className="text-[14px]" />
          Approved Utility templates only · never to the do-not-message list, a number in DISHA's chat flow, or one that heard from us in the last 24 hours ·
          new applications from the last {summary.lookback_days} days · at most {summary.daily_cap} a day.
        </p>
      </div>
    </section>
  );
};

/** The website-lead nudges as a small button above the Applications list; the card opens in a popup. */
export const WebsiteNudgesLauncher: React.FC<{ canAct: boolean }> = ({ canAct }) => {
  const [summary, setSummary] = useState<NudgeSummary | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  const load = useCallback(() => { fetchNudgeSummary().then(setSummary).catch(() => setFailed(true)); }, []);
  useEffect(() => { load(); }, [load]);
  const close = useCallback(() => setOpen(false), []);
  if (failed) return null;
  const t = summary?.totals;
  const sub = !summary ? 'Reminders to website leads who stopped'
    : !summary.configured ? 'The Kiosk form is not connected'
    : (
      <span className="flex items-center gap-1">
        <span className={`px-1.5 rounded-full text-[10.5px] font-bold ${summary.enabled ? 'bg-[#f9ab10] text-[#134e4a]' : 'bg-white/20 text-white'}`}>
          {summary.enabled ? `${t?.due ?? 0} due` : 'Preview only'}</span>
        <span className="px-1.5 rounded-full text-[10.5px] font-bold bg-white/20 text-white">{t ? HELD(t) : 0} held</span>
        <span className="px-1.5 rounded-full text-[10.5px] font-bold bg-white/20 text-white">{summary.templates.approved}/{summary.templates.total} approved</span>
      </span>
    );
  return (
    <>
      <LauncherButton onClick={() => { setOpen(true); load(); }} icon="notifications_active" iconClass="bg-[#f9ab10] text-[#134e4a]"
        background={GRADIENT} title="Website nudges" count={!summary ? '…' : t?.sent ?? 0} sub={sub} />
      {open && summary && (
        <LauncherPopup onClose={close} label="Website-lead nudges">
          <Panel summary={summary} canAct={canAct} onReload={load} />
        </LauncherPopup>
      )}
    </>
  );
};
