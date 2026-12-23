import type { AssistantState } from '../types';

export type SmartLightProvider =
  | 'simulator'
  | 'aidot'
  | 'google_home_mcp'
  | 'home_assistant'
  | 'philips_hue'
  | 'govee'
  | 'lifx'
  | 'wiz'
  | 'webhook';

export type LightingPhase = 'idle' | 'wake_word' | 'responding' | 'standby';

export interface LightSceneConfig {
  label: string;
  hex: string;
  brightness_pct: number;
  pulse_hex?: string | null;
  pulse_period_seconds?: number;
  rgb?: number[];
  hue?: number;
  saturation?: number;
}

export interface BulbStateSnapshot {
  on: boolean;
  brightness_pct: number;
  hex: string;
  rgb: number[];
  color_temp_k: number | null;
  color_mode: string;
}

export interface SmartLightsConfig {
  enabled: boolean;
  provider: SmartLightProvider;
  room_name: string;
  idle_timeout_seconds: number;
  restore_on_mute: boolean;
  transition_seconds: number;
  scenes: {
    wake_word: LightSceneConfig;
    responding: LightSceneConfig;
    standby: LightSceneConfig;
  };
  simulator_baseline: BulbStateSnapshot;
  aidot: {
    username: string;
    password: string;
    country_code: string;
    transport: 'cloud' | 'auto' | 'lan';
    device_ids: string[];
    access_token?: string;
    refresh_token?: string;
    user_id?: string;
    region?: string;
    device_metadata?: Record<string, unknown>;
  };
  google_home_mcp: {
    endpoint_url: string;
    client_id: string;
    client_secret: string;
    access_token: string;
    refresh_token: string;
    structure_id: string;
    device_ids: string[];
    device_metadata?: Record<string, unknown>;
    token_expires_at?: number;
  };
  home_assistant: {
    base_url: string;
    token: string;
    entity_ids: string[];
  };
  philips_hue: {
    bridge_ip: string;
    app_key: string;
    target_type: 'group' | 'light';
    target_ids: string[];
  };
  govee: {
    api_key: string;
    devices: Array<{ sku: string; device: string; name?: string }>;
  };
  lifx: {
    api_token: string;
    selector: string;
  };
  wiz: {
    bulb_ips: string[];
  };
  webhook: {
    url: string;
    auth_header: string;
  };
  _secrets_set?: Record<string, boolean>;
}

export interface SmartLightsStatus {
  enabled: boolean;
  provider: SmartLightProvider;
  room_name: string;
  active_phase: LightingPhase;
  override_active: boolean;
  current: {
    on: boolean;
    hex: string;
    rgb: number[];
    brightness_pct: number;
  };
  original_snapshot: BulbStateSnapshot | null;
  idle_timeout_seconds: number;
  idle_restore_in_seconds: number | null;
  scenes: SmartLightsConfig['scenes'];
  last_error: string | null;
  last_updated_at: string | null;
  config: SmartLightsConfig;
}

export interface DiscoveredLightDevice {
  id: string;
  name: string;
  room?: string;
  house?: string;
  model?: string;
  sku?: string;
  type?: string;
  state?: string | Record<string, unknown>;
  matches_room?: boolean;
  online?: boolean;
  shared_home?: boolean;
  supports_color?: boolean;
}

export interface SmartLightDiscoveryResult {
  ok: boolean;
  provider: string;
  devices: DiscoveredLightDevice[];
  matched_device_ids?: string[];
  structure_id?: string;
  homes?: Array<{ structureId: string; displayName: string }>;
  summary?: string;
  error?: string;
}

export const SIMULATOR_BASELINE_PRESETS: Array<{
  id: string;
  label: string;
  state: BulbStateSnapshot;
}> = [
  {
    id: 'warm_white',
    label: 'Warm White (3000K · 80%)',
    state: {
      on: true,
      brightness_pct: 80,
      hex: '#FFE0B2',
      rgb: [255, 224, 178],
      color_temp_k: 3000,
      color_mode: 'color_temp',
    },
  },
  {
    id: 'daylight',
    label: 'Crisp Daylight (5000K · 100%)',
    state: {
      on: true,
      brightness_pct: 100,
      hex: '#FAF8F2',
      rgb: [250, 248, 242],
      color_temp_k: 5000,
      color_mode: 'color_temp',
    },
  },
  {
    id: 'evening_amber',
    label: 'Evening Amber (2200K · 40%)',
    state: {
      on: true,
      brightness_pct: 40,
      hex: '#FFBE73',
      rgb: [255, 190, 115],
      color_temp_k: 2200,
      color_mode: 'color_temp',
    },
  },
  {
    id: 'off',
    label: 'Lights Off (Restore to OFF)',
    state: {
      on: false,
      brightness_pct: 0,
      hex: '#1E2430',
      rgb: [30, 36, 48],
      color_temp_k: 3000,
      color_mode: 'color_temp',
    },
  },
];

