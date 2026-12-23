/**
 * Chat with DISHA's answers as cards (24 Dec 2026), in the style of the Dispositions cards: an
 * icon tile, a bold title, status pills with their label (never colour alone), counts in tabular
 * figures and a link to the screen. Each answer shape has its own card; anything else falls back
 * to the plain text and a styled table. Every card is a bordered rounded-xl box, so the global
 * 3D rule (index.css) lifts it off the page in both themes.
 */
import { useState } from 'react';
import type { ReactNode } from 'react';
import type { NavTab } from '../Header';
import type { ChatAgent, ChatCard, ChatItem, ChatScreen, ChatStat, ChatWorkerGroup, SwitchAction } from '../../api/chat';

export const Icon = ({ name, className = '' }: { name: string; className?: string }) =>
  <span className={`material-symbols-outlined ${className}`} aria-hidden="true">{name}</span>;

/** Gradient tiles with a white icon: the same in both themes, like the Dispositions headers. */
const TILES = [
  'linear-gradient(135deg, #0a3543 0%, #0f6b80 100%)',
  'linear-gradient(135deg, #4c1d95 0%, #7c3aed 100%)',
  'linear-gradient(135deg, #0c4a6e 0%, #0284c7 100%)',
  'linear-gradient(135deg, #065f46 0%, #10b981 100%)',
  'linear-gradient(135deg, #92400e 0%, #f59e0b 100%)',
  'linear-gradient(135deg, #881337 0%, #e11d48 100%)',
  'linear-gradient(135deg, #312e81 0%, #6366f1 100%)',
];
const tileFor = (key: string) => TILES[Array.from(key).reduce((n, c) => n + c.charCodeAt(0), 0) % TILES.length];

const AGENT_ICON: Record<string, string> = {
  bot_reply_disposition: 'mark_chat_read', bot_faq: 'quiz', template_writer: 'edit_note', business_agent: 'table_view',
  inbox_ready_reply: 'quickreply', campaign_sending: 'campaign', bot_coach: 'school', bot_nudges: 'notifications_active',
  followups: 'event_repeat', auto_replies: 'waving_hand', invest_video: 'smart_display', claude_answers: 'auto_awesome',
  digilocker: 'verified_user', digilocker_aadhaar: 'fingerprint', digilocker_pan: 'credit_card', digilocker_dl: 'directions_car',
  chat_documents: 'description', disha_chat_claude: 'forum',
};
const agentIcon = (key: string) => AGENT_ICON[key] || 'smart_toy';

const KIND: Record<string, { icon: string; label: string }> = {
  table: { icon: 'table_chart', label: 'Table' }, file: { icon: 'description', label: 'File' },
  function: { icon: 'function', label: 'Function' }, route: { icon: 'api', label: 'API' }, tab: { icon: 'tab', label: 'Screen' },
  component: { icon: 'widgets', label: 'Component' }, doc: { icon: 'menu_book', label: 'Doc' },
  agent: { icon: 'smart_toy', label: 'Agent' }, context: { icon: 'psychology', label: 'Context' },
  worker: { icon: 'engineering', label: 'Worker' },
};

const human = (key: string) => key.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());

export function Tile({ icon, seed, size = 'h-9 w-9', text = 'text-[19px]' }: { icon: string; seed: string; size?: string; text?: string }) {
  return (
    <span className={`${size} shrink-0 rounded-lg flex items-center justify-center text-white disha-tile`} style={{ background: tileFor(seed) }}>
      <Icon name={icon} className={text} />
    </span>
  );
}

