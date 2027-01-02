/**
 * DISHA in 3D (2 Jan 2027): the character from the approved prototype (avatar-samples/index.html), ported
 * faithfully: no bindi, brown sparkly eyes with lashes, pigtails with pink bows, a flower clip, a teal dress and a
 * headset. States idle / listening / thinking / speaking / happy; head and eyes follow the pointer; hands move
 * while she talks (a new explaining pose every 0.7–1.5 s, small beats with the voice), hand to chin while
 * thinking, a wave when happy, hands to cheeks when shy, a startle when poked and arms crossed when she pouts.
 * Praise: blush, shy pose and hearts. A tap on her face (not a drag): a little "bonk" (boing, head knocked back,
 * eyes squeezed, an "o" mouth; dizzy stars on the third poke, then she pouts); a tap on her body makes her giggle.
 *
 * Loaded on demand (DishaAvatar3D imports this file dynamically), so three.js stays out of the main bundle.
 * With prefers-reduced-motion she keeps her expressions but does not float, bounce, follow the pointer or spawn
 * hearts and stars. The loop pauses while the canvas is hidden.
 */
import * as THREE from 'three';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { avatarBus, type AvatarState } from './speech';

export interface AvatarOptions {
  framing: 'bust' | 'full';
  reduced: boolean;
  /** Taps on her face or body react (the chat's header avatar); the launcher bubble leaves taps to its click. */
  pokeable: boolean;
  onPoke?: (onHead: boolean, count: number) => void;
}

export interface AvatarHandle {
  setState: (s: AvatarState) => void;
  resize: () => void;
  dispose: () => void;
}

type Mat = THREE.MeshPhysicalMaterialParameters;
const M = (color: number, o: Mat = {}) => new THREE.MeshPhysicalMaterial({ color, roughness: .5, clearcoat: .25, clearcoatRoughness: .4, sheen: .25, sheenColor: new THREE.Color(0xffffff), envMapIntensity: .55, ...o });
const glossy = (c: number) => new THREE.MeshPhysicalMaterial({ color: c, roughness: .08, clearcoat: 1, clearcoatRoughness: .05 });
const sph = (r: number, m: THREE.Material, s = 48) => { const x = new THREE.Mesh(new THREE.SphereGeometry(r, s, s), m); x.castShadow = true; return x; };

interface Rig { f: THREE.Group; eyes: THREE.Mesh[]; eg: THREE.Group[]; mouth: THREE.Mesh; cheeks: THREE.Mesh[]; smile?: THREE.Object3D }

