import { getApiBaseUrl } from './index';

/** How DISHA's agents are doing (agent_telemetry.py): the blueprint's KPIs and every run's chain. */

export interface ContextChunk { source: string; ref: string | null; text: string; tokens: number; score: number | null;
  /** The three tiers of the UI spec: global rules, the project's memory, this session's input. */
  layer: 'global' | 'project' | 'session' }

export interface Evaluation {
  checks?: { name: string; passed: boolean; detail: string }[];
  first_problems?: string[]; remaining?: string[]; repaired?: boolean;
  /** How sure the bot was of a reading (0 to 1), and the readings when a reply meant two things. */
  confidence?: number; ambiguous?: string[];
}

export interface AgentSummary {
  runs: number; failed: number; pending: number; accepted: number; edited: number; rejected: number;
  /** Runs that did not fail (target > 95%). */
  completion_rate: number | null;
  /** Of the runs a person decided on, the share kept as they were (target > 75%). */
  acceptance_rate: number | null;
  /** Levenshtein distance between the agent's output and the final version, and per character (target 0). */
  avg_edit_distance: number | null;
  avg_edit_ratio: number | null;
  tokens_per_run: number | null;
  context_tokens_per_run: number | null;
}

export interface AgentQuality {
  days: number;
  targets: { acceptance_rate: number; completion_rate: number; avg_edit_ratio: number };
  overall: AgentSummary;
  agents: (AgentSummary & { key: string; label: string })[];
  /** Tickets: each time a person had to step in. */
  hitl_interventions: number;
  /** Drift & repair: the runs people changed the most. */
  biggest_corrections: AgentRun[];
  weeks: { week: string; runs: number; acceptance_rate: number | null; avg_edit_ratio: number | null;
           tokens_per_run: number | null; completion_rate: number | null; hitl: number }[];
}

export interface AgentRun {
  id: string; agent: string; agent_label: string; subject_type: string; subject_id: string; model: string | null;
  outcome: 'pending' | 'accepted' | 'edited' | 'rejected' | 'failed';
  output: string | null; final_output: string | null; edit_distance: number | null; edit_ratio: number | null;
  prompt_tokens: number | null; context_tokens: number | null; output_tokens: number | null; latency_ms: number | null;
  error: string | null; finalized_by: string | null; context: ContextChunk[];
  evaluation: Evaluation | null;
  /** The model's context window, for the token health bar; null for the rule-based bot. */
  context_window: number | null;
  created_at: string | null; finalized_at: string | null; prompt?: string | null;
}

const base = () => `${getApiBaseUrl()}/api/v1/agents`;
const call = async <T>(path: string, init?: RequestInit): Promise<T> => {
  const res = await fetch(`${base()}${path}`, { credentials: 'include', ...init });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.detail || `Request failed (${res.status})`);
  return json as T;
};

export const fetchAgentQuality = (days = 30) => call<AgentQuality>(`/quality?days=${days}`);

/** Claude CLI's drafts for hard inbox questions (counts only; claude_answers.stats). */
export interface ClaudeAnswersStats {
  on: boolean;
  asked: { today: number; week: number };
  drafts: { today: number; week: number };
  sent: { today: number; week: number };
  left: { today: number; week: number };
  expired: { today: number; week: number };
  waiting: number;
  left_for_team_week: number;
  reused_week: number;
  by_source: { source: string; label: string; count: number }[];
  budget: { questions_today: number; calls_today: number; per_day: number; room_now: number };
  limits: { per_run: number; per_day: number; wait_hours: number };
  warning: boolean;
}
// Served by the Inbox's router (claude_answers belongs to the conversation module).
export const fetchClaudeAnswers = async (): Promise<ClaudeAnswersStats> => {
  const res = await fetch(`${getApiBaseUrl()}/api/v1/inbox/claude-answers`, { credentials: 'include' });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.detail || `Request failed (${res.status})`);
  return json as ClaudeAnswersStats;
};
export const fetchAgentRuns = (agent?: string, outcome?: string, limit = 50, subject?: string) => {
  const q = new URLSearchParams({ limit: String(limit) });
  if (subject) q.set('subject', subject);
  if (agent) q.set('agent', agent);
  if (outcome) q.set('outcome', outcome);
  return call<AgentRun[]>(`/runs?${q}`);
};
export const fetchAgentRun = (id: string) => call<AgentRun>(`/runs/${id}`);

export interface GoldenReport {
  ran_at: string; seconds: number; total: number; passed: number;
  suites: Record<string, { total: number; passed: number }>;
  failures: { id: string; suite: string; title: string; problems: string[] }[];
}
export interface GoldenHistory { last: GoldenReport | null; history: { ran_at: string; total: number; passed: number }[] }
/** The golden set's last run before a deploy, and the ones before it. */
export const fetchGolden = () => call<GoldenHistory>('/golden');

