import React, { useState } from 'react';
import { sendVerdict, type CampaignPlan, type PlanView } from '../api/agentDesk';
import { AgentBanner, EmptyRun, Icon, OutcomePill, Ring, useDesk } from './AgentDeskBits';

/**
 * Campaign Planner on the Campaigns tab (24 Dec 2026): which district and category to
 * message next, when and how many, from the number guard's room, past replies and the
 * businesses found but never messaged. It only proposes: the team builds the campaign.
 */

const MEDAL = ['#f9ab10', '#cbd5e1', '#d97706'];
const fmtDate = (iso: string) => new Date(`${iso}T12:00:00+05:30`).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' });

const Plan: React.FC<{ p: CampaignPlan; canAct: boolean; busy: boolean; onVerdict: (p: CampaignPlan, v: 'planned' | 'not_now') => void }> = ({ p, canAct, busy, onVerdict }) => {
  const [open, setOpen] = useState(false);
  const reach = p.left ? Math.min(100, Math.round((p.messages / p.left) * 100)) : 0;
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3.5 flex flex-col gap-2.5">
      <div className="flex items-start gap-2.5">
        <span className="h-8 w-8 rounded-full flex items-center justify-center text-[13px] font-black text-slate-900 shrink-0" style={{ background: MEDAL[p.rank - 1] || '#94a3b8' }}>{p.rank}</span>
        <div className="flex-1 min-w-0">
          <div className="text-[14px] font-bold text-slate-100 leading-tight">{p.category}</div>
          <div className="text-[12px] text-slate-400 flex items-center gap-0.5"><Icon name="location_on" className="text-[14px]" />{p.district}, {p.state}</div>
        </div>
        {p.outcome && p.outcome !== 'pending' && <OutcomePill outcome={p.outcome} verdict={p.verdict} />}
      </div>

      <div className="grid grid-cols-3 gap-2 text-center">
        <div className="rounded-lg bg-slate-900 border border-slate-800 py-1.5">
          <div className="text-[17px] font-bold tabular-nums text-sky-300">{p.messages}</div>
          <div className="text-[10.5px] text-slate-500">messages</div>
        </div>
        <div className="rounded-lg bg-slate-900 border border-slate-800 py-1.5">
          <div className="text-[17px] font-bold tabular-nums text-violet-300">~{p.expected_replies}</div>
          <div className="text-[10.5px] text-slate-500">replies</div>
        </div>
        <div className="rounded-lg bg-slate-900 border border-slate-800 py-1.5">
          <div className="text-[17px] font-bold tabular-nums text-emerald-300">~{p.expected_leads}</div>
          <div className="text-[10.5px] text-slate-500">leads</div>
        </div>
      </div>

      <div className="flex items-center gap-2 text-[11.5px] text-slate-300">
        <Icon name="schedule" className="text-[15px] text-amber-300" />
        <span>{fmtDate(p.send_date)} · {p.when.split(' ').slice(1).join(' ')}</span>
        {p.wait && <span className="ml-auto rounded-full bg-rose-950 border border-rose-800/60 text-rose-300 px-1.5 text-[10.5px] font-semibold">wait for the number guard</span>}
      </div>
      <div>
        <div className="flex justify-between text-[10.5px] text-slate-500"><span>Uses {p.messages} of {p.left} never-messaged here</span><span>{reach}%</span></div>
        <div className="h-1.5 rounded-full bg-slate-800 mt-1 overflow-hidden">
          <div className="h-full rounded-full" style={{ width: `${reach}%`, background: 'linear-gradient(90deg, #0f766e, #34d399)' }} />
        </div>
      </div>

      <button onClick={() => setOpen(!open)} className="text-left text-[11.5px] text-sky-300 hover:underline cursor-pointer inline-flex items-center gap-0.5">
        <Icon name={open ? 'expand_less' : 'expand_more'} className="text-[16px]" />{open ? 'Hide the evidence' : 'Why this'}
      </button>
      {open && (
        <ul className="space-y-1 text-[11.5px] text-slate-300">
          {p.evidence.map((e, i) => <li key={i} className="flex gap-1.5"><Icon name="check_small" className="text-[15px] text-emerald-400 shrink-0" />{e}</li>)}
        </ul>
      )}

      {canAct && (!p.outcome || p.outcome === 'pending') && (
        <div className="flex gap-1.5 mt-auto pt-1">
          <button disabled={busy} onClick={() => onVerdict(p, 'planned')}
            className="flex-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white px-2 py-1 text-[11.5px] font-semibold cursor-pointer inline-flex items-center justify-center gap-1 disabled:opacity-60">
            <Icon name="event_available" className="text-[15px]" />Planned
          </button>
          <button disabled={busy} onClick={() => onVerdict(p, 'not_now')}
            className="flex-1 rounded-lg border border-slate-700 bg-slate-800 text-slate-300 px-2 py-1 text-[11.5px] font-semibold cursor-pointer inline-flex items-center justify-center gap-1 disabled:opacity-60">
            <Icon name="snooze" className="text-[15px]" />Not now
          </button>
        </div>
      )}
    </div>
  );
};

