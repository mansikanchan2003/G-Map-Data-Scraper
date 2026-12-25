import React, { useCallback, useState } from 'react';
import { approveRescue, rejectRescue, type Rescue, type RescueView } from '../api/agentDesk';
import { formatDateTime } from '../utils/datetime';
import { AGENT_ICON, AgentBanner, EmptyRun, GRADIENT, Icon, OutcomePill, useDesk } from './AgentDeskBits';
import { LauncherButton, LauncherPopup } from './LauncherButton';

/**
 * Drop-off Rescuer (24 Dec 2026): leads stuck at one step for days, each with the nudge
 * or call that might bring them back. Nothing goes until a person approves it; an approved
 * nudge becomes a follow-up the Follow-up Planner sends with all its checks (Action Queue).
 *
 * On Applications it is a small button that opens the card in a popup (25 Dec 2026, the
 * user: keep it minimised like Leads and Who to call today).
 */

const STEPS = ['Language', 'PIN code', 'Education', 'Franchise choice', 'Investment', 'Documents', 'Document upload', 'ESAF registration (payment)'];
const STEP_COLOR: Record<string, string> = {
  Language: '#94a3b8', 'PIN code': '#38bdf8', Education: '#a78bfa', 'Franchise choice': '#f472b6',
  Investment: '#f9ab10', Documents: '#34d399', 'Document upload': '#2dd4bf', 'ESAF registration (payment)': '#fb7185',
};

const Proposal: React.FC<{ p: Rescue; canAct: boolean; busy: boolean; note?: string; onDecide: (p: Rescue, ok: boolean) => void }> = ({ p, canAct, busy, note, onDecide }) => {
  const [open, setOpen] = useState(false);
  const nudge = p.action === 'nudge';
  const linkable = !p.phone.includes('•');
  return (
    <li className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
      <div className="flex items-start gap-3">
        <span className={`h-9 w-9 rounded-lg flex items-center justify-center shrink-0 ${nudge ? 'bg-sky-950 text-sky-300' : 'bg-amber-950 text-amber-300'}`}>
          <Icon name={nudge ? 'chat' : 'call'} className="text-[19px]" />
        </span>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            {linkable
              ? <a href={`#inbox/${p.phone.replace(/\D/g, '')}`} className="font-semibold text-[13px] text-sky-300 hover:underline">{p.name}</a>
              : <span className="font-semibold text-[13px] text-slate-100">{p.name}</span>}
            <span className="text-[11px] text-slate-500 tabular-nums">{p.phone}</span>
            <span className="rounded-full px-1.5 text-[10.5px] font-semibold" style={{ background: `${STEP_COLOR[p.step_label] || '#94a3b8'}22`, color: STEP_COLOR[p.step_label] || '#94a3b8' }}>
              {p.step_label} · {p.days_stuck}d
            </span>
            <span className="text-[11px] text-slate-400 inline-flex items-center gap-0.5"><Icon name="translate" className="text-[13px]" />{p.language}</span>
          </div>
          <div className="text-[12.5px] text-slate-300 mt-0.5">{p.reason}</div>
          <div className="text-[11.5px] text-slate-500 mt-0.5 flex items-center gap-1">
            <Icon name={nudge ? 'send' : 'assignment_ind'} className="text-[13px]" />
            {nudge ? `Nudge: ${p.channel}` : 'A call task for the team, in the Action Queue'}
            {p.preview && <button onClick={() => setOpen(!open)} className="ml-1 text-sky-300 hover:underline cursor-pointer">{open ? 'Hide message' : 'See message'}</button>}
          </div>
          {open && p.preview && <div className="mt-2 rounded-lg border border-slate-800 bg-slate-900 px-3 py-2 text-[12px] text-slate-200 whitespace-pre-wrap">{p.preview}</div>}
          {note && <div className="mt-1.5 text-[11.5px] text-amber-300 flex items-center gap-1"><Icon name="info" className="text-[14px]" />{note}</div>}
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {p.outcome && p.outcome !== 'pending' ? <OutcomePill outcome={p.outcome} verdict={p.verdict} /> : canAct ? (
            <>
              <button disabled={busy} onClick={() => onDecide(p, true)}
                className="rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white px-2.5 py-1 text-[11.5px] font-semibold cursor-pointer inline-flex items-center gap-1 disabled:opacity-60">
                <Icon name="check" className="text-[15px]" />Approve
              </button>
              <button disabled={busy} onClick={() => onDecide(p, false)}
                className="rounded-lg border border-slate-700 bg-slate-800 text-slate-300 px-2 py-1 text-[11.5px] font-semibold cursor-pointer inline-flex items-center gap-1 disabled:opacity-60">
                <Icon name="close" className="text-[15px]" />Reject
              </button>
            </>
          ) : <OutcomePill outcome="pending" />}
        </div>
      </div>
    </li>
  );
};

