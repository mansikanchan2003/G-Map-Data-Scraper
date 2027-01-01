import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  checkHarness, fetchHarness, fetchHarnessEvents, fetchHarnessHistory, HarnessRefused, restoreHarness, saveHarness,
  testHarness,
  type Conflict, type EffectiveHarness, type FaqItem, type HarnessEvents, type HarnessVersion, type LockedLayer,
  type OwnLayer, type RuleCard, type TestResult, type WorkspaceRules,
} from '../api/harness';

/**
 * Bot rules, the harness (1 Jan 2027): the rules every automatic message and agent keeps to. DISHA's
 * platform rules come first and are locked; Eko's standing rules come next (locked too: the ESAF fee, no
 * commission figures, HDFC's name...); Eko's own come last and can only add to the ones above. Every change is checked as it is typed, saved as a new
 * version, and any version can be restored.
 */

/** Opens Chat with DISHA and asks it (DishaChat listens for this event). */
export function askDisha(question: string) {
  window.dispatchEvent(new CustomEvent('disha-chat-ask', { detail: question }));
}

const LAYER_STYLE: Record<string, { ring: string; chip: string; icon: string; label: string }> = {
  platform: { ring: 'border-violet-800/70', chip: 'bg-violet-950/70 text-violet-300 border-violet-800', icon: 'shield_lock', label: 'Platform' },
  founding: { ring: 'border-amber-800/70', chip: 'bg-amber-950/70 text-amber-300 border-amber-800', icon: 'workspace_premium', label: "Eko's standing" },
  workspace: { ring: 'border-sky-800/70', chip: 'bg-sky-950/70 text-sky-300 border-sky-800', icon: 'tune', label: "Eko's own" },
};

const LANGUAGES: [string, string][] = [
  ['', "The person's own"], ['en', 'English'], ['hi', 'Hindi'], ['hinglish', 'Hinglish'], ['gu', 'Gujarati'],
  ['pa', 'Punjabi'], ['mr', 'Marathi'], ['ta', 'Tamil'], ['te', 'Telugu'], ['kn', 'Kannada'], ['ml', 'Malayalam'],
  ['bn', 'Bengali'], ['or', 'Odia'],
];

const LISTS: { key: keyof WorkspaceRules; label: string; hint: string; tone: string }[] = [
  { key: 'do_rules', label: 'DO rules', hint: 'What the bot and agents should always do', tone: 'emerald' },
  { key: 'dont_rules', label: "DON'T rules", hint: 'What they must never do', tone: 'rose' },
  { key: 'blocked_phrases', label: 'Blocked phrases', hint: 'Words no automatic message may use', tone: 'rose' },
  { key: 'required_phrases', label: 'Required phrases', hint: 'Disclaimers every AI-written template must carry', tone: 'amber' },
  { key: 'allowed_topics', label: 'Allowed topics', hint: 'What the agents talk about', tone: 'emerald' },
  { key: 'blocked_topics', label: 'Blocked topics', hint: 'What no automatic message may mention', tone: 'rose' },
  { key: 'escalation_triggers', label: 'Escalation keywords', hint: 'A message with one goes straight to your team', tone: 'amber' },
];

const CHIP_TONE: Record<string, string> = {
  emerald: 'bg-emerald-950/60 text-emerald-200 border-emerald-800',
  rose: 'bg-rose-950/60 text-rose-200 border-rose-800',
  amber: 'bg-amber-950/60 text-amber-200 border-amber-800',
};

const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—';

const card = 'rounded-2xl border bg-slate-900 shadow-lg shadow-black/20';
const field = 'w-full px-3 py-2 rounded-lg border border-slate-700 bg-slate-950 text-sm text-slate-100 outline-none focus:border-sky-500 disabled:opacity-60';

const Icon: React.FC<{ name: string; className?: string }> = ({ name, className }) => (
  <span className={`material-symbols-outlined ${className || ''}`} aria-hidden>{name}</span>
);