export const DEFAULT_SMART_LIGHTS_CONFIG: SmartLightsConfig = {
  enabled: true,
  provider: 'simulator',
  room_name: 'Kitchen',
  idle_timeout_seconds: 30,
  restore_on_mute: true,
  transition_seconds: 0.6,
  scenes: {
    wake_word: {
      label: 'Wake Word · Royal Blue',
      hex: '#2563EB',
      brightness_pct: 25,
      rgb: [37, 99, 235],
    },
    responding: {
      label: 'Responding · Blue ↔ Purple',
      hex: '#2563EB',
      pulse_hex: '#9333EA',
      pulse_period_seconds: 3.6,
      brightness_pct: 45,
      rgb: [37, 99, 235],
    },
    standby: {
      label: 'Standby · Emerald Green',
      hex: '#10B981',
      brightness_pct: 25,
      rgb: [16, 185, 129],
    },
  },
  simulator_baseline: { ...SIMULATOR_BASELINE_PRESETS[0].state },
  aidot: {
    username: '',
    password: '',
    country_code: 'US',
    transport: 'cloud',
    device_ids: [],
  },
  google_home_mcp: {
    endpoint_url: 'https://home.googleapis.com/mcp',
    client_id: '',
    client_secret: '',
    access_token: '',
    refresh_token: '',
    structure_id: '',
    device_ids: [],
  },
  home_assistant: {
    base_url: '',
    token: '',
    entity_ids: ['light.kitchen_lights'],
  },
  philips_hue: {
    bridge_ip: '',
    app_key: '',
    target_type: 'group',
    target_ids: ['1'],
  },
  govee: {
    api_key: '',
    devices: [],
  },
  lifx: {
    api_token: '',
    selector: 'group:Kitchen',
  },
  wiz: {
    bulb_ips: [],
  },
  webhook: {
    url: '',
    auth_header: '',
  },
};

const STORAGE_CONFIG_KEY = 'zephaniah_smart_lights_config_v1';
const STORAGE_SNAPSHOT_KEY = 'zephaniah_smart_lights_snapshot_v1';

export function hexToRgb(hex: string): [number, number, number] {
  const clean = (hex || '#FFFFFF').trim().replace(/^#/, '');
  const full = clean.length === 3 ? clean.split('').map((c) => c + c).join('') : clean;
  if (!/^[0-9a-fA-F]{6}$/.test(full)) return [255, 255, 255];
  return [
    parseInt(full.slice(0, 2), 16),
    parseInt(full.slice(2, 4), 16),
    parseInt(full.slice(4, 6), 16),
  ];
}

export function mapAssistantStateToLightPhase(state: AssistantState | LightingPhase | string): LightingPhase {
  const s = String(state || '').toLowerCase();
  if (s === 'listening' || s === 'wake_word' || s === 'wake') return 'wake_word';
  if (s === 'reasoning' || s === 'speaking' || s === 'responding') return 'responding';
  if (s === 'standby') return 'standby';
  return 'idle';
}

export function loadLocalSmartLightsConfig(): SmartLightsConfig {
  if (typeof window === 'undefined') return structuredClone(DEFAULT_SMART_LIGHTS_CONFIG);
  try {
    const raw = window.localStorage.getItem(STORAGE_CONFIG_KEY);
    if (!raw) return structuredClone(DEFAULT_SMART_LIGHTS_CONFIG);
    const parsed = JSON.parse(raw) as Partial<SmartLightsConfig>;
    return mergeSmartLightsConfig(DEFAULT_SMART_LIGHTS_CONFIG, parsed);
  } catch {
    return structuredClone(DEFAULT_SMART_LIGHTS_CONFIG);
  }
}

export function saveLocalSmartLightsConfig(cfg: SmartLightsConfig): SmartLightsConfig {
  const merged = mergeSmartLightsConfig(DEFAULT_SMART_LIGHTS_CONFIG, cfg);
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(STORAGE_CONFIG_KEY, JSON.stringify(merged));
    } catch {
      // ignore storage quota
    }
  }
  return merged;
}