/** The card, given the agent's view (the card and the button share one). */
const DropoffRescuerPanel: React.FC<{ view: RescueView; setView: (v: RescueView) => void; inPopup?: boolean }> = ({ view, setView, inPopup }) => {
  const [busy, setBusy] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [step, setStep] = useState<string | null>(null);
  const props = view.result?.proposals || [];
  const waiting = props.filter(p => !p.outcome || p.outcome === 'pending');
  const byStep = STEPS.map(s => ({ s, n: props.filter(p => p.step_label === s).length })).filter(x => x.n);
  const maxN = Math.max(1, ...byStep.map(x => x.n));
  const shown = step ? props.filter(p => p.step_label === step) : props;

  const decide = (p: Rescue, ok: boolean) => {
    setBusy(p.id);
    const act: Promise<{ due_at?: string }> = ok ? approveRescue(p.id) : rejectRescue(p.id);
    act
      .then(x => {
        const verdict = ok ? 'approved' : 'rejected';
        if (ok && x.due_at) setNotes(n => ({ ...n, [p.id]: `Planned for ${formatDateTime(x.due_at as string)}: in the Action Queue` }));
        setView({ ...view, result: view.result && { ...view.result, proposals: props.map(i => i.id === p.id ? { ...i, outcome: ok ? 'accepted' : 'rejected', verdict } : i) } });
      })
      .catch(e => setNotes(n => ({ ...n, [p.id]: String(e.message || e) })))
      .finally(() => setBusy(null));
  };

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 shadow-sm overflow-hidden">
      <AgentBanner agent="dropoff_rescuer" view={view} title="Drop-off Rescuer"
        subtitle="Leads stuck at a step for days, with the nudge or call that could bring them back. Nothing is sent until you approve."
        tiles={view.result ? [
          { label: 'Stuck leads', value: props.length },
          { label: 'Waiting for you', value: waiting.length },
          { label: 'Nudges', value: props.filter(p => p.action === 'nudge').length },
          { label: 'Calls', value: props.filter(p => p.action === 'call').length },
        ] : []}
        onRan={v => setView(v as RescueView)} roomForClose={inPopup} />
      {!view.result ? <EmptyRun view={view} what="proposals" /> : !props.length ? (
        <div className="px-4 py-5 text-[13px] text-emerald-300 flex items-center gap-2"><Icon name="verified" className="text-[18px]" />Nobody is stuck long enough to rescue this morning.</div>
      ) : (
        <div className="p-4 space-y-3">
          <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
            <div className="text-[11.5px] font-semibold text-slate-400 mb-2 flex items-center gap-1"><Icon name="stacked_bar_chart" className="text-[15px]" />Where they stopped</div>
            <div className="space-y-1.5">
              {byStep.map(({ s, n }) => (
                <button key={s} onClick={() => setStep(step === s ? null : s)}
                  className={`w-full grid grid-cols-[180px_1fr_28px] items-center gap-2 text-[11.5px] cursor-pointer rounded ${step === s ? 'ring-1 ring-sky-500' : ''}`}>
                  <span className="text-left text-slate-300 truncate">{s}</span>
                  <span className="h-2.5 rounded-full bg-slate-800 overflow-hidden">
                    <span className="block h-full rounded-full" style={{ width: `${(n / maxN) * 100}%`, background: STEP_COLOR[s] }} />
                  </span>
                  <b className="tabular-nums text-slate-100 text-right">{n}</b>
                </button>
              ))}
            </div>
          </div>
          <ul className="space-y-2">
            {shown.map(p => <Proposal key={p.id} p={p} canAct={view.can_act} busy={busy === p.id} note={notes[p.id]} onDecide={decide} />)}
          </ul>
          <p className="text-[11px] text-slate-500 flex items-center gap-1">
            <Icon name="shield" className="text-[14px]" />
            Approved nudges go through the Follow-up Planner: opt-outs, the 24-hour window (after it, only approved templates), the number guard, and never 19:00–09:00 IST.
          </p>
        </div>
      )}
    </section>
  );
};

/** The Drop-off Rescuer as a small button above the Applications list; the card opens in a popup. */
export const DropoffRescuerLauncher: React.FC = () => {
  const { view, setView, error } = useDesk<RescueView>('dropoff_rescuer');
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  if (error) return null;
  const props = view?.result?.proposals || [];
  const waiting = props.filter(p => !p.outcome || p.outcome === 'pending').length;
  const nudges = props.filter(p => p.action === 'nudge').length;
  const sub = !view ? 'Leads stuck at a step, and how to bring them back'
    : !view.enabled ? 'Switched off by the admin'
    : !view.result ? 'Looks for stuck leads every morning after 7:00 IST'
    : !props.length ? 'Nobody is stuck this morning'
    : (
      <span className="flex items-center gap-1">
        <span className="px-1.5 rounded-full text-[10.5px] font-bold bg-[#f9ab10] text-[#2e1065]">{waiting} to approve</span>
        <span className="px-1.5 rounded-full text-[10.5px] font-bold bg-white/20 text-white inline-flex items-center gap-0.5" title={`${nudges} WhatsApp nudges, ${props.length - nudges} calls`}>
          <Icon name="chat" className="text-[12px]" />{nudges}<Icon name="call" className="text-[12px] ml-1" />{props.length - nudges}</span>
      </span>
    );
  return (
    <>
      <LauncherButton onClick={() => setOpen(true)} icon={AGENT_ICON.dropoff_rescuer} iconClass="bg-[#f9ab10] text-[#2e1065]"
        background={GRADIENT.dropoff_rescuer} title="Drop-off Rescuer"
        count={!view ? '…' : view.result ? props.length : '—'} sub={sub} />
      {open && view && (
        <LauncherPopup onClose={close} label="Drop-off Rescuer">
          <DropoffRescuerPanel view={view} setView={setView} inPopup />
        </LauncherPopup>
      )}
    </>
  );
};
