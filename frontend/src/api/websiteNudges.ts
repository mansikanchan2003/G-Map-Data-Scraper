// The automatic WhatsApp nudges for Kiosk-website leads (src/routers/website_nudges.py).
import { getApiBaseUrl } from './index';

export type NudgeCell = {
  due: number; sent: number; moved: number; stopped: number; replied: number; deferred: number;
  held_not_approved: number; held_no_consent: number; held_no_bank: number; held_no_source: number;
};
export interface StuckLead { lead_id: string; source: string; bank: string; step: string; phone: string; last_sent_at: string | null; sent: number }
export interface NudgeSummary {
  enabled: boolean; configured: boolean; error: string | null; consent_field: string | null;
  lookback_days: number; daily_cap: number; quiet_hours: string;
  sources: { key: string; label: string }[]; banks: { key: string; label: string }[];
  grid: Record<string, Record<string, NudgeCell>>; totals: NudgeCell;
  no_movement: StuckLead[]; unknown_banks: string[];
  templates: { approved: number; total: number };
  last_pass: { at: string; sent: number; enabled: boolean } | null;
}
export interface PreviewItem {
  lead_id: string; source: string | null; bank: string | null; step: string | null; language: string | null;
  phone: string | null; outcome: 'send' | 'held' | 'deferred' | 'skipped'; reason: string | null;
  reason_label: string | null; due_at: string | null; template: string | null;
}
export interface TemplateState { meta_name: string; source: string; bank: string; step: string; language: string; status: string; approved_as: string | null }

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${getApiBaseUrl()}/api/v1/website-nudges${path}`, { credentials: 'include', ...init });
  if (!res.ok) {
    let detail = `${res.status}`;
    try { const j = await res.json(); detail = typeof j.detail === 'string' ? j.detail : detail; } catch { /* keep the status */ }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const fetchNudgeSummary = () => call<NudgeSummary>('/summary');
export const fetchNudgePreview = () => call<{ enabled: boolean; items: PreviewItem[] }>('/preview');
export const fetchNudgeTemplates = () => call<TemplateState[]>('/templates');
export const submitNudgeTemplates = () => call<{ results: { meta_name: string; status: string; error?: string }[] }>('/templates/submit', { method: 'POST' });
