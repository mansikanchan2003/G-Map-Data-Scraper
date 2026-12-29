import React from 'react';
import hdfcLogo from '../assets/partners/hdfc-logo.png';
import esafLogo from '../assets/partners/esaf-logo.jpg';

/** The banks DISHA brings CSPs and agents to (29 Dec 2026): SBI, HDFC Bank and ESAF Small Finance Bank. */
export type Partner = 'sbi' | 'hdfc' | 'esaf';

const SBI_MARK = (
  <svg viewBox="0 0 64 64" className="h-9 w-9" aria-hidden="true">
    <circle cx="32" cy="32" r="30" fill="#22409A" />
    <circle cx="32" cy="32" r="9" fill="#fff" />
    <rect x="28.5" y="36" width="7" height="24" fill="#fff" />
  </svg>
);

export const PARTNERS: {
  key: Partner; name: string; short: string; tag: string; points: string[];
  ring: string; glow: string; chip: string;
}[] = [
  {
    key: 'sbi', name: 'State Bank of India', short: 'SBI', tag: 'SBI Kiosk (Customer Service Point)',
    points: ['Your state\'s language', 'Investment and earnings, as before', 'Served-branch PIN check'],
    ring: 'hover:border-sky-400 focus-visible:border-sky-400', glow: 'from-sky-500/25 via-sky-500/5',
    chip: 'bg-sky-500/15 text-sky-300 border-sky-500/40',
  },
  {
    key: 'hdfc', name: 'HDFC Bank', short: 'HDFC', tag: 'HDFC Bank Customer Service Point',
    points: ['Hindi, for Himachal\'s villages', 'No fees or figures in the copy', 'HDFC logo on the poster'],
    ring: 'hover:border-violet-400 focus-visible:border-violet-400', glow: 'from-violet-500/25 via-violet-500/5',
    chip: 'bg-violet-500/15 text-violet-300 border-violet-500/40',
  },
  {
    key: 'esaf', name: 'ESAF Small Finance Bank', short: 'ESAF', tag: 'ESAF Bank banking agent, all India',
    points: ['₹2,100 registration, Micro ATM optional', '10th pass or above', 'Your state\'s language'],
    ring: 'hover:border-amber-400 focus-visible:border-amber-400', glow: 'from-amber-500/25 via-amber-500/5',
    chip: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
  },
];

/** A bank's logo, the same size whichever bank: HDFC's sits on its blue, ESAF's on white. */
export const PartnerLogo: React.FC<{ partner: Partner; size?: 'sm' | 'lg' }> = ({ partner, size = 'lg' }) => {
  const box = size === 'lg' ? 'h-14 w-full' : 'h-6 w-14';
  if (partner === 'sbi') {
    return (
      <div className={`${box} rounded-lg bg-white flex items-center justify-center gap-2 px-2`}>
        {size === 'lg' ? SBI_MARK : <span className="scale-[.55] -mx-2">{SBI_MARK}</span>}
        <span className={`font-extrabold tracking-wide text-[#22409A] ${size === 'lg' ? 'text-2xl' : 'text-[11px]'}`}>SBI</span>
      </div>
    );
  }
  const src = partner === 'hdfc' ? hdfcLogo : esafLogo;
  const bg = partner === 'hdfc' ? 'bg-[#004C8F]' : 'bg-white';
  return (
    <div className={`${box} rounded-lg ${bg} flex items-center justify-center overflow-hidden px-2`}>
      <img src={src} alt={partner === 'hdfc' ? 'HDFC Bank' : 'ESAF Small Finance Bank'}
        className={`max-h-full max-w-full object-contain ${partner === 'esaf' ? 'scale-125' : ''}`} />
    </div>
  );
};

/** The lead's bank, as a small chip in the Inbox and the Lead Journey. */
export const BankBadge: React.FC<{ programme?: string | null; className?: string }> = ({ programme, className = '' }) => {
  const p = PARTNERS.find(x => x.key === (programme || 'sbi')) || PARTNERS[0];
  return (
    <span title={`${p.name}: ${p.tag}`}
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${p.chip} ${className}`}>
      <span className="material-symbols-outlined text-[12px]">account_balance</span>{p.short}
    </span>
  );
};

/**
 * "Which bank is this template for?" (29 Dec 2026): opens from "Create a
 * template first". SBI, HDFC and ESAF each write their own copy and poster.
 */
export const PartnerPicker: React.FC<{
  open: boolean; busy?: Partner | null; onPick: (p: Partner) => void; onClose: () => void;
}> = ({ open, busy = null, onPick, onClose }) => {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-[60] bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-4" onClick={onClose}>
      <div onClick={e => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Choose the bank"
        className="relative w-full max-w-3xl overflow-hidden rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl">
        <div className="relative px-6 pt-6 pb-5 bg-gradient-to-br from-violet-500/20 via-sky-500/10 to-amber-500/15 border-b border-slate-800">
          <div className="flex items-start justify-between gap-4">
            <div className="flex items-center gap-3">
              <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-violet-500/20 text-violet-300 ring-1 ring-violet-500/40">
                <span className="material-symbols-outlined">auto_awesome</span>
              </span>
              <div>
                <h2 className="text-lg font-bold text-slate-100">Which bank is this template for?</h2>
                <p className="text-xs text-slate-400 mt-0.5">The agent writes the copy, the poster and the bot's journey for the bank you pick.</p>
              </div>
            </div>
            <button onClick={onClose} className="text-slate-500 hover:text-slate-200" aria-label="Close">
              <span className="material-symbols-outlined">close</span>
            </button>
          </div>
        </div>
        <div className="grid gap-4 p-6 sm:grid-cols-3">
          {PARTNERS.map(p => (
            <button key={p.key} type="button" disabled={!!busy} onClick={() => onPick(p.key)}
              className={`group relative flex flex-col overflow-hidden rounded-xl border border-slate-700 bg-slate-950 p-4 text-left shadow-lg transition-all duration-200 hover:-translate-y-1 hover:shadow-2xl focus:outline-none disabled:opacity-50 disabled:hover:translate-y-0 ${p.ring}`}>
              <span className={`pointer-events-none absolute inset-x-0 top-0 h-24 bg-gradient-to-b ${p.glow} to-transparent opacity-70 transition-opacity group-hover:opacity-100`} />
              <span className="relative"><PartnerLogo partner={p.key} /></span>
              <span className="relative mt-3 text-[10px] font-bold uppercase tracking-wider text-slate-500">Generate template for</span>
              <span className="relative text-base font-bold text-slate-100">{p.name}</span>
              <span className={`relative mt-1 inline-flex w-fit rounded-full border px-2 py-0.5 text-[10px] font-semibold ${p.chip}`}>{p.tag}</span>
              <ul className="relative mt-3 space-y-1.5 text-xs text-slate-400">
                {p.points.map(pt => (
                  <li key={pt} className="flex items-start gap-1.5">
                    <span className="material-symbols-outlined text-[14px] text-emerald-400">check_circle</span>{pt}
                  </li>
                ))}
              </ul>
              <span className="relative mt-4 inline-flex items-center gap-1 text-sm font-semibold text-violet-300 group-hover:text-violet-200">
                {busy === p.key ? 'Starting the template…' : <>Generate<span className="material-symbols-outlined text-[18px] transition-transform group-hover:translate-x-1">arrow_forward</span></>}
              </span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};
