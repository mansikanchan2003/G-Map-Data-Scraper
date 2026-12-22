import React from 'react';

/**
 * A small coloured button that opens a popup (22 Dec 2026, the user: the
 * Applications tab was too busy). Leads, Who to call today and Test recordings
 * sit side by side as these, above the list.
 */
export const LauncherButton: React.FC<{
  onClick: () => void;
  icon: string;
  iconClass: string;
  background: string;
  title: string;
  count: React.ReactNode;
  sub: React.ReactNode;
}> = ({ onClick, icon, iconClass, background, title, count, sub }) => (
  <button onClick={onClick} style={{ background }}
    className="group flex-1 min-w-[15rem] h-14 pl-2.5 pr-3 rounded-xl flex items-center gap-2.5 text-left text-white shadow-md transition-transform hover:-translate-y-0.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60">
    <span className={`h-9 w-9 shrink-0 rounded-lg flex items-center justify-center group-hover:scale-105 transition-transform ${iconClass}`}>
      <span className="material-symbols-outlined text-[20px]" aria-hidden="true">{icon}</span>
    </span>
    <span className="min-w-0 flex-1 leading-tight">
      <span className="block text-[13.5px] font-semibold whitespace-nowrap">{title}
        <span className="ml-1.5 px-1.5 py-px rounded-full bg-white/20 text-[11px] font-bold align-middle tabular-nums">{count}</span></span>
      <span className="block mt-1 text-[11px] text-white/75 truncate">{sub}</span>
    </span>
    <span className="material-symbols-outlined shrink-0 text-[18px] text-white/60 group-hover:text-white" aria-hidden="true">open_in_new</span>
  </button>
);
