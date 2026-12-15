import { ForgotPasswordForm } from '../components/ForgotPasswordForm';
import { GoogleButton } from '../components/GoogleButton';
import { PinTwinDialog } from '../components/PinTwinDialog';
import React, { useState } from 'react';
import { isSecondStep, logout as apiLogout, type AuthUser, type SecondStep, type SignupResult } from '../api';

/**
 * The way in, and the way to ask to be let in.
 *
 * Signing up and signing in share one screen because they are the same
 * decision from the visitor's side. What the form makes unmissable is that
 * they are not the same outcome: a request is recorded, and access starts
 * only once an administrator approves it.
 *
 * 2 Dec 2026: made the first thing people see worth seeing: DISHA's story on
 * the left (a pin on the map becoming a partner on board), the form on the
 * right, in both themes and on a phone.
 */

interface Props {
  /** A user, or (with pinTwin on) the second step to finish first. */
  onLogin: (email: string, password: string) => Promise<AuthUser | SecondStep>;
  onSignup: (email: string, password: string, fullName?: string,
             role?: 'member' | 'manager' | 'operator') => Promise<{ message: string }>;
  /** Google's sign-in: signs in an approved account, or sends a request for a new one. */
  onGoogle?: (credential: string, role?: 'member' | 'manager' | 'operator') => Promise<AuthUser | SignupResult | SecondStep>;
  /** The pinTwin step finished: the person is signed in. */
  onSignedIn?: (user: AuthUser) => void;
}

const ALLOWED_DOMAIN = 'eko.co.in';

const field =
  'w-full h-11 bg-slate-950 border border-slate-700 rounded-xl pl-10 pr-3 text-sm text-slate-100 ' +
  'placeholder:text-slate-500 focus:border-sky-500 focus:outline-none focus:ring-4 ' +
  'focus:ring-sky-500/15 transition-all';

const ROLES = [
  { key: 'member', icon: 'visibility', name: 'Member', note: 'View only: dashboard, data, templates, campaigns' },
  { key: 'manager', icon: 'manage_accounts', name: 'Manager', note: 'Use every tab, shown as manager' },
  { key: 'operator', icon: 'engineering', name: 'Operator', note: 'Use every tab, shown as operator' },
] as const;

// DISHA's work, in four steps, for the left side.
const JOURNEY = [
  { icon: 'travel_explore', name: 'Discover', note: 'Businesses found on Google Maps, area by area' },
  { icon: 'campaign', name: 'Reach', note: 'WhatsApp campaigns to the right shops' },
  { icon: 'forum', name: 'Engage', note: 'A bot that answers, qualifies and follows up' },
  { icon: 'how_to_reg', name: 'Onboard', note: 'Documents in, a new partner on board' },
];

const STYLE = `
@keyframes disha-float-a { 0%,100% { transform: translate(0,0) scale(1); } 50% { transform: translate(40px,-30px) scale(1.08); } }
@keyframes disha-float-b { 0%,100% { transform: translate(0,0) scale(1); } 50% { transform: translate(-30px,40px) scale(0.94); } }
@keyframes disha-dash { to { stroke-dashoffset: -40; } }
@keyframes disha-rise { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: none; } }
@keyframes disha-ring { 0% { transform: scale(0.6); opacity: 0.7; } 100% { transform: scale(2.4); opacity: 0; } }
.disha-rise { animation: disha-rise .7s cubic-bezier(.2,.7,.2,1) both; }
.disha-ring { transform-box: fill-box; transform-origin: center; animation: disha-ring 2.4s ease-out infinite; }
.disha-flow { animation: disha-dash 1.6s linear infinite; }
@media (prefers-reduced-motion: reduce) {
  .disha-rise, .disha-ring, .disha-blob, .disha-flow { animation: none !important; }
}
`;

