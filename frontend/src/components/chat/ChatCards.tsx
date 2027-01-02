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
import { Inline, Markdown } from './Markdown';
import type { ChatAgent, ChatCard, ChatLink, ChatItem, ChatRank, ChatScreen, ChatStat, ChatWorkerGroup, SwitchAction } from '../../api/chat';

import { Icon } from './Icon';
import { ChangeCard } from './ChangeCards';
export { Icon };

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

/** The answer text: rendered as markdown (chat/Markdown), never as HTML. */
export function Text({ text }: { text: string }) {
  return <Markdown text={text} />;
}
export { Inline };

function More({ total, shown, open, onToggle }: { total: number; shown: number; open: boolean; onToggle: () => void }) {
  if (total <= shown) return null;
  return (
    <button onClick={onToggle}
      className="w-full mt-1.5 inline-flex items-center justify-center gap-1 rounded-lg py-1.5 text-[11.5px] font-semibold text-sky-300 hover:bg-slate-800/70 cursor-pointer">
      <Icon name={open ? 'expand_less' : 'expand_more'} className="text-[16px]" />
      {open ? 'Show less' : `Show all ${total}`}
    </button>
  );
}

/** A ring gauge: the share that is ON, with the figure in the middle. */
export function Gauge({ value, total, label }: { value: number; total: number; label: string }) {
  const pct = total > 0 ? Math.max(0, Math.min(1, value / total)) : 0;
  const r = 22, c = 2 * Math.PI * r;
  return (
    <svg viewBox="0 0 56 56" className="h-16 w-16 shrink-0 -rotate-90" role="img" aria-label={`${Math.round(pct * 100)}% ${label}`}>
      <defs>
        <linearGradient id="disha-gauge" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#34d399" /><stop offset="100%" stopColor="#0ea5e9" />
        </linearGradient>
      </defs>
      <circle cx="28" cy="28" r={r} fill="none" strokeWidth="6" className="stroke-slate-800" />
      <circle cx="28" cy="28" r={r} fill="none" strokeWidth="6" stroke="url(#disha-gauge)" strokeLinecap="round"
        strokeDasharray={`${c * pct} ${c}`} className="disha-gauge-arc" />
      <text x="28" y="28" transform="rotate(90 28 28)" textAnchor="middle" dominantBaseline="central"
        className="fill-slate-50 font-bold tabular-nums" style={{ fontSize: 12 }}>{Math.round(pct * 100)}%</text>
    </svg>
  );
}

