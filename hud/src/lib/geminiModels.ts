export const AUTO_MODEL_VALUE = 'auto';

/**
 * Ranked preference ladders as of Gemini 4 (Dec 2026).
 * Paid-tier keys automatically unlock Gemini 4 Carbon & Neon;
 * Free-tier keys automatically resolve to Gemini 4 Hydrogen (then Gemini 3.8 Flash).
 */
export const PRIMARY_MODEL_LADDER: readonly string[] = [
  'gemini-4-neon',
  'gemini-4-carbon',
  'gemini-4-hydrogen',
  'gemini-3.8-flash',
  'gemini-3.6-flash',
  'gemini-3.5-flash-lite',
];

export const REASONING_MODEL_LADDER: readonly string[] = [
  'gemini-4-carbon',
  'gemini-4-neon',
  'gemini-4-hydrogen',
  'gemini-3.8-flash',
  'gemini-3.1-pro-preview',
  'gemini-3.6-flash',
  'gemini-3.5-flash-lite',
];

export const DEPRECATED_MODELS = new Set([
  'gemini-2.5-flash',
  'gemini-2.5-pro',
  'gemini-4-argon',
  'gemini-3.5-flash',
  'gemini-2.0-flash',
  'gemini-2.0-flash-exp',
  'gemini-1.5-pro',
  'gemini-1.5-flash',
]);

export interface ModelCatalogEntry {
  id: string;
  label: string;
  tierNote: string;
}

