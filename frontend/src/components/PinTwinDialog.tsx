import React, { useCallback, useEffect, useRef, useState } from 'react';
import { pinTwin, type AuthUser, type SecondStep } from '../api';
import type { ApiError } from '../types/api';

/**
 * pinTwin, the second sign-in step (15 Dec 2026), after the password or Google.
 *
 * The screens follow the pinTwin integration guide (section 13): mobile number,
 * SMS code, Create PIN (key 1), Confirm PIN (key 2), PIN set; and at every later
 * sign-in, the key strip alone. Every pinTwin call is the server's: this page sends
 * the number, the code and the four digits typed through the strip, and gets back
 * the strip, the step and a masked number.
 *
 * The strip is the only pinTwin secret shown. The typed digits are kept in React
 * state only (shown as dots), never in the URL, storage, the console or analytics,
 * and are cleared after each try and when the popup closes. The OTP never reaches
 * the page at all.
 */

interface Props {
  initial: SecondStep;
  onDone: (user: AuthUser) => void;
  onCancel: (message?: string) => void;
}

const KEY_LIFE = 180;
const LOCK_LINE = 'Secured by pinTwin. Your PIN is never sent as it is, and never stored.';

/** The key strip, as on the guide's boards: positions 0-9 on tabs, the digit under each, a gap after 4. */
const KeyStrip: React.FC<{ strip: string; onTap?: (digit: string) => void; left: number }> = ({ strip, onTap, left }) => (
  <div className="select-none">
    <div className="flex items-stretch justify-center gap-1.5 sm:gap-2 rounded-2xl bg-white px-3 py-3 shadow-inner"
      style={{ border: '1px solid #e2e8f0' }}>
      {strip.split('').map((digit, pos) => {
        const left5 = pos < 5;
        const dark = pos % 2 === 0;
        const tab = left5 ? (dark ? '#141b34' : '#e2e8f0') : (dark ? '#0b6aa2' : '#d6ebf7');
        const tabText = dark ? '#ffffff' : (left5 ? '#334155' : '#0b6aa2');
        return (
          <React.Fragment key={pos}>
            {pos === 5 && <span className="w-1.5 sm:w-2.5" aria-hidden="true" />}
            <button type="button" onClick={() => onTap?.(digit)} tabIndex={-1}
              className="group flex flex-col items-center gap-1 cursor-pointer focus:outline-none"
              aria-label={`Position ${pos}`}>
              <span className="text-[9px] font-bold leading-none rounded-md px-1.5 py-1 min-w-[18px] text-center"
                style={{ background: tab, color: tabText }}>{pos}</span>
              <span className="h-10 w-7 sm:h-11 sm:w-8 rounded-lg flex items-center justify-center text-lg sm:text-xl font-extrabold transition-transform group-active:scale-90 group-hover:-translate-y-0.5"
                style={{ background: '#ffffff', color: '#0f172a', border: '1.5px solid #cbd5e1', fontFamily: 'Outfit, Inter, system-ui, sans-serif' }}>
                {digit}
              </span>
            </button>
          </React.Fragment>
        );
      })}
    </div>
    {/* How long the key has left: a bar that drains, no timer text (guide 13.4) */}
    <div className="mt-2 h-1 rounded-full bg-slate-800 overflow-hidden" aria-hidden="true">
      <div className="h-full rounded-full transition-[width] duration-1000 ease-linear"
        style={{ width: `${(left / KEY_LIFE) * 100}%`,
          background: left > 45 ? 'linear-gradient(90deg,#0b6aa2,#14b8a6)' : 'linear-gradient(90deg,#f59e0b,#ef4444)' }} />
    </div>
  </div>
);

