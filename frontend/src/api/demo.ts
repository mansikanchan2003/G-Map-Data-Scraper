// The demo account's own data (services/demo_account on the server).
import { getApiBaseUrl } from './index';

const base = () => `${getApiBaseUrl()}/api/v1/demo`;

export interface DemoSummary {
  messages_sent: number;
  /** Worked out from messages_sent (about 3%), never a measured result: always shown as Estimated. */
  estimated_leads: number;
  lead_rate: number;
  label: string;
  basis: string;
  /** The one number demo campaigns reach (+91...), or null when the server has none set. */
  demo_number: string | null;
  can_send: boolean;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${base()}${path}`, { credentials: 'include', ...init });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.detail || 'The demo data could not be loaded.');
  return json as T;
}

export const fetchDemoSummary = () => call<DemoSummary>('/summary');
export const resetDemoChat = async (): Promise<{ reset: boolean; reason?: string }> => {
  const res = await fetch(`${getApiBaseUrl()}/api/v1/inbox/demo/reset`, { credentials: 'include', method: 'POST' });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.detail || 'The demo chat could not be reset.');
  return json;
};

/** +91 87006 57226 → "+91 87006 •••26": enough for the presenter, not the whole number on a client's screen. */
export const maskNumber = (phone?: string | null): string => {
  const d = (phone || '').replace(/\D/g, '');
  if (d.length < 10) return phone || '';
  const ten = d.slice(-10);
  return `+${d.slice(0, d.length - 10) || '91'} ${ten.slice(0, 5)} •••${ten.slice(-2)}`;
};
