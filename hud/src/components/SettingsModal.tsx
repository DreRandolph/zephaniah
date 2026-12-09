import React, { useEffect, useMemo, useState } from 'react';
import {
  CheckCircle2,
  Cpu,
  Eye,
  EyeOff,
  Globe,
  KeyRound,
  Loader2,
  Server,
  Sparkles,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import {
  type ConnectionConfig,
  type ConnectionTestResult,
  type EffectiveRuntimeMode,
  type RuntimePreference,
  testBackendConnection,
} from '../lib/connectionConfig';
import {
  AUTO_MODEL_VALUE,
  discoverBestGeminiModels,
  KNOWN_GEMINI_MODELS,
  type ModelDiscoveryResult,
} from '../lib/geminiModels';

interface SettingsModalProps {
  open: boolean;
  config: ConnectionConfig;
  effectiveMode: EffectiveRuntimeMode;
  connected: boolean;
  onClose: () => void;
  onSave: (next: ConnectionConfig) => void;
  onResetBrowserMemory: () => void;
}

export const SettingsModal: React.FC<SettingsModalProps> = (props) => {
  if (!props.open) return null;
  return <SettingsModalInner {...props} />;
};

const SettingsModalInner: React.FC<SettingsModalProps> = ({
  config,
  effectiveMode,
  connected,
  onClose,
  onSave,
  onResetBrowserMemory,
}) => {
  const [mode, setMode] = useState<RuntimePreference>(config.mode);
  const [backendUrl, setBackendUrl] = useState(config.backendUrl);
  const [geminiApiKey, setGeminiApiKey] = useState(config.geminiApiKey);
  const [liveModel, setLiveModel] = useState(config.liveModel);
  const [reasoningModel, setReasoningModel] = useState(config.reasoningModel);
  const [resolvedLiveModel, setResolvedLiveModel] = useState(config.resolvedLiveModel);
  const [resolvedReasoningModel, setResolvedReasoningModel] = useState(config.resolvedReasoningModel);
  const [discoveredModels, setDiscoveredModels] = useState<string[]>(config.discoveredModels);
  const [showKey, setShowKey] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [discovery, setDiscovery] = useState<ModelDiscoveryResult | null>(null);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ConnectionTestResult | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const modelOptions = useMemo(() => {
    const knownMap = new Map(KNOWN_GEMINI_MODELS.map((m) => [m.id, m]));
    const orderedIds = Array.from(
      new Set([
        ...discoveredModels,
        ...KNOWN_GEMINI_MODELS.map((m) => m.id),
        ...(liveModel && liveModel !== AUTO_MODEL_VALUE ? [liveModel] : []),
        ...(reasoningModel && reasoningModel !== AUTO_MODEL_VALUE ? [reasoningModel] : []),
      ])
    );

    return orderedIds.map((id) => {
      const known = knownMap.get(id);
      const isDiscovered = discoveredModels.includes(id);
      const label = known
        ? `${known.label} (${id}) — ${known.tierNote}`
        : `${id}${isDiscovered ? ' · Detected on your key' : ''}`;
      return { id, label };
    });
  }, [discoveredModels, liveModel, reasoningModel]);

  const handleDetectModels = async (): Promise<ModelDiscoveryResult | null> => {
    if (!geminiApiKey.trim()) return null;
    setDetecting(true);
    setDiscovery(null);
    try {
      const res = await discoverBestGeminiModels(geminiApiKey);
      setDiscovery(res);
      if (res.ok) {
        setResolvedLiveModel(res.bestLiveModel);
        setResolvedReasoningModel(res.bestReasoningModel);
        setDiscoveredModels(
          Array.from(new Set([...res.verifiedModels, ...res.listedModels]))
        );
      }
      return res;
    } finally {
      setDetecting(false);
    }
  };

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const result = await testBackendConnection(backendUrl);
      setTestResult(result);
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedKey = geminiApiKey.trim();
    const keyChanged = trimmedKey !== config.geminiApiKey.trim();
    let nextResolvedLive = keyChanged ? '' : resolvedLiveModel;
    let nextResolvedReasoning = keyChanged ? '' : resolvedReasoningModel;
    let nextDiscovered = keyChanged ? [] : discoveredModels;

    // Auto-probe best accessible Gemini model when saving a fresh key in Auto mode
    if (trimmedKey && (keyChanged || !nextResolvedLive) && !discovery?.ok) {
      setSaving(true);
      try {
        const probed = await discoverBestGeminiModels(trimmedKey);
        if (probed.ok) {
          nextResolvedLive = probed.bestLiveModel;
          nextResolvedReasoning = probed.bestReasoningModel;
          nextDiscovered = Array.from(
            new Set([...probed.verifiedModels, ...probed.listedModels])
          );
        }
      } finally {
        setSaving(false);
      }
    }

    onSave({
      mode,
      backendUrl,
      geminiApiKey: trimmedKey,
      liveModel,
      reasoningModel,
      resolvedLiveModel: nextResolvedLive,
      resolvedReasoningModel: nextResolvedReasoning,
      discoveredModels: nextDiscovered,
    });
    onClose();
  };

  const handleReset = () => {
    if (!confirmReset) {
      setConfirmReset(true);
      return;
    }
    onResetBrowserMemory();
    setConfirmReset(false);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        id="zephaniah-settings-modal"
        className="animate-entry w-full max-w-lg rounded-xl bg-[#11151c] border border-white/[0.12] shadow-2xl overflow-hidden"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold text-[#eceff3]">
              Connection &amp; Runtime Settings
            </h2>
            <p className="mt-0.5 font-mono-tech text-[10px] uppercase tracking-wider text-[#8e96a4]">
              Active:{' '}
              <span className={connected ? 'text-[#5fa6a2]' : 'text-[#d96b52]'}>
                {effectiveMode === 'browser'
                  ? config.geminiApiKey
                    ? `Browser OS · ${config.resolvedLiveModel || config.liveModel}`
                    : 'Browser OS · Standalone Local'
                  : connected
                    ? 'Backend Synced'
                    : 'Backend Reconnecting'}
              </span>
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close settings"
            className="flex h-7 w-7 items-center justify-center rounded-md bg-white/[0.04] text-[#949da9] hover:bg-white/[0.09] hover:text-[#eceff3] transition-colors"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={(e) => void handleSave(e)} className="max-h-[80vh] overflow-y-auto p-5 space-y-5">
          {/* Runtime Mode Selector */}
          <section>
            <label className="block font-mono-tech text-[10px] uppercase tracking-[0.14em] text-[#8e96a4] mb-2">
              Runtime Mode
            </label>
            <div className="grid grid-cols-3 gap-2">
              {(
                [
                  {
                    key: 'auto',
                    label: 'Auto',
                    sub: 'Smart detect',
                    icon: Cpu,
                  },
                  {
                    key: 'browser',
                    label: 'Browser OS',
                    sub: 'No server needed',
                    icon: Globe,
                  },
                  {
                    key: 'backend',
                    label: 'Backend',
                    sub: 'Render / Local',
                    icon: Server,
                  },
                ] as const
              ).map(({ key, label, sub, icon: Icon }) => {
                const active = mode === key;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setMode(key)}
                    className={`flex flex-col items-start rounded-lg border px-3 py-2.5 text-left transition-colors ${
                      active
                        ? 'bg-[#d8a657]/14 border-[#d8a657]/50 text-[#eceff3]'
                        : 'bg-[#0d1014] border-white/[0.08] text-[#949da9] hover:border-white/[0.16]'
                    }`}
                  >
                    <Icon
                      className={`h-3.5 w-3.5 mb-1.5 ${active ? 'text-[#d8a657]' : 'text-[#616977]'}`}
                    />
                    <span className="text-xs font-medium">{label}</span>
                    <span className="font-mono-tech text-[10px] text-[#616977]">{sub}</span>
                  </button>
                );
              })}
            </div>
          </section>

          {/* Browser Standalone Gemini API Key & Auto-Best Model Detection */}
          <section className="rounded-lg bg-[#0d1014] border border-white/[0.07] p-3.5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <KeyRound className="h-3.5 w-3.5 text-[#d8a657]" />
                <span className="text-xs font-medium text-[#eceff3]">
                  Gemini API Key &amp; Best Accessible Model
                </span>
              </div>
              <a
                href="https://aistudio.google.com/apikey"
                target="_blank"
                rel="noreferrer"
                className="font-mono-tech text-[10px] text-[#5fa6a2] hover:underline"
              >
                Get free key ↗
              </a>
            </div>

            <div className="flex gap-2">
              <div className="relative flex flex-1 items-center">
                <input
                  id="settings-gemini-key"
                  type={showKey ? 'text' : 'password'}
                  value={geminiApiKey}
                  onChange={(e) => {
                    setGeminiApiKey(e.target.value);
                    setDiscovery(null);
                  }}
                  placeholder="AIza… (stored locally in this browser only)"
                  autoComplete="off"
                  className="w-full rounded-md bg-[#141820] border border-white/[0.08] py-2 pl-3 pr-9 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977] focus:border-[#d8a657]/50 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => setShowKey((v) => !v)}
                  aria-label={showKey ? 'Hide API key' : 'Show API key'}
                  className="absolute right-2.5 text-[#8e96a4] hover:text-[#eceff3]"
                >
                  {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                </button>
              </div>
              <button
                id="settings-detect-models-btn"
                type="button"
                onClick={() => void handleDetectModels()}
                disabled={detecting || !geminiApiKey.trim()}
                title="Query the Gemini API with your key and automatically select the strongest model you have access to"
                className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-[#161c25] border border-[#d8a657]/35 px-3 py-2 font-mono-tech text-[11px] text-[#e5b86c] hover:bg-[#d8a657]/15 transition-colors disabled:opacity-40"
              >
                {detecting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Sparkles className="h-3.5 w-3.5" />
                )}
                Detect Best
              </button>
            </div>

            {discovery && (
              <div
                className={`flex items-start gap-2 rounded-md border px-2.5 py-2 text-xs ${
                  discovery.ok
                    ? 'bg-[#5fa6a2]/10 border-[#5fa6a2]/35 text-[#a7dbd8]'
                    : 'bg-[#d96b52]/10 border-[#d96b52]/35 text-[#f0b4a6]'
                }`}
              >
                {discovery.ok ? (
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#5fa6a2]" />
                ) : (
                  <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#d96b52]" />
                )}
                <div className="min-w-0">
                  {discovery.ok ? (
                    <span>{discovery.tierSummary}</span>
                  ) : (
                    <span>{discovery.error || discovery.tierSummary}</span>
                  )}
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label className="block font-mono-tech text-[10px] text-[#8e96a4] mb-1">
                  Primary Chat Model
                </label>
                <select
                  id="settings-live-model"
                  value={liveModel}
                  onChange={(e) => setLiveModel(e.target.value)}
                  className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#cfd5de] focus:border-[#d8a657]/50 focus:outline-none"
                >
                  <option value={AUTO_MODEL_VALUE}>
                    Auto — Best Accessible{resolvedLiveModel ? ` (${resolvedLiveModel})` : ''}
                  </option>
                  {modelOptions.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block font-mono-tech text-[10px] text-[#8e96a4] mb-1">
                  PRO Deep Reasoning Model
                </label>
                <select
                  id="settings-reasoning-model"
                  value={reasoningModel}
                  onChange={(e) => setReasoningModel(e.target.value)}
                  className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#cfd5de] focus:border-[#d8a657]/50 focus:outline-none"
                >
                  <option value={AUTO_MODEL_VALUE}>
                    Auto — Strongest{resolvedReasoningModel ? ` (${resolvedReasoningModel})` : ''}
                  </option>
                  {modelOptions.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <p className="text-[11px] leading-relaxed text-[#7c8594]">
              <strong className="text-[#cfd5de]">Auto</strong> automatically picks{' '}
              <code className="font-mono-tech text-[#949da9]">gemini-4-carbon</code> /{' '}
              <code className="font-mono-tech text-[#949da9]">gemini-4-neon</code> on Paid API keys and{' '}
              <code className="font-mono-tech text-[#949da9]">gemini-4-hydrogen</code> on Free API keys.
              Keys stay exclusively in this browser&apos;s <code className="font-mono-tech text-[#949da9]">localStorage</code>.
            </p>
          </section>

          {/* Render / Local Backend URL */}
          <section className="rounded-lg bg-[#0d1014] border border-white/[0.07] p-3.5 space-y-2.5">
            <div className="flex items-center gap-2">
              <Server className="h-3.5 w-3.5 text-[#5fa6a2]" />
              <span className="text-xs font-medium text-[#eceff3]">
                Remote / Local Backend URL (Optional)
              </span>
            </div>

            <div className="flex gap-2">
              <input
                id="settings-backend-url"
                type="text"
                value={backendUrl}
                onChange={(e) => setBackendUrl(e.target.value)}
                placeholder="https://zephaniah-ai-os.onrender.com"
                autoComplete="off"
                className="flex-1 rounded-md bg-[#141820] border border-white/[0.08] px-3 py-2 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977] focus:border-[#5fa6a2]/55 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => void handleTest()}
                disabled={testing}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-[#161c25] border border-white/[0.1] px-3 py-2 font-mono-tech text-[11px] text-[#cfd5de] hover:border-[#5fa6a2]/50 hover:text-[#eceff3] transition-colors disabled:opacity-50"
              >
                {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                Test
              </button>
            </div>

            {testResult && (
              <div
                className={`flex items-start gap-2 rounded-md border px-2.5 py-2 text-xs ${
                  testResult.ok
                    ? 'bg-[#5fa6a2]/10 border-[#5fa6a2]/35 text-[#a7dbd8]'
                    : 'bg-[#d96b52]/10 border-[#d96b52]/35 text-[#f0b4a6]'
                }`}
              >
                {testResult.ok ? (
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#5fa6a2]" />
                ) : (
                  <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#d96b52]" />
                )}
                <div className="min-w-0">
                  {testResult.ok ? (
                    <span>
                      Connected ({testResult.latencyMs}ms) ·{' '}
                      {testResult.health?.tools_registered ?? 0} tools ·{' '}
                      {testResult.health?.live_session.live_model}
                    </span>
                  ) : (
                    <span>{testResult.error}</span>
                  )}
                </div>
              </div>
            )}

            <p className="text-[11px] leading-relaxed text-[#7c8594]">
              Link your Render web service or <code className="font-mono-tech text-[#949da9]">http://127.0.0.1:8420</code>{' '}
              anytime to unlock all 49 Python OS tools, APScheduler daemons, and WebSocket sync.
              Leave blank in Auto mode to run purely in the browser.
            </p>
          </section>

          {/* Footer actions */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-white/[0.08]">
            <button
              type="button"
              onClick={handleReset}
              className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 font-mono-tech text-[11px] transition-colors ${
                confirmReset
                  ? 'bg-[#d96b52]/18 border-[#d96b52]/50 text-[#f2b3a4]'
                  : 'bg-white/[0.03] border-white/[0.08] text-[#8e96a4] hover:text-[#eceff3]'
              }`}
            >
              <Trash2 className="h-3.5 w-3.5" />
              {confirmReset ? 'Click again to clear local memory' : 'Reset Browser Memory'}
            </button>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="rounded-md bg-white/[0.05] px-3.5 py-1.5 text-xs font-medium text-[#cfd5de] hover:bg-white/[0.1] transition-colors"
              >
                Cancel
              </button>
              <button
                id="settings-save-btn"
                type="submit"
                disabled={saving || detecting}
                className="inline-flex items-center gap-1.5 rounded-md bg-[#d8a657] px-4 py-1.5 text-xs font-semibold text-[#0b0d10] hover:bg-[#e5b86c] transition-colors disabled:opacity-50"
              >
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                {saving ? 'Detecting Best Model…' : 'Save & Apply'}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};