export function mergeSmartLightsConfig(
  base: SmartLightsConfig,
  patch: Partial<SmartLightsConfig>
): SmartLightsConfig {
  const rawResponding = { ...base.scenes.responding, ...(patch.scenes?.responding || {}) };
  const isLegacyTeal =
    rawResponding.hex.toUpperCase() === '#14B8A6' &&
    !patch.scenes?.responding?.pulse_hex &&
    rawResponding.label.toLowerCase().includes('teal');
  const respondingScene = isLegacyTeal
    ? { ...DEFAULT_SMART_LIGHTS_CONFIG.scenes.responding, brightness_pct: rawResponding.brightness_pct }
    : rawResponding;

  return {
    ...base,
    ...patch,
    scenes: {
      wake_word: { ...base.scenes.wake_word, ...(patch.scenes?.wake_word || {}) },
      responding: respondingScene,
      standby: { ...base.scenes.standby, ...(patch.scenes?.standby || {}) },
    },
    simulator_baseline: {
      ...base.simulator_baseline,
      ...(patch.simulator_baseline || {}),
    },
    aidot: {
      ...base.aidot,
      ...(patch.aidot || {}),
    },
    google_home_mcp: {
      ...base.google_home_mcp,
      ...(patch.google_home_mcp || {}),
    },
    home_assistant: {
      ...base.home_assistant,
      ...(patch.home_assistant || {}),
    },
    philips_hue: {
      ...base.philips_hue,
      ...(patch.philips_hue || {}),
    },
    govee: {
      ...base.govee,
      ...(patch.govee || {}),
    },
    lifx: {
      ...base.lifx,
      ...(patch.lifx || {}),
    },
    wiz: {
      ...base.wiz,
      ...(patch.wiz || {}),
    },
    webhook: {
      ...base.webhook,
      ...(patch.webhook || {}),
    },
  };
}

/**
 * Browser-native Smart Lights engine used when Zephaniah runs in standalone Browser OS mode
 * (e.g. GitHub Pages without a connected Python backend).
 */
export class BrowserSmartLightsEngine {
  private config: SmartLightsConfig;
  private originalSnapshot: BulbStateSnapshot | null = null;
  private overrideActive = false;
  private activePhase: LightingPhase = 'idle';
  private current: { on: boolean; hex: string; rgb: number[]; brightness_pct: number };
  private lastError: string | null = null;
  private lastUpdatedAt: string | null = null;
  private pulseTimer: number | null = null;
  private pulseGeneration = 0;

  constructor() {
    this.config = loadLocalSmartLightsConfig();
    this.current = {
      on: this.config.simulator_baseline.on,
      hex: this.config.simulator_baseline.hex,
      rgb: [...this.config.simulator_baseline.rgb],
      brightness_pct: this.config.simulator_baseline.brightness_pct,
    };
    if (typeof window !== 'undefined') {
      try {
        const snap = window.localStorage.getItem(STORAGE_SNAPSHOT_KEY);
        if (snap) {
          this.originalSnapshot = JSON.parse(snap) as BulbStateSnapshot;
          this.overrideActive = true;
        }
      } catch {
        // ignore
      }
    }
  }

  private stopPulse() {
    this.pulseGeneration += 1;
    if (this.pulseTimer !== null && typeof window !== 'undefined') {
      window.clearInterval(this.pulseTimer);
      this.pulseTimer = null;
    }
  }

  private startPulse(phase: LightingPhase, scene: LightSceneConfig) {
    this.stopPulse();
    if (typeof window === 'undefined' || !scene.pulse_hex) return;
    const startRgb = hexToRgb(scene.hex);
    const endRgb = hexToRgb(scene.pulse_hex);
    if (startRgb[0] === endRgb[0] && startRgb[1] === endRgb[1] && startRgb[2] === endRgb[2]) return;
    const periodMs = Math.max(1200, Math.min(12000, Math.round((scene.pulse_period_seconds || 3.6) * 1000)));
    const intervalMs = this.config.provider === 'simulator' ? 300 : 800;
    const gen = this.pulseGeneration;
    const startedAt = Date.now();

    this.pulseTimer = window.setInterval(() => {
      if (gen !== this.pulseGeneration || this.activePhase !== phase || !this.overrideActive) {
        this.stopPulse();
        return;
      }
      const mix = 0.5 - 0.5 * Math.cos((2 * Math.PI * (Date.now() - startedAt)) / periodMs);
      const blended: [number, number, number] = [
        Math.round(startRgb[0] + (endRgb[0] - startRgb[0]) * mix),
        Math.round(startRgb[1] + (endRgb[1] - startRgb[1]) * mix),
        Math.round(startRgb[2] + (endRgb[2] - startRgb[2]) * mix),
      ];
      const blendedHex = `#${blended.map((c) => c.toString(16).padStart(2, '0')).join('').toUpperCase()}`;
      this.current = {
        on: true,
        hex: blendedHex,
        rgb: [...blended],
        brightness_pct: scene.brightness_pct,
      };
      this.lastUpdatedAt = new Date().toISOString();
      void this.dispatchScene(phase, { ...scene, hex: blendedHex }, blended);
    }, intervalMs);
  }

