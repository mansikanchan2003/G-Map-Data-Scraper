/**
 * Change it by chat (1 Jan 2027; services/chat_changes on the server). When someone asks Chat with DISHA to
 * change something, the answer is one of these cards:
 *   - proposal: before → after, with Apply / Skip. Nothing is saved until Apply, and the server checks the
 *     person's rights again then. Applied, it offers Undo; the demo account sees the card and saves nothing.
 *   - blocked: a Bot rule that would loosen DISHA's platform rules or Eko's standing rules, and the rule that wins.
 *   - refused / locked: who may make this change, and why this person may not.
 *   - problem: what DISHA could not read or find.
 *   - harness: Eko's bot rules at a glance, or what the rules would do to a test message.
 * Colours come from the theme's slate / emerald / rose / amber / violet steps, so both themes read well, and
 * every card is lifted by the global 3D card rule (index.css).
 */
import { useState } from 'react';
import type { NavTab } from '../Header';
import type { ChangeConflict, ChangeRow, ChatChange } from '../../api/chat';
import { Icon } from './Icon';

const LAYER_TONE: Record<string, string> = {
  platform: 'bg-violet-950 text-violet-300 border-violet-800',
  founding: 'bg-amber-950 text-amber-300 border-amber-800',
  workspace: 'bg-sky-950 text-sky-300 border-sky-800',
};

const STATUS: Record<string, { icon: string; label: string; cls: string }> = {
  proposed: { icon: 'pending', label: 'Waiting for Apply', cls: 'bg-sky-950 text-sky-300 border-sky-800' },
  demo: { icon: 'visibility', label: 'Demo · saves nothing', cls: 'bg-violet-950 text-violet-300 border-violet-800' },
  applied: { icon: 'task_alt', label: 'Applied', cls: 'bg-emerald-950 text-emerald-300 border-emerald-800' },
  undone: { icon: 'undo', label: 'Undone', cls: 'bg-slate-800 text-slate-300 border-slate-600' },
  skipped: { icon: 'block', label: 'Skipped', cls: 'bg-slate-800 text-slate-400 border-slate-600' },
};

const Spinner = () => (
  <span className="inline-block h-3.5 w-3.5 border-2 border-white border-t-transparent rounded-full animate-spin align-middle" />
);

