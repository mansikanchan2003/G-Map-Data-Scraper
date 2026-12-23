import { getApiBaseUrl } from './index';
import type { NavTab } from '../components/Header';

/** Chat with DISHA (src/routers/chat.py). */
const base = () => `${getApiBaseUrl()}/api/v1/chat`;

export type Tier = 'instant' | 'claude';

export interface ChatLink { label: string; tab: NavTab; icon: string }
export interface ChatItem { title: string; sub?: string; file?: string; kind?: string; tab?: string }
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
  version: string;
  claude: ClaudeState;
  can_switch: boolean;
  why_not: string;
  suggestions: string[];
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

export const chatSummary = () => call<ChatSummary>('/summary');

export const askDisha = (question: string) =>
  call<ChatCard>('/ask', { method: 'POST', body: JSON.stringify({ question }) });

export const chatQuestion = (id: string) =>
  call<{ id: string; status: 'waiting' | 'asking' | 'answered' | 'failed'; card?: ChatCard }>(`/questions/${encodeURIComponent(id)}`);

export const confirmSwitch = (kind: 'agent' | 'context', key: string, on: boolean) =>
  call<{ ok: boolean; label: string; on: boolean; change: string }>('/confirm', {
    method: 'POST',
    body: JSON.stringify({ kind, key, on }),
  });
