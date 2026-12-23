import React, { useCallback, useEffect, useState } from 'react';
import {
  fetchLearningTimeline, type LearnFamily, type LearnImpact, type LearnItem, type LearnKpis, type LearningTimeline,
} from '../api/agents';
import { formatDateTime } from '../utils/datetime';

/**
 * "Agent ne kya seekha" (the user, 23 Dec 2026): each agent's learning as a timeline.
 * Every lesson, rule, reminder version or timing, FAQ link and learned answer, in force,
 * undone or dismissed (greyed); opened, the correction it came from (before → after),
 * who proposed and accepted it and when, the golden set's result, the agent's KPIs before
 * and after, and how often it was used since. Lives on the Agent quality page, inside its
 * `.aq` palette (agent and status colours tuned for both themes).
 */

const Icon: React.FC<{ name: string; className?: string; style?: React.CSSProperties }> = ({ name, className = '', style }) =>
  <span className={`material-symbols-outlined ${className}`} style={style}>{name}</span>;
const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`);
const ago = (iso: string | null | undefined) => {
  if (!iso) return '';
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  return m < 60 ? `${m} min pehle` : m < 1440 ? `${Math.round(m / 60)} h pehle` : `${Math.round(m / 1440)} din pehle`;
};

// One colour per kind of learning (the dot on the line, the chip), always with an icon and a word.
const FAMILY: Record<LearnFamily, { label: string; icon: string; color: string; tint: string }> = {
  lesson: { label: 'Lesson', icon: 'school', color: 'var(--ag-1, #3987e5)', tint: 'bg-sky-950 text-sky-300' },
  rule: { label: 'Rule', icon: 'rule', color: 'var(--ag-4, #c98500)', tint: 'bg-amber-950 text-amber-300' },
  variant: { label: 'Version', icon: 'auto_awesome', color: 'var(--ag-5, #d55181)', tint: 'bg-fuchsia-950 text-fuchsia-300' },
  timing: { label: 'Timing', icon: 'schedule', color: 'var(--ag-2, #d95926)', tint: 'bg-orange-950 text-orange-300' },
  faq: { label: 'FAQ', icon: 'quiz', color: 'var(--ag-3, #199e70)', tint: 'bg-teal-950 text-teal-300' },
  other: { label: 'Change', icon: 'tune', color: 'var(--st-wait, #64748b)', tint: 'bg-slate-800 text-slate-300' },
};
const STATUS: Record<LearnItem['status'], { label: string; icon: string; pill: string }> = {
  in_force: { label: 'In force · Lagu hai', icon: 'verified', pill: 'bg-emerald-950 text-emerald-300' },
  undone: { label: 'Undone · Wapas liya', icon: 'undo', pill: 'bg-rose-950 text-rose-300' },
  dismissed: { label: 'Dismissed · Chhod diya', icon: 'block', pill: 'bg-slate-800 text-slate-400' },
};
const AGENT_COLOR: Record<string, string> = {
  template_writer: 'var(--ag-1, #3987e5)', business_agent: 'var(--ag-2, #d95926)', bot_reply_disposition: 'var(--ag-4, #c98500)',
  bot_faq: 'var(--ag-3, #199e70)', bot_nudges: 'var(--ag-5, #d55181)', claude_answers: 'var(--ag-1, #3987e5)',
};
const WINDOWS = [7, 14, 30];
const PAGE = 30;

/** Word by word: what was struck out (red) and what came in (green). */
const Diff: React.FC<{ before: string; after: string }> = ({ before, after }) => {
  const split = (t: string) => t.split(/(\s+|[,.!?;:।])/).filter(x => x !== '');
  const a = split(before), b = split(after);
  const n = a.length, m = b.length;
  const dp: number[][] = Array.from({ length: n + 1 }, () => Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const out: React.ReactNode[] = [];
  let i = 0, j = 0, k = 0;
  const del = (t: string) => <del key={k++} className="rounded px-0.5 bg-rose-950 text-rose-300">{t}</del>;
  const ins = (t: string) => <ins key={k++} className="rounded px-0.5 bg-emerald-950 text-emerald-300 no-underline">{t}</ins>;
  while (i < n && j < m) {
    if (a[i] === b[j]) { out.push(<span key={k++}>{a[i]}</span>); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) out.push(del(a[i++]));
    else out.push(ins(b[j++]));
  }
  while (i < n) out.push(del(a[i++]));
  while (j < m) out.push(ins(b[j++]));
  return <div className="whitespace-pre-wrap text-[13px] text-slate-200 leading-relaxed">{out}</div>;
};

/** Before and after, one metric: two bars on a 0–100% scale and an arrow coloured by whether it got better. */
const MetricBars: React.FC<{ label: string; before: number | null; after: number | null; lowerIsBetter?: boolean;
  direction?: 'better' | 'worse' | 'same' | null }> = ({ label, before, after, lowerIsBetter, direction }) => {
  const tone = direction === 'better' ? 'var(--st-good, #34d399)' : direction === 'worse' ? 'var(--st-bad, #fb7185)' : 'var(--ink-2, #94a3b8)';
  const up = before != null && after != null && after > before;
  const bar = (v: number | null, color: string) => (
    <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
      <div className="h-full rounded-full" style={{ width: `${Math.max(2, Math.min(100, (v ?? 0) * 100))}%`, background: color, transition: 'width .6s ease' }} />
    </div>
  );
  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between text-[11px] text-slate-400 mb-1">
        <span>{label}{lowerIsBetter ? ' (kam behtar)' : ''}</span>
        {direction && (
          <span className="inline-flex items-center gap-0.5 font-semibold" style={{ color: tone }}>
            <Icon name={direction === 'same' ? 'trending_flat' : up ? 'trending_up' : 'trending_down'} className="text-[15px]" />
            {before != null && after != null ? `${after - before > 0 ? '+' : ''}${Math.round((after - before) * 100)} pts` : ''}
          </span>
        )}
      </div>
      <div className="grid grid-cols-[42px_1fr_38px] items-center gap-1.5 text-[10.5px] text-slate-500">
        <span>Pehle</span>{bar(before, 'var(--st-wait, #64748b)')}<span className="text-right text-slate-300">{pct(before)}</span>
        <span>Baad</span>{bar(after, tone)}<span className="text-right text-slate-100 font-semibold">{pct(after)}</span>
      </div>
    </div>
  );
};

const Kpis: React.FC<{ k: LearnKpis; side: string }> = ({ k, side }) => (
  <span className="text-slate-400"><b className="text-slate-200">{k.runs}</b> runs {side}</span>
);

const ImpactPanel: React.FC<{ x: LearnImpact }> = ({ x }) => (
  <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3">
    <div className="flex flex-wrap items-center gap-2 text-[11.5px] mb-2">
      <span className="inline-flex items-center gap-1 font-semibold text-slate-200">
        <span className="h-2 w-2 rounded-full" style={{ background: AGENT_COLOR[x.agent] || 'var(--ag-1)' }} />{x.agent_label}
      </span>
      <span className="text-slate-500">· {x.window_days} din pehle vs {x.after_days} din baad</span>
      <span className="ml-auto flex gap-3"><Kpis k={x.before} side="pehle" /><Kpis k={x.after} side="baad" /></span>
    </div>
    {x.too_little_data ? (
      <div className="flex items-center gap-2 text-[12px] text-amber-300">
        <Icon name="hourglass_empty" className="text-[16px]" />
        Too little data abhi: each side needs at least {x.min_runs} runs to compare (pehle {x.before.runs}, baad {x.after.runs}).
      </div>
    ) : (
      <div className="grid gap-3 sm:grid-cols-3">
        <MetricBars label="Kept as it was" before={x.before.acceptance_rate} after={x.after.acceptance_rate} direction={x.delta?.acceptance_rate?.direction} />
        <MetricBars label="Edit ratio" before={x.before.avg_edit_ratio} after={x.after.avg_edit_ratio} lowerIsBetter direction={x.delta?.avg_edit_ratio?.direction} />
        <MetricBars label="Completed" before={x.before.completion_rate} after={x.after.completion_rate} direction={x.delta?.completion_rate?.direction} />
      </div>
    )}
  </div>
);

/** The one-line verdict on a closed item: the acceptance arrow of its first agent, if there is enough data. */
const Verdict: React.FC<{ it: LearnItem }> = ({ it }) => {
  const x = it.impact[0];
  if (!x) return null;
  if (x.too_little_data) return <span className="inline-flex items-center gap-1 text-[11px] text-slate-500"><Icon name="hourglass_empty" className="text-[14px]" />Data kam</span>;
  const d = x.delta?.acceptance_rate;
  if (!d) return null;
  const color = d.direction === 'better' ? 'var(--st-good, #34d399)' : d.direction === 'worse' ? 'var(--st-bad, #fb7185)' : 'var(--ink-2, #94a3b8)';
  return (
    <span className="inline-flex items-center gap-0.5 text-[11px] font-semibold" style={{ color }} title="Kept as it was, before vs after">
      <Icon name={d.direction === 'same' ? 'trending_flat' : d.change > 0 ? 'trending_up' : 'trending_down'} className="text-[15px]" />
      {d.change > 0 ? '+' : ''}{Math.round(d.change * 100)} pts
    </span>
  );
};

const Who: React.FC<{ icon: string; label: string; by?: string | null; at?: string | null; tone?: string }> = ({ icon, label, by, at, tone = 'text-slate-300' }) => (
  <div className="flex items-start gap-2 text-[12px]">
    <Icon name={icon} className={`text-[16px] mt-[1px] ${tone}`} />
    <div><span className={`font-semibold ${tone}`}>{label}</span>
      <span className="text-slate-400">{by ? ` · ${by}` : ''}{at ? ` · ${formatDateTime(at)}` : ''}</span></div>
  </div>
);

const Item: React.FC<{ it: LearnItem; last: boolean }> = ({ it, last }) => {
  const [open, setOpen] = useState(false);
  const f = FAMILY[it.family] || FAMILY.other;
  const s = STATUS[it.status];
  const grey = it.status !== 'in_force';
  const u = it.usage;
  return (
    <li className="relative pl-9">
      {!last && <span className="absolute left-[13px] top-7 bottom-[-12px] w-[2px] rounded bg-slate-800" />}
      <span className={`absolute left-0 top-1 h-7 w-7 rounded-full flex items-center justify-center ring-4 ring-slate-900 ${grey ? 'opacity-50' : ''}`}
        style={{ background: f.color }}>
        <Icon name={f.icon} className="text-[15px] text-white" />
      </span>
      <div className={`rounded-xl border px-3.5 py-3 ${grey ? 'border-slate-800 bg-slate-950/30 opacity-70' : 'border-slate-800 bg-slate-950/60'}`}>
        <button onClick={() => setOpen(v => !v)} className="w-full text-left cursor-pointer">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold ${f.tint}`}>
              <Icon name={f.icon} className="text-[13px]" />{it.kind_label}</span>
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold ${s.pill}`}>
              <Icon name={s.icon} className="text-[13px]" />{s.label}</span>
            {u && u.count != null && (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-violet-950 text-violet-300"
                title={u.note}><Icon name="bolt" className="text-[13px]" />{u.count} {u.unit} mein use{u.method === 'estimated' ? ' (approx.)' : ''}</span>
            )}
            <Verdict it={it} />
            <span className="ml-auto text-[11px] text-slate-500" title={it.at ? formatDateTime(it.at) : ''}>{ago(it.at)}</span>
            <Icon name={open ? 'expand_less' : 'expand_more'} className="text-[18px] text-slate-500" />
          </div>
          <div className={`mt-1.5 text-[13px] leading-snug ${grey ? 'text-slate-400 line-through decoration-slate-600/60' : 'text-slate-100'}`}>
            {it.lesson || it.title || 'Details not kept for this old decision'}
          </div>
          {it.title && it.lesson && <div className="text-[11.5px] text-slate-500 mt-0.5">{it.title}</div>}
        </button>

        {open && (
          <div className="mt-3 space-y-3 border-t border-slate-800 pt-3">
            {it.change && (it.change.before || it.change.after) && (
              <div>
                <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-500 mb-1 flex items-center gap-1">
                  <Icon name="difference" className="text-[14px]" />Kya badla · Before → after</div>
                <div className="rounded-lg border border-slate-800 bg-slate-900 p-2.5"><Diff before={it.change.before} after={it.change.after} /></div>
              </div>
            )}

            {(it.sources.length > 0 || it.sources_note) && (
              <div>
                <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-500 mb-1 flex items-center gap-1">
                  <Icon name="history_edu" className="text-[14px]" />Kahan se seekha · The correction</div>
                {it.sources_note && <div className="text-[12px] text-slate-400 mb-1.5">{it.sources_note}</div>}
                <ul className="space-y-1.5">
                  {it.sources.map(src => (
                    <li key={src.run_id} className="rounded-lg border border-slate-800 bg-slate-900 p-2.5 text-[12px]">
                      <div className="text-[11px] text-slate-500 mb-1">{src.agent_label} · {formatDateTime(src.at)}
                        {src.by && src.by !== 'implicit' ? ` · corrected by ${src.by}` : ''}
                        {src.edit_ratio != null ? ` · ${Math.round(src.edit_ratio * 100)}% changed` : ''}</div>
                      {src.asked && <div className="text-slate-400 mb-1">They wrote: “{src.asked}”</div>}
                      <div className="grid gap-1.5 sm:grid-cols-2">
                        <div className="rounded-md bg-rose-950/60 px-2 py-1.5"><span className="text-[10.5px] font-semibold text-rose-300">Agent ne likha</span>
                          <div className="text-slate-200 whitespace-pre-wrap">{src.wrote || '—'}</div></div>
                        <div className="rounded-md bg-emerald-950/60 px-2 py-1.5"><span className="text-[10.5px] font-semibold text-emerald-300">Team ne badla</span>
                          <div className="text-slate-200 whitespace-pre-wrap">{src.changed_to || '—'}</div></div>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="grid gap-1.5 sm:grid-cols-2">
              {it.proposed_by && <Who icon="lightbulb" label="Proposed" by={it.proposed_by} tone="text-amber-300" />}
              {it.accepted_at && <Who icon="verified" label="Accepted" by={it.accepted_by} at={it.accepted_at} tone="text-emerald-300" />}
              {it.undone_at && <Who icon="undo" label="Undone" by={it.undone_by} at={it.undone_at} tone="text-rose-300" />}
              {it.dismissed_at && <Who icon="block" label="Dismissed" by={it.dismissed_by} at={it.dismissed_at} tone="text-slate-400" />}
              <div className="flex items-start gap-2 text-[12px]">
                <Icon name={it.gate ? (it.gate.passed === it.gate.total ? 'workspace_premium' : 'gpp_bad') : 'shield'} className={`text-[16px] mt-[1px] ${it.gate ? 'text-emerald-300' : 'text-slate-500'}`} />
                <div>{it.gate ? <><span className="font-semibold text-emerald-300">Golden set {it.gate.passed}/{it.gate.total}</span>
                  <span className="text-slate-400"> · {it.gate_note}</span></> : <span className="text-slate-400">{it.gate_note}</span>}</div>
              </div>
            </div>

            {it.status !== 'dismissed' && (
              <div>
                <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-500 mb-1 flex items-center gap-1">
                  <Icon name="monitoring" className="text-[14px]" />Asar · Impact</div>
                {it.impact.length > 0
                  ? <div className="space-y-2">{it.impact.map(x => <ImpactPanel key={x.agent} x={x} />)}</div>
                  : <div className="text-[12px] text-slate-400">{it.impact_note}</div>}
              </div>
            )}

            {u && (
              <div className="flex items-start gap-2 rounded-lg bg-violet-950/40 border border-violet-900/40 px-3 py-2 text-[12px]">
                <Icon name="bolt" className="text-[16px] text-violet-300 mt-[1px]" />
                <div>
                  <span className="font-semibold text-violet-200">{u.count == null ? 'Counting starts soon' : `Used ${u.count} ${u.unit} since ${u.since ? formatDateTime(u.since) : 'it was accepted'}`}</span>
                  {u.method === 'recorded+inferred' && <span className="text-slate-400"> ({u.recorded} recorded, {u.inferred} matched by its words)</span>}
                  <div className="text-slate-400">{u.note}</div>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </li>
  );
};

const EmptyState: React.FC = () => (
  <div className="rounded-xl border border-dashed border-slate-700 p-6">
    <div className="text-center text-[13.5px] font-semibold text-slate-200 mb-1">Abhi kuch seekha nahi · Nothing learned yet</div>
    <div className="text-center text-[12px] text-slate-500 mb-4">This is how an agent learns here:</div>
    <div className="grid gap-3 sm:grid-cols-4">
      {[
        { icon: 'edit', title: 'Team corrects', text: 'A reviewer rewrites a draft, or records a different disposition than the bot.' },
        { icon: 'auto_fix_high', title: 'Proposal', text: 'The learning loop turns it into a lesson or rule; the bot coach proposes reminder changes.' },
        { icon: 'verified_user', title: 'Admin accepts', text: 'One click; a bot rule must keep the golden set passing first.' },
        { icon: 'psychology', title: 'Agent seekhta hai', text: 'It is used from the next draft or reply, and shows here with its impact.' },
      ].map((s, i) => (
        <div key={s.title} className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-center">
          <span className="mx-auto mb-1.5 h-9 w-9 rounded-full flex items-center justify-center" style={{ background: Object.values(FAMILY)[i].color }}>
            <Icon name={s.icon} className="text-[18px] text-white" /></span>
          <div className="text-[12.5px] font-semibold text-slate-100">{i + 1}. {s.title}</div>
          <div className="text-[11.5px] text-slate-500 mt-0.5">{s.text}</div>
        </div>
      ))}
    </div>
  </div>
);

export const LearningTimelineCard: React.FC = () => {
  const [agent, setAgent] = useState<string | null>(null);
  const [win, setWin] = useState(14);
  const [data, setData] = useState<LearningTimeline | null>(null);
  const [items, setItems] = useState<LearnItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback((offset = 0) => {
    setLoading(true);
    fetchLearningTimeline({ agent, window: win, offset, limit: PAGE })
      .then(d => { setData(d); setItems(prev => (offset ? [...prev, ...d.items] : d.items)); setError(null); })
      .catch(e => setError(e?.message || 'The timeline did not load'))
      .finally(() => setLoading(false));
  }, [agent, win]);
  useEffect(() => { load(0); }, [load]);

  const all = data?.agents.reduce((n, a) => n + a.count, 0) ?? 0;
  const counts = items.reduce((m, i) => ({ ...m, [i.status]: (m[i.status] || 0) + 1 }), {} as Record<string, number>);

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 shadow-sm overflow-hidden">
      <div className="relative px-5 py-4" style={{ background: 'linear-gradient(120deg, color-mix(in srgb, var(--ag-1, #3987e5) 26%, transparent), color-mix(in srgb, var(--ag-5, #d55181) 18%, transparent) 55%, transparent)' }}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className="h-11 w-11 rounded-xl flex items-center justify-center shadow-md" style={{ background: 'linear-gradient(135deg, var(--ag-1, #3987e5), var(--ag-5, #d55181))' }}>
              <Icon name="psychology_alt" className="text-[24px] text-white" />
            </span>
            <div>
              <h3 className="text-[16px] font-bold text-slate-100">Agent ne kya seekha</h3>
              <p className="text-[12px] text-slate-400">What each agent learned from the team's corrections, what it changed, and whether it helped.</p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2 text-[11.5px]">
            <span className="px-2.5 py-1 rounded-full bg-emerald-950 text-emerald-300 font-semibold">{data?.in_force ?? 0} in force</span>
            <span className="px-2.5 py-1 rounded-full bg-slate-800 text-slate-300 font-semibold">{data?.log_total ?? 0} decisions logged</span>
          </div>
        </div>
      </div>

      <div className="p-5 space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={() => setAgent(null)}
            className={`inline-flex items-center gap-1.5 h-8 px-3 rounded-full text-[12px] font-semibold border cursor-pointer ${agent == null ? 'border-sky-500 bg-sky-950 text-sky-200' : 'border-slate-700 text-slate-300 hover:bg-slate-800'}`}>
            <Icon name="groups" className="text-[16px]" />Sab agents<span className="ml-0.5 px-1.5 rounded-full bg-slate-800 text-slate-300 text-[10.5px]">{all}</span>
          </button>
          {data?.agents.map(a => (
            <button key={a.key} onClick={() => setAgent(a.key)}
              className={`inline-flex items-center gap-1.5 h-8 px-3 rounded-full text-[12px] font-semibold border cursor-pointer ${agent === a.key ? 'bg-slate-800 text-slate-100' : 'border-slate-700 text-slate-300 hover:bg-slate-800'} ${a.count ? '' : 'opacity-60'}`}
              style={agent === a.key ? { borderColor: AGENT_COLOR[a.key] } : undefined}>
              <Icon name={a.icon} className="text-[16px]" style={{ color: AGENT_COLOR[a.key] }} />{a.label}
              <span className="ml-0.5 px-1.5 rounded-full bg-slate-800 text-slate-300 text-[10.5px]">{a.count}</span>
              {a.in_force > 0 && <span className="h-1.5 w-1.5 rounded-full" style={{ background: 'var(--st-good, #34d399)' }} title={`${a.in_force} in force`} />}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11.5px] text-slate-400">
          {(['lesson', 'rule', 'variant', 'timing', 'faq'] as LearnFamily[]).map(k => (
            <span key={k} className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full" style={{ background: FAMILY[k].color }} />{FAMILY[k].label}</span>
          ))}
          <span className="ml-auto inline-flex items-center gap-1.5">
            <Icon name="compare_arrows" className="text-[16px]" />Impact window
            {WINDOWS.map(w => (
              <button key={w} onClick={() => setWin(w)}
                className={`h-6 px-2 rounded-md text-[11px] font-semibold cursor-pointer ${win === w ? 'bg-sky-600 text-white' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'}`}>{w} din</button>
            ))}
          </span>
        </div>

        {error && <div className="rounded-lg border border-rose-800/60 bg-rose-950/60 p-2.5 text-[12px] text-rose-200">{error}</div>}
        {!data && !error && <div className="h-24 rounded-xl bg-slate-800/40 animate-pulse" />}
        {data && items.length === 0 && !loading && <EmptyState />}

        {items.length > 0 && (
          <>
            <div className="flex flex-wrap gap-3 text-[11.5px] text-slate-500">
              <span>{data?.total} items{agent ? ` · ${data?.agents.find(a => a.key === agent)?.label}` : ''}</span>
              {counts.in_force ? <span className="text-emerald-300">{counts.in_force} in force</span> : null}
              {counts.undone ? <span className="text-rose-300">{counts.undone} undone</span> : null}
              {counts.dismissed ? <span>{counts.dismissed} dismissed</span> : null}
            </div>
            <ol className="space-y-3">
              {items.map((it, i) => <Item key={`${it.id}-${it.status}-${it.at}`} it={it} last={i === items.length - 1} />)}
            </ol>
            {data && items.length < data.total && (
              <button disabled={loading} onClick={() => load(items.length)}
                className="w-full h-9 rounded-lg border border-slate-700 text-[12px] font-semibold text-slate-300 hover:bg-slate-800 disabled:opacity-50 cursor-pointer">
                {loading ? 'Loading…' : `Aur dikhao · Show ${Math.min(PAGE, data.total - items.length)} more`}
              </button>
            )}
          </>
        )}
      </div>
    </section>
  );
};
