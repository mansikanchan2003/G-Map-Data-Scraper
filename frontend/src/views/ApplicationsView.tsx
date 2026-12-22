import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { noteExport } from '../api/agents';
import { SubPageButton } from '../components/SubPage';
import type { NavTab } from '../components/Header';
import {
  fetchApplications, addApplicationComment, deleteApplicationComment, removeApplication, applyCommentSuggestion,
  undoCommentDisposition, fetchNoteChips, fetchCallToday, type NoteChip, type CallToday, type CommentSuggestion,
  restoreApplication, documentUrl, maskDocument, fetchLeadBrief, type MaskBox, type Application, type ApplicationStats, type LeadBrief,
} from '../api/applications';
import { formatDateTime } from '../utils/datetime';
import { recorderNumbersExcelUrl } from '../api/inbox';
import { TestRecordingsCard } from '../components/CallRecordings';
import { QualifiedLeadsView } from './QualifiedLeadsView';
import { LeadJourneyView } from './LeadJourneyView';
import { useShowMore, ShowMoreButton } from '../components/ShowMore';
import { EstimatedLeadsCard } from '../components/EstimatedLeadsCard';
import { InterestChip, INTEREST } from '../components/InterestChip';
import { DishaChip, KioskChip, KioskDetails, KioskSummary, KioskStage, KioskSource, KioskVerdict, KioskBank, kioskNextStep } from '../components/KioskFormLead';

/**
 * Everyone who started onboarding through the WhatsApp bot: how far they got,
 * whether they qualify, their documents, and the team's comments.
 *
 * Colours come from the theme ramps (slate, sky, emerald, rose, amber,
 * purple), which the light theme redefines, so the page reads in both.
 */

type Filter = 'all' | 'pin' | 'strong' | 'not' | 'submitted' | 'esaf' | 'kiosk';

const FILTERS: { key: Filter; label: string; hint: string; icon: string; tint: string; ring: string; pick: (a: Application) => boolean }[] = [
  { key: 'all', label: 'All applications', hint: 'Started onboarding on WhatsApp', icon: 'groups',
    tint: 'bg-sky-950 text-sky-300', ring: 'ring-sky-500', pick: () => true },
  { key: 'pin', label: 'PIN qualified', hint: 'PIN within our area', icon: 'location_on',
    tint: 'bg-sky-950 text-sky-300', ring: 'ring-sky-500', pick: a => a.pin_qualified },
  { key: 'strong', label: 'Strongly qualified', hint: 'Area + 12th or above + can invest ₹5 lakh, or said yes to ESAF', icon: 'verified',
    tint: 'bg-emerald-950 text-emerald-300', ring: 'ring-emerald-500', pick: a => a.strongly_qualified },
  { key: 'not', label: 'Not qualified', hint: 'Outside area, below 12th or cannot invest', icon: 'block',
    tint: 'bg-rose-950 text-rose-300', ring: 'ring-rose-500', pick: a => a.not_qualified },
  { key: 'submitted', label: 'Submitted', hint: 'Uploaded their documents', icon: 'task_alt',
    tint: 'bg-amber-950 text-amber-300', ring: 'ring-amber-400', pick: a => a.submitted },
  // 19 Nov 2026: everyone who chose ESAF's banking agent (on the bot, on a call or by the team).
  { key: 'esaf', label: 'Interested in ESAF', hint: "Chose ESAF's banking agent (₹2,100 registration)", icon: 'account_balance',
    tint: 'bg-violet-950 text-violet-300', ring: 'ring-violet-500', pick: a => a.programme === 'esaf' },
  // 11 Dec 2026: everyone who applied on the Kiosk Application Form, on its own or as well as on WhatsApp.
  { key: 'kiosk', label: 'Kiosk form', hint: 'Applied on kiosk.eko.in (also or only)', icon: 'assignment',
    tint: 'bg-teal-950 text-teal-300', ring: 'ring-teal-500', pick: a => !!a.kiosk },
];

// The simple view (16 Nov 2026, Kavya's account: auth_service.ui_prefs): every part of the page
// stays, in plainer words, with the next step on each row and buttons that say what they do.
const PLAIN: Record<Filter, { label: string; hint: string }> = {
  all: { label: 'Everyone', hint: 'Everyone who started applying on WhatsApp' },
  pin: { label: 'In our SBI area', hint: 'Their PIN code is near one of our SBI branches' },
  strong: { label: 'Fully qualified', hint: 'In our area, 12th or above, and can invest (or chose ESAF)' },
  not: { label: 'Not eligible for SBI', hint: 'Outside our area, below 12th, or cannot invest' },
  submitted: { label: 'Documents received', hint: 'Sent all their documents' },
  esaf: { label: 'Interested in ESAF', hint: 'Want ESAF (₹2,100), not SBI' },
  kiosk: { label: 'Kiosk form', hint: 'Applied on the kiosk.eko.in form' },
};
const PLAIN_FUNNEL: Record<string, string> = {
  Applied: 'Started applying', 'PIN qualified': 'In our SBI area', 'Strongly qualified': 'Fully qualified', Submitted: 'Sent documents',
};

/** What to do next with this person, in plain words, and how urgent (a colour). */
export function nextStep(a: Application): { text: string; tone: 'emerald' | 'violet' | 'amber' | 'sky' | 'slate' } {
  if (a.origin === 'kiosk' && a.kiosk) return kioskNextStep(a.kiosk);
  const reasons = a.not_qualified_reasons || [];
  const outside = reasons.length > 0 && reasons.every(r => r.startsWith('Not qualified for SBI'));
  if (reasons.includes('Below 12th')) return { text: 'Below 12th: not eligible. Nothing to do.', tone: 'slate' };
  if (a.bot_step === 'ESAF_DECLINED') return { text: 'Said no to SBI and ESAF. Nothing to do.', tone: 'slate' };
  if (a.submitted && a.esaf) return { text: 'Documents in. Call for the ESAF registration (₹2,100) and shop visit.', tone: 'emerald' };
  if (a.submitted && outside) return { text: 'Documents in, but outside our SBI area. Call and offer ESAF.', tone: 'emerald' };
  if (a.submitted) return { text: 'Documents in. Check them and hand over for the branch visit.', tone: 'emerald' };
  if (a.esaf) return { text: 'Wants ESAF. Call about the ₹2,100 registration and documents.', tone: 'violet' };
  if (a.bot_step === 'AWAIT_UPLOAD' || a.bot_step === 'AWAIT_DOCS') return { text: 'Call and help them upload their documents.', tone: 'amber' };
  if (a.can_invest === false || ['NOT_INVESTING', 'ESAF_OFFERED', 'ESAF_DETAILS'].includes(a.bot_step || ''))
    return { text: 'Cannot invest ₹3–5 lakh. Call and offer ESAF.', tone: 'sky' };
  if (outside) return { text: 'Outside our SBI area. Call and offer ESAF.', tone: 'sky' };
  if ((a.bot_step || '').startsWith('WEBINAR') || a.bot_step === 'GUIDANCE_QA') return { text: 'Wants guidance. Call and answer their questions.', tone: 'sky' };
  return { text: 'The bot is talking to them. No action yet.', tone: 'slate' };
}
const PLAIN_VERDICT: Record<string, string> = {
  'Strongly qualified': 'Fully qualified', 'Strongly qualified · ESAF': 'Fully qualified · ESAF',
  'PIN qualified': 'In our SBI area', 'PIN qualified · ESAF': 'In our SBI area · ESAF',
  'Not qualified for SBI branch code': 'Outside our SBI area', 'Not qualified': 'Not eligible', 'In progress': 'Still answering',
};
const NEXT_TONE = {
  emerald: 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300', violet: 'bg-violet-500/10 border-violet-500/30 text-violet-300',
  amber: 'bg-amber-500/10 border-amber-500/30 text-amber-300', sky: 'bg-sky-500/10 border-sky-500/30 text-sky-300',
  slate: 'bg-slate-500/10 border-slate-700 text-slate-400',
};

const VERDICT_STYLE: Record<string, string> = {
  'Strongly qualified': 'bg-emerald-950 border-emerald-800/60 text-emerald-300',
  // For ESAF's banking agent: qualified, in ESAF's violet so the team sees the track at a glance.
  'Strongly qualified · ESAF': 'bg-violet-950 border-violet-700/60 text-violet-300',
  'PIN qualified · ESAF': 'bg-violet-950 border-violet-800/60 text-violet-300',
  'PIN qualified': 'bg-sky-950 border-sky-800/60 text-sky-300',
  'Not qualified': 'bg-rose-950 border-rose-800/60 text-rose-300',
  'In progress': 'bg-slate-950 border-slate-800 text-slate-400',
};

// The onboarding steps, in order, for the progress dots on each row.
const STEPS = ['Language', 'PIN', 'Education', 'Investment', 'Documents', 'Upload', 'Submitted'];
const STEP_OF: Record<string, number> = {
  CHOOSE_LANG: 0, AWAIT_PIN: 1, NOT_SERVED: 1, AWAIT_EDUCATION: 2, NOT_ELIGIBLE: 2,
  AWAIT_FRANCHISE: 3, AWAIT_INVEST: 3, NOT_INVESTING: 3, AWAIT_DOCS: 4, AWAIT_UPLOAD: 5, SUBMITTED: 6, HANDOVER: 1,
  // ESAF, offered to those who cannot invest for SBI (11 Nov 2026): it starts at the investment step.
  ESAF_OFFERED: 3, ESAF_DETAILS: 3, ESAF_INTERESTED: 3, ESAF_DECLINED: 3,
};
const STOPPED = new Set(['NOT_SERVED', 'NOT_ELIGIBLE', 'NOT_INVESTING', 'ESAF_DECLINED']);

const FILTER_INPUT = 'w-full h-8 px-2 rounded-md border border-slate-800 bg-slate-900 text-[12px] text-slate-200 outline-none focus:border-sky-500';
const yesNo = (v: boolean | null | undefined) => (v === true ? 'Yes' : v === false ? 'No' : '—');
const csvCell = (v: unknown) => `"${String(v ?? '').replace(/"/g, '""')}"`;
const Icon: React.FC<{ name: string; className?: string }> = ({ name, className = '' }) =>
  <span className={`material-symbols-outlined ${className}`}>{name}</span>;
const initials = (name: string | null, phone: string) =>
  (name || '').trim().split(/\s+/).slice(0, 2).map(w => w[0]).join('').toUpperCase() || phone.slice(-2);
const place = (a: Application) => [a.tehsil, a.district, a.state].filter(Boolean).join(', ');
// "SBI Chotila (60104) · AO Ahmedabad · 12 km"
/** "CSPs near DCs": an SBI-allocated CSP centre in a District Coordinator's district (17 Nov 2026). */
const NearDc: React.FC<{ a: Application }> = ({ a }) => (
  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-teal-500/15 border border-teal-500/40 text-teal-300 text-[11px] font-semibold whitespace-nowrap"
    title={a.csp_centre ? `SBI CSP centre ${a.csp_centre.name}${a.csp_centre.code ? ` (${a.csp_centre.code})` : ''}, ${a.csp_centre.distance_km} km away` : 'Reached as one of the CSPs near DCs'}>
    <Icon name="share_location" className="text-[13px]" />CSPs near DCs
  </span>
);

/** Who the lead is for (19 Nov 2026): For SBI, unless they chose ESAF. */
const ProgrammeChip: React.FC<{ a: Application }> = ({ a }) => a.programme === 'esaf'
  ? <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-violet-500/15 border border-violet-500/40 text-violet-300 text-[11px] font-semibold whitespace-nowrap"
      title="Chose ESAF's banking agent: ₹2,100 registration, no big investment"><Icon name="account_balance_wallet" className="text-[13px]" />Interested in ESAF</span>
  : <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-sky-500/15 border border-sky-500/40 text-sky-300 text-[11px] font-semibold whitespace-nowrap"
      title="For SBI's Customer Service Point (₹3–5 lakh, depending on location)"><Icon name="account_balance" className="text-[13px]" />For SBI</span>;

const branch = (a: Application) => a.sbi_branch && [
  `SBI ${a.sbi_branch.branch_name} (${a.sbi_branch.branch_code})`, a.sbi_branch.ao,
  a.sbi_branch.distance_km ? `${a.sbi_branch.distance_km} km` : 'same PIN',
].filter(Boolean).join(' · ');

