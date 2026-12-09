import type { HealthResponse } from '../types';
import { AUTO_MODEL_VALUE, isDeprecatedModel } from './geminiModels';

export type RuntimePreference = 'auto' | 'browser' | 'backend';
export type EffectiveRuntimeMode = 'browser' | 'backend';

export interface ConnectionConfig {
  mode: RuntimePreference;
  backendUrl: string;
  geminiApiKey: string;
  liveModel: string;
  reasoningModel: string;
  resolvedLiveModel: string;
  resolvedReasoningModel: string;
  discoveredModels: string[];
}

const STORAGE_KEY = 'zephaniah_connection_v1';

export const DEFAULT_CONNECTION_CONFIG: ConnectionConfig = {
  mode: 'auto',
  backendUrl: '',
  geminiApiKey: '',
  liveModel: AUTO_MODEL_VALUE,
  reasoningModel: AUTO_MODEL_VALUE,
  resolvedLiveModel: '',
  resolvedReasoningModel: '',
  discoveredModels: [],
};

export function isStaticHost(): boolean {
  if (typeof window === 'undefined') return false;
  const host = window.location.hostname.toLowerCase();
  return (
    host.endsWith('.github.io') ||
    host.endsWith('.pages.dev') ||
    host.endsWith('.netlify.app') ||
    host.endsWith('.vercel.app')
  );
}

export function normalizeBackendUrl(raw: string): string {
  const trimmed = raw.trim().replace(/\/+$/, '');
  if (!trimmed) return '';
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  if (/^(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d+)?(\/|$)/i.test(trimmed)) {
    return `http://${trimmed}`;
  }
  return `https://${trimmed}`;
}

function migrateModelSetting(value: string | undefined): string {
  const clean = (value ?? '').trim();
  if (!clean || isDeprecatedModel(clean)) return AUTO_MODEL_VALUE;
  return clean;
}

export function loadConnectionConfig(): ConnectionConfig {
  let saved: Partial<ConnectionConfig> = {};
  if (typeof window !== 'undefined') {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (raw) {
        saved = JSON.parse(raw) as Partial<ConnectionConfig>;
      }
    } catch {
      saved = {};
    }

    // Optional build-time default backend URL (e.g., VITE_BACKEND_URL)
    const envBackend =
      (import.meta as unknown as { env?: Record<string, string | undefined> }).env
        ?.VITE_BACKEND_URL ?? '';

    const merged: ConnectionConfig = {
      ...DEFAULT_CONNECTION_CONFIG,
      ...saved,
      backendUrl: normalizeBackendUrl(saved.backendUrl ?? envBackend),
      liveModel: migrateModelSetting(saved.liveModel),
      reasoningModel: migrateModelSetting(saved.reasoningModel),
      resolvedLiveModel: isDeprecatedModel(saved.resolvedLiveModel ?? '')
        ? ''
        : (saved.resolvedLiveModel ?? '').trim(),
      resolvedReasoningModel: isDeprecatedModel(saved.resolvedReasoningModel ?? '')
        ? ''
        : (saved.resolvedReasoningModel ?? '').trim(),
      discoveredModels: Array.isArray(saved.discoveredModels) ? saved.discoveredModels : [],
    };

    // Allow quick deep-linking via ?backend=https://zephaniah-ai-os.onrender.com
    try {
      const params = new URLSearchParams(window.location.search);
      const queryBackend = params.get('backend');
      if (queryBackend) {
        merged.backendUrl = normalizeBackendUrl(queryBackend);
        merged.mode = 'backend';
        saveConnectionConfig(merged);
        params.delete('backend');
        const cleanQuery = params.toString();
        const nextUrl =
          window.location.pathname +
          (cleanQuery ? `?${cleanQuery}` : '') +
          window.location.hash;
        window.history.replaceState({}, '', nextUrl);
      }
    } catch {
      // ignore URL parsing errors
    }

    return merged;
  }

  return { ...DEFAULT_CONNECTION_CONFIG };
}

export function saveConnectionConfig(config: ConnectionConfig): ConnectionConfig {
  const normalized: ConnectionConfig = {
    mode: config.mode,
    backendUrl: normalizeBackendUrl(config.backendUrl),
    geminiApiKey: config.geminiApiKey.trim(),
    liveModel: migrateModelSetting(config.liveModel),
    reasoningModel: migrateModelSetting(config.reasoningModel),
    resolvedLiveModel: config.geminiApiKey.trim()
      ? (config.resolvedLiveModel || '').trim()
      : '',
    resolvedReasoningModel: config.geminiApiKey.trim()
      ? (config.resolvedReasoningModel || '').trim()
      : '',
    discoveredModels: config.geminiApiKey.trim()
      ? Array.isArray(config.discoveredModels)
        ? config.discoveredModels
        : []
      : [],
  };
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(normalized));
    } catch {
      // storage quota or private mode
    }
  }
  return normalized;
}

export function resolveEffectiveMode(config: ConnectionConfig): EffectiveRuntimeMode {
  if (config.mode === 'browser') return 'browser';
  if (config.mode === 'backend') return 'backend';
  if (config.backendUrl.trim()) return 'backend';
  if (isStaticHost()) return 'browser';
  return 'backend';
}

export function getDisplayLiveModel(config: ConnectionConfig): string {
  if (config.liveModel && config.liveModel !== AUTO_MODEL_VALUE) {
    return config.liveModel;
  }
  return config.resolvedLiveModel || 'Auto · Best Gemini 4';
}

export function getDisplayReasoningModel(config: ConnectionConfig): string {
  if (config.reasoningModel && config.reasoningModel !== AUTO_MODEL_VALUE) {
    return config.reasoningModel;
  }
  return config.resolvedReasoningModel || 'Auto · Best Gemini 4';
}

export function buildApiUrl(backendUrl: string, path: string): string {
  const cleanPath = path.startsWith('/') ? path : `/${path}`;
  const base = normalizeBackendUrl(backendUrl);
  return base ? `${base}${cleanPath}` : cleanPath;
}

export function buildWsUrl(backendUrl: string): string {
  const base = normalizeBackendUrl(backendUrl);
  if (base) {
    const parsed = new URL(base);
    const protocol = parsed.protocol === 'https:' ? 'wss:' : 'ws:';
    const basePath = parsed.pathname.replace(/\/+$/, '');
    return `${protocol}//${parsed.host}${basePath}/ws/hud`;
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}/ws/hud`;
}

export interface ConnectionTestResult {
  ok: boolean;
  latencyMs: number;
  health?: HealthResponse;
  error?: string;
}

export async function testBackendConnection(backendUrl: string): Promise<ConnectionTestResult> {
  const start = performance.now();
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 8000);
  try {
    const url = buildApiUrl(backendUrl, '/api/health');
    const res = await fetch(url, { signal: controller.signal });
    const latencyMs = Math.round(performance.now() - start);
    if (!res.ok) {
      return { ok: false, latencyMs, error: `HTTP ${res.status} ${res.statusText}` };
    }
    const health = (await res.json()) as HealthResponse;
    if (health?.assistant !== 'Zephaniah') {
      return { ok: false, latencyMs, error: 'Endpoint did not return a Zephaniah health payload.' };
    }
    return { ok: true, latencyMs, health };
  } catch (err) {
    const latencyMs = Math.round(performance.now() - start);
    const msg =
      err instanceof Error
        ? err.name === 'AbortError'
          ? 'Timed out after 8s (if using Render free tier, wait ~30s for cold start and retry).'
          : err.message
        : 'Could not reach backend.';
    return { ok: false, latencyMs, error: msg };
  } finally {
    window.clearTimeout(timeout);
  }
}
