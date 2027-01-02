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

export interface ChatStat { value: number; label: string; icon: string; on?: number; off?: number; prefix?: string }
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
  /** Change it by chat (1 Jan 2027; services/chat_changes): a preview to Apply, or why it cannot be. */
  change?: ChatChange;
}

export interface ChangeRow { key?: string; label: string; before: string; after: string }
export interface ChangeConflict {
  message: string; rule?: string | null; rule_id?: string | null; layer?: string | null; layer_label?: string;
  field?: string | null; value?: string | null;
}
export interface ChangeFired { rule_id: string; layer: string; layer_label?: string; title: string; found: string }
/** What a change card shows. proposal: before → after with Apply / Skip, later Undo; blocked: the rule that
 * wins; refused / locked: who may; problem: what DISHA could not read; harness: the bot's rules, or a test. */
export interface ChatChange {
  kind: 'proposal' | 'blocked' | 'refused' | 'locked' | 'problem' | 'harness';
  id?: string | null;
  action?: string;
  title?: string;
  status?: 'proposed' | 'demo' | 'applied' | 'undone' | 'skipped';
  summary?: string | null;
  changes?: ChangeRow[];
  notes?: string[];
  can_undo?: boolean;
  open_tab?: NavTab | null;
  refusal?: string | null;
  text?: string;
  conflicts?: ChangeConflict[];
  note?: string;
  layer?: string;
  tab?: NavTab;
  view?: 'rules' | 'test' | 'blocked';
  version?: number;
  mine?: { key: string; label: string; value: string }[];
  locked?: { layer: string; label: string; count: number; titles: string[] }[];
  effective?: { quiet_hours: string; max_nudges_per_day: number | null; max_reply_chars: number };
  direction?: 'outgoing' | 'incoming';
  escalate?: boolean;
  final_text?: string | null;
  fired?: ChangeFired[];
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

/** `previous` is the exchange before ("Q: ...\nA: ..."), so a follow-up ("I am asking about the amount") is understood. */
export const askDisha = (question: string, previous?: string) =>
  call<ChatCard>('/ask', { method: 'POST', body: JSON.stringify(previous ? { question, previous } : { question }) });

export const chatQuestion = (id: string) =>
  call<{ id: string; status: 'waiting' | 'asking' | 'answered' | 'failed'; card?: ChatCard }>(`/questions/${encodeURIComponent(id)}`);

export const confirmSwitch = (kind: 'agent' | 'context', key: string, on: boolean) =>
  call<{ ok: boolean; label: string; on: boolean; change: string }>('/confirm', {
    method: 'POST',
    body: JSON.stringify({ kind, key, on }),
  });

/** Apply or skip a change DISHA proposed; the server checks the person's rights again. */
export const decideChange = (id: string, decision: 'apply' | 'skip') =>
  call<{ change: ChatChange; card: ChatCard }>(`/changes/${encodeURIComponent(id)}/decide`, {
    method: 'POST', body: JSON.stringify({ decision }),
  });

/** Take back a change applied from the chat. */
export const undoChange = (id: string) =>
  call<{ change: ChatChange; card: ChatCard }>(`/changes/${encodeURIComponent(id)}/undo`, { method: 'POST' });

/** A file dropped into the chat (a rulebook or FAQ sheet): DISHA reads it and proposes what it sets. */
export const uploadToChat = async (file: File): Promise<ChatCard> => {
  const form = new FormData();
  form.append('file', file);
  const res = await fetch(`${base()}/uploads`, { method: 'POST', credentials: 'include', body: form });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const body = await res.json();
      if (typeof body?.detail === 'string') detail = body.detail;
    } catch { /* not JSON */ }
    throw new Error(detail);
  }
  return res.json() as Promise<ChatCard>;
};

/** Feedback on DISHA's answers and what she learned from it (services/disha_chat_feedback). */
export interface LessonBody { summary: string; answer: string; keys: string[]; live: boolean }
export interface LessonItem {
  id: string; at: string; role: string; lang: 'en' | 'hinglish' | 'hi'; vote: 'up' | 'down'; source: 'button' | 'typed';
  question: string; answer: string; feedback: string;
  status: 'pending' | 'learning' | 'learned' | 'rejected' | 'disabled' | 'replaced' | 'noted' | 'failed' | 'praised';
  lesson?: LessonBody; after?: { answer: string | null; intent: string; at: string; uses_lesson: boolean; problems: string[] };
  repeats?: number; repeat_at?: string; repeat_feedback?: string; repeat_of?: string; confirmed?: number; confirms?: string;
  rejected_why?: string[]; learned_at?: string; approved?: boolean; approved_at?: string; replaced_by?: string;
}
export interface LessonStats {
  feedback: number; negative: number; positive: number; learned: number; active: number; rejected: number;
  pending: number; repeats: number; fixed_rate: number | null;
}
export interface LessonsView {
  stats: LessonStats; items: LessonItem[]; can_decide: boolean;
  claude: { available: boolean; bridge_alive: boolean; enabled: boolean };
}

export const sendFeedback = (body: { vote: 'up' | 'down'; question: string; answer: string; text?: string; lang?: string }) =>
  call<{ saved: boolean; demo?: boolean; id?: string; status?: string; repeat_of?: string | null; message: string }>(
    '/feedback', { method: 'POST', body: JSON.stringify(body) });

export const chatLessons = () => call<LessonsView>('/lessons');

export const decideLesson = (id: string, decision: 'approve' | 'disable' | 'enable') =>
  call<LessonItem>(`/lessons/${encodeURIComponent(id)}/decide`, { method: 'POST', body: JSON.stringify({ decision }) });