export const KNOWN_GEMINI_MODELS: readonly ModelCatalogEntry[] = [
  { id: 'gemini-4-carbon', label: 'Gemini 4 Carbon', tierNote: 'Strongest reasoning · Paid tier' },
  { id: 'gemini-4-neon', label: 'Gemini 4 Neon', tierNote: 'Fast frontier · Paid tier' },
  { id: 'gemini-4-hydrogen', label: 'Gemini 4 Hydrogen', tierNote: 'Best everyday · Free & Paid' },
  { id: 'gemini-3.8-flash', label: 'Gemini 3.8 Flash', tierNote: 'High-intelligence Flash · Free & Paid' },
  { id: 'gemini-3.1-pro-preview', label: 'Gemini 3.1 Pro Preview', tierNote: 'Previous-gen Pro' },
  { id: 'gemini-3.6-flash', label: 'Gemini 3.6 Flash', tierNote: 'Fast multimodal · Free & Paid' },
  { id: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash-Lite', tierNote: 'Ultra-low latency · Free & Paid' },
];

const EXCLUDED_MODEL_RE =
  /(embedding|tts|image|transcribe|live|audio|aqa|imagen|veo|genie|decision|robotics|computer-use|omni|gemma|learnlm|vision|bisect)/i;

export function stripModelPrefix(raw: string): string {
  return raw.trim().replace(/^models\//i, '');
}

export function isDeprecatedModel(modelId: string): boolean {
  return DEPRECATED_MODELS.has(stripModelPrefix(modelId).toLowerCase());
}

export function isChatGenerateModel(modelId: string, supportedMethods?: string[]): boolean {
  const id = stripModelPrefix(modelId).toLowerCase();
  if (!id.startsWith('gemini-')) return false;
  if (DEPRECATED_MODELS.has(id)) return false;
  if (EXCLUDED_MODEL_RE.test(id)) return false;
  if (supportedMethods && supportedMethods.length > 0 && !supportedMethods.includes('generateContent')) {
    return false;
  }
  return true;
}

/**
 * Dynamic capability score so newer future releases (e.g. Gemini 4.5 / 5) also rank first.
 */
export function scoreGeminiModel(modelId: string, preferReasoning: boolean): number {
  const id = stripModelPrefix(modelId).toLowerCase();
  const ladder = preferReasoning ? REASONING_MODEL_LADDER : PRIMARY_MODEL_LADDER;
  const idx = ladder.indexOf(id);
  if (idx >= 0) {
    return 10_000 - idx * 100;
  }

  // Parse major.minor version for unknown/newer Gemini models
  const verMatch = /^gemini-(\d+)(?:\.(\d+))?/.exec(id);
  const major = verMatch ? Number(verMatch[1]) : 0;
  const minor = verMatch && verMatch[2] ? Number(verMatch[2]) : 0;
  let score = major * 2000 + minor * 150;

  if (id.includes('carbon') || id.includes('ultra')) score += preferReasoning ? 500 : 380;
  else if (id.includes('neon') || id.includes('pro')) score += preferReasoning ? 420 : 450;
  else if (id.includes('hydrogen')) score += 320;
  else if (id.includes('flash-lite')) score += 120;
  else if (id.includes('flash')) score += 240;

  if (id.includes('exp')) score -= 60;
  if (id.includes('preview')) score -= 25;
  return score;
}

export function isModelAccessError(status: number, errorText: string): boolean {
  if (status === 404 || status === 403) return true;
  if (status === 429) {
    return /limit:\s*0|free\s*tier|paid\s*(?:tier|api|plan)|not\s+available|quota\s+exceeded/i.test(
      errorText
    );
  }
  if (status === 400) {
    return /not\s+found|deprecated|not\s+supported\s+for\s+generateContent|retired/i.test(errorText);
  }
  return false;
}

export function buildCandidateModels(
  configured: string,
  cachedResolved: string,
  preferReasoning: boolean
): string[] {
  const ladder = preferReasoning ? REASONING_MODEL_LADDER : PRIMARY_MODEL_LADDER;
  const ordered: string[] = [];
  const pushUnique = (m: string) => {
    const clean = stripModelPrefix(m);
    if (!clean || clean === AUTO_MODEL_VALUE) return;
    if (!ordered.includes(clean)) ordered.push(clean);
  };

  const cleanConfigured = stripModelPrefix(configured);
  if (cleanConfigured && cleanConfigured !== AUTO_MODEL_VALUE && !isDeprecatedModel(cleanConfigured)) {
    pushUnique(cleanConfigured);
  }
  if (cachedResolved && !isDeprecatedModel(cachedResolved)) {
    pushUnique(cachedResolved);
  }
  for (const m of ladder) {
    pushUnique(m);
  }
  return ordered;
}

export interface ModelDiscoveryResult {
  ok: boolean;
  bestLiveModel: string;
  bestReasoningModel: string;
  tierSummary: string;
  verifiedModels: string[];
  listedModels: string[];
  error?: string;
}

async function probeModelInference(
  apiKey: string,
  modelId: string
): Promise<{ ok: boolean; status: number; errorText: string }> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 12_000);
  try {
    const url = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(modelId)}:generateContent`;
    const res = await fetch(url, {
      method: 'POST',
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        'x-goog-api-key': apiKey.trim(),
      },
      body: JSON.stringify({
        contents: [{ role: 'user', parts: [{ text: 'Reply with OK.' }] }],
        generationConfig: { maxOutputTokens: 16 },
      }),
    });
    if (res.ok) {
      return { ok: true, status: res.status, errorText: '' };
    }
    const errText = await res.text().catch(() => res.statusText);
    return { ok: false, status: res.status, errorText: errText };
  } catch (err) {
    return {
      ok: false,
      status: 0,
      errorText: err instanceof Error ? err.message : 'Network error',
    };
  } finally {
    window.clearTimeout(timeout);
  }
}

/**
 * Queries the Gemini API /v1beta/models endpoint with the user's API key, ranks all
 * generateContent-capable models, and probes the highest-tier candidates to verify
 * actual inference access on the user's tier (Paid vs Free).
 */
export async function discoverBestGeminiModels(apiKey: string): Promise<ModelDiscoveryResult> {
  const key = apiKey.trim();
  if (!key) {
    return {
      ok: false,
      bestLiveModel: PRIMARY_MODEL_LADDER[2],
      bestReasoningModel: REASONING_MODEL_LADDER[2],
      tierSummary: 'Enter a Gemini API key to detect your accessible models.',
      verifiedModels: [],
      listedModels: [],
      error: 'No Gemini API key provided.',
    };
  }

  let listedModels: string[] = [];
  try {
    const listRes = await fetch('https://generativelanguage.googleapis.com/v1beta/models?pageSize=200', {
      headers: { 'x-goog-api-key': key },
    });
    if (!listRes.ok) {
      const errBody = await listRes.text().catch(() => listRes.statusText);
      const isAuthErr = listRes.status === 400 || listRes.status === 401 || listRes.status === 403;
      return {
        ok: false,
        bestLiveModel: 'gemini-4-hydrogen',
        bestReasoningModel: 'gemini-4-hydrogen',
        tierSummary: isAuthErr ? 'API key rejected by Gemini API.' : `Gemini API HTTP ${listRes.status}`,
        verifiedModels: [],
        listedModels: [],
        error: isAuthErr
          ? 'Invalid or unauthorized Gemini API key. Double-check the key in Google AI Studio.'
          : `Gemini API HTTP ${listRes.status}: ${errBody.slice(0, 160)}`,
      };
    }

    const payload = (await listRes.json()) as {
      models?: Array<{ name?: string; supportedGenerationMethods?: string[] }>;
    };
    const rawNames = (payload.models ?? [])
      .filter((m) => m.name && isChatGenerateModel(m.name, m.supportedGenerationMethods))
      .map((m) => stripModelPrefix(m.name!));

    listedModels = Array.from(new Set(rawNames)).sort(
      (a, b) => scoreGeminiModel(b, true) - scoreGeminiModel(a, true)
    );
  } catch (err) {
    return {
      ok: false,
      bestLiveModel: 'gemini-4-hydrogen',
      bestReasoningModel: 'gemini-4-hydrogen',
      tierSummary: 'Network error contacting Gemini API.',
      verifiedModels: [],
      listedModels: [],
      error: err instanceof Error ? err.message : 'Could not reach generativelanguage.googleapis.com.',
    };
  }

  // Merge API-listed models with official ladders so we always probe top reasoning models in order
  const reasoningCandidates = Array.from(
    new Set([...listedModels, ...REASONING_MODEL_LADDER])
  ).sort((a, b) => scoreGeminiModel(b, true) - scoreGeminiModel(a, true));

  const verifiedModels: string[] = [];
  let bestReasoningModel = '';
  let bestLiveModel = '';
  let lastError = '';

  // Step 1: Find the highest-tier reasoning model that actually succeeds on this key
  for (const candidate of reasoningCandidates.slice(0, 8)) {
    const res = await probeModelInference(key, candidate);
    if (res.ok) {
      verifiedModels.push(candidate);
      bestReasoningModel = candidate;
      break;
    }
    lastError = `HTTP ${res.status}: ${res.errorText.slice(0, 140)}`;
    if (!isModelAccessError(res.status, res.errorText)) {
      // Non-access failure (e.g. bad key or network down) — stop probing
      break;
    }
  }

  if (!bestReasoningModel) {
    const fallback = listedModels[0] || 'gemini-4-hydrogen';
    return {
      ok: false,
      bestLiveModel: fallback,
      bestReasoningModel: fallback,
      tierSummary: 'Could not verify live inference on any Gemini model.',
      verifiedModels: [],
      listedModels,
      error: lastError || 'All candidate models rejected inference.',
    };
  }

  // Step 2: Pick the best fast frontier model for everyday turns
  // If Gemini 4 Carbon succeeded (Paid tier), check if Gemini 4 Neon is also accessible for faster everyday chat
  const primaryCandidates = Array.from(
    new Set([...listedModels, ...PRIMARY_MODEL_LADDER])
  ).sort((a, b) => scoreGeminiModel(b, false) - scoreGeminiModel(a, false));

  const topPrimary = primaryCandidates[0];
  if (topPrimary && topPrimary !== bestReasoningModel && scoreGeminiModel(topPrimary, false) > scoreGeminiModel(bestReasoningModel, false)) {
    const primaryProbe = await probeModelInference(key, topPrimary);
    if (primaryProbe.ok) {
      bestLiveModel = topPrimary;
      verifiedModels.push(topPrimary);
    } else {
      bestLiveModel = bestReasoningModel;
    }
  } else {
    bestLiveModel = bestReasoningModel;
  }

  const isPaidTierUnlocked =
    bestReasoningModel === 'gemini-4-carbon' ||
    bestReasoningModel === 'gemini-4-neon' ||
    bestLiveModel === 'gemini-4-neon';

  const tierSummary = isPaidTierUnlocked
    ? `Paid Tier verified · Fast: ${bestLiveModel} · PRO: ${bestReasoningModel}`
    : `Active best accessible model: ${bestReasoningModel} (Free/Standard tier)`;

  return {
    ok: true,
    bestLiveModel,
    bestReasoningModel,
    tierSummary,
    verifiedModels,
    listedModels,
  };
}
