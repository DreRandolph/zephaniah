import { useState } from 'react';
import {
  Lightbulb,
  PanelRightClose,
  PanelRightOpen,
  Settings,
  ShieldCheck,
  ShieldOff,
} from 'lucide-react';
import { ActionFeed } from './components/ActionFeed';
import { CommandBar } from './components/CommandBar';
import { KitchenLightsCard } from './components/KitchenLightsCard';
import { KnowledgePanel } from './components/KnowledgePanel';
import { OrbVisualizer } from './components/OrbVisualizer';
import { SettingsModal, type SettingsTab } from './components/SettingsModal';
import { useZephaniahSocket } from './hooks/useZephaniahSocket';
import { getDisplayLiveModel } from './lib/connectionConfig';
import { SPEECH_RATE_PRESETS } from './lib/speechFormatter';

export function App() {
  const {
    connected,
    assistantState,
    audioLevel,
    deepWorkMode,
    events,
    pendingApprovals,
    health,
    memory,
    tools,
    busy,
    micActive,
    voiceNeedsGesture,
    wakeCueMode,
    setWakeCueMode,
    speechRate,
    setSpeechRate,
    playListeningChirp,
    sendCommand,
    resolveApproval,
    toggleDeepWork,
    triggerWakeWord,
    triggerBargeIn,
    runDaemonNow,
    searchMemory,
    toggleBrowserMic,
    connectionConfig,
    effectiveMode,
    updateConnectionConfig,
    resetBrowserMemory,
    smartLightsStatus,
    updateSmartLightsConfig,
    discoverSmartLights,
    previewSmartLightPhase,
    restoreSmartLights,
    getGoogleHomeAuthUrl,
  } = useZephaniahSocket();

  const [inspectorOpen, setInspectorOpen] = useState(
    () => (typeof window !== 'undefined' ? window.innerWidth >= 1024 : true)
  );
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>('runtime');

  const openSettings = (tab: SettingsTab = 'runtime') => {
    setSettingsTab(tab);
    setSettingsOpen(true);
  };

  const handleOrbClick = () => {
    if (assistantState === 'speaking') {
      void triggerBargeIn();
    } else {
      void triggerWakeWord(true);
    }
  };

  const cycleWakeCue = () => {
    const order = ['both', 'chirp', 'voice'] as const;
    const next = order[(order.indexOf(wakeCueMode) + 1) % order.length];
    setWakeCueMode(next);
    if (next !== 'voice') playListeningChirp();
  };

  const cycleSpeechRate = () => {
    const idx = SPEECH_RATE_PRESETS.findIndex((r) => Math.abs(r - speechRate) < 0.01);
    const next = SPEECH_RATE_PRESETS[(idx + 1) % SPEECH_RATE_PRESETS.length];
    setSpeechRate(next);
  };

  const wakeCueLabel =
    wakeCueMode === 'both' ? 'Cue: Chirp + "Hm?"' : wakeCueMode === 'chirp' ? 'Cue: Chirp' : 'Cue: "Hm?"';

  const projectCount = memory?.knowledge_graph.counts?.project ?? 0;
  const episodeCount = health?.memory.episodic_count ?? memory?.recent_episodes.length ?? 0;

  const modeLabel =
    effectiveMode === 'browser'
      ? connectionConfig.geminiApiKey
        ? `Browser OS · Gemini (${getDisplayLiveModel(connectionConfig)})`
        : 'Browser OS · Add Gemini Key or Render URL in Settings'
      : health?.live_session.mode === 'gemini_live'
        ? `Gemini Live (${health.live_session.live_model})`
        : connected
          ? 'Local Orchestrator · Standby for GEMINI_API_KEY'
          : 'Backend Offline · Click Settings to configure URL or Browser OS';

  const linkBadgeText =
    effectiveMode === 'browser'
      ? connectionConfig.geminiApiKey
        ? 'GEMINI BROWSER'
        : 'BROWSER OS'
      : connected
        ? 'HUD SYNCED'
        : 'RECONNECTING';

  const linkDotColor =
    effectiveMode === 'browser'
      ? connectionConfig.geminiApiKey
        ? 'bg-[#5fa6a2]'
        : 'bg-[#d8a657]'
      : connected
        ? 'bg-[#5fa6a2]'
        : 'bg-[#d96b52]';

  return (
    <div className="hud-backdrop flex h-screen w-screen items-center justify-center p-2 sm:p-4 overflow-hidden">
      <main className="hud-chassis relative flex h-full w-full max-w-[1360px] flex-col rounded-xl overflow-hidden">
        {/* Top Precision Status Strip */}
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-white/[0.08] px-4">
          <div className="flex items-center gap-3 min-w-0">
            <h1 className="text-sm font-semibold tracking-[-0.02em] text-[#eceff3]">
              Zephaniah
            </h1>
            <span className="h-3.5 w-px bg-white/[0.1]" aria-hidden="true" />
            <button
              type="button"
              onClick={() => openSettings('runtime')}
              className="font-mono-tech text-[11px] text-[#8e96a4] hover:text-[#eceff3] truncate text-left transition-colors"
              title="Open Connection & Runtime Settings"
            >
              {modeLabel}
            </button>
          </div>

          <div className="flex items-center gap-2">
            {/* Compact Kitchen Lights Pill (visible on all screen sizes, opens Lights tab) */}
            <button
              id="header-kitchen-lights-btn"
              type="button"
              onClick={() => openSettings('lights')}
              title={`${smartLightsStatus.room_name} Lights (${smartLightsStatus.active_phase}) — Click to configure`}
              className="flex items-center gap-1.5 rounded bg-[#141820] border border-white/[0.07] px-2 py-1 font-mono-tech text-[10px] text-[#cfd5de] hover:border-[#10b981]/50 transition-colors"
            >
              <Lightbulb
                className="h-3 w-3 transition-colors duration-300"
                style={{
                  color: smartLightsStatus.current.on ? smartLightsStatus.current.hex : '#64748b',
                }}
              />
              <span className="hidden lg:inline">{smartLightsStatus.room_name}</span>
              <span className="text-[#8e96a4]">
                {smartLightsStatus.current.on ? `${smartLightsStatus.current.brightness_pct}%` : 'OFF'}
              </span>
            </button>

            {/* Hybrid Runtime / WebSocket Link Indicator (opens Settings) */}
            <button
              id="connection-status-btn"
              type="button"
              onClick={() => openSettings('runtime')}
              title="Configure Browser Gemini Key or Render/Local Backend URL"
              className="hidden sm:flex items-center gap-1.5 rounded bg-[#141820] border border-white/[0.07] px-2.5 py-1 font-mono-tech text-[10px] text-[#949da9] hover:border-[#d8a657]/45 hover:text-[#eceff3] transition-colors"
            >
              <span className={`h-1.5 w-1.5 rounded-full ${linkDotColor}`} />
              {linkBadgeText}
            </button>

            {/* Speech Speed Selector (default 1.65x; cycles 1.5x / 1.65x / 1.75x / 1.25x / 1.0x) */}
            <button
              id="speech-rate-toggle"
              type="button"
              onClick={cycleSpeechRate}
              title="Adjust Zephaniah's speaking speed (1.5x / 1.65x / 1.75x / 1.25x / 1.0x)"
              className="inline-flex items-center rounded bg-[#141820] border border-white/[0.07] px-2 py-1 font-mono-tech text-[10px] text-[#cfd5de] hover:border-[#d8a657]/45 transition-colors"
            >
              {speechRate}x
            </button>

            {/* Listening Cue Selector */}
            <button
              id="wake-cue-toggle"
              type="button"
              onClick={cycleWakeCue}
              title="Switch listening acknowledgment cue (Chirp + Voice / Chirp / Voice)"
              className="hidden md:inline-flex items-center rounded bg-[#141820] border border-white/[0.07] px-2.5 py-1 font-mono-tech text-[10px] text-[#cfd5de] hover:border-[#d8a657]/45 transition-colors"
            >
              {wakeCueLabel}
            </button>

            {/* Deep Work Shield Toggle */}
            <button
              id="deep-work-toggle"
              type="button"
              onClick={() => toggleDeepWork(!deepWorkMode)}
              className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 font-mono-tech text-[10px] uppercase tracking-wider border transition-colors ${
                deepWorkMode
                  ? 'bg-[#d8a657]/16 border-[#d8a657]/40 text-[#e5b86c]'
                  : 'bg-[#141820] border-white/[0.07] text-[#8e96a4] hover:text-[#eceff3]'
              }`}
            >
              {deepWorkMode ? (
                <ShieldCheck className="h-3.5 w-3.5" />
              ) : (
                <ShieldOff className="h-3.5 w-3.5" />
              )}
              <span className="hidden sm:inline">Deep Work</span>
            </button>

            {/* Connection & AI Settings Button */}
            <button
              id="settings-toggle-btn"
              type="button"
              onClick={() => openSettings('runtime')}
              title="Connection, AI & Kitchen Lights Settings"
              className="flex h-7 w-7 items-center justify-center rounded bg-[#141820] border border-white/[0.07] text-[#949da9] hover:border-[#d8a657]/45 hover:text-[#eceff3] transition-colors"
            >
              <Settings className="h-3.5 w-3.5" />
            </button>

            {/* Inspector Drawer Toggle */}
            <button
              id="inspector-toggle-btn"
              type="button"
              onClick={() => setInspectorOpen((v) => !v)}
              title="Toggle Memory, Daemons & Guardrails Inspector"
              className="flex h-7 w-7 items-center justify-center rounded bg-[#141820] border border-white/[0.07] text-[#949da9] hover:text-[#eceff3] transition-colors"
            >
              {inspectorOpen ? (
                <PanelRightClose className="h-3.5 w-3.5" />
              ) : (
                <PanelRightOpen className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
        </header>

        {/* Main HUD Workspace */}
        <div className="relative flex flex-1 min-h-0 overflow-hidden">
          {/* Left Acoustic, Smart Lights & Telemetry Column */}
          <section className="hidden md:flex w-[256px] shrink-0 flex-col justify-between gap-3 border-r border-white/[0.08] bg-[#0d1015]/80 p-3.5 overflow-y-auto">
            <div className="space-y-3">
              <OrbVisualizer
                state={assistantState}
                audioLevel={audioLevel}
                micActive={micActive}
                wakewordName={health?.wake_word.wakeword_name || 'Zephaniah'}
                onOrbClick={handleOrbClick}
              />

              <KitchenLightsCard
                status={smartLightsStatus}
                onPreviewPhase={previewSmartLightPhase}
                onRestore={restoreSmartLights}
                onOpenSettings={() => openSettings('lights')}
              />
            </div>

            {/* Compact Working Context Telemetry Readout */}
            <div className="space-y-2 border-t border-white/[0.08] pt-3">
              <div className="flex items-center justify-between text-xs">
                <span className="text-[#8e96a4]">Projects</span>
                <span className="font-mono-tech text-[#eceff3]">{projectCount}</span>
              </div>
              <div className="flex items-center justify-between text-xs">
                <span className="text-[#8e96a4]">Episodic Index</span>
                <span className="font-mono-tech text-[#eceff3]">{episodeCount}</span>
              </div>
              <div className="flex items-center justify-between text-xs">
                <span className="text-[#8e96a4]">Registered Tools</span>
                <span className="font-mono-tech text-[#eceff3]">
                  {health?.tools_registered ?? tools.length}
                </span>
              </div>
              <div className="flex items-center justify-between text-xs">
                <span className="text-[#8e96a4]">Pending Tier 3</span>
                <span
                  className={`font-mono-tech ${
                    pendingApprovals.length > 0 ? 'text-[#d96b52]' : 'text-[#5fa6a2]'
                  }`}
                >
                  {pendingApprovals.length}
                </span>
              </div>
              <div className="flex items-center justify-between text-xs">
                <span className="text-[#8e96a4]">Storage</span>
                <span className="font-mono-tech uppercase text-[#949da9]">
                  {health?.memory.active_backend || (effectiveMode === 'browser' ? 'browser' : 'sqlite')}
                </span>
              </div>
            </div>
          </section>

          {/* Center Dialogue, Tool Feed & Command Bar */}
          <section className="flex flex-1 flex-col min-w-0 p-4">
            <ActionFeed
              events={events}
              pendingApprovals={pendingApprovals}
              onResolveApproval={resolveApproval}
              onQuickPrompt={(cmd) => void sendCommand(cmd)}
            />
            <CommandBar
              busy={busy}
              micActive={micActive}
              voiceNeedsGesture={voiceNeedsGesture}
              onSend={sendCommand}
              onToggleMic={toggleBrowserMic}
              onTriggerWakeWord={() => triggerWakeWord(true)}
            />
          </section>

          {/* Right Slide-in Memory, Daemons & Guardrails Inspector */}
          {inspectorOpen && (
            <>
              <div className="hidden lg:block w-[330px] shrink-0 h-full">
                <KnowledgePanel
                  memory={memory}
                  daemons={health?.daemons.jobs ?? []}
                  tools={tools}
                  onRunDaemon={runDaemonNow}
                  onSearchMemory={searchMemory}
                />
              </div>
              <div
                className="lg:hidden absolute inset-0 z-30 flex justify-end bg-black/60 backdrop-blur-[2px]"
                onClick={(e) => {
                  if (e.target === e.currentTarget) setInspectorOpen(false);
                }}
              >
                <div className="w-[310px] max-w-[88vw] h-full shadow-2xl">
                  <KnowledgePanel
                    memory={memory}
                    daemons={health?.daemons.jobs ?? []}
                    tools={tools}
                    onRunDaemon={runDaemonNow}
                    onSearchMemory={searchMemory}
                  />
                </div>
              </div>
            </>
          )}
        </div>
      </main>

      <SettingsModal
        open={settingsOpen}
        initialTab={settingsTab}
        config={connectionConfig}
        effectiveMode={effectiveMode}
        connected={connected}
        smartLightsStatus={smartLightsStatus}
        onClose={() => setSettingsOpen(false)}
        onSave={updateConnectionConfig}
        onSaveSmartLights={updateSmartLightsConfig}
        onDiscoverSmartLights={discoverSmartLights}
        onPreviewLightPhase={previewSmartLightPhase}
        onRestoreLights={restoreSmartLights}
        onGetGoogleHomeAuthUrl={getGoogleHomeAuthUrl}
        onResetBrowserMemory={resetBrowserMemory}
      />
    </div>
  );
}

export default App;