const Dots: React.FC<{ count: number; shake: boolean }> = ({ count, shake }) => (
  <div className={`flex justify-center gap-3 my-4 ${shake ? 'pt-shake' : ''}`} aria-label={`${count} of 4 digits typed`}>
    {[0, 1, 2, 3].map(i => (
      <span key={i} className={`h-3.5 w-3.5 rounded-full transition-all duration-200 ${
        i < count ? 'bg-sky-400 scale-110 shadow-[0_0_12px_rgba(56,189,248,0.6)]' : 'bg-transparent border-2 border-slate-600'}`} />
    ))}
  </div>
);

const STYLE = `
@keyframes pt-shake { 10%,90% { transform: translateX(-1px); } 20%,80% { transform: translateX(3px); } 30%,50%,70% { transform: translateX(-6px); } 40%,60% { transform: translateX(6px); } }
.pt-shake { animation: pt-shake .45s both; }
@keyframes pt-pop { from { opacity: 0; transform: translateY(10px) scale(.97); } to { opacity: 1; transform: none; } }
.pt-pop { animation: pt-pop .35s cubic-bezier(.2,.7,.2,1) both; }
@keyframes pt-tick { from { stroke-dashoffset: 30; } to { stroke-dashoffset: 0; } }
@keyframes pt-ring { 0% { transform: scale(.6); opacity: .7; } 100% { transform: scale(1.9); opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .pt-shake, .pt-pop { animation: none !important; } }
`;