const RuleTile: React.FC<{ rule: RuleCard }> = ({ rule }) => {
  const style = LAYER_STYLE[rule.layer];
  return (
    <div className={`${card} ${style.ring} p-3.5 flex flex-col gap-1.5`}>
      <div className="flex items-start gap-2">
        <Icon name="lock" className="text-[16px] text-slate-500 mt-0.5" />
        <div className="text-sm font-semibold text-slate-100 leading-snug flex-1">{rule.title}</div>
      </div>
      <div className="text-xs text-slate-400 leading-relaxed">{rule.why}</div>
      <div className="flex flex-wrap gap-1 mt-auto pt-1">
        <span className={`text-[10px] px-1.5 py-0.5 rounded border ${style.chip}`}>{style.label}</span>
        {rule.checked && <span className="text-[10px] px-1.5 py-0.5 rounded border border-slate-700 text-slate-300">checked in every {rule.scope.includes('outgoing') ? 'message' : 'template'}</span>}
        {rule.kind === 'policy' && <span className="text-[10px] px-1.5 py-0.5 rounded border border-slate-700 text-slate-300">enforced</span>}
      </div>
    </div>
  );
};

const ChipEditor: React.FC<{ items: string[]; tone: string; disabled: boolean; onChange: (items: string[]) => void;
                             bad: Set<string> }> = ({ items, tone, disabled, onChange, bad }) => {
  const [typed, setTyped] = useState('');
  const add = () => {
    const v = typed.trim();
    if (v && !items.some(i => i.toLowerCase() === v.toLowerCase())) onChange([...items, v]);
    setTyped('');
  };
  return (
    <div>
      <div className="flex flex-wrap gap-1.5 mb-2 min-h-[28px]">
        {items.length === 0 && <span className="text-xs text-slate-500 italic">None yet</span>}
        {items.map(i => (
          <span key={i} className={`text-xs pl-2.5 pr-1 py-1 rounded-full border flex items-center gap-1 ${bad.has(i) ? 'bg-rose-900/70 text-rose-100 border-rose-500 ring-2 ring-rose-500/40' : CHIP_TONE[tone]}`}>
            {i}
            {!disabled && (
              <button type="button" onClick={() => onChange(items.filter(x => x !== i))} className="hover:text-white cursor-pointer" aria-label={`Remove ${i}`}>
                <Icon name="close" className="text-[14px]" />
              </button>
            )}
          </span>
        ))}
      </div>
      {!disabled && (
        <div className="flex gap-2">
          <input value={typed} onChange={e => setTyped(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); add(); } }}
                 placeholder="Type and press Enter" className={field} maxLength={300} />
          <button type="button" onClick={add} className="px-3 rounded-lg bg-slate-800 hover:bg-slate-700 text-sm text-slate-100 cursor-pointer">Add</button>
        </div>
      )}
    </div>
  );
};

const LayerStack: React.FC<{ harness: EffectiveHarness }> = ({ harness }) => (
  <div className="flex flex-col gap-1.5">
    {harness.order.map((layer, i) => {
      const style = LAYER_STYLE[layer];
      return (
        <div key={layer} className={`flex items-center gap-2 rounded-xl border px-3 py-2 ${style.chip}`} style={{ marginLeft: i * 14 }}>
          <Icon name={style.icon} className="text-[18px]" />
          <span className="text-xs font-semibold">{i + 1}. {harness.layers[i].label}</span>
          <span className="ml-auto text-[10px] opacity-80">{layer === 'workspace' ? 'editable' : 'locked'}</span>
        </div>
      );
    })}
  </div>
);