// shared face: eyes (with lids), mouth, cheeks
function face(parent: THREE.Object3D, { y = 0, z = .78, spread = .27, eyeR = .13, skin = 0xffe0c8, mouthY = -.2 } = {}): Rig {
  const f = new THREE.Group(); f.position.set(0, y, 0); parent.add(f);
  const eyes: THREE.Mesh[] = [], eg: THREE.Group[] = [];
  for (const s of [-1, 1]) {
    const e = new THREE.Group(); e.position.set(s * spread, 0, z); f.add(e); eg.push(e);
    const white = sph(eyeR, glossy(0xffffff)); white.scale.set(1, 1.15, .6); e.add(white);
    const iris = sph(eyeR * .74, glossy(0x6b3b22)); iris.position.z = eyeR * .32; iris.scale.set(1, 1.12, .5); e.add(iris);
    const pup = sph(eyeR * .42, glossy(0x140c08)); pup.position.z = eyeR * .2; iris.add(pup);
    const ring = sph(eyeR * .6, new THREE.MeshPhysicalMaterial({ color: 0xb07040, roughness: .2, transparent: true, opacity: .55 })); ring.position.set(0, -eyeR * .2, eyeR * .12); ring.scale.set(1, .55, .4); iris.add(ring);
    const hl = sph(eyeR * .24, new THREE.MeshBasicMaterial({ color: 0xffffff })); hl.position.set(eyeR * .28, eyeR * .32, eyeR * .66); iris.add(hl);
    const hl2 = sph(eyeR * .11, new THREE.MeshBasicMaterial({ color: 0xffffff })); hl2.position.set(-eyeR * .25, -eyeR * .3, eyeR * .66); iris.add(hl2);
    const lashM = M(0x1a1014, { roughness: .6 });
    // upper lid line
    const lidLine = new THREE.Mesh(new THREE.TorusGeometry(eyeR * 1.02, eyeR * .09, 8, 32, Math.PI * .9), lashM); lidLine.rotation.z = Math.PI * .05; lidLine.scale.set(1, 1.15, 1); lidLine.position.z = eyeR * .18; e.add(lidLine);
    for (let i = 0; i < 3; i++) { const l = new THREE.Mesh(new THREE.CapsuleGeometry(eyeR * .07, eyeR * .32, 4, 8), lashM); const ang = (.28 + i * .2) * Math.PI * .5; l.position.set(s * Math.cos(ang) * eyeR * 1.05, Math.sin(ang) * eyeR * 1.2, eyeR * .15); l.rotation.z = -s * (Math.PI / 2 - ang) - s * .35; e.add(l); }
    const brow = new THREE.Mesh(new THREE.CapsuleGeometry(eyeR * .08, eyeR * .9, 4, 8), M(0x3a2420, { roughness: .8 })); brow.rotation.z = Math.PI / 2 + s * .18; brow.position.set(s * eyeR * .1, eyeR * 1.85, eyeR * .05); e.add(brow);
    eyes.push(iris);
  }
  const mouth = new THREE.Mesh(new THREE.SphereGeometry(.09, 32, 16), M(0xc2415f, { roughness: .5 })); mouth.position.set(0, mouthY, z + .02); mouth.scale.set(1, .25, .4); f.add(mouth);
  const tongue = sph(.05, M(0xff7b8f)); tongue.position.set(0, -.02, .03); mouth.add(tongue);
  const smile = new THREE.Mesh(new THREE.TorusGeometry(.075, .013, 8, 24, Math.PI), M(0xc2415f)); smile.rotation.z = Math.PI; smile.position.set(0, mouthY + .03, z + .03); f.add(smile);
  const nose = sph(.025, M(skin)); nose.position.set(0, mouthY + .13, z + .04); f.add(nose);
  const cheeks: THREE.Mesh[] = [];
  for (const s of [-1, 1]) { const ch = sph(.09, M(0xff8fa3, { transparent: true, opacity: .6, roughness: .9 })); ch.scale.set(1.35, .75, .3); ch.position.set(s * (spread + .13), mouthY + .07, z - .05); f.add(ch); cheeks.push(ch); }
  return { f, eyes, eg, mouth, cheeks, smile };
}

