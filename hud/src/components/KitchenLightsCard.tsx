import React from 'react';
import { Lightbulb, RotateCcw, SlidersHorizontal } from 'lucide-react';
import type { LightingPhase, SmartLightsStatus } from '../lib/smartLightsClient';

interface KitchenLightsCardProps {
  status: SmartLightsStatus;
  onPreviewPhase: (phase: LightingPhase) => void;
  onRestore: () => void;
  onOpenSettings: () => void;
}

const PROVIDER_SHORT_LABELS: Record<string, string> = {
  simulator: 'SIM',
  aidot: 'AIDOT',
  google_home_mcp: 'GOOGLE HOME',
  home_assistant: 'HOME ASST',
  philips_hue: 'HUE',
  govee: 'GOVEE',
  lifx: 'LIFX',
  wiz: 'WIZ LAN',
  webhook: 'WEBHOOK',
};

const PHASE_LABELS: Record<LightingPhase, string> = {
  idle: 'Idle · Original',
  wake_word: 'Wake · Blue',
  responding: 'Responding · Teal',
  standby: 'Standby · Emerald',
};

export const KitchenLightsCard: React.FC<KitchenLightsCardProps> = ({
  status,
  onPreviewPhase,
  onRestore,
  onOpenSettings,
}) => {
  const { current, active_phase, override_active, original_snapshot, idle_restore_in_seconds } = status;
  const displayHex = current.on ? current.hex : '#1f2530';
  const glowAlpha = current.on ? Math.max(0.22, Math.min(0.85, current.brightness_pct / 100)) : 0;

  const originalDesc = original_snapshot
    ? original_snapshot.on
      ? `${original_snapshot.color_temp_k ? `${original_snapshot.color_temp_k}K` : original_snapshot.hex} · ${original_snapshot.brightness_pct}%`
      : 'OFF'
    : null;

  return (
    <div
      id="kitchen-lights-card"
      className="rounded-lg border border-white/[0.08] bg-[#11151d]/95 p-2.5 space-y-2"
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-1.5">
        <div className="flex items-center gap-1.5 min-w-0">
          <Lightbulb
            className="h-3.5 w-3.5 shrink-0 transition-colors duration-300"
            style={{ color: current.on ? current.hex : '#64748b' }}
          />
          <span className="text-[11px] font-medium text-[#eceff3] truncate">
            {status.room_name} Lights
          </span>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <span className="rounded bg-white/[0.05] px-1.5 py-0.5 font-mono-tech text-[9px] tracking-wider text-[#949da9]">
            {PROVIDER_SHORT_LABELS[status.provider] || status.provider.toUpperCase()}
          </span>
          <button
            id="kitchen-lights-settings-btn"
            type="button"
            onClick={onOpenSettings}
            title="Configure Google Home / Smart Bulb Integration"
            className="flex h-5 w-5 items-center justify-center rounded bg-white/[0.04] text-[#8e96a4] hover:bg-white/[0.1] hover:text-[#eceff3] transition-colors"
          >
            <SlidersHorizontal className="h-2.5 w-2.5" />
          </button>
        </div>
      </div>

      {/* Illuminated Bulb Preview + Live State Readout */}
      <div className="flex items-center gap-2.5 rounded-md bg-[#0b0e13] border border-white/[0.06] px-2.5 py-2">
        <div className="relative flex h-8 w-8 shrink-0 items-center justify-center">
          <span
            className="absolute inset-0 rounded-full transition-all duration-500"
            style={{
              backgroundColor: displayHex,
              opacity: current.on ? glowAlpha * 0.45 : 0.12,
              boxShadow: current.on
                ? `0 0 ${10 + Math.round(current.brightness_pct * 0.18)}px ${displayHex}`
                : 'none',
            }}
          />
          <span
            className="relative h-4 w-4 rounded-full border border-white/30 transition-all duration-500"
            style={{
              backgroundColor: displayHex,
              opacity: current.on ? Math.max(0.4, current.brightness_pct / 100) : 0.35,
            }}
          />
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-1">
            <span className="font-mono-tech text-[10px] font-medium text-[#eceff3] truncate">
              {status.enabled ? PHASE_LABELS[active_phase] : 'Sync Paused'}
            </span>
            <span className="font-mono-tech text-[10px] text-[#949da9] shrink-0">
              {current.on ? `${current.brightness_pct}%` : 'OFF'}
            </span>
          </div>

          <div className="mt-0.5 flex items-center justify-between gap-1 font-mono-tech text-[9px] text-[#7c8594]">
            {active_phase === 'standby' && idle_restore_in_seconds !== null ? (
              <span className="text-[#10b981]">
                Restoring in {idle_restore_in_seconds}s
              </span>
            ) : override_active && originalDesc ? (
              <span className="truncate" title={`Original saved: ${originalDesc}`}>
                Saved: {originalDesc}
              </span>
            ) : (
              <span className="truncate">
                {current.on ? current.hex : 'Original · OFF'}
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Quick Test / Preview Controls */}
      <div className="grid grid-cols-4 gap-1">
        <button
          id="lights-test-wake"
          type="button"
          onClick={() => onPreviewPhase('wake_word')}
          title={`Wake Word: ${status.scenes.wake_word.hex} @ ${status.scenes.wake_word.brightness_pct}%`}
          className={`flex items-center justify-center gap-1 rounded border py-1 font-mono-tech text-[9px] transition-colors ${
            active_phase === 'wake_word'
              ? 'bg-[#2563eb]/20 border-[#2563eb]/60 text-[#93c5fd]'
              : 'bg-[#141820] border-white/[0.06] text-[#949da9] hover:text-[#eceff3]'
          }`}
        >
          <span
            className="h-1.5 w-1.5 rounded-full"
            style={{ backgroundColor: status.scenes.wake_word.hex }}
          />
          Wake
        </button>

        <button
          id="lights-test-responding"
          type="button"
          onClick={() => onPreviewPhase('responding')}
          title={`Responding: ${status.scenes.responding.hex} @ ${status.scenes.responding.brightness_pct}%`}
          className={`flex items-center justify-center gap-1 rounded border py-1 font-mono-tech text-[9px] transition-colors ${
            active_phase === 'responding'
              ? 'bg-[#14b8a6]/20 border-[#14b8a6]/60 text-[#5eead4]'
              : 'bg-[#141820] border-white/[0.06] text-[#949da9] hover:text-[#eceff3]'
          }`}
        >
          <span
            className="h-1.5 w-1.5 rounded-full"
            style={{ backgroundColor: status.scenes.responding.hex }}
          />
          Reply
        </button>

        <button
          id="lights-test-standby"
          type="button"
          onClick={() => onPreviewPhase('standby')}
          title={`Standby: ${status.scenes.standby.hex} @ ${status.scenes.standby.brightness_pct}%`}
          className={`flex items-center justify-center gap-1 rounded border py-1 font-mono-tech text-[9px] transition-colors ${
            active_phase === 'standby'
              ? 'bg-[#10b981]/20 border-[#10b981]/60 text-[#6ee7b7]'
              : 'bg-[#141820] border-white/[0.06] text-[#949da9] hover:text-[#eceff3]'
          }`}
        >
          <span
            className="h-1.5 w-1.5 rounded-full"
            style={{ backgroundColor: status.scenes.standby.hex }}
          />
          Stby
        </button>

        <button
          id="lights-test-restore"
          type="button"
          onClick={onRestore}
          title="Return to Idle and restore original light settings"
          className={`flex items-center justify-center gap-1 rounded border py-1 font-mono-tech text-[9px] transition-colors ${
            active_phase === 'idle'
              ? 'bg-white/[0.09] border-white/[0.2] text-[#eceff3]'
              : 'bg-[#141820] border-white/[0.06] text-[#949da9] hover:text-[#eceff3]'
          }`}
        >
          <RotateCcw className="h-2.5 w-2.5" />
          Idle
        </button>
      </div>

      {status.last_error && (
        <p className="rounded bg-[#d96b52]/12 border border-[#d96b52]/30 px-2 py-1 text-[10px] leading-snug text-[#f0b4a6]">
          {status.last_error}
        </p>
      )}
    </div>
  );
};
