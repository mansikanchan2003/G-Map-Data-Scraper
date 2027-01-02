// Checks frontend/src/components/avatar/voices.ts (DISHA's voice ranking and spoken brand names) with plain
// objects: transpiled by the frontend's own TypeScript, no browser. Run by tests/test_voice_ranking.py.
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const root = path.resolve(__dirname, '..', '..');
const ts = require(path.join(root, 'frontend', 'node_modules', 'typescript'));
const src = fs.readFileSync(path.join(root, 'frontend', 'src', 'components', 'avatar', 'voices.ts'), 'utf8');
const js = ts.transpileModule(src, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
const m = { exports: {} };
new Function('module', 'exports', 'require', js)(m, m.exports, require);
const V = m.exports;
const v = (name, lang) => ({ name, lang });

// Edge on Windows: natural voices of many languages.
const edge = [
  v('Microsoft Sonia Online (Natural) - English (United Kingdom)', 'en-GB'),
  v('Microsoft Aria Online (Natural) - English (United States)', 'en-US'),
  v('Microsoft Dhwani Online (Natural) - Gujarati (India)', 'gu-IN'),
  v('Microsoft Madhur Online (Natural) - Hindi (India)', 'hi-IN'),
  v('Microsoft Swara Online (Natural) - Hindi (India)', 'hi-IN'),
  v('Microsoft Prabhat Online (Natural) - English (India)', 'en-IN'),
  v('Microsoft Neerja Online (Natural) - English (India)', 'en-IN'),
];
assert.strictEqual(V.bestVoice('hi-IN', edge).name, 'Microsoft Swara Online (Natural) - Hindi (India)');
assert.strictEqual(V.bestVoice('en-IN', edge).name, 'Microsoft Neerja Online (Natural) - English (India)');
// Never a Gujarati voice for Hindi, and never a voice of another language at all.
assert.ok(!V.rankVoices('hi-IN', edge).some(x => x.lang === 'gu-IN'));
assert.ok(V.rankVoices('hi-IN', edge).every(x => x.lang.startsWith('hi')));
// Madhur (male) comes after Swara even when listed first.
assert.deepStrictEqual(V.rankVoices('hi-IN', edge).map(x => x.name.split(' ')[1]), ['Swara', 'Madhur']);

// Chrome on Windows: Google voices and the Windows (desktop) ones.
const chrome = [
  v('Google US English', 'en-US'), v('Google UK English Female', 'en-GB'), v('Google हिन्दी', 'hi-IN'),
  v('Microsoft Hemant - Hindi (India)', 'hi-IN'), v('Microsoft Kalpana - Hindi (India)', 'hi-IN'),
  v('Microsoft Ravi - English (India)', 'en-IN'), v('Microsoft Heera - English (India)', 'en-IN'),
  v('Microsoft Zira - English (United States)', 'en-US'),
];
assert.strictEqual(V.bestVoice('hi-IN', chrome).name, 'Google हिन्दी');
assert.strictEqual(V.bestVoice('en-IN', chrome).name, 'Microsoft Heera - English (India)');
assert.deepStrictEqual(V.rankVoices('hi-IN', chrome).map(x => x.name), ['Google हिन्दी', 'Microsoft Kalpana - Hindi (India)',
  'Microsoft Hemant - Hindi (India)']);

// No Indian English voice installed: a Hindi woman's voice (Indian accent) before any British or American one.
const noEnIn = [v('Google UK English Female', 'en-GB'), v('Microsoft Sonia Online (Natural) - English (United Kingdom)', 'en-GB'),
  v('Microsoft Swara Online (Natural) - Hindi (India)', 'hi-IN')];
assert.strictEqual(V.bestVoice('en-IN', noEnIn).lang, 'hi-IN');
// Male Indian English after the Hindi woman, before en-GB.
const maleOnly = [v('Microsoft Sonia Online (Natural) - English (United Kingdom)', 'en-GB'), v('Microsoft Ravi - English (India)', 'en-IN')];
assert.strictEqual(V.bestVoice('en-IN', maleOnly).name, 'Microsoft Ravi - English (India)');
// Only British and American voices: still English (the natural one first); no Hindi voice: none (the browser's own).
assert.strictEqual(V.bestVoice('en-IN', [v('Google US English', 'en-US'), v('Microsoft Sonia Online (Natural) - English (United Kingdom)', 'en-GB')]).lang, 'en-GB');
assert.strictEqual(V.bestVoice('hi-IN', [v('Microsoft Dhwani Online (Natural) - Gujarati (India)', 'gu-IN'), v('Google US English', 'en-US')]), null);
// "Female" in a name is not "male"; an Android-style en_IN lang works.
assert.strictEqual(V.englishScore(v('Google English (India) Female', 'en_IN')), 92);

// Spoken brand names: HDFC and SBI as letters; Eko and ESAF exactly as approved.
assert.strictEqual(V.pronounce('HDFC Bank का Kiosk Operator', 'hi-IN'), 'एच डी एफ सी Bank का Kiosk Operator');
assert.strictEqual(V.pronounce('एचडीएफसी और एसबीआई', 'hi-IN'), 'एच डी एफ सी और एस बी आई');
assert.strictEqual(V.pronounce('HDFC or SBI', 'en-IN'), 'H D F C or S B I');
assert.strictEqual(V.pronounce('Eko और ESAF', 'hi-IN'), 'ऐको और ई-सैफ़');
assert.strictEqual(V.pronounce("Eko's ESAF offer", 'en-IN'), "Aiko's ee-SAFF offer");
assert.ok(V.VOICE_PITCH <= 1.1 && V.VOICE_RATE.en < 1);
console.log('voice ranking ok');
