import { getApiBaseUrl } from './index';

// The bot's rules (services/harness on the server, 1 Jan 2027): DISHA's platform rules, Eko's standing rules
// and Eko's own. Resolved per call so the backend-URL override applies at once.
const base = () => `${getApiBaseUrl()}/api/v1/harness`;

export type Layer = 'platform' | 'founding' | 'workspace';

export interface RuleCard {
  id: string;
  layer: Layer;
  title: string;
  why: string;
  kind: 'content' | 'policy' | 'guidance';
  checked: boolean;
  scope: string[];
  locked: boolean;
  limit?: unknown;
}

export interface FaqItem { question: string; keywords: string[]; answer: string }

export interface WorkspaceRules {
  persona: string;
  tone: string;
  language: string;
  guidelines: string;
  do_rules: string[];
  dont_rules: string[];
  blocked_phrases: string[];
  required_phrases: string[];
  allowed_topics: string[];
  blocked_topics: string[];
  escalation_triggers: string[];
  max_reply_chars: number | null;
  quiet_hours: { from: string; until: string } | null;
  max_nudges_per_day: number | null;
  honour_stop: boolean;
  faq: FaqItem[];
  handover_message: string;
}

export interface LockedLayer {
  layer: 'platform' | 'founding';
  label: string;
  read_only: true;
  version?: string;
  rules: RuleCard[];
  escalations?: { id: string; title: string }[];
  exempt_from?: string[];
}

export interface OwnLayer {
  layer: 'workspace';
  label: string;
  read_only: false;
  version: number;
  saved_by: string | null;
  saved_at: string | null;
  rules: WorkspaceRules;
}

export interface EffectiveHarness {
  platform_version: string;
  founding: boolean;
  order: Layer[];
  layers: (LockedLayer | OwnLayer)[];
  effective: { quiet_hours: { from: string; until: string } | null; max_nudges_per_day: number | null;
               max_reply_chars: number; honour_stop: boolean };
  may_edit: boolean;
}

export interface Conflict { field: string; value: string; rule_id: string; layer: Layer; rule: string; message: string }

export interface Proposal { ok: boolean; conflicts: Conflict[]; problems: string[]; preview: WorkspaceRules | null }

export interface Fired { rule_id: string; layer: Layer; title: string; found: string }

export interface TestResult {
  direction: 'outgoing' | 'incoming';
  action: 'send' | 'replace' | 'escalate' | 'answer' | 'pass';
  escalate: boolean;
  final_text: string | null;
  fired: Fired[];
}

export interface HarnessVersion {
  version: number;
  saved_by: string;
  note: string | null;
  restored_from: number | null;
  platform_version: string;
  saved_at: string | null;
  rules: WorkspaceRules;
}

export interface HarnessEvents {
  days: number;
  total: number;
  by_layer: Record<Layer, number>;
  by_rule: { rule_id: string; layer: Layer; count: number; title: string; actions: Record<string, number> }[];
}

/** A refusal carries its collisions, so the page can show each one in red. */
export class HarnessRefused extends Error {
  conflicts: Conflict[];
  problems: string[];
  constructor(message: string, conflicts: Conflict[], problems: string[]) {
    super(message);
    this.conflicts = conflicts;
    this.problems = problems;
  }
}

const call = async <T>(path: string, init?: RequestInit): Promise<T> => {
  const res = await fetch(`${base()}${path}`, {
    credentials: 'include',
    ...init,
    headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = json.detail;
    if (d && typeof d === 'object') throw new HarnessRefused(d.message || 'Refused', d.conflicts || [], d.problems || []);
    throw new Error(typeof d === 'string' ? d : `The harness could not be reached (${res.status})`);
  }
  return json as T;
};

export const fetchHarness = () => call<EffectiveHarness>('');

export const checkHarness = (rules: Partial<WorkspaceRules>) =>
  call<Proposal>('/workspace/check', { method: 'POST', body: JSON.stringify(rules) });

export const saveHarness = (rules: WorkspaceRules, baseVersion: number, note?: string) =>
  call<{ ok: true; version: number; rules: WorkspaceRules }>('/workspace', {
    method: 'PUT', body: JSON.stringify({ rules, base_version: baseVersion, note: note || null }),
  });

export const testHarness = (text: string, direction: 'outgoing' | 'incoming') =>
  call<TestResult>('/test', { method: 'POST', body: JSON.stringify({ text, direction }) });

export const fetchHarnessHistory = () => call<{ versions: HarnessVersion[] }>('/history');

export const restoreHarness = (version: number) =>
  call<{ ok: true; version: number; rules: WorkspaceRules }>(`/history/${version}/restore`, { method: 'POST' });

export const fetchHarnessEvents = (days = 30) => call<HarnessEvents>(`/events?days=${days}`);
