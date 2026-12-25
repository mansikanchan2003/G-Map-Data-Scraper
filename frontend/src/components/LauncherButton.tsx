import React, { useEffect } from 'react';

/**
 * A small coloured button that opens a popup (22 Dec 2026, the user: the
 * Applications tab was too busy). Lead Priority, Drop-off Rescuer (25 Dec 2026),
 * Leads, Who to call today and Test recordings sit side by side as these, above the list.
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

/**
 * The popup a launcher opens (25 Dec 2026): a dark backdrop; Esc, the close button
 * or a click outside closes it. The content leaves room at its top right for the button.
 */
export const LauncherPopup: React.FC<{ onClose: () => void; width?: string; label: string; children: React.ReactNode }> = ({ onClose, width = 'max-w-6xl', label, children }) => {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-start justify-center p-3 sm:p-6 overflow-y-auto"
      onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={label} className={`relative w-full ${width} my-auto`} onClick={e => e.stopPropagation()}>
        <button onClick={onClose} title="Close (Esc)" aria-label="Close"
          className="absolute top-3 right-3 z-10 h-8 w-8 rounded-full bg-white/15 hover:bg-white/25 text-white flex items-center justify-center">
          <span className="material-symbols-outlined text-[18px]" aria-hidden="true">close</span></button>
        {children}
      </div>
    </div>
  );
};