export interface SourceRow { key: string; label: string; icon: string; synced_at: string | null;
  status: 'fresh' | 'stale' | 'never'; fresh_for_hours: number; note: string; used_by: string[] }
/** Each source the agents draw on, with when it was last refreshed. */
export const fetchSources = () => call<SourceRow[]>('/sources');

export interface Switch { key: string; label: string; enabled: boolean; changed_by: string | null; changed_at: string | null;
  on?: string; off?: string; about?: string;
  /** What the agent does, in one line (3 Dec 2026). */
  does?: string;
  /** The AI model it uses ("No AI model" for rules), and the open-source ones among them. */
  model?: string; open_models?: string[] }
export interface Controls { agents: Switch[]; context: Switch[]; history: { what: string; on: boolean; by: string; at: string }[] }
/** The admin's guardrails over the agents. */
export const fetchControls = () => call<Controls>('/controls');
export const setSwitch = (group: 'agents' | 'context', key: string, enabled: boolean) =>
  call<Controls>(`/controls/${group}/${key}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }) });

export interface Patch {
  id: string; kind: 'copy_lesson' | 'rule_phrase' | 'faq_review' | 'nudge_timing' | 'nudge_variant' | 'faq_link'; agent: string; title: string; lesson: string;
  before: string; after: string; key?: string; phrase?: string; question?: string;
  evidence: { run_id: string; agent: string; edit_ratio: number | null; by: string | null; at: string | null };
  accepted_by?: string; accepted_at?: string; gate?: { passed: number; total: number } | null;
}
export interface CoachRun { run_id: string; at: string; summary: string; kept: number; dropped: number }
export interface Learning { proposals: Patch[]; accepted: Patch[]; log: { what: string; id: string; lesson?: string; by: string; at: string }[]; coach_runs?: CoachRun[] }
export interface GateReport { total: number; passed: number; failures: { id: string; title: string; problems: string[] }[] }
/** The learning loop: patches proposed from corrections, those in force, and what was done. */
export const fetchLearning = () => call<Learning>('/learning');

// --- "Agent ne kya seekha": the learning timeline --------------------------------------
export type LearnFamily = 'lesson' | 'rule' | 'variant' | 'timing' | 'faq' | 'other';
export interface LearnKpis { runs: number; acceptance_rate: number | null; avg_edit_ratio: number | null; completion_rate: number | null }
export interface LearnDelta { change: number; direction: 'better' | 'worse' | 'same' }
export interface LearnImpact {
  agent: string; agent_label: string; window_days: number; after_days: number; min_runs: number;
  before: LearnKpis; after: LearnKpis; too_little_data: boolean;
  delta: { acceptance_rate: LearnDelta | null; avg_edit_ratio: LearnDelta | null; completion_rate: LearnDelta | null } | null;
}
export interface LearnUsage {
  count: number | null; unit: string; since: string | null; method: 'recorded' | 'recorded+inferred' | 'estimated' | 'from_messages' | 'counting';
  note: string; recorded?: number; inferred?: number; counting_since?: string | null; last_at?: string | null;
}
export interface LearnSource {
  run_id: string; agent: string; agent_label: string; at: string | null; corrected_at: string | null; by: string | null;
  edit_ratio: number | null; asked: string | null; wrote: string; changed_to: string;
}
export interface LearnItem {
  id: string; kind: string; family: LearnFamily; kind_label: string; agent: string | null; agents: string[];
  title: string | null; lesson: string | null; status: 'in_force' | 'undone' | 'dismissed'; at: string | null;
  change: { before: string; after: string } | null;
  accepted_by: string | null; accepted_at: string | null; undone_by: string | null; undone_at: string | null;
  dismissed_by: string | null; dismissed_at: string | null;
  gate: { passed: number; total: number } | null; gate_note: string; proposed_by: string | null;
  sources: LearnSource[]; sources_note?: string; details_missing: boolean;
  impact: LearnImpact[]; impact_note?: string; usage: LearnUsage | null;
}
export interface LearnAgent { key: string; label: string; icon: string; count: number; in_force: number; families: LearnFamily[] }
export interface LearningTimeline {
  agents: LearnAgent[]; agent: string | null; days: number; window: number; min_runs: number;
  total: number; offset: number; limit: number; items: LearnItem[]; in_force: number; log_total: number;
}
export const fetchLearningTimeline = (opts: { agent?: string | null; window?: number; days?: number; offset?: number; limit?: number } = {}) => {
  const q = new URLSearchParams();
  if (opts.agent) q.set('agent', opts.agent);
  if (opts.window) q.set('window', String(opts.window));
  if (opts.days) q.set('days', String(opts.days));
  if (opts.offset) q.set('offset', String(opts.offset));
  if (opts.limit) q.set('limit', String(opts.limit));
  return call<LearningTimeline>(`/learning/timeline?${q}`);
};
export const acceptPatch = async (id: string): Promise<{ ok: true } | { ok: false; message: string; gate?: GateReport }> => {
  const res = await fetch(`${base()}/learning/${id}/accept`, { method: 'POST', credentials: 'include' });
  const json = await res.json().catch(() => ({}));
  if (res.ok) return { ok: true };
  const d = json.detail;
  return { ok: false, message: typeof d === 'string' ? d : d?.message || `Request failed (${res.status})`, gate: d?.gate };
};
export const dismissPatch = (id: string) => call<Learning>(`/learning/${id}/dismiss`, { method: 'POST' });
export const undoPatch = (id: string) => call<Learning>(`/learning/${id}/undo`, { method: 'POST' });

export interface Reading { key: string | null; label: string; by: string; confidence: number | null }
export interface BotAction { kind: 'auto_reply' | 'clarify' | 'disposition' | 'faq' | 'team' | 'step'; title: string; detail: string; answer?: string }
export const tryReply = (text: string) => call<{ text: string; today: Reading; with_patches: Reading; pending_rules: number; bot: BotAction }>(
  '/playground/reply', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) });
export interface Draft { body: string | null; angle: string | null; problems: string[]; prompt_tokens: number }
export interface CopyTrial { status: 'running' | 'done' | 'failed'; state: string; instruction: string; without: string[];
  today?: Draft; changed?: Draft; error?: string }
export const startCopyTrial = (state: string, instruction: string, without: string[]) =>
  call<{ id: string }>('/playground/copy', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ state, instruction, without }) });
export const fetchCopyTrial = (id: string) => call<CopyTrial>(`/playground/copy/${id}`);

// --- Personal data: retention and the do-not-message list (services/retention) ----

export interface RetentionPolicy {
  enabled: boolean;
  documents_days: number | null;
  chat_days: number | null;
  /** What the periods rest on, e.g. "Confirmed by compliance on 5 Nov 2026". */
  basis: string | null;
  set_by?: string | null;
  set_at?: string | null;
}

export interface DueItem {
  phone: string;
  name: string | null;
  scope: 'documents' | 'chat';
  since: string;
  files: number;
  messages: number;
}

export interface RetentionState {
  policy: RetentionPolicy;
  due: DueItem[];
  opt_outs: { total: number; by_source: Record<string, number>; sources: Record<string, string> };
}

export const fetchRetention = () => call<RetentionState>('/retention');
export const saveRetention = (p: RetentionPolicy) =>
  call<RetentionPolicy>('/retention', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(p) });
export const cleanUp = (items: { phone: string; scope: string }[]) =>
  call<{ cleaned: number; skipped: number; files: number; messages: number; drive_errors: string[] }>(
    '/retention/clean', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items }) });

// --- Stored documents: kept in DISHA's own database (services/retention, document_store) ----

export interface StoredFile {
  document_id: string;
  type: string;
  label: string;
  name: string | null;
  content_type: string;
  size_bytes: number;
  uploaded_at: string | null;
  /** False when its only copy was in Google Drive (before 11 Dec 2026) and was removed there. */
  available: boolean;
}

export interface StoredPerson {
  phone: string;
  name: string | null;
  submitted_at: string | null;
  files: StoredFile[];
  bytes: number;
}

export interface StoredDocuments {
  people: StoredPerson[]; files: number; missing: number; bytes: number;
  /** AES-256-GCM at rest, once DOCUMENTS_ENCRYPTION_KEY is set on the server (SBI audit AGM-F02). */
  encryption_on: boolean; encrypted: number; not_encrypted: number;
}

const post = <T,>(path: string, body: unknown) =>
  call<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export const fetchStoredDocuments = () => call<StoredDocuments>('/documents');
export const deleteDocument = (documentId: string, reason: string) =>
  post<{ phone: string; type: string }>(`/documents/${documentId}/delete`, { reason });
/**
 * Logs an export made in the browser before the file is built (SBI audit AGM-F05). False when it
 * was refused (a view-only account) or could not be logged: then no file is made.
 */
export const noteExport = async (what: string, rows: number): Promise<boolean> => {
  try {
    await post<{ ok: boolean }>('/exports', { what, rows });
    return true;
  } catch (e: any) {
    window.alert(e?.message || 'This export could not be logged, so it was not made.');
    return false;
  }
};
export const deletePersonsDocuments = (phone: string, reason: string) =>
  post<{ files: number }>(`/documents/person/${encodeURIComponent(phone)}/delete`, { reason });

// --- The audit log (services/audit) -------------------------------------------------

export interface AuditRow {
  id: number;
  at: string | null;
  actor: string;
  role: string | null;
  action: string;
  method: string;
  path: string;
  status: number;
  ok: boolean;
  detail: Record<string, unknown> | null;
}

export const fetchAudit = (params: { actor?: string; action?: string; limit?: number } = {}) => {
  const q = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => { if (v) q.set(k, String(v)); });
  return call<{ entries: AuditRow[]; actors: string[]; actions: string[]; approval_min: number }>(`/audit?${q}`);
};
