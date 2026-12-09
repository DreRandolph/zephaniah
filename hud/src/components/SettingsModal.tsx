import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  Cpu,
  Eye,
  EyeOff,
  Globe,
  KeyRound,
  Loader2,
  Server,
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
  const [showKey, setShowKey] = useState(false);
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

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    onSave({
      mode,
      backendUrl,
      geminiApiKey,
      liveModel,
      reasoningModel,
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
                    ? 'Browser OS · Gemini Live API'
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

        <form onSubmit={handleSave} className="max-h-[80vh] overflow-y-auto p-5 space-y-5">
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

          {/* Browser Standalone Gemini API Key */}
          <section className="rounded-lg bg-[#0d1014] border border-white/[0.07] p-3.5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <KeyRound className="h-3.5 w-3.5 text-[#d8a657]" />
                <span className="text-xs font-medium text-[#eceff3]">
                  Gemini API Key (Browser OS Mode)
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

            <div className="relative flex items-center">
              <input
                id="settings-gemini-key"
                type={showKey ? 'text' : 'password'}
                value={geminiApiKey}
                onChange={(e) => setGeminiApiKey(e.target.value)}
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

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block font-mono-tech text-[10px] text-[#616977] mb-1">
                  Default Model
                </label>
                <input
                  type="text"
                  value={liveModel}
                  onChange={(e) => setLiveModel(e.target.value)}
                  className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#cfd5de] focus:border-[#d8a657]/50 focus:outline-none"
                />
              </div>
              <div>
                <label className="block font-mono-tech text-[10px] text-[#616977] mb-1">
                  PRO Escalation Model
                </label>
                <input
                  type="text"
                  value={reasoningModel}
                  onChange={(e) => setReasoningModel(e.target.value)}
                  className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#cfd5de] focus:border-[#d8a657]/50 focus:outline-none"
                />
              </div>
            </div>

            <p className="text-[11px] leading-relaxed text-[#7c8594]">
              Saved only in this browser&apos;s <code className="font-mono-tech text-[#949da9]">localStorage</code>.
              Sent directly to Google&apos;s Gemini API from your browser—never committed to GitHub.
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
                      {testResult.health?.live_session.mode}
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
                className="rounded-md bg-[#d8a657] px-4 py-1.5 text-xs font-semibold text-[#0b0d10] hover:bg-[#e5b86c] transition-colors"
              >
                Save &amp; Apply
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};
