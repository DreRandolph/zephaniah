import React, { useEffect, useRef } from 'react';
import { Mic, Radio } from 'lucide-react';
import type { AssistantState } from '../types';

interface OrbVisualizerProps {
  state: AssistantState;
  audioLevel: number;
  micActive: boolean;
  wakewordName: string;
  onOrbClick: () => void;
}

const STATE_PALETTE: Record<AssistantState, { stroke: string; label: string; sublabel: string }> = {
  idle: {
    stroke: '#8a95a5',
    label: 'Idle',
    sublabel: 'Waiting for wake word',
  },
  standby: {
    stroke: '#10b981',
    label: 'Standby',
    sublabel: 'Awaiting "Zephaniah"',
  },
  listening: {
    stroke: '#2563eb',
    label: 'Listening',
    sublabel: 'Wake word detected',
  },
  reasoning: {
    stroke: '#5b5cf6',
    label: 'Reasoning',
    sublabel: 'Formulating response',
  },
  speaking: {
    stroke: '#6366f1',
    label: 'Responding',
    sublabel: 'Speaking response',
  },
  awaiting_approval: {
    stroke: '#d96b52',
    label: 'Tier 3 Gate',
    sublabel: 'Explicit voice or HUD confirmation required',
  },
};

const RESPONDING_BLUE: readonly [number, number, number] = [37, 99, 235]; // #2563EB
const RESPONDING_PURPLE: readonly [number, number, number] = [147, 51, 234]; // #9333EA

function blendRgb(
  a: readonly [number, number, number],
  b: readonly [number, number, number],
  mix: number,
  alpha = 1
): string {
  const m = Math.max(0, Math.min(1, mix));
  const r = Math.round(a[0] + (b[0] - a[0]) * m);
  const g = Math.round(a[1] + (b[1] - a[1]) * m);
  const bl = Math.round(a[2] + (b[2] - a[2]) * m);
  return alpha >= 1 ? `rgb(${r}, ${g}, ${bl})` : `rgba(${r}, ${g}, ${bl}, ${alpha.toFixed(3)})`;
}

