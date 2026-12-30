import { getApiBaseUrl } from './index';
import type { NavTab } from '../components/Header';

/** Chat with DISHA (src/routers/chat.py). */
const base = () => `${getApiBaseUrl()}/api/v1/chat`;

export type Tier = 'instant' | 'claude';

export interface ChatLink { label: string; tab: NavTab; icon: string }
export interface ChatItem { title: string; sub?: string; file?: string; kind?: string; tab?: string; meta?: string }
export interface SwitchAction {
  type: 'switch';
  kind: 'agent' | 'context';
  key: string;
  label: string;
  current: boolean;
  to: boolean;
  change: string;
  noop: boolean;
  allowed: boolean;
  why: string;
}

export interface ChatStat { value: number; label: string; icon: string; on?: number; off?: number }
export interface ChatAgent {
  key: string; label: string; on: boolean; workers?: number; does: string; model?: string;
  on_means?: string; off_means?: string; worker_names?: string[];
}
export interface ChatWorkerGroup { key: string; label: string; switch: string | null; workers: string[] }
export interface ChatScreen { id: NavTab; label: string; icon: string; section: string; about: string; view: string }
/** "Which template brought the most leads": rows best first (worst first, or by rate, as asked). */
export interface ChatRankRow { name: string; value: number; sent?: number; rate?: number }
export interface ChatRank {
  dim: string; measure: string; window: string; order: 'most' | 'worst' | 'rate';
  rows: ChatRankRow[];
  /** How far people got with the winner: Sent, Replied, Applying, Qualified, Leads. */
  funnel?: { name: string; labels: string[]; values: number[] };
}

export interface ChatCard {
  tier: Tier;
  lang: string;
  text: string;
  table?: { columns: string[]; rows: (string | number)[][] } | null;
  items?: ChatItem[];
  links?: ChatLink[];
  sources?: string[];
  action?: SwitchAction | null;
  suggestions?: string[];
  intent?: string;
  ms?: number;
  cached?: boolean;
  /** Set while Claude answers: poll /questions/{pending}. */
  pending?: string;
  context_tokens?: number;
  claude?: ClaudeState;
  /** Shapes drawn as cards (24 Dec 2026), each only for its own intent. */
  stat?: ChatStat;
  agents?: ChatAgent[];
  groups?: ChatWorkerGroup[];
  agent?: Omit<ChatAgent, 'workers'> & { workers: string[] };
  screen?: ChatScreen;
  rank?: ChatRank;
}

export interface ClaudeState {
  enabled: boolean;
  bridge_alive: boolean;
  used_today: number;
  cap_today: number;
  left_today: number;
  available: boolean;
}

export interface ChatSummary {
  counts: Record<string, number>;
  /** Today's (IST) numbers for the welcome tiles; null where this account cannot open that screen. */
  today?: Partial<Record<'leads' | 'leads_yesterday' | 'replied' | 'replied_yesterday' | 'sent' | 'sent_yesterday' | 'attention', number | null>>;
  version: string;
  claude: ClaudeState;
  can_switch: boolean;
  why_not: string;
  suggestions: string[];
  /** The chat also answers about Eko and its offers, from kiosk.eko.in. */
  eko?: boolean;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${base()}${path}`, {
    credentials: 'include',
    headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
    ...init,
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const body = await res.json();
      if (typeof body?.detail === 'string') detail = body.detail;
    } catch { /* not JSON */ }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

/** The summary is fetched once when the app loads (on idle) and kept, so the chat opens with its
 * figures already there; refreshSummary() fetches it again after Claude answers. */
let summaryCache: ChatSummary | null = null;
let summaryInFlight: Promise<ChatSummary> | null = null;
let summaryAt = 0;
export const cachedSummary = () => summaryCache;
/** How old the cached summary is, in ms (its "today" numbers go stale). */
export const summaryAge = () => Date.now() - summaryAt;
export const chatSummary = (fresh = false): Promise<ChatSummary> => {
  if (!fresh && summaryInFlight) return summaryInFlight;
  summaryInFlight = call<ChatSummary>('/summary').then(s => { summaryCache = s; summaryAt = Date.now(); return s; })
    .finally(() => { summaryInFlight = null; });
  return summaryInFlight;
};

export const askDisha = (question: string) =>
  call<ChatCard>('/ask', { method: 'POST', body: JSON.stringify({ question }) });

export const chatQuestion = (id: string) =>
  call<{ id: string; status: 'waiting' | 'asking' | 'answered' | 'failed'; card?: ChatCard }>(`/questions/${encodeURIComponent(id)}`);

export const confirmSwitch = (kind: 'agent' | 'context', key: string, on: boolean) =>
  call<{ ok: boolean; label: string; on: boolean; change: string }>('/confirm', {
    method: 'POST',
    body: JSON.stringify({ kind, key, on }),
  });
