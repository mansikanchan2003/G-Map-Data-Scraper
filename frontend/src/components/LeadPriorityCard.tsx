import React, { useCallback, useState } from 'react';
import { sendVerdict, type PriorityLead, type PriorityView } from '../api/agentDesk';
import { AGENT_ICON, AgentBanner, EmptyRun, GRADIENT, Icon, OutcomePill, Ring, useDesk } from './AgentDeskBits';
import { LauncherButton, LauncherPopup } from './LauncherButton';

/**
 * Lead Priority Agent (24 Dec 2026): who to call first this morning, with a short reason
 * each. "Called" and "Not useful" are the team's verdicts the agent learns from: the
 * factor bars show how often each factor led to a useful call.
 *
 * The Dashboard shows the card itself; Applications shows a small button that opens it in
 * a popup (25 Dec 2026, the user: keep it minimised like Leads and Who to call today).
 */

const INTENT: Record<string, string> = {
  high: 'bg-emerald-950 text-emerald-300 border-emerald-800/60',
  medium: 'bg-amber-950 text-amber-300 border-amber-800/60',
  low: 'bg-slate-800 text-slate-300 border-slate-700',
};
const scoreColor = (s: number) => (s >= 70 ? '#f43f5e' : s >= 45 ? '#f9ab10' : '#38bdf8');

const Row: React.FC<{ l: PriorityLead; canAct: boolean; onVerdict: (l: PriorityLead, v: 'called' | 'not_useful') => void; busy: boolean }> = ({ l, canAct, onVerdict, busy }) => {
  const digits = l.phone.replace(/\D/g, '');
  const linkable = !l.phone.includes('•');
  return (
    <li className="grid grid-cols-[auto_1fr] sm:grid-cols-[auto_1fr_auto] items-center gap-3 rounded-xl border border-slate-800 bg-slate-950/50 px-3 py-2.5">
      <div className="flex items-center gap-2.5">
        <span className="w-5 text-center text-[12px] font-bold text-slate-500 tabular-nums">#{l.rank}</span>
        <Ring value={l.score} max={100} color={scoreColor(l.score)} size={44} />
      </div>
      <div className="min-w-0">
        <div className="flex items-center gap-2 flex-wrap">
          {linkable
            ? <a href={`#inbox/${digits}`} className="font-semibold text-[13px] text-sky-300 hover:underline truncate">{l.name}</a>
            : <span className="font-semibold text-[13px] text-slate-100 truncate">{l.name}</span>}
          <span className="text-[11px] text-slate-500 tabular-nums">{l.phone}</span>
          <span className={`rounded-full border px-1.5 py-0 text-[10.5px] font-semibold capitalize ${INTENT[l.intent] || INTENT.low}`}>{l.intent} intent</span>
          {l.district && <span className="text-[11px] text-slate-400 inline-flex items-center gap-0.5"><Icon name="location_on" className="text-[13px]" />{l.district}</span>}
        </div>
        <div className="text-[12.5px] text-slate-300 mt-0.5">{l.reason}</div>
      </div>
      <div className="col-span-2 sm:col-span-1 flex items-center justify-end gap-1.5">
        {l.outcome && l.outcome !== 'pending' ? <OutcomePill outcome={l.outcome} verdict={l.verdict} /> : canAct ? (
          <>
            <button disabled={busy} onClick={() => onVerdict(l, 'called')} title="I called them"
              className="rounded-lg border border-emerald-800/60 bg-emerald-950 text-emerald-300 px-2 py-1 text-[11.5px] font-semibold cursor-pointer inline-flex items-center gap-1 disabled:opacity-60">
              <Icon name="call" className="text-[14px]" />Called
            </button>
            <button disabled={busy} onClick={() => onVerdict(l, 'not_useful')} title="This lead should not have been on the list"
              className="rounded-lg border border-slate-700 bg-slate-800 text-slate-300 px-2 py-1 text-[11.5px] font-semibold cursor-pointer inline-flex items-center gap-1 disabled:opacity-60">
              <Icon name="thumb_down" className="text-[14px]" />Not useful
            </button>
          </>
        ) : <OutcomePill outcome="pending" />}
      </div>
    </li>
  );
};

