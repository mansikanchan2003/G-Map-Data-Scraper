import React, { useEffect, useState } from 'react';
import { fetchKioskLead, type Application, type KioskLead, type KioskStats } from '../api/applications';
import { formatDateTime } from '../utils/datetime';

/**
 * The Kiosk Application Form's leads on the Applications tab (11 Dec 2026), in the form's own
 * words: its stages, qualification verdicts, pincode match, sources and bank, as its admin
 * dashboard shows them. Colours follow the dashboard's (Submitted green, Needs documents amber,
 * Ready to submit blue), from the theme ramps so both themes read.
 */

const Icon: React.FC<{ name: string; className?: string }> = ({ name, className = '' }) =>
  <span className={`material-symbols-outlined ${className}`}>{name}</span>;

const pill = 'inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-semibold whitespace-nowrap';

export const KIOSK_STAGE_STYLE: Record<string, string> = {
  Qualifying: 'bg-slate-500/10 border-slate-700 text-slate-300',
  'Not pursuing': 'bg-slate-500/10 border-slate-800 text-slate-500',
  'Ready to submit': 'bg-sky-500/15 border-sky-500/40 text-sky-300',
  'Needs documents': 'bg-amber-500/15 border-amber-500/40 text-amber-300',
  Submitted: 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300',
};
const STAGE_ORDER = ['Qualifying', 'Ready to submit', 'Needs documents', 'Submitted', 'Not pursuing'];

const VERDICT_STYLE: Record<string, string> = {
  STRONGLY_QUALIFIED: 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300',
  QUALIFIED: 'bg-sky-500/15 border-sky-500/40 text-sky-300',
  NOT_QUALIFIED: 'bg-rose-500/15 border-rose-500/40 text-rose-300',
  NOT_RELEVANT: 'bg-slate-500/10 border-slate-700 text-slate-400',
};

const SOURCE_STYLE: Record<string, string> = {
  Facebook: 'bg-sky-500/15 border-sky-500/40 text-sky-300',
  'Bank Sakhi': 'bg-amber-500/15 border-amber-500/40 text-amber-300',
  Direct: 'bg-slate-500/10 border-slate-700 text-slate-400',
  'Google Maps Scrape': 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300',
  'WhatsApp Campaign': 'bg-amber-500/15 border-amber-500/40 text-amber-300',
  AutoGMap: 'bg-teal-500/15 border-teal-500/40 text-teal-300',
  DISHA: 'bg-teal-500/15 border-teal-500/40 text-teal-300',
};

/** "Kiosk form": this person applied on the form too (or only there). */
export const KioskChip: React.FC<{ only?: boolean }> = ({ only }) => (
  <span className={`${pill} bg-teal-500/15 border-teal-500/40 text-teal-300`}
    title={only ? 'Applied on the Kiosk Application Form only (kiosk.eko.in)' : 'Also applied on the Kiosk Application Form (kiosk.eko.in), same mobile'}>
    <Icon name="assignment" className="text-[13px]" />Kiosk form
  </span>
);

/** DISHA's own applications (the WhatsApp chat), beside the Kiosk form's rows (22 Dec 2026). */
export const DishaChip: React.FC = () => (
  <span className={`${pill} bg-indigo-500/15 border-indigo-500/40 text-indigo-300`}
    title="Applied through DISHA's WhatsApp chat">
    <Icon name="forum" className="text-[13px]" />DISHA
  </span>
);

export const KioskStage: React.FC<{ k: KioskLead }> = ({ k }) => k.stage
  ? <span className={`${pill} ${KIOSK_STAGE_STYLE[k.stage] || KIOSK_STAGE_STYLE.Qualifying}`}>{k.stage}</span> : null;

export const KioskSource: React.FC<{ k: KioskLead }> = ({ k }) => (
  <span className={`${pill} ${SOURCE_STYLE[k.source] || 'bg-slate-500/10 border-slate-700 text-slate-300'}`} title={k.source_detail || undefined}>
    {k.source}
  </span>
);

export const KioskBank: React.FC<{ k: KioskLead }> = ({ k }) => (
  <span className={`${pill} ${k.bank === 'ESAF' ? 'bg-violet-500/15 border-violet-500/40 text-violet-300' : 'bg-sky-500/15 border-sky-500/40 text-sky-300'}`}
    title="The bank this application is for, as the Kiosk form records it">
    <Icon name="account_balance" className="text-[13px]" />{k.bank}
  </span>
);

