import React, { useEffect, useRef, useState } from 'react';
import { ArrowUp, Cpu, Eye, Mic, MicOff, Radio, X } from 'lucide-react';

interface CommandBarProps {
  busy: boolean;
  micActive: boolean;
  voiceNeedsGesture: boolean;
  onSend: (text: string, options?: { imageBase64?: string; preferDeepReasoning?: boolean }) => Promise<void>;
  onToggleMic: () => Promise<void>;
  onTriggerWakeWord: () => Promise<void>;
}

const QUICK_COMMANDS = [
  { label: 'Onboarding', command: 'Start onboarding' },
  { label: 'Morning briefing', command: 'Morning briefing' },
  { label: 'Check projects', command: 'Check projects' },
  { label: 'Daily debrief', command: 'Daily debrief' },
  { label: 'Test Tier 3 gate', command: 'Send email to ops@example.com with Q4 readiness summary' },
];

export const CommandBar: React.FC<CommandBarProps> = ({
  busy,
  micActive,
  voiceNeedsGesture,
  onSend,
  onToggleMic,
  onTriggerWakeWord,
}) => {
  const [input, setInput] = useState('');
  const [deepReasoning, setDeepReasoning] = useState(false);
  const [attachedImage, setAttachedImage] = useState<string | null>(null);
  const [attachedName, setAttachedName] = useState<string>('');
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  // Global Cmd/Ctrl + K focuses quick-command bar immediately
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const submitCommand = async () => {
    if ((!input.trim() && !attachedImage) || busy) return;
    const text = input.trim();
    const img = attachedImage || undefined;
    setInput('');
    setAttachedImage(null);
    setAttachedName('');
    await onSend(text, { imageBase64: img, preferDeepReasoning: deepReasoning });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    await submitCommand();
  };

  const handleTextareaKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void submitCommand();
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        setAttachedImage(reader.result);
        setAttachedName(file.name);
      }
    };
    reader.readAsDataURL(file);
    e.target.value = '';
  };

  return (
    <div className="pt-3 border-t border-white/[0.08]">
      {/* Quick-command strip + Hands-free voice telemetry */}
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {QUICK_COMMANDS.map((item) => (
            <button
              key={item.label}
              type="button"
              disabled={busy}
              onClick={() => onSend(item.command, { preferDeepReasoning: deepReasoning })}
              className="shrink-0 rounded bg-[#141820] border border-white/[0.06] px-2.5 py-1 font-mono-tech text-[10px] text-[#949da9] hover:border-white/[0.15] hover:text-[#eceff3] transition-colors disabled:opacity-50"
            >
              {item.label}
            </button>
          ))}
        </div>

        <span className="font-mono-tech text-[10px] text-[#8e96a4]">
          {micActive
            ? 'Hands-free armed · Say "Zephaniah"'
            : voiceNeedsGesture
              ? 'Click anywhere once to arm hands-free mic'
              : 'Mic muted'}
        </span>
      </div>

      {attachedImage && (
        <div className="mb-2 flex items-center justify-between rounded-md bg-[#141820] border border-white/[0.08] px-3 py-1.5 text-xs text-[#cfd5de]">
          <span className="flex items-center gap-2 font-mono-tech text-[11px]">
            <Eye className="h-3.5 w-3.5 text-[#5fa6a2]" />
            Vision frame staged: {attachedName}
          </span>
          <button
            type="button"
            onClick={() => {
              setAttachedImage(null);
              setAttachedName('');
            }}
            className="text-[#8e96a4] hover:text-[#eceff3]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <form onSubmit={handleSubmit} autoComplete="off" className="flex items-center gap-2">
        <div className="relative flex flex-1 items-center rounded-lg bg-[#0d1014] border border-white/[0.09] focus-within:border-[#d8a657]/50 transition-colors">
          <button
            id="cmd-mic-toggle"
            type="button"
            onClick={onToggleMic}
            title={micActive ? 'Hands-free mic active (click to mute)' : 'Enable hands-free microphone'}
            className={`ml-2 flex h-8 w-8 items-center justify-center rounded-md transition-colors ${
              micActive
                ? 'bg-[#d8a657]/20 text-[#d8a657]'
                : 'text-[#8e96a4] hover:bg-white/[0.05] hover:text-[#eceff3]'
            }`}
          >
            {micActive ? <Mic className="h-4 w-4" /> : <MicOff className="h-4 w-4" />}
          </button>

          {/* Single-line textarea prevents browser form-history saving & autofill popups */}
          <textarea
            id="zephaniah-command-input"
            ref={inputRef}
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleTextareaKeyDown}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="off"
            spellCheck={false}
            aria-autocomplete="none"
            data-form-type="other"
            data-lpignore="true"
            data-1p-ignore="true"
            placeholder="Talk to Zephaniah… (⌘K)"
            className="h-10 flex-1 resize-none overflow-hidden bg-transparent px-2.5 py-2.5 text-sm leading-5 text-[#eceff3] placeholder-[#616977] focus:outline-none"
          />

          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            onChange={handleFileChange}
            className="hidden"
          />

          <button
            id="cmd-vision-attach"
            type="button"
            onClick={() => fileRef.current?.click()}
            title="Attach screen capture or image for Gemini Vision"
            className="flex h-8 w-8 items-center justify-center rounded-md text-[#8e96a4] hover:bg-white/[0.05] hover:text-[#eceff3] transition-colors"
          >
            <Eye className="h-4 w-4" />
          </button>

          <button
            id="cmd-deep-reasoning-toggle"
            type="button"
            onClick={() => setDeepReasoning((v) => !v)}
            title="Escalate query to your strongest accessible Gemini reasoning model (e.g. Gemini 4 Carbon)"
            className={`mr-1 flex h-8 items-center gap-1 rounded-md px-2 font-mono-tech text-[10px] transition-colors ${
              deepReasoning
                ? 'bg-[#5fa6a2]/18 text-[#5fa6a2]'
                : 'text-[#616977] hover:bg-white/[0.05] hover:text-[#949da9]'
            }`}
          >
            <Cpu className="h-3.5 w-3.5" />
            <span>PRO</span>
          </button>

          <button
            id="cmd-wakeword-pulse"
            type="button"
            onClick={onTriggerWakeWord}
            title='Wake "Zephaniah" and play listening cue'
            className="mr-1.5 flex h-8 w-8 items-center justify-center rounded-md text-[#8e96a4] hover:bg-white/[0.05] hover:text-[#d8a657] transition-colors"
          >
            <Radio className="h-3.5 w-3.5" />
          </button>
        </div>

        <button
          id="zephaniah-command-submit"
          type="submit"
          disabled={busy || (!input.trim() && !attachedImage)}
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[#d8a657] text-[#0b0d10] hover:bg-[#e5b86c] transition-colors disabled:opacity-35 disabled:cursor-not-allowed"
          aria-label="Send command"
        >
          <ArrowUp className="h-4 w-4 stroke-[2.2]" />
        </button>
      </form>
    </div>
  );
};