  private persistSnapshot(snap: BulbStateSnapshot | null) {
    this.originalSnapshot = snap;
    if (typeof window === 'undefined') return;
    try {
      if (snap) {
        window.localStorage.setItem(STORAGE_SNAPSHOT_KEY, JSON.stringify(snap));
      } else {
        window.localStorage.removeItem(STORAGE_SNAPSHOT_KEY);
      }
    } catch {
      // ignore
    }
  }

  getStatus(idleRestoreInSeconds: number | null = null): SmartLightsStatus {
    return {
      enabled: this.config.enabled,
      provider: this.config.provider,
      room_name: this.config.room_name,
      active_phase: this.activePhase,
      override_active: this.overrideActive,
      current: { ...this.current, rgb: [...this.current.rgb] },
      original_snapshot: this.originalSnapshot ? { ...this.originalSnapshot } : null,
      idle_timeout_seconds: this.config.idle_timeout_seconds,
      idle_restore_in_seconds: idleRestoreInSeconds,
      scenes: this.config.scenes,
      last_error: this.lastError,
      last_updated_at: this.lastUpdatedAt,
      config: this.config,
    };
  }

  updateConfig(patch: Partial<SmartLightsConfig>): SmartLightsStatus {
    this.config = saveLocalSmartLightsConfig(mergeSmartLightsConfig(this.config, patch));
    if (!this.overrideActive) {
      this.current = {
        on: this.config.simulator_baseline.on,
        hex: this.config.simulator_baseline.hex,
        rgb: [...this.config.simulator_baseline.rgb],
        brightness_pct: this.config.simulator_baseline.brightness_pct,
      };
    }
    return this.getStatus();
  }