const Avatar: React.FC<{ a: Application; tone?: string }> = ({ a, tone = 'bg-sky-950 text-sky-300' }) => (
  <span className={`h-9 w-9 shrink-0 rounded-full text-xs font-bold flex items-center justify-center ${tone}`}>{initials(a.name, a.phone)}</span>
);

const IconButton: React.FC<{ icon: string; title: string; onClick?: () => void; href?: string; tone?: string; external?: boolean }> =
  ({ icon, title, onClick, href, tone = 'text-slate-400 hover:text-sky-300', external }) => {
  const cls = `h-8 w-8 rounded-full border border-slate-800 bg-slate-900 hover:bg-slate-950 flex items-center justify-center ${tone}`;
  return href
    ? <a href={href} title={title} className={cls} {...(external ? { target: '_blank', rel: 'noreferrer' } : {})}><Icon name={icon} className="text-[17px]" /></a>
    : <button onClick={onClick} title={title} className={cls}><Icon name={icon} className="text-[17px]" /></button>;
};

/** Seven dots, one per onboarding step: filled up to where they are, red where they were ruled out. */
const Progress: React.FC<{ a: Application }> = ({ a }) => {
  const at = a.submitted ? 6 : STEP_OF[a.bot_step || ''] ?? -1;
  const stopped = !a.submitted && STOPPED.has(a.bot_step || '');
  return (
    <div className="flex items-center gap-1" title={STEPS.map((s, i) => `${i <= at ? '●' : '○'} ${s}`).join('\n')}>
      {STEPS.map((s, i) => (
        <span key={s} className={`h-1.5 w-3 rounded-full ${i < at ? (a.submitted ? 'bg-amber-400' : 'bg-sky-500')
          : i === at ? (stopped ? 'bg-rose-500' : a.submitted ? 'bg-amber-400' : 'bg-sky-500') : 'bg-slate-800'}`} />
      ))}
    </div>
  );
};