/** A map with pins sending messages to a phone: what DISHA does, drawn. */
const Illustration: React.FC = () => (
  <svg viewBox="0 0 420 220" className="w-full max-w-[440px] h-auto" aria-hidden="true">
    <defs>
      <linearGradient id="disha-route" x1="0" x2="1">
        <stop offset="0" stopColor="#f9ab10" />
        <stop offset="1" stopColor="#5eead4" />
      </linearGradient>
    </defs>
    {/* The map */}
    <rect x="8" y="22" width="230" height="176" rx="18" fill="rgba(255,255,255,0.06)" stroke="rgba(255,255,255,0.14)" />
    <path d="M8 120 C 70 100, 120 150, 238 110" stroke="rgba(255,255,255,0.12)" strokeWidth="10" fill="none" />
    <path d="M90 22 C 100 80, 70 140, 110 198" stroke="rgba(255,255,255,0.08)" strokeWidth="7" fill="none" />
    {[[58, 70], [150, 62], [118, 140], [196, 150], [64, 160]].map(([x, y], i) => (
      <g key={i}>
        <circle cx={x} cy={y} r="9" fill="#f9ab10" opacity="0.35" className="disha-ring" style={{ animationDelay: `${i * 0.45}s` }} />
        <path d={`M${x} ${y + 9} C ${x - 8} ${y}, ${x - 8} ${y - 12}, ${x} ${y - 12} C ${x + 8} ${y - 12}, ${x + 8} ${y}, ${x} ${y + 9} Z`} fill="#f9ab10" />
        <circle cx={x} cy={y - 4} r="3" fill="#0a3543" />
      </g>
    ))}
    {/* Messages travelling to the phone */}
    {[[150, 62], [196, 150], [118, 140]].map(([x, y], i) => (
      <path key={i} d={`M${x} ${y} C ${x + 70} ${y}, 270 ${110 + (i - 1) * 20}, 300 ${110 + (i - 1) * 20}`}
        stroke="url(#disha-route)" strokeWidth="2" fill="none" strokeDasharray="6 8" strokeLinecap="round"
        className="disha-flow" style={{ animationDelay: `${i * 0.3}s` }} />
    ))}
    {/* The phone, with a chat */}
    <rect x="296" y="14" width="114" height="196" rx="20" fill="#062730" stroke="rgba(255,255,255,0.25)" strokeWidth="2" />
    <rect x="306" y="34" width="94" height="160" rx="10" fill="#0b141a" />
    <rect x="314" y="46" width="62" height="18" rx="7" fill="#1f2c33" />
    <rect x="334" y="72" width="58" height="18" rx="7" fill="#005c4b" />
    <rect x="314" y="98" width="70" height="26" rx="7" fill="#1f2c33" />
    <rect x="314" y="128" width="34" height="13" rx="6" fill="#1f2c33" stroke="#5eead4" strokeOpacity="0.5" />
    <rect x="352" y="128" width="34" height="13" rx="6" fill="#1f2c33" stroke="#5eead4" strokeOpacity="0.5" />
    <rect x="330" y="150" width="62" height="18" rx="7" fill="#005c4b" />
    <circle cx="384" cy="181" r="8" fill="#22c55e" />
    <path d="M380 181 l3 3 l5 -6" stroke="white" strokeWidth="2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

export const LoginView: React.FC<Props> = ({ onLogin, onSignup, onGoogle, onSignedIn }) => {
  const [second, setSecond] = useState<SecondStep | null>(null);
  const [mode, setMode] = useState<'login' | 'signup' | 'forgot'>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [fullName, setFullName] = useState('');
  const [role, setRole] = useState<'member' | 'manager' | 'operator'>('member');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const domainLooksWrong =
    mode === 'signup' && email.includes('@') && !email.trim().toLowerCase().endsWith('@' + ALLOWED_DOMAIN);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (mode === 'login') {
        const res = await onLogin(email.trim(), password);
        if (isSecondStep(res)) { setSecond(res); setPassword(''); }
      } else {
        const res = await onSignup(email.trim(), password, fullName.trim() || undefined, role);
        setNotice(res.message);
        setPassword('');
        setMode('login');
      }
    } catch (err: any) {
      setError(err?.message || 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  };

  const [googleOn, setGoogleOn] = useState(false);
  const withGoogle = async (credential: string) => {
    if (!onGoogle) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await onGoogle(credential, mode === 'signup' ? role : undefined);
      // Signed in: the app takes over. A request: say so, like the form does.
      if (isSecondStep(res)) setSecond(res);
      else if (!('user_id' in res)) { setNotice(res.message); setMode('login'); }
    } catch (err: any) {
      setError(err?.message || 'Google sign-in failed. Try again.');
    } finally {
      setBusy(false);
    }
  };

  const switchTo = (next: 'login' | 'signup' | 'forgot') => {
    setMode(next);
    setError(null);
    setNotice(null);
  };

  const heading = mode === 'login' ? 'Welcome back' : mode === 'signup' ? 'Request access' : 'Reset your password';
  const sub = mode === 'login' ? 'Sign in with your Eko account to carry on.'
    : mode === 'signup' ? 'Tell us who you are. An administrator approves every request.'
    : 'We will email you a link to set a new one.';

  return (
    <div className="min-h-screen w-full bg-slate-950 text-slate-100 grid grid-rows-[auto_1fr] lg:grid-rows-1 lg:grid-cols-[1.05fr_1fr]">
      <style>{STYLE}</style>
      {second && (
        <PinTwinDialog initial={second}
          onDone={u => { setSecond(null); onSignedIn?.(u); }}
          onCancel={() => { setSecond(null); apiLogout().catch(() => undefined); }} />
      )}

      {/* The story: DISHA, and the four steps of its work */}
      <aside className="relative overflow-hidden text-white px-6 pt-7 pb-8 sm:px-10 lg:px-14 lg:py-12 flex flex-col rounded-b-[2rem] lg:rounded-none"
        style={{ background: 'linear-gradient(140deg, #062a35 0%, #0a3543 35%, #16435a 70%, #1c5a72 100%)' }}>
        <span className="disha-blob absolute -top-24 -left-20 h-80 w-80 rounded-full blur-3xl pointer-events-none"
          style={{ background: 'rgba(251,191,36,0.22)', animation: 'disha-float-a 14s ease-in-out infinite' }} />
        <span className="disha-blob absolute bottom-[-120px] right-[-80px] h-96 w-96 rounded-full blur-3xl pointer-events-none"
          style={{ background: 'rgba(94,234,212,0.18)', animation: 'disha-float-b 18s ease-in-out infinite' }} />
        <span className="absolute inset-0 opacity-[0.07] pointer-events-none"
          style={{ backgroundImage: 'radial-gradient(circle, white 1px, transparent 1px)', backgroundSize: '22px 22px' }} />

        <div className="relative flex items-center gap-3">
          <img src={`${import.meta.env.BASE_URL}eko-wordmark.svg`} alt="Eko" className="h-8 w-auto" />
          <span className="h-6 w-px bg-white/25" />
          <span className="text-[11px] uppercase tracking-[0.22em] font-semibold" style={{ color: 'rgba(255,255,255,0.72)' }}>Acquisition</span>
        </div>

        <div className="relative mt-6 sm:mt-8 lg:mt-auto disha-rise">
          <h1 className="text-5xl sm:text-6xl lg:text-7xl font-extrabold tracking-tight leading-none bg-clip-text text-transparent"
            style={{ backgroundImage: 'linear-gradient(100deg, #ffffff 0%, #ffffff 55%, #fcd34d 100%)' }}>DISHA</h1>
          <p className="mt-3 text-sm sm:text-base font-semibold tracking-wide" style={{ color: '#fcd34d' }}>
            Data Intelligence System for Hyperlocal Acquisition
          </p>
          <p className="mt-4 max-w-md text-sm sm:text-[15px] leading-relaxed hidden sm:block" style={{ color: 'rgba(255,255,255,0.78)' }}>
            From a pin on the map to a partner on board: find the right shops, reach them on WhatsApp,
            and bring them in, one place at a time.
          </p>
        </div>

        <div className="relative mt-8 hidden lg:block disha-rise" style={{ animationDelay: '.15s' }}>
          <Illustration />
        </div>

        <ol className="relative mt-8 lg:mb-auto hidden sm:grid grid-cols-4 gap-3 disha-rise" style={{ animationDelay: '.3s' }}>
          {JOURNEY.map((s, i) => (
            <li key={s.name} className="rounded-2xl bg-white/[0.07] border border-white/10 backdrop-blur-sm p-3">
              <div className="flex items-center gap-2">
                <span className="h-8 w-8 rounded-lg flex items-center justify-center shadow-lg"
                  style={{ background: 'linear-gradient(135deg, #fcd34d, #f59e0b)', color: '#0a3543', boxShadow: '0 8px 20px -6px rgba(245,158,11,0.45)' }}>
                  <span className="material-symbols-outlined text-[18px]">{s.icon}</span>
                </span>
                <span className="text-[10px] font-bold" style={{ color: 'rgba(255,255,255,0.4)' }}>0{i + 1}</span>
              </div>
              <div className="mt-2 text-sm font-semibold" style={{ color: '#ffffff' }}>{s.name}</div>
              <div className="text-[11.5px] leading-snug mt-0.5" style={{ color: 'rgba(255,255,255,0.62)' }}>{s.note}</div>
            </li>
          ))}
        </ol>
      </aside>

      {/* The form */}
      <main className="relative flex items-start lg:items-center justify-center px-4 pt-7 pb-10 sm:px-8 lg:py-10 overflow-hidden">
        <span className="absolute -top-40 right-[-120px] h-[28rem] w-[28rem] rounded-full blur-3xl pointer-events-none"
          style={{ background: 'rgba(20,184,166,0.13)' }} />
        <span className="absolute bottom-[-160px] left-[-100px] h-[26rem] w-[26rem] rounded-full blur-3xl pointer-events-none"
          style={{ background: 'rgba(251,191,36,0.10)' }} />
        <div className="relative w-full max-w-md disha-rise">
          <div className="mb-6">
            <h2 className="text-2xl sm:text-[28px] font-bold tracking-tight text-slate-100">{heading}</h2>
            <p className="text-sm text-slate-400 mt-1">{sub}</p>
          </div>

          <div className="rounded-3xl p-px shadow-2xl shadow-black/20"
            style={{ background: 'linear-gradient(140deg, rgba(20,184,166,0.55), rgba(22,67,90,0.25) 40%, rgba(251,191,36,0.45))' }}>
          <div className="bg-slate-900 rounded-[calc(1.5rem-1px)] p-5 sm:p-7">
            {/* Sign in | Request access, with a pill that slides between them */}
            <div className="relative grid grid-cols-2 p-1 bg-slate-950 border border-slate-800 rounded-2xl mb-6">
              <span className={`absolute top-1 bottom-1 left-1 w-[calc(50%-4px)] rounded-xl bg-gradient-to-r from-sky-600 to-teal-500 shadow-md transition-transform duration-300 ${
                mode === 'signup' ? 'translate-x-full' : 'translate-x-0'}`} />
              {(['login', 'signup'] as const).map(m => {
                const on = mode === m || (m === 'login' && mode === 'forgot');
                return (
                  <button key={m} type="button" onClick={() => switchTo(m)}
                    className={`relative z-10 h-9 text-[13px] font-semibold rounded-xl transition-colors cursor-pointer inline-flex items-center justify-center gap-1.5 ${
                      on ? 'text-white' : 'text-slate-400 hover:text-slate-200'}`}>
                    <span className="material-symbols-outlined text-[17px]">{m === 'login' ? 'login' : 'person_add'}</span>
                    {m === 'login' ? 'Sign in' : 'Request access'}
                  </button>
                );
              })}
            </div>

            {mode === 'forgot' && (
              <ForgotPasswordForm
                initialEmail={email}
                onDone={message => { switchTo('login'); setPassword(''); setNotice(message); }}
                onCancel={() => switchTo('login')}
              />
            )}

            {mode !== 'forgot' && onGoogle && (
              <div className={googleOn ? 'mb-5' : ''}>
                {googleOn && mode === 'signup' && (
                  <p className="text-[11.5px] text-slate-500 mb-2 text-center">
                    Pick the access you need below first, then continue with Google.
                  </p>
                )}
                <GoogleButton mode={mode === 'signup' ? 'signup' : 'signin'} onCredential={withGoogle}
                              onAvailable={setGoogleOn} />
                {googleOn && (
                  <div className="flex items-center gap-3 mt-5 text-[11px] uppercase tracking-wider text-slate-500">
                    <span className="h-px flex-1 bg-slate-800" />
                    or with email
                    <span className="h-px flex-1 bg-slate-800" />
                  </div>
                )}
              </div>
            )}

            {mode !== 'forgot' && <form onSubmit={submit} className="flex flex-col gap-4">
              {mode === 'signup' && (
                <div>
                  <label className="block text-xs text-slate-400 font-semibold mb-1.5">Your name</label>
                  <div className="relative">
                    <span className="material-symbols-outlined absolute left-3 top-1/2 -translate-y-1/2 text-[19px] text-slate-500">badge</span>
                    <input className={field} value={fullName} onChange={e => setFullName(e.target.value)}
                           placeholder="Your full name" autoComplete="name" />
                  </div>
                </div>
              )}

              {mode === 'signup' && (
                <div>
                  <label className="block text-xs text-slate-400 font-semibold mb-1.5">Access you need</label>
                  <div className="grid grid-cols-3 gap-2" role="radiogroup" aria-label="Access you need">
                    {ROLES.map(r => {
                      const on = role === r.key;
                      return (
                        <button key={r.key} type="button" role="radio" aria-checked={on} onClick={() => setRole(r.key)} title={r.note}
                          className={`rounded-xl border px-2 py-2.5 text-center transition-all cursor-pointer ${on
                            ? 'border-sky-500 bg-sky-500/10 ring-4 ring-sky-500/10' : 'border-slate-700 bg-slate-950 hover:border-slate-500'}`}>
                          <span className={`material-symbols-outlined text-[20px] ${on ? 'text-sky-400' : 'text-slate-500'}`}>{r.icon}</span>
                          <span className={`block text-[12.5px] font-semibold mt-0.5 ${on ? 'text-slate-100' : 'text-slate-300'}`}>{r.name}</span>
                        </button>
                      );
                    })}
                  </div>
                  <p className="mt-1.5 text-[11.5px] text-slate-500">
                    {ROLES.find(r => r.key === role)!.note}. This is a request: the administrator decides the role when approving.
                  </p>
                </div>
              )}

              <div>
                <label className="block text-xs text-slate-400 font-semibold mb-1.5">Work email</label>
                <div className="relative">
                  <span className="material-symbols-outlined absolute left-3 top-1/2 -translate-y-1/2 text-[19px] text-slate-500">mail</span>
                  <input
                    className={field}
                    type="email"
                    required
                    value={email}
                    onChange={e => setEmail(e.target.value)}
                    placeholder={`you@${ALLOWED_DOMAIN}`}
                    autoComplete="email"
                  />
                </div>
                {domainLooksWrong && (
                  <p className="text-[11.5px] text-amber-400 mt-1.5 flex items-center gap-1">
                    <span className="material-symbols-outlined text-[15px]">warning</span>
                    Only @{ALLOWED_DOMAIN} addresses can request access.
                  </p>
                )}
              </div>

              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="block text-xs text-slate-400 font-semibold">Password</label>
                  {mode === 'login' && (
                    <button type="button" onClick={() => switchTo('forgot')}
                            className="text-xs text-sky-400 hover:text-sky-300 cursor-pointer">
                      Forgot password?
                    </button>
                  )}
                </div>
                <div className="relative">
                  <span className="material-symbols-outlined absolute left-3 top-1/2 -translate-y-1/2 text-[19px] text-slate-500">lock</span>
                  <input
                    className={`${field} pr-11`}
                    type={showPassword ? 'text' : 'password'}
                    required
                    value={password}
                    onChange={e => setPassword(e.target.value)}
                    placeholder={mode === 'signup' ? 'At least 10 characters' : '••••••••'}
                    autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
                  />
                  <button type="button" onClick={() => setShowPassword(s => !s)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="absolute right-2 top-1/2 -translate-y-1/2 h-8 w-8 rounded-lg text-slate-500 hover:text-slate-200 cursor-pointer flex items-center justify-center">
                    <span className="material-symbols-outlined text-[19px]">{showPassword ? 'visibility_off' : 'visibility'}</span>
                  </button>
                </div>
                {mode === 'signup' && (
                  <p className="text-[11.5px] text-slate-500 mt-1.5">
                    At least 10 characters, mixing letters with numbers or symbols.
                  </p>
                )}
              </div>

              {error && (
                <div className="text-[12.5px] text-rose-300 flex items-start gap-2 rounded-xl border border-rose-900/70 bg-rose-950/50 px-3 py-2.5">
                  <span className="material-symbols-outlined text-[17px] shrink-0">error</span>
                  {error}
                </div>
              )}
              {notice && (
                <div className="text-[12.5px] text-emerald-300 flex items-start gap-2 rounded-xl border border-emerald-900/70 bg-emerald-950/50 px-3 py-2.5">
                  <span className="material-symbols-outlined text-[17px] shrink-0">check_circle</span>
                  {notice}
                </div>
              )}

              <button
                type="submit"
                disabled={busy}
                className="group mt-1 h-12 rounded-xl bg-gradient-to-r from-sky-600 to-teal-500 hover:brightness-110 text-white text-sm font-semibold
                           shadow-lg shadow-sky-900/30 transition-all disabled:opacity-60 disabled:cursor-not-allowed cursor-pointer
                           inline-flex items-center justify-center gap-2"
              >
                {busy
                  ? <><span className="h-4 w-4 rounded-full border-2 border-white/40 border-t-white animate-spin" />Please wait…</>
                  : <>{mode === 'login' ? 'Sign in' : 'Send request'}
                      <span className="material-symbols-outlined text-[19px] transition-transform group-hover:translate-x-0.5">arrow_forward</span></>}
              </button>
            </form>}

            {mode === 'signup' && (
              <p className="text-[11.5px] text-slate-500 mt-5 leading-relaxed border-t border-slate-800 pt-4 flex gap-2">
                <span className="material-symbols-outlined text-[16px] text-slate-500 shrink-0">verified_user</span>
                Requesting access does not create an account you can use. An administrator
                reviews every request, and you will be able to sign in once yours is approved.
              </p>
            )}
          </div>
          </div>

          <div className="mt-5 flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-[11.5px] text-slate-500">
            <span className="inline-flex items-center gap-1"><span className="material-symbols-outlined text-[15px]">lock</span>Only @{ALLOWED_DOMAIN} accounts</span>
            <span className="inline-flex items-center gap-1"><span className="material-symbols-outlined text-[15px]">shield_person</span>Every request approved by an admin</span>
            <a href={`${import.meta.env.BASE_URL}privacy.html`} className="hover:text-slate-300 underline-offset-2 hover:underline">
              Privacy Policy
            </a>
          </div>
        </div>
      </main>
    </div>
  );
};
