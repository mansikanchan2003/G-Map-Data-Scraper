import React, { useState, useEffect, useCallback } from 'react';
import {
  fetchAudienceOptions,
  type AudienceType,
  fetchAudienceSummary,
  fetchAudiencePreview,
  stashAudience,
  parkAudience,
  writeBusinessDrafts,
  type AudienceOptions,
  type AudienceSummary,
  type AudiencePlace,
} from '../api/whatsapp';
import { GeoMultiSelect, type GeoChoice } from './GeoMultiSelect';
import { PartnerPicker, type Partner } from './PartnerPicker';

/** Who a campaign goes to (17 Nov 2026): each label is its own audience. */
const WHO: { key: AudienceType; label: string; note: string; icon: string; on: string }[] = [
  { key: 'CSP', label: 'CSPs', note: 'Shops found for CSP', icon: 'storefront',
    on: 'border-sky-500 bg-sky-500/10 text-sky-300 ring-1 ring-sky-500/40' },
  { key: 'CSP_NEAR_DC', label: 'CSPs near DCs', note: "At SBI CSP centres in DCs' districts", icon: 'share_location',
    on: 'border-teal-500 bg-teal-500/10 text-teal-300 ring-1 ring-teal-500/40' },
  { key: 'DC', label: 'DCs', note: 'District Coordinator searches', icon: 'hub',
    on: 'border-purple-500 bg-purple-500/10 text-purple-300 ring-1 ring-purple-500/40' },
  { key: 'STATE_HEAD', label: 'State Heads', note: 'State Head searches', icon: 'workspace_premium',
    on: 'border-amber-500 bg-amber-500/10 text-amber-300 ring-1 ring-amber-500/40' },
  { key: 'OTHER', label: 'Other', note: 'Searches with your own label', icon: 'label',
    on: 'border-rose-500 bg-rose-500/10 text-rose-300 ring-1 ring-rose-500/40' },
];

interface Props {
  isOpen: boolean;
  onClose: () => void;
  /** The audience is stored for the campaign builder: go there. */
  onCampaign: () => void;
  /** A template is being written for the audience, which waits for it: go to the Template Studio. */
  onTemplateFirst: () => void;
  /** The demo account: one person, the demo number, whatever is picked. */
  demo?: boolean;
}

// The demo account's one contact, should the server's answer not come: the
// server puts DEMO_NUMBER in place of the phone, whatever is sent.
const DEMO_CONTACT = {
  name: 'Ayush Dubey', phone: 'demo',
  variables: { name: 'Ayush Dubey', category: 'Hardware Shop', district: 'AMBALA' },
};

// A pick's key names the levels above it ("Gujarat|Rajkot"), since the same
// district or tehsil name can exist in two places.
const SEP = '|';
const toPlace = (key: string, level: 'district' | 'tehsil'): AudiencePlace => {
  const [state, district, tehsil] = key.split(SEP);
  return level === 'district' ? { state, district } : { state, district, tehsil };
};
const under = (key: string, parent: string) => key.startsWith(parent + SEP);

/**
 * Chooses who a campaign goes to, before the builder opens.
 *
 * Geography narrows the pool, the contacted-history rule decides whether
 * people already reached are eligible, and the limit caps how many are taken.
 * Counts refresh as the selection changes so the decision is made against real
 * numbers rather than after the fact.
 */