/** With `demo` (the demo account) the page shows the WhatsApp outreach card (components/EstimatedLeadsCard) in place of the Leads section. */
export const ApplicationsView: React.FC<{ readOnly?: boolean; can?: (t: NavTab) => boolean; simple?: boolean; demo?: boolean; canMask?: boolean }> = ({ readOnly, can, simple, demo = false, canMask = false }) => {
  const [items, setItems] = useState<Application[]>([]);
  const [stats, setStats] = useState<ApplicationStats | null>(null);
  const [showRemoved, setShowRemoved] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');
  const [search, setSearch] = useState('');
  const [stage, setStage] = useState('');
  // A filter under every column heading (19 Nov 2026, Kavya's view and everyone's).
  const [col, setCol] = useState({ who: '', next: '', place: '', programme: '', verdict: '', comment: '', interest: '' });
  const setColumn = (k: keyof typeof col, v: string) => setCol(c => ({ ...c, [k]: v }));
  const [briefFor, setBriefFor] = useState<string | null>(null);
  // The documents viewer (11 Dec 2026), also opened by a link: #applications/docs/<number>.
  const [docsFor, setDocsFor] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // The Qualified leads page, at #applications/qualified so a refresh or a link lands there.
  const [qualifiedOpen, setQualifiedOpen] = useState(() => window.location.hash.startsWith('#applications/qualified'));
  // The Lead Journey page, at #applications/journey.
  const [journeyOpen, setJourneyOpen] = useState(() => window.location.hash.startsWith('#applications/journey'));
  useEffect(() => {
    const onHash = () => {
      setQualifiedOpen(window.location.hash.startsWith('#applications/qualified'));
      setJourneyOpen(window.location.hash.startsWith('#applications/journey'));
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchApplications(showRemoved);
      setItems(res.items);
      setStats(res.stats);
      setError(null);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [showRemoved]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const fromHash = () => {
      const m = window.location.hash.match(/^#applications\/docs\/(\d+)/);
      const a = m && items.find(x => x.phone.replace(/\D/g, '') === m[1]);
      if (a) setDocsFor(a.phone);
    };
    fromHash();
    window.addEventListener('hashchange', fromHash);
    return () => window.removeEventListener('hashchange', fromHash);
  }, [items]);
  const closeDocs = () => {
    setDocsFor(null);
    if (window.location.hash.startsWith('#applications/docs/')) history.replaceState(null, '', '#applications');
  };

  const leads = useMemo(() => items.filter(a => a.submitted)
    .sort((a, b) => (b.submitted_at || '').localeCompare(a.submitted_at || '')), [items]);
  // Opens the application at its comment history, with the box ready to type in.
  const [commentFocus, setCommentFocus] = useState<string | null>(null);
  const openComments = (phone: string) => { setOpen(phone); setCommentFocus(phone); };
  const openRow = (phone: string) => {
    setFilter('all'); setStage(''); setSearch(''); setOpen(phone);
    const at = items.findIndex(x => x.phone === phone);
    setTimeout(() => setLimit(l => Math.max(l, at + 1)), 0);
    setTimeout(() => document.getElementById(`app-${phone}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50);
  };

  const stages = useMemo(() => Array.from(new Set(items.map(a => a.stage))).sort(), [items]);
  // The table draws PAGE rows at a time (22 Dec 2026): with the Kiosk form's leads it has 400+,
  // and drawing them all at once made the tab slow to open.
  const PAGE = 50;
  const [limit, setLimit] = useState(PAGE);
  useEffect(() => { setLimit(PAGE); }, [filter, search, stage, col, showRemoved]);
  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    const pick = FILTERS.find(f => f.key === filter)!.pick;
    const has = (vals: (string | null | undefined)[], text: string) =>
      !text.trim() || vals.some(v => (v || '').toLowerCase().includes(text.trim().toLowerCase()));
    return items.filter(a => pick(a)
      && (!stage || a.stage === stage)
      && has([a.name, a.phone], col.who)
      && (!col.next || nextStep(a).text === col.next)
      && has([a.pincode, a.state, a.district, a.tehsil, a.category, a.source?.business_name, a.sbi_branch?.branch_name, a.kiosk?.source], col.place)
      && (!col.programme || (a.programme || 'sbi') === col.programme)
      && (!col.verdict || a.verdict === col.verdict)
      && (!col.comment || (col.comment === 'with' ? a.comments.length > 0 : a.comments.length === 0))
      && (!col.interest || (col.interest === 'none' ? !a.interest : a.interest?.level === col.interest))
      && (!q || [a.name, a.phone, a.pincode, a.state, a.district, a.tehsil, a.category, a.source?.campaign,
        a.sbi_branch?.branch_name, a.sbi_branch?.branch_code, a.sbi_branch?.ao, a.kiosk?.source, a.kiosk?.stage,
        a.kiosk ? 'kiosk form' : null].some(v => (v || '').toLowerCase().includes(q))));
  }, [items, filter, search, stage, col]);
  const nextSteps = useMemo(() => Array.from(new Set(items.map(a => nextStep(a).text))).sort(), [items]);
  const verdicts = useMemo(() => Array.from(new Set(items.map(a => a.verdict))).sort(), [items]);
  const filtering = Object.values(col).some(Boolean) || !!stage;
  const clearFilters = () => { setCol({ who: '', next: '', place: '', programme: '', verdict: '', comment: '', interest: '' }); setStage(''); };

  const exportCsv = async () => {
    if (!(await noteExport('Applications', shown.length))) return;
    const head = ['Name', 'Phone', 'Lead at', 'Category (persona)', 'Qualification', 'Verdict', 'Not qualified because', 'Franchise background',
      'Can invest ₹5 lakh', 'Stage', 'Documents', 'Required documents', 'Submitted at', 'Campaign', 'Comments', 'PIN code', 'State', 'District', 'Tehsil',
      'Nearest SBI branch', 'SBI branch code', 'AO', 'Distance to branch (km)',
      'Kiosk form', 'Kiosk form stage', 'Kiosk form qualification', 'Pincode matched (Kiosk form)', 'Kiosk form source', 'Bank (Kiosk form)',
      'Kiosk form documents', 'Kiosk form submitted'];
    const rows = shown.map(a => [a.name, a.phone, a.lead_at ? formatDateTime(a.lead_at) : '', a.category, a.qualification, a.verdict, a.not_qualified_reasons.join('; '),
      yesNo(a.franchise_background), yesNo(a.can_invest), a.stage, `${a.documents_count}/${a.documents_total}`,
      a.required_documents_done ? 'Done' : 'Missing', a.submitted_at ? formatDateTime(a.submitted_at) : '',
      a.source?.campaign, a.comments.map(c => `${formatDateTime(c.created_at)} ${c.author}: ${c.body}`).join(' | '),
      a.pincode, a.state, a.district, a.tehsil,
      a.sbi_branch?.branch_name, a.sbi_branch?.branch_code, a.sbi_branch?.ao, a.sbi_branch?.distance_km,
      a.kiosk ? (a.origin === 'kiosk' ? 'Only' : 'Also') : '', a.kiosk?.stage, a.kiosk?.verdict_label,
      a.kiosk ? (a.kiosk.pincode_matched ? 'Yes' : 'No') : '', a.kiosk?.source, a.kiosk?.bank, a.kiosk?.document_count,
      a.kiosk?.submitted_at ? formatDateTime(a.kiosk.submitted_at) : '']);
    const csv = [head, ...rows].map(r => r.map(csvCell).join(',')).join('\n');
    const url = URL.createObjectURL(new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `applications-${new Date().toISOString().slice(0, 10)}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const remove = async (a: Application) => {
    if (!confirm(`Remove ${a.name || a.phone} from Applications?\n\nThe WhatsApp chat and uploaded documents are kept, and it can be restored from "Removed".`)) return;
    try { await removeApplication(a.phone); await load(); } catch (e: any) { alert(e.message); }
  };
  const restore = async (a: Application) => {
    try { await restoreApplication(a.phone); await load(); } catch (e: any) { alert(e.message); }
  };

  const total = stats?.total || 0;
  const count = (key: Filter) => key === 'all' ? stats?.total : key === 'pin' ? stats?.pin_qualified
    : key === 'strong' ? stats?.strongly_qualified : key === 'not' ? stats?.not_qualified
    : key === 'esaf' ? stats?.esaf : key === 'kiosk' ? (stats?.kiosk?.configured ? items.filter(a => a.kiosk).length : undefined)
    : stats?.submitted;
  const funnel = [
    { label: 'Applied', value: total, icon: 'how_to_reg' },
    { label: 'PIN qualified', value: stats?.pin_qualified || 0, icon: 'location_on' },
    { label: 'Strongly qualified', value: stats?.strongly_qualified || 0, icon: 'verified' },
    { label: 'Submitted', value: stats?.submitted || 0, icon: 'task_alt' },
  ];

  if (journeyOpen) {
    return <LeadJourneyView onBack={() => { window.location.hash = 'applications'; }} />;
  }
  if (qualifiedOpen) {
    return <QualifiedLeadsView readOnly={readOnly} onBack={() => { window.location.hash = 'applications'; }} />;
  }

  return (
    <div className="flex-1 overflow-y-auto bg-slate-950 text-slate-100">
      <div className="px-6 pt-6 pb-2 max-w-[1500px] mx-auto flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-100">{showRemoved ? 'Removed applications' : 'Applications'}</h1>
          <p className="text-sm text-slate-500 mt-1">{simple
            ? 'Everyone who started applying on WhatsApp, and what to do next with each person.'
            : 'People who started SBI Customer Service Point onboarding through the WhatsApp bot.'}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={() => { window.location.hash = 'applications/qualified'; }}
            className="h-9 px-3.5 rounded-lg bg-emerald-500 hover:opacity-90 text-white text-sm font-semibold flex items-center gap-1.5 shadow-sm">
            <Icon name="workspace_premium" className="text-[18px]" />Qualified leads
          </button>
          <button onClick={() => { window.location.hash = 'applications/journey'; }}
            className="h-9 px-3.5 rounded-lg bg-violet-500 hover:opacity-90 text-white text-sm font-semibold flex items-center gap-1.5 shadow-sm">
            <Icon name="route" className="text-[18px]" />Lead Journey
          </button>
          {(!can || can('dispositions')) && (
            <SubPageButton tab="dispositions" label="Dispositions" icon="fact_check" className="bg-sky-600 text-white" />
          )}
          <button onClick={() => { setShowRemoved(v => !v); setOpen(null); }}
            className={`h-9 px-3.5 rounded-lg border text-sm font-medium flex items-center gap-1.5 shadow-sm ${showRemoved
              ? 'bg-amber-950 border-amber-800/60 text-amber-300' : 'bg-slate-900 border-slate-800 text-slate-300 hover:bg-slate-800'}`}>
            <Icon name={showRemoved ? 'arrow_back' : 'delete'} className="text-[18px]" />
            {showRemoved ? 'Back to applications' : `Removed (${stats?.removed ?? 0})`}
          </button>
          <button onClick={load} className="h-9 px-3.5 rounded-lg border border-slate-800 bg-slate-900 hover:bg-slate-800 text-sm font-medium text-slate-300 flex items-center gap-1.5 shadow-sm">
            <Icon name="sync" className={`text-[18px] ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
        </div>
      </div>

      <div className="px-6 py-4 max-w-[1500px] mx-auto space-y-5">
        {error && <div className="p-3 rounded-lg border border-rose-800/60 bg-rose-950 text-rose-300 text-sm">{error}</div>}
        {simple && !showRemoved && (
          <div className="rounded-xl border border-sky-800/50 bg-sky-950 p-4 grid gap-3 sm:grid-cols-3 text-[13px] text-slate-200">
            {[
              ['touch_app', 'Tap a box below', 'to see only those people (for example, Documents received).'],
              ['assignment', 'Read "Next step"', 'on each row: it tells you what to do with that person.'],
              ['summarize', 'Press "Summary & script"', 'to see what was said, their PIN and education, and what to say on the call. Use the boxes under each heading to filter.'],
            ].map(([icon, b, rest]) => (
              <div key={b} className="flex items-start gap-2.5">
                <span className="h-8 w-8 shrink-0 rounded-lg bg-sky-500/20 text-sky-300 flex items-center justify-center"><Icon name={icon} className="text-[18px]" /></span>
                <span><b className="text-slate-100">{b}</b> {rest}</span>
              </div>
            ))}
          </div>
        )}

        {!showRemoved && demo && <EstimatedLeadsCard />}

        {/* Not on the demo account (12 Dec 2026): its card above stands in for this section. */}
        {!showRemoved && !demo && <LeadsBlock leads={leads} onOpen={openRow} />}

        {/* Who to call today, most likely to apply first (12 Dec 2026): behind a button,
            in a popup, since 14 Dec 2026 (the user). */}
        {/* Test recordings sit beside it, also behind a button and in a popup (22 Dec 2026, the user). */}
        {!showRemoved && (!demo || !readOnly) && (
          <div className="flex flex-col lg:flex-row gap-3 [&>*]:min-w-0">
            {!demo && <div className="flex-[2]"><CallTodayLauncher onOpen={openRow} /></div>}
            {!readOnly && <TestRecordingsCard />}
          </div>
        )}

        {!showRemoved && (
          <>
            {/* The five totals; each one filters the list. */}
            <div className={`grid grid-cols-2 md:grid-cols-3 gap-3 ${stats?.kiosk?.configured ? 'xl:grid-cols-7' : 'xl:grid-cols-6'}`}>
              {FILTERS.filter(f => f.key !== 'kiosk' || stats?.kiosk?.configured).map(f => (
                <button key={f.key} onClick={() => setFilter(f.key)}
                  className={`text-left p-4 rounded-xl border bg-slate-900 shadow-sm transition-all ${filter === f.key
                    ? `border-transparent ring-2 ${f.ring}` : 'border-slate-800 hover:border-slate-700 hover:-translate-y-0.5'}`}>
                  <div className="flex items-center justify-between">
                    <span className={`h-9 w-9 rounded-lg flex items-center justify-center ${f.tint}`}><Icon name={f.icon} className="text-[20px]" /></span>
                    <span className="text-2xl font-bold text-slate-100 tabular-nums">{count(f.key) ?? '—'}</span>
                  </div>
                  <div className="text-sm font-semibold text-slate-100 mt-3">{simple ? PLAIN[f.key].label : f.label}</div>
                  <div className="text-[11.5px] text-slate-500 mt-0.5 leading-snug">{simple ? PLAIN[f.key].hint : f.hint}</div>
                </button>
              ))}
            </div>

            {/* How far people get. */}
            <section className="rounded-xl border border-slate-800 bg-slate-900 shadow-sm p-5">
              <div className="flex items-center gap-2 mb-4">
                <Icon name="filter_alt" className="text-[20px] text-sky-300" />
                <h2 className="text-[15px] font-semibold text-slate-100">{simple ? 'How many reach each step' : 'How far applicants get'}</h2>
              </div>
              <ol className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                {funnel.map((step, i) => {
                  const share = total ? Math.round((step.value / total) * 100) : 0;
                  const last = i === funnel.length - 1;
                  return (
                    <li key={step.label} className="relative">
                      <div className={`rounded-lg border p-4 h-full ${last ? 'border-amber-800/60 bg-amber-950' : 'border-slate-800 bg-slate-950/60'}`}>
                        <div className={`flex items-center gap-1.5 text-xs font-semibold ${last ? 'text-amber-300' : 'text-slate-400'}`}>
                          <Icon name={step.icon} className="text-[16px]" />{simple ? PLAIN_FUNNEL[step.label] || step.label : step.label}
                        </div>
                        <div className="flex items-baseline gap-2 mt-1.5">
                          <span className="text-2xl font-bold text-slate-100 tabular-nums">{step.value}</span>
                          <span className="text-xs text-slate-500">{simple ? `${share} in every 100` : `${share}% of applied`}</span>
                        </div>
                        <div className="h-1.5 rounded-full bg-slate-800 mt-2.5 overflow-hidden">
                          <div className={`h-full rounded-full ${last ? 'bg-amber-400' : 'bg-sky-500'}`} style={{ width: `${share}%` }} />
                        </div>
                      </div>
                      {!last && (
                        <span className="hidden lg:flex absolute -right-3 top-1/2 -translate-y-1/2 z-10 h-6 w-6 rounded-full bg-slate-900 border border-slate-800 items-center justify-center text-slate-500">
                          <Icon name="chevron_right" className="text-[16px]" />
                        </span>
                      )}
                    </li>
                  );
                })}
              </ol>
            </section>

            {/* The Kiosk Application Form's leads (11 Dec 2026). */}
            <KioskSummary stats={stats?.kiosk} rows={items} active={filter === 'kiosk'}
              onPick={() => setFilter(filter === 'kiosk' ? 'all' : 'kiosk')} />
          </>
        )}

        {/* The list, with search, stage and export. */}
        <section className="rounded-xl border border-slate-800 bg-slate-900 shadow-sm overflow-hidden">
          <div className="p-4 flex flex-wrap items-center gap-2 border-b border-slate-800">
            <div className="relative flex-1 min-w-[220px]">
              <Icon name="search" className="absolute left-3 top-1/2 -translate-y-1/2 text-[18px] text-slate-500" />
              <input value={search} onChange={e => setSearch(e.target.value)} placeholder={simple ? 'Search by name, phone or PIN code' : 'Search name, phone, PIN, area, category or campaign'}
                className="w-full h-10 pl-10 pr-3 rounded-lg border border-slate-800 bg-slate-950 text-sm text-slate-200 outline-none focus:border-sky-500" />
            </div>
            <select value={stage} onChange={e => setStage(e.target.value)}
              className="h-10 px-3 rounded-lg border border-slate-800 bg-slate-950 text-sm text-slate-200">
              <option value="">{simple ? 'Any step' : 'All stages'}</option>
              {stages.map(s => <option key={s} value={s}>{s}</option>)}
            </select>
            <button onClick={exportCsv} disabled={!shown.length || readOnly} title={readOnly ? 'View-only accounts cannot export' : undefined}
              className="h-10 px-4 rounded-lg bg-emerald-500 hover:opacity-90 text-white text-sm font-semibold disabled:opacity-40 flex items-center gap-1.5">
              <Icon name="download" className="text-[18px]" /> Export CSV
            </button>
            {!readOnly && (
              <a href={recorderNumbersExcelUrl()} download data-edit
                title="Everyone on this tab as Phone | Name | Description | Active, for the call-recorder app's admin panel. Upload it there; do not email it."
                className="h-10 px-4 rounded-lg bg-purple-600 hover:opacity-90 text-white text-sm font-semibold flex items-center gap-1.5">
                <Icon name="perm_phone_msg" className="text-[18px]" /> Call-recorder Excel
              </a>
            )}
            <span className="text-xs text-slate-500 ml-1">{shown.length} shown</span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-sm select-text">
              <thead className="bg-slate-950 text-[11px] uppercase tracking-wider text-slate-500">
                <tr>
                  {(simple ? ['Applicant', 'Next step', 'Place & business', 'Eligible?', 'Progress & documents', 'Comment']
                    : ['Applicant', 'Business & place', 'Qualification', 'Progress & documents', 'Comments', '']).map(h => (
                    <th key={h} className="px-3 py-2.5 text-left font-semibold whitespace-nowrap">{h}</th>
                  ))}
                </tr>
                <tr className="normal-case tracking-normal border-t border-slate-800 align-top">
                  <th className="px-2 py-2 font-normal">
                    <input value={col.who} onChange={e => setColumn('who', e.target.value)} placeholder="Name or phone" className={FILTER_INPUT} />
                    <select value={col.interest} onChange={e => setColumn('interest', e.target.value)} className={`${FILTER_INPUT} mt-1`}>
                      <option value="">Any interest</option>
                      {(Object.keys(INTEREST) as (keyof typeof INTEREST)[]).map(k => <option key={k} value={k}>{INTEREST[k].label}</option>)}
                      <option value="none">Not rated yet</option>
                    </select>
                  </th>
                  {simple && <th className="px-2 py-2 font-normal">
                    <select value={col.next} onChange={e => setColumn('next', e.target.value)} className={FILTER_INPUT}>
                      <option value="">Every next step</option>
                      {nextSteps.map(t => <option key={t} value={t}>{t}</option>)}
                    </select>
                  </th>}
                  <th className="px-2 py-2 font-normal">
                    <input value={col.place} onChange={e => setColumn('place', e.target.value)} placeholder="PIN, district, state or shop" className={FILTER_INPUT} />
                  </th>
                  <th className="px-2 py-2 font-normal space-y-1">
                    <select value={col.programme} onChange={e => setColumn('programme', e.target.value)} className={FILTER_INPUT}>
                      <option value="">SBI and ESAF</option>
                      <option value="sbi">For SBI</option>
                      <option value="esaf">Interested in ESAF</option>
                    </select>
                    <select value={col.verdict} onChange={e => setColumn('verdict', e.target.value)} className={FILTER_INPUT}>
                      <option value="">{simple ? 'Eligible or not' : 'Every verdict'}</option>
                      {verdicts.map(v => <option key={v} value={v}>{simple ? PLAIN_VERDICT[v] || v : v}</option>)}
                    </select>
                  </th>
                  <th className="px-2 py-2 font-normal">
                    <select value={stage} onChange={e => setStage(e.target.value)} className={FILTER_INPUT}>
                      <option value="">{simple ? 'Any step' : 'All stages'}</option>
                      {stages.map(t => <option key={t} value={t}>{t}</option>)}
                    </select>
                  </th>
                  <th className="px-2 py-2 font-normal">
                    <select value={col.comment} onChange={e => setColumn('comment', e.target.value)} className={FILTER_INPUT}>
                      <option value="">{simple ? 'Any' : 'All'}</option>
                      <option value="with">Has a comment</option>
                      <option value="none">No comment yet</option>
                    </select>
                    {simple && filtering && <button onClick={clearFilters} className="mt-1 text-[11.5px] font-semibold text-sky-300 hover:underline">Clear filters</button>}
                  </th>
                  {!simple && <th className="px-2 py-2 font-normal text-right">
                    {filtering && <button onClick={clearFilters} className="text-[11.5px] font-semibold text-sky-300 hover:underline whitespace-nowrap">Clear filters</button>}
                  </th>}
                </tr>
              </thead>
              <tbody className="[&>tr]:border-b-2 [&>tr]:border-slate-700">
                {loading && !items.length ? (
                  <tr><td colSpan={6} className="px-4 py-12 text-center text-slate-500">Loading applications…</td></tr>
                ) : !shown.length ? (
                  <tr><td colSpan={6} className="px-4 py-12 text-center text-slate-500">
                    <Icon name="inbox" className="text-[32px] block mx-auto mb-1 text-slate-600" />
                    {showRemoved ? 'No removed applications.' : 'No applications match.'}
                  </td></tr>
                ) : shown.slice(0, limit).map(a => (
                  <React.Fragment key={a.phone}>
                    <tr id={`app-${a.phone}`} className={`align-top transition-colors hover:bg-slate-950/60 ${open === a.phone ? 'bg-slate-950/60' : ''}`}>
                      <td className="px-3 py-3">
                        <div className="flex items-start gap-3">
                          <Avatar a={a} tone={a.submitted ? 'bg-amber-950 text-amber-300' : undefined} />
                          <div className="min-w-0">
                            <div className="font-semibold text-slate-100 truncate max-w-[150px]">{a.name || '—'}</div>
                            <div className="font-mono text-xs text-slate-400 whitespace-nowrap">{a.phone}</div>
                            {a.lead_at && <div className="text-[11px] text-slate-500 whitespace-nowrap mt-0.5" title="When the lead came in">
                              <Icon name="schedule" className="text-[13px] align-[-2px] mr-0.5" />{formatDateTime(a.lead_at)}</div>}
                            {a.interest && <div className="mt-1"><InterestChip interest={a.interest} /></div>}
                            {(a.origin !== 'kiosk' || a.kiosk) && <div className="mt-1 flex flex-wrap gap-1">{a.origin !== 'kiosk' && <DishaChip />}{a.kiosk && <KioskChip only={a.origin === 'kiosk'} />}</div>}
                          </div>
                        </div>
                      </td>
                      {simple && (() => {
                        const n = nextStep(a);
                        return (
                          <td className="px-3 py-3 min-w-[176px] max-w-[210px]">
                            <div className={`rounded-lg border px-2.5 py-2 text-[12.5px] leading-snug font-medium ${NEXT_TONE[n.tone]}`}>{n.text}</div>
                            {a.origin !== 'kiosk' && <button onClick={() => setBriefFor(a.phone)}
                              className="mt-2 w-full h-8 rounded-lg bg-violet-600 hover:bg-violet-500 text-white text-[12.5px] font-semibold flex items-center justify-center gap-1">
                              <Icon name="summarize" className="text-[16px]" />Summary & script</button>}
                            <div className="grid grid-cols-2 gap-1.5 mt-1.5">
                              {a.origin !== 'kiosk' && <a href={`#inbox/${a.phone.replace(/\D/g, '')}`} className="h-8 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-[12.5px] font-semibold flex items-center justify-center gap-1"><Icon name="chat" className="text-[16px]" />Chat</a>}
                              <button onClick={() => setOpen(open === a.phone ? null : a.phone)} className="h-8 rounded-lg border border-slate-700 bg-slate-900 hover:bg-slate-800 text-slate-200 text-[12.5px] font-semibold flex items-center justify-center gap-1"><Icon name={open === a.phone ? 'expand_less' : 'expand_more'} className="text-[16px]" />{open === a.phone ? 'Hide' : 'Details'}</button>
                              {!readOnly && a.origin !== 'kiosk' && (showRemoved
                                ? <button onClick={() => restore(a)} className="h-8 rounded-lg border border-emerald-800 text-emerald-300 text-[12.5px] font-semibold flex items-center justify-center gap-1"><Icon name="restore_from_trash" className="text-[16px]" />Restore</button>
                                : <button onClick={() => remove(a)} className="h-8 rounded-lg border border-slate-700 text-slate-400 hover:text-rose-300 text-[12.5px] font-semibold flex items-center justify-center gap-1"><Icon name="delete" className="text-[16px]" />Remove</button>)}
                            </div>
                          </td>
                        );
                      })()}
                      <td className="px-3 py-3">
                        {a.category
                          ? <span className="inline-block px-2 py-0.5 rounded-full bg-purple-950 border border-purple-800/60 text-purple-300 text-[11px] font-semibold whitespace-nowrap">{a.category}</span>
                          : a.origin === 'kiosk' ? null
                          : <span className="text-[11px] text-slate-500" title="Not reached through a campaign from Business Data">No category</span>}
                        <div className="text-xs text-slate-300 mt-1 whitespace-nowrap">
                          {a.pincode ? <span className="font-mono">{a.pincode}</span> : <span className="text-slate-500">No PIN</span>}
                          {a.pincode_unchecked && <span className="ml-1 text-[10px] font-semibold text-amber-300" title="Typed in the chat, but the bot could not find it on the map and asked again">unchecked</span>}
                        </div>
                        {place(a) && <div className="text-[11px] text-slate-500 truncate max-w-[180px]" title={place(a)}>{place(a)}</div>}
                        {branch(a) && (
                          <div className="mt-0.5 flex items-center gap-1 text-[11px] text-sky-300 max-w-[170px]" title={`Nearest SBI branch: ${branch(a)}`}>
                            <Icon name="account_balance" className="text-[13px] shrink-0" />
                            <span className="truncate">{branch(a)}</span>
                          </div>
                        )}
                        {a.near_dc && (
                          <div className="mt-1"><NearDc a={a} /></div>
                        )}
                        {a.kiosk && <div className="mt-1 flex items-center gap-1 text-[10.5px] text-slate-500">Form source <KioskSource k={a.kiosk} /></div>}
                      </td>
                      <td className="px-3 py-3">
                        {a.origin === 'kiosk' && a.kiosk ? (
                          <div className="space-y-1.5"><KioskBank k={a.kiosk} /><div><KioskVerdict k={a.kiosk} /></div></div>
                        ) : <>
                        <div className="mb-1.5"><ProgrammeChip a={a} /></div>
                        <span className={`inline-block px-2 py-0.5 rounded-full border text-[11px] font-semibold whitespace-nowrap ${VERDICT_STYLE[a.verdict]}`}
                          title={a.not_qualified_reasons.join(', ') || undefined}>{simple ? PLAIN_VERDICT[a.verdict] || a.verdict : a.verdict}</span>
                        <div className="text-xs text-slate-400 mt-1 whitespace-nowrap">{a.qualification || 'Education not given'}</div>
                        {a.not_qualified && !(simple && a.not_qualified_reasons.every(r => r.startsWith('Not qualified for SBI'))) && <div className="text-[11px] text-rose-300 mt-0.5">{a.not_qualified_reasons.join(', ')}</div>}
                        {a.esaf && !a.not_qualified && (
                          <div className="text-[11px] text-violet-300 mt-0.5 inline-flex items-center gap-1">
                            <Icon name="account_balance" className="text-[13px]" />For ESAF · can't invest ₹3–5 lakh for SBI
                          </div>
                        )}
                        {a.kiosk && (
                          <div className="mt-2 pt-1.5 border-t border-slate-800 text-[10.5px] text-slate-500">
                            <div className="mb-0.5">On the Kiosk form</div><KioskVerdict k={a.kiosk} />
                          </div>
                        )}
                        </>}
                      </td>
                      <td className="px-3 py-3">
                        {a.origin === 'kiosk' && a.kiosk ? (
                          <div className="space-y-1.5">
                            <KioskStage k={a.kiosk} />
                            <div className="text-[11px] text-slate-400 tabular-nums">Docs {a.kiosk.document_count} · Visits {a.kiosk.visit_count}</div>
                            {a.kiosk.submitted_at && <div className="text-[11px] text-emerald-300">Submitted {formatDateTime(a.kiosk.submitted_at)}</div>}
                          </div>
                        ) : <>
                        <div className="text-xs text-slate-200 font-medium">{a.stage}</div>
                        <div className="mt-1.5"><Progress a={a} /></div>
                        <div className="flex items-center gap-2 mt-2" title={a.required_documents_done ? 'Required documents done' : 'Documents uploaded'}>
                          <Icon name="description" className="text-[15px] text-slate-500" />
                          <div className="h-1.5 w-14 rounded-full bg-slate-800 overflow-hidden">
                            <div className={`h-full rounded-full ${a.required_documents_done ? 'bg-emerald-500' : 'bg-sky-500'}`}
                              style={{ width: `${(a.documents_count / Math.max(a.documents_total, 1)) * 100}%` }} />
                          </div>
                          <span className="text-[11px] text-slate-400 tabular-nums">{a.documents_count}/{a.documents_total}</span>
                          {a.required_documents_done && <span className="text-[11px] text-emerald-300">✓</span>}
                        </div>
                        {a.documents.length > 0 && readOnly ? (
                          <div className="mt-2 inline-flex items-center gap-1 text-[11px] text-slate-500" title="View-only accounts cannot open applicants' documents (SBI audit)">
                            <Icon name="lock" className="text-[14px]" />{a.documents.length} document{a.documents.length > 1 ? 's' : ''} · view-only
                          </div>
                        ) : a.documents.length > 0 ? (
                          <button onClick={() => setDocsFor(a.phone)}
                            className="mt-2 inline-flex items-center gap-1 h-7 px-2.5 rounded-lg border border-sky-800/70 bg-sky-950/60 text-[11.5px] font-semibold text-sky-300 hover:bg-sky-900/60 hover:text-sky-200">
                            <Icon name="folder_open" className="text-[15px]" />View documents ({a.documents.length})
                          </button>
                        ) : <div className="mt-2 text-[11px] text-slate-500">No documents yet</div>}
                        {a.submitted && <div className={`text-[11px] text-amber-300 mt-1 ${simple ? 'max-w-[150px]' : 'whitespace-nowrap'}`}>Submitted {formatDateTime(a.submitted_at)}</div>}
                        {a.kiosk && <div className="mt-1.5 flex items-center gap-1 text-[10.5px] text-slate-500">Form <KioskStage k={a.kiosk} /></div>}
                        </>}
                      </td>
                      <td className="px-3 py-3 text-xs min-w-[130px] max-w-[200px]">
                        {a.origin === 'kiosk' && a.kiosk ? (a.kiosk.notes.length ? (() => {
                          const last = a.kiosk.notes[a.kiosk.notes.length - 1];
                          return (
                            <button onClick={() => setOpen(a.phone)} className="block w-full text-left rounded-lg bg-slate-950/60 border border-slate-800 px-2.5 py-1.5 hover:border-slate-700" title={last.note}>
                              <span className="block truncate text-slate-200">{last.note}</span>
                              <span className="block text-[10.5px] text-slate-500 mt-0.5">{formatDateTime(last.created_at)} · {last.author} · on the form</span>
                            </button>
                          );
                        })() : <span className="text-slate-500">No comments on the form</span>) : <>
                        {a.comments.length ? (() => {
                          const last = a.comments[a.comments.length - 1];
                          return (
                            <button onClick={() => openComments(a.phone)} className="block w-full text-left rounded-lg bg-slate-950/60 border border-slate-800 px-2.5 py-1.5 hover:border-slate-700" title={last.body}>
                              <span className="block truncate text-slate-200">{last.body}</span>
                              <span className="block text-[10.5px] text-slate-500 mt-0.5">
                                {formatDateTime(last.created_at)} · {last.author}
                                {a.comments.length > 1 && <span className="text-sky-300"> · {a.comments.length} comments</span>}
                              </span>
                            </button>
                          );
                        })() : <span className="text-slate-500">{simple ? 'No comment yet' : 'No comments'}</span>}
                        {!readOnly && !showRemoved && (
                          <button onClick={() => openComments(a.phone)}
                            className="mt-1.5 text-[11.5px] font-semibold text-emerald-300 hover:underline flex items-center gap-0.5">
                            <Icon name="add_comment" className="text-[15px]" /> Add comment
                          </button>
                        )}
                        </>}
                      </td>
                      {!simple && <td className="px-3 py-3">
                        {!simple && (
                        <div className="flex items-center justify-end gap-1.5">
                          <IconButton icon={open === a.phone ? 'expand_less' : 'expand_more'} title={open === a.phone ? 'Hide details' : 'Details'}
                            onClick={() => setOpen(open === a.phone ? null : a.phone)} />
                          {a.origin !== 'kiosk' && <IconButton icon="summarize" title="Summary and call script" onClick={() => setBriefFor(a.phone)} tone="text-violet-300 hover:text-violet-200" />}
                          {a.origin !== 'kiosk' && <IconButton icon="chat" title="Open the chat" href={`#inbox/${a.phone.replace(/\D/g, '')}`} />}
                          {!readOnly && a.origin !== 'kiosk' && (showRemoved ? (
                            <IconButton icon="restore_from_trash" title="Restore" onClick={() => restore(a)} tone="text-emerald-300 hover:text-emerald-300" />
                          ) : (
                            <IconButton icon="delete" title="Remove from Applications (the chat and documents are kept)" onClick={() => remove(a)} tone="text-slate-400 hover:text-rose-300" />
                          ))}
                        </div>
                        )}
                      </td>}
                    </tr>
                    {open === a.phone && (
                      <tr><td colSpan={6} className="px-4 pb-5 pt-1 bg-slate-950/60">
                        {a.origin !== 'kiosk' && <ApplicationDetails app={a} readOnly={readOnly} onChanged={load}
                          focusComment={commentFocus === a.phone} onFocused={() => setCommentFocus(null)} />}
                        {a.kiosk && <KioskDetails k={a.kiosk} />}
                      </td></tr>
                    )}
                  </React.Fragment>
                ))}
                {shown.length > limit && (
                  <tr><td colSpan={6} className="px-4 py-4 text-center">
                    <button onClick={() => setLimit(l => l + PAGE)}
                      className="inline-flex items-center gap-1.5 h-9 px-4 rounded-full bg-sky-500/15 border border-sky-500/40 text-sky-200 text-[12.5px] font-semibold hover:bg-sky-500/25 transition-colors">
                      <Icon name="expand_more" className="text-[18px]" />Show {Math.min(PAGE, shown.length - limit)} more
                      <span className="text-sky-300/70 font-normal">· {limit} of {shown.length} shown</span>
                    </button>
                    <button onClick={() => setLimit(shown.length)} className="ml-3 text-[12px] font-semibold text-slate-400 hover:text-slate-200 hover:underline">Show all</button>
                  </td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
      {briefFor && <LeadBriefModal phone={briefFor} onClose={() => setBriefFor(null)} />}
      {docsFor && (() => {
        const a = items.find(x => x.phone === docsFor);
        return a ? <DocumentsModal app={a} onClose={closeDocs} canMask={canMask && !readOnly} onChanged={load} /> : null;
      })()}
    </div>
  );
};

/** Leads: everyone who has submitted their documents, newest first. */
const CHANCE: Record<'high' | 'medium' | 'low', { label: string; chip: string; bar: string }> = {
  high: { label: 'High', chip: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/50', bar: 'from-emerald-400 to-emerald-300' },
  medium: { label: 'Medium', chip: 'bg-amber-500/20 text-amber-200 border-amber-500/50', bar: 'from-amber-400 to-amber-300' },
  low: { label: 'Low', chip: 'bg-slate-700/40 text-slate-300 border-slate-600', bar: 'from-slate-500 to-slate-400' },
};

/**
 * Who to call today (12 Dec 2026): every call due by tonight from the call plan, the most likely
 * to apply first, with why in plain words. An order to call in, not a measured chance.
 */
const PILL: Record<'high' | 'medium' | 'low', string> = {
  high: 'bg-emerald-400 text-emerald-950',
  medium: 'bg-amber-400 text-amber-950',
  low: 'bg-slate-200 text-slate-800',
};

/**
 * The button that opens Who to call today in a popup (14 Dec 2026): the list is
 * hidden until asked for. It shows how many calls are due and the High, Medium
 * and Low counts, so the page still says at a glance whether there is work.
 */
const CallTodayLauncher: React.FC<{ onOpen: (phone: string) => void }> = ({ onOpen }) => {
  const [data, setData] = useState<CallToday | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => { fetchCallToday().then(setData).catch(() => setFailed(true)); }, []);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);
  if (failed) return null;
  const n = data?.calls.length ?? 0;
  return (
    <>
      <button onClick={() => setOpen(true)}
        className="group w-full text-left rounded-2xl overflow-hidden shadow-md transition-all hover:-translate-y-0.5 hover:shadow-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
        style={{ background: 'linear-gradient(120deg, #1e1b4b 0%, #312e81 55%, #3730a3 100%)' }}>
        <div className="relative px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 text-white">
          <span className="material-symbols-outlined absolute -right-3 -bottom-8 text-[110px] text-white/10 pointer-events-none select-none">call</span>
          <div className="flex items-center gap-2.5">
            <span className="h-9 w-9 rounded-lg flex items-center justify-center bg-emerald-400 text-indigo-950 group-hover:scale-105 transition-transform">
              <Icon name="phone_in_talk" className="text-[20px]" />
            </span>
            <div>
              <div className="text-[15px] font-semibold">Who to call today?
                <span className="ml-1.5 px-2 py-0.5 rounded-full bg-white/15 text-xs font-bold align-middle">{data ? n : '…'}</span></div>
              <div className="text-xs text-white/65">{data && n === 0 ? 'No calls due today' : 'Click to see the list, most likely to apply first'}</div>
            </div>
          </div>
          <div className="relative flex items-center gap-2 text-[11.5px]">
            {/* Solid colours here, so the three read at a glance on the dark strip; shown at 0 too. */}
            {data && (['high', 'medium', 'low'] as const).map(k => (
              <span key={k} className={`px-2.5 py-0.5 rounded-full font-bold shadow-sm ${PILL[k]}`}>{CHANCE[k].label} {data.counts[k]}</span>
            ))}
            <span className="h-7 px-2.5 rounded-lg bg-white/15 group-hover:bg-white/25 flex items-center gap-1 font-semibold transition-colors">
              Open<Icon name="open_in_new" className="text-[15px]" /></span>
          </div>
        </div>
      </button>
      {open && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-start justify-center p-3 sm:p-6 overflow-y-auto"
          onClick={() => setOpen(false)}>
          <div className="relative w-full max-w-5xl my-auto" onClick={e => e.stopPropagation()}>
            <button onClick={() => setOpen(false)} title="Close (Esc)"
              className="absolute top-3 right-3 z-10 h-8 w-8 rounded-full bg-white/15 hover:bg-white/25 text-white flex items-center justify-center">
              <Icon name="close" className="text-[18px]" /></button>
            <CallTodayBlock preload={data} onOpen={phone => { setOpen(false); onOpen(phone); }} />
          </div>
        </div>
      )}
    </>
  );
};