export const OrbVisualizer: React.FC<OrbVisualizerProps> = ({
  state,
  audioLevel,
  micActive,
  wakewordName,
  onOrbClick,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const smoothLevelRef = useRef(0);
  const phaseRef = useRef(0);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    let rafId = 0;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const size = 200;
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    ctx.scale(dpr, dpr);

    const palette = STATE_PALETTE[state];
    const isResponding = state === 'reasoning' || state === 'speaking';

    const render = () => {
      phaseRef.current += state === 'reasoning' ? 0.045 : state === 'speaking' ? 0.065 : 0.018;
      const t = phaseRef.current;

      // Smooth cosine blue <-> purple color fluctuation while Zephaniah is responding
      const colorMix = 0.5 - 0.5 * Math.cos(t * 0.55);
      const ghostMix = 0.5 - 0.5 * Math.cos(t * 0.55 + Math.PI * 0.42);
      const primaryStroke = isResponding
        ? blendRgb(RESPONDING_BLUE, RESPONDING_PURPLE, colorMix)
        : palette.stroke;
      const secondaryStroke = isResponding
        ? blendRgb(RESPONDING_BLUE, RESPONDING_PURPLE, ghostMix, 0.42)
        : `${palette.stroke}55`;

      // Synthetic acoustic envelope when speaking/listening without hardware mic
      const targetLevel =
        audioLevel > 0.02
          ? audioLevel
          : state === 'speaking'
            ? 0.38 + 0.24 * Math.sin(t * 2.7) * Math.cos(t * 1.3)
            : state === 'listening'
              ? 0.2 + 0.1 * Math.sin(t * 1.9)
              : state === 'awaiting_approval'
                ? 0.26 + 0.12 * Math.sin(t * 2.2)
                : 0.05 + 0.025 * Math.sin(t);

      smoothLevelRef.current += (targetLevel - smoothLevelRef.current) * 0.14;
      const amp = smoothLevelRef.current;

      ctx.clearRect(0, 0, size, size);
      const cx = size / 2;
      const cy = size / 2;

      // Soft blue <-> purple core aura while responding
      if (isResponding) {
        const aura = ctx.createRadialGradient(cx, cy, 8, cx, cy, 74);
        aura.addColorStop(0, blendRgb(RESPONDING_BLUE, RESPONDING_PURPLE, colorMix, 0.22));
        aura.addColorStop(0.55, blendRgb(RESPONDING_BLUE, RESPONDING_PURPLE, ghostMix, 0.08));
        aura.addColorStop(1, 'rgba(0, 0, 0, 0)');
        ctx.fillStyle = aura;
        ctx.beginPath();
        ctx.arc(cx, cy, 74, 0, Math.PI * 2);
        ctx.fill();
      }

      // Outer graduated chronometer tick ring (60 subtle precision indices)
      const tickRadius = 86;
      for (let i = 0; i < 60; i++) {
        const angle = (i / 60) * Math.PI * 2 - Math.PI / 2;
        const isMajor = i % 5 === 0;
        const inner = tickRadius - (isMajor ? 7 : 3.5);
        const outer = tickRadius;
        const x1 = cx + Math.cos(angle) * inner;
        const y1 = cy + Math.sin(angle) * inner;
        const x2 = cx + Math.cos(angle) * outer;
        const y2 = cy + Math.sin(angle) * outer;

        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.strokeStyle = isMajor ? 'rgba(236, 239, 243, 0.26)' : 'rgba(236, 239, 243, 0.09)';
        ctx.lineWidth = isMajor ? 1.2 : 0.8;
        ctx.stroke();
      }

      // Subtle inner instrument bezel
      ctx.beginPath();
      ctx.arc(cx, cy, 70, 0, Math.PI * 2);
      ctx.strokeStyle = 'rgba(226, 232, 240, 0.09)';
      ctx.lineWidth = 1;
      ctx.stroke();

      // Dynamic harmonic ring reacting to audio amplitude
      const baseR = 54;
      const points = 96;
      ctx.beginPath();
      for (let i = 0; i <= points; i++) {
        const theta = (i / points) * Math.PI * 2;
        const harmonic =
          Math.sin(theta * 3 + t * 1.8) * (amp * 9.5) +
          Math.cos(theta * 5 - t * 2.4) * (amp * 5.0) +
          Math.sin(theta * 2 + t) * 1.4;
        const r = baseR + harmonic;
        const x = cx + Math.cos(theta) * r;
        const y = cy + Math.sin(theta) * r;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.strokeStyle = primaryStroke;
      ctx.lineWidth = 1.9;
      ctx.stroke();

      // Secondary counter-phase ghost ring
      ctx.beginPath();
      for (let i = 0; i <= points; i++) {
        const theta = (i / points) * Math.PI * 2;
        const harmonic =
          Math.cos(theta * 4 - t * 1.5) * (amp * 7.0) + Math.sin(theta * 2 + t * 2.1) * (amp * 3.5);
        const r = baseR - 6 + harmonic;
        const x = cx + Math.cos(theta) * r;
        const y = cy + Math.sin(theta) * r;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.strokeStyle = secondaryStroke;
      ctx.lineWidth = 1.1;
      ctx.stroke();

      // Central live acoustic waveform oscilloscope
      const waveWidth = 76;
      const startX = cx - waveWidth / 2;
      ctx.beginPath();
      for (let x = 0; x <= waveWidth; x += 2) {
        const norm = x / waveWidth;
        const envelope = Math.sin(norm * Math.PI);
        const yOffset =
          envelope *
          amp *
          26 *
          (Math.sin(norm * Math.PI * 4 + t * 3.4) * 0.65 +
            Math.cos(norm * Math.PI * 8 - t * 4.8) * 0.35);
        const px = startX + x;
        const py = cy + yOffset;
        if (x === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.strokeStyle = primaryStroke;
      ctx.lineWidth = 1.7;
      ctx.stroke();

      // Sweep telemetry arc during reasoning
      if (state === 'reasoning' || state === 'awaiting_approval') {
        ctx.beginPath();
        ctx.arc(cx, cy, 76, t * 1.5, t * 1.5 + Math.PI * 0.55);
        ctx.strokeStyle = primaryStroke;
        ctx.lineWidth = 2;
        ctx.lineCap = 'round';
        ctx.stroke();
      }

      rafId = requestAnimationFrame(render);
    };

    rafId = requestAnimationFrame(render);
    return () => cancelAnimationFrame(rafId);
  }, [state, audioLevel]);

  const palette = STATE_PALETTE[state];
  const isResponding = state === 'reasoning' || state === 'speaking';

  return (
    <div className="flex flex-col items-center justify-center py-3 select-none">
      <button
        id="zephaniah-orb-trigger"
        type="button"
        onClick={onOrbClick}
        title={
          state === 'speaking'
            ? 'Click to trigger barge-in interruption'
            : `Click to wake "${wakewordName}"`
        }
        className="group relative flex items-center justify-center rounded-full transition-transform duration-200 hover:scale-[1.02] active:scale-[0.98] focus:outline-none focus-visible:ring-1 focus-visible:ring-[#d8a657]"
      >
        <canvas ref={canvasRef} className="h-[200px] w-[200px]" />
        <span className="pointer-events-none absolute bottom-3 flex items-center gap-1 rounded bg-[#0d1014]/90 px-2 py-0.5 text-[10px] font-medium tracking-wider uppercase text-[#949da9] border border-white/[0.08] opacity-0 transition-opacity duration-200 group-hover:opacity-100">
          {micActive ? <Mic className="h-2.5 w-2.5 text-[#d8a657]" /> : <Radio className="h-2.5 w-2.5" />}
          {state === 'speaking' ? 'Barge-in' : 'Wake'}
        </span>
      </button>

      <div className="mt-2 text-center">
        <div className="flex items-center justify-center gap-2">
          <span
            className={`inline-block h-1.5 w-1.5 rounded-full ${isResponding ? 'animate-responding-dot' : ''}`}
            style={isResponding ? undefined : { backgroundColor: palette.stroke }}
          />
          <span className="font-mono-tech text-[11px] font-medium uppercase tracking-[0.16em] text-[#eceff3]">
            {palette.label}
          </span>
        </div>
        <p className="mt-1 text-xs text-[#949da9]">{palette.sublabel}</p>
      </div>
    </div>
  );
};
