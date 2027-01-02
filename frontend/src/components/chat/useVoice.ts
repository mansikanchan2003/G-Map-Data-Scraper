/**
 * Voice for Chat with DISHA (24 Dec 2026): speak a question instead of typing it.
 *
 * The browser's own Web Speech API (SpeechRecognition, webkitSpeechRecognition in Chrome, Edge and
 * Safari). Chrome sends the audio to Google's speech service to turn it into text. Firefox has no
 * SpeechRecognition; Brave and Opera have webkitSpeechRecognition but no speech service behind it, so
 * it fails with a "network" error (30 Dec 2026). On all three the mic is shown disabled with the hint
 * "Voice works in Chrome, Edge or Safari" (Brave is told by navigator.brave.isBrave(), which answers
 * later, so the mic turns off a moment after the chat opens). A browser that still fails at run time
 * (network, not-allowed) shows the same hint in its error. Typing and the speaker work everywhere.
 * The words heard so far appear in the input as the person speaks (interim results); the final text
 * is sent exactly like a typed question.
 *
 * Speaking answers aloud (speechSynthesis) is off unless the person turns the speaker on. Since 2 Jan 2027 (the
 * avatar, ../avatar/speech): brand names are said as the owner approved (pronounce: Eko "ऐको", ESAF "ई-सैफ़",
 * DISHA "दिशा"), Hindi and Hinglish are read by a Hindi voice (natural / neural voices such as Swara first), and a
 * spoken answer appears in the chat the moment her voice starts (never before; after 2.5 s anyway, or at once when
 * no voice plays).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { avatarBus, HINDI_TEXT, speakPieces, type SpeakOpts } from '../avatar/speech';

export type VoiceLang = 'hi-IN' | 'en-IN';

interface RecognitionAlternative { transcript: string }
interface RecognitionResult { isFinal: boolean; 0: RecognitionAlternative; length: number }
interface RecognitionEvent { resultIndex: number; results: ArrayLike<RecognitionResult> }
interface RecognitionErrorEvent { error: string }
interface Recognition {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  maxAlternatives: number;
  onresult: ((e: RecognitionEvent) => void) | null;
  onerror: ((e: RecognitionErrorEvent) => void) | null;
  onend: (() => void) | null;
  onstart: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}
type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

/** Browsers whose speech recognition does not work (Opera: no speech service behind it). Brave is
 * checked separately (braveBrowser), as its answer comes later. */
export function voiceBlockedBrowser(w: { navigator?: { userAgent?: string }; opr?: unknown } | undefined =
  typeof window === 'undefined' ? undefined : (window as unknown as { navigator: { userAgent: string }; opr?: unknown })): boolean {
  if (!w) return true;
  return !!w.opr || /\bOPR\//.test(w.navigator?.userAgent || '');
}

/** True in Brave (navigator.brave.isBrave()), false elsewhere or when it cannot tell. */
export async function braveBrowser(): Promise<boolean> {
  try {
    const brave = (navigator as unknown as { brave?: { isBrave?: () => Promise<boolean> } }).brave;
    return !!(brave && typeof brave.isBrave === 'function' && await brave.isBrave());
  } catch {
    return false;
  }
}

/** The mic's tooltip where voice does not work, and the same in Hinglish for the chat's error line. */
export const VOICE_BROWSERS = 'Voice works in Chrome, Edge or Safari';
export const VOICE_BROWSERS_HINGLISH = 'Bolkar poochna Chrome, Edge ya Safari mein chalta hai; yahan type karke poochiye.';

const LANG_KEY = 'disha-chat-voice-lang';
const SPEAK_KEY = 'disha-chat-speak';

const ERRORS: Record<string, string> = {
  'not-allowed': `Mic ki permission nahi mili. Browser ke address bar mein 🔒 → Microphone → Allow karein. ${VOICE_BROWSERS_HINGLISH}`,
  'service-not-allowed': `Is browser mein awaaz ki service nahi hai. ${VOICE_BROWSERS_HINGLISH}`,
  'no-speech': 'Kuch sunai nahi diya. Mic dabakar phir boliye.',
  'audio-capture': 'Koi microphone nahi mila. Mic lagakar phir koshish karein.',
  network: `Awaaz ko text mein badalne ke liye internet chahiye; connection theek hai to yeh browser awaaz nahi badal sakta. ${VOICE_BROWSERS_HINGLISH}`,
  'language-not-supported': 'Yeh bhasha is browser mein nahi chalti. EN chunkar dekhiye.',
};

/** Turns a markdown answer into plain sentences to read aloud, in pieces of at most `max` characters.
 *  Code blocks and web addresses are skipped (they sound like noise); link text, list items and table
 *  cells are kept. Every line becomes its own sentence, so a list is read item by item. */