/** A big figure with its icon: "54 tables", "18 agents (17 ON · 1 OFF)" with a gauge. */
export function StatHero({ stat }: { stat: ChatStat }) {
  const split = typeof stat.on === 'number' && typeof stat.off === 'number' && stat.value > 0;
  const value = typeof stat.value === 'number' ? stat.value : Number(stat.value) || 0;
  return (
    <div className="disha-stat mt-2.5 rounded-xl border border-slate-700/70 p-3 flex items-center gap-3">
      <Tile icon={stat.icon || 'insights'} seed={stat.label || 'stat'} size="h-11 w-11" text="text-[22px]" />
      <div className="min-w-0 flex-1">
        <div className="text-[10.5px] font-semibold uppercase tracking-wider text-slate-400 truncate">{stat.label}</div>
        <div className="text-[28px] leading-none font-bold tabular-nums text-slate-50 font-heading disha-num">{stat.prefix || ''}{value.toLocaleString('en-IN')}</div>
        {split && (
          <div className="mt-1.5 flex gap-3 text-[11px] text-slate-400">
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-emerald-500" />ON <b className="tabular-nums text-slate-200">{stat.on}</b></span>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-rose-500" />OFF <b className="tabular-nums text-slate-200">{stat.off}</b></span>
          </div>
        )}
      </div>
      {split && <Gauge value={stat.on!} total={stat.value} label="on" />}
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
            <button onClick={() => onAsk(`What does ${a.label} do?`)} title={`${a.label}: tell me more`}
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
        <Row icon="toggle_on" tint="text-emerald-300" label="When ON" text={agent.on_means} />
        <Row icon="toggle_off" tint="text-rose-300" label="When OFF" text={agent.off_means} />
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
              <button onClick={() => onAsk(`What does ${g.label} do?`)} className="mt-1.5 text-[11px] text-sky-300 hover:underline cursor-pointer">
                More about {g.label} →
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
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="Find a table…"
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
        {!list.length && <li className="text-center text-[12px] text-slate-500 py-3">No table matches.</li>}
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
        const k = KIND[it.kind || 'table'] || { icon: 'category', label: human(it.kind || 'item') };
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
                      <Icon name="open_in_new" className="text-[12px]" />Open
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
          <Icon name="open_in_new" className="text-[16px]" />Open {screen.label}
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
            {done === 'confirmed' ? 'Done. You will see it in Agent quality → Controls too.' : 'Cancelled. Nothing changed.'}
          </p>
        ) : action.allowed ? (
          <div className="mt-3 flex gap-2">
            <button disabled={busy} onClick={onConfirm}
              className={`flex-1 rounded-lg py-2 text-[12.5px] font-bold text-white shadow-sm disabled:opacity-60 cursor-pointer ${on ? 'bg-emerald-600 hover:bg-emerald-500' : 'bg-amber-600 hover:bg-amber-500'}`}>
              {busy ? <span className="inline-block h-3.5 w-3.5 border-2 border-white border-t-transparent rounded-full animate-spin align-middle" /> : `Yes, turn ${on ? 'ON' : 'OFF'}`}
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

/** Medals for the top three; the bars and the winner's steps in the same colours in both themes. */
const MEDALS = [
  'linear-gradient(135deg, #b45309 0%, #fbbf24 100%)',
  'linear-gradient(135deg, #475569 0%, #cbd5e1 100%)',
  'linear-gradient(135deg, #7c2d12 0%, #f97316 100%)',
];
const BAR = { top: 'linear-gradient(90deg, #f59e0b, #fcd34d)', rest: 'linear-gradient(90deg, #0284c7, #38bdf8)', worst: 'linear-gradient(90deg, #be123c, #fb7185)' };
const STEP = ['#0ea5e9', '#6366f1', '#8b5cf6', '#10b981', '#f59e0b'];
const pctOf = (r?: number) => (typeof r === 'number' ? `${r >= 1 || r === 0 ? r.toFixed(1) : r.toFixed(2)}%` : '–');
const inr = (n?: number) => (n || 0).toLocaleString('en-IN');

/** How far people got with the winner: Sent → Replied → Applying → Qualified → Leads. */
function RankFunnel({ funnel }: { funnel: NonNullable<ChatRank['funnel']> }) {
  const sent = Math.max(1, funnel.values[0] || 0);
  return (
    <div className="mt-3 border-t border-slate-800 pt-2.5">
      <div className="flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-slate-400">
        <Icon name="filter_alt" className="text-[14px] text-sky-400" />
        <span className="truncate">How far people got · <span className="normal-case tracking-normal text-slate-200">{funnel.name}</span></span>
      </div>
      <div className="mt-1.5 grid grid-cols-5 gap-1.5">
        {funnel.labels.map((label, i) => {
          const v = funnel.values[i] || 0;
          return (
            <div key={label} className="rounded-lg border border-slate-800 bg-slate-950/40 px-1 py-1.5 text-center">
              <div className="text-[13px] font-bold tabular-nums text-slate-50 disha-num">{inr(v)}</div>
              <div className="text-[9.5px] text-slate-400 truncate">{label}</div>
              <div className="mx-1 mt-1 h-1 rounded-full bg-slate-800 overflow-hidden">
                <div className="h-full rounded-full" style={{ width: `${v ? Math.max((v / sent) * 100, 8) : 0}%`, background: STEP[i % STEP.length] }} />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** A ranking: medals for the top three, a bar for each row, how many were sent and the rate, then
 * how far people got with the winner. */
export function RankList({ rank }: { rank: ChatRank }) {
  const [all, setAll] = useState(false);
  const shown = 5;
  const rows = all ? rank.rows : rank.rows.slice(0, shown);
  const byRate = rank.order !== 'most';
  const top = Math.max(byRate ? 0.0001 : 1, ...rank.rows.map(r => (byRate ? r.rate ?? 0 : r.value)));
  return (
    <div className="disha-stat mt-2.5 rounded-xl border border-slate-700/70 p-3">
      <div className="flex items-center gap-2 text-[10.5px] font-semibold uppercase tracking-wider text-slate-400">
        <Icon name={rank.order === 'worst' ? 'trending_down' : 'leaderboard'} className={`text-[15px] ${rank.order === 'worst' ? 'text-rose-400' : 'text-amber-400'}`} />
        <span className="truncate">{rank.dim} · {rank.measure}{byRate ? ' rate' : ''}</span>
        <span className="ml-auto shrink-0 rounded-full border border-slate-700 px-2 py-0.5 normal-case tracking-normal text-slate-300">{rank.window}</span>
      </div>
      <ol className="mt-2.5 space-y-2">
        {rows.map((r, i) => {
          const figure = byRate ? r.rate ?? 0 : r.value;
          const medal = rank.order !== 'worst' && i < 3 && figure > 0;
          return (
            <li key={`${r.name}-${i}`} className="flex items-center gap-2.5">
              <span className="disha-tile grid h-7 w-7 shrink-0 place-items-center rounded-lg text-[12px] font-bold text-white"
                style={{ background: medal ? MEDALS[i] : rank.order === 'worst' && i === 0 ? MEDALS[2] : TILES[0] }}>
                {medal && i === 0 ? <Icon name="emoji_events" className="text-[16px]" /> : i + 1}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                  <span className="truncate text-[12.5px] font-semibold text-slate-100" title={r.name}>{r.name}</span>
                  <span className="ml-auto shrink-0 text-[13px] font-bold tabular-nums text-slate-50">{byRate ? pctOf(r.rate) : inr(r.value)}</span>
                </div>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-800">
                  <div className="h-full rounded-full" style={{
                    width: `${figure > 0 ? Math.max((figure / top) * 100, 4) : 0}%`,
                    background: rank.order === 'worst' ? BAR.worst : i === 0 ? BAR.top : BAR.rest,
                  }} />
                </div>
                {typeof r.sent === 'number' && (
                  <div className="mt-0.5 text-[10.5px] tabular-nums text-slate-500">
                    {byRate ? `${inr(r.value)} of ${inr(r.sent)} sent` : `of ${inr(r.sent)} sent · ${pctOf(r.rate)}`}
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>
      <More total={rank.rows.length} shown={shown} open={all} onToggle={() => setAll(!all)} />
      {rank.funnel && <RankFunnel funnel={rank.funnel} />}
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
              <tr key={i} className="border-t border-slate-800 align-top odd:bg-slate-950/30 hover:bg-slate-800/40">
                {r.map((v, j) => {
                  const s = String(v);
                  return (
                    <td key={j} className={`px-2.5 py-1.5 ${j === 0 ? 'text-slate-100 font-medium' : 'text-slate-400'} ${typeof v === 'number' ? 'tabular-nums text-right' : ''}`}>
                      {s === 'ON' || s === 'OFF' ? <StatePill on={s === 'ON'} small /> : /^https?:\/\//.test(s) ? <a href={s} target="_blank" rel="noopener noreferrer" className="disha-link break-all">{s}</a> : s}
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

/** Card fields this file knows; anything else a newer server sends is drawn by Extras. */
const KNOWN = new Set(['tier', 'lang', 'text', 'table', 'items', 'links', 'sources', 'action', 'suggestions', 'intent', 'ms', 'cached',
  'pending', 'context_tokens', 'claude', 'stat', 'agents', 'groups', 'agent', 'screen', 'rank', 'id', 'status', 'question', 'error',
  // metadata the answer text already states, and failure diagnostics meant for the server log
  'live', 'reason', 'subtype', 'detail']);

const isPlain = (v: unknown): v is string | number | boolean => ['string', 'number', 'boolean'].includes(typeof v);
const labelOf = (o: Record<string, unknown>) => String(o.label ?? o.title ?? o.name ?? o.key ?? '');

/** Fields a newer server adds to a card: numbers as stat tiles, words as facts, lists as chips or rows. */
export function Extras({ card }: { card: ChatCard }) {
  const extra = Object.entries(card as unknown as Record<string, unknown>)
    .filter(([k, v]) => !KNOWN.has(k) && v !== null && v !== undefined && v !== '' && !(Array.isArray(v) && !v.length));
  if (!extra.length) return null;
  const nums: [string, number][] = [];
  const facts: [string, string][] = [];
  const chips: [string, string[]][] = [];
  const rows: [string, Record<string, unknown>[]][] = [];
  for (const [k, v] of extra.slice(0, 8)) {
    if (typeof v === 'number') nums.push([k, v]);
    else if (isPlain(v)) facts.push([k, String(v)]);
    else if (Array.isArray(v) && v.every(isPlain)) chips.push([k, v.map(String)]);
    else if (Array.isArray(v) && v.every(x => x && typeof x === 'object')) rows.push([k, v as Record<string, unknown>[]]);
    else if (v && typeof v === 'object') {
      for (const [k2, v2] of Object.entries(v as Record<string, unknown>).slice(0, 6)) {
        if (typeof v2 === 'number') nums.push([k2, v2]);
        else if (isPlain(v2)) facts.push([k2, String(v2)]);
      }
    }
  }
  return (
    <div className="mt-2.5 space-y-2">
      {nums.length > 0 && (
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
          {nums.slice(0, 6).map(([k, v], i) => (
            <div key={k} className="disha-stat rounded-xl border border-slate-700/70 px-2.5 py-2">
              <div className="text-[9.5px] uppercase tracking-wider text-slate-500 truncate">{human(k)}</div>
              <div className={`text-[18px] font-bold tabular-nums leading-tight font-heading ${['text-sky-300', 'text-violet-300', 'text-emerald-300', 'text-amber-300'][i % 4]}`}>{v.toLocaleString('en-IN')}</div>
            </div>
          ))}
        </div>
      )}
      {facts.length > 0 && (
        <div className="rounded-xl border border-slate-700/70 bg-slate-900 divide-y divide-slate-800">
          {facts.map(([k, v]) => (
            <div key={k} className="px-3 py-1.5 flex gap-3 text-[12px]">
              <span className="text-slate-500 shrink-0">{human(k)}</span>
              <span className="ml-auto text-right text-slate-200 min-w-0 break-words"><Inline text={v} /></span>
            </div>
          ))}
        </div>
      )}
      {chips.map(([k, list]) => (
        <div key={k}>
          <div className="text-[10.5px] uppercase tracking-wider text-slate-500 mb-1">{human(k)}</div>
          <div className="flex flex-wrap gap-1">
            {list.slice(0, 20).map(c => <span key={c} className="rounded-full border border-sky-800/60 bg-sky-950 px-2 py-0.5 text-[11px] text-sky-200">{c}</span>)}
          </div>
        </div>
      ))}
      {rows.map(([k, list]) => (
        <div key={k}>
          <div className="text-[10.5px] uppercase tracking-wider text-slate-500 mb-1">{human(k)}</div>
          <ul className="grid gap-1.5">
            {list.slice(0, 8).map((o, i) => {
              const value = Object.entries(o).find(([kk, vv]) => typeof vv === 'number' && !['id'].includes(kk));
              const sub = o.sub ?? o.about ?? o.does ?? o.description;
              return (
                <li key={i} className="rounded-xl border border-slate-700/70 bg-slate-900 px-2.5 py-2 flex items-center gap-2.5">
                  <Tile icon={typeof o.icon === 'string' ? o.icon : 'label'} seed={labelOf(o) || k} size="h-7 w-7" text="text-[15px]" />
                  <div className="min-w-0 flex-1">
                    <div className="text-[12.5px] font-semibold text-slate-100 truncate">{labelOf(o) || `${human(k)} ${i + 1}`}</div>
                    {isPlain(sub) && <div className="text-[11px] text-slate-400 line-clamp-2">{String(sub)}</div>}
                  </div>
                  {value && <span className="text-[13px] font-bold tabular-nums text-sky-300">{(value[1] as number).toLocaleString('en-IN')}</span>}
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </div>
  );
}

/** Quick replies under an answer: the follow-ups the card offers. */
export function FollowUps({ items, onAsk }: { items: string[]; onAsk: (q: string) => void }) {
  if (!items.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1.5" role="group" aria-label="Suggested follow-up questions">
      {items.slice(0, 6).map(s => (
        <button key={s} onClick={() => onAsk(s)}
          className="disha-chip inline-flex items-center gap-1 rounded-full px-3 py-1.5 text-[12px] font-medium cursor-pointer">
          <Icon name="subdirectory_arrow_right" className="text-[14px]" />{s}
        </button>
      ))}
    </div>
  );
}

/** The whole answer: text, then its card, then the action and links. Follow-ups and the source
 * label are drawn by the bubble around it (DishaChat). */
export function AnswerBody({ card, done, busy, onNavigate, onAsk, onConfirm, onCancel, onDecide, onUndo }: {
  card: ChatCard; done?: 'confirmed' | 'cancelled'; busy: boolean;
  onNavigate: (tab: NavTab) => void; onAsk: (q: string) => void; onConfirm: () => void; onCancel: () => void;
  /** Change it by chat: Apply / Skip and Undo on a change card (components/chat/ChangeCards). */
  onDecide?: (id: string, decision: 'apply' | 'skip') => Promise<void>;
  onUndo?: (id: string) => Promise<void>;
}) {
  const action = card.action && !card.action.noop ? card.action : null;
  const items = card.items || [];
  const intent = card.intent || '';
  let body: ReactNode = null;
  if (card.agent) body = <AgentDetail agent={card.agent} />;
  else if (card.agents?.length) body = <AgentGrid agents={card.agents} onAsk={onAsk} />;
  else if (card.groups?.length) body = <WorkerGroups groups={card.groups} onAsk={onAsk} />;
  else if (card.screen) body = <ScreenCard screen={card.screen} onNavigate={onNavigate} />;
  else if (card.rank?.rows.length) body = <RankList rank={card.rank} />;
  else if (intent === 'count_tables' && card.table) body = <TableList rows={card.table.rows} />;
  else if (items.length && items.some(i => i.file || i.kind)) body = <ResultList items={items} onNavigate={onNavigate} />;
  else if (items.length) body = <FactList items={items} />;
  else if (card.table?.rows.length) body = <PlainTable table={card.table} />;
  const screenLink = card.screen?.id;
  const links = (card.links || []).filter(l => l && l.tab !== screenLink) as (ChatLink & { url?: string })[];

  return (
    <div>
      {card.text && <Text text={card.text} />}
      {card.stat && !card.agent && <StatHero stat={card.stat} />}
      {body}
      <Extras card={card} />
      {card.change && onDecide && onUndo && (
        <ChangeCard change={card.change} onDecide={onDecide} onUndo={onUndo} onNavigate={onNavigate} />
      )}
      {action && <SwitchConfirm action={action} done={done} busy={busy} onConfirm={onConfirm} onCancel={onCancel} />}
      {links.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {links.map((l, i) => {
            const cls = 'inline-flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-[12px] font-semibold text-white disha-cta cursor-pointer';
            const url = l.url && /^(https?:\/\/|\/)/i.test(l.url) ? l.url : null;
            return url ? (
              <a key={`${url}-${i}`} href={url} target="_blank" rel="noopener noreferrer" className={cls}>
                <Icon name={l.icon || 'open_in_new'} className="text-[15px]" />{l.label || 'Open link'}
              </a>
            ) : l.tab ? (
              <button key={`${l.tab}-${i}`} onClick={() => onNavigate(l.tab)} className={cls}>
                <Icon name={l.icon || 'open_in_new'} className="text-[15px]" />Open {l.label}
              </button>
            ) : null;
          })}
        </div>
      )}
      {card.sources && card.sources.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1 text-[10px] text-slate-500">
          <Icon name="source" className="text-[12px]" />
          {card.sources.slice(0, 3).map(s => s.startsWith('live: ')
            ? <span key={s} title="Counted from DISHA's database just now" className="inline-flex items-center gap-1 text-emerald-400">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" aria-hidden="true" />Live from DISHA's database</span>
            : <span key={s} title={s} className="max-w-[170px] truncate font-mono">{s}</span>)}
        </div>
      )}
    </div>
  );
}