export function StatePill({ on, small }: { on: boolean; small?: boolean }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border font-bold tracking-wide ${small ? 'px-1.5 py-px text-[9.5px]' : 'px-2 py-0.5 text-[10.5px]'} ${
      on ? 'bg-emerald-950 border-emerald-800/70 text-emerald-300' : 'bg-rose-950 border-rose-800/70 text-rose-300'}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${on ? 'bg-emerald-400 disha-live' : 'bg-rose-400'}`} />{on ? 'ON' : 'OFF'}
    </span>
  );
}

/** **bold** and `code`, nothing else: answers are shown as text, never as HTML. */
export function Inline({ text }: { text: string }) {
  return (
    <>
      {text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean).map((part, i) => {
        if (part.startsWith('**') && part.endsWith('**'))
          return <strong key={i} className="font-semibold text-slate-50">{part.slice(2, -2)}</strong>;
        if (part.startsWith('`') && part.endsWith('`'))
          return <code key={i} className="px-1 py-0.5 rounded bg-slate-800 text-sky-300 text-[11px]">{part.slice(1, -1)}</code>;
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}

export function Text({ text }: { text: string }) {
  return (
    <div className="space-y-1.5 leading-relaxed">
      {text.split('\n').filter(l => l.trim()).map((line, i) =>
        /^\s*[-•]\s+/.test(line)
          ? <div key={i} className="flex gap-1.5"><span className="text-sky-400">•</span><span><Inline text={line.replace(/^\s*[-•]\s+/, '')} /></span></div>
          : <p key={i}><Inline text={line} /></p>)}
    </div>
  );
}

function More({ total, shown, open, onToggle }: { total: number; shown: number; open: boolean; onToggle: () => void }) {
  if (total <= shown) return null;
  return (
    <button onClick={onToggle}
      className="w-full mt-1.5 inline-flex items-center justify-center gap-1 rounded-lg py-1.5 text-[11.5px] font-semibold text-sky-300 hover:bg-slate-800/70 cursor-pointer">
      <Icon name={open ? 'expand_less' : 'expand_more'} className="text-[16px]" />
      {open ? 'Kam dikhao' : `Sab ${total} dikhao`}
    </button>
  );
}

/** A big figure with its icon: "54 tables", "18 agents (17 ON · 1 OFF)". */
export function StatHero({ stat }: { stat: ChatStat }) {
  const split = typeof stat.on === 'number' && typeof stat.off === 'number' && stat.value > 0;
  return (
    <div className="mt-2.5 rounded-xl border border-slate-700/70 bg-slate-950/60 p-3 flex items-center gap-3">
      <Tile icon={stat.icon || 'insights'} seed={stat.label} size="h-11 w-11" text="text-[22px]" />
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-1.5">
          <span className="text-[26px] leading-none font-bold tabular-nums text-slate-50 font-heading">{stat.value.toLocaleString('en-IN')}</span>
          <span className="text-[12px] font-semibold uppercase tracking-wider text-slate-400">{stat.label}</span>
        </div>
        {split && (
          <>
            <div className="mt-2 h-2 rounded-full overflow-hidden flex bg-slate-800" role="img" aria-label={`${stat.on} on, ${stat.off} off`}>
              <div className="bg-emerald-500 h-full" style={{ width: `${(stat.on! / stat.value) * 100}%` }} />
              <div className="bg-rose-500 h-full" style={{ width: `${(stat.off! / stat.value) * 100}%` }} />
            </div>
            <div className="mt-1 flex gap-3 text-[11px] text-slate-400">
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-emerald-500" />ON <b className="tabular-nums text-slate-200">{stat.on}</b></span>
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-rose-500" />OFF <b className="tabular-nums text-slate-200">{stat.off}</b></span>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/** Every agent as its own card: tile, name, ON/OFF, what it does, its workers. Tap to ask about it. */
export function AgentGrid({ agents, onAsk }: { agents: ChatAgent[]; onAsk: (q: string) => void }) {
  const [all, setAll] = useState(false);
  const list = all ? agents : agents.slice(0, 6);
  return (
    <div className="mt-2.5">
      <ul className="grid gap-2">
        {list.map(a => (
          <li key={a.key}>
            <button onClick={() => onAsk(`${a.label} kya karta hai?`)} title={`${a.label}: aur jaaniye`}
              className="w-full text-left rounded-xl border border-slate-700/70 bg-slate-900 p-2.5 flex items-start gap-2.5 hover:border-sky-500/50 transition-colors cursor-pointer group">
              <Tile icon={agentIcon(a.key)} seed={a.key} />
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-1.5">
                  <span className="text-[13px] font-semibold text-slate-100 truncate">{a.label}</span>
                  <span className="ml-auto shrink-0"><StatePill on={a.on} small /></span>
                </span>
                <span className="block text-[11.5px] text-slate-400 leading-snug mt-0.5 line-clamp-2">{a.does}</span>
                {!!a.workers && (
                  <span className="mt-1 inline-flex items-center gap-1 text-[10.5px] text-violet-300">
                    <Icon name="engineering" className="text-[13px]" />{a.workers} worker{a.workers === 1 ? '' : 's'}
                  </span>
                )}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <More total={agents.length} shown={6} open={all} onToggle={() => setAll(!all)} />
    </div>
  );
}

/** One agent in full: hero band, model, what on and off mean, its workers. */
export function AgentDetail({ agent }: { agent: NonNullable<ChatCard['agent']> }) {
  return (
    <div className="mt-2.5 rounded-xl border border-slate-700/70 bg-slate-900 overflow-hidden">
      <div className="px-3 py-2.5 flex items-center gap-2.5 text-white" style={{ background: tileFor(agent.key) }}>
        <span className="h-9 w-9 rounded-lg bg-white/15 flex items-center justify-center"><Icon name={agentIcon(agent.key)} className="text-[20px]" /></span>
        <div className="min-w-0 flex-1">
          <div className="text-[14px] font-bold leading-tight truncate">{agent.label}</div>
          {agent.model && <div className="text-[10.5px] text-white/75 truncate">{agent.model}</div>}
        </div>
        <span className={`rounded-full px-2 py-0.5 text-[10.5px] font-bold ${agent.on ? 'bg-emerald-400/90 text-emerald-950' : 'bg-white/85 text-rose-700'}`}>{agent.on ? 'ON' : 'OFF'}</span>
      </div>
      <div className="p-3 space-y-2 text-[12px]">
        <Row icon="toggle_on" tint="text-emerald-300" label="ON par" text={agent.on_means} />
        <Row icon="toggle_off" tint="text-rose-300" label="OFF par" text={agent.off_means} />
        {agent.workers.length > 0 && (
          <div>
            <div className="text-[10.5px] uppercase tracking-wider text-slate-500 mb-1">Workers</div>
            <div className="flex flex-wrap gap-1">
              {agent.workers.map(w => <WorkerChip key={w} name={w} />)}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function Row({ icon, tint, label, text }: { icon: string; tint: string; label: string; text?: string }) {
  if (!text) return null;
  return (
    <div className="flex gap-2">
      <Icon name={icon} className={`text-[18px] ${tint}`} />
      <div className="min-w-0"><span className="font-semibold text-slate-200">{label}: </span><span className="text-slate-400">{text}</span></div>
    </div>
  );
}

const WorkerChip = ({ name }: { name: string }) => (
  <span className="inline-flex items-center gap-1 rounded-full border border-violet-800/60 bg-violet-950 px-2 py-0.5 text-[11px] text-violet-200">
    <Icon name="engineering" className="text-[12px]" />{human(name)}
  </span>
);

/** Workers grouped under the agent that runs them. */
export function WorkerGroups({ groups, onAsk }: { groups: ChatWorkerGroup[]; onAsk: (q: string) => void }) {
  const [all, setAll] = useState(false);
  const list = all ? groups : groups.slice(0, 5);
  return (
    <div className="mt-2.5">
      <div className="grid gap-2">
        {list.map(g => (
          <div key={g.key} className="rounded-xl border border-slate-700/70 bg-slate-900 p-2.5">
            <div className="flex items-center gap-2 mb-1.5">
              <Tile icon={g.switch ? agentIcon(g.switch) : 'hub'} seed={g.switch || g.key} size="h-7 w-7" text="text-[16px]" />
              <span className="text-[12.5px] font-semibold text-slate-100 flex-1 truncate">{g.label}</span>
              <span className="text-[11px] tabular-nums font-bold text-violet-300">{g.workers.length}</span>
            </div>
            <div className="flex flex-wrap gap-1">{g.workers.map(w => <WorkerChip key={w} name={w} />)}</div>
            {g.switch && (
              <button onClick={() => onAsk(`${g.label} kya karta hai?`)} className="mt-1.5 text-[11px] text-sky-300 hover:underline cursor-pointer">
                {g.label} ke baare mein →
              </button>
            )}
          </div>
        ))}
      </div>
      <More total={groups.length} shown={5} open={all} onToggle={() => setAll(!all)} />
    </div>
  );
}

/** A path, or path:line, as a chip that copies itself. */
export function PathChip({ path }: { path: string }) {
  const [copied, setCopied] = useState(false);
  const [file, line] = path.split(/:(?=\d+$)/);
  const copy = () => {
    navigator.clipboard?.writeText(path).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1200); }).catch(() => undefined);
  };
  return (
    <button onClick={copy} title={copied ? 'Copied' : `${path} (copy)`}
      className="inline-flex items-center gap-1 max-w-full rounded-md border border-slate-700/70 bg-slate-950/70 px-1.5 py-0.5 font-mono text-[10.5px] text-slate-400 hover:text-slate-200 cursor-pointer">
      <Icon name={copied ? 'check' : 'description'} className="text-[12px]" />
      <span className="truncate">{file}</span>
      {line && <span className="shrink-0 rounded bg-sky-950 px-1 text-sky-300">:{line}</span>}
    </button>
  );
}

/** Tables: name, model, live rows, file (the count answer's table). */
export function TableList({ rows }: { rows: (string | number)[][] }) {
  const [all, setAll] = useState(false);
  const [q, setQ] = useState('');
  const found = q ? rows.filter(r => String(r[0]).includes(q.toLowerCase()) || String(r[1]).toLowerCase().includes(q.toLowerCase())) : rows;
  const list = all || q ? found : found.slice(0, 6);
  return (
    <div className="mt-2.5">
      {rows.length > 6 && (
        <div className="relative mb-2">
          <Icon name="search" className="absolute left-2 top-1/2 -translate-y-1/2 text-[15px] text-slate-500" />
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="Table dhoondho…"
            className="w-full h-8 pl-7 pr-2 rounded-lg bg-slate-950 border border-slate-700 text-[12px] text-slate-100 placeholder:text-slate-500 outline-none focus:border-sky-500/60" />
        </div>
      )}
      <ul className="grid gap-1.5">
        {list.map(r => (
          <li key={String(r[0])} className="rounded-xl border border-slate-700/70 bg-slate-900 p-2.5 flex items-center gap-2.5">
            <Tile icon="table_chart" seed={String(r[0])} size="h-8 w-8" text="text-[17px]" />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5">
                <span className="font-mono text-[12px] font-semibold text-slate-100 truncate">{r[0]}</span>
                <span className="ml-auto shrink-0 text-[11px] text-slate-400"><b className="tabular-nums text-sky-300">{r[2]}</b> rows</span>
              </div>
              <div className="flex items-center gap-1.5 mt-0.5 min-w-0">
                <span className="text-[10.5px] text-violet-300 shrink-0">{r[1]}</span>
                {r[3] && <PathChip path={String(r[3])} />}
              </div>
            </div>
          </li>
        ))}
        {!list.length && <li className="text-center text-[12px] text-slate-500 py-3">Koi table nahi mili.</li>}
      </ul>
      {!q && <More total={rows.length} shown={6} open={all} onToggle={() => setAll(!all)} />}
    </div>
  );
}

/** Search results and "which table" answers: kind, title, what it is, path:line. The first is the best. */
export function ResultList({ items, onNavigate }: { items: (ChatItem & { meta?: string })[]; onNavigate: (tab: NavTab) => void }) {
  return (
    <ul className="mt-2.5 grid gap-1.5">
      {items.map((it, i) => {
        const k = KIND[it.kind || 'table'] || KIND.file;
        return (
          <li key={`${it.title}-${i}`}
            className={`rounded-xl border p-2.5 ${i === 0 ? 'border-sky-500/40 bg-sky-950/40' : 'border-slate-700/70 bg-slate-900'}`}>
            <div className="flex items-start gap-2.5">
              <Tile icon={k.icon} seed={it.kind || 'table'} size="h-8 w-8" text="text-[17px]" />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="text-[12.5px] font-semibold text-slate-100 break-all">{it.title}</span>
                  {i === 0 && <span className="shrink-0 rounded-full bg-sky-600 px-1.5 py-px text-[9.5px] font-bold text-white">BEST</span>}
                  <span className="ml-auto shrink-0 text-[9.5px] uppercase tracking-wider text-slate-500">{k.label}</span>
                </div>
                {it.sub && <p className="text-[11.5px] text-slate-400 leading-snug mt-0.5 line-clamp-3">{it.sub}</p>}
                {it.meta && <p className="text-[10.5px] text-slate-500 mt-0.5 line-clamp-2">{it.meta}</p>}
                <div className="mt-1 flex flex-wrap items-center gap-1">
                  {it.file && <PathChip path={it.file} />}
                  {it.tab && (
                    <button onClick={() => onNavigate(it.tab as NavTab)}
                      className="inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[10.5px] font-semibold text-sky-300 hover:bg-sky-950 cursor-pointer">
                      <Icon name="open_in_new" className="text-[12px]" />Kholo
                    </button>
                  )}
                </div>
              </div>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** Key/value facts (older agent answers sent these as items with no file). */
export function FactList({ items }: { items: ChatItem[] }) {
  return (
    <div className="mt-2.5 rounded-xl border border-slate-700/70 bg-slate-900 divide-y divide-slate-800">
      {items.map((it, i) => (
        <div key={i} className="px-3 py-2 text-[12px]">
          <div className="text-[10.5px] uppercase tracking-wider text-slate-500">{it.title}</div>
          <div className="text-slate-300 leading-snug">{it.sub}</div>
        </div>
      ))}
    </div>
  );
}

/** A screen of the website: what it is for and a button to open it. */
export function ScreenCard({ screen, onNavigate }: { screen: ChatScreen; onNavigate: (tab: NavTab) => void }) {
  return (
    <div className="mt-2.5 rounded-xl border border-slate-700/70 bg-slate-900 overflow-hidden">
      <div className="px-3 py-3 flex items-center gap-3 text-white" style={{ background: 'linear-gradient(120deg, #0a3543 0%, #16435a 55%, #1d5a6e 100%)' }}>
        <span className="h-10 w-10 rounded-xl bg-white/15 flex items-center justify-center"><Icon name={screen.icon || 'web'} className="text-[22px]" /></span>
        <div className="min-w-0 flex-1">
          <div className="text-[14.5px] font-bold leading-tight">{screen.label}</div>
          <div className="text-[10.5px] uppercase tracking-wider text-white/70">{screen.section}</div>
        </div>
      </div>
      <div className="p-3">
        <p className="text-[12.5px] text-slate-300 leading-relaxed">{screen.about}</p>
        <button onClick={() => onNavigate(screen.id)}
          className="mt-2.5 w-full inline-flex items-center justify-center gap-1.5 rounded-lg py-2 text-[12.5px] font-semibold text-white disha-cta cursor-pointer">
          <Icon name="open_in_new" className="text-[16px]" />{screen.label} kholo
        </button>
      </div>
    </div>
  );
}

/** The switch: current state → new state, what changes, and Haan / Cancel. Admins only. */
export function SwitchConfirm({ action, done, busy, onConfirm, onCancel }: {
  action: SwitchAction; done?: 'confirmed' | 'cancelled'; busy: boolean; onConfirm: () => void; onCancel: () => void;
}) {
  const on = action.to;
  return (
    <div className={`mt-2.5 rounded-xl border bg-slate-900 overflow-hidden ${on ? 'border-emerald-700/60' : 'border-amber-700/60'}`}>
      <div className={`px-3 py-2 flex items-center gap-2 ${on ? 'bg-emerald-950' : 'bg-amber-950'}`}>
        <Icon name={on ? 'toggle_on' : 'toggle_off'} className={`text-[22px] ${on ? 'text-emerald-300' : 'text-amber-300'}`} />
        <span className="text-[12.5px] font-semibold text-slate-100 flex-1 truncate">{action.label}</span>
        <span className="text-[10px] uppercase tracking-wider text-slate-400">{action.kind === 'agent' ? 'Agent' : 'Context'}</span>
      </div>
      <div className="p-3">
        <div className="flex items-center justify-center gap-3">
          <StatePill on={action.current} />
          <Icon name="arrow_forward" className="text-[18px] text-slate-500" />
          <StatePill on={on} />
        </div>
        <p className="mt-2 text-[11.5px] text-slate-400 leading-snug text-center">{action.change}</p>
        {done ? (
          <p className={`mt-2.5 flex items-center justify-center gap-1 text-[12px] font-semibold ${done === 'confirmed' ? 'text-emerald-300' : 'text-slate-400'}`}>
            <Icon name={done === 'confirmed' ? 'check_circle' : 'block'} className="text-[16px]" />
            {done === 'confirmed' ? 'Ho gaya. Agent quality → Controls mein bhi dikhega.' : 'Cancel kiya. Kuch nahi badla.'}
          </p>
        ) : action.allowed ? (
          <div className="mt-3 flex gap-2">
            <button disabled={busy} onClick={onConfirm}
              className={`flex-1 rounded-lg py-2 text-[12.5px] font-bold text-white shadow-sm disabled:opacity-60 cursor-pointer ${on ? 'bg-emerald-600 hover:bg-emerald-500' : 'bg-amber-600 hover:bg-amber-500'}`}>
              {busy ? <span className="inline-block h-3.5 w-3.5 border-2 border-white border-t-transparent rounded-full animate-spin align-middle" /> : `Haan, ${on ? 'ON' : 'OFF'} karo`}
            </button>
            <button disabled={busy} onClick={onCancel}
              className="flex-1 rounded-lg py-2 text-[12.5px] font-semibold border border-slate-600 text-slate-300 hover:bg-slate-800 cursor-pointer">
              Cancel
            </button>
          </div>
        ) : (
          <p className="mt-2.5 flex items-start gap-1.5 rounded-lg bg-slate-950/70 px-2.5 py-2 text-[11.5px] text-slate-400">
            <Icon name="lock" className="text-[15px] text-slate-500" />{action.why}
          </p>
        )}
      </div>
    </div>
  );
}

/** Any other table (routes per file, modules, tabs). */
export function PlainTable({ table }: { table: NonNullable<ChatCard['table']> }) {
  const [all, setAll] = useState(false);
  const rows = all ? table.rows : table.rows.slice(0, 8);
  return (
    <div className="mt-2.5 rounded-xl border border-slate-700/70 bg-slate-900 overflow-hidden">
      <div className="max-h-72 overflow-auto">
        <table className="w-full text-[11.5px]">
          <thead className="sticky top-0 bg-slate-800 text-slate-300">
            <tr>{table.columns.map(c => <th key={c} className="text-left font-semibold px-2.5 py-1.5 whitespace-nowrap">{c}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-slate-800 align-top">
                {r.map((v, j) => {
                  const s = String(v);
                  return (
                    <td key={j} className={`px-2.5 py-1.5 ${j === 0 ? 'text-slate-100 font-medium' : 'text-slate-400'} ${typeof v === 'number' ? 'tabular-nums text-right' : ''}`}>
                      {s === 'ON' || s === 'OFF' ? <StatePill on={s === 'ON'} small /> : s}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {table.rows.length > 8 && <div className="border-t border-slate-800"><More total={table.rows.length} shown={8} open={all} onToggle={() => setAll(!all)} /></div>}
    </div>
  );
}

export function TierBadge({ card }: { card: ChatCard }) {
  if (card.tier === 'claude') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold tracking-wide text-white disha-claude-badge">
        <Icon name="auto_awesome" className="text-[12px]" />{card.cached ? 'Claude · saved' : 'Claude'}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold tracking-wide bg-emerald-950 text-emerald-300 border border-emerald-800/60">
      <Icon name="bolt" className="text-[12px]" />Instant
      {typeof card.ms === 'number' && <span className="font-normal opacity-80">· {card.ms < 1 ? '<1' : Math.round(card.ms)} ms</span>}
    </span>
  );
}

/** The whole answer: text, then its card, then the action, links and follow-up questions. */
export function AnswerBody({ card, done, busy, onNavigate, onAsk, onConfirm, onCancel }: {
  card: ChatCard; done?: 'confirmed' | 'cancelled'; busy: boolean;
  onNavigate: (tab: NavTab) => void; onAsk: (q: string) => void; onConfirm: () => void; onCancel: () => void;
}) {
  const action = card.action && !card.action.noop ? card.action : null;
  const items = card.items || [];
  const intent = card.intent || '';
  let body: ReactNode = null;
  if (card.agent) body = <AgentDetail agent={card.agent} />;
  else if (card.agents?.length) body = <AgentGrid agents={card.agents} onAsk={onAsk} />;
  else if (card.groups?.length) body = <WorkerGroups groups={card.groups} onAsk={onAsk} />;
  else if (card.screen) body = <ScreenCard screen={card.screen} onNavigate={onNavigate} />;
  else if (intent === 'count_tables' && card.table) body = <TableList rows={card.table.rows} />;
  else if (items.length && items.some(i => i.file || i.kind)) body = <ResultList items={items} onNavigate={onNavigate} />;
  else if (items.length) body = <FactList items={items} />;
  else if (card.table?.rows.length) body = <PlainTable table={card.table} />;
  const screenLink = card.screen?.id;
  const links = (card.links || []).filter(l => l.tab !== screenLink);

  return (
    <div>
      <Text text={card.text} />
      {card.stat && !card.agent && <StatHero stat={card.stat} />}
      {body}
      {action && <SwitchConfirm action={action} done={done} busy={busy} onConfirm={onConfirm} onCancel={onCancel} />}
      {links.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {links.map(l => (
            <button key={l.tab} onClick={() => onNavigate(l.tab)}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[12px] font-semibold text-white disha-cta cursor-pointer">
              <Icon name={l.icon || 'open_in_new'} className="text-[15px]" />{l.label} kholo
            </button>
          ))}
        </div>
      )}
      {card.suggestions && card.suggestions.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {card.suggestions.map(s => (
            <button key={s} onClick={() => onAsk(s)}
              className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-950/60 px-2.5 py-1 text-[11.5px] text-slate-300 hover:border-sky-500/60 hover:text-sky-200 cursor-pointer">
              <Icon name="north_east" className="text-[12px] text-slate-500" />{s}
            </button>
          ))}
        </div>
      )}
      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        <TierBadge card={card} />
        {card.sources && card.sources.slice(0, 2).map(s => (
          <span key={s} title={s} className="max-w-[180px] truncate text-[10px] font-mono text-slate-500">{s}</span>
        ))}
      </div>
    </div>
  );
}
