import { useEffect, useRef } from 'react';
import type { CallState } from '@voice/voice-protocol';

const tau = Math.PI * 2;
const tilt = -0.31;
const sinTilt = Math.sin(tilt);
const cosTilt = Math.cos(tilt);

// Sample latitude rings densely around the equator and sparsely at the poles.
const points = Array.from({ length: 41 }, (_, row) => {
  const latitude = (row / 40 - 0.5) * Math.PI;
  const ring = Math.cos(latitude);
  const count = Math.max(1, Math.round(112 * ring));
  return Array.from({ length: count }, (_, column) => {
    const angle = ((column + (row % 2) * 0.5) / count) * tau;
    return { x: ring * Math.cos(angle), y: Math.sin(latitude), z: ring * Math.sin(angle), angle };
  });
}).flat();

export function VoiceField({ state, level }: { state: CallState; level: number }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const signal = useRef({ state, level });

  useEffect(() => {
    signal.current = { state, level };
  }, [state, level]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext('2d');
    if (!canvas || !context) return;

    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let frame = 0;
    let previous = 0;
    let width = 0;
    let height = 0;
    let density = 1;
    let amplitude = 0.07;

    const draw = (time: number) => {
      const { state: phase, level: volume } = signal.current;
      const energy = phase === 'speaking' ? 0.17 : phase === 'processing' ? 0.11 : 0.065;
      const input = phase === 'listening' ? Math.min(volume * 1.1, 0.16) : 0;
      amplitude += (energy + input - amplitude) * 0.15;
      const moment = reducedMotion.matches ? 0 : time / 1000;
      const pulse = moment * 0.82;
      const radius = Math.min(height * 0.372, width * 0.325);

      context.clearRect(0, 0, width, height);
      context.fillStyle = '#ead3a3';
      for (const point of points) {
        const depth = point.z * cosTilt - point.y * sinTilt;
        if (depth < -0.07) continue;

        const vertical = point.y * cosTilt + point.z * sinTilt;
        const wave = Math.sin(point.y * 10 + point.angle * 2 - pulse) * Math.cos(point.y * 4 - pulse * 0.5);
        const band = Math.pow(0.5 + 0.5 * Math.sin(point.y * 19 + point.angle * 2 - pulse), 2);
        const perspective = 1 + depth * 0.09;
        const displacement = (1 + amplitude * wave) * perspective;
        const x = width / 2 + point.x * radius * displacement * 1.17;
        const y = height / 2 + vertical * radius * displacement;
        const size = (0.65 + band * 1.04 + depth * 0.33) * Math.max(0.79, radius / 126);

        context.globalAlpha = (0.24 + depth * 0.35 + band * 0.40) * Math.min(1, (depth + 0.07) * 6);
        context.fillRect(x - size / 2, y - size / 2, size, size);
      }
    };

    const resize = () => {
      ({ width, height } = canvas.getBoundingClientRect());
      density = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * density);
      canvas.height = Math.round(height * density);
      context.setTransform(density, 0, 0, density, 0, 0);
      draw(performance.now());
    };

    const tick = (time: number) => {
      if (time - previous >= 32) {
        draw(time);
        previous = time;
      }
      frame = requestAnimationFrame(tick);
    };

    const updateMotion = () => {
      cancelAnimationFrame(frame);
      if (reducedMotion.matches) draw(0);
      else frame = requestAnimationFrame(tick);
    };

    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();
    updateMotion();
    reducedMotion.addEventListener('change', updateMotion);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      reducedMotion.removeEventListener('change', updateMotion);
    };
  }, []);

  return (
    <div className="voice-field" aria-hidden="true">
      <div className="field-orbit" />
      <span className="field-marker field-marker-start" />
      <span className="field-marker field-marker-end" />
      <canvas ref={canvasRef} />
    </div>
  );
}
