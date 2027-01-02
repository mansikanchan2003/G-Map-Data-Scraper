/**
 * DISHA's 3D avatar as a React component (2 Jan 2027). three.js and the character (./scene) load on demand
 * the first time an avatar is shown, so the main bundle does not grow; until then, and where WebGL is missing,
 * the gradient orb stands in. `state` mirrors the chat: listening, thinking, speaking, happy.
 */
import { useEffect, useRef, useState } from 'react';
import type { AvatarHandle } from './scene';
import type { AvatarState } from './speech';

const reducedMotion = () => typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function webgl(): boolean {
  try {
    const c = document.createElement('canvas');
    return !!(c.getContext('webgl2') || c.getContext('webgl'));
  } catch {
    return false;
  }
}

export function DishaAvatar3D({ state, framing = 'bust', pokeable = false, onPoke, className = '', label = 'DISHA' }: {
  state: AvatarState;
  framing?: 'bust' | 'full';
  pokeable?: boolean;
  onPoke?: (onHead: boolean, count: number) => void;
  className?: string;
  label?: string;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const handle = useRef<AvatarHandle | null>(null);
  const pokeRef = useRef(onPoke);
  pokeRef.current = onPoke;
  const stateRef = useRef(state);
  stateRef.current = state;
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    const canvas = canvasRef.current;
    if (!canvas || !webgl()) { setFailed(true); return; }
    import('./scene').then(({ createAvatar }) => {
      if (!live) return;
      try {
        handle.current = createAvatar(canvas, {
          framing, reduced: reducedMotion(), pokeable,
          onPoke: (h, n) => pokeRef.current?.(h, n),
        });
        handle.current.setState(stateRef.current);
        setReady(true);
      } catch {
        setFailed(true);
      }
    }).catch(() => { if (live) setFailed(true); });
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => handle.current?.resize()) : null;
    ro?.observe(canvas);
    return () => { live = false; ro?.disconnect(); handle.current?.dispose(); handle.current = null; };
  }, [framing, pokeable]);

  useEffect(() => { handle.current?.setState(state); }, [state]);

  return (
    <span className={`disha-avatar3d relative block ${className}`} role="img" aria-label={`${label}: ${state}`}>
      {(!ready || failed) && (
        <span className="absolute inset-0 m-auto h-[70%] w-[70%] rounded-full disha-orb flex items-center justify-center text-white" aria-hidden="true">
          <span className="material-symbols-outlined text-[1.2em]">auto_awesome</span>
        </span>
      )}
      {!failed && <canvas ref={canvasRef} className={`absolute inset-0 h-full w-full transition-opacity duration-300 ${ready ? 'opacity-100' : 'opacity-0'}`} />}
    </span>
  );
}