const CallTodayBlock: React.FC<{ onOpen: (phone: string) => void; preload?: CallToday | null }> = ({ onOpen, preload }) => {
  const [data, setData] = useState<CallToday | null>(preload ?? null);
  const [failed, setFailed] = useState(false);
  useEffect(() => { if (!preload) fetchCallToday().then(setData).catch(() => setFailed(true)); }, [preload]);
  const calls = data?.calls || [];
  const more = useShowMore(calls, 6);
  if (failed) return null;
  const top = Math.max(1, ...calls.map(c => c.points));
  return (
    <section className="rounded-2xl overflow-hidden shadow-md"
      style={{ background: 'linear-gradient(120deg, #1e1b4b 0%, #312e81 55%, #3730a3 100%)' }}>
      <div className="relative px-5 py-4 pr-14 flex flex-wrap items-center justify-between gap-3 text-white">
        <span className="material-symbols-outlined absolute -right-4 -bottom-10 text-[140px] text-white/10 pointer-events-none select-none">call</span>
        <div className="flex items-center gap-2.5">
          <span className="h-9 w-9 rounded-lg flex items-center justify-center bg-emerald-400 text-indigo-950">
            <Icon name="phone_in_talk" className="text-[20px]" />
          </span>
          <div>
            <h2 className="text-[15px] font-semibold">Who to call today
              <span className="ml-1.5 px-2 py-0.5 rounded-full bg-white/15 text-xs font-bold align-middle">{data ? calls.length : '…'}</span></h2>
            <p className="text-xs text-white/65">Most likely to apply first · from the call plan, overdue ones too</p>
          </div>
        </div>
        {data && calls.length > 0 && (
          <div className="relative flex gap-2 text-[11.5px]">
            {(['high', 'medium', 'low'] as const).map(k => (
              <span key={k} className={`px-2 py-0.5 rounded-full border ${CHANCE[k].chip}`}>{CHANCE[k].label} {data.counts[k]}</span>
            ))}
          </div>
        )}
      </div>
      {!data ? (
        <div className="px-5 pb-5"><div className="h-20 rounded-xl bg-white/5 animate-pulse" /></div>
      ) : calls.length === 0 ? (
        <div className="px-5 pb-5 text-sm text-white/70">No calls due today. New ones appear as leads stop answering on WhatsApp or ask for a call back.</div>
      ) : (
        <div className="px-4 pb-4">
          <ol className="grid grid-cols-1 lg:grid-cols-2 gap-2.5">
            {more.shown.map((c, i) => (
              <li key={c.phone} className="p-3.5 rounded-xl bg-slate-900 border border-slate-800 shadow-sm flex gap-3">
                <span className="h-7 w-7 shrink-0 rounded-full bg-indigo-950 text-indigo-200 text-[12px] font-bold flex items-center justify-center">{i + 1}</span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-semibold text-slate-100 truncate">{c.name || c.phone}</span>
                    <span className={`px-1.5 py-0.5 rounded-full border text-[10.5px] font-semibold ${CHANCE[c.chance].chip}`}>{CHANCE[c.chance].label}</span>
                    <span className={`text-[11px] ${c.overdue ? 'text-rose-300' : 'text-slate-400'}`}>
                      <Icon name="schedule" className="text-[13px] align-[-2px]" /> {c.overdue ? 'Due, ' : ''}{formatDateTime(c.call_at)}</span>
                  </div>
                  <div className="mt-1.5 h-1.5 rounded-full bg-slate-800 overflow-hidden">
                    <div className={`h-full rounded-full bg-gradient-to-r ${CHANCE[c.chance].bar}`} style={{ width: `${Math.max(6, (c.points / top) * 100)}%` }} />
                  </div>
                  {c.reasons.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {c.reasons.map(r => <span key={r} className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-[10.5px] text-slate-300">{r}</span>)}
                    </div>
                  )}
                  <div className="mt-1.5 text-[11.5px] text-slate-400 line-clamp-2"><b className="text-slate-300">Goal:</b> {c.goal} · {c.language}</div>
                  <div className="mt-2 flex gap-2 text-xs">
                    <a href={`tel:${c.phone}`} className="h-7 px-2.5 rounded-lg bg-emerald-600 text-white hover:opacity-90 flex items-center gap-1">
                      <Icon name="call" className="text-[15px]" />Call</a>
                    <button onClick={() => onOpen(c.phone)} className="h-7 px-2.5 rounded-lg border border-slate-800 text-slate-300 hover:bg-slate-950 flex items-center gap-1">
                      <Icon name="description" className="text-[15px]" />Application</button>
                    <a href={`#inbox/${c.phone.replace(/\D/g, '')}`} className="h-7 px-2.5 rounded-lg border border-slate-800 text-slate-300 hover:bg-slate-950 flex items-center gap-1">
                      <Icon name="chat" className="text-[15px]" />Chat</a>
                  </div>
                </div>
              </li>
            ))}
          </ol>
          {more.hidden > 0 && <ShowMoreButton hidden={more.hidden} open={more.open} onClick={more.toggle} noun={`more call${more.hidden === 1 ? '' : 's'}`} className="bg-white/10 border-white/20 text-white hover:bg-white/20" />}
        </div>
      )}
    </section>
  );
};

const LeadsBlock: React.FC<{ leads: Application[]; onOpen: (phone: string) => void }> = ({ leads, onOpen }) => {
  const more = useShowMore(leads, 6);
  return (
  <section className="rounded-2xl overflow-hidden shadow-md"
    style={{ background: 'linear-gradient(120deg, #0a3543 0%, #16435a 60%, #1d5a6e 100%)' }}>
    <div className="px-5 py-4 flex flex-wrap items-center justify-between gap-2 text-white">
      <div className="flex items-center gap-2.5">
        <span className="h-9 w-9 rounded-lg flex items-center justify-center" style={{ background: '#f9ab10', color: '#0a3543' }}>
          <Icon name="star" className="text-[20px]" />
        </span>
        <div>
          <h2 className="text-[15px] font-semibold">Leads <span className="ml-1 px-2 py-0.5 rounded-full bg-white/15 text-xs font-bold align-middle">{leads.length}</span></h2>
          <p className="text-xs text-white/65">People who have submitted their documents</p>
        </div>
      </div>
    </div>
    {leads.length === 0 ? (
      <div className="px-5 pb-5 text-sm text-white/70">No one has submitted their documents yet. The Campaign Insights plan lists who to call first.</div>
    ) : (
      <div className="px-4 pb-4 grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
        {more.shown.map(a => (
          <div key={a.phone} className="p-4 rounded-xl bg-slate-900 border border-slate-800 shadow-sm">
            <div className="flex items-start gap-3">
              <Avatar a={a} tone="bg-amber-950 text-amber-300" />
              <div className="min-w-0 flex-1">
                <div className="font-semibold text-slate-100 truncate">{a.name || a.phone}</div>
                <div className="text-xs font-mono text-slate-400">{a.phone}</div>
              </div>
              <span className={`shrink-0 px-2 py-0.5 rounded-full border text-[10.5px] font-semibold ${VERDICT_STYLE[a.verdict]}`}>{a.verdict}</span>
            </div>
            <div className="mt-3 flex items-center gap-1.5 text-xs text-slate-300">
              <Icon name="location_on" className="text-[15px] text-slate-500" />
              <span className="truncate">{[a.pincode, place(a)].filter(Boolean).join(' · ') || 'No PIN'}</span>
            </div>
            {branch(a) && (
              <div className="mt-1 flex items-center gap-1.5 text-xs text-sky-300">
                <Icon name="account_balance" className="text-[15px]" />
                <span className="truncate">{branch(a)}</span>
              </div>
            )}
            <div className="mt-1.5 flex flex-wrap gap-1.5"><ProgrammeChip a={a} />{a.near_dc && <NearDc a={a} />}</div>
            <div className="mt-1.5 flex flex-wrap gap-1.5 text-[11px]">
              <span className="px-2 py-0.5 rounded-full bg-slate-950 border border-slate-800 text-slate-300">{a.qualification || 'Education —'}</span>
              <span className="px-2 py-0.5 rounded-full bg-slate-950 border border-slate-800 text-slate-300">Docs {a.documents_count}/{a.documents_total}{a.required_documents_done ? ' ✓' : ''}</span>
              <span className="px-2 py-0.5 rounded-full bg-amber-950 text-amber-300">Submitted {formatDateTime(a.submitted_at)}</span>
            </div>
            <div className="mt-3 flex gap-2 text-xs">
              <button onClick={() => onOpen(a.phone)} className="h-8 px-3 rounded-lg border border-slate-800 text-slate-300 hover:bg-slate-950 flex items-center gap-1">
                <Icon name="visibility" className="text-[16px]" />Details</button>
              <a href={`#inbox/${a.phone.replace(/\D/g, '')}`} className="h-8 px-3 rounded-lg border border-slate-800 text-slate-300 hover:bg-slate-950 flex items-center gap-1">
                <Icon name="chat" className="text-[16px]" />Chat</a>
            </div>
          </div>
        ))}
      </div>
    )}
    {more.hidden > 0 && <div className="px-4 pb-4"><ShowMoreButton hidden={more.hidden} open={more.open} onClick={more.toggle} noun={`more lead${more.hidden === 1 ? '' : 's'}`} className="!mt-0 bg-white/10 border-white/20 text-white hover:bg-white/20" /></div>}
  </section>
  );
};

// The documents viewer (11 Dec 2026): one lead's uploaded files, opened from their row.
// Files come from DISHA's own database through the signed-in document link.
const fileSize = (b: number) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`);

const DocumentsModal: React.FC<{ app: Application; onClose: () => void; canMask?: boolean; onChanged?: () => void }> = ({ app, onClose, canMask = false, onChanged }) => {
  const docs = app.documents;
  // Masking an Aadhaar by hand (12 Dec 2026): the picture is shown with boxes drawn over it, then saved.
  const [masking, setMasking] = useState(false);
  // Bumped after a save, so the picture is fetched again (masked).
  const [version, setVersion] = useState(0);
  const [pick, setPick] = useState(() => docs.find(d => d.available)?.document_id ?? docs[0]?.document_id);
  const cur = docs.find(d => d.document_id === pick);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  const isImage = (t: string) => t.startsWith('image/');
  const pct = Math.round((app.documents_count / Math.max(app.documents_total, 1)) * 100);

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-3 sm:p-6" onClick={onClose}>
      <div className="w-full max-w-6xl h-[88vh] rounded-2xl border border-slate-800 bg-slate-950 shadow-2xl flex flex-col overflow-hidden"
        onClick={e => e.stopPropagation()}>
        <div className="relative px-5 py-4 border-b border-slate-800 bg-gradient-to-r from-sky-950/80 via-slate-950 to-violet-950/60">
          <div className="flex items-center gap-3">
            <Avatar a={app} />
            <div className="min-w-0 flex-1">
              <div className="text-base font-semibold text-slate-100 truncate">{app.name || 'No name'} <span className="text-slate-500 font-mono-code text-sm">…{app.phone.slice(-4)}</span></div>
              <div className="text-[12px] text-slate-400 flex items-center gap-1.5">
                <Icon name="lock" className="text-[14px] text-emerald-400" />Kept in DISHA's own database · {docs.length} file{docs.length === 1 ? '' : 's'}
                {app.submitted && <> · submitted {formatDateTime(app.submitted_at)}</>}
              </div>
            </div>
            <div className="hidden sm:flex items-center gap-2.5 mr-2">
              <div className="relative h-11 w-11">
                <svg viewBox="0 0 36 36" className="h-11 w-11 -rotate-90">
                  <circle cx="18" cy="18" r="15.5" fill="none" stroke="#1e293b" strokeWidth="4" />
                  <circle cx="18" cy="18" r="15.5" fill="none" stroke={app.required_documents_done ? '#34d399' : '#38bdf8'} strokeWidth="4"
                    strokeDasharray={`${pct * 0.974} 100`} strokeLinecap="round" />
                </svg>
                <span className="absolute inset-0 flex items-center justify-center text-[10.5px] font-bold text-slate-200">{pct}%</span>
              </div>
              <div className="text-[11.5px] text-slate-400 leading-tight">{app.documents_count}/{app.documents_total}<br />documents</div>
            </div>
            <button onClick={onClose} title="Close" className="h-9 w-9 rounded-lg border border-slate-800 text-slate-400 hover:text-slate-100 hover:bg-slate-900 flex items-center justify-center">
              <Icon name="close" className="text-[20px]" />
            </button>
          </div>
        </div>
        <div className="flex-1 min-h-0 grid md:grid-cols-[280px_1fr]">
          <ul className="border-b md:border-b-0 md:border-r border-slate-800 overflow-y-auto p-2.5 space-y-1.5 max-h-48 md:max-h-none">
            {docs.map(d => (
              <li key={d.document_id}>
                <button onClick={() => setPick(d.document_id)}
                  className={`w-full flex items-center gap-2.5 px-2.5 py-2 rounded-lg border text-left transition ${pick === d.document_id
                    ? 'border-sky-500 bg-sky-950/50' : 'border-slate-800 bg-slate-900 hover:border-slate-700'}`}>
                  <span className={`h-9 w-9 rounded-md flex items-center justify-center shrink-0 ${!d.available ? 'bg-rose-950 text-rose-300'
                    : d.content_type === 'application/pdf' ? 'bg-rose-950/60 text-rose-200' : 'bg-violet-950 text-violet-300'}`}>
                    <Icon name={!d.available ? 'cloud_off' : d.content_type === 'application/pdf' ? 'picture_as_pdf' : 'image'} className="text-[20px]" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-[13px] text-slate-200 truncate">{d.label}</span>
                    <span className={`block text-[11px] truncate ${d.available ? 'text-slate-500' : 'text-rose-300/80'}`}>
                      {d.available ? `${fileSize(d.size_bytes)} · ${formatDateTime(d.uploaded_at)}` : 'Removed with Google Drive'}
                    </span>
                    {d.available && d.needs_mask && (
                      <span className="inline-flex items-center gap-0.5 mt-0.5 px-1.5 rounded bg-amber-950 border border-amber-800/70 text-amber-300 text-[10px] font-semibold">
                        <Icon name="visibility" className="text-[12px]" />Number not masked</span>
                    )}
                    {d.masked_at && d.masked_by_auto && (
                      <span className="inline-flex items-center gap-0.5 mt-0.5 px-1.5 rounded bg-sky-950 border border-sky-800/70 text-sky-300 text-[10px] font-semibold">
                        <Icon name="auto_fix_high" className="text-[12px]" />Masked automatically, check</span>
                    )}
                    {d.masked_at && !d.masked_by_auto && (
                      <span className="inline-flex items-center gap-0.5 mt-0.5 px-1.5 rounded bg-emerald-950 border border-emerald-800/70 text-emerald-300 text-[10px] font-semibold">
                        <Icon name="visibility_off" className="text-[12px]" />Masked</span>
                    )}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <div className="min-h-0 flex flex-col">
            {cur && (
              <div className="flex items-center gap-2 px-4 py-2.5 border-b border-slate-800">
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-semibold text-slate-100 truncate">{cur.label}</div>
                  {cur.name && <div className="text-[11px] text-slate-500 truncate">{cur.name}</div>}
                </div>
                {cur.available && (cur.needs_mask || cur.masked_by_auto) && canMask && isImage(cur.content_type) && !masking && (
                  <button onClick={() => setMasking(true)}
                    className="h-8 px-3 rounded-lg bg-amber-500 text-[12px] text-slate-950 font-semibold hover:opacity-90 flex items-center gap-1">
                    <Icon name="ink_eraser" className="text-[16px]" />{cur.masked_by_auto ? 'Add a box' : 'Mask Aadhaar'}</button>
                )}
                {cur.available && cur.masked_by_auto && canMask && !masking && (
                  <button onClick={async () => {
                      try { await maskDocument(cur.document_id, []); onChanged?.(); }
                      catch (e: any) { alert(e?.message || 'Could not save.'); }
                    }}
                    title="The black box hides the first eight digits of the number"
                    className="h-8 px-3 rounded-lg bg-emerald-600 text-[12px] text-white font-semibold hover:opacity-90 flex items-center gap-1">
                    <Icon name="task_alt" className="text-[16px]" />Looks right</button>
                )}
                {cur.available && (
                  <>
                    <a href={documentUrl(cur.document_id)} target="_blank" rel="noreferrer"
                      className="h-8 px-3 rounded-lg border border-slate-800 text-[12px] text-slate-300 hover:bg-slate-900 flex items-center gap-1">
                      <Icon name="open_in_new" className="text-[16px]" />Open</a>
                    <a href={`${documentUrl(cur.document_id)}?download=true`}
                      className="h-8 px-3 rounded-lg bg-sky-600 text-[12px] text-white hover:opacity-90 flex items-center gap-1">
                      <Icon name="download" className="text-[16px]" />Download</a>
                  </>
                )}
              </div>
            )}
            <div className="flex-1 min-h-0 bg-[radial-gradient(circle_at_center,#0f172a,#020617)] flex items-center justify-center p-3">
              {!cur ? null : !cur.available ? (
                <div className="text-center max-w-sm">
                  <Icon name="cloud_off" className="text-[44px] text-rose-400" />
                  <div className="text-sm font-semibold text-slate-200 mt-2">This file is no longer anywhere</div>
                  <div className="text-[12.5px] text-slate-400 mt-1">Its only copy was in Google Drive and was removed there. Ask them on WhatsApp to upload it again.</div>
                </div>
              ) : isImage(cur.content_type) && masking ? (
                <MaskEditor key={cur.document_id} src={`${documentUrl(cur.document_id)}?v=${version}`}
                  onCancel={() => setMasking(false)}
                  onSave={async boxes => {
                    await maskDocument(cur.document_id, boxes);
                    setMasking(false); setVersion(v => v + 1); onChanged?.();
                  }} />
              ) : isImage(cur.content_type) ? (
                <img key={`${cur.document_id}-${version}`} src={`${documentUrl(cur.document_id)}?v=${version}`} alt={cur.label}
                  className="max-h-full max-w-full object-contain rounded-lg shadow-xl" />
              ) : cur.content_type === 'application/pdf' ? (
                <iframe key={cur.document_id} src={documentUrl(cur.document_id)} title={cur.label}
                  className="w-full h-full rounded-lg bg-white" />
              ) : (
                <a href={`${documentUrl(cur.document_id)}?download=true`} className="text-sky-300 hover:underline text-sm">Download to open this file</a>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

/**
 * Drag boxes over the Aadhaar number (the first eight digits), then save: the server blacks them
 * out and keeps only the masked picture (12 Dec 2026). Boxes are kept as fractions of the picture.
 */
const MaskEditor: React.FC<{ src: string; onCancel: () => void; onSave: (boxes: MaskBox[]) => Promise<void> }> = ({ src, onCancel, onSave }) => {
  const img = useRef<HTMLImageElement>(null);
  const [boxes, setBoxes] = useState<MaskBox[]>([]);
  const [drag, setDrag] = useState<{ x0: number; y0: number; box: MaskBox } | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const at = (e: React.PointerEvent) => {
    const r = img.current!.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) };
  };
  const down = (e: React.PointerEvent) => {
    e.preventDefault();
    (e.target as Element).setPointerCapture(e.pointerId);
    const p = at(e);
    setDrag({ x0: p.x, y0: p.y, box: { x: p.x, y: p.y, w: 0, h: 0 } });
  };
  const move = (e: React.PointerEvent) => {
    if (!drag) return;
    const p = at(e);
    setDrag({ ...drag, box: { x: Math.min(drag.x0, p.x), y: Math.min(drag.y0, p.y), w: Math.abs(p.x - drag.x0), h: Math.abs(p.y - drag.y0) } });
  };
  const up = () => {
    if (drag && drag.box.w > 0.01 && drag.box.h > 0.01) setBoxes(b => [...b, drag.box].slice(0, 10));
    setDrag(null);
  };
  const save = async () => {
    setSaving(true); setError(null);
    try { await onSave(boxes.map(b => ({ ...b, x: Math.min(b.x, 0.999), y: Math.min(b.y, 0.999) }))); }
    catch (e) { setError((e as Error).message); }
    finally { setSaving(false); }
  };
  const shown = drag ? [...boxes, drag.box] : boxes;
  return (
    <div className="w-full h-full flex flex-col gap-2 min-h-0">
      <div className="flex flex-wrap items-center gap-2 text-[12px] text-amber-200 bg-amber-950/60 border border-amber-800/60 rounded-lg px-3 py-2">
        <Icon name="ink_eraser" className="text-[18px] text-amber-300" />
        <span className="flex-1 min-w-[200px]">Drag a box over the <b>first eight digits</b> of the Aadhaar number (on the front and back if both show it). Saving keeps only the masked picture.</span>
        <button onClick={() => setBoxes(b => b.slice(0, -1))} disabled={!boxes.length || saving}
          className="h-7 px-2.5 rounded-lg border border-amber-800 text-amber-200 disabled:opacity-40">Undo box</button>
        <button onClick={onCancel} disabled={saving} className="h-7 px-2.5 rounded-lg text-slate-300 hover:text-white">Cancel</button>
        <button onClick={save} disabled={!boxes.length || saving}
          className="h-7 px-3 rounded-lg bg-amber-500 text-slate-950 font-semibold disabled:opacity-40">{saving ? 'Saving…' : 'Save masked'}</button>
        {error && <span className="w-full text-rose-300">{error}</span>}
      </div>
      <div className="flex-1 min-h-0 flex items-center justify-center">
        <div className="relative inline-block max-h-full select-none touch-none cursor-crosshair"
          onPointerDown={down} onPointerMove={move} onPointerUp={up}>
          <img ref={img} src={src} alt="Aadhaar" draggable={false} className="max-h-[70vh] max-w-full object-contain rounded-lg shadow-xl" />
          {shown.map((b, i) => (
            <div key={i} className="absolute bg-black/90 ring-2 ring-amber-400 pointer-events-none"
              style={{ left: `${b.x * 100}%`, top: `${b.y * 100}%`, width: `${b.w * 100}%`, height: `${b.h * 100}%` }} />
          ))}
        </div>
      </div>
    </div>
  );
};

const Field: React.FC<{ icon: string; label: string; value: React.ReactNode }> = ({ icon, label, value }) => (
  <div className="flex gap-2.5 min-w-0">
    <Icon name={icon} className="text-[18px] text-slate-500 mt-0.5" />
    <div className="min-w-0">
      <div className="text-[11px] uppercase tracking-wider text-slate-500">{label}</div>
      <div className="text-sm text-slate-200 mt-0.5 break-words">{value || '—'}</div>
    </div>
  </div>
);

const ApplicationDetails: React.FC<{
  app: Application; readOnly?: boolean; onChanged: () => void; focusComment?: boolean; onFocused?: () => void;
}> = ({ app, readOnly, onChanged, focusComment, onFocused }) => {
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const box = React.useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!focusComment) return;
    box.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    box.current?.focus();
    onFocused?.();
  }, [focusComment]);

  const add = async () => {
    if (!draft.trim()) return;
    setSaving(true);
    // The box empties and keeps focus, ready for the next comment.
    try {
      const saved = await addApplicationComment(app.phone, draft.trim());
      setSetFromNote(saved.applied ? { commentId: saved.comment_id, label: saved.applied.label, phrase: saved.applied.phrase,
                                       also: saved.applied.also || [], undone: false } : null);
      setDraft(''); onChanged(); box.current?.focus();
    }
    catch (e: any) { alert(e.message); }
    finally { setSaving(false); }
  };
  // A comment's suggested disposition (3 Dec 2026): Apply records it; Ignore hides it, in this browser.
  const IGNORED = 'disha-ignored-comment-suggestions';
  const [ignored, setIgnored] = useState<string[]>(() => {
    try { return JSON.parse(localStorage.getItem(IGNORED) || '[]'); } catch { return []; }
  });
  const [applying, setApplying] = useState<string | null>(null);
  // The disposition the last saved comment set (12 Dec 2026: set at once from the comment's words),
  // with Undo and the other readings of the note for a click.
  const [setFromNote, setSetFromNote] = useState<{ commentId: string; label: string; phrase: string | null;
    also: CommentSuggestion[]; undone: boolean } | null>(null);
  const [chips, setChips] = useState<NoteChip[]>([]);
  useEffect(() => { if (!readOnly) fetchNoteChips().then(setChips).catch(() => setChips([])); }, [readOnly]);
  const useChip = (c: NoteChip) => {
    setDraft(d => (d.trim() ? `${d.trim().replace(/[.,]$/, '')}, ${c.text}` : c.text));
    box.current?.focus();
  };
  const undo = async (commentId: string) => {
    setApplying(commentId);
    try {
      await undoCommentDisposition(commentId);
      setSetFromNote(s => (s && s.commentId === commentId ? { ...s, undone: true, also: [] } : s));
      onChanged();
    } catch (e: any) { alert(e.message); }
    finally { setApplying(null); }
  };
  const useInstead = async (commentId: string, s: CommentSuggestion) => {
    setApplying(commentId);
    try {
      await applyCommentSuggestion(app.phone, commentId, s);
      setSetFromNote(f => (f ? { ...f, label: s.label, phrase: s.phrase, also: [], undone: false } : f));
      onChanged();
    } catch (e: any) { alert(e.message); }
    finally { setApplying(null); }
  };
  const ignore = (id: string) => {
    const next = [...ignored, id].slice(-200);
    setIgnored(next);
    try { localStorage.setItem(IGNORED, JSON.stringify(next)); } catch { /* a convenience only */ }
  };
  const applySuggestion = async (c: (typeof app.comments)[number]) => {
    if (!c.suggestion) return;
    setApplying(c.comment_id);
    try { await applyCommentSuggestion(app.phone, c.comment_id, c.suggestion); onChanged(); }
    catch (e: any) { alert(e.message); }
    finally { setApplying(null); }
  };
  const drop = async (id: string) => {
    if (!confirm('Delete this comment?')) return;
    try { await deleteApplicationComment(id); onChanged(); } catch (e: any) { alert(e.message); }
  };

  return (
    <div className="grid gap-4 pt-2 lg:grid-cols-[1.2fr_1fr]">
      <div className="space-y-4 min-w-0">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 p-4 rounded-xl border border-slate-800 bg-slate-900">
          <Field icon="pin_drop" label="PIN code" value={app.pincode && [app.pincode, app.tehsil, app.district, app.state].filter(Boolean).join(' · ')} />
          <Field icon="account_balance" label="Nearest SBI branch" value={branch(app)} />
          <Field icon="near_me" label="Nearest target PIN" value={app.place && `${app.place}${app.distance_km ? ` · ${app.distance_km} km away` : ''}`} />
          <Field icon="school" label="Qualification" value={app.qualification} />
          <Field icon="payments" label="Can invest ₹5 lakh" value={yesNo(app.can_invest)} />
          <Field icon="campaign" label="Campaign" value={app.source?.campaign} />
          <Field icon="storefront" label="Business" value={app.source && [app.source.business_name, app.source.category, app.source.district].filter(Boolean).join(' · ')} />
          <Field icon="play_circle" label="Started" value={formatDateTime(app.started_at)} />
          <Field icon="forum" label="Last message" value={formatDateTime(app.last_message_at)} />
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <a href={`#inbox/${app.phone.replace(/\D/g, '')}`} className="h-9 px-3.5 rounded-lg bg-sky-600 text-white hover:opacity-90 flex items-center gap-1.5">
            <Icon name="chat" className="text-[18px]" />Open chat in Inbox</a>
        </div>
        <div>
          <div className="text-xs font-semibold text-slate-400 mb-2">Documents ({app.documents_count}/{app.documents_total})</div>
          {app.documents.length ? (
            <ul className="grid sm:grid-cols-2 gap-2">
              {app.documents.map(d => (
                <li key={d.document_id}>
                  {d.available ? (
                    <a href={documentUrl(d.document_id)} target="_blank" rel="noreferrer"
                      className="flex items-center gap-2.5 px-3 py-2 rounded-lg bg-slate-900 border border-slate-800 hover:border-sky-500">
                      <Icon name="description" className="text-[20px] text-sky-300" />
                      <span className="min-w-0 flex-1">
                        <span className="block text-sm text-slate-200 truncate">{d.label}</span>
                        {d.name && <span className="block text-[11px] text-slate-500 truncate">{d.name}</span>}
                      </span>
                      <Icon name="open_in_new" className="text-[16px] text-slate-500" />
                    </a>
                  ) : (
                    <div className="flex items-center gap-2.5 px-3 py-2 rounded-lg bg-slate-900/60 border border-rose-900/50" title="Its only copy was in Google Drive and was removed there">
                      <Icon name="cloud_off" className="text-[20px] text-rose-400" />
                      <span className="min-w-0 flex-1">
                        <span className="block text-sm text-slate-300 truncate">{d.label}</span>
                        <span className="block text-[11px] text-rose-300/80 truncate">Removed with Google Drive: ask them to upload again</span>
                      </span>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          ) : <div className="text-sm text-slate-500">No documents uploaded yet.</div>}
        </div>
      </div>

      <div className="min-w-0">
        <div className="text-xs font-semibold text-slate-400 mb-2">
          Comment history {app.comments.length > 0 && <span className="text-slate-500 font-normal">({app.comments.length}, oldest first)</span>}
        </div>
        <ol className="space-y-2">
          {app.comments.map((c, i) => (
            <li key={c.comment_id} className="flex gap-2.5 px-3 py-2.5 rounded-lg bg-slate-900 border border-slate-800 text-sm">
              <span className="shrink-0 h-6 w-6 rounded-full bg-sky-950 text-sky-300 text-[11px] flex items-center justify-center font-semibold">{i + 1}</span>
              <div className="flex-1 min-w-0">
                <div className="flex justify-between gap-2 text-[11px]">
                  <span><span className="text-slate-300 font-semibold">{c.author}</span>
                    <span className="text-slate-500"> · {formatDateTime(c.created_at)}</span></span>
                  {!readOnly && <button onClick={() => drop(c.comment_id)} className="text-slate-500 hover:text-rose-300" title="Delete comment">
                    <Icon name="delete" className="text-[16px]" /></button>}
                </div>
                <div className="text-slate-200 whitespace-pre-wrap mt-0.5">{c.body}</div>
                {c.applied && (
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                    <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border ${c.undone
                      ? 'border-slate-700 text-slate-500 line-through' : 'border-emerald-800/70 bg-emerald-950/50 text-emerald-300'}`}>
                      <Icon name="label" className="text-[13px]" />{c.applied.label}</span>
                    {c.undone && <span className="text-slate-500">Undone</span>}
                    {c.can_undo && !readOnly && (
                      <button onClick={() => undo(c.comment_id)} disabled={applying === c.comment_id}
                        className="inline-flex items-center gap-0.5 text-slate-400 hover:text-amber-300 disabled:opacity-50"
                        title="Put back the disposition the lead had before this note">
                        <Icon name="undo" className="text-[14px]" />Undo</button>
                    )}
                  </div>
                )}
                {c.suggestion && !readOnly && !ignored.includes(c.comment_id) && (
                  <div className="mt-2 rounded-lg border border-violet-800/70 bg-gradient-to-r from-violet-950/70 to-slate-900 px-2.5 py-2 flex flex-wrap items-center gap-2">
                    <Icon name="auto_awesome" className="text-[17px] text-violet-300" />
                    <span className="text-[12px] text-slate-300 flex-1 min-w-[160px]">
                      Sounds like <b className="text-violet-200">{c.suggestion.label}</b>
                      {c.suggestion.phrase && <span className="text-slate-500"> (from “{c.suggestion.phrase}”)</span>}
                      {c.suggestion.at && <span className="text-slate-400"> · {formatDateTime(c.suggestion.at)}</span>}
                    </span>
                    <button onClick={() => applySuggestion(c)} disabled={applying === c.comment_id}
                      className="h-7 px-3 rounded-lg bg-violet-600 hover:bg-violet-500 text-white text-[12px] font-semibold disabled:opacity-50 inline-flex items-center gap-1">
                      <Icon name="check" className="text-[15px]" />{applying === c.comment_id ? 'Applying…' : 'Apply'}
                    </button>
                    <button onClick={() => ignore(c.comment_id)} className="h-7 px-2.5 rounded-lg text-[12px] text-slate-400 hover:text-slate-200">Ignore</button>
                  </div>
                )}
              </div>
            </li>
          ))}
          {!app.comments.length && <li className="text-sm text-slate-500">No comments yet.</li>}
        </ol>
        {setFromNote && (
          <div className={`mt-2 rounded-lg border px-2.5 py-2 text-[12px] text-slate-300 ${setFromNote.undone
            ? 'border-slate-700 bg-slate-900' : 'border-emerald-800/70 bg-gradient-to-r from-emerald-950/70 to-slate-900'}`}>
            <div className="flex items-center gap-2">
              <Icon name={setFromNote.undone ? 'undo' : 'task_alt'} className={`text-[17px] ${setFromNote.undone ? 'text-slate-400' : 'text-emerald-300'}`} />
              <span className="flex-1">
                {setFromNote.undone
                  ? <>Undone: the disposition before this note is back. Messages already sent stay sent.</>
                  : <>Disposition set to <b className="text-emerald-200">{setFromNote.label}</b>
                      {setFromNote.phrase && <span className="text-slate-500"> (from “{setFromNote.phrase}”)</span>}.</>}
              </span>
              {!setFromNote.undone && (
                <button onClick={() => undo(setFromNote.commentId)} disabled={applying === setFromNote.commentId}
                  className="h-7 px-2.5 rounded-lg border border-slate-700 text-[12px] text-slate-200 hover:border-amber-500 hover:text-amber-200 inline-flex items-center gap-1 disabled:opacity-50">
                  <Icon name="undo" className="text-[15px]" />Undo</button>
              )}
              <button onClick={() => setSetFromNote(null)} className="text-slate-500 hover:text-slate-200" title="Dismiss">
                <Icon name="close" className="text-[16px]" /></button>
            </div>
            {!setFromNote.undone && setFromNote.also.length > 0 && (
              <div className="mt-1.5 pl-6 flex flex-wrap items-center gap-1.5">
                <span className="text-slate-500">The note also reads as:</span>
                {setFromNote.also.map(a => (
                  <button key={a.key} onClick={() => useInstead(setFromNote.commentId, a)} disabled={applying === setFromNote.commentId}
                    className="h-6 px-2 rounded-full border border-violet-800/70 bg-violet-950/50 text-violet-200 hover:bg-violet-900/60 text-[11.5px] disabled:opacity-50"
                    title={a.phrase ? `From “${a.phrase}”` : undefined}>Use “{a.label}”</button>
                ))}
              </div>
            )}
          </div>
        )}
        {!readOnly && (
          <div className="mt-2.5 rounded-lg border border-slate-800 bg-slate-900 p-2 focus-within:border-sky-500">
            {chips.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pb-2 mb-1 border-b border-slate-800/80" aria-label="Quick notes">
                {chips.map(c => (
                  <button key={c.label} type="button" onClick={() => useChip(c)} title={c.text}
                    className="h-6 px-2 rounded-full bg-slate-800 hover:bg-sky-900/60 border border-slate-700 hover:border-sky-600 text-[11.5px] text-slate-300 hover:text-sky-100 transition-colors">
                    {c.label}</button>
                ))}
              </div>
            )}
            <textarea ref={box} value={draft} onChange={e => setDraft(e.target.value)} rows={2} maxLength={2000}
              onKeyDown={e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) add(); }}
              placeholder={app.comments.length ? 'Add another comment, e.g. what happened on the call (Ctrl+Enter to save)'
                : 'Add a comment for the team (the applicant does not see it)'}
              className="w-full px-1.5 py-1 bg-transparent text-sm text-slate-200 outline-none resize-none" />
            <div className="flex justify-end">
              <button onClick={add} disabled={saving || !draft.trim()}
                className="h-8 px-4 rounded-lg bg-emerald-500 hover:opacity-90 text-white text-sm font-semibold disabled:opacity-40">
                {saving ? 'Saving…' : app.comments.length ? 'Add another' : 'Add comment'}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

/**
 * One lead on one page (19 Nov 2026, Kavya's Summary button): what happened in the chat,
 * everything they told us, and a warm, polite call script for where they are now.
 */
const LeadBriefModal: React.FC<{ phone: string; onClose: () => void }> = ({ phone, onClose }) => {
  const [b, setB] = useState<LeadBrief | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    fetchLeadBrief(phone).then(r => alive && setB(r)).catch(e => alive && setError(e.message));
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', esc);
    return () => { alive = false; window.removeEventListener('keydown', esc); };
  }, [phone, onClose]);
  const digits = phone.replace(/\D/g, '');
  const esaf = b?.programme === 'esaf';
  return (
    <div className="fixed inset-0 z-50 bg-slate-950/80 flex items-start justify-center p-3 sm:p-6 overflow-y-auto" onClick={onClose}>
      <div className="w-full max-w-3xl rounded-2xl overflow-hidden border border-slate-800 bg-slate-900 shadow-2xl" onClick={e => e.stopPropagation()}>
        <div className="px-5 py-4 text-white" style={{ background: esaf ? 'linear-gradient(120deg, #3b0764 0%, #6d28d9 60%, #8b5cf6 100%)'
          : 'linear-gradient(120deg, #0a3543 0%, #16435a 60%, #1d5a6e 100%)' }}>
          <div className="flex items-start gap-3">
            <span className="h-10 w-10 rounded-xl bg-white/15 flex items-center justify-center shrink-0"><Icon name="summarize" className="text-[22px]" /></span>
            <div className="min-w-0 flex-1">
              <div className="text-[17px] font-semibold leading-tight truncate">{b?.name || phone}</div>
              <div className="text-[12px] text-white/75 mt-0.5">{phone}{b ? ` · ${esaf ? 'Interested in ESAF' : 'For SBI'}` : ''}{b?.headline ? ` · ${b.headline}` : ''}</div>
            </div>
            <button onClick={onClose} title="Close" className="h-8 w-8 rounded-full bg-white/15 hover:bg-white/25 flex items-center justify-center"><Icon name="close" className="text-[18px]" /></button>
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <a href={`#inbox/${digits}`} onClick={onClose} className="h-8 px-3 rounded-lg bg-white/15 hover:bg-white/25 text-white text-[12.5px] font-semibold flex items-center gap-1"><Icon name="chat" className="text-[16px]" />Open chat</a>
          </div>
        </div>
        {error ? <div className="p-5 text-sm text-rose-300">{error}</div> : !b ? (
          <div className="p-8 text-center text-sm text-slate-500"><Icon name="progress_activity" className="animate-spin text-[22px] block mx-auto mb-1" />Loading…</div>
        ) : (
          <div className="p-5 space-y-5">
            {b.in_short && (
              <div className="rounded-xl border border-sky-800/50 bg-sky-950 p-3.5 text-[13.5px] leading-relaxed text-slate-100">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-sky-300 mb-1">In short</div>{b.in_short}
              </div>
            )}
            <section>
              <h3 className="text-[13px] font-semibold text-slate-100 mb-2 flex items-center gap-1.5"><Icon name="badge" className="text-[17px] text-sky-300" />What we know</h3>
              <div className="grid sm:grid-cols-2 gap-2">
                {b.facts.map(f => (
                  <div key={f.label} className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2">
                    <div className="text-[10.5px] uppercase tracking-wider text-slate-500">{f.label}</div>
                    <div className="text-[13px] text-slate-200 mt-0.5">{f.value}</div>
                  </div>
                ))}
              </div>
            </section>
            {b.story.length > 0 && (
              <section>
                <h3 className="text-[13px] font-semibold text-slate-100 mb-2 flex items-center gap-1.5"><Icon name="forum" className="text-[17px] text-sky-300" />What happened in the chat</h3>
                <ol className="space-y-1.5 border-l-2 border-slate-800 pl-3">
                  {b.story.map((line, i) => <li key={i} className="text-[13px] text-slate-300 leading-snug">{line}</li>)}
                </ol>
              </section>
            )}
            {b.their_questions.length > 0 && (
              <section className="rounded-xl border border-amber-800/50 bg-amber-950 p-3.5">
                <h3 className="text-[13px] font-semibold text-amber-300 mb-1.5 flex items-center gap-1.5"><Icon name="help" className="text-[17px]" />Their questions to answer</h3>
                <ul className="space-y-1">{b.their_questions.map(q => <li key={q} className="text-[13px] text-slate-100">“{q}”</li>)}</ul>
              </section>
            )}
            <section>
              <h3 className="text-[13px] font-semibold text-slate-100 mb-2 flex items-center gap-1.5"><Icon name="record_voice_over" className="text-[17px] text-emerald-300" />Call script</h3>
              <div className="space-y-2.5">
                {b.script.map((part, i) => (
                  <div key={part.title} className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5">
                    <div className="flex items-center gap-2 text-[13px] font-semibold text-slate-100">
                      <span className="h-6 w-6 rounded-full bg-emerald-500/15 text-emerald-300 flex items-center justify-center text-[11px] font-bold">{i + 1}</span>
                      <Icon name={part.icon} className="text-[17px] text-emerald-300" />{part.title}
                    </div>
                    <ul className="mt-2 space-y-1.5 pl-1">
                      {part.lines.map((line, j) => <li key={j} className="text-[13px] leading-relaxed text-slate-200 flex gap-2"><span className="text-emerald-400 mt-0.5">•</span><span>{line}</span></li>)}
                    </ul>
                  </div>
                ))}
              </div>
            </section>
            <section className="rounded-xl border border-rose-800/50 bg-rose-950 p-3.5">
              <h3 className="text-[13px] font-semibold text-rose-300 mb-1.5 flex items-center gap-1.5"><Icon name="do_not_disturb_on" className="text-[17px]" />Please avoid</h3>
              <ul className="space-y-1">{b.avoid.map(t => <li key={t} className="text-[12.5px] text-slate-200">{t}</li>)}</ul>
            </section>
            {b.comments.length > 0 && (
              <section>
                <h3 className="text-[13px] font-semibold text-slate-100 mb-2 flex items-center gap-1.5"><Icon name="comment" className="text-[17px] text-sky-300" />Comments</h3>
                <ul className="space-y-1.5">{b.comments.map(c => (
                  <li key={c.comment_id} className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-[13px] text-slate-200">
                    {c.body}<div className="text-[11px] text-slate-500 mt-0.5">{formatDateTime(c.created_at)} · {c.author}</div>
                  </li>))}
                </ul>
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
