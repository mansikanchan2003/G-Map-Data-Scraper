/**
 * DISHA's voice and character (2 Jan 2027, ported from the approved prototype avatar-samples/index.html).
 *
 * - pronounce(): the text on screen stays the same, only what she says changes. Eko is said "ऐको" (en "Aiko");
 *   ESAF is said "ई-सैफ़" (the owner's pick by ear, option C in Microsoft Swara: the hyphen gives a tiny lead-in so
 *   सै gets the weight; do not change); DISHA is said "दिशा".
 * - pickVoice(): a natural Hindi voice first (Swara, "Natural", "Neural"), then a female / Kalpana / Google one.
 * - compliment(): praise or thanks typed or spoken to her, answered on this device with a cute reply (never "हाय").
 * - avatarBus: the avatar's state and one-off reactions (hearts, shy, pout, poke), shared by the floating bubble and
 *   the avatar in the chat's header. No three.js here: this file is in the main bundle.
 */

export type AvatarState = 'idle' | 'listening' | 'thinking' | 'speaking' | 'happy';

const ESAF_SAY = 'ई-सैफ़'; // her pick 2027-01-02 (option C, heard in Microsoft Swara)
const SAY_AS: Record<'hi' | 'en', [RegExp, string | (() => string)][]> = {
  hi: [[/\b(eko)(?=\b|'s|-)/gi, 'ऐको'], [/(ईको|इको|एको)/g, 'ऐको'], [/\besaf\b/gi, () => ESAF_SAY],
    [/(ईसाफ|इसाफ|एसाफ|ईसैफ|इसैफ)/g, () => ESAF_SAY], [/\baww+\b/gi, 'ऑ'], [/\bdisha\b/gi, 'दिशा']],
  en: [[/\b(eko)(?=\b|'s|-)/gi, 'Aiko'], [/(ऐको|ईको|इको|एको)/g, 'Aiko'], [/\besaf\b/gi, 'ee-SAFF'],
    [/(ईसाफ|इसाफ|एसाफ|ईसैफ|इसैफ)/g, 'ee-SAFF'], [/\bdisha\b/gi, 'Disha']],
};

/** What she says for `text` in `lang` (hi-IN or en-IN): brand names as the owner approved them. */
export function pronounce(text: string, lang: string): string {
  for (const [re, to] of SAY_AS[/^hi/i.test(lang) ? 'hi' : 'en']) {
    text = typeof to === 'string' ? text.replace(re, to) : text.replace(re, to);
  }
  return text;
}

/** The best voice for a language: natural / neural voices first (Microsoft Swara for Hindi). */
export function pickVoice(lang: string, voices: SpeechSynthesisVoice[] =
  typeof window !== 'undefined' && 'speechSynthesis' in window ? window.speechSynthesis.getVoices() : []): SpeechSynthesisVoice | null {
  const two = lang.slice(0, 2).toLowerCase();
  const v = voices.filter(x => x.lang.replace('_', '-').toLowerCase().startsWith(two));
  if (two === 'hi') {
    return v.find(x => /swara|natural|neural/i.test(x.name)) || v.find(x => /female|kalpana|google/i.test(x.name)) || v[0] || null;
  }
  const inV = v.filter(x => /-in$/i.test(x.lang.replace('_', '-')));
  return inV.find(x => /natural|neural/i.test(x.name)) || inV[0] || v.find(x => /natural|neural/i.test(x.name)) || v[0] || null;
}

/** Hindi in Devanagari, or Hinglish words in Latin letters: read with a Hindi voice. */
export const HINDI_TEXT = /[\u0900-\u097F]|\b(tum|tu|aap|bahut|bohot|ho|hai|hain|kitni|kitna|kitne|yaar|meri|mera|kya|nahi|karo|kaise|mein|hoon|batao|aapka|aapki)\b/i;

// ---- Compliments: DISHA blushes, gets shy, hearts float up, and answers sweetly ----
const PRAISE = /(cute|pretty|beautiful|lovely|sweet|adorable|awesome|amazing|smart|clever|brilliant|good job|well done|great job|nice|best|love you|you rock|क्यूट|प्यारी|प्यारा|प्यार|सुंदर|सुन्दर|ख़ूबसूरत|खूबसूरत|अच्छी|बढ़िया|शानदार|कमाल|स्मार्ट|होशियार|समझदार|स्वीट|लवली|pyari|pyaari|pyara|sundar|khubsurat|khoobsurat|achhi|acchi|badhiya|badiya|shandar|kamaal|kamal|hoshiyar|samajhdar)/i;
const THANKS = /(thank|thanks|thx|धन्यवाद|शुक्रिया|थैंक|dhanyavad|dhanyawad|shukriya)/i;
const HI = /[\u0900-\u097F]|\b(tum|tu|aap|bahut|bohot|ho|hai|kitni|kitna|yaar|meri|mera)\b/i;
/** A question about the work ("best campaign kaunsa hai", "thanks, how many leads today?") is never a compliment. */
const WORK = /\b(which|what|how many|how much|where|when|show|kaunsa|kaunsi|konsa|konsi|kitne|kahan|kab|dikhao|campaigns?|leads?|templates?|agents?|reports?|numbers?|data|tabs?|sheets?|messages?|inbox|goal|target|esaf|sbi|hdfc|eko|fee|kiosk|csp|branch(es)?|applications?|documents?)\b|कौन|कितने|कहाँ|कहां|लीड|कैंपेन|टेम्पलेट|डॉक्यूमेंट/i;

const REPLIES: Record<string, string[]> = {
  praise_hi: ['Aww, आपने तो मुझे शर्मा दिया! थैंक यू, आप भी बहुत प्यारे हैं।', 'सच में? मेरा तो दिन बन गया! चलिए, अब मिलकर और लीड्स लाते हैं।',
    'अरे वाह, इतनी तारीफ़! मैं तो खुशी से उछल रही हूँ।', 'थैंक यू! ये तारीफ़ मैं संभाल के रखूँगी, बिल्कुल अपने दिल के पास।',
    'आप बहुत स्वीट हैं! आपकी मदद करके मुझे सच में बहुत अच्छा लगता है।'],
  praise_en: ['Aww, you just made me blush! Thank you, you\'re sweet too.', 'Really? You made my whole day! Now let\'s go get some leads together.',
    'Hehe, stop it, I\'m all pink now! Thank you!', 'Thank you! I\'m keeping that one close to my heart.'],
  thanks_hi: ['आपका स्वागत है! जब भी ज़रूरत हो, मैं यहीं हूँ।', 'अरे, इसमें थैंक यू कैसा! आपकी मदद करना तो मुझे अच्छा लगता है।'],
  thanks_en: ['You\'re so welcome! I\'m right here whenever you need me.', 'Anytime! Helping you is my favourite part of the day.'],
};
const used: Record<string, number> = {};
function pick(k: string): string {
  const a = REPLIES[k];
  used[k] = ((used[k] ?? -1) + 1) % a.length;
  return a[used[k]];
}

export interface Compliment { kind: 'praise' | 'thanks'; lang: 'hi-IN' | 'en-IN'; reply: string }

/** Praise or thanks said to her (short, and not a question about the work), with her reply; else null. */
export function compliment(text: string): Compliment | null {
  const t = (text || '').trim();
  if (!t || t.split(/\s+/).length > 10 || WORK.test(t)) return null;
  const hi = HI.test(t);
  const lang = hi ? 'hi-IN' : 'en-IN';
  const L = hi ? 'hi' : 'en';
  if (PRAISE.test(t)) return { kind: 'praise', lang, reply: pick('praise_' + L) };
  if (THANKS.test(t)) return { kind: 'thanks', lang, reply: pick('thanks_' + L) };
  return null;
}

export const POKE_LINES = ['आउच!', 'अरे! लगती है ना!', 'ओए, क्या कर रहे हो!', 'हम्म्! अब मैं रूठ गई।'];
export const TICKLE_LINES = ['हीही, गुदगुदी होती है!', 'अरे, गुदगुदी मत करो!'];

// ---- The bus: one state for every avatar on the page, plus one-off reactions ----
export type AvatarEvent =
  | { type: 'hearts' }
  | { type: 'shy' }
  | { type: 'unpout' }
  | { type: 'poke'; onHead: boolean; count: number }
  | { type: 'happy'; ms: number };

type Listener = (e: AvatarEvent) => void;
const listeners = new Set<Listener>();
let pulse = 0;
let speakingNow = false;
const speakingListeners = new Set<(on: boolean) => void>();

export const avatarBus = {
  emit(e: AvatarEvent) { listeners.forEach(l => l(e)); },
  on(l: Listener) { listeners.add(l); return () => { listeners.delete(l); }; },
  /** A word boundary of her voice: the mouth opens with it. */
  pulse() { pulse = 1; },
  /** The voice's level, 0..1 (decays between boundaries). */
  level(): number { pulse *= 0.85; return Math.min(1, 0.25 + pulse * 0.7 + Math.random() * 0.25); },
  get speaking() { return speakingNow; },
  setSpeaking(on: boolean) { if (on !== speakingNow) { speakingNow = on; speakingListeners.forEach(l => l(on)); } },
  onSpeaking(l: (on: boolean) => void) { speakingListeners.add(l); return () => { speakingListeners.delete(l); }; },
};

export interface SpeakOpts { rate?: number; pitch?: number; lang?: string }

/**
 * Says short pieces one after another. The words are shown (onShow) the moment her voice starts (the first
 * utterance's "start"), never before; if the voice has not started after 2.5 s, they are shown anyway. An
 * utterance that ends without ever starting is treated as an error: the words are shown and she "speaks" for
 * their reading time. onEnd runs once, when she has finished.
 */
export function speakPieces(pieces: { text: string; lang: string }[], hooks: { onShow?: () => void; onEnd?: () => void } = {},
  opt: SpeakOpts = {}): () => void {
  let shown = false;
  let ended = false;
  const timers: number[] = [];
  const show = () => { if (shown) return; shown = true; hooks.onShow?.(); };
  const end = () => { if (ended) return; ended = true; timers.forEach(clearTimeout); avatarBus.setSpeaking(false); hooks.onEnd?.(); };
  const readingTime = () => Math.min(9000, Math.max(2500, pieces.reduce((n, p) => n + p.text.length, 0) * 70));
  if (!pieces.length) { show(); end(); return () => {}; }
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
    show();
    avatarBus.setSpeaking(true);
    timers.push(setTimeout(end, readingTime()) as unknown as number);
    return end;
  }
  const synth = window.speechSynthesis;
  synth.cancel();
  timers.push(window.setTimeout(show, 2500));
  const fail = () => {
    if (ended) return;
    if (shown && avatarBus.speaking) { end(); return; }
    show();
    avatarBus.setSpeaking(true);
    timers.push(window.setTimeout(end, readingTime()));
  };
  pieces.forEach((p, i) => {
    const u = new SpeechSynthesisUtterance(pronounce(p.text, p.lang));
    u.lang = p.lang;
    const v = pickVoice(p.lang);
    if (v) u.voice = v;
    u.rate = opt.rate || (/^hi/i.test(p.lang) ? 0.95 : 1.0);
    u.pitch = opt.pitch || 1.2;
    let started = false;
    u.onboundary = () => avatarBus.pulse();
    u.onstart = () => { started = true; show(); avatarBus.setSpeaking(true); };
    u.onend = () => { if (!started && i === 0) { fail(); return; } if (i === pieces.length - 1) end(); };
    u.onerror = () => { if (i === 0 || !started) fail(); else end(); };
    synth.speak(u);
  });
  return () => { synth.cancel(); show(); end(); };
}

/** Warms the voice on the first tap, so her first real sentence starts without a delay. */
export function warmVoiceOnce() {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) return;
  const warm = () => {
    window.removeEventListener('pointerdown', warm);
    const w = new SpeechSynthesisUtterance(' ');
    w.volume = 0;
    w.lang = 'hi-IN';
    const v = pickVoice('hi-IN');
    if (v) w.voice = v;
    window.speechSynthesis.speak(w);
  };
  window.speechSynthesis.getVoices();
  window.addEventListener('pointerdown', warm, { once: true });
}