function Rows({ rows }: { rows: ChangeRow[] }) {
  return (
    <div className="space-y-2">
      {rows.map((r, i) => (
        <div key={`${r.key || r.label}-${i}`}>
          <div className="text-[10.5px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{r.label}</div>
          <div className="grid grid-cols-[1fr_auto_1fr] items-stretch gap-1.5">
            <div className="rounded-lg border border-rose-800/60 bg-rose-950/60 px-2 py-1.5 text-[11.5px] text-rose-200 break-words">
              <span className="block text-[9.5px] uppercase tracking-wider text-rose-400/80 mb-0.5">Before</span>{r.before || '—'}
            </div>
            <Icon name="arrow_forward" className="self-center text-[16px] text-slate-500" />
            <div className="rounded-lg border border-emerald-800/60 bg-emerald-950/60 px-2 py-1.5 text-[11.5px] text-emerald-200 break-words">
              <span className="block text-[9.5px] uppercase tracking-wider text-emerald-400/80 mb-0.5">After</span>{r.after || '—'}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

function Conflicts({ items }: { items: ChangeConflict[] }) {
  return (
    <ul className="space-y-1.5">
      {items.map((c, i) => (
        <li key={`${c.rule_id || c.field}-${i}`} className="rounded-lg border border-rose-800/60 bg-rose-950/50 px-2.5 py-2">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className={`text-[10px] px-1.5 py-0.5 rounded-full border ${LAYER_TONE[c.layer || 'workspace'] || LAYER_TONE.workspace}`}>
              {c.layer_label || 'Rule'}
            </span>
            {c.rule && <span className="text-[11px] font-semibold text-slate-200">{c.rule}</span>}
          </div>
          <p className="mt-1 text-[11.5px] text-rose-200 leading-snug">{c.message}</p>
        </li>
      ))}
    </ul>
  );
}

function Head({ icon, title, tone, right }: { icon: string; title: string; tone: string; right?: React.ReactNode }) {
  return (
    <div className={`px-3 py-2 flex items-center gap-2 ${tone}`}>
      <Icon name={icon} className="text-[19px]" />
      <span className="text-[12.5px] font-semibold text-slate-100 flex-1 min-w-0 truncate">{title}</span>
      {right}
    </div>
  );
}

function RulesView({ c }: { c: ChatChange }) {
  const locked = c.locked || [];
  const total = locked.reduce((n, l) => n + l.count, 0) + (c.mine?.length || 0);
  return (
    <div className="p-3 space-y-3">
      {/* The layers, strongest first, as one stacked bar. */}
      <div>
        <div className="flex h-2.5 rounded-full overflow-hidden bg-slate-800">
          {locked.map(l => (
            <div key={l.layer} title={`${l.label}: ${l.count}`} style={{ width: `${total ? (l.count / total) * 100 : 0}%` }}
              className={l.layer === 'platform' ? 'bg-gradient-to-r from-violet-600 to-fuchsia-500' : 'bg-gradient-to-r from-amber-600 to-orange-500'} />
          ))}
          <div style={{ width: `${total ? ((c.mine?.length || 0) / total) * 100 : 0}%` }} className="bg-gradient-to-r from-sky-600 to-teal-500" />
        </div>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {locked.map(l => (
            <span key={l.layer} className={`text-[10.5px] px-2 py-0.5 rounded-full border inline-flex items-center gap-1 ${LAYER_TONE[l.layer] || LAYER_TONE.workspace}`}>
              <Icon name="lock" className="text-[12px]" />{l.count} {l.label}
            </span>
          ))}
          <span className={`text-[10.5px] px-2 py-0.5 rounded-full border inline-flex items-center gap-1 ${LAYER_TONE.workspace}`}>
            <Icon name="tune" className="text-[12px]" />{c.mine?.length || 0} Eko's own{c.version ? ` · v${c.version}` : ''}
          </span>
        </div>
      </div>
      {c.effective && (
        <div className="grid grid-cols-3 gap-1.5 text-center">
          {[
            ['bedtime', 'Quiet hours', c.effective.quiet_hours],
            ['notifications', 'Reminders a day', c.effective.max_nudges_per_day ?? "Eko's own"],
            ['short_text', 'Longest reply', `${c.effective.max_reply_chars}`],
          ].map(([icon, label, value]) => (
            <div key={String(label)} className="rounded-lg border border-slate-700 bg-slate-950/60 px-1.5 py-2">
              <Icon name={String(icon)} className="text-[16px] text-sky-400" />
              <div className="text-[11.5px] font-semibold text-slate-100 leading-tight mt-0.5 break-words">{String(value)}</div>
              <div className="text-[9.5px] uppercase tracking-wider text-slate-500 mt-0.5">{String(label)}</div>
            </div>
          ))}
        </div>
      )}
      {c.mine && c.mine.length > 0 && (
        <ul className="space-y-1">
          {c.mine.slice(0, 8).map(m => (
            <li key={m.key} className="flex gap-2 text-[11.5px]">
              <span className="text-slate-500 shrink-0 w-28 truncate">{m.label}</span>
              <span className="text-slate-200 break-words min-w-0">{m.value}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TestView({ c }: { c: ChatChange }) {
  const fired = c.fired || [];
  const ok = !fired.length && !c.escalate;
  return (
    <div className="p-3 space-y-2">
      <div className="rounded-lg border border-slate-700 bg-slate-950/60 px-2.5 py-2 text-[11.5px] text-slate-300 italic break-words">
        “{c.text}”
      </div>
      <div className={`flex items-center gap-1.5 text-[12px] font-semibold ${ok ? 'text-emerald-300' : 'text-rose-300'}`}>
        <Icon name={ok ? 'check_circle' : c.direction === 'incoming' ? 'support_agent' : 'gpp_bad'} className="text-[17px]" />
        {ok ? (c.direction === 'incoming' ? 'The bot answers as usual' : 'Would be sent as it is')
          : c.direction === 'incoming' ? 'A person takes this chat' : 'Not sent: a person takes the chat'}
      </div>
      {fired.length > 0 && (
        <ul className="space-y-1">
          {fired.map((f, i) => (
            <li key={`${f.rule_id}-${i}`} className="flex items-center gap-1.5 flex-wrap text-[11px]">
              <span className={`px-1.5 py-0.5 rounded-full border ${LAYER_TONE[f.layer] || LAYER_TONE.workspace}`}>{f.layer_label || f.layer}</span>
              <span className="text-slate-200">{f.title}</span>
              {f.found && <span className="font-mono text-rose-300">“{f.found}”</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** One change card. onDecide and onUndo call the server and replace this card with its answer. */
export function ChangeCard({ change: c, onDecide, onUndo, onNavigate }: {
  change: ChatChange;
  onDecide: (id: string, decision: 'apply' | 'skip') => Promise<void>;
  onUndo: (id: string) => Promise<void>;
  onNavigate: (tab: NavTab) => void;
}) {
  const [busy, setBusy] = useState<'apply' | 'skip' | 'undo' | null>(null);
  const run = async (what: 'apply' | 'skip' | 'undo', fn: () => Promise<void>) => {
    setBusy(what);
    try { await fn(); } finally { setBusy(null); }
  };
  const openTab = (c.open_tab || c.tab) as NavTab | undefined;
  const openBtn = openTab ? (
    <button onClick={() => onNavigate(openTab)}
      className="text-[10.5px] inline-flex items-center gap-0.5 text-sky-300 hover:text-sky-200 cursor-pointer shrink-0">
      Open page<Icon name="chevron_right" className="text-[14px]" />
    </button>
  ) : null;

  if (c.kind === 'proposal') {
    const st = STATUS[c.status || 'proposed'] || STATUS.proposed;
    const waiting = c.status === 'proposed' && !!c.id;
    return (
      <div className="mt-2.5 rounded-xl border border-sky-800/60 bg-slate-900 overflow-hidden">
        <Head icon="edit_note" title={c.summary || c.title || 'Change'} tone="bg-gradient-to-r from-sky-950 to-teal-950"
          right={<span className={`text-[10px] px-1.5 py-0.5 rounded-full border inline-flex items-center gap-1 shrink-0 ${st.cls}`}>
            <Icon name={st.icon} className="text-[12px]" />{st.label}</span>} />
        <div className="p-3 space-y-2.5">
          {c.changes && c.changes.length > 0 && <Rows rows={c.changes} />}
          {c.notes && c.notes.length > 0 && (
            <ul className="space-y-1">
              {c.notes.map((n, i) => (
                <li key={i} className="flex gap-1.5 text-[11px] text-slate-400 leading-snug">
                  <Icon name="info" className="text-[14px] text-sky-400 shrink-0" />{n}
                </li>
              ))}
            </ul>
          )}
          {waiting && (
            <div className="flex gap-2 pt-0.5">
              <button disabled={!!busy} onClick={() => run('apply', () => onDecide(c.id!, 'apply'))}
                className="flex-1 rounded-lg py-2 text-[12.5px] font-bold text-white shadow-sm disabled:opacity-60 cursor-pointer bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 inline-flex items-center justify-center gap-1">
                {busy === 'apply' ? <Spinner /> : <><Icon name="check" className="text-[16px]" />Apply</>}
              </button>
              <button disabled={!!busy} onClick={() => run('skip', () => onDecide(c.id!, 'skip'))}
                className="flex-1 rounded-lg py-2 text-[12.5px] font-semibold border border-slate-600 text-slate-300 hover:bg-slate-800 cursor-pointer disabled:opacity-60">
                {busy === 'skip' ? <Spinner /> : 'Skip'}
              </button>
            </div>
          )}
          {c.status === 'demo' && (
            <p className="flex items-start gap-1.5 rounded-lg bg-violet-950/60 border border-violet-800/60 px-2.5 py-2 text-[11.5px] text-violet-200">
              <Icon name="visibility" className="text-[15px]" />The demo account sees the change and saves nothing.
            </p>
          )}
          {c.status === 'applied' && (
            <div className="flex items-center gap-2">
              <span className="flex-1 text-[11.5px] text-emerald-300 inline-flex items-center gap-1">
                <Icon name="history" className="text-[15px]" />Saved and logged.</span>
              {c.can_undo && c.id && (
                <button disabled={!!busy} onClick={() => run('undo', () => onUndo(c.id!))}
                  className="rounded-lg px-3 py-1.5 text-[11.5px] font-semibold border border-amber-700 text-amber-300 hover:bg-amber-950 cursor-pointer disabled:opacity-60 inline-flex items-center gap-1">
                  {busy === 'undo' ? <Spinner /> : <><Icon name="undo" className="text-[14px]" />Undo</>}
                </button>
              )}
              {openBtn}
            </div>
          )}
          {(c.status === 'undone' || c.status === 'skipped') && openBtn && <div className="flex justify-end">{openBtn}</div>}
        </div>
      </div>
    );
  }

  if (c.kind === 'blocked') {
    return (
      <div className="mt-2.5 rounded-xl border border-rose-800/60 bg-slate-900 overflow-hidden">
        <Head icon="gpp_bad" title={`${c.title || 'Change'}: cannot be saved`} tone="bg-gradient-to-r from-rose-950 to-slate-900" right={openBtn} />
        <div className="p-3 space-y-2.5">
          {c.changes && c.changes.length > 0 && <Rows rows={c.changes} />}
          {c.conflicts && c.conflicts.length > 0 && (
            <div>
              <div className="text-[10.5px] uppercase tracking-wider text-slate-500 font-semibold mb-1">The rule that wins</div>
              <Conflicts items={c.conflicts} />
            </div>
          )}
          {c.note && <p className="text-[11px] text-slate-400 leading-snug">{c.note}</p>}
        </div>
      </div>
    );
  }

  if (c.kind === 'refused' || c.kind === 'locked') {
    return (
      <div className="mt-2.5 rounded-xl border border-amber-800/60 bg-slate-900 overflow-hidden">
        <Head icon="lock" title={c.kind === 'locked' ? 'Locked' : 'Not allowed'} tone="bg-gradient-to-r from-amber-950 to-slate-900" right={openBtn} />
        <p className="p-3 text-[11.5px] text-slate-300 leading-snug">{c.refusal}</p>
      </div>
    );
  }

  if (c.kind === 'problem') {
    return (
      <div className="mt-2.5 rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 flex items-start gap-2">
        <Icon name="help" className="text-[17px] text-amber-400 shrink-0" />
        <p className="text-[11.5px] text-slate-300 leading-snug">DISHA could not make this change. Nothing was saved.</p>
      </div>
    );
  }

  // harness: the rules at a glance, or a test.
  return (
    <div className="mt-2.5 rounded-xl border border-violet-800/60 bg-slate-900 overflow-hidden">
      <Head icon={c.view === 'test' ? 'science' : 'verified_user'} title={c.view === 'test' ? 'Message test' : "Eko's bot rules"}
        tone="bg-gradient-to-r from-violet-950 to-sky-950" right={openBtn} />
      {c.view === 'test' ? <TestView c={c} /> : <RulesView c={c} />}
    </div>
  );
}
