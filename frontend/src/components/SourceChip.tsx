import React from 'react';

/**
 * Where a lead came from (services/lead_source, 29 Dec 2026): the Kiosk website form's source
 * (Google Ads, Facebook, Instagram, ChatGPT, Google, Direct) or DISHA's own campaign. Each channel
 * has its own colour and icon, so the list reads at a glance in either theme.
 */
export interface LeadSource { key: string; label: string; detail?: string | null; via?: 'form' | 'campaign' | null }

// Only ramps the light theme redefines (amber, emerald, sky, rose, violet, purple, slate), so the
// dark washes turn into light ones there instead of dark boxes on a white page.
const STYLE: Record<string, { icon: string; chip: string }> = {
  disha: { icon: 'campaign', chip: 'border-amber-800 bg-amber-950/60 text-amber-300' },
  google_ads: { icon: 'ads_click', chip: 'border-emerald-800 bg-emerald-950/60 text-emerald-300' },
  facebook: { icon: 'thumb_up', chip: 'border-sky-800 bg-sky-950/60 text-sky-300' },
  instagram: { icon: 'photo_camera', chip: 'border-rose-800 bg-rose-950/60 text-rose-300' },
  chatgpt: { icon: 'smart_toy', chip: 'border-violet-800 bg-violet-950/60 text-violet-300' },
  google: { icon: 'travel_explore', chip: 'border-purple-800 bg-purple-950/60 text-purple-300' },
  direct: { icon: 'language', chip: 'border-slate-700 bg-slate-800/70 text-slate-300' },
};
const OTHER = { icon: 'link', chip: 'border-slate-700 bg-slate-900/70 text-slate-300' };

export const sourceStyle = (key: string) => STYLE[key] || OTHER;

export const SourceChip: React.FC<{ source?: LeadSource | null; large?: boolean }> = ({ source, large }) => {
  if (!source) return null;
  const s = sourceStyle(source.key);
  return (
    <span title={source.detail || source.label}
      className={`inline-flex items-center gap-0.5 rounded border font-semibold whitespace-nowrap ${s.chip} ${
        large ? 'px-2 py-0.5 text-[11px]' : 'px-1.5 py-0.5 text-[10px]'}`}>
      <span className={`material-symbols-outlined ${large ? 'text-[14px]' : 'text-[12px]'}`} aria-hidden="true">{s.icon}</span>
      {source.label}
    </span>
  );
};