export function speechChunks(markdown: string, max = 200): string[] {
  const lines = markdown
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/https?:\/\/\S+/g, ' ')
    .split('\n')
    .map(l => l
      .replace(/^\s*\|?\s*:?-{3,}.*$/, '')              // table divider rows
      .replace(/^\s{0,3}(#{1,6}|>|[-*+•])\s+/, '')      // heading, quote, bullet marks
      .replace(/\|/g, ', ')
      .replace(/\*\*|__|`|~~/g, '')
      .replace(/(^|\s)[*_](\S[^*_]*?)[*_](?=\s|[.,!?]|$)/g, '$1$2')
      .replace(/\s+/g, ' ')
      .replace(/\s+,/g, ',')
      .replace(/^[,\s]+|[,\s]+$/g, '')
      .trim())
    .filter(Boolean)
    .map(l => (/[.!?।:;]$/.test(l) ? l : `${l}.`));
  const sentences = lines.join(' ').match(/[^.!?।]+[.!?।]+["')\]]*|[^.!?।]+$/g) ?? [];
  const pieces: string[] = [];
  let cur = '';
  const push = () => { if (cur.trim()) pieces.push(cur.trim()); cur = ''; };
  for (const raw of sentences) {
    const s = raw.trim();
    if (!s) continue;
    if (s.length > max) {                                // one very long sentence: split at commas, then words
      push();
      let part = '';
      for (const word of s.split(/(?<=,)\s+|\s+/)) {
        if (part && (part + ' ' + word).length > max) { pieces.push(part.trim()); part = ''; }
        part += (part ? ' ' : '') + word;
      }
      if (part.trim()) pieces.push(part.trim());
      continue;
    }
    if (cur && (cur + ' ' + s).length > max) push();
    cur += (cur ? ' ' : '') + s;
  }
  push();
  return pieces;
}

export function useVoice(onFinal: (text: string) => void) {
  const [brave, setBrave] = useState(false);
  useEffect(() => { let live = true; braveBrowser().then(b => { if (live) setBrave(b); }); return () => { live = false; }; }, []);
  const found = recognitionCtor();
  const Ctor = found && !brave && !voiceBlockedBrowser() ? found : null;
  const supported = !!Ctor;
  const [lang, setLangState] = useState<VoiceLang>(() =>
    (localStorage.getItem(LANG_KEY) as VoiceLang) === 'en-IN' ? 'en-IN' : 'hi-IN');
  const [speak, setSpeakState] = useState(() => localStorage.getItem(SPEAK_KEY) === '1');
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState('');
  const [error, setError] = useState<string | null>(null);
  const rec = useRef<Recognition | null>(null);
  const finalRef = useRef(onFinal);
  finalRef.current = onFinal;

  const setLang = (l: VoiceLang) => { setLangState(l); localStorage.setItem(LANG_KEY, l); };
  const setSpeak = (on: boolean) => {
    setSpeakState(on);
    localStorage.setItem(SPEAK_KEY, on ? '1' : '0');
    if (!on) { window.speechSynthesis?.cancel(); avatarBus.setSpeaking(false); }
  };

  const stop = useCallback(() => { rec.current?.stop(); }, []);

  const start = useCallback(() => {
    if (!Ctor) return;
    rec.current?.abort();
    window.speechSynthesis?.cancel();
    avatarBus.setSpeaking(false);
    setError(null);
    setInterim('');
    const r = new Ctor();
    r.lang = lang;
    r.interimResults = true;
    r.continuous = false;
    r.maxAlternatives = 1;
    let sent = false;
    let failed = false;
    let lastHeard = '';  // Safari often ends without ever marking a result final
    r.onstart = () => setListening(true);
    r.onresult = e => {
      let heard = '';
      let final = '';
      for (let i = 0; i < e.results.length; i++) {
        const res = e.results[i];
        if (res.isFinal) final += res[0].transcript;
        else heard += res[0].transcript;
      }
      lastHeard = (final + heard).trim();
      setInterim(lastHeard);
      if (final.trim() && !sent) {
        sent = true;
        setInterim('');
        finalRef.current(final.trim());
      }
    };
    r.onerror = e => {
      failed = true;  // cancelled or broken: never send half a sentence
      if (e.error !== 'aborted') setError(ERRORS[e.error] || `Awaaz nahi pakdi gayi (${e.error}).`);
    };
    r.onend = () => {
      setListening(false);
      rec.current = null;
      if (!sent && !failed && lastHeard) {  // what was heard is the question, final or not
        sent = true;
        setInterim('');
        finalRef.current(lastHeard);
      }
    };
    rec.current = r;
    try {
      r.start();
    } catch {
      setListening(false);
    }
  }, [Ctor, lang]);

  useEffect(() => () => { rec.current?.abort(); window.speechSynthesis?.cancel(); }, []);

  const [speaking, setSpeaking] = useState(false);
  useEffect(() => avatarBus.onSpeaking(setSpeaking), []);
  const cancelSpeech = useRef<(() => void) | null>(null);

  /** Reads the whole answer aloud when the speaker is on, as a queue of short pieces (browsers, Chrome above all,
   *  stop a single long utterance part-way). onShow runs when the voice starts (or at once with the speaker off),
   *  so the answer appears as she begins to say it. */
  const say = useCallback((markdown: string, hooks: { onShow?: () => void; onEnd?: () => void } = {}) => {
    if (!speak || !('speechSynthesis' in window)) { hooks.onShow?.(); hooks.onEnd?.(); return; }
    const pieces = speechChunks(markdown).map(text => ({ text, lang: HINDI_TEXT.test(text) ? 'hi-IN' : lang }));
    if (!pieces.length) { hooks.onShow?.(); hooks.onEnd?.(); return; }
    cancelSpeech.current?.();
    cancelSpeech.current = speakPieces(pieces, hooks);
  }, [speak, lang]);

  /** Says one short line whatever the speaker setting (her reply to praise, a poke): the avatar's own voice. */
  const sayLine = useCallback((text: string, lineLang: string, hooks: { onShow?: () => void; onEnd?: () => void } = {}, opt: SpeakOpts = {}) => {
    cancelSpeech.current?.();
    cancelSpeech.current = speakPieces([{ text, lang: lineLang }], hooks, opt);
  }, []);

  return { supported, lang, setLang, speak, setSpeak, listening, interim, error, setError, start, stop, say, sayLine, speaking,
    canSpeak: typeof window !== 'undefined' && 'speechSynthesis' in window };
}