function makeGirl() {
  const g = new THREE.Group(), skin = 0xffdcc6;
  const HAIR = new THREE.MeshPhysicalMaterial({ color: 0x2a1812, roughness: .45, sheen: .6, sheenColor: new THREE.Color(0x8a5a40), clearcoat: .3, envMapIntensity: .6 });
  const DRESS = 0x2cc4b3, PINK = 0xff8fb1;
  // flared dress (lathe) + white collar
  const pts = [[0, .02], [.55, .05], [.62, .15], [.5, .55], [.36, .95], [.3, 1.05], [0, 1.08]].map(([x, y]) => new THREE.Vector2(x, y));
  const body = new THREE.Mesh(new THREE.LatheGeometry(pts, 48), M(DRESS, { roughness: .6, sheen: .8, sheenColor: new THREE.Color(0xd8fff9) })); body.castShadow = true; g.add(body);
  const hem = new THREE.Mesh(new THREE.TorusGeometry(.6, .035, 12, 64), M(0xffffff)); hem.rotation.x = Math.PI / 2; hem.position.y = .12; g.add(hem);
  for (const s of [-1, 1]) { const col = sph(.16, M(0xffffff, { roughness: .5 })); col.scale.set(1.2, .35, .9); col.position.set(s * .13, 1.02, .2); col.rotation.z = s * .3; g.add(col); }
  const bow = new THREE.Group(); bow.position.set(0, .98, .3); g.add(bow);
  for (const s of [-1, 1]) { const w = new THREE.Mesh(new THREE.ConeGeometry(.08, .14, 16), M(PINK)); w.rotation.z = s * Math.PI / 2; w.position.x = s * .07; bow.add(w); }
  bow.add(sph(.035, M(PINK)));
  // arms pivot at the shoulder
  const arms: THREE.Group[] = [];
  for (const s of [-1, 1]) {
    const piv = new THREE.Group(); piv.position.set(s * .34, .93, 0); piv.rotation.z = s * .35; piv.userData.side = s; g.add(piv);
    const arm = new THREE.Mesh(new THREE.CapsuleGeometry(.11, .34, 8, 16), M(skin)); arm.position.y = -.28; arm.castShadow = true; piv.add(arm);
    arms.push(piv);
  }
  const head = new THREE.Group(); head.position.y = 1.62; g.add(head);
  const skull = sph(.78, M(skin, { sheen: .5, sheenColor: new THREE.Color(0xffe8e0) })); skull.scale.set(1, .93, .92); head.add(skull);
  // hair: back volume, side-swept bangs, long pigtails with bows
  const hair = sph(.84, HAIR); hair.scale.set(1.04, 1.02, .92); hair.position.set(0, .1, -.2); head.add(hair);
  const fringe = new THREE.Mesh(new THREE.SphereGeometry(.81, 64, 32, 0, Math.PI * 2, 0, Math.PI * .3), HAIR); fringe.scale.set(1.01, 1, .95); fringe.position.set(0, .05, 0); fringe.rotation.set(.42, 0, -.12); head.add(fringe);
  const swoop = sph(.3, HAIR); swoop.scale.set(1.3, .45, .6); swoop.position.set(-.3, .44, .52); swoop.rotation.z = .35; head.add(swoop);
  const tails: THREE.Group[] = [];
  for (const s of [-1, 1]) {
    const side = new THREE.Mesh(new THREE.CapsuleGeometry(.14, .5, 8, 16), HAIR); side.position.set(s * .72, -.2, .12); side.rotation.z = s * .08; head.add(side);
    const tail = new THREE.Group(); tail.position.set(s * .78, .32, -.15); head.add(tail); tails.push(tail);
    const t1 = new THREE.Mesh(new THREE.CapsuleGeometry(.2, .55, 8, 24), HAIR); t1.position.set(s * .18, -.42, 0); t1.rotation.z = s * .35; t1.castShadow = true; tail.add(t1);
    const t2 = sph(.16, HAIR); t2.position.set(s * .32, -.82, .02); tail.add(t2);
    const tie = new THREE.Group(); tail.add(tie);
    for (const k of [-1, 1]) { const w = new THREE.Mesh(new THREE.ConeGeometry(.1, .18, 16), M(PINK, { clearcoat: .6 })); w.rotation.z = k * Math.PI / 2; w.position.set(k * .09, 0, .05); tie.add(w); }
    tie.add(sph(.05, M(PINK)));
  }
  const flower = new THREE.Group(); flower.position.set(.42, .5, .55); flower.rotation.set(-.4, .5, 0); head.add(flower);
  for (let i = 0; i < 5; i++) { const pe = sph(.065, M(0xffffff, { sheen: 1, sheenColor: new THREE.Color(PINK) })); const a = i / 5 * Math.PI * 2; pe.position.set(Math.cos(a) * .07, Math.sin(a) * .07, 0); pe.scale.set(1, 1, .5); flower.add(pe); }
  flower.add(sph(.04, M(0xffc34d)));
  // slim headset
  const hs = new THREE.Mesh(new THREE.TorusGeometry(.87, .025, 12, 64, Math.PI), M(0xffffff, { roughness: .3 })); hs.position.set(0, .05, -.05); head.add(hs);
  for (const s of [-1, 1]) { const cup = new THREE.Mesh(new THREE.CylinderGeometry(.13, .13, .1, 32), M(PINK, { clearcoat: .8 })); cup.rotation.z = Math.PI / 2; cup.position.set(s * .86, .02, -.05); head.add(cup); }
  const mic = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3([new THREE.Vector3(-.88, -.02, 0), new THREE.Vector3(-.74, -.4, .4), new THREE.Vector3(-.36, -.44, .66)]), 24, .014, 8), M(0xffffff)); head.add(mic);
  const micTip = sph(.04, M(PINK)); micTip.position.set(-.36, -.44, .66); head.add(micTip);
  const rig = face(head, { y: -.04, z: .66, spread: .28, eyeR: .165, skin, mouthY: -.33 });
  return { g, head, rig, arms, body, tails };
}

