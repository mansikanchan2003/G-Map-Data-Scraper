// The demo account's own figures (services/demo_account on the server).
import { getApiBaseUrl } from './index';

export interface DemoSummary {
  /** Campaign messages WhatsApp reported delivered. */
  messages_sent: number;
  /** Worked out from messages_sent; always shown as Estimated. */
  estimated_leads: number;
}

export const fetchDemoSummary = async (): Promise<DemoSummary> => {
  const res = await fetch(`${getApiBaseUrl()}/api/v1/demo/summary`, { credentials: 'include' });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.detail || 'The demo figures could not be loaded.');
  return json as DemoSummary;
};