/** The card, given the agent's view (the card and the button share one). */
const LeadPriorityPanel: React.FC<{ view: PriorityView; setView: (v: PriorityView) => void; limit: number; inPopup?: boolean }> = ({ view, setView, limit, inPopup }) => {
  const [busy, setBusy] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const items = view.result?.items || [];
  const shown = all ? items : items.slice(0, limit);
  const done = items.filter(i => i.outcome && i.outcome !== 'pending').length;
  const high = items.filter(i => i.intent === 'high').length;

  const verdict = (l: PriorityLead, v: 'called' | 'not_useful') => {
    setBusy(l.id); setErr(null);
    sendVerdict('lead_priority', l.id, v)
      .then(x => setView({ ...view, result: view.result && { ...view.result, items: items.map(i => i.id === l.id ? { ...i, outcome: x.outcome, verdict: x.verdict } : i) } }))
      .catch(e => setErr(String(e.message || e)))
      .finally(() => setBusy(null));
  };

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 shadow-sm overflow-hidden">
      <AgentBanner agent="lead_priority" view={view} title="Lead Priority — call these first"
        subtitle="Ranked by reply, intent, disposition, documents, stage and SBI branch distance."
        tiles={view.result ? [
          { label: 'Ranked', value: items.length, hint: `${view.result.considered} leads looked at` },
          { label: 'High intent', value: high },
          { label: 'Top score', value: items[0]?.score ?? '—' },
          { label: 'Done today', value: `${done}/${items.length}` },
        ] : []}
        onRan={v => setView(v as PriorityView)} roomForClose={inPopup} />
      {!view.result ? <EmptyRun view={view} what="ranking" /> : !items.length ? (
        <div className="px-4 py-5 text-[13px] text-slate-400 flex items-center gap-2"><Icon name="inbox" className="text-[18px]" />No lead to rank this morning: nobody wrote in the last 30 days who is still open.</div>
      ) : (
        <div className="p-4 grid gap-4 xl:grid-cols-[1fr_260px]">
          <div>
            <ul className="space-y-2">
              {shown.map(l => <Row key={l.id} l={l} canAct={view.can_act} busy={busy === l.id} onVerdict={verdict} />)}
            </ul>
            {items.length > limit && (
              <button onClick={() => setAll(!all)} className="mt-2 text-[12px] text-sky-300 hover:underline cursor-pointer">
                {all ? 'Show fewer' : `Show all ${items.length}`}
              </button>
            )}
            {err && <div className="mt-2 text-[12px] text-rose-300">{err}</div>}
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3.5 self-start">
            <h3 className="text-[12.5px] font-semibold text-slate-100 flex items-center gap-1.5 mb-2"><Icon name="psychology" className="text-[16px] text-violet-300" />What it is learning</h3>
            {view.factor_stats && view.factor_stats.length ? (
              <ul className="space-y-2">
                {view.factor_stats.slice(0, 6).map(f => (
                  <li key={f.factor} className="text-[11.5px]">
                    <div className="flex justify-between text-slate-300"><span>{f.label}</span><span className="tabular-nums text-slate-400">{Math.round(f.useful_rate * 100)}% useful</span></div>
                    <div className="h-1.5 rounded-full bg-slate-800 mt-1 overflow-hidden">
                      <div className="h-full rounded-full" style={{ width: `${Math.round(f.useful_rate * 100)}%`, background: 'linear-gradient(90deg, #34d399, #f9ab10)' }} />
                    </div>
                  </li>
                ))}
              </ul>
            ) : <p className="text-[11.5px] text-slate-400">Mark leads <b>Called</b> or <b>Not useful</b>: after a few, this shows which reasons lead to good calls.</p>}
            {view.result.excluded && (
              <div className="mt-3 pt-3 border-t border-slate-800 text-[11px] text-slate-500 space-y-0.5">
                <div className="font-semibold text-slate-400 mb-1">Left out</div>
                {Object.entries(view.result.excluded).filter(([, n]) => n > 0).map(([k, n]) => (
                  <div key={k} className="flex justify-between"><span className="capitalize">{k.replace(/_/g, ' ')}</span><span className="tabular-nums">{n}</span></div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
};

export const LeadPriorityCard: React.FC<{ limit?: number }> = ({ limit = 8 }) => {
  const { view, setView } = useDesk<PriorityView>('lead_priority');
  return view ? <LeadPriorityPanel view={view} setView={setView} limit={limit} /> : null;
};

/** Lead Priority as a small button above the Applications list; the card opens in a popup. */
export const LeadPriorityLauncher: React.FC = () => {
  const { view, setView, error } = useDesk<PriorityView>('lead_priority');
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  if (error) return null;
  const items = view?.result?.items || [];
  const high = items.filter(i => i.intent === 'high').length;
  const done = items.filter(i => i.outcome && i.outcome !== 'pending').length;
  const sub = !view ? 'Who to call first this morning'
    : !view.enabled ? 'Switched off by the admin'
    : !view.result ? 'Ranks leads every morning after 7:00 IST'
    : !items.length ? 'No lead to rank this morning'
    : (
      <span className="flex items-center gap-1">
        <span className="px-1.5 rounded-full text-[10.5px] font-bold bg-[#f9ab10] text-[#3b1320]">High intent {high}</span>
        <span className="px-1.5 rounded-full text-[10.5px] font-bold bg-white/20 text-white">Done {done}/{items.length}</span>
      </span>
    );
  return (
    <>
      <LauncherButton onClick={() => setOpen(true)} icon={AGENT_ICON.lead_priority} iconClass="bg-[#f9ab10] text-[#3b1320]"
        background={GRADIENT.lead_priority} title="Lead Priority"
        count={!view ? '…' : view.result ? items.length : '—'} sub={sub} />
      {open && view && (
        <LauncherPopup onClose={close} label="Lead Priority">
          <LeadPriorityPanel view={view} setView={setView} limit={8} inPopup />
        </LauncherPopup>
      )}
    </>
  );
};