// ---- Hand gestures: each pose is a target for both arms: x = forward (negative), z = out to the side ----
const POSES: Record<string, [[number, number], [number, number]]> = {
  rest: [[0, .35], [0, .35]],
  open: [[-1.05, .75], [-1.05, .75]],       // both palms open, "see?"
  explainR: [[-.25, .38], [-1.35, .5]],     // right hand explains
  explainL: [[-1.35, .5], [-.25, .38]],     // left hand explains
  wide: [[-.55, 1.15], [-.55, 1.15]],       // "all of it"
  point: [[-.3, .4], [-1.7, .18]],          // points forward
  count: [[-.9, .2], [-1.95, .05]],         // hand up near chest, counting
  chin: [[-.2, .36], [-2.35, -.05]],        // thinking: hand to chin
  cheeks: [[-2.5, -.1], [-2.5, -.1]],       // shy: hands to cheeks
  wave: [[-.2, .36], [-.35, 2.45]],         // happy wave
  startle: [[-.9, 1.3], [-.9, 1.3]],        // poked
  cross: [[-1.5, -.55], [-1.35, -.45]],     // pout: arms crossed
};
const TALK = ['open', 'explainR', 'explainL', 'wide', 'point', 'count', 'explainR', 'open'];

const heartShape = (() => { const h = new THREE.Shape(); h.moveTo(0, .25); h.bezierCurveTo(0, .3, -.05, .42, -.2, .42); h.bezierCurveTo(-.42, .42, -.42, .15, -.42, .15); h.bezierCurveTo(-.42, 0, -.28, -.18, 0, -.35); h.bezierCurveTo(.28, -.18, .42, 0, .42, .15); h.bezierCurveTo(.42, .15, .42, .42, .2, .42); h.bezierCurveTo(.05, .42, 0, .3, 0, .25); return h; })();
const starShape = (() => { const s = new THREE.Shape(); for (let i = 0; i < 10; i++) { const r = i % 2 ? .05 : .12, a = i / 10 * Math.PI * 2 - Math.PI / 2; if (i) s.lineTo(Math.cos(a) * r, Math.sin(a) * r); else s.moveTo(Math.cos(a) * r, Math.sin(a) * r); } return s; })();

let actx: AudioContext | null = null;
function boing() {
  try {
    const AC = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    actx = actx || new AC();
    const o = actx.createOscillator(), g = actx.createGain(), n = actx.currentTime;
    o.type = 'sine'; o.frequency.setValueAtTime(720, n); o.frequency.exponentialRampToValueAtTime(180, n + .22);
    g.gain.setValueAtTime(.25, n); g.gain.exponentialRampToValueAtTime(.001, n + .3);
    o.connect(g).connect(actx.destination); o.start(n); o.stop(n + .32);
  } catch { /* no audio */ }
}

function softwareGl(renderer: THREE.WebGLRenderer): boolean {
  try {
    const gl = renderer.getContext();
    const info = gl.getExtension('WEBGL_debug_renderer_info');
    const name = String(info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER));
    return /swiftshader|llvmpipe|software|basic render/i.test(name);
  } catch {
    return false;
  }
}

