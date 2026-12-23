import React, { useEffect, useMemo, useState } from 'react';
import {
  CheckCircle2,
  Cpu,
  ExternalLink,
  Eye,
  EyeOff,
  Globe,
  KeyRound,
  Lightbulb,
  Loader2,
  RefreshCw,
  RotateCcw,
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
import {
  DEFAULT_SMART_LIGHTS_CONFIG,
  type LightingPhase,
  mergeSmartLightsConfig,
  SIMULATOR_BASELINE_PRESETS,
  type SmartLightDiscoveryResult,
  type SmartLightProvider,
  type SmartLightsConfig,
  type SmartLightsStatus,
} from '../lib/smartLightsClient';

export type SettingsTab = 'runtime' | 'lights';

interface SettingsModalProps {
  open: boolean;
  initialTab?: SettingsTab;
  config: ConnectionConfig;
  effectiveMode: EffectiveRuntimeMode;
  connected: boolean;
  smartLightsStatus: SmartLightsStatus;
  onClose: () => void;
  onSave: (next: ConnectionConfig) => void;
  onSaveSmartLights: (patch: Partial<SmartLightsConfig>) => Promise<void>;
  onDiscoverSmartLights: () => Promise<SmartLightDiscoveryResult>;
  onPreviewLightPhase: (phase: LightingPhase) => void;
  onRestoreLights: () => void;
  onGetGoogleHomeAuthUrl: () => Promise<{ ok: boolean; auth_url?: string; redirect_uri?: string; error?: string }>;
  onResetBrowserMemory: () => void;
}

const PROVIDERS: Array<{ id: SmartLightProvider; label: string; sub: string }> = [
  { id: 'simulator', label: 'Simulator', sub: 'Live HUD preview' },
  { id: 'aidot', label: 'AiDot', sub: 'Cloud + LAN · Free' },
  { id: 'google_home_mcp', label: 'Google Home', sub: 'Official MCP' },
  { id: 'home_assistant', label: 'Home Asst', sub: 'Local REST API' },
  { id: 'philips_hue', label: 'Philips Hue', sub: 'Bridge local' },
  { id: 'govee', label: 'Govee', sub: 'Open API v1' },
  { id: 'lifx', label: 'LIFX', sub: 'Cloud HTTP' },
  { id: 'wiz', label: 'WiZ LAN', sub: 'Local UDP' },
  { id: 'webhook', label: 'Webhook', sub: 'Custom bridge' },
];

const AIDOT_COUNTRIES: Array<{ code: string; label: string }> = [
  { code: 'US', label: 'US — United States' },
  { code: 'CA', label: 'CA — Canada' },
  { code: 'MX', label: 'MX — Mexico' },
  { code: 'GB', label: 'GB — United Kingdom' },
  { code: 'DE', label: 'DE — Germany' },
  { code: 'FR', label: 'FR — France' },
  { code: 'ES', label: 'ES — Spain' },
  { code: 'IT', label: 'IT — Italy' },
  { code: 'NL', label: 'NL — Netherlands' },
  { code: 'AU', label: 'AU — Australia' },
  { code: 'NZ', label: 'NZ — New Zealand' },
  { code: 'JP', label: 'JP — Japan' },
  { code: 'SG', label: 'SG — Singapore' },
  { code: 'BR', label: 'BR — Brazil' },
];

export const SettingsModal: React.FC<SettingsModalProps> = (props) => {
  if (!props.open) return null;
  return <SettingsModalInner {...props} />;
};

const SettingsModalInner: React.FC<SettingsModalProps> = ({
  initialTab = 'runtime',
  config,
  effectiveMode,
  connected,
  smartLightsStatus,
  onClose,
  onSave,
  onSaveSmartLights,
  onDiscoverSmartLights,
  onPreviewLightPhase,
  onRestoreLights,
  onGetGoogleHomeAuthUrl,
  onResetBrowserMemory,
}) => {
  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTab);

  // AI & Runtime state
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

  // Kitchen Lights state
  const [lightsDraft, setLightsDraft] = useState<SmartLightsConfig>(() =>
    mergeSmartLightsConfig(DEFAULT_SMART_LIGHTS_CONFIG, structuredClone(smartLightsStatus.config))
  );
  const [discoveringLights, setDiscoveringLights] = useState(false);
  const [lightDiscovery, setLightDiscovery] = useState<SmartLightDiscoveryResult | null>(null);
  const [googleAuthMsg, setGoogleAuthMsg] = useState<string | null>(null);
  const [lightsSavedNotice, setLightsSavedNotice] = useState(false);
  const [showAidotPassword, setShowAidotPassword] = useState(false);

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

  const googleHomeConnected = Boolean(
    smartLightsStatus.config._secrets_set?.['google_home_mcp.access_token'] ||
      smartLightsStatus.config._secrets_set?.['google_home_mcp.refresh_token'] ||
      (smartLightsStatus.config.google_home_mcp?.access_token || '').trim()
  );

  const aidotPasswordSaved = Boolean(
    smartLightsStatus.config._secrets_set?.['aidot.password'] ||
      (smartLightsStatus.config.aidot?.password || '').includes('••••')
  );

  const aidotConnected = Boolean(
    smartLightsStatus.config._secrets_set?.['aidot.access_token'] ||
      (smartLightsStatus.config.aidot?.user_id || '').trim()
  );

  const buildSafeLightsPayload = (draft: SmartLightsConfig): Partial<SmartLightsConfig> => {
    const clean = structuredClone(draft);
    // Strip empty or redacted server-managed OAuth fields so stale modal state never overwrites live tokens
    const gh = clean.google_home_mcp as Record<string, unknown>;
    if (!String(gh.access_token || '').trim() || String(gh.access_token || '').includes('••••')) {
      delete gh.access_token;
    }
    if (!String(gh.refresh_token || '').trim() || String(gh.refresh_token || '').includes('••••')) {
      delete gh.refresh_token;
    }
    if (!String(gh.client_secret || '').trim() || String(gh.client_secret || '').includes('••••')) {
      delete gh.client_secret;
    }
    delete gh.token_expires_at;
    delete gh.device_metadata;

    // Preserve stored AiDot password & server-managed session tokens unless explicitly changed
    const ai = clean.aidot as Record<string, unknown>;
    if (!String(ai.password || '').trim() || String(ai.password || '').includes('••••')) {
      delete ai.password;
    }
    delete ai.access_token;
    delete ai.refresh_token;
    delete ai.user_id;
    delete ai.region;
    delete ai.device_metadata;

    delete clean._secrets_set;
    return clean;
  };

  const handleDiscoverLightsClick = async () => {
    setDiscoveringLights(true);
    setLightDiscovery(null);
    try {
      await onSaveSmartLights(buildSafeLightsPayload(lightsDraft));
      const res = await onDiscoverSmartLights();
      setLightDiscovery(res);
      if (res.ok && lightsDraft.provider === 'aidot') {
        setLightsDraft((prev) => ({
          ...prev,
          aidot: {
            ...prev.aidot,
            device_ids:
              res.matched_device_ids && res.matched_device_ids.length > 0 && prev.aidot.device_ids.length === 0
                ? res.matched_device_ids
                : prev.aidot.device_ids,
          },
        }));
      }
      if (res.ok && lightsDraft.provider === 'google_home_mcp') {
        setLightsDraft((prev) => ({
          ...prev,
          google_home_mcp: {
            ...prev.google_home_mcp,
            structure_id: res.structure_id || prev.google_home_mcp.structure_id,
            device_ids:
              res.matched_device_ids && res.matched_device_ids.length > 0 && prev.google_home_mcp.device_ids.length === 0
                ? res.matched_device_ids
                : prev.google_home_mcp.device_ids,
          },
        }));
      }
      if (res.ok && lightsDraft.provider === 'govee' && res.devices.length > 0) {
        const matched = res.devices.filter((d) => d.matches_room && d.sku);
        const picks = matched.length > 0 ? matched : res.devices.filter((d) => d.sku).slice(0, 2);
        if (picks.length > 0 && lightsDraft.govee.devices.length === 0) {
          setLightsDraft((prev) => ({
            ...prev,
            govee: {
              ...prev.govee,
              devices: picks.map((p) => ({ sku: p.sku || '', device: p.id, name: p.name })),
            },
          }));
        }
      }
    } finally {
      setDiscoveringLights(false);
    }
  };

  const handleGoogleHomeSignIn = async () => {
    setGoogleAuthMsg(null);
    await onSaveSmartLights(buildSafeLightsPayload(lightsDraft));
    const res = await onGetGoogleHomeAuthUrl();
    if (res.ok && res.auth_url) {
      window.open(res.auth_url, '_blank', 'noopener,noreferrer');
      setGoogleAuthMsg(
        `Opened Google Home OAuth consent. Make sure "${res.redirect_uri}" is added as an Authorized Redirect URI in Google Cloud Console.`
      );
    } else {
      setGoogleAuthMsg(res.error || 'Unable to generate Google Home OAuth URL.');
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (activeTab === 'lights') {
      setSaving(true);
      try {
        await onSaveSmartLights(buildSafeLightsPayload(lightsDraft));
        setLightsSavedNotice(true);
        window.setTimeout(() => setLightsSavedNotice(false), 1800);
        onClose();
      } finally {
        setSaving(false);
      }
      return;
    }

    const trimmedKey = geminiApiKey.trim();
    const keyChanged = trimmedKey !== config.geminiApiKey.trim();
    let nextResolvedLive = keyChanged ? '' : resolvedLiveModel;
    let nextResolvedReasoning = keyChanged ? '' : resolvedReasoningModel;
    let nextDiscovered = keyChanged ? [] : discoveredModels;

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

  const updateScene = (
    key: 'wake_word' | 'responding' | 'standby',
    patch: Partial<{ hex: string; pulse_hex: string | null; brightness_pct: number }>
  ) => {
    setLightsDraft((prev) => ({
      ...prev,
      scenes: {
        ...prev.scenes,
        [key]: { ...prev.scenes[key], ...patch },
      },
    }));
  };

  const toggleSelectedDeviceId = (devId: string) => {
    if (lightsDraft.provider === 'aidot') {
      setLightsDraft((prev) => {
        const cur = prev.aidot.device_ids;
        const next = cur.includes(devId) ? cur.filter((x) => x !== devId) : [...cur, devId];
        return { ...prev, aidot: { ...prev.aidot, device_ids: next } };
      });
    } else if (lightsDraft.provider === 'google_home_mcp') {
      setLightsDraft((prev) => {
        const cur = prev.google_home_mcp.device_ids;
        const next = cur.includes(devId) ? cur.filter((x) => x !== devId) : [...cur, devId];
        return { ...prev, google_home_mcp: { ...prev.google_home_mcp, device_ids: next } };
      });
    } else if (lightsDraft.provider === 'home_assistant') {
      setLightsDraft((prev) => {
        const cur = prev.home_assistant.entity_ids;
        const next = cur.includes(devId) ? cur.filter((x) => x !== devId) : [...cur, devId];
        return { ...prev, home_assistant: { ...prev.home_assistant, entity_ids: next } };
      });
    } else if (lightsDraft.provider === 'philips_hue') {
      setLightsDraft((prev) => {
        const cur = prev.philips_hue.target_ids;
        const next = cur.includes(devId) ? cur.filter((x) => x !== devId) : [...cur, devId];
        return { ...prev, philips_hue: { ...prev.philips_hue, target_ids: next } };
      });
    }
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
        className="animate-entry w-full max-w-xl rounded-xl bg-[#11151c] border border-white/[0.12] shadow-2xl overflow-hidden"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold text-[#eceff3]">
              Zephaniah Settings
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
              {' · '}
              <span className="text-[#10b981]">
                {smartLightsStatus.room_name} Lights ({smartLightsStatus.provider})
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

        {/* Section Tabs */}
        <div className="flex border-b border-white/[0.08] bg-[#0d1015] px-5">
          <button
            id="settings-tab-runtime"
            type="button"
            onClick={() => setActiveTab('runtime')}
            className={`flex items-center gap-1.5 border-b-2 px-3 py-2.5 font-mono-tech text-[11px] uppercase tracking-wider transition-colors ${
              activeTab === 'runtime'
                ? 'border-[#d8a657] text-[#eceff3]'
                : 'border-transparent text-[#8e96a4] hover:text-[#cfd5de]'
            }`}
          >
            <Cpu className="h-3.5 w-3.5" />
            AI &amp; Runtime
          </button>
          <button
            id="settings-tab-lights"
            type="button"
            onClick={() => setActiveTab('lights')}
            className={`flex items-center gap-1.5 border-b-2 px-3 py-2.5 font-mono-tech text-[11px] uppercase tracking-wider transition-colors ${
              activeTab === 'lights'
                ? 'border-[#10b981] text-[#eceff3]'
                : 'border-transparent text-[#8e96a4] hover:text-[#cfd5de]'
            }`}
          >
            <Lightbulb className="h-3.5 w-3.5 text-[#10b981]" />
            Kitchen Lights
          </button>
        </div>

        <form onSubmit={(e) => void handleSave(e)} className="max-h-[76vh] overflow-y-auto p-5 space-y-5">
          {activeTab === 'runtime' ? (
            <>
              {/* Runtime Mode Selector */}
              <section>
                <label className="block font-mono-tech text-[10px] uppercase tracking-[0.14em] text-[#8e96a4] mb-2">
                  Runtime Mode
                </label>
                <div className="grid grid-cols-3 gap-2">
                  {(
                    [
                      { key: 'auto', label: 'Auto', sub: 'Smart detect', icon: Cpu },
                      { key: 'browser', label: 'Browser OS', sub: 'No server needed', icon: Globe },
                      { key: 'backend', label: 'Backend', sub: 'Render / Local', icon: Server },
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
              </section>
            </>
          ) : (
            <>
              {/* Kitchen Lights Enable + Room + Idle Timeout */}
              <section className="rounded-lg bg-[#0d1014] border border-white/[0.07] p-3.5 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Lightbulb className="h-4 w-4 text-[#10b981]" />
                    <span className="text-xs font-semibold text-[#eceff3]">
                      Ambient Smart Light Sync
                    </span>
                  </div>
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      id="lights-enabled-toggle"
                      type="checkbox"
                      checked={lightsDraft.enabled}
                      onChange={(e) => setLightsDraft((p) => ({ ...p, enabled: e.target.checked }))}
                      className="accent-[#10b981] h-3.5 w-3.5"
                    />
                    <span className="font-mono-tech text-[11px] text-[#cfd5de]">
                      {lightsDraft.enabled ? 'Enabled' : 'Paused'}
                    </span>
                  </label>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block font-mono-tech text-[10px] text-[#8e96a4] mb-1">
                      Room / Group Name
                    </label>
                    <input
                      id="lights-room-name"
                      type="text"
                      value={lightsDraft.room_name}
                      onChange={(e) => setLightsDraft((p) => ({ ...p, room_name: e.target.value }))}
                      placeholder="Kitchen"
                      className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] focus:border-[#10b981]/50 focus:outline-none"
                    />
                  </div>
                  <div>
                    <div className="flex items-center justify-between mb-1">
                      <label className="font-mono-tech text-[10px] text-[#8e96a4]">
                        Idle Restore Timeout
                      </label>
                      <span className="font-mono-tech text-[10px] text-[#10b981]">
                        {lightsDraft.idle_timeout_seconds}s
                      </span>
                    </div>
                    <input
                      id="lights-idle-timeout"
                      type="range"
                      min={5}
                      max={180}
                      step={5}
                      value={lightsDraft.idle_timeout_seconds}
                      onChange={(e) =>
                        setLightsDraft((p) => ({
                          ...p,
                          idle_timeout_seconds: Number(e.target.value),
                        }))
                      }
                      className="w-full accent-[#10b981]"
                    />
                  </div>
                </div>

                <label className="inline-flex items-center gap-2 cursor-pointer text-[11px] text-[#949da9]">
                  <input
                    type="checkbox"
                    checked={lightsDraft.restore_on_mute}
                    onChange={(e) =>
                      setLightsDraft((p) => ({ ...p, restore_on_mute: e.target.checked }))
                    }
                    className="accent-[#10b981] h-3.5 w-3.5"
                  />
                  Restore original kitchen lights immediately when mic is muted
                </label>
              </section>

              {/* Provider Selector */}
              <section>
                <label className="block font-mono-tech text-[10px] uppercase tracking-[0.14em] text-[#8e96a4] mb-2">
                  Smart Bulb Provider
                </label>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
                  {PROVIDERS.map(({ id, label, sub }) => {
                    const active = lightsDraft.provider === id;
                    return (
                      <button
                        key={id}
                        id={`provider-btn-${id}`}
                        type="button"
                        onClick={() => {
                          setLightsDraft((p) => ({ ...p, provider: id }));
                          setLightDiscovery(null);
                        }}
                        className={`rounded-lg border px-2.5 py-2 text-left transition-colors ${
                          active
                            ? 'bg-[#10b981]/15 border-[#10b981]/55 text-[#eceff3]'
                            : 'bg-[#0d1014] border-white/[0.08] text-[#949da9] hover:border-white/[0.18]'
                        }`}
                      >
                        <div className="text-[11px] font-medium truncate">{label}</div>
                        <div className="font-mono-tech text-[9px] text-[#6b7483] truncate">{sub}</div>
                      </button>
                    );
                  })}
                </div>
              </section>

              {/* Provider-Specific Credentials & Discovery */}
              <section className="rounded-lg bg-[#0d1014] border border-white/[0.07] p-3.5 space-y-3">
                {lightsDraft.provider === 'simulator' && (
                  <div className="space-y-2.5">
                    <div className="text-xs font-medium text-[#eceff3]">
                      Virtual Kitchen Lights Baseline (Original State Before Zephaniah)
                    </div>
                    <p className="text-[11px] text-[#8e96a4]">
                      Test the full Wake → Responding → Standby → Idle Restore lifecycle live in the HUD. Choose what your kitchen bulbs were set to originally:
                    </p>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                      {SIMULATOR_BASELINE_PRESETS.map((preset) => {
                        const isSelected =
                          lightsDraft.simulator_baseline.on === preset.state.on &&
                          lightsDraft.simulator_baseline.brightness_pct === preset.state.brightness_pct &&
                          lightsDraft.simulator_baseline.hex.toUpperCase() === preset.state.hex.toUpperCase();
                        return (
                          <button
                            key={preset.id}
                            type="button"
                            onClick={() =>
                              setLightsDraft((p) => ({
                                ...p,
                                simulator_baseline: { ...preset.state, rgb: [...preset.state.rgb] },
                              }))
                            }
                            className={`flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-left font-mono-tech text-[10px] transition-colors ${
                              isSelected
                                ? 'bg-[#d8a657]/15 border-[#d8a657]/50 text-[#eceff3]'
                                : 'bg-[#141820] border-white/[0.07] text-[#949da9] hover:text-[#eceff3]'
                            }`}
                          >
                            <span
                              className="h-3 w-3 rounded-full border border-white/25 shrink-0"
                              style={{ backgroundColor: preset.state.on ? preset.state.hex : '#1f2530' }}
                            />
                            <span className="truncate">{preset.label}</span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}

                {lightsDraft.provider === 'aidot' && (
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-medium text-[#eceff3]">
                          AiDot / Linkind / OREiN (Direct)
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono-tech text-[9px] uppercase tracking-wider border ${
                            aidotConnected
                              ? 'bg-[#10b981]/15 border-[#10b981]/45 text-[#6ee7b7]'
                              : 'bg-[#d8a657]/12 border-[#d8a657]/35 text-[#e5b86c]'
                          }`}
                        >
                          {aidotConnected ? 'Signed In' : 'Sign-In Needed'}
                        </span>
                      </div>
                      <span className="font-mono-tech text-[9px] uppercase tracking-wider text-[#10b981]">
                        Free · No Google Plan
                      </span>
                    </div>
                    <p className="text-[11px] leading-relaxed text-[#7c8594]">
                      Controls your AiDot smart bulbs directly over AiDot Cloud MQTT (works from your Render cloud backend while your bulbs stay linked to Google Home).
                    </p>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        id="aidot-username-input"
                        type="email"
                        value={lightsDraft.aidot.username}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            aidot: { ...p.aidot, username: e.target.value },
                          }))
                        }
                        placeholder="AiDot Account Email"
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#eceff3] placeholder-[#616977] focus:border-[#10b981]/50 focus:outline-none"
                      />
                      <div className="relative">
                        <input
                          id="aidot-password-input"
                          type={showAidotPassword ? 'text' : 'password'}
                          value={lightsDraft.aidot.password}
                          onChange={(e) =>
                            setLightsDraft((p) => ({
                              ...p,
                              aidot: { ...p.aidot, password: e.target.value },
                            }))
                          }
                          placeholder={
                            aidotPasswordSaved
                              ? 'Password saved (leave blank to keep)'
                              : 'AiDot Account Password'
                          }
                          className="w-full rounded-md bg-[#141820] border border-white/[0.08] pl-2.5 pr-8 py-1.5 font-mono-tech text-[11px] text-[#eceff3] placeholder-[#616977] focus:border-[#10b981]/50 focus:outline-none"
                        />
                        <button
                          type="button"
                          onClick={() => setShowAidotPassword((s) => !s)}
                          title={showAidotPassword ? 'Hide password' : 'Show password'}
                          className="absolute right-2 top-1/2 -translate-y-1/2 text-[#6b7483] hover:text-[#cfd5de]"
                        >
                          {showAidotPassword ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                        </button>
                      </div>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <select
                        id="aidot-country-select"
                        value={lightsDraft.aidot.country_code || 'US'}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            aidot: { ...p.aidot, country_code: e.target.value },
                          }))
                        }
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#cfd5de] focus:border-[#10b981]/50 focus:outline-none"
                      >
                        {AIDOT_COUNTRIES.map((c) => (
                          <option key={c.code} value={c.code}>
                            {c.label}
                          </option>
                        ))}
                      </select>
                      <select
                        id="aidot-transport-select"
                        value={lightsDraft.aidot.transport || 'cloud'}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            aidot: {
                              ...p.aidot,
                              transport: e.target.value as 'cloud' | 'auto' | 'lan',
                            },
                          }))
                        }
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#cfd5de] focus:border-[#10b981]/50 focus:outline-none"
                      >
                        <option value="cloud">AiDot Cloud MQTT (Recommended · Render)</option>
                        <option value="auto">Auto (LAN first, Cloud fallback)</option>
                        <option value="lan">Local LAN Only (Same Wi-Fi)</option>
                      </select>
                    </div>
                    <div className="flex gap-2">
                      <input
                        id="aidot-device-ids-input"
                        type="text"
                        value={lightsDraft.aidot.device_ids.join(', ')}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            aidot: {
                              ...p.aidot,
                              device_ids: e.target.value
                                .split(',')
                                .map((x) => x.trim())
                                .filter(Boolean),
                            },
                          }))
                        }
                        placeholder="Kitchen Bulb IDs (auto-filled when you Discover)"
                        className="flex-1 rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#eceff3] placeholder-[#616977]"
                      />
                      <button
                        id="aidot-discover-btn"
                        type="button"
                        onClick={() => void handleDiscoverLightsClick()}
                        disabled={discoveringLights}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#10b981]/20 border border-[#10b981]/50 px-3 py-1.5 font-mono-tech text-[11px] text-[#6ee7b7] hover:bg-[#10b981]/30 transition-colors disabled:opacity-50 shrink-0"
                      >
                        {discoveringLights ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                        Discover Bulbs
                      </button>
                    </div>
                    <p className="rounded-md bg-[#141820]/80 border border-white/[0.06] px-2.5 py-1.5 text-[10px] leading-relaxed text-[#8e96a4]">
                      <span className="text-[#cfd5de] font-medium">Pro tip:</span> AiDot allows one active login per account. If you don&apos;t want Zephaniah to sign out your phone app, create a free second AiDot account, share your Home with it in the AiDot app, and sign in with that shared account here.
                    </p>
                  </div>
                )}

                {lightsDraft.provider === 'google_home_mcp' && (
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-medium text-[#eceff3]">
                          Google Home MCP Server (Official)
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono-tech text-[9px] uppercase tracking-wider border ${
                            googleHomeConnected
                              ? 'bg-[#10b981]/15 border-[#10b981]/45 text-[#6ee7b7]'
                              : 'bg-[#d8a657]/12 border-[#d8a657]/35 text-[#e5b86c]'
                          }`}
                        >
                          {googleHomeConnected ? 'OAuth Connected' : 'Sign-In Required'}
                        </span>
                      </div>
                      <a
                        href="https://developers.home.google.com/mcp/home"
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-mono-tech text-[10px] text-[#5fa6a2] hover:underline"
                      >
                        Setup Docs <ExternalLink className="h-2.5 w-2.5" />
                      </a>
                    </div>
                    <p className="text-[11px] leading-relaxed text-[#7c8594]">
                      Connects directly to <code className="font-mono-tech text-[#949da9]">https://home.googleapis.com/mcp</code>{' '}
                      via OAuth 2.0 (requires Google Home Premium Advanced + Home API enabled in Google Cloud Console).
                    </p>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        type="text"
                        value={lightsDraft.google_home_mcp.client_id}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            google_home_mcp: { ...p.google_home_mcp, client_id: e.target.value },
                          }))
                        }
                        placeholder="OAuth Client ID (…apps.googleusercontent.com)"
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#eceff3] placeholder-[#616977]"
                      />
                      <input
                        type="password"
                        value={lightsDraft.google_home_mcp.client_secret}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            google_home_mcp: { ...p.google_home_mcp, client_secret: e.target.value },
                          }))
                        }
                        placeholder="OAuth Client Secret"
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#eceff3] placeholder-[#616977]"
                      />
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        type="text"
                        value={lightsDraft.google_home_mcp.structure_id}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            google_home_mcp: { ...p.google_home_mcp, structure_id: e.target.value },
                          }))
                        }
                        placeholder="Structure ID (auto-filled on Discover)"
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#eceff3] placeholder-[#616977]"
                      />
                      <input
                        type="text"
                        value={lightsDraft.google_home_mcp.device_ids.join(', ')}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            google_home_mcp: {
                              ...p.google_home_mcp,
                              device_ids: e.target.value
                                .split(',')
                                .map((x) => x.trim())
                                .filter(Boolean),
                            },
                          }))
                        }
                        placeholder="Kitchen Device IDs (comma-separated)"
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#eceff3] placeholder-[#616977]"
                      />
                    </div>
                    <input
                      type="password"
                      value={lightsDraft.google_home_mcp.access_token}
                      onChange={(e) =>
                        setLightsDraft((p) => ({
                          ...p,
                          google_home_mcp: { ...p.google_home_mcp, access_token: e.target.value },
                        }))
                      }
                      placeholder={
                        googleHomeConnected
                          ? 'OAuth token stored securely on backend (leave blank to keep)'
                          : 'OAuth Access Token (optional if using Sign In button below)'
                      }
                      className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-[11px] text-[#eceff3] placeholder-[#616977]"
                    />
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => void handleGoogleHomeSignIn()}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#2563eb]/20 border border-[#2563eb]/50 px-3 py-1.5 font-mono-tech text-[11px] text-[#93c5fd] hover:bg-[#2563eb]/30 transition-colors"
                      >
                        <ExternalLink className="h-3 w-3" />
                        {googleHomeConnected ? 'Re-authenticate Google Home' : 'Sign in with Google Home'}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDiscoverLightsClick()}
                        disabled={discoveringLights}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#161c25] border border-white/[0.1] px-3 py-1.5 font-mono-tech text-[11px] text-[#cfd5de] hover:border-[#10b981]/50 transition-colors disabled:opacity-50"
                      >
                        {discoveringLights ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                        Discover Lights
                      </button>
                    </div>
                    {googleAuthMsg && (
                      <p className="text-[11px] text-[#93c5fd] leading-relaxed">{googleAuthMsg}</p>
                    )}
                  </div>
                )}

                {lightsDraft.provider === 'home_assistant' && (
                  <div className="space-y-2.5">
                    <span className="text-xs font-medium text-[#eceff3]">Home Assistant REST API</span>
                    <input
                      type="text"
                      value={lightsDraft.home_assistant.base_url}
                      onChange={(e) =>
                        setLightsDraft((p) => ({
                          ...p,
                          home_assistant: { ...p.home_assistant, base_url: e.target.value },
                        }))
                      }
                      placeholder="http://homeassistant.local:8123"
                      className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                    />
                    <input
                      type="password"
                      value={lightsDraft.home_assistant.token}
                      onChange={(e) =>
                        setLightsDraft((p) => ({
                          ...p,
                          home_assistant: { ...p.home_assistant, token: e.target.value },
                        }))
                      }
                      placeholder="Long-Lived Access Token"
                      className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                    />
                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={lightsDraft.home_assistant.entity_ids.join(', ')}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            home_assistant: {
                              ...p.home_assistant,
                              entity_ids: e.target.value
                                .split(',')
                                .map((x) => x.trim())
                                .filter(Boolean),
                            },
                          }))
                        }
                        placeholder="light.kitchen_lights, light.kitchen_island"
                        className="flex-1 rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                      />
                      <button
                        type="button"
                        onClick={() => void handleDiscoverLightsClick()}
                        disabled={discoveringLights}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#161c25] border border-white/[0.1] px-3 py-1.5 font-mono-tech text-[11px] text-[#cfd5de] hover:border-[#10b981]/50"
                      >
                        {discoveringLights ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                        Discover
                      </button>
                    </div>
                  </div>
                )}

                {lightsDraft.provider === 'philips_hue' && (
                  <div className="space-y-2.5">
                    <span className="text-xs font-medium text-[#eceff3]">Philips Hue Bridge (Local LAN)</span>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        type="text"
                        value={lightsDraft.philips_hue.bridge_ip}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            philips_hue: { ...p.philips_hue, bridge_ip: e.target.value },
                          }))
                        }
                        placeholder="Bridge IP (e.g. 192.168.1.50)"
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                      />
                      <input
                        type="password"
                        value={lightsDraft.philips_hue.app_key}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            philips_hue: { ...p.philips_hue, app_key: e.target.value },
                          }))
                        }
                        placeholder="Hue Bridge App Key / Username"
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                      />
                    </div>
                    <div className="flex gap-2">
                      <select
                        value={lightsDraft.philips_hue.target_type}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            philips_hue: {
                              ...p.philips_hue,
                              target_type: e.target.value as 'group' | 'light',
                            },
                          }))
                        }
                        className="rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#cfd5de]"
                      >
                        <option value="group">Room / Group</option>
                        <option value="light">Individual Light</option>
                      </select>
                      <input
                        type="text"
                        value={lightsDraft.philips_hue.target_ids.join(', ')}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            philips_hue: {
                              ...p.philips_hue,
                              target_ids: e.target.value
                                .split(',')
                                .map((x) => x.trim())
                                .filter(Boolean),
                            },
                          }))
                        }
                        placeholder="IDs (e.g. 1)"
                        className="flex-1 rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3]"
                      />
                      <button
                        type="button"
                        onClick={() => void handleDiscoverLightsClick()}
                        disabled={discoveringLights}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#161c25] border border-white/[0.1] px-3 py-1.5 font-mono-tech text-[11px] text-[#cfd5de]"
                      >
                        {discoveringLights ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                        Discover
                      </button>
                    </div>
                  </div>
                )}

                {lightsDraft.provider === 'govee' && (
                  <div className="space-y-2.5">
                    <span className="text-xs font-medium text-[#eceff3]">Govee Open API v1</span>
                    <div className="flex gap-2">
                      <input
                        type="password"
                        value={lightsDraft.govee.api_key}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            govee: { ...p.govee, api_key: e.target.value },
                          }))
                        }
                        placeholder="Govee-API-Key"
                        className="flex-1 rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                      />
                      <button
                        type="button"
                        onClick={() => void handleDiscoverLightsClick()}
                        disabled={discoveringLights}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#161c25] border border-white/[0.1] px-3 py-1.5 font-mono-tech text-[11px] text-[#cfd5de]"
                      >
                        {discoveringLights ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                        Discover
                      </button>
                    </div>
                    {lightsDraft.govee.devices.length > 0 && (
                      <p className="font-mono-tech text-[10px] text-[#10b981]">
                        Linked {lightsDraft.govee.devices.length} Govee bulb(s):{' '}
                        {lightsDraft.govee.devices.map((d) => d.name || d.device).join(', ')}
                      </p>
                    )}
                  </div>
                )}

                {lightsDraft.provider === 'lifx' && (
                  <div className="space-y-2.5">
                    <span className="text-xs font-medium text-[#eceff3]">LIFX Cloud HTTP API</span>
                    <input
                      type="password"
                      value={lightsDraft.lifx.api_token}
                      onChange={(e) =>
                        setLightsDraft((p) => ({
                          ...p,
                          lifx: { ...p.lifx, api_token: e.target.value },
                        }))
                      }
                      placeholder="LIFX Personal Access Token"
                      className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                    />
                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={lightsDraft.lifx.selector}
                        onChange={(e) =>
                          setLightsDraft((p) => ({
                            ...p,
                            lifx: { ...p.lifx, selector: e.target.value },
                          }))
                        }
                        placeholder="group:Kitchen"
                        className="flex-1 rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3]"
                      />
                      <button
                        type="button"
                        onClick={() => void handleDiscoverLightsClick()}
                        disabled={discoveringLights}
                        className="inline-flex items-center gap-1.5 rounded-md bg-[#161c25] border border-white/[0.1] px-3 py-1.5 font-mono-tech text-[11px] text-[#cfd5de]"
                      >
                        {discoveringLights ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
                        Discover
                      </button>
                    </div>
                  </div>
                )}

                {lightsDraft.provider === 'wiz' && (
                  <div className="space-y-2">
                    <span className="text-xs font-medium text-[#eceff3]">
                      WiZ Local LAN (UDP 38899 — Zero Cloud Keys)
                    </span>
                    <input
                      type="text"
                      value={lightsDraft.wiz.bulb_ips.join(', ')}
                      onChange={(e) =>
                        setLightsDraft((p) => ({
                          ...p,
                          wiz: {
                            bulb_ips: e.target.value
                              .split(',')
                              .map((x) => x.trim())
                              .filter(Boolean),
                          },
                        }))
                      }
                      placeholder="192.168.1.42, 192.168.1.43"
                      className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                    />
                  </div>
                )}

                {lightsDraft.provider === 'webhook' && (
                  <div className="space-y-2">
                    <span className="text-xs font-medium text-[#eceff3]">Custom Webhook Bridge</span>
                    <input
                      type="text"
                      value={lightsDraft.webhook.url}
                      onChange={(e) =>
                        setLightsDraft((p) => ({
                          ...p,
                          webhook: { ...p.webhook, url: e.target.value },
                        }))
                      }
                      placeholder="https://your-bridge.example.com/kitchen-lights"
                      className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                    />
                    <input
                      type="password"
                      value={lightsDraft.webhook.auth_header}
                      onChange={(e) =>
                        setLightsDraft((p) => ({
                          ...p,
                          webhook: { ...p.webhook, auth_header: e.target.value },
                        }))
                      }
                      placeholder="Optional Authorization header (e.g. Bearer …)"
                      className="w-full rounded-md bg-[#141820] border border-white/[0.08] px-2.5 py-1.5 font-mono-tech text-xs text-[#eceff3] placeholder-[#616977]"
                    />
                  </div>
                )}

                {lightDiscovery && (
                  <div
                    className={`rounded-md border p-2.5 text-xs space-y-2 ${
                      lightDiscovery.ok
                        ? 'bg-[#10b981]/10 border-[#10b981]/35 text-[#a7f3d0]'
                        : 'bg-[#d96b52]/10 border-[#d96b52]/35 text-[#f0b4a6]'
                    }`}
                  >
                    <div>{lightDiscovery.ok ? lightDiscovery.summary : lightDiscovery.error}</div>
                    {lightDiscovery.ok && lightDiscovery.devices.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {lightDiscovery.devices.slice(0, 16).map((dev) => {
                          const selected =
                            lightsDraft.provider === 'aidot'
                              ? lightsDraft.aidot.device_ids.includes(dev.id)
                              : lightsDraft.provider === 'google_home_mcp'
                                ? lightsDraft.google_home_mcp.device_ids.includes(dev.id)
                                : lightsDraft.provider === 'home_assistant'
                                  ? lightsDraft.home_assistant.entity_ids.includes(dev.id)
                                  : lightsDraft.provider === 'philips_hue'
                                    ? lightsDraft.philips_hue.target_ids.includes(dev.id)
                                    : false;
                          return (
                            <button
                              key={dev.id}
                              type="button"
                              onClick={() => toggleSelectedDeviceId(dev.id)}
                              className={`rounded border px-2 py-0.5 font-mono-tech text-[10px] transition-colors ${
                                selected
                                  ? 'bg-[#10b981]/25 border-[#10b981] text-[#ecfdf5]'
                                  : 'bg-[#0d1014] border-white/[0.12] text-[#cfd5de]'
                              }`}
                            >
                              {dev.name}
                              {dev.room ? ` (${dev.room})` : ''}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}
              </section>

              {/* State-to-Color & Brightness Mapping */}
              <section className="rounded-lg bg-[#0d1014] border border-white/[0.07] p-3.5 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-[#eceff3]">
                    Zephaniah State → Kitchen Lights Map
                  </span>
                  <button
                    type="button"
                    onClick={onRestoreLights}
                    className="inline-flex items-center gap-1 rounded bg-white/[0.05] px-2 py-1 font-mono-tech text-[10px] text-[#cfd5de] hover:bg-white/[0.1]"
                  >
                    <RotateCcw className="h-3 w-3" />
                    Restore Original
                  </button>
                </div>

                {(
                  [
                    { key: 'wake_word', title: 'Wake Word Heard', sub: 'listening' },
                    { key: 'responding', title: 'Responding', sub: 'reasoning / speaking' },
                    { key: 'standby', title: 'Standing By', sub: 'active standby' },
                  ] as const
                ).map(({ key, title, sub }) => {
                  const scene = lightsDraft.scenes[key];
                  return (
                    <div
                      key={key}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-[#141820] border border-white/[0.06] px-2.5 py-2"
                    >
                      <div className="flex items-center gap-2 min-w-[165px]">
                        <div className="flex items-center gap-1">
                          <input
                            type="color"
                            value={scene.hex}
                            onChange={(e) => updateScene(key, { hex: e.target.value.toUpperCase() })}
                            className="h-6 w-7 cursor-pointer rounded border border-white/[0.15] bg-transparent p-0"
                            title={key === 'responding' ? 'Primary responding color (Blue)' : `${title} color`}
                          />
                          {key === 'responding' && (
                            <input
                              type="color"
                              value={scene.pulse_hex || '#9333EA'}
                              onChange={(e) =>
                                updateScene(key, { pulse_hex: e.target.value.toUpperCase() })
                              }
                              className="h-6 w-7 cursor-pointer rounded border border-white/[0.15] bg-transparent p-0"
                              title="Secondary responding pulse color (Purple)"
                            />
                          )}
                        </div>
                        <div>
                          <div className="text-[11px] font-medium text-[#eceff3]">{title}</div>
                          <div className="font-mono-tech text-[9px] text-[#7c8594]">
                            {sub} · {scene.hex}
                            {key === 'responding' && scene.pulse_hex ? ` ↔ ${scene.pulse_hex}` : ''}
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center gap-2 flex-1 min-w-[140px]">
                        <input
                          type="range"
                          min={5}
                          max={100}
                          value={scene.brightness_pct}
                          onChange={(e) =>
                            updateScene(key, { brightness_pct: Number(e.target.value) })
                          }
                          className="flex-1 accent-[#d8a657]"
                        />
                        <span className="w-8 text-right font-mono-tech text-[10px] text-[#cfd5de]">
                          {scene.brightness_pct}%
                        </span>
                        <button
                          type="button"
                          onClick={async () => {
                            await onSaveSmartLights(buildSafeLightsPayload(lightsDraft));
                            onPreviewLightPhase(key);
                          }}
                          className="rounded border border-white/[0.1] bg-[#0d1014] px-2 py-1 font-mono-tech text-[10px] text-[#cfd5de] hover:border-[#d8a657]/50"
                        >
                          Test
                        </button>
                      </div>
                    </div>
                  );
                })}

                <div className="flex items-center justify-between rounded-md bg-[#141820]/60 border border-dashed border-white/[0.1] px-2.5 py-2">
                  <div>
                    <div className="text-[11px] font-medium text-[#eceff3]">Waiting / Idle</div>
                    <div className="font-mono-tech text-[9px] text-[#8e96a4]">
                      Automatically restores your exact pre-Zephaniah color, brightness &amp; power after{' '}
                      {lightsDraft.idle_timeout_seconds}s or immediately when you say &ldquo;bye&rdquo; / &ldquo;see you later&rdquo;
                    </div>
                  </div>
                  <span className="font-mono-tech text-[10px] text-[#10b981]">AUTO RESTORE</span>
                </div>
              </section>
            </>
          )}

          {/* Footer actions */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-white/[0.08]">
            {activeTab === 'runtime' ? (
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
            ) : (
              <span className="font-mono-tech text-[10px] text-[#7c8594]">
                {lightsSavedNotice ? 'Kitchen Lights saved!' : 'Changes sync immediately to Zephaniah.'}
              </span>
            )}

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
                {saving
                  ? activeTab === 'lights'
                    ? 'Saving Lights…'
                    : 'Detecting Best Model…'
                  : 'Save & Apply'}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};
