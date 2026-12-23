// DISHA's four daily agents (src/routers/agent_desk.py): Lead Priority, Drop-off Rescuer,
// Campaign Planner and Daily Brief. Each page reads the morning's snapshot; acting needs
// an operator, a manager or the admin (`can_act`).
import { getApiBaseUrl } from './index';

export type DeskAgent = 'daily_brief' | 'lead_priority' | 'dropoff_rescuer' | 'campaign_planner';
export type Outcome = 'pending' | 'accepted' | 'edited' | 'rejected' | 'failed';

interface Decided { run_id?: string; outcome?: Outcome; verdict?: string | null; decided_by?: string | null }

export interface PriorityLead extends Decided {
  id: string; rank: number; phone: string; name: string; score: number; factors: string[]; intent: string;
  reason: string; step: string | null; stage: string | null; disposition: string | null;
  district: string | null; state: string | null; branch_km: number | null; last_reply_at: string;
}
export interface Rescue extends Decided {
  id: string; phone: string; name: string; step: string; step_label: string; days_stuck: number;
  action: 'nudge' | 'call'; purpose: string | null; variant: string; language: string; channel: string;
  preview: string | null; interest: string; reason: string;
}
export interface CampaignPlan extends Decided {
  id: string; rank: number; state: string; district: string; category: string; messages: number; left: number;
  when: string; send_date: string; expected_replies: number; expected_leads: number; reply_rate: number;
  branches: number; evidence: string[]; wait: boolean;
}
export interface BriefCard {
  key: string; label: string; icon: string; yesterday: number; before: number; delta: number | null;
  series: number[]; people?: number;
}
export interface BriefTodo { key: string; icon: string; tone: 'bad' | 'warn' | 'good' | 'info'; count: number; text: string; tab: string }
export interface Capacity {
  level: string; go: boolean; stop_at: number | null; daily_limit: number | null; used_24h: number;
  left_today: number; per_campaign: number; tier_known: boolean; reason?: string | null;
}

export interface DeskView<R> {
  agent: DeskAgent; label: string; does: string; enabled: boolean; can_act: boolean;
  day: string | null; generated_at: string | null; trigger: string | null; result: R | null;
}
export type PriorityView = DeskView<{ items: PriorityLead[]; considered: number; excluded: Record<string, number> }> & {
  factor_stats?: { factor: string; label: string; called: number; not_useful: number; useful_rate: number }[];
};
export type RescueView = DeskView<{ proposals: Rescue[]; considered: number; excluded: Record<string, number> }>;
export type PlanView = DeskView<{
  proposals: CampaignPlan[]; capacity: Capacity;
  evidence: { sent_before: number; replied_before: number; documents_before: number; overall_reply_rate: number;
    unmessaged: number; unmessaged_by_state: Record<string, number>; send_window: string; send_window_why: string };
}>;
export type BriefView = DeskView<{ day: string; cards: BriefCard[]; today: BriefTodo[]; run_id?: string; outcome?: Outcome; verdict?: string | null }>;

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${getApiBaseUrl()}/api/v1/agent-desk${path}`, {
    credentials: 'include',
    headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
    ...init,
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try { const j = await res.json(); detail = typeof j.detail === 'string' ? j.detail : detail; } catch { /* keep the status */ }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

// One request for every card on a page, shared by the cards that mount together.
let inflight: Promise<Record<DeskAgent, DeskView<unknown>>> | null = null;
export const fetchDesk = (fresh = false) => {
  if (fresh || !inflight) {
    inflight = call<Record<DeskAgent, DeskView<unknown>>>('');
    inflight.catch(() => { inflight = null; });
    setTimeout(() => { inflight = null; }, 30_000);
  }
  return inflight;
};
export const fetchAgent = <V,>(agent: DeskAgent) => call<V>(`/${agent}`);
export const runAgent = <V,>(agent: DeskAgent) => { inflight = null; return call<V>(`/${agent}/run`, { method: 'POST' }); };
export const sendVerdict = (agent: DeskAgent, id: string, verdict: string) => {
  inflight = null;
  return call<{ ok: boolean; outcome: Outcome; verdict: string }>(`/${agent}/items/${encodeURIComponent(id)}/feedback`,
    { method: 'POST', body: JSON.stringify({ verdict }) });
};
export const approveRescue = (id: string) => {
  inflight = null;
  return call<{ ok: boolean; followup_id: string; due_at: string; action: string }>(
    `/dropoff_rescuer/items/${encodeURIComponent(id)}/approve`, { method: 'POST' });
};
export const rejectRescue = (id: string) => {
  inflight = null;
  return call<{ ok: boolean; due_at?: string }>(`/dropoff_rescuer/items/${encodeURIComponent(id)}/reject`, { method: 'POST' });
};
