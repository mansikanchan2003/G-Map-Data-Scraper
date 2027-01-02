/**
 * Which browser voice DISHA speaks with, and how brand names are said (2 Jan 2027). Pure functions, no DOM: the
 * voice list is passed in, so tests/test_voice_ranking.py checks the ranking with plain objects.
 *
 * Why the owner heard a British English voice and a Gujarati-sounding Hindi one:
 * - English took any "Natural" voice when no en-IN one matched first, so Edge picked Microsoft Sonia / Libby (en-GB)
 *   and Chrome "Google UK English Female". Now Indian English comes first: Microsoft Neerja (en-IN, Edge natural),
 *   Microsoft Heera (en-IN, Windows), Google's en-IN voice (Android), other en-IN voices; then a Hindi woman's voice
 *   (Swara / Kalpana / Google हिन्दी read English with an Indian accent); then the male en-IN voices (Prabhat, Ravi);
 *   en-GB / en-US only when nothing Indian is installed.
 * - Hindi took the first voice whose name held "Natural" or "Neural", and with no Hindi voice at all it gave none,
 *   so the browser chose its own default for hi-IN (on PCs with Indian language packs that can be Gujarati or
 *   Marathi). Every utterance was also pitched up to 1.2, which bends Hindi vowels. Now only real hi-IN voices are
 *   taken, Microsoft Swara first (the owner's pick by ear), then Google हिन्दी, Microsoft Kalpana, other hi-IN women,
 *   then Madhur / Hemant; never a gu-IN / mr-IN voice. The pitch is 1.05.
 * - HDFC and SBI had no spoken form, so the Hindi voice tried to read "HDFC" as a word: now "एच डी एफ सी" and
 *   "एस बी आई" in Hindi, "H D F C" and "S B I" in English. Eko (ऐको / Aiko) and ESAF (ई-सैफ़) stay as approved.
 */

export interface VoiceLike { name: string; lang: string }

const langOf = (v: VoiceLike) => (v.lang || '').replace('_', '-').toLowerCase();

/** How well a voice suits DISHA in Hindi (0 = never). */
export function hindiScore(v: VoiceLike): number {
  const lang = langOf(v);
  if (!lang.startsWith('hi')) return 0;
  const n = v.name || '';
  if (/swara/i.test(n)) return 100;
  if (/google/i.test(n)) return 95;                     // Google हिन्दी (female)
  if (/kalpana/i.test(n)) return 90;
  if (/madhur|hemant|arjun|\bmale\b/i.test(n)) return /natural|neural/i.test(n) ? 70 : 65;
  if (/natural|neural|online/i.test(n)) return 85;      // other hi-IN women (Aarti, Ananya …)
  return 60;
}

/** How well a voice suits DISHA in English: Indian English first (0 = never). */
export function englishScore(v: VoiceLike): number {
  const lang = langOf(v);
  const n = v.name || '';
  if (lang === 'en-in') {
    if (/neerja/i.test(n)) return 100;
    if (/heera/i.test(n)) return 95;
    if (/prabhat|ravi|kunal|aarav|rehaan|\bmale\b/i.test(n)) return 55;
    if (/google/i.test(n)) return 92;
    if (/natural|neural|online/i.test(n)) return 88;
    return 85;
  }
  if (lang.startsWith('hi')) {
    const h = hindiScore(v);                           // an Indian woman's voice reads English with an Indian accent
    return h >= 85 ? 60 + (h - 85) / 2 : 0;
  }
  if (lang.startsWith('en')) return /natural|neural|online/i.test(n) ? 20 : 10;
  return 0;
}

/** The voices for `lang` (hi-IN or en-IN), best first; only voices that suit it. */
export function rankVoices<T extends VoiceLike>(lang: string, voices: T[]): T[] {
  const score = /^hi/i.test(lang) ? hindiScore : englishScore;
  return voices.map((v, i) => ({ v, s: score(v), i }))
    .filter(x => x.s > 0)
    .sort((a, b) => b.s - a.s || a.i - b.i)
    .map(x => x.v);
}

export function bestVoice<T extends VoiceLike>(lang: string, voices: T[]): T | null {
  return rankVoices(lang, voices)[0] || null;
}

/** Rate and pitch: a touch slower for clarity, and close to her natural pitch (1.2 bent Hindi vowels). */
export const VOICE_RATE = { hi: 0.95, en: 0.95 };
export const VOICE_PITCH = 1.05;

const ESAF_SAY = 'ई-सैफ़'; // her pick 2027-01-02 (option C, heard in Microsoft Swara): do not change
export const SAY_AS: Record<'hi' | 'en', [RegExp, string | (() => string)][]> = {
  hi: [[/\b(eko)(?=\b|'s|-)/gi, 'ऐको'], [/(ईको|इको|एको)/g, 'ऐको'], [/\besaf\b/gi, () => ESAF_SAY],
    [/(ईसाफ|इसाफ|एसाफ|ईसैफ|इसैफ)/g, () => ESAF_SAY], [/\bhdfc\b/gi, 'एच डी एफ सी'], [/एचडीएफसी/g, 'एच डी एफ सी'],
    [/\bsbi\b/gi, 'एस बी आई'], [/एसबीआई/g, 'एस बी आई'], [/\baww+\b/gi, 'ऑ'], [/\bdisha\b/gi, 'दिशा']],
  en: [[/\b(eko)(?=\b|'s|-)/gi, 'Aiko'], [/(ऐको|ईको|इको|एको)/g, 'Aiko'], [/\besaf\b/gi, 'ee-SAFF'],
    [/(ईसाफ|इसाफ|एसाफ|ईसैफ|इसैफ)/g, 'ee-SAFF'], [/\bhdfc\b/gi, 'H D F C'], [/एचडीएफसी/g, 'H D F C'],
    [/\bsbi\b/gi, 'S B I'], [/एसबीआई/g, 'S B I'], [/\bdisha\b/gi, 'Disha']],
};

/** What she says for `text` in `lang` (hi-IN or en-IN): brand names as the owner approved them. */
export function pronounce(text: string, lang: string): string {
  for (const [re, to] of SAY_AS[/^hi/i.test(lang) ? 'hi' : 'en']) {
    text = typeof to === 'string' ? text.replace(re, to) : text.replace(re, to);
  }
  return text;
}
