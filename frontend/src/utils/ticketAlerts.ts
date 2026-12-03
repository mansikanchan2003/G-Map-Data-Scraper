// The ticket alerts on the page (4 Dec 2026): they show after every sign-in; a person can hide
// them for the rest of the day, and signing in again brings them back.

const KEY = 'tickets-alerts-hidden-until';

/** Hides the alerts until midnight tonight, in this browser. */
export const hideTicketAlertsToday = (): number => {
  const midnight = new Date();
  midnight.setHours(24, 0, 0, 0);
  try { localStorage.setItem(KEY, String(midnight.getTime())); } catch { /* private window: hidden for this page only */ }
  return midnight.getTime();
};

/** Until when they are hidden (0: shown). */
export const ticketAlertsHiddenUntil = (): number => {
  try {
    const until = Number(localStorage.getItem(KEY) || 0);
    return until > Date.now() ? until : 0;
  } catch { return 0; }
};

/** A new sign-in shows them again. */
export const showTicketAlertsAgain = () => {
  try { localStorage.removeItem(KEY); } catch { /* nothing kept */ }
};
