import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type {
  AssistantState,
  HealthResponse,
  HudEvent,
  MemoryOverview,
  PendingApproval,
  ToolSpecManifest,
} from '../types';
import { BrowserZephaniahEngine, type BrowserSnapshot } from '../lib/browserEngine';
import {
  buildApiUrl,
  buildWsUrl,
  type ConnectionConfig,
  type EffectiveRuntimeMode,
  loadConnectionConfig,
  resolveEffectiveMode,
  saveConnectionConfig,
} from '../lib/connectionConfig';

export type WakeCueMode = 'both' | 'chirp' | 'voice';

const MAX_FEED_EVENTS = 120;
const FOLLOW_UP_WINDOW_MS = 10_000;
const WAKE_ACK_PHRASES = ['Hm?', 'Listening.', 'Yes?', 'Go ahead.'];
const WAKE_ALIASES = [
  'zephaniah',
  'zefaniah',
  'zephania',
  'sephaniah',
  'sephania',
  'stephania',
  'zephyr',
  'zefanya',
  'zeph',
];

function splitIntoCompleteSentences(text: string): string[] {
  const cleaned = text
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[`*_#]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!cleaned) return [];
  const matches = cleaned.match(/[^.!?]+(?:[.!?]+(?:\s+|$)|$)/g);
  return (matches || [cleaned]).map((s) => s.trim()).filter(Boolean);
}

export function useZephaniahSocket() {
  const [connectionConfig, setConnectionConfig] = useState<ConnectionConfig>(() =>
    loadConnectionConfig()
  );
  const effectiveMode: EffectiveRuntimeMode = useMemo(
    () => resolveEffectiveMode(connectionConfig),
    [connectionConfig]
  );

  const [connected, setConnected] = useState(false);
  const [assistantState, setAssistantState] = useState<AssistantState>('standby');
  const [audioLevel, setAudioLevel] = useState(0);
  const [deepWorkMode, setDeepWorkMode] = useState(false);
  const [events, setEvents] = useState<HudEvent[]>([]);
  const [pendingApprovals, setPendingApprovals] = useState<PendingApproval[]>([]);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [memory, setMemory] = useState<MemoryOverview | null>(null);
  const [tools, setTools] = useState<ToolSpecManifest[]>([]);
  const [busy, setBusy] = useState(false);

  // Hands-free always-on voice state
  const [micActive, setMicActive] = useState(false);
  const [voiceNeedsGesture, setVoiceNeedsGesture] = useState(false);
  const [wakeCueMode, setWakeCueMode] = useState<WakeCueMode>('both');

  const browserEngineRef = useRef<BrowserZephaniahEngine | null>(null);
  const getBrowserEngine = useCallback(() => {
    if (!browserEngineRef.current) {
      browserEngineRef.current = new BrowserZephaniahEngine();
    }
    return browserEngineRef.current;
  }, []);

  const connectionConfigRef = useRef<ConnectionConfig>(connectionConfig);
  const effectiveModeRef = useRef<EffectiveRuntimeMode>(effectiveMode);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);
  const micRafRef = useRef<number | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const chimeCtxRef = useRef<AudioContext | null>(null);
  const recognitionRef = useRef<any>(null);

  const micActiveRef = useRef<boolean>(false);
  const userMutedRef = useRef<boolean>(false);
  const isSpeakingRef = useRef<boolean>(false);
  const awakeForCommandRef = useRef<boolean>(false);
  const followUpTimerRef = useRef<number | null>(null);
  const utterancesRef = useRef<SpeechSynthesisUtterance[]>([]);
  const wakeAckIndexRef = useRef<number>(0);
  const wakeCueModeRef = useRef<WakeCueMode>('both');
  const pendingApprovalsRef = useRef<PendingApproval[]>([]);

  useEffect(() => {
    connectionConfigRef.current = connectionConfig;
    effectiveModeRef.current = effectiveMode;
  }, [connectionConfig, effectiveMode]);

  useEffect(() => {
    micActiveRef.current = micActive;
  }, [micActive]);

  useEffect(() => {
    wakeCueModeRef.current = wakeCueMode;
  }, [wakeCueMode]);

  useEffect(() => {
    pendingApprovalsRef.current = pendingApprovals;
  }, [pendingApprovals]);

  // ------------------------------------------------------------------
  // Crisp Web Audio Listening Chirp (D5 -> A5 soft harmonic chime)
  // ------------------------------------------------------------------
  const playListeningChirp = useCallback(() => {
    try {
      const AC =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      if (!AC) return;
      if (!chimeCtxRef.current || chimeCtxRef.current.state === 'closed') {
        chimeCtxRef.current = new AC();
      }
      const ctx = chimeCtxRef.current;
      if (ctx.state === 'suspended') {
        void ctx.resume();
      }
      const now = ctx.currentTime;

      const playTone = (freq: number, startOffset: number, duration: number, peakGain: number) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, now + startOffset);
        gain.gain.setValueAtTime(0.0001, now + startOffset);
        gain.gain.exponentialRampToValueAtTime(peakGain, now + startOffset + 0.018);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + startOffset + duration);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + startOffset);
        osc.stop(now + startOffset + duration + 0.02);
      };

      playTone(587.33, 0.0, 0.14, 0.09); // D5
      playTone(880.0, 0.075, 0.2, 0.11); // A5
    } catch {
      // Audio playback blocked before user gesture
    }
  }, []);

  const openFollowUpWindow = useCallback(() => {
    awakeForCommandRef.current = true;
    setAssistantState('listening');
    if (followUpTimerRef.current) window.clearTimeout(followUpTimerRef.current);
    followUpTimerRef.current = window.setTimeout(() => {
      awakeForCommandRef.current = false;
      if (!isSpeakingRef.current && pendingApprovalsRef.current.length === 0) {
        setAssistantState('standby');
      }
    }, FOLLOW_UP_WINDOW_MS);
  }, []);

  // ------------------------------------------------------------------
  // Full-Sentence Sequential TTS (Never Cuts Off Mid-Sentence)
  // ------------------------------------------------------------------
  const selectCalmVoice = useCallback((): SpeechSynthesisVoice | null => {
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) return null;
    const voices = window.speechSynthesis.getVoices();
    if (!voices.length) return null;
    return (
      voices.find((v) =>
        /daniel|george|guy|ryan|google uk english male|microsoft guy|microsoft aria/i.test(v.name)
      ) ||
      voices.find((v) => /^en/i.test(v.lang)) ||
      voices[0]
    );
  }, []);

  const speakFullText = useCallback(
    (text: string, options?: { openFollowUpAfter?: boolean; onFinished?: () => void }) => {
      if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
        options?.onFinished?.();
        return;
      }

      const sentences = splitIntoCompleteSentences(text);
      if (sentences.length === 0) {
        options?.onFinished?.();
        return;
      }

      // Pause speech recognition briefly while speaking so speaker output never self-cancels TTS
      isSpeakingRef.current = true;
      setAssistantState('speaking');
      try {
        recognitionRef.current?.stop();
      } catch {
        // ignore
      }

      // Only cancel prior speech when starting a fresh reply (never from mic self-echo)
      window.speechSynthesis.cancel();
      utterancesRef.current = [];

      const voice = selectCalmVoice();
      let idx = 0;

      const finishAll = () => {
        utterancesRef.current = [];
        // 300ms acoustic tail buffer before re-enabling mic capture so room echo decays
        window.setTimeout(() => {
          isSpeakingRef.current = false;
          if (micActiveRef.current && !userMutedRef.current && recognitionRef.current) {
            try {
              recognitionRef.current.start();
            } catch {
              // already running
            }
          }
          if (options?.openFollowUpAfter && micActiveRef.current && !userMutedRef.current) {
            openFollowUpWindow();
          } else if (pendingApprovalsRef.current.length > 0) {
            setAssistantState('awaiting_approval');
          } else {
            setAssistantState('standby');
          }
          options?.onFinished?.();
        }, 300);
      };

      const speakNext = () => {
        if (idx >= sentences.length) {
          finishAll();
          return;
        }
        const sentence = sentences[idx++];
        const utter = new SpeechSynthesisUtterance(sentence);
        utter.rate = 1.0;
        utter.pitch = 0.96;
        if (voice) utter.voice = voice;

        // Keep strong ref to prevent Chrome GC bug from dropping `onend` mid-sentence
        utterancesRef.current.push(utter);

        utter.onend = () => {
          speakNext();
        };
        utter.onerror = (err) => {
          // If interrupted externally, end cleanly; otherwise finish remaining sentences
          if (err.error === 'canceled' || err.error === 'interrupted') {
            isSpeakingRef.current = false;
            utterancesRef.current = [];
            return;
          }
          speakNext();
        };

        window.speechSynthesis.speak(utter);
      };

      speakNext();
    },
    [openFollowUpWindow, selectCalmVoice]
  );

  const playWakeListeningCue = useCallback(
    (includeSpokenAck: boolean) => {
      const mode = wakeCueModeRef.current;
      if (mode === 'chirp' || mode === 'both') {
        playListeningChirp();
      }
      if (includeSpokenAck && (mode === 'voice' || mode === 'both')) {
        const phrase = WAKE_ACK_PHRASES[wakeAckIndexRef.current % WAKE_ACK_PHRASES.length];
        wakeAckIndexRef.current += 1;
        speakFullText(phrase, { openFollowUpAfter: true });
      } else {
        openFollowUpWindow();
      }
    },
    [openFollowUpWindow, playListeningChirp, speakFullText]
  );

  const stopSpeechOutput = useCallback(() => {
    isSpeakingRef.current = false;
    utterancesRef.current = [];
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
  }, []);

  // ------------------------------------------------------------------
  // Hybrid State Sync (Browser Standalone OS + Remote/Local Backend)
  // ------------------------------------------------------------------
  const applySnapshot = useCallback(
    (snap: { health?: HealthResponse; memory?: MemoryOverview; tools?: ToolSpecManifest[] }) => {
      if (snap.health) {
        setHealth(snap.health);
        if (!isSpeakingRef.current && !awakeForCommandRef.current) {
          setAssistantState(snap.health.live_session.assistant_state);
        }
        setDeepWorkMode(snap.health.memory.working_context.deep_work_mode);
        setPendingApprovals(snap.health.pending_approvals || []);
      }
      if (snap.memory) {
        setMemory(snap.memory);
      }
      if (snap.tools) {
        setTools(snap.tools);
      }
    },
    []
  );

  const applyBrowserSnapshot = useCallback(
    (snap: BrowserSnapshot) => {
      applySnapshot({ health: snap.health, memory: snap.memory, tools: snap.tools });
      setEvents(snap.events.slice(-MAX_FEED_EVENTS));
      setPendingApprovals(snap.pendingApprovals);
    },
    [applySnapshot]
  );

  const sendWs = useCallback((type: string, payload: Record<string, unknown> = {}): boolean => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type, payload }));
      return true;
    }
    return false;
  }, []);

  const refreshState = useCallback(async () => {
    if (effectiveModeRef.current === 'browser') {
      const snap = getBrowserEngine().getSnapshot(connectionConfigRef.current);
      applyBrowserSnapshot(snap);
      return;
    }

    if (sendWs('refresh_state')) {
      return;
    }
    const base = connectionConfigRef.current.backendUrl;
    try {
      const [healthRes, memRes, toolsRes] = await Promise.all([
        fetch(buildApiUrl(base, '/api/health')),
        fetch(buildApiUrl(base, '/api/memory/overview')),
        fetch(buildApiUrl(base, '/api/tools')),
      ]);
      const h = healthRes.ok ? ((await healthRes.json()) as HealthResponse) : undefined;
      const m = memRes.ok ? ((await memRes.json()) as MemoryOverview) : undefined;
      const t = toolsRes.ok ? ((await toolsRes.json()).tools as ToolSpecManifest[]) : undefined;
      applySnapshot({ health: h, memory: m, tools: t });
    } catch {
      // Backend may still be booting; reconnect loop will sync
    }
  }, [applyBrowserSnapshot, applySnapshot, getBrowserEngine, sendWs]);

  const updateConnectionConfig = useCallback(
    (next: ConnectionConfig) => {
      const saved = saveConnectionConfig(next);
      connectionConfigRef.current = saved;
      effectiveModeRef.current = resolveEffectiveMode(saved);
      setConnectionConfig(saved);
    },
    []
  );

  const resetBrowserMemory = useCallback(() => {
    const engine = getBrowserEngine();
    engine.reset();
    if (effectiveModeRef.current === 'browser') {
      applyBrowserSnapshot(engine.getSnapshot(connectionConfigRef.current));
    }
  }, [applyBrowserSnapshot, getBrowserEngine]);

  const ingestEvent = useCallback(
    (ev: HudEvent) => {
      if (ev.type === 'state_snapshot') {
        applySnapshot(
          ev.payload as {
            health?: HealthResponse;
            memory?: MemoryOverview;
            tools?: ToolSpecManifest[];
          }
        );
        setBusy(false);
        return;
      }

      if (ev.type === 'history_sync') {
        const list = (ev.payload?.events as HudEvent[]) || [];
        const visible = list.filter((item) =>
          [
            'transcript',
            'tool_completed',
            'tool_blocked',
            'approval_required',
            'approval_resolved',
            'daemon_alert',
            'wake_word_detected',
            'barge_in',
            'workspace_file_event',
          ].includes(item.type)
        );
        setEvents(visible.slice(-MAX_FEED_EVENTS));
        return;
      }

      if (ev.type === 'audio_level') {
        setAudioLevel(Number(ev.payload?.level ?? 0));
        return;
      }

      if (ev.type === 'state_change') {
        const next = ev.payload?.state as AssistantState | undefined;
        if (next && !isSpeakingRef.current) setAssistantState(next);
        return;
      }

      if (ev.type === 'deep_work_changed') {
        setDeepWorkMode(Boolean(ev.payload?.enabled));
        return;
      }

      if (ev.type === 'approval_required') {
        const approval = ev.payload as unknown as PendingApproval;
        setPendingApprovals((prev) => {
          const exists = prev.some((p) => p.approval_id === approval.approval_id);
          return exists ? prev : [approval, ...prev];
        });
      }

      if (ev.type === 'approval_resolved') {
        const resolvedId = String(ev.payload?.approval_id || '');
        setPendingApprovals((prev) => prev.filter((p) => p.approval_id !== resolvedId));
      }

      if (ev.type === 'memory_updated' || ev.type === 'daemon_alert') {
        void refreshState();
      }

      if (
        [
          'transcript',
          'tool_completed',
          'tool_blocked',
          'approval_required',
          'approval_resolved',
          'daemon_alert',
          'wake_word_detected',
          'barge_in',
          'workspace_file_event',
        ].includes(ev.type)
      ) {
        if (
          ev.type === 'transcript' &&
          ev.payload?.role === 'assistant' &&
          !userMutedRef.current
        ) {
          const spoken = String(ev.payload?.content || '');
          if (spoken) {
            speakFullText(spoken, { openFollowUpAfter: micActiveRef.current });
          }
        }
        setEvents((prev) => {
          if (prev.some((item) => item.id === ev.id)) return prev;
          return [...prev, ev].slice(-MAX_FEED_EVENTS);
        });
      }
    },
    [applySnapshot, refreshState, speakFullText]
  );

  useEffect(() => {
    let unmounted = false;
    let initTimer: number | null = null;

    if (effectiveMode === 'browser') {
      if (reconnectTimerRef.current) window.clearTimeout(reconnectTimerRef.current);
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.close();
        wsRef.current = null;
      }
      initTimer = window.setTimeout(() => {
        if (unmounted) return;
        setConnected(true);
        applyBrowserSnapshot(getBrowserEngine().getSnapshot(connectionConfig));
      }, 0);
      return () => {
        unmounted = true;
        if (initTimer) window.clearTimeout(initTimer);
      };
    }

    const connect = () => {
      if (unmounted) return;
      setConnected(false);
      let url = '';
      try {
        url = buildWsUrl(connectionConfig.backendUrl);
      } catch {
        setConnected(false);
        return;
      }
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => {
        if (!unmounted) setConnected(true);
      };

      ws.onmessage = (evt) => {
        try {
          const parsed: HudEvent = JSON.parse(evt.data);
          ingestEvent(parsed);
        } catch {
          // ignore malformed frames
        }
      };

      ws.onclose = () => {
        setConnected(false);
        if (!unmounted) {
          reconnectTimerRef.current = window.setTimeout(connect, 2500);
        }
      };

      ws.onerror = () => {
        ws.close();
      };
    };

    initTimer = window.setTimeout(() => {
      connect();
      void refreshState();
    }, 25);

    return () => {
      unmounted = true;
      if (initTimer) window.clearTimeout(initTimer);
      if (reconnectTimerRef.current) window.clearTimeout(reconnectTimerRef.current);
      if (wsRef.current) {
        wsRef.current.onclose = null;
        if (
          wsRef.current.readyState === WebSocket.OPEN ||
          wsRef.current.readyState === WebSocket.CONNECTING
        ) {
          wsRef.current.close();
        }
      }
      wsRef.current = null;
    };
  }, [
    applyBrowserSnapshot,
    connectionConfig,
    effectiveMode,
    getBrowserEngine,
    ingestEvent,
    refreshState,
  ]);

  const sendCommand = useCallback(
    async (text: string, options?: { imageBase64?: string; preferDeepReasoning?: boolean }) => {
      if (!text.trim() && !options?.imageBase64) return;
      setBusy(true);

      if (effectiveModeRef.current === 'browser') {
        setAssistantState('reasoning');
        try {
          const out = await getBrowserEngine().handleCommand(
            text,
            options,
            connectionConfigRef.current
          );
          if (out.resolvedModel) {
            const cur = connectionConfigRef.current;
            const field =
              out.resolvedModel.slot === 'reasoning'
                ? 'resolvedReasoningModel'
                : 'resolvedLiveModel';
            if (cur[field] !== out.resolvedModel.model) {
              const updated = saveConnectionConfig({
                ...cur,
                [field]: out.resolvedModel.model,
              });
              connectionConfigRef.current = updated;
              setConnectionConfig(updated);
            }
          }
          applyBrowserSnapshot(out.snapshot);
          if (out.spokenText && !userMutedRef.current) {
            speakFullText(out.spokenText, { openFollowUpAfter: micActiveRef.current });
          } else {
            setAssistantState(out.assistantState);
          }
        } finally {
          setBusy(false);
        }
        return;
      }

      if (
        sendWs('command', {
          text,
          source: 'hud',
          image_base64: options?.imageBase64 ?? null,
          prefer_deep_reasoning: Boolean(options?.preferDeepReasoning),
        })
      ) {
        window.setTimeout(() => setBusy(false), 3000);
        return;
      }

      const base = connectionConfigRef.current.backendUrl;
      try {
        const res = await fetch(buildApiUrl(base, '/api/command'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            text,
            source: 'hud',
            image_base64: options?.imageBase64 ?? null,
            prefer_deep_reasoning: Boolean(options?.preferDeepReasoning),
          }),
        });
        if (res.ok) {
          const data = await res.json();
          if (Array.isArray(data.pending_approvals)) {
            setPendingApprovals(data.pending_approvals);
          }
          await refreshState();
        }
      } finally {
        setBusy(false);
      }
    },
    [applyBrowserSnapshot, getBrowserEngine, refreshState, sendWs, speakFullText]
  );

  const resolveApproval = useCallback(
    async (approvalId: string, approved: boolean) => {
      setPendingApprovals((prev) => prev.filter((p) => p.approval_id !== approvalId));

      if (effectiveModeRef.current === 'browser') {
        const out = getBrowserEngine().resolveApproval(
          approvalId,
          approved,
          'hud',
          connectionConfigRef.current
        );
        applyBrowserSnapshot(out.snapshot);
        if (out.spokenText && !userMutedRef.current) {
          speakFullText(out.spokenText, { openFollowUpAfter: micActiveRef.current });
        } else {
          setAssistantState(out.assistantState);
        }
        return;
      }

      if (sendWs('approval_decision', { approval_id: approvalId, approved })) {
        return;
      }
      const base = connectionConfigRef.current.backendUrl;
      const res = await fetch(buildApiUrl(base, `/api/approvals/${approvalId}/resolve`), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approved, resolved_by: 'hud' }),
      });
      if (res.ok) {
        await refreshState();
      }
    },
    [applyBrowserSnapshot, getBrowserEngine, refreshState, sendWs, speakFullText]
  );

  const toggleDeepWork = useCallback(
    async (enabled: boolean) => {
      setDeepWorkMode(enabled);
      if (effectiveModeRef.current === 'browser') {
        const snap = getBrowserEngine().toggleDeepWork(enabled, connectionConfigRef.current);
        applyBrowserSnapshot(snap);
        return;
      }
      const label = enabled ? 'Focused Engineering' : '';
      if (sendWs('deep_work', { enabled, label })) {
        return;
      }
      const base = connectionConfigRef.current.backendUrl;
      await fetch(buildApiUrl(base, '/api/deep-work'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled, label }),
      });
      await refreshState();
    },
    [applyBrowserSnapshot, getBrowserEngine, refreshState, sendWs]
  );

  const triggerWakeWord = useCallback(
    async (withSpokenAck = true) => {
      playWakeListeningCue(withSpokenAck);
      if (effectiveModeRef.current === 'browser') return;
      if (sendWs('wake_word')) return;
      const base = connectionConfigRef.current.backendUrl;
      await fetch(buildApiUrl(base, '/api/wakeword/trigger'), { method: 'POST' }).catch(() => {});
    },
    [playWakeListeningCue, sendWs]
  );

  const triggerBargeIn = useCallback(async () => {
    stopSpeechOutput();
    playListeningChirp();
    openFollowUpWindow();
    if (effectiveModeRef.current === 'browser') return;
    if (sendWs('barge_in')) return;
    const base = connectionConfigRef.current.backendUrl;
    await fetch(buildApiUrl(base, '/api/wakeword/barge-in'), { method: 'POST' }).catch(() => {});
  }, [openFollowUpWindow, playListeningChirp, sendWs, stopSpeechOutput]);

  const runDaemonNow = useCallback(
    async (jobId: string) => {
      if (effectiveModeRef.current === 'browser') {
        const out = getBrowserEngine().runDaemonNow(jobId, connectionConfigRef.current);
        applyBrowserSnapshot(out.snapshot);
        return;
      }
      if (sendWs('run_daemon', { job_id: jobId })) return;
      const base = connectionConfigRef.current.backendUrl;
      await fetch(buildApiUrl(base, `/api/daemons/${jobId}/run`), { method: 'POST' });
      await refreshState();
    },
    [applyBrowserSnapshot, getBrowserEngine, refreshState, sendWs]
  );

  const searchMemory = useCallback(
    async (query: string) => {
      if (!query.trim()) return null;
      if (effectiveModeRef.current === 'browser') {
        return getBrowserEngine().searchMemory(query);
      }
      const base = connectionConfigRef.current.backendUrl;
      const res = await fetch(
        buildApiUrl(base, `/api/memory/search?q=${encodeURIComponent(query)}`)
      );
      if (!res.ok) return null;
      const data = await res.json();
      return data.result ?? null;
    },
    [getBrowserEngine]
  );

  // ------------------------------------------------------------------
  // Always-On Hands-Free Voice Listener (Zero Manual Toggle Needed)
  // ------------------------------------------------------------------
  const startHandsFreeVoice = useCallback(async (): Promise<boolean> => {
    if (micActiveRef.current || userMutedRef.current) return true;

    const startSpeechRecognition = () => {
      const w = window as unknown as {
        SpeechRecognition?: new () => any;
        webkitSpeechRecognition?: new () => any;
      };
      const Ctor = w.SpeechRecognition || w.webkitSpeechRecognition;
      if (!Ctor || recognitionRef.current) return;

      const rec = new Ctor();
      rec.continuous = true;
      rec.interimResults = false;
      rec.lang = 'en-US';

      rec.onresult = (event: any) => {
        // Ignore microphone input while Zephaniah is speaking so sentences finish completely
        if (isSpeakingRef.current) return;

        const last = event.results[event.results.length - 1];
        if (!last || !last.isFinal) return;
        const transcript = String(last[0]?.transcript || '').trim();
        if (!transcript) return;
        const lower = transcript.toLowerCase();

        // Voice confirmation shortcut for active Tier 3 approval gate
        if (
          pendingApprovalsRef.current.length > 0 &&
          /^(confirm|approve|proceed|authorize|abort|deny|cancel)\b/i.test(lower)
        ) {
          playListeningChirp();
          void sendCommand(transcript);
          return;
        }

        // Check wake word ("Zephaniah" or phonetic match)
        const matchedAlias = WAKE_ALIASES.find((alias) => lower.includes(alias));
        if (matchedAlias) {
          const idx = lower.indexOf(matchedAlias);
          const trailing = transcript
            .slice(idx + matchedAlias.length)
            .replace(/^[\s,.:;!?-]+/, '')
            .trim();
          if (trailing) {
            awakeForCommandRef.current = false;
            playListeningChirp();
            void sendWs('wake_word');
            void sendCommand(trailing);
          } else {
            void triggerWakeWord(true);
          }
          return;
        }

        // Active follow-up window after wake word or after Zephaniah finishes speaking
        if (awakeForCommandRef.current) {
          if (followUpTimerRef.current) window.clearTimeout(followUpTimerRef.current);
          awakeForCommandRef.current = false;
          playListeningChirp();
          void sendCommand(transcript);
        }
      };

      rec.onend = () => {
        // Auto-restart continuous listening whenever not muted and not actively speaking
        if (recognitionRef.current === rec && micActiveRef.current && !userMutedRef.current && !isSpeakingRef.current) {
          window.setTimeout(() => {
            if (recognitionRef.current === rec && micActiveRef.current && !isSpeakingRef.current) {
              try {
                rec.start();
              } catch {
                // ignore restart race
              }
            }
          }, 250);
        }
      };

      try {
        rec.start();
        recognitionRef.current = rec;
      } catch {
        // Requires user gesture or unsupported browser
      }
    };

    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        setVoiceNeedsGesture(false);
        return false;
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const AudioContextCtor =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioContextCtor();
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);

      micStreamRef.current = stream;
      audioCtxRef.current = ctx;
      micActiveRef.current = true;
      setMicActive(true);
      setVoiceNeedsGesture(false);
      startSpeechRecognition();

      const buffer = new Uint8Array(analyser.frequencyBinCount);
      const loop = () => {
        analyser.getByteTimeDomainData(buffer);
        let sum = 0;
        for (let i = 0; i < buffer.length; i++) {
          const v = (buffer[i] - 128) / 128;
          sum += v * v;
        }
        const rms = Math.min(Math.sqrt(sum / buffer.length) * 3.2, 1);
        setAudioLevel(rms);
        micRafRef.current = requestAnimationFrame(loop);
      };
      loop();
      return true;
    } catch {
      // Browser requires a single click/keypress gesture before activating mic
      setVoiceNeedsGesture(true);
      return false;
    }
  }, [playListeningChirp, sendCommand, sendWs, triggerWakeWord]);

  const stopHandsFreeVoice = useCallback(async () => {
    if (micRafRef.current) cancelAnimationFrame(micRafRef.current);
    micStreamRef.current?.getTracks().forEach((t) => t.stop());
    micStreamRef.current = null;
    await audioCtxRef.current?.close().catch(() => {});
    audioCtxRef.current = null;
    if (recognitionRef.current) {
      try {
        recognitionRef.current.onend = null;
        recognitionRef.current.stop();
      } catch {
        // ignore
      }
      recognitionRef.current = null;
    }
    if (followUpTimerRef.current) window.clearTimeout(followUpTimerRef.current);
    awakeForCommandRef.current = false;
    stopSpeechOutput();
    micActiveRef.current = false;
    setMicActive(false);
    setAudioLevel(0);
    setAssistantState('standby');
  }, [stopSpeechOutput]);

  // Automatically arm always-on voice on load (and seamlessly on first gesture if browser defers it)
  useEffect(() => {
    let mounted = true;
    const armOnFirstGesture = () => {
      if (!mounted || userMutedRef.current || micActiveRef.current) return;
      void startHandsFreeVoice();
    };

    void startHandsFreeVoice().then((started) => {
      if (!started && mounted) {
        window.addEventListener('pointerdown', armOnFirstGesture, { once: true, passive: true });
        window.addEventListener('keydown', armOnFirstGesture, { once: true, passive: true });
      }
    });

    return () => {
      mounted = false;
      window.removeEventListener('pointerdown', armOnFirstGesture);
      window.removeEventListener('keydown', armOnFirstGesture);
      void stopHandsFreeVoice();
    };
  }, [startHandsFreeVoice, stopHandsFreeVoice]);

  const toggleBrowserMic = useCallback(async () => {
    if (micActiveRef.current) {
      userMutedRef.current = true;
      await stopHandsFreeVoice();
    } else {
      userMutedRef.current = false;
      const ok = await startHandsFreeVoice();
      if (ok) {
        playListeningChirp();
      }
    }
  }, [playListeningChirp, startHandsFreeVoice, stopHandsFreeVoice]);

  return {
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
    playListeningChirp,
    sendCommand,
    resolveApproval,
    toggleDeepWork,
    triggerWakeWord,
    triggerBargeIn,
    runDaemonNow,
    searchMemory,
    toggleBrowserMic,
    refreshState,
    connectionConfig,
    effectiveMode,
    updateConnectionConfig,
    resetBrowserMemory,
  };
}