const EventsChart: React.FC<{ events: HarnessEvents | null }> = ({ events }) => {
  if (!events) return null;
  const top = Math.max(1, ...events.by_rule.map(r => r.count));
  return (
    <div className={`${card} border-slate-800 p-4`}>
      <div className="flex items-center gap-2 mb-3">
        <Icon name="monitoring" className="text-sky-400" />
        <div className="text-sm font-semibold text-slate-100">What the harness stopped</div>
        <span className="ml-auto text-xs text-slate-400">last {events.days} days · {events.total}</span>
      </div>
      {events.by_rule.length === 0
        ? <div className="text-xs text-slate-500">Nothing yet: every automatic message kept to the rules.</div>
        : (
          <div className="space-y-2">
            {events.by_rule.slice(0, 8).map(r => (
              <div key={r.rule_id}>
                <div className="flex text-xs text-slate-300 mb-0.5"><span className="truncate">{r.title}</span><span className="ml-auto pl-2 text-slate-400">{r.count}</span></div>
                <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
                  <div className={`h-full rounded-full bg-gradient-to-r ${r.layer === 'platform' ? 'from-violet-600 to-fuchsia-500' : r.layer === 'founding' ? 'from-amber-600 to-orange-500' : 'from-sky-600 to-teal-500'}`}
                       style={{ width: `${Math.max(6, (r.count / top) * 100)}%` }} />
                </div>
              </div>
            ))}
          </div>
        )}
      <div className="text-[10px] text-slate-500 mt-3">Only the rule and its layer are kept: never the message or the person.</div>
    </div>
  );
};