export const AudienceSelector: React.FC<Props> = ({ isOpen, onClose, onCampaign, onTemplateFirst, demo = false }) => {
  const [options, setOptions] = useState<AudienceOptions | null>(null);
  const [states, setStates] = useState<string[]>([]);
  const [districts, setDistricts] = useState<string[]>([]);
  const [tehsils, setTehsils] = useState<string[]>([]);
  const [branches, setBranches] = useState<string[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [hiringFor, setHiringFor] = useState<AudienceType>('CSP');
  const [includeContacted, setIncludeContacted] = useState(false);
  const [limitEnabled, setLimitEnabled] = useState(false);
  const [limit, setLimit] = useState<number>(100);

  const [summary, setSummary] = useState<AudienceSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [building, setBuilding] = useState<false | 'campaign' | 'template'>(false);
  // The bank the template is for (29 Dec 2026): picked in the pop-up after "Create a template first".
  const [partnerOpen, setPartnerOpen] = useState(false);
  const [picking, setPicking] = useState<Partner | null>(null);

  const filters = {
    states,
    districts: districts.map(k => toPlace(k, 'district')),
    tehsils: tehsils.map(k => toPlace(k, 'tehsil')),
    branches,
    categories,
    hiring_for: hiringFor,
    limit: limitEnabled ? limit : null,
    include_already_contacted: includeContacted,
  };

  // Districts and tehsils depend on the levels above, so options reload when
  // those change. A pick no longer offered (its state was unticked) is
  // dropped rather than left working out of sight.
  useEffect(() => {
    if (!isOpen) return;
    fetchAudienceOptions(states, districts.map(k => toPlace(k, 'district')), hiringFor)
      .then(opts => {
        setOptions(opts);
        // A state this type has nobody in is dropped (CSPs near DCs are in Haryana and Punjab only).
        const offeredStates = new Set(opts.states.map(o => o.value));
        setStates(ss => ss.filter(s => offeredStates.has(s)));
        const offeredDistricts = new Set(opts.districts.map(o => [o.state, o.value].join(SEP)));
        const offeredTehsils = new Set(opts.tehsils.map(o => [o.state, o.district, o.value].join(SEP)));
        setDistricts(ds => ds.filter(k => offeredDistricts.has(k)));
        setTehsils(ts => ts.filter(k => offeredTehsils.has(k)));
        // A kind of business not found in the places now picked is dropped too.
        const offeredKinds = new Set((opts.categories || []).map(o => o.value));
        setCategories(cs => cs.filter(c => offeredKinds.has(c)));
      })
      .catch(() => setOptions(null));
  }, [isOpen, states.join(), districts.join(), hiringFor]);

  const refreshSummary = useCallback(async () => {
    setLoading(true);
    try {
      setSummary(await fetchAudienceSummary(filters));
    } catch {
      setSummary(null);
    } finally {
      setLoading(false);
    }
  }, [states.join(), districts.join(), tehsils.join(), branches.join(), categories.join(), hiringFor, includeContacted, limitEnabled, limit]);

  useEffect(() => {
    if (!isOpen) return;
    const t = setTimeout(refreshSummary, 250);
    return () => clearTimeout(t);
  }, [isOpen, refreshSummary]);

  if (!isOpen) return null;

  // Several states show more than one state's districts, so each district
  // then says which state it is in; tehsils always say their district.
  const manyStates = new Set((options?.districts || []).map(o => o.state)).size > 1;
  const stateChoices: GeoChoice[] = (options?.states || []).map(o => ({ key: o.value, label: o.value, count: o.businesses }));
  const districtChoices: GeoChoice[] = (options?.districts || []).map(o => ({
    key: [o.state, o.value].join(SEP), label: o.value, sub: manyStates ? o.state : null, count: o.businesses,
  }));
  const tehsilChoices: GeoChoice[] = (options?.tehsils || []).map(o => ({
    key: [o.state, o.district, o.value].join(SEP), label: o.value, sub: o.district, count: o.businesses,
  }));

  const branchChoices: GeoChoice[] = (options?.branches || []).map(b => ({
    key: b.value, label: `${b.name} (${b.value})`,
    sub: [b.pincode, b.district].filter(Boolean).join(' · '), count: b.businesses,
  }));
  const categoryChoices: GeoChoice[] = (options?.categories || []).map(o => ({ key: o.value, label: o.value, count: o.businesses }));
  const branchName = (code: string) => options?.branches?.find(b => b.value === code)?.name || code;

  const nameOf = (key: string) => key.split(SEP).pop() as string;
  const list = (keys: string[]) => keys.length <= 3 ? keys.map(nameOf).join(', ') : `${keys.slice(0, 2).map(nameOf).join(', ')} +${keys.length - 2}`;
  const scopeLabel = [
    branches.length
      ? `SBI ${branches.length <= 2 ? branches.map(branchName).join(', ') : `${branchName(branches[0])} +${branches.length - 1}`}`
      : null,
    categories.length ? (categories.length <= 2 ? categories.join(', ') : `${categories[0]} +${categories.length - 1}`) : null,
    tehsils.length ? list(tehsils) : null,
    districts.length ? list(districts) : null,
    states.length ? list(states) : 'All states',
  ].filter(Boolean).join(' · ');

  // Unticking a place unticks what was picked inside it.
  const changeStates = (next: string[]) => {
    const dropped = states.filter(s => !next.includes(s));
    setStates(next);
    setDistricts(ds => ds.filter(k => !dropped.some(s => under(k, s))));
    setTehsils(ts => ts.filter(k => !dropped.some(s => under(k, s))));
  };
  const changeDistricts = (next: string[]) => {
    const dropped = districts.filter(d => !next.includes(d));
    setDistricts(next);
    setTehsils(ts => ts.filter(k => !dropped.some(d => under(k, d))));
  };

  /**
   * "Continue to campaign": the selection goes straight to the campaign
   * builder, already loaded. "Create a template first": a template is written
   * for these businesses and the selection waits in the Template Studio until
   * it is approved, then goes on to the builder with it (the user, 2026-10-22).
   */
  const handleContinue = async (way: 'campaign' | 'template', partner: Partner = 'sbi') => {
    setBuilding(way);
    setPicking(partner);
    if (demo && way === 'campaign') {
      // Always one person, the demo number: the server's own contact if it
      // answers, the fixed one if not. Nothing here can keep it shut.
      let contacts: any[] = [DEMO_CONTACT];
      try {
        const preview = await fetchAudiencePreview(filters);
        if (preview.contacts.length > 0) contacts = preview.contacts.slice(0, 1);
      } catch { /* the fixed contact goes */ }
      stashAudience({ contacts, label: 'Demo number' });
      setBuilding(false);
      onCampaign();
      return;
    }
    try {
      const preview = await fetchAudiencePreview(filters);
      if (preview.contacts.length === 0) {
        alert('No sendable contacts match this selection.');
        return;
      }
      if (way === 'campaign') {
        stashAudience({ contacts: preview.contacts, label: scopeLabel });
        onCampaign();
        return;
      }
      const drafts = await writeBusinessDrafts({ rows: preview.contacts, count: 1, source_name: scopeLabel, partner });
      parkAudience({ contacts: preview.contacts, label: scopeLabel, template_ids: drafts.map(d => d.template_id), partner });
      setPartnerOpen(false);
      onTemplateFirst();
    } catch (err: any) {
      alert(err.message);
    } finally {
      setBuilding(false);
      setPicking(null);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-slate-950/80 flex items-center justify-center p-4">
      <div className="bg-slate-900 border border-slate-800 rounded-xl w-full max-w-2xl max-h-[92vh] overflow-y-auto shadow-2xl">
        <div className="px-6 py-4 border-b border-slate-800 flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold text-slate-100">Choose campaign audience</h2>
            <p className="text-xs text-slate-400 mt-0.5">Pick the area, then how many to reach</p>
          </div>
          <button onClick={onClose} className="text-slate-500 hover:text-slate-300">
            <span className="material-symbols-outlined">close</span>
          </button>
        </div>

        <div className="p-6 space-y-5">
          <div>
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1.5">Who to message</div>
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
              {WHO.map(w => (
                <button key={w.key} type="button" onClick={() => setHiringFor(w.key)}
                  className={`text-left rounded-lg border px-3 py-2 transition-colors ${hiringFor === w.key ? w.on : 'border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-500'}`}>
                  <span className="flex items-center gap-1.5 text-sm font-semibold">
                    <span className="material-symbols-outlined text-[17px]">{w.icon}</span>{w.label}
                  </span>
                  <span className="block text-[11px] opacity-75 mt-0.5 leading-snug">{w.note}</span>
                </button>
              ))}
            </div>
            <p className="text-[11px] text-slate-500 mt-1.5">Only businesses with this label are used.</p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <GeoMultiSelect label="State" plural="states" choices={stateChoices}
              selected={states} onChange={changeStates} />
            <GeoMultiSelect label="District" plural="districts" choices={districtChoices}
              selected={districts} onChange={changeDistricts} />
            <GeoMultiSelect label="Tehsil" plural="tehsils" choices={tehsilChoices}
              selected={tehsils} onChange={setTehsils} />
          </div>
          <p className="text-[11px] text-slate-500 -mt-2">
            Pick as many as you like. A district narrows only its own state, and a tehsil only its own district.
          </p>

          {(options?.branches?.length ?? 0) > 0 && (
            <div>
              <GeoMultiSelect label="SBI Branches" plural="SBI branches" choices={branchChoices}
                selected={branches} onChange={setBranches} emptyLabel="Any business (no branch filter)" />
              <p className="text-[11px] text-slate-500 mt-1">
                Tick branches to reach only the businesses scraped at their PIN codes. With none ticked,
                businesses are not limited to SBI branches.
              </p>
            </div>
          )}

          {(options?.categories?.length ?? 0) > 0 && (
            <div>
              <GeoMultiSelect label="Business types" plural="business types" choices={categoryChoices}
                selected={categories} onChange={setCategories} emptyLabel="Every kind of business" />
              <p className="text-[11px] text-slate-500 mt-1">
                Tick the kinds of business to reach (for example Kiosk, Hardware store). Counts are for the places picked above.
                With none ticked, every kind is reached.
              </p>
            </div>
          )}

          {/* What this selection adds up to */}
          <div className="bg-slate-950 border border-slate-800 rounded-lg p-4">
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs font-semibold text-slate-300">{scopeLabel}</span>
              {loading && <span className="text-[10px] text-slate-500">updating…</span>}
            </div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-center">
              <div>
                <div className="text-xl font-bold text-slate-200">{summary?.total_businesses?.toLocaleString() ?? '—'}</div>
                <div className="text-[10px] uppercase text-slate-500 tracking-wider">Businesses</div>
              </div>
              <div>
                <div className="text-xl font-bold text-sky-400">{summary?.with_phone?.toLocaleString() ?? '—'}</div>
                <div className="text-[10px] uppercase text-slate-500 tracking-wider">Valid phone</div>
              </div>
              <div>
                <div className="text-xl font-bold text-amber-400">{summary?.already_contacted?.toLocaleString() ?? '—'}</div>
                <div className="text-[10px] uppercase text-slate-500 tracking-wider">Already messaged</div>
              </div>
              <div>
                <div className="text-xl font-bold text-emerald-400">{summary?.never_contacted?.toLocaleString() ?? '—'}</div>
                <div className="text-[10px] uppercase text-slate-500 tracking-wider">Never messaged</div>
              </div>
            </div>
            {!!summary?.opted_out && (
              <div className="mt-3 flex items-center gap-2 rounded-md border border-rose-900/60 bg-rose-950/30 px-3 py-2 text-xs text-rose-300">
                <span className="material-symbols-outlined text-[16px]">block</span>
                <span>
                  <b>{summary.opted_out.toLocaleString()}</b> {summary.opted_out === 1 ? 'number has' : 'numbers have'} asked not
                  to be messaged and {summary.opted_out === 1 ? 'is' : 'are'} left out.
                </span>
              </div>
            )}
          </div>

          {/* Previously contacted */}
          <div className="space-y-2">
            <label className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
              People already messaged in this area
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <button
                onClick={() => setIncludeContacted(false)}
                className={`px-3 py-2.5 rounded border text-sm text-left transition-colors ${
                  !includeContacted
                    ? 'bg-emerald-950/40 border-emerald-700 text-emerald-400'
                    : 'bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-600'
                }`}
              >
                <div className="font-semibold">Exclude them</div>
                <div className="text-[11px] opacity-80">Only reach people who have never received a campaign</div>
              </button>
              <button
                onClick={() => setIncludeContacted(true)}
                className={`px-3 py-2.5 rounded border text-sm text-left transition-colors ${
                  includeContacted
                    ? 'bg-amber-950/40 border-amber-700 text-amber-400'
                    : 'bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-600'
                }`}
              >
                <div className="font-semibold">Include them</div>
                <div className="text-[11px] opacity-80">Message everyone, including previous recipients</div>
              </button>
            </div>
          </div>

          {/* How many */}
          <div className="space-y-2">
            <label className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">How many to send</label>
            <div className="flex items-center gap-3">
              <button
                onClick={() => setLimitEnabled(false)}
                className={`px-3 py-2 rounded border text-sm ${
                  !limitEnabled ? 'bg-sky-950/40 border-sky-700 text-sky-400' : 'bg-slate-950 border-slate-800 text-slate-400'
                }`}
              >
                Everyone
              </button>
              <button
                onClick={() => setLimitEnabled(true)}
                className={`px-3 py-2 rounded border text-sm ${
                  limitEnabled ? 'bg-sky-950/40 border-sky-700 text-sky-400' : 'bg-slate-950 border-slate-800 text-slate-400'
                }`}
              >
                Limit to
              </button>
              <input
                type="number"
                min={1}
                value={limit}
                disabled={!limitEnabled}
                onChange={e => setLimit(Math.max(1, Number(e.target.value) || 1))}
                className="w-28 bg-slate-950 border border-slate-700 rounded px-3 py-2 text-sm text-slate-200 outline-none disabled:opacity-40"
              />
              <span className="text-xs text-slate-500">contacts</span>
            </div>
          </div>

          {/* Outcome */}
          <div className="bg-emerald-950/30 border border-emerald-800 rounded-lg px-4 py-3 flex items-center justify-between">
            <span className="text-sm text-emerald-300">This campaign will message</span>
            <span className="text-2xl font-bold text-emerald-400">
              {demo ? '1' : (summary?.sendable?.toLocaleString() ?? '—')}
            </span>
          </div>
        </div>

        <div className="px-6 py-4 border-t border-slate-800 flex justify-between items-center">
          <button onClick={onClose} className="px-4 py-2 text-sm text-slate-400 hover:text-slate-200 font-semibold">
            Cancel
          </button>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <button
              onClick={() => setPartnerOpen(true)}
              disabled={!!building || (!demo && (!summary || summary.sendable === 0))}
              title="The Template Studio writes a template for these businesses; approve it, then go on to the campaign"
              className="px-4 py-2.5 border border-violet-600 text-violet-300 hover:bg-violet-950 disabled:opacity-40 disabled:cursor-not-allowed text-sm font-semibold rounded transition-colors flex items-center gap-2"
            >
              <span className="material-symbols-outlined text-[18px]">auto_awesome</span>
              {building === 'template' ? 'Starting the template…' : 'Create a template first'}
            </button>
            <PartnerPicker open={partnerOpen} busy={building === 'template' ? picking : null}
              onClose={() => { if (!building) setPartnerOpen(false); }}
              onPick={p => handleContinue('template', p)} />
            <button
              onClick={() => handleContinue('campaign')}
              disabled={!!building || (!demo && (!summary || summary.sendable === 0))}
              className="px-6 py-2.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 disabled:cursor-not-allowed text-white text-sm font-semibold rounded shadow transition-colors flex items-center gap-2"
            >
              <span className="material-symbols-outlined text-[18px]">campaign</span>
              {building === 'campaign' ? 'Preparing…' : 'Continue to campaign'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
