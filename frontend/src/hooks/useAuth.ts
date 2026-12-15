import { useCallback, useEffect, useState } from 'react';
import {
  fetchMe, googleSignIn as apiGoogle, login as apiLogin, logout as apiLogout, signup as apiSignup,
  isSecondStep, type AuthUser, type SecondStep, type SignupResult,
} from '../api';
import { showTicketAlertsAgain } from '../utils/ticketAlerts';

/**
 * Who is signed in, if anyone.
 *
 * The session lives in an httpOnly cookie the page cannot read, so the answer
 * comes from the server rather than from local state. `loading` matters: until
 * that first check returns, "no user" and "not asked yet" look identical, and
 * rendering the login page during the gap would flash it at someone who is
 * already signed in.
 */
export function useAuth() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    const me = await fetchMe();
    setUser(me);
    setLoading(false);
    return me;
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  // With pinTwin on, the password only opens the second step: no user until the PIN.
  const login = useCallback(async (email: string, password: string): Promise<AuthUser | SecondStep> => {
    const me = await apiLogin(email, password);
    if (isSecondStep(me)) return me;
    showTicketAlertsAgain();   // every sign-in shows the ticket alerts again
    setUser(me);
    return me;
  }, []);

  /** The pinTwin step is done: the session is set, and this is who signed in. */
  const finish = useCallback((me: AuthUser) => {
    showTicketAlertsAgain();
    setUser(me);
  }, []);

  // Google: signed in when the account is approved; a request otherwise.
  const google = useCallback(async (credential: string, role?: 'member' | 'manager' | 'operator') => {
    const res = await apiGoogle(credential, role);
    if ('user_id' in res) { showTicketAlertsAgain(); setUser(res); }
    return res as AuthUser | SignupResult | SecondStep;
  }, []);

  const logout = useCallback(async () => {
    try {
      await apiLogout();
    } finally {
      // Cleared either way: if the call failed the cookie may still be gone,
      // and leaving the UI signed in would be the worse mistake.
      setUser(null);
    }
  }, []);

  return { user, loading, login, google, logout, finish, signup: apiSignup, refresh };
}