export const PinTwinDialog: React.FC<Props> = ({ initial, onDone, onCancel }) => {
  const [st, setSt] = useState<SecondStep>(initial);
  const [mobile, setMobile] = useState('');
  const [otp, setOtp] = useState('');
  const [strip, setStrip] = useState<string | null>(null);
  const [left, setLeft] = useState(0);
  const [typed, setTyped] = useState('');          // digits typed through the strip; memory only
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fatal, setFatal] = useState(false);
  const [shake, setShake] = useState(false);
  const [done, setDone] = useState<AuthUser | null>(null);
  const [resendIn, setResendIn] = useState(0);
  const entry = useRef<HTMLInputElement>(null);
  const asked = useRef<string | null>(null);

  const onPinScreen = st.step === 'pin1' || st.step === 'pin2' || st.step === 'enter';

  const fail = useCallback((err: unknown) => {
    const e = err as ApiError;
    const code = e?.code;
    setError(e?.message || 'Something went wrong. Please try again in a moment.');
    setTyped('');
    setShake(true);
    window.setTimeout(() => setShake(false), 500);
    if (code === 'restart' || e?.status === 401 && !code) setFatal(true);
    if (code === 'expired' || code === 'wrong') { setStrip(null); setLeft(0); }
    if (code === 'pin1') { setStrip(null); setSt(s => ({ ...s, step: 'pin1' })); asked.current = null; }
    if (code === 'otp') setOtp('');
  }, []);

  // Clear everything typed when the popup goes away.
  useEffect(() => () => { setTyped(''); setStrip(null); }, []);

  // One key per screen, fetched when the screen opens (the server hands back the same key if asked twice).
  const fetchKey = useCallback(async () => {
    setBusy(true);
    try {
      const k = await pinTwin.key();
      setStrip(k.strip);
      setLeft(k.expires_in);
      setTyped('');
      window.setTimeout(() => entry.current?.focus(), 30);
    } catch (err) { fail(err); } finally { setBusy(false); }
  }, [fail]);

  useEffect(() => {
    if (!onPinScreen || fatal) return;
    const marker = `${st.two_step}:${st.step}`;
    if (asked.current === marker) return;
    asked.current = marker;
    setStrip(null);
    fetchKey();
  }, [st.step, st.two_step, onPinScreen, fatal, fetchKey]);

  // The key dies after 3 minutes: strip and dots cleared, a new one only when asked for.
  useEffect(() => {
    if (!strip) return;
    const t = window.setInterval(() => setLeft(l => {
      if (l <= 1) { setStrip(null); setTyped(''); return 0; }
      return l - 1;
    }), 1000);
    return () => window.clearInterval(t);
  }, [strip]);

  useEffect(() => {
    if (resendIn <= 0) return;
    const t = window.setTimeout(() => setResendIn(r => r - 1), 1000);
    return () => window.clearTimeout(t);
  }, [resendIn]);

  // "PIN set": a short pause, then in.
  useEffect(() => {
    if (!done) return;
    const t = window.setTimeout(() => onDone(done), 1800);
    return () => window.clearTimeout(t);
  }, [done, onDone]);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await fn(); } catch (err) { fail(err); } finally { setBusy(false); }
  };

  const sendCode = () => run(async () => {
    const next = st.two_step === 'setup' && st.step === 'mobile'
      ? await pinTwin.sendOtp(mobile) : await pinTwin.sendOtp(st.two_step === 'setup' ? mobile : undefined);
    setSt(next);
    setOtp('');
    setResendIn(30);
  });

  const verifyCode = () => run(async () => {
    const next = await pinTwin.verifyOtp(otp);
    setOtp('');
    setSt(next);
  });

  const submitPin = (digits: string) => run(async () => {
    setTyped('');
    const res = await pinTwin.pin(digits);
    if ('user_id' in res) {
      setStrip(null);
      if (st.two_step === 'verify') onDone(res); else setDone(res);
    } else {
      setSt(res);
    }
  });

  const addDigit = (d: string) => {
    if (busy || !strip || !/^\d$/.test(d)) return;
    setError(null);
    setTyped(t => (t.length < 4 ? t + d : t));
  };

  const forgot = () => run(async () => {
    setStrip(null);
    const next = await pinTwin.forgot();
    setSt(next);
    setResendIn(30);
  });

  const startOver = () => run(async () => {
    asked.current = null;
    setStrip(null);
    setSt(await pinTwin.startOver());
  });

  // ---------------------------------------------------------------- screens
  let title = '';
  let sub = '';
  let chip: string | null = null;
  if (st.step === 'mobile') { title = 'Enter your mobile number'; sub = 'Use the number you want to set your pinTwin PIN for.'; }
  if (st.step === 'otp') { title = 'Enter the code'; sub = 'Type the 4-digit code we sent by SMS.'; }
  if (st.step === 'pin1') { title = 'Create your PIN'; sub = 'For each digit of your PIN, type the number under it.'; chip = 'Step 1 of 2'; }
  if (st.step === 'pin2') { title = 'Confirm your PIN'; sub = 'Type the same PIN again, using this new key.'; chip = 'Step 2 of 2'; }
  if (st.step === 'enter') { title = 'Enter your PIN'; sub = 'For each digit of your PIN, type the number under it.'; }

  const primary =
    'h-11 pl-5 pr-1.5 rounded-full bg-gradient-to-r from-slate-900 to-slate-800 text-white text-sm font-semibold inline-flex items-center gap-3 ' +
    'shadow-lg shadow-black/30 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer hover:brightness-125 transition';
  const arrow = (
    <span className="h-8 w-8 rounded-full bg-white text-slate-900 flex items-center justify-center">
      <span className="material-symbols-outlined text-[18px]">arrow_forward</span>
    </span>
  );

  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label="pinTwin">
      <style>{STYLE}</style>
      <div className="absolute inset-0 bg-slate-950/75 backdrop-blur-sm" />
      <div className="relative w-full max-w-[430px] rounded-[28px] p-px pt-pop shadow-2xl shadow-black/40"
        style={{ background: 'linear-gradient(150deg, rgba(14,165,233,0.7), rgba(20,27,52,0.3) 45%, rgba(20,184,166,0.6))' }}>
        <div className="rounded-[27px] bg-slate-900 px-6 py-6 sm:px-7 sm:py-7">
          {done ? (
            <div className="py-6 text-center">
              <div className="relative mx-auto h-16 w-16">
                <span className="absolute inset-0 rounded-full bg-emerald-400/30" style={{ animation: 'pt-ring 1.4s ease-out infinite' }} />
                <span className="relative h-16 w-16 rounded-full bg-emerald-500/15 border border-emerald-400/50 flex items-center justify-center">
                  <svg viewBox="0 0 24 24" className="h-8 w-8" fill="none" stroke="#34d399" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M5 12.5l4.5 4.5L19 7.5" strokeDasharray="30" style={{ animation: 'pt-tick .5s .1s ease-out both' }} />
                  </svg>
                </span>
              </div>
              <h3 className="mt-5 text-xl font-semibold text-slate-100">PIN set</h3>
              <p className="mt-1 text-sm text-slate-400">Done! Your PIN is set.</p>
            </div>
          ) : (
            <>
              <div className="flex items-start justify-between gap-3">
                <span className="h-10 w-10 rounded-xl flex items-center justify-center shadow-lg"
                  style={{ background: 'linear-gradient(135deg,#0b6aa2,#14b8a6)', boxShadow: '0 10px 24px -8px rgba(11,106,162,0.7)' }}>
                  <span className="material-symbols-outlined text-white text-[22px]">shield_lock</span>
                </span>
                {chip && <span className="text-[11px] font-semibold rounded-full px-2.5 py-1 bg-sky-500/15 text-sky-300 border border-sky-500/30">{chip}</span>}
              </div>
              <h3 className="mt-4 text-[22px] font-semibold tracking-tight text-slate-100">{title}</h3>
              <p className="mt-0.5 text-[13px] text-slate-400">{sub}</p>

              {st.step === 'mobile' && (
                <form className="mt-5" onSubmit={e => { e.preventDefault(); if (mobile.length === 10) sendCode(); }}>
                  <div className="flex items-center h-12 rounded-xl bg-slate-950 border border-slate-700 focus-within:border-sky-500 focus-within:ring-4 focus-within:ring-sky-500/15 transition">
                    <span className="pl-4 pr-3 text-sm text-slate-400 border-r border-slate-700">+91</span>
                    <input autoFocus inputMode="numeric" autoComplete="tel-national" value={mobile} maxLength={10}
                      onChange={e => setMobile(e.target.value.replace(/\D/g, '').slice(0, 10))}
                      className="flex-1 bg-transparent px-3 text-[15px] font-semibold tracking-wider text-slate-100 focus:outline-none"
                      placeholder="98765 43210" aria-label="Mobile number" />
                  </div>
                  <p className="mt-2 text-[12px] text-slate-500">We will send a 4-digit code to this number by SMS.</p>
                  <div className="mt-5 flex justify-end">
                    <button type="submit" className={primary} disabled={busy || mobile.length !== 10}>Continue {arrow}</button>
                  </div>
                </form>
              )}

              {st.step === 'otp' && (
                <form className="mt-5" onSubmit={e => { e.preventDefault(); if (otp.length === 4) verifyCode(); }}>
                  <label className="relative flex justify-center gap-3 cursor-text">
                    <input autoFocus inputMode="numeric" autoComplete="one-time-code" value={otp} maxLength={4}
                      onChange={e => setOtp(e.target.value.replace(/\D/g, '').slice(0, 4))}
                      className="absolute inset-0 opacity-0" aria-label="SMS code" />
                    {[0, 1, 2, 3].map(i => (
                      <span key={i} className={`h-14 w-12 rounded-xl flex items-center justify-center text-xl font-bold text-slate-100 bg-slate-950 border-2 transition ${
                        i === otp.length ? 'border-sky-500 ring-4 ring-sky-500/15' : 'border-slate-700'}`}>
                        {otp[i] || ''}
                      </span>
                    ))}
                  </label>
                  <div className="mt-3 flex items-center justify-between text-[12px]">
                    <span className="text-slate-500">Code sent to {st.mobile_hint}</span>
                    <button type="button" disabled={busy || resendIn > 0} onClick={sendCode}
                      className="font-semibold text-sky-400 hover:text-sky-300 disabled:text-slate-600 cursor-pointer disabled:cursor-default">
                      {resendIn > 0 ? `Resend code in ${resendIn}s` : 'Resend code'}
                    </button>
                  </div>
                  <div className="mt-5 flex justify-end">
                    <button type="submit" className={primary} disabled={busy || otp.length !== 4}>Verify {arrow}</button>
                  </div>
                </form>
              )}

              {onPinScreen && (
                <form className="mt-5" onSubmit={e => { e.preventDefault(); if (typed.length === 4) submitPin(typed); }}>
                  {strip ? (
                    <div onClick={() => entry.current?.focus()}>
                      <KeyStrip strip={strip} left={left} onTap={addDigit} />
                      {/* The typing goes into this field and straight out of it: it never holds a value. */}
                      <input ref={entry} value="" onChange={e => addDigit(e.target.value.slice(-1))}
                        onKeyDown={e => {
                          if (e.key === 'Backspace') setTyped(t => t.slice(0, -1));
                        }}
                        inputMode="numeric" autoComplete="off" autoCorrect="off" spellCheck={false}
                        name="pintwin-entry" data-lpignore="true" data-1p-ignore="true"
                        className="sr-only" aria-label="PIN, typed through the key strip" />
                      <Dots count={typed.length} shake={shake} />
                    </div>
                  ) : (
                    <div className="rounded-2xl border border-dashed border-slate-700 bg-slate-950/60 py-7 text-center">
                      {busy ? (
                        <span className="inline-flex items-center gap-2 text-sm text-slate-400">
                          <span className="h-4 w-4 rounded-full border-2 border-sky-400 border-t-transparent animate-spin" /> Getting your key…
                        </span>
                      ) : !fatal && (
                        <button type="button" onClick={fetchKey}
                          className="inline-flex items-center gap-1.5 text-sm font-semibold text-sky-400 hover:text-sky-300 cursor-pointer">
                          <span className="material-symbols-outlined text-[18px]">key</span> Get a new key
                        </button>
                      )}
                    </div>
                  )}
                  <p className="text-[12px] text-slate-500 leading-snug">
                    Type with your keyboard or tap the numbers.{st.step !== 'enter' && ' Avoid 1234, 1111 or your birth year.'}
                  </p>
                  <div className="mt-5 flex items-center justify-between gap-3">
                    <span className="text-[12px]">
                      {st.step === 'enter' && (
                        <button type="button" onClick={forgot} disabled={busy}
                          className="font-semibold text-slate-400 hover:text-sky-300 cursor-pointer">Forgot PIN?</button>
                      )}
                      {st.step === 'pin2' && error && (
                        <button type="button" onClick={startOver} disabled={busy}
                          className="font-semibold text-slate-400 hover:text-sky-300 cursor-pointer">Start over</button>
                      )}
                    </span>
                    <button type="submit" className={primary} disabled={busy || !strip || typed.length !== 4}>
                      {st.step === 'pin2' ? 'Set my PIN' : st.step === 'enter' ? 'Sign in' : 'Continue'} {arrow}
                    </button>
                  </div>
                </form>
              )}

              {error && (
                <div className="mt-4 flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2.5 text-[13px] text-rose-200">
                  <span className="material-symbols-outlined text-[18px] text-rose-300">error</span>
                  <span className="flex-1">{error}</span>
                </div>
              )}
              {fatal && (
                <button type="button" onClick={() => onCancel()}
                  className="mt-3 w-full h-10 rounded-xl border border-slate-700 text-sm font-semibold text-slate-200 hover:bg-slate-800 cursor-pointer">
                  Back to sign in
                </button>
              )}
              {!fatal && (
                <button type="button" onClick={() => onCancel()}
                  className="mt-4 text-[12px] text-slate-500 hover:text-slate-300 cursor-pointer">Cancel and sign out</button>
              )}
            </>
          )}
          <p className="mt-5 flex items-center justify-center gap-1.5 text-[11px] text-slate-500">
            <span className="material-symbols-outlined text-[14px]">lock</span>{LOCK_LINE}
          </p>
        </div>
      </div>
    </div>
  );
};