export const HarnessView: React.FC = () => {
  const [harness, setHarness] = useState<EffectiveHarness | null>(null);
  const [draft, setDraft] = useState<WorkspaceRules | null>(null);
  const [conflicts, setConflicts] = useState<Conflict[]>([]);
  const [problems, setProblems] = useState<string[]>([]);
  const [history, setHistory] = useState<HarnessVersion[]>([]);
  const [events, setEvents] = useState<HarnessEvents | null>(null);
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  const [flash, setFlash] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [testText, setTestText] = useState('');
  const [direction, setDirection] = useState<'outgoing' | 'incoming'>('outgoing');
  const [tested, setTested] = useState<TestResult | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const own = harness?.layers.find(l => l.layer === 'workspace') as OwnLayer | undefined;
  const locked = (harness?.layers.filter(l => l.layer !== 'workspace') || []) as LockedLayer[];
  const canEdit = !!harness?.may_edit;

  const load = useCallback(async () => {
    try {
      const [h, v, e] = await Promise.all([fetchHarness(), fetchHarnessHistory(), fetchHarnessEvents(30)]);
      setHarness(h);
      const mine = h.layers.find(l => l.layer === 'workspace') as OwnLayer;
      setDraft(mine.rules);
      setHistory(v.versions);
      setEvents(e);
      setConflicts([]); setProblems([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load the harness');
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const dirty = useMemo(() => !!own && !!draft && JSON.stringify(own.rules) !== JSON.stringify(draft), [own, draft]);

  // A change applied or undone in Chat with DISHA shows here at once, unless unsaved edits are open.
  const dirtyRef = useRef(false);
  useEffect(() => { dirtyRef.current = dirty; }, [dirty]);
  useEffect(() => {
    const onChanged = (e: Event) => {
      const action = (e as CustomEvent<{ action?: string }>).detail?.action || '';
      if (action.startsWith('harness.') && !dirtyRef.current) load();
    };
    window.addEventListener('disha-chat-changed', onChanged);
    return () => window.removeEventListener('disha-chat-changed', onChanged);
  }, [load]);

  // Checked as it is typed: a collision shows in red before anyone presses Save.
  useEffect(() => {
    if (!draft || !dirty) { setConflicts([]); setProblems([]); return; }
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(async () => {
      try {
        const p = await checkHarness(draft);
        setConflicts(p.conflicts); setProblems(p.problems);
      } catch { /* the save says it */ }
    }, 450);
    return () => window.clearTimeout(timer.current);
  }, [draft, dirty]);

  const set = <K extends keyof WorkspaceRules>(key: K, value: WorkspaceRules[K]) => setDraft(d => d ? { ...d, [key]: value } : d);
  const badValues = (key: string) => new Set(conflicts.filter(c => c.field === key).map(c => c.value));
  const fieldErrors = (key: string) => conflicts.filter(c => c.field === key);

  const save = async () => {
    if (!draft || !own) return;
    setSaving(true); setError(null);
    try {
      const out = await saveHarness(draft, own.version, note);
      setFlash(`Saved as version ${out.version}`);
      setNote('');
      await load();
    } catch (err) {
      if (err instanceof HarnessRefused) { setConflicts(err.conflicts); setProblems(err.problems); setError(err.message); }
      else setError(err instanceof Error ? err.message : 'Could not save');
    } finally {
      setSaving(false);
      window.setTimeout(() => setFlash(null), 4000);
    }
  };

  const restore = async (version: number) => {
    setError(null);
    try {
      const out = await restoreHarness(version);
      setFlash(`Version ${version} restored as version ${out.version}`);
      await load();
    } catch (err) {
      if (err instanceof HarnessRefused) { setConflicts(err.conflicts); setError(err.message); }
      else setError(err instanceof Error ? err.message : 'Could not restore');
    } finally {
      window.setTimeout(() => setFlash(null), 4000);
    }
  };

  const runTest = async () => {
    if (!testText.trim()) return;
    try { setTested(await testHarness(testText, direction)); } catch (err) { setError(err instanceof Error ? err.message : 'Could not test'); }
  };

  if (!harness || !draft || !own) {
    return (
      <div className="p-6">
        {error ? <div className="text-sm text-rose-400">{error}</div>
          : <div className="h-40 rounded-2xl bg-slate-900 border border-slate-800 animate-pulse" />}
      </div>
    );
  }

  const platform = locked.find(l => l.layer === 'platform');
  const founding = locked.find(l => l.layer === 'founding');
  const quietFloor = harness.founding ? null : '21:00 to 09:00';

  return (
    <div className="p-4 sm:p-6 space-y-5 max-w-7xl mx-auto">
      {/* Banner */}
      <div className="relative overflow-hidden rounded-2xl border border-violet-900/60 bg-gradient-to-br from-violet-950 via-slate-900 to-sky-950 p-5 sm:p-6 shadow-xl shadow-black/30">
        <div className="absolute -right-10 -top-10 h-48 w-48 rounded-full bg-violet-600/20 blur-3xl" />
        <div className="absolute right-24 -bottom-16 h-40 w-40 rounded-full bg-sky-500/20 blur-3xl" />
        <div className="relative flex flex-col lg:flex-row gap-5 lg:items-center">
          <div className="flex items-start gap-4 flex-1">
            <span className="h-14 w-14 shrink-0 rounded-2xl flex items-center justify-center bg-gradient-to-br from-violet-600 to-sky-500 text-white shadow-lg shadow-violet-900/40">
              <Icon name="verified_user" className="text-[30px]" />
            </span>
            <div>
              <h1 className="text-xl sm:text-2xl font-bold text-slate-50">Bot Rules</h1>
              <p className="text-sm text-slate-300 mt-1 max-w-xl">
                The rules Eko's WhatsApp bot, reminders and template agents keep to. DISHA's platform rules always come
                first, then Eko's standing rules; Eko's own rules add to them, never loosen them.
              </p>
              <div className="flex flex-wrap gap-2 mt-3">
                <span className="text-xs px-2.5 py-1 rounded-full bg-violet-900/60 border border-violet-700 text-violet-100">{platform?.rules.length || 0} platform rules · v{harness.platform_version}</span>
                {founding && <span className="text-xs px-2.5 py-1 rounded-full bg-amber-900/50 border border-amber-700 text-amber-100">{founding.rules.length} Eko standing rules</span>}
                <span className="text-xs px-2.5 py-1 rounded-full bg-sky-900/50 border border-sky-700 text-sky-100">Eko's version {own.version || '—'}{own.saved_at ? ` · ${when(own.saved_at)}` : ''}</span>
                {!canEdit && <span className="text-xs px-2.5 py-1 rounded-full bg-slate-800 border border-slate-600 text-slate-200">View only</span>}
                {/* The same rules, changed by talking to Chat with DISHA (services/chat_harness). */}
                <button type="button" onClick={() => askDisha('show my bot rules')}
                  className="text-xs px-2.5 py-1 rounded-full inline-flex items-center gap-1 font-semibold text-white bg-gradient-to-r from-violet-600 to-sky-500 hover:from-violet-500 hover:to-sky-400 shadow-md shadow-violet-900/40 cursor-pointer">
                  <Icon name="forum" className="text-[14px]" />{canEdit ? 'Change these by chat' : 'Ask DISHA about these'}
                </button>
              </div>
            </div>
          </div>
          <div className="lg:w-80"><LayerStack harness={harness} /></div>
        </div>
      </div>

      {flash && <div className="rounded-xl border border-emerald-700 bg-emerald-950/60 px-4 py-2 text-sm text-emerald-200 flex items-center gap-2"><Icon name="check_circle" />{flash}</div>}
      {error && <div className="rounded-xl border border-rose-700 bg-rose-950/60 px-4 py-2 text-sm text-rose-200 flex items-center gap-2"><Icon name="error" />{error}</div>}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <div className="xl:col-span-2 space-y-5">
          {/* Locked layers */}
          {locked.map(layer => (
            <section key={layer.layer} className={`${card} ${LAYER_STYLE[layer.layer].ring} p-4`}>
              <div className="flex items-center gap-2 mb-3">
                <Icon name={LAYER_STYLE[layer.layer].icon} className={layer.layer === 'platform' ? 'text-violet-400' : 'text-amber-400'} />
                <h2 className="text-sm font-semibold text-slate-100">{layer.label}</h2>
                <span className="text-xs text-slate-400">· locked{layer.layer === 'platform' ? ', for every company' : ', from DISHA\'s team'}</span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {layer.rules.map(r => <RuleTile key={r.id} rule={r} />)}
              </div>
              {layer.escalations && (
                <div className="mt-3 text-xs text-slate-400">Handed to a person at once: {layer.escalations.map(e => e.title).join(', ')}.</div>
              )}
            </section>
          ))}

          {/* Eko's own */}
          <section className={`${card} border-sky-800/70 p-4 space-y-5`}>
            <div className="flex items-center gap-2">
              <Icon name="tune" className="text-sky-400" />
              <h2 className="text-sm font-semibold text-slate-100">Eko's own rules</h2>
              <span className="text-xs text-slate-400">· checked against the rules above as you type</span>
            </div>

            {(conflicts.length > 0 || problems.length > 0) && (
              <div className="rounded-xl border border-rose-600 bg-rose-950/70 p-3 space-y-1.5">
                {conflicts.map((c, i) => (
                  <div key={i} className="text-sm text-rose-100 flex gap-2"><Icon name="block" className="text-[18px] text-rose-400" />{c.message}</div>
                ))}
                {problems.map((p, i) => <div key={`p${i}`} className="text-sm text-rose-100 flex gap-2"><Icon name="error" className="text-[18px] text-rose-400" />{p}</div>)}
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <label className="block">
                <span className="text-xs font-medium text-slate-300">Persona</span>
                <textarea value={draft.persona} disabled={!canEdit} onChange={e => set('persona', e.target.value)} rows={2} maxLength={600}
                          placeholder="e.g. Eko's friendly onboarding assistant" className={`${field} mt-1 ${fieldErrors('persona').length ? 'border-rose-500' : ''}`} />
              </label>
              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-xs font-medium text-slate-300">Tone</span>
                  <input value={draft.tone} disabled={!canEdit} onChange={e => set('tone', e.target.value)} maxLength={200} placeholder="Warm, short" className={`${field} mt-1`} />
                </label>
                <label className="block">
                  <span className="text-xs font-medium text-slate-300">Language</span>
                  <select value={draft.language} disabled={!canEdit} onChange={e => set('language', e.target.value)} className={`${field} mt-1`}>
                    {LANGUAGES.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                </label>
              </div>
            </div>

            <label className="block">
              <span className="text-xs font-medium text-slate-300">Guidelines</span>
              <textarea value={draft.guidelines} disabled={!canEdit} onChange={e => set('guidelines', e.target.value)} rows={3} maxLength={4000}
                        placeholder="Anything the bot and agents should know about how you talk to people"
                        className={`${field} mt-1 ${fieldErrors('guidelines').length ? 'border-rose-500' : ''}`} />
            </label>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {LISTS.map(l => (
                <div key={l.key} className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
                  <div className="text-xs font-semibold text-slate-200">{l.label}</div>
                  <div className="text-[11px] text-slate-500 mb-2">{l.hint}</div>
                  <ChipEditor items={draft[l.key] as string[]} tone={l.tone} disabled={!canEdit} bad={badValues(l.key)}
                              onChange={items => set(l.key, items as never)} />
                </div>
              ))}
            </div>

            {/* Limits: only stricter than the platform's */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div className={`rounded-xl border p-3 ${fieldErrors('max_nudges_per_day').length ? 'border-rose-500' : 'border-slate-800'} bg-slate-950/50`}>
                <div className="text-xs font-semibold text-slate-200">Reminders a lead a day</div>
                <div className="text-3xl font-bold text-sky-300 my-1">{draft.max_nudges_per_day ?? (harness.founding ? '—' : 3)}</div>
                <input type="range" min={0} max={3} step={1} disabled={!canEdit} value={draft.max_nudges_per_day ?? 3}
                       onChange={e => set('max_nudges_per_day', Number(e.target.value))} className="w-full accent-sky-500" />
                <div className="text-[11px] text-slate-500">At most 3 (platform). {harness.founding && draft.max_nudges_per_day === null ? 'Not set: Eko\'s reminder timing decides.' : ''}</div>
                {canEdit && draft.max_nudges_per_day !== null && <button type="button" onClick={() => set('max_nudges_per_day', null)} className="text-[11px] text-sky-400 hover:underline cursor-pointer">Clear</button>}
              </div>
              <div className={`rounded-xl border p-3 ${fieldErrors('max_reply_chars').length ? 'border-rose-500' : 'border-slate-800'} bg-slate-950/50`}>
                <div className="text-xs font-semibold text-slate-200">Longest reply</div>
                <div className="text-3xl font-bold text-sky-300 my-1">{draft.max_reply_chars ?? 4096}<span className="text-sm text-slate-400"> chars</span></div>
                <input type="range" min={50} max={4096} step={50} disabled={!canEdit} value={draft.max_reply_chars ?? 4096}
                       onChange={e => set('max_reply_chars', Number(e.target.value) >= 4096 ? null : Number(e.target.value))} className="w-full accent-sky-500" />
                <div className="text-[11px] text-slate-500">A longer bot message goes to your team instead.</div>
              </div>
              <div className={`rounded-xl border p-3 ${fieldErrors('quiet_hours').length ? 'border-rose-500' : 'border-slate-800'} bg-slate-950/50`}>
                <div className="text-xs font-semibold text-slate-200">Quiet hours (IST)</div>
                <div className="flex items-center gap-2 my-2">
                  <input type="time" disabled={!canEdit} value={draft.quiet_hours?.from || ''} className={field}
                         onChange={e => set('quiet_hours', { from: e.target.value, until: draft.quiet_hours?.until || '09:00' })} />
                  <span className="text-slate-500 text-xs">to</span>
                  <input type="time" disabled={!canEdit} value={draft.quiet_hours?.until || ''} className={field}
                         onChange={e => set('quiet_hours', { from: draft.quiet_hours?.from || '21:00', until: e.target.value })} />
                </div>
                <div className="text-[11px] text-slate-500">{quietFloor ? `Must cover ${quietFloor} (platform).` : 'Not set: Eko\'s reminder timing decides. Must cover 21:00 to 09:00 if set.'}</div>
                {canEdit && draft.quiet_hours && <button type="button" onClick={() => set('quiet_hours', null)} className="text-[11px] text-sky-400 hover:underline cursor-pointer">Clear</button>}
              </div>
            </div>

            <div className="flex items-center gap-3 rounded-xl border border-violet-800/70 bg-violet-950/40 p-3">
              <span className="relative inline-flex h-6 w-11 items-center rounded-full bg-violet-600 opacity-80" title="Locked by the platform">
                <span className="inline-block h-5 w-5 translate-x-5 rounded-full bg-white shadow" />
              </span>
              <div className="text-sm text-slate-200">STOP is always honoured <span className="text-xs text-slate-400">· locked by the platform</span></div>
              <Icon name="lock" className="ml-auto text-violet-300 text-[18px]" />
            </div>

            <label className="block">
              <span className="text-xs font-medium text-slate-300">Handover message</span>
              <input value={draft.handover_message} disabled={!canEdit} onChange={e => set('handover_message', e.target.value)} maxLength={500}
                     placeholder="Thank you for your message. Someone from our team will reply to you soon."
                     className={`${field} mt-1 ${fieldErrors('handover_message').length ? 'border-rose-500' : ''}`} />
              <span className="text-[11px] text-slate-500">Sent when a chat goes to your team, and instead of any message that breaks a rule.</span>
            </label>

            <FaqEditor items={draft.faq} disabled={!canEdit} bad={badValues('faq')} onChange={faq => set('faq', faq)} />

            {canEdit && (
              <div className="flex flex-col sm:flex-row gap-2 sm:items-center pt-1">
                <input value={note} onChange={e => setNote(e.target.value)} maxLength={300} placeholder="What changed (optional)" className={field} />
                <div className="flex gap-2 shrink-0">
                  <button type="button" onClick={() => { setDraft(own.rules); setError(null); }} disabled={!dirty}
                          className="h-10 px-4 rounded-xl border border-slate-700 text-sm text-slate-200 hover:bg-slate-800 disabled:opacity-40 cursor-pointer">Undo changes</button>
                  <button type="button" onClick={save} disabled={!dirty || saving || conflicts.length > 0}
                          className="h-10 px-5 rounded-xl bg-gradient-to-r from-sky-600 to-violet-600 hover:brightness-110 text-sm font-semibold text-white shadow-lg shadow-sky-900/30 disabled:opacity-40 cursor-pointer">
                    {saving ? 'Saving…' : 'Save as a new version'}
                  </button>
                </div>
              </div>
            )}
          </section>
        </div>

        <div className="space-y-5">
          {/* Live test */}
          <section className={`${card} border-slate-800 p-4`}>
            <div className="flex items-center gap-2 mb-3">
              <Icon name="science" className="text-teal-400" />
              <h2 className="text-sm font-semibold text-slate-100">Try a message</h2>
            </div>
            <div className="flex rounded-lg border border-slate-700 overflow-hidden mb-2 text-xs">
              {(['outgoing', 'incoming'] as const).map(d => (
                <button key={d} type="button" onClick={() => { setDirection(d); setTested(null); }}
                        className={`flex-1 py-1.5 cursor-pointer ${direction === d ? 'bg-sky-700 text-white' : 'text-slate-300 hover:bg-slate-800'}`}>
                  {d === 'outgoing' ? 'The bot sends' : 'A person writes'}
                </button>
              ))}
            </div>
            <textarea value={testText} onChange={e => setTestText(e.target.value)} rows={3} maxLength={4000}
                      placeholder={direction === 'outgoing' ? 'e.g. Guaranteed income every month!' : 'e.g. I will send you a legal notice'} className={field} />
            <button type="button" onClick={runTest} disabled={!testText.trim()}
                    className="mt-2 w-full h-9 rounded-lg bg-teal-700 hover:bg-teal-600 text-sm font-medium text-white disabled:opacity-40 cursor-pointer">Check</button>
            {tested && (
              <div className={`mt-3 rounded-xl border p-3 text-sm ${tested.fired.length ? 'border-rose-600 bg-rose-950/60' : 'border-emerald-700 bg-emerald-950/50'}`}>
                <div className="font-semibold text-slate-100 flex items-center gap-1.5">
                  <Icon name={tested.fired.length ? (tested.action === 'answer' ? 'quiz' : 'front_hand') : 'check_circle'} className="text-[18px]" />
                  {tested.action === 'send' && 'Sent as written'}
                  {tested.action === 'replace' && 'Not sent: your team takes the chat'}
                  {tested.action === 'escalate' && 'Handed to your team at once'}
                  {tested.action === 'answer' && 'Answered from your FAQ'}
                  {tested.action === 'pass' && 'Goes on to the bot as usual'}
                </div>
                {tested.fired.map((f, i) => (
                  <div key={i} className="text-xs text-slate-300 mt-1.5 flex items-center gap-1.5">
                    <span className={`text-[10px] px-1.5 py-0.5 rounded border ${LAYER_STYLE[f.layer].chip}`}>{LAYER_STYLE[f.layer].label}</span>
                    {f.title} <span className="text-slate-500">(“{f.found}”)</span>
                  </div>
                ))}
                {tested.final_text && tested.action !== 'send' && <div className="mt-2 text-xs text-slate-200 italic">The person gets: “{tested.final_text}”</div>}
              </div>
            )}
          </section>

          <EventsChart events={events} />

          {/* History */}
          <section className={`${card} border-slate-800 p-4`}>
            <div className="flex items-center gap-2 mb-3">
              <Icon name="history" className="text-violet-400" />
              <h2 className="text-sm font-semibold text-slate-100">Versions</h2>
            </div>
            {history.length === 0 ? <div className="text-xs text-slate-500">No version saved yet: only the locked rules apply.</div> : (
              <ol className="relative border-l border-slate-700 ml-2 space-y-3">
                {history.map(v => (
                  <li key={v.version} className="ml-4">
                    <span className={`absolute -left-[7px] mt-1 h-3 w-3 rounded-full border-2 border-slate-900 ${v.version === own.version ? 'bg-sky-400' : 'bg-slate-600'}`} />
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold text-slate-100">v{v.version}</span>
                      {v.version === own.version && <span className="text-[10px] px-1.5 py-0.5 rounded bg-sky-900/70 text-sky-200 border border-sky-700">in force</span>}
                      {canEdit && v.version !== own.version && (
                        <button type="button" onClick={() => restore(v.version)} className="ml-auto text-xs text-sky-400 hover:underline cursor-pointer">Restore</button>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-400">{when(v.saved_at)} · {v.saved_by}</div>
                    {(v.note || v.restored_from) && <div className="text-[11px] text-slate-500">{v.note || `Restored version ${v.restored_from}`}</div>}
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>
      </div>
    </div>
  );
};

const FaqEditor: React.FC<{ items: FaqItem[]; disabled: boolean; bad: Set<string>; onChange: (items: FaqItem[]) => void }> = ({ items, disabled, bad, onChange }) => {
  const change = (i: number, patch: Partial<FaqItem>) => onChange(items.map((it, j) => j === i ? { ...it, ...patch } : it));
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
      <div className="flex items-center">
        <div>
          <div className="text-xs font-semibold text-slate-200">Your FAQ answers</div>
          <div className="text-[11px] text-slate-500 mb-2">Answered before the bot's own, when a keyword (or the exact question) is in the message</div>
        </div>
        {!disabled && items.length < 50 && (
          <button type="button" onClick={() => onChange([...items, { question: '', keywords: [], answer: '' }])}
                  className="ml-auto text-xs px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-100 cursor-pointer">+ Add</button>
        )}
      </div>
      {items.length === 0 && <div className="text-xs text-slate-500 italic">None yet</div>}
      <div className="space-y-2">
        {items.map((it, i) => (
          <div key={i} className={`rounded-lg border p-2.5 space-y-1.5 ${bad.has(it.answer) ? 'border-rose-500 bg-rose-950/40' : 'border-slate-800'}`}>
            <div className="flex gap-2">
              <input value={it.question} disabled={disabled} onChange={e => change(i, { question: e.target.value })} maxLength={200} placeholder="Question" className={field} />
              {!disabled && (
                <button type="button" onClick={() => onChange(items.filter((_, j) => j !== i))} className="text-slate-400 hover:text-rose-400 cursor-pointer" aria-label="Remove this answer">
                  <Icon name="delete" className="text-[18px]" />
                </button>
              )}
            </div>
            <input key={`${i}-${it.keywords.join('|')}`} defaultValue={it.keywords.join(', ')} disabled={disabled} maxLength={600}
                   placeholder="Keywords, comma separated (saved when you leave the box)"
                   onBlur={e => change(i, { keywords: e.target.value.split(',').map(k => k.trim()).filter(Boolean).slice(0, 10) })} className={field} />
            <textarea value={it.answer} disabled={disabled} onChange={e => change(i, { answer: e.target.value })} rows={2} maxLength={1000} placeholder="Answer" className={field} />
          </div>
        ))}
      </div>
    </div>
  );
};