/** QualificationBadge from the form's dashboard: verdict, pincode match, and why. */
export const KioskVerdict: React.FC<{ k: KioskLead }> = ({ k }) => (
  <span className="inline-flex flex-col gap-0.5">
    {k.verdict
      ? <span className={`${pill} w-fit ${VERDICT_STYLE[k.verdict] || 'bg-slate-500/10 border-slate-700 text-slate-300'}`}>{k.verdict_label}</span>
      : <span className="text-xs text-slate-500">Not yet</span>}
    <span className={`text-[10.5px] ${k.pincode_matched ? 'text-emerald-300' : 'text-slate-500'}`}>Pincode: {k.pincode_matched ? 'matched' : 'not matched'}</span>
    {k.knocked_out_on
      ? <span className="text-[10.5px] text-rose-300">failed: {k.knocked_out_on}</span>
      : k.flagged.length > 0 && <span className="text-[10.5px] text-amber-300">flagged: {k.flagged.join(', ')}</span>}
  </span>
);

/** What to do next with a lead that is only on the form, from its stage. */
export function kioskNextStep(k: KioskLead): { text: string; tone: 'emerald' | 'violet' | 'amber' | 'sky' | 'slate' } {
  switch (k.stage) {
    case 'Submitted': return { text: 'Kiosk form: submitted with documents. Check them and hand over.', tone: 'emerald' };
    case 'Needs documents': return { text: 'Kiosk form: submitted, no documents yet. Call and ask for them.', tone: 'amber' };
    case 'Ready to submit': return { text: 'Kiosk form: qualified, not submitted. Call and help them finish.', tone: 'sky' };
    case 'Not pursuing': return { text: 'Kiosk form: not qualified. Nothing to do.', tone: 'slate' };
    default: return { text: 'Kiosk form: still answering the questions.', tone: 'slate' };
  }
}

/** The band above the list: the form's leads at a glance, by stage and by source. */
export const KioskSummary: React.FC<{ stats?: KioskStats | null; rows: Application[]; active: boolean; onPick: () => void }> = ({ stats, rows, active, onPick }) => {
  if (!stats?.configured) return null;
  const stages = STAGE_ORDER.map(s => [s, stats.by_stage[s] || 0] as const).filter(([, n]) => n > 0);
  const extra = Object.entries(stats.by_stage).filter(([s]) => !STAGE_ORDER.includes(s));
  const max = Math.max(1, ...Object.values(stats.by_stage));
  const sources = Object.entries(stats.by_source).sort((a, b) => b[1] - a[1]);
  const shown = rows.filter(a => a.kiosk).length;
  return (
    <section className="rounded-2xl border border-teal-500/30 bg-slate-900 shadow-sm overflow-hidden">
      <div className="h-1 bg-gradient-to-r from-teal-500 via-sky-500 to-emerald-500" />
      <div className="p-5 grid gap-5 lg:grid-cols-[minmax(0,15rem)_minmax(0,1fr)_minmax(0,16rem)]">
        <div>
          <div className="flex items-center gap-2">
            <span className="h-9 w-9 rounded-lg bg-teal-500/15 text-teal-300 flex items-center justify-center"><Icon name="assignment" className="text-[20px]" /></span>
            <h2 className="text-[15px] font-semibold text-slate-100">Kiosk Application Form</h2>
          </div>
          <div className="mt-3 flex items-baseline gap-2">
            <span className="text-3xl font-bold text-slate-100 tabular-nums">{stats.total}</span>
            <span className="text-xs text-slate-500">leads on kiosk.eko.in</span>
          </div>
          <div className="mt-2 grid grid-cols-2 gap-2 text-[12px]">
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-2">
              <div className="text-lg font-bold text-teal-300 tabular-nums">{stats.matched}</div>
              <div className="text-slate-500 leading-snug">also chatted with DISHA</div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-2">
              <div className="text-lg font-bold text-slate-200 tabular-nums">{stats.only}</div>
              <div className="text-slate-500 leading-snug">on the form only</div>
            </div>
          </div>
          <button onClick={onPick}
            className={`mt-3 h-9 w-full rounded-lg text-sm font-semibold flex items-center justify-center gap-1.5 ${active
              ? 'bg-teal-600 text-white' : 'border border-teal-500/40 text-teal-300 hover:bg-teal-500/10'}`}>
            <Icon name={active ? 'check' : 'filter_list'} className="text-[17px]" />{active ? `Showing ${shown} form leads` : 'Show only form leads'}
          </button>
        </div>
        <div className="min-w-0">
          <div className="text-xs font-semibold text-slate-400 mb-2">By stage, as the form's dashboard shows it</div>
          <ul className="space-y-1.5">
            {[...stages, ...extra].map(([s, n]) => (
              <li key={s} className="grid grid-cols-[8.5rem_minmax(0,1fr)_2.5rem] items-center gap-2 text-[12.5px]">
                <span className={`${pill} justify-center ${KIOSK_STAGE_STYLE[s] || KIOSK_STAGE_STYLE.Qualifying}`}>{s}</span>
                <span className="h-2 rounded-full bg-slate-800 overflow-hidden">
                  <span className={`block h-full rounded-full ${s === 'Submitted' ? 'bg-emerald-500' : s === 'Needs documents' ? 'bg-amber-400' : s === 'Ready to submit' ? 'bg-sky-500' : 'bg-slate-500'}`}
                    style={{ width: `${(n / max) * 100}%` }} />
                </span>
                <span className="text-right tabular-nums text-slate-200 font-semibold">{n}</span>
              </li>
            ))}
            {!stages.length && !extra.length && <li className="text-xs text-slate-500">No leads yet.</li>}
          </ul>
        </div>
        <div className="min-w-0">
          <div className="text-xs font-semibold text-slate-400 mb-2">Where they came from</div>
          <div className="flex flex-wrap gap-1.5">
            {sources.map(([s, n]) => (
              <span key={s} className={`${pill} ${SOURCE_STYLE[s] || 'bg-slate-500/10 border-slate-700 text-slate-300'}`}>
                {s}<span className="tabular-nums opacity-80">{n}</span>
              </span>
            ))}
          </div>
          <p className="text-[11px] text-slate-500 mt-3 leading-snug">
            Leads from DISHA's links show as "DISHA" (older ones carry "AutoGMap" on the form itself). The totals above the list are DISHA's WhatsApp applications only.
          </p>
        </div>
      </div>
      {stats.error && (
        <div className="px-5 py-2.5 border-t border-amber-500/30 bg-amber-500/10 text-amber-300 text-[12.5px] flex items-center gap-2">
          <Icon name="warning" className="text-[17px]" />
          Could not read the Kiosk form just now ({stats.error}).{stats.read_at ? ` Showing the list from ${formatDateTime(stats.read_at)}.` : ''}
        </div>
      )}
    </section>
  );
};

