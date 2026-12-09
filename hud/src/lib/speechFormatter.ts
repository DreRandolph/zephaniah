/**
 * Transforms Zephaniah's text replies into smooth, natural spoken English
 * so Web Speech synthesis flows continuously without robotic symbols,
 * literal markdown, awkward "(s)" plurals, or choppy breaks.
 */

export const SPEECH_RATE_PRESETS = [1.5, 1.65, 1.75, 1.25, 1.0] as const;
export const DEFAULT_SPEECH_RATE = 1.65;
const SPEECH_RATE_KEY = 'zephaniah_speech_rate_v1';

export function loadSpeechRate(): number {
  if (typeof window === 'undefined') return DEFAULT_SPEECH_RATE;
  try {
    const raw = window.localStorage.getItem(SPEECH_RATE_KEY);
    if (!raw) return DEFAULT_SPEECH_RATE;
    const parsed = Number(raw);
    if (Number.isFinite(parsed) && parsed >= 0.75 && parsed <= 2.25) {
      return parsed;
    }
  } catch {
    // ignore storage errors
  }
  return DEFAULT_SPEECH_RATE;
}

export function saveSpeechRate(rate: number): number {
  const clamped = Math.round(Math.min(Math.max(rate, 0.75), 2.25) * 100) / 100;
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(SPEECH_RATE_KEY, String(clamped));
    } catch {
      // ignore storage errors
    }
  }
  return clamped;
}

export function formatTextForSpeech(raw: string): string {
  if (!raw || !raw.trim()) return '';

  let text = raw;

  // Replace fenced code blocks cleanly so code syntax isn't read aloud
  const hasProseOutsideCode = text.replace(/```[\s\S]*?```/g, '').trim().length > 0;
  text = text.replace(
    /```[\s\S]*?```/g,
    hasProseOutsideCode ? ' ' : 'I have placed the code snippet in the feed for you.'
  );

  // Convert markdown links [Label](url) -> Label, and drop raw URLs
  text = text.replace(/\[([^\]]+)\]\((?:https?:\/\/|file:\/\/)[^)]+\)/gi, '$1');
  text = text.replace(/https?:\/\/\S+/gi, '');

  // Remove markdown table separator rows and pipe delimiters
  text = text.replace(/^\s*\|?[\s:-]+\|[\s|:-]*$/gm, ' ');
  text = text.replace(/\|/g, ', ');

  // Remove headings, blockquotes, horizontal rules, and bullet/list markers
  text = text.replace(/^\s{0,3}#{1,6}\s+/gm, '');
  text = text.replace(/^\s*>\s?/gm, '');
  text = text.replace(/^\s*[-*_]{3,}\s*$/gm, ' ');
  text = text.replace(/^\s*(?:[-*•]+|\d+[.)])\s+/gm, '');

  // Humanize snake_case identifiers BEFORE stripping markdown underscores
  // (e.g. send_email -> send email, register_project -> register project)
  text = text.replace(/\b([a-z]+(?:_[a-z0-9]+)+)\b/gi, (ident) =>
    ident.replace(/_/g, ' ')
  );

  // Strip remaining markdown formatting tokens and angle-bracket placeholders
  text = text.replace(/<([a-zA-Z0-9 _-]+)>/g, '$1');
  text = text.replace(/[`*_~#]/g, '');

  // Resolve awkward parenthetical plurals: "1 project(s)" -> "1 project", "2 task(s)" -> "2 tasks"
  text = text.replace(/\b(\d+)\s+([a-zA-Z]+)\(s\)/g, (_m, numStr: string, word: string) => {
    const n = Number(numStr);
    return `${numStr} ${n === 1 ? word : `${word}s`}`;
  });
  text = text.replace(/\b([a-zA-Z]+)\(s\)/g, '$1s');

  // Humanize common abbreviations & symbols for smooth spoken flow
  text = text
    .replace(/\be\.g\.\s*/gi, 'for example, ')
    .replace(/\bi\.e\.\s*/gi, 'that is, ')
    .replace(/\betc\./gi, 'and so on')
    .replace(/\bvs\.\s*/gi, 'versus ')
    .replace(/\s*(?:->|=>|→)\s*/g, ' to ')
    .replace(/\s*&\s*/g, ' and ')
    .replace(/\b([A-Za-z]+)\/([A-Za-z]+)\b/g, '$1 or $2')
    .replace(/\s*[—–]\s*/g, ', ')
    .replace(/\s*--\s*/g, ', ')
    .replace(/\s*·\s*/g, ', ');

  // Convert line breaks into natural spoken pauses so separate lines never run words together
  const lines = text
    .split(/\r?\n+/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => (/[.!?,;:]$/.test(line) ? line : `${line}.`));

  text = lines.join(' ');

  // Clean up punctuation collisions and collapse whitespace
  text = text
    .replace(/,\s*([.!?])/g, '$1')
    .replace(/([.!?])\s*,+/g, '$1 ')
    .replace(/,\s*,+/g, ', ')
    .replace(/\.{2,}/g, '.')
    .replace(/\s+([.!?,;:])/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();

  return text;
}

/**
 * Keeps normal replies as ONE continuous utterance so there are zero artificial
 * pauses between sentences. Only splits very long replies (> 850 chars) into
 * large paragraph-sized chunks to prevent Chrome cloud-voice cutoff bugs.
 */
export function buildSpeechChunks(spokenText: string, maxChunkChars = 850): string[] {
  const clean = spokenText.trim();
  if (!clean) return [];
  if (clean.length <= maxChunkChars) return [clean];

  const chunks: string[] = [];
  let remaining = clean;

  while (remaining.length > maxChunkChars) {
    const slice = remaining.slice(0, maxChunkChars);
    // Prefer splitting cleanly at the last sentence boundary within the large window
    let splitAt = Math.max(
      slice.lastIndexOf('. '),
      slice.lastIndexOf('! '),
      slice.lastIndexOf('? ')
    );
    if (splitAt > maxChunkChars * 0.45) {
      splitAt += 1;
    } else {
      splitAt = slice.lastIndexOf(', ');
      if (splitAt > maxChunkChars * 0.45) {
        splitAt += 1;
      } else {
        splitAt = slice.lastIndexOf(' ');
        if (splitAt <= 0) splitAt = maxChunkChars;
      }
    }
    const piece = remaining.slice(0, splitAt).trim();
    if (piece) chunks.push(piece);
    remaining = remaining.slice(splitAt).trim();
  }

  if (remaining) chunks.push(remaining);
  return chunks;
}