  async discover(): Promise<SmartLightDiscoveryResult> {
    const provider = this.config.provider;
    if (provider === 'simulator') {
      const room = this.config.room_name || 'Kitchen';
      return {
        ok: true,
        provider,
        devices: [
          { id: 'sim.kitchen_island', name: `${room} Island Bulb`, room, online: true, matches_room: true },
          { id: 'sim.kitchen_overhead', name: `${room} Overhead Bulb`, room, online: true, matches_room: true },
        ],
        summary: `Simulated 2 color smart bulbs in ${room}.`,
      };
    }
    if (provider === 'home_assistant') {
      const base = this.config.home_assistant.base_url.replace(/\/+$/, '');
      const token = this.config.home_assistant.token.trim();
      if (!base || !token) {
        return { ok: false, provider, devices: [], error: 'Enter your Home Assistant URL and Long-Lived Access Token.' };
      }
      try {
        const res = await fetch(`${base}/api/states`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!res.ok) return { ok: false, provider, devices: [], error: `HTTP ${res.status}` };
        const items = (await res.json()) as Array<{ entity_id: string; state: string; attributes?: { friendly_name?: string } }>;
        const needle = this.config.room_name.toLowerCase();
        const devices = items
          .filter((i) => i.entity_id.startsWith('light.'))
          .map((i) => {
            const name = i.attributes?.friendly_name || i.entity_id;
            return {
              id: i.entity_id,
              name,
              state: i.state,
              matches_room: name.toLowerCase().includes(needle) || i.entity_id.toLowerCase().includes(needle),
            };
          });
        return { ok: true, provider, devices, summary: `Found ${devices.length} Home Assistant light(s).` };
      } catch (err) {
        return {
          ok: false,
          provider,
          devices: [],
          error: `${err instanceof Error ? err.message : 'Request failed'} (enable CORS in Home Assistant or connect Zephaniah Backend).`,
        };
      }
    }
    if (provider === 'lifx') {
      const token = this.config.lifx.api_token.trim();
      if (!token) return { ok: false, provider, devices: [], error: 'Enter your LIFX API token.' };
      try {
        const res = await fetch('https://api.lifx.com/v1/lights/all', {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!res.ok) return { ok: false, provider, devices: [], error: `HTTP ${res.status}` };
        const items = (await res.json()) as Array<{ id: string; label?: string; group?: { name?: string } }>;
        const needle = this.config.room_name.toLowerCase();
        const devices = items.map((i) => ({
          id: `id:${i.id}`,
          name: i.label || i.id,
          room: i.group?.name || '',
          matches_room: (i.group?.name || '').toLowerCase().includes(needle) || (i.label || '').toLowerCase().includes(needle),
        }));
        return { ok: true, provider, devices, summary: `Found ${devices.length} LIFX bulb(s).` };
      } catch (err) {
        return { ok: false, provider, devices: [], error: err instanceof Error ? err.message : 'LIFX discovery failed.' };
      }
    }
    return {
      ok: false,
      provider,
      devices: [],
      error: `Direct ${provider} discovery requires Zephaniah's backend (Render or local Python). Connect your backend in AI & Runtime settings.`,
    };
  }

  async syncPhase(phase: LightingPhase, force = false): Promise<SmartLightsStatus> {
    if (!this.config.enabled && !force) return this.getStatus();

    if (phase === 'idle') {
      this.stopPulse();
      if (this.overrideActive && this.originalSnapshot) {
        await this.dispatchRestore(this.originalSnapshot);
        const restored = this.originalSnapshot;
        this.overrideActive = false;
        this.persistSnapshot(null);
        this.activePhase = 'idle';
        this.current = {
          on: restored.on,
          hex: restored.hex,
          rgb: [...restored.rgb],
          brightness_pct: restored.brightness_pct,
        };
        this.lastUpdatedAt = new Date().toISOString();
      } else {
        this.activePhase = 'idle';
      }
      return this.getStatus(null);
    }

    if (!force && this.overrideActive && this.activePhase === phase) {
      return this.getStatus();
    }

    this.stopPulse();

    if (!this.overrideActive) {
      const captured = await this.captureOriginal();
      this.persistSnapshot(captured);
      this.overrideActive = true;
    }

    const scene = this.config.scenes[phase];
    const rgb = hexToRgb(scene.hex);
    await this.dispatchScene(phase, scene, rgb);
    this.activePhase = phase;
    this.current = {
      on: true,
      hex: scene.hex,
      rgb: [...rgb],
      brightness_pct: scene.brightness_pct,
    };
    this.lastUpdatedAt = new Date().toISOString();
    if (scene.pulse_hex) {
      this.startPulse(phase, scene);
    }
    return this.getStatus();
  }

  private async captureOriginal(): Promise<BulbStateSnapshot> {
    const provider = this.config.provider;
    if (provider === 'home_assistant' && this.config.home_assistant.base_url && this.config.home_assistant.token) {
      try {
        const base = this.config.home_assistant.base_url.replace(/\/+$/, '');
        const eid = this.config.home_assistant.entity_ids[0];
        if (eid) {
          const res = await fetch(`${base}/api/states/${eid}`, {
            headers: { Authorization: `Bearer ${this.config.home_assistant.token}` },
          });
          if (res.ok) {
            const data = (await res.json()) as {
              state: string;
              attributes?: { brightness?: number; rgb_color?: number[]; color_temp_kelvin?: number };
            };
            const attrs = data.attributes || {};
            const bri = attrs.brightness !== undefined ? Math.round((attrs.brightness / 255) * 100) : 80;
            const rgb = attrs.rgb_color && attrs.rgb_color.length === 3 ? attrs.rgb_color : [255, 224, 178];
            return {
              on: data.state === 'on',
              brightness_pct: bri,
              hex: `#${rgb.map((c) => c.toString(16).padStart(2, '0')).join('').toUpperCase()}`,
              rgb,
              color_temp_k: attrs.color_temp_kelvin ?? 3000,
              color_mode: attrs.color_temp_kelvin ? 'color_temp' : 'rgb',
            };
          }
        }
      } catch {
        // fall through to baseline
      }
    }
    return { ...this.config.simulator_baseline, rgb: [...this.config.simulator_baseline.rgb] };
  }

  private async dispatchScene(phase: LightingPhase, scene: LightSceneConfig, rgb: [number, number, number]) {
    const provider = this.config.provider;
    this.lastError = null;
    if (provider === 'simulator') return;

    try {
      if (provider === 'home_assistant') {
        const base = this.config.home_assistant.base_url.replace(/\/+$/, '');
        const res = await fetch(`${base}/api/services/light/turn_on`, {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${this.config.home_assistant.token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            entity_id: this.config.home_assistant.entity_ids,
            rgb_color: rgb,
            brightness_pct: scene.brightness_pct,
            transition: this.config.transition_seconds,
          }),
        });
        if (!res.ok) this.lastError = `Home Assistant HTTP ${res.status}`;
      } else if (provider === 'lifx') {
        const sel = this.config.lifx.selector || 'group:Kitchen';
        const res = await fetch(`https://api.lifx.com/v1/lights/${encodeURIComponent(sel)}/state`, {
          method: 'PUT',
          headers: {
            Authorization: `Bearer ${this.config.lifx.api_token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            power: 'on',
            color: `rgb:${rgb[0]},${rgb[1]},${rgb[2]}`,
            brightness: Number((scene.brightness_pct / 100).toFixed(2)),
            duration: this.config.transition_seconds,
          }),
        });
        if (!res.ok) this.lastError = `LIFX HTTP ${res.status}`;
      } else if (provider === 'webhook' && this.config.webhook.url) {
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (this.config.webhook.auth_header) headers.Authorization = this.config.webhook.auth_header;
        const res = await fetch(this.config.webhook.url, {
          method: 'POST',
          headers,
          body: JSON.stringify({
            event: 'zephaniah_light_scene',
            phase,
            room: this.config.room_name,
            restore: false,
            scene: { ...scene, rgb },
          }),
        });
        if (!res.ok) this.lastError = `Webhook HTTP ${res.status}`;
      } else {
        this.lastError = `Connect the local Zephaniah backend in Settings to control ${provider} bulbs.`;
      }
    } catch (err) {
      this.lastError = err instanceof Error ? err.message : 'Smart light request failed';
    }
  }

  private async dispatchRestore(original: BulbStateSnapshot) {
    const provider = this.config.provider;
    this.lastError = null;
    if (provider === 'simulator') return;

    try {
      if (provider === 'home_assistant') {
        const base = this.config.home_assistant.base_url.replace(/\/+$/, '');
        const svc = original.on ? 'turn_on' : 'turn_off';
        const body: Record<string, unknown> = {
          entity_id: this.config.home_assistant.entity_ids,
          transition: this.config.transition_seconds,
        };
        if (original.on) {
          body.brightness_pct = Math.max(1, original.brightness_pct);
          if (original.color_temp_k && original.color_mode === 'color_temp') {
            body.color_temp_kelvin = original.color_temp_k;
          } else {
            body.rgb_color = original.rgb;
          }
        }
        await fetch(`${base}/api/services/light/${svc}`, {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${this.config.home_assistant.token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify(body),
        });
      } else if (provider === 'lifx') {
        const sel = this.config.lifx.selector || 'group:Kitchen';
        const body: Record<string, unknown> = {
          power: original.on ? 'on' : 'off',
          duration: this.config.transition_seconds,
        };
        if (original.on) {
          body.brightness = Number((Math.max(1, original.brightness_pct) / 100).toFixed(2));
          body.color =
            original.color_temp_k && original.color_mode === 'color_temp'
              ? `kelvin:${original.color_temp_k}`
              : `rgb:${original.rgb[0]},${original.rgb[1]},${original.rgb[2]}`;
        }
        await fetch(`https://api.lifx.com/v1/lights/${encodeURIComponent(sel)}/state`, {
          method: 'PUT',
          headers: {
            Authorization: `Bearer ${this.config.lifx.api_token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify(body),
        });
      } else if (provider === 'webhook' && this.config.webhook.url) {
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (this.config.webhook.auth_header) headers.Authorization = this.config.webhook.auth_header;
        await fetch(this.config.webhook.url, {
          method: 'POST',
          headers,
          body: JSON.stringify({
            event: 'zephaniah_light_restore',
            phase: 'idle',
            room: this.config.room_name,
            restore: true,
            original_state: original,
          }),
        });
      }
    } catch (err) {
      this.lastError = err instanceof Error ? err.message : 'Smart light restore failed';
    }
  }
}
