// What each role may see. The server is what enforces it — a member's
// changes are refused there whatever the page shows — so this only keeps the
// page from offering things that would be refused.

import type { NavTab } from '../components/Header';

export type Role = 'admin' | 'manager' | 'member' | 'operator' | 'demo';

/** Roles that may look and not change. */
export const isReadOnly = (role?: string | null) => role === 'member';

/** The tabs a member has: the data, and nothing that exists to act. */
const VIEW_ONLY_TABS: NavTab[] = [
  'dashboard', 'businesses', 'dc-data', 'partners', 'whatsapp-templates', 'whatsapp-history', 'whatsapp-insights', 'dispositions',
  'agent-quality',
];

/**
 * The demo account's tabs (12 Dec 2026): its own dashboard and one-number campaigns, and
 * the real pages view-only, people's details masked by the server (services/demo_account).
 * Not the Template Studio (it spends on AI) nor Agent quality (the team's controls).
 */
export const DEMO_TABS: NavTab[] = [
  'dashboard', 'businesses', 'jobs', 'config', 'whatsapp-campaign', 'whatsapp-templates', 'whatsapp-history',
  'whatsapp-insights', 'whatsapp-inbox', 'applications', 'dispositions', 'partners', 'dc-data',
];

/** Where the demo account may act: its campaign to the demo number and that number's chat. Elsewhere it only looks. */
export const DEMO_ACTIVE_TABS: NavTab[] = ['whatsapp-campaign', 'whatsapp-inbox'];

/** The account that shows client demos (services/demo_account on the server). */
export const isDemo = (role?: string | null) => role === 'demo';

/**
 * Whether an account may open a tab. Access Requests is the administrator's
 * alone. An account limited to some tabs (allowed) sees only those, within
 * what its role allows.
 */
export const canOpen = (role: string | null | undefined, tab: NavTab, allowed?: string[] | null): boolean => {
  if (tab === 'approvals') return role === 'admin';
  // The demo account sees the demo setup and nothing else (the server refuses the rest).
  if (role === 'demo') return DEMO_TABS.includes(tab);
  // Tabs the admin chose for an account are exactly what it sees, a view-only
  // one included (it still cannot change anything: the server refuses that).
  if (allowed && allowed.length && role !== 'admin') return allowed.includes(tab);
  if (isReadOnly(role)) return VIEW_ONLY_TABS.includes(tab);
  return true;
};

/** The tab an account lands on: the dashboard, or the first it is allowed. */
export const homeTab = (role: string | null | undefined, allowed?: string[] | null, preferred?: string | null): NavTab =>
  preferred && canOpen(role, preferred as NavTab, allowed) ? (preferred as NavTab)
    : canOpen(role, 'dashboard', allowed) ? 'dashboard' : ((allowed?.[0] as NavTab) || 'dashboard');

export const ROLE_LABELS: Record<string, string> = {
  admin: 'Admin', manager: 'Manager', operator: 'Operator', member: 'Member · view only', demo: 'Demo',
};