const Fact: React.FC<{ label: string; value: React.ReactNode }> = ({ label, value }) => (
  <div className="rounded-lg border border-slate-800 bg-slate-950/50 px-2.5 py-1.5 min-w-0">
    <div className="text-[10px] uppercase tracking-wide text-slate-500">{label}</div>
    <div className="text-[13px] font-semibold text-slate-100 break-words">{value}</div>
  </div>
);

const kb = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

/** Everything the form holds on one lead: every column, answers, documents, call log, timeline. */
export const KioskDetails: React.FC<{ k: KioskLead }> = ({ k }) => {
  const [allActivity, setAllActivity] = useState(false);
  // The list leaves out the fields and the activity (22 Dec 2026); they are read when the lead is opened.
  const [full, setFull] = useState<KioskLead | null>(k.fields && k.activity ? k : null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (full || k.id == null) return;
    let alive = true;
    fetchKioskLead(k.id).then(r => alive && setFull(r)).catch(() => alive && setFailed(true));
    return () => { alive = false; };
  }, [k.id, full]);
  const activity = full?.activity ?? [];
  const waiting = !full && !failed
    ? <p className="text-[12.5px] text-slate-500 flex items-center gap-1.5"><Icon name="progress_activity" className="text-[15px] animate-spin" />Loading…</p>
    : !full ? <p className="text-[12.5px] text-rose-300">Could not read this from the Kiosk form. Try again in a minute.</p> : null;
  const milestones = activity.filter(a => a.event !== 'field_changed');
  const changes = activity.length - milestones.length;
  const timeline = allActivity ? activity : milestones;
  return (
    <div className="mt-4 rounded-xl border border-teal-500/30 bg-slate-900 overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center gap-2">
        <KioskChip />
        <KioskStage k={k} />
        <KioskSource k={k} />
        <KioskBank k={k} />
        <span className="text-[11.5px] text-slate-500 ml-auto">
          Kiosk form id {k.id ?? '—'} · last change {formatDateTime(k.changed_at)}
        </span>
      </div>
      <div className="p-4 grid gap-5 xl:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <div className="space-y-4 min-w-0">
          <div className="flex flex-wrap items-start gap-4">
            <KioskVerdict k={k} />
            <div className="flex flex-wrap gap-2 text-[12px] text-slate-300">
              <span className={`${pill} ${k.pan_verified ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300' : 'bg-slate-500/10 border-slate-700 text-slate-400'}`}>PAN {k.pan_verified ? '✓' : '—'}</span>
              <span className={`${pill} ${k.aadhaar_verified ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300' : 'bg-slate-500/10 border-slate-700 text-slate-400'}`}>Aadhaar {k.aadhaar_verified ? '✓' : '—'}</span>
              <span className={`${pill} bg-slate-500/10 border-slate-700 text-slate-300`}>Docs {k.document_count}</span>
              <span className={`${pill} bg-slate-500/10 border-slate-700 text-slate-300`}>Visits {k.visit_count}</span>
            </div>
          </div>
          <div>
            <div className="text-xs font-semibold text-slate-400 mb-2">Application details</div>
            <div className="grid gap-2 grid-cols-[repeat(auto-fill,minmax(150px,1fr))]">
              {waiting}{full?.fields?.map(f => <Fact key={f.key} label={f.label}
                value={/^\d{4}-\d\d-\d\dT\d\d:/.test(f.value) ? formatDateTime(f.value) : f.value} />)}
            </div>
          </div>
          <div>
            <div className="text-xs font-semibold text-slate-400 mb-2">Qualification answers</div>
            {k.answers.length ? (
              <ul className="grid gap-2 sm:grid-cols-2">
                {k.answers.map(a => (
                  <li key={a.id} className="rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2 text-[12.5px]">
                    <div className="text-slate-400 leading-snug">{a.question}</div>
                    <div className="font-semibold text-slate-100 mt-0.5">{a.answer}</div>
                  </li>
                ))}
              </ul>
            ) : <p className="text-[12.5px] text-slate-500">Not answered yet.</p>}
          </div>
        </div>
        <div className="space-y-4 min-w-0">
          <div>
            <div className="text-xs font-semibold text-slate-400 mb-2">Documents ({k.documents.length})</div>
            {k.documents.length ? (
              <ul className="space-y-1.5">
                {k.documents.map((d, i) => (
                  <li key={`${d.key}-${i}`} className="rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2 text-[12.5px] flex items-start gap-2">
                    <Icon name="description" className="text-[17px] text-emerald-300 mt-0.5" />
                    <span className="min-w-0">
                      <span className="block font-semibold text-slate-100">{d.label}</span>
                      <span className="block text-[11px] text-slate-500 truncate">{d.filename} · {kb(d.size || 0)} · {formatDateTime(d.uploaded_at)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            ) : <p className="text-[12.5px] text-slate-500">No documents on the form.</p>}
            <p className="text-[11px] text-slate-500 mt-1.5">The files themselves open in the Kiosk form's admin panel.</p>
          </div>
          <div>
            <div className="text-xs font-semibold text-slate-400 mb-2">Comments on the Kiosk form ({k.notes.length})</div>
            {k.notes.length ? (
              <ul className="space-y-1.5">
                {[...k.notes].reverse().map((n, i) => (
                  <li key={i} className="rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2 text-[12.5px]">
                    <div className="text-slate-100 whitespace-pre-wrap">{n.note}</div>
                    <div className="text-[11px] text-slate-500 mt-0.5">{n.author} · {formatDateTime(n.created_at)}</div>
                  </li>
                ))}
              </ul>
            ) : <p className="text-[12.5px] text-slate-500">No comments on the form.</p>}
          </div>
          <div>
            <div className="text-xs font-semibold text-slate-400 mb-2">Activity</div>
            {waiting ?? (timeline.length ? (
              <ol className="relative border-l border-slate-800 ml-1.5 space-y-2">
                {[...timeline].reverse().map((a, i) => (
                  <li key={i} className="relative pl-3 text-[12.5px]">
                    <span className={`absolute -left-[5px] top-1.5 h-2.5 w-2.5 rounded-full ${a.event === 'submitted' ? 'bg-emerald-500' : a.event === 'started' || a.event === 'returned' ? 'bg-teal-500' : 'bg-slate-600'}`} />
                    <span className="text-slate-100">{a.label}</span>
                    {a.actor && <span className="text-sky-300 font-semibold"> by {a.actor}</span>}
                    {a.detail && <span className="text-slate-400"> — {a.detail}</span>}
                    <div className="text-[11px] text-slate-500">{formatDateTime(a.created_at)}</div>
                  </li>
                ))}
              </ol>
            ) : <p className="text-[12.5px] text-slate-500">No activity.</p>)}
            {changes > 0 && (
              <button onClick={() => setAllActivity(v => !v)} className="mt-2 text-[11.5px] font-semibold text-sky-300 hover:underline">
                {allActivity ? 'Hide field changes' : `Show ${changes} field change${changes === 1 ? '' : 's'} too`}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