export const CampaignPlannerCard: React.FC = () => {
  const { view, setView } = useDesk<PlanView>('campaign_planner');
  const [busy, setBusy] = useState<string | null>(null);
  if (!view) return null;
  const r = view.result;
  const props = r?.proposals || [];
  const cap = r?.capacity;
  const states = r ? Object.entries(r.evidence.unmessaged_by_state || {}).sort((a, b) => b[1] - a[1]).slice(0, 5) : [];
  const maxState = Math.max(1, ...states.map(([, n]) => n));

  const verdict = (p: CampaignPlan, v: 'planned' | 'not_now') => {
    setBusy(p.id);
    sendVerdict('campaign_planner', p.id, v)
      .then(x => setView({ ...view, result: r && { ...r, proposals: props.map(i => i.id === p.id ? { ...i, outcome: x.outcome, verdict: x.verdict } : i) } }))
      .finally(() => setBusy(null));
  };

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 shadow-sm overflow-hidden">
      <AgentBanner agent="campaign_planner" view={view} title="Campaign Planner"
        subtitle="Where to message next, when, and how many: from the number guard, past replies and businesses never messaged. It proposes; you build the campaign."
        tiles={r ? [
          { label: 'Never messaged', value: r.evidence.unmessaged.toLocaleString('en-IN') },
          { label: 'Sends left today', value: cap?.left_today ?? '—' },
          { label: 'Past reply rate', value: `${(r.evidence.overall_reply_rate * 100).toFixed(1)}%` },
          { label: 'Best window', value: r.evidence.send_window, hint: r.evidence.send_window_why },
        ] : []}
        onRan={v => setView(v as PlanView)} />
      {!r ? <EmptyRun view={view} what="plan" /> : (
        <div className="p-4 grid gap-4 2xl:grid-cols-[1fr_250px]">
          {props.length ? (
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {props.map(p => <Plan key={p.id} p={p} canAct={view.can_act} busy={busy === p.id} onVerdict={verdict} />)}
            </div>
          ) : (
            <div className="text-[13px] text-slate-400 flex items-center gap-2"><Icon name="travel_explore" className="text-[18px]" />No district has at least 20 businesses never messaged. Run Discovery to find more.</div>
          )}
          <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3.5 self-start grid gap-3 md:grid-cols-2 2xl:grid-cols-1">
            {cap && (
              <div className="flex items-center gap-3">
                <Ring value={cap.used_24h} max={cap.stop_at || 250} size={58}
                  color={!cap.go ? '#f43f5e' : cap.left_today < (cap.stop_at || 250) * 0.25 ? '#f9ab10' : '#34d399'}
                  label={<span className="text-[11px]">{cap.used_24h}</span>} />
                <div className="text-[11.5px]">
                  <div className="font-semibold text-slate-100 flex items-center gap-1"><Icon name="speed" className="text-[15px]" />Number guard</div>
                  <div className="text-slate-400">{cap.used_24h} sent in 24 h{cap.stop_at ? `, stops at ${cap.stop_at}` : ''}</div>
                  <div className={cap.go ? 'text-emerald-300' : 'text-rose-300'}>{cap.go ? `Room for ${cap.left_today} more today` : (cap.reason || 'Hold sends today')}</div>
                </div>
              </div>
            )}
            {states.length > 0 && (
              <div>
                <div className="text-[11.5px] font-semibold text-slate-100 mb-1.5 flex items-center gap-1"><Icon name="map" className="text-[15px] text-teal-300" />Found, never messaged</div>
                <div className="space-y-1.5">
                  {states.map(([s, n]) => (
                    <div key={s} className="grid grid-cols-[80px_1fr_44px] items-center gap-2 text-[11px]">
                      <span className="text-slate-300 truncate">{s}</span>
                      <span className="h-2 rounded-full bg-slate-800 overflow-hidden"><span className="block h-full rounded-full bg-teal-500" style={{ width: `${(n / maxState) * 100}%` }} /></span>
                      <b className="tabular-nums text-slate-100 text-right">{n.toLocaleString('en-IN')}</b>
                    </div>
                  ))}
                </div>
              </div>
            )}
            <p className="md:col-span-2 2xl:col-span-1 text-[10.5px] text-slate-500 flex gap-1"><Icon name="info" className="text-[13px] shrink-0" />Proposals only: no template is submitted to Meta and nothing is sent.</p>
          </div>
        </div>
      )}
    </section>
  );
};