export function createAvatar(canvas: HTMLCanvasElement, opts: AvatarOptions): AvatarHandle {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  // A computer without a graphics card draws WebGL on the processor (SwiftShader, llvmpipe, Basic Render):
  // there she is drawn lighter and at most 15 times a second, so the app around her stays quick.
  const soft = softwareGl(renderer);
  // There the launcher bubble (the one that cannot be poked) is drawn as with reduced motion: a short burst of
  // frames when her state changes, then no loop. It is on every page, and even at a low frame rate a
  // software-drawn bubble keeps a processor core busy all the time (seen in the SaaS browser test, 2 Jan 2027),
  // so a few open pages starve the rest of the computer. The open chat's header still moves.
  const still = soft && !opts.pokeable;
  opts = { ...opts, reduced: opts.reduced || still };
  let stillFrames = 12;
  renderer.setPixelRatio(soft ? 1 : Math.min(window.devicePixelRatio || 1, 2));
  renderer.shadowMap.enabled = !soft; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.outputColorSpace = THREE.SRGBColorSpace;
  const scene = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(renderer);
  const envTex = pmrem.fromScene(new RoomEnvironment(), .04).texture;
  scene.environment = envTex;
  const full = opts.framing === 'full';
  const cam = new THREE.PerspectiveCamera(32, 1, .1, 100);
  const target = full ? new THREE.Vector3(0, 1.3, 0) : new THREE.Vector3(0, 1.62, 0);
  cam.position.set(0, full ? 1.45 : 1.75, full ? 7.2 : 5.1); cam.lookAt(target);
  scene.add(new THREE.HemisphereLight(0xffffff, 0xbfd9d4, .7));
  const key = new THREE.DirectionalLight(0xffffff, 2.2); key.position.set(3, 5, 4); key.castShadow = full; key.shadow.mapSize.set(1024, 1024); key.shadow.radius = 6; scene.add(key);
  const rim = new THREE.DirectionalLight(0x7ff5e6, 1.4); rim.position.set(-4, 3, -3); scene.add(rim);
  if (full) { const ground = new THREE.Mesh(new THREE.CircleGeometry(3, 64), new THREE.ShadowMaterial({ opacity: .18 })); ground.rotation.x = -Math.PI / 2; ground.receiveShadow = true; scene.add(ground); }

  const C = makeGirl(); scene.add(C.g);
  const { g, head, rig, arms, body } = C;
  // listening rings + thinking dots
  const rings = [0, 1].map(() => { const r = new THREE.Mesh(new THREE.TorusGeometry(1, .015, 8, 96), new THREE.MeshBasicMaterial({ color: 0x0fb5a6, transparent: true, opacity: 0 })); r.position.set(0, 1.45, 0); scene.add(r); return r; });
  const dots = [0, 1, 2].map(() => { const d = sph(.07, new THREE.MeshStandardMaterial({ color: 0xffb547, emissive: 0xffb547, emissiveIntensity: .6 })); scene.add(d); d.visible = false; return d; });
  const heartGeo = new THREE.ExtrudeGeometry(heartShape, { depth: .12, bevelEnabled: true, bevelSize: .05, bevelThickness: .05, bevelSegments: 4 }); heartGeo.center();
  const starGeo = new THREE.ExtrudeGeometry(starShape, { depth: .03, bevelEnabled: true, bevelSize: .01, bevelThickness: .01, bevelSegments: 2 });
  const hearts: THREE.Mesh[] = [], stars: THREE.Mesh[] = [];
  const burstHearts = () => {
    if (opts.reduced) return;
    for (let i = 0; i < 7; i++) {
      const h = new THREE.Mesh(heartGeo, new THREE.MeshPhysicalMaterial({ color: [0xff6f9c, 0xff8fb1, 0xffb3c9][i % 3], roughness: .3, clearcoat: .8, transparent: true }));
      h.scale.setScalar(.22 + Math.random() * .12); h.rotation.z = Math.PI;
      h.position.set((i % 2 ? 1 : -1) * (.95 + Math.random() * .5), 1.5 + Math.random() * .6, .3);
      h.userData = { v: .6 + Math.random() * .5, life: 0, sway: Math.random() * 6 }; scene.add(h); hearts.push(h);
    }
  };
  const dizzyStars = () => {
    if (opts.reduced) return;
    for (let i = 0; i < 5; i++) { const st = new THREE.Mesh(starGeo, new THREE.MeshPhysicalMaterial({ color: 0xffd34d, emissive: 0xffb020, emissiveIntensity: .4, roughness: .3, transparent: true })); st.userData = { a: i / 5 * Math.PI * 2, life: 0 }; scene.add(st); stars.push(st); }
  };

  let state: AvatarState = 'idle', level = 0, stateT = 0, shyT = 0, pokeT = 0, poutT = 0, pokeSide = 1, happyUntil = 0;
  let pose = 'rest', poseT = 0, lastTalk = '';
  let pokes = 0, lastPoke = 0;
  const mouse = new THREE.Vector2();
  const onMove = (e: PointerEvent) => {
    const r = canvas.getBoundingClientRect();
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    mouse.set(Math.max(-1, Math.min(1, (e.clientX - cx) / (window.innerWidth / 2))), Math.max(-1, Math.min(1, -(e.clientY - cy) / (window.innerHeight / 2))));
  };
  if (!opts.reduced) window.addEventListener('pointermove', onMove);

  const shown = (): AvatarState => (performance.now() < happyUntil && state !== 'speaking' ? 'happy' : state);
  const poke = (onHead: boolean) => {
    const now = performance.now(); if (now - lastPoke > 4000) pokes = 0; lastPoke = now;
    boing();
    if (!onHead) { happyUntil = now + 1400; stateT = 0; opts.onPoke?.(false, pokes++); return; }
    pokes++; pokeT = .7; pokeSide = Math.random() < .5 ? -1 : 1; shyT = 0;
    if (pokes >= 3) dizzyStars();
    const count = pokes;
    if (pokes >= 4) { poutT = 4.5; pokes = 0; }
    opts.onPoke?.(true, count);
  };
  const off = avatarBus.on(e => {
    if (e.type === 'hearts') burstHearts();
    else if (e.type === 'shy') { poutT = 0; shyT = 2.6; burstHearts(); happyUntil = performance.now() + 2600; stateT = 0; }
    else if (e.type === 'unpout') poutT = 0;
    else if (e.type === 'happy') { happyUntil = performance.now() + e.ms; stateT = 0; }
  });

  // A tap (not a drag) on her head or body
  const ray = new THREE.Raycaster(), tap = { x: 0, y: 0, t: 0 };
  const onDown = (e: PointerEvent) => { tap.x = e.clientX; tap.y = e.clientY; tap.t = performance.now(); };
  const onUp = (e: PointerEvent) => {
    if (performance.now() - tap.t > 350 || Math.hypot(e.clientX - tap.x, e.clientY - tap.y) > 6) return;
    const r = canvas.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2((e.clientX - r.left) / r.width * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), cam);
    const hit = ray.intersectObject(g, true)[0]; if (!hit) return;
    let o: THREE.Object3D | null = hit.object, onHead = false;
    while (o) { if (o === head) { onHead = true; break; } o = o.parent; }
    poke(onHead);
  };
  if (opts.pokeable) { canvas.addEventListener('pointerdown', onDown); canvas.addEventListener('pointerup', onUp); }

  const pickPose = (dt: number, st: AvatarState) => {
    if (poutT > 0) return 'cross';
    if (pokeT > .2) return 'startle';
    if (shyT > 0) return 'cheeks';
    if (st === 'happy') return 'wave';
    if (st === 'thinking') return 'chin';
    if (st === 'speaking') {
      if (opts.reduced) return 'explainR';
      poseT -= dt;
      if (poseT <= 0) { let p; do { p = TALK[Math.floor(Math.random() * TALK.length)]; } while (p === lastTalk); lastTalk = p; poseT = .7 + Math.random() * .8; pose = p; }
      return pose;
    }
    return 'rest';
  };
  const animateArms = (dt: number, t: number, st: AvatarState) => {
    const P = POSES[pickPose(dt, st)], k = 1 - Math.pow(.0008, dt);
    arms.forEach((a, i) => {
      const s = a.userData.side || (i ? 1 : -1), [tx, tz] = P[i];
      let bx = tx, bz = tz;
      if (st === 'speaking' && !opts.reduced) bx += -level * .22 * Math.sin(t * 7 + i * 1.7);   // small beats with the voice
      if (P === POSES.wave && i === 1 && !opts.reduced) bz += Math.sin(stateT * 12) * .35;
      if (P === POSES.rest && !opts.reduced) bz += Math.sin(t * 1.6 + i) * .04;             // breathing sway
      a.rotation.x += (bx - a.rotation.x) * k; a.rotation.z += (s * bz - a.rotation.z) * k;
    });
  };

  const resize = () => {
    const w = canvas.clientWidth || 1, h = canvas.clientHeight || 1;
    renderer.setSize(w, h, false); cam.aspect = w / h; cam.updateProjectionMatrix();
  };
  resize();

  const clock = new THREE.Clock();
  let blinkAt = 2, lookT = 0, raf = 0, visible = true, disposed = false;
  const look = new THREE.Vector2();
  let lastDraw = 0;
  const loop = (now: number = performance.now()) => {
    raf = 0;
    if (disposed || !visible || document.hidden) return;
    if (soft && now - lastDraw < 1000 / 15) { raf = requestAnimationFrame(loop); return; }
    lastDraw = now;
    const dt = Math.min(clock.getDelta(), .05), t = opts.reduced ? 0 : clock.elapsedTime; stateT += dt;
    const st = shown();
    // float + breathe
    g.position.y = opts.reduced ? 0 : Math.sin(t * 1.6) * .06 + (st === 'happy' ? Math.abs(Math.sin(stateT * 7)) * .35 * Math.max(0, 1 - stateT / 1.4) : 0);
    body.scale.y = 1 + Math.sin(t * 2.2) * .015;
    C.tails.forEach((tl, i) => { tl.rotation.z = Math.sin(t * 1.6 + i) * .06 - head.rotation.y * .25 + (st === 'happy' && !opts.reduced ? Math.sin(stateT * 12) * .15 : 0); });
    if (rig.smile) rig.smile.visible = level < .12 && st !== 'happy';
    // speech level
    const tgt = st === 'speaking' ? (avatarBus.speaking ? avatarBus.level() : (.5 + .5 * Math.sin(clock.elapsedTime * 14)) * (.6 + .4 * Math.sin(clock.elapsedTime * 5.3))) : 0;
    level += (tgt - level) * .35;
    // head look: follow the pointer, or look up when thinking, tilt when listening
    let lx = mouse.x * .45, ly = mouse.y * .3;
    if (st === 'thinking') { lx = .25; ly = .35; }
    if (st === 'idle' && !opts.reduced) { lookT -= dt; if (lookT < 0) { lookT = 2 + Math.random() * 3; look.set((Math.random() - .5) * .3, (Math.random() - .5) * .15); } lx = lx * .7 + look.x; ly = ly * .7 + look.y; }
    head.rotation.y += (lx - head.rotation.y) * .08; head.rotation.x += (-ly - head.rotation.x) * .08;
    const tilt = st === 'listening' ? .22 : st === 'speaking' ? Math.sin(t * 3) * .05 : 0; head.rotation.z += (tilt - head.rotation.z) * .08;
    if (st === 'speaking') head.position.y += (1.62 + level * .04 - head.position.y) * .3;
    // eyes follow inside the head
    rig.eyes.forEach(e => { e.position.x = THREE.MathUtils.lerp(e.position.x, mouse.x * .03, .2); e.position.y = THREE.MathUtils.lerp(e.position.y, mouse.y * .03 + (st === 'thinking' ? .04 : 0), .2); });
    // blink
    blinkAt -= dt; let lid = 0; if (blinkAt < 0) { lid = 1; if (blinkAt < -.13) blinkAt = 2.5 + Math.random() * 3; }
    if (st === 'happy' && lid !== 1) lid = .55;
    rig.eg.forEach(e => { const ty = lid === 1 ? .08 : st === 'happy' ? .38 : 1; e.scale.y += (ty - e.scale.y) * (lid === 1 ? .7 : .25); e.position.y += ((st === 'happy' ? .03 : 0) - e.position.y) * .2; });
    // mouth
    const open = st === 'happy' ? .55 : level; rig.mouth.scale.set(1 + open * .2, .22 + open * .85, .4);
    animateArms(dt, t, st);
    // shy: blush, head tilted down and away
    if (shyT > 0) shyT -= dt; const shy = Math.max(0, Math.min(1, shyT));
    rig.cheeks.forEach(c => { (c.material as THREE.MeshPhysicalMaterial).opacity = .6 + shy * .35; const k = 1 + shy * .35; c.scale.set(1.35 * k, .75 * k, .3); });
    if (shy > 0) { head.rotation.z += (.28 - head.rotation.z) * .1 * shy; head.rotation.x += (.18 - head.rotation.x) * .1 * shy; head.rotation.y += (-.25 - head.rotation.y) * .06 * shy; }
    // poke: head knocked back, eyes squeezed shut, mouth "o"; pout turns her head away
    if (pokeT > 0) pokeT -= dt; const pk = Math.max(0, pokeT / .7);
    if (pk > 0) { head.rotation.x += (-.45 * pk - head.rotation.x) * .35; head.rotation.z += (pokeSide * .3 * pk - head.rotation.z) * .35; head.position.z = -.12 * pk; rig.eg.forEach(e => { e.scale.y = Math.min(e.scale.y, .12); }); rig.mouth.scale.set(.8, .9, .4); } else head.position.z *= .8;
    if (poutT > 0) { poutT -= dt; head.rotation.y += (.55 - head.rotation.y) * .08; head.rotation.x += (.1 - head.rotation.x) * .08; if (rig.smile) rig.smile.visible = false; rig.mouth.scale.set(.7, .18, .4); }
    const et = clock.elapsedTime;
    for (let i = stars.length - 1; i >= 0; i--) { const s = stars[i], u = s.userData; u.life += dt; const a = u.a + u.life * 5; s.position.set(Math.cos(a) * .75, 2.55 + Math.sin(u.life * 6) * .05, Math.sin(a) * .45); s.rotation.z += dt * 6; (s.material as THREE.Material).opacity = Math.max(0, 1 - u.life / 1.8); if (u.life > 1.8) { scene.remove(s); (s.material as THREE.Material).dispose(); stars.splice(i, 1); } }
    for (let i = hearts.length - 1; i >= 0; i--) { const h = hearts[i], u = h.userData; u.life += dt; h.position.y += u.v * dt; h.position.x += Math.sin(et * 3 + u.sway) * .004; h.rotation.y += dt * 1.5; (h.material as THREE.Material).opacity = Math.max(0, 1 - u.life / 2.2); if (u.life > 2.2) { scene.remove(h); (h.material as THREE.Material).dispose(); hearts.splice(i, 1); } }
    rings.forEach((r, i) => { const p = ((et * .7 + i * .5) % 1); r.visible = st === 'listening'; r.scale.setScalar(.9 + p * .8); (r.material as THREE.MeshBasicMaterial).opacity = (1 - p) * .6; r.lookAt(cam.position); });
    dots.forEach((d, i) => { d.visible = st === 'thinking'; const a = et * 2.4 + i * 2.09; d.position.set(Math.cos(a) * 1.15, 2.65 + Math.sin(et * 4 + i) * .06, Math.sin(a) * .5); });
    renderer.render(scene, cam);
    if (still && --stillFrames <= 0) return;
    raf = requestAnimationFrame(loop);
  };
  const kick = () => { if (!raf && !disposed && visible && !document.hidden) { clock.getDelta(); raf = requestAnimationFrame(loop); } };
  const io = typeof IntersectionObserver !== 'undefined' ? new IntersectionObserver(es => { visible = es.some(e => e.isIntersecting); kick(); }) : null;
  io?.observe(canvas);
  const onVis = () => kick();
  document.addEventListener('visibilitychange', onVis);
  kick();

  return {
    setState: s => { if (s !== state) { state = s; stateT = 0; stillFrames = 12; kick(); } },
    resize: () => { resize(); if (still) { stillFrames = Math.max(stillFrames, 1); kick(); } },
    dispose: () => {
      disposed = true;
      if (raf) cancelAnimationFrame(raf);
      off(); io?.disconnect();
      document.removeEventListener('visibilitychange', onVis);
      window.removeEventListener('pointermove', onMove);
      canvas.removeEventListener('pointerdown', onDown); canvas.removeEventListener('pointerup', onUp);
      scene.traverse(o => { const m = o as THREE.Mesh; if (m.isMesh) { m.geometry?.dispose(); const mat = m.material; (Array.isArray(mat) ? mat : [mat]).forEach(x => x?.dispose()); } });
      heartGeo.dispose(); starGeo.dispose(); envTex.dispose(); pmrem.dispose();
      renderer.dispose(); renderer.forceContextLoss();
    },
  };
}
