import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Bell,
  Check,
  ChevronDown,
  ChevronRight,
  FolderSync,
  Radio,
  ShieldAlert,
  Terminal,
  X,
} from 'lucide-react';
import type { HudEvent, PendingApproval } from '../types';

interface ActionFeedProps {
  events: HudEvent[];
  pendingApprovals: PendingApproval[];
  onResolveApproval: (approvalId: string, approved: boolean) => Promise<void>;
  onQuickPrompt: (prompt: string) => void;
}

function formatTime(iso: string): string {
  try {
    const dt = new Date(iso);
    return dt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch {
    return '--:--:--';
  }
}

function tierMeta(tier: number): { label: string; color: string; bg: string } {
  if (tier === 1) {
    return { label: 'T1 READ', color: '#5fa6a2', bg: 'rgba(95, 166, 162, 0.12)' };
  }
  if (tier === 2) {
    return { label: 'T2 LOCAL', color: '#d8a657', bg: 'rgba(216, 166, 87, 0.12)' };
  }
  return { label: 'T3 GATE', color: '#d96b52', bg: 'rgba(217, 107, 82, 0.14)' };
}

const ToolLogEntry: React.FC<{ ev: HudEvent }> = ({ ev }) => {
  const [expanded, setExpanded] = useState(false);
  const p = ev.payload;
  const tier = Number(p.tier ?? 1);
  const meta = tierMeta(tier);
  const ok = p.ok !== false && ev.type !== 'tool_blocked';
  const summary = String(p.summary || p.error || p.reason || 'Tool completed.');

  return (
    <div className="animate-entry rounded-lg bg-[#101318] border border-white/[0.07] px-3.5 py-2.5">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-start justify-between gap-3 text-left"
      >
        <div className="flex items-start gap-2.5 min-w-0">
          <Terminal className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#616977]" />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono-tech text-xs font-medium text-[#eceff3]">
                {String(p.tool_name || 'tool')}
              </span>
              <span
                className="font-mono-tech rounded px-1.5 py-0.5 text-[10px] font-medium tracking-wider"
                style={{ color: meta.color, backgroundColor: meta.bg }}
              >
                {meta.label}
              </span>
              <span className="font-mono-tech text-[10px] text-[#616977]">
                {String(p.module || '')}
              </span>
              {!ok && (
                <span className="font-mono-tech text-[10px] uppercase text-[#d96b52]">
                  {ev.type === 'tool_blocked' ? 'BLOCKED' : 'ERROR'}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs leading-relaxed text-[#949da9] break-words">{summary}</p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2 text-[#616977]">
          <span className="font-mono-tech text-[10px]">{formatTime(ev.timestamp)}</span>
          {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </div>
      </button>

      {expanded && (
        <div className="mt-2.5 border-t border-white/[0.06] pt-2.5 grid gap-2 text-[11px] font-mono-tech">
          <div>
            <span className="text-[#616977] uppercase tracking-wider text-[10px]">Arguments</span>
            <pre className="mt-1 overflow-x-auto rounded bg-[#0a0c0f] p-2 text-[#c8d0dc]">
              {JSON.stringify(p.arguments ?? {}, null, 2)}
            </pre>
          </div>
          {p.result !== undefined && (
            <div>
              <span className="text-[#616977] uppercase tracking-wider text-[10px]">Output</span>
              <pre className="mt-1 max-h-44 overflow-auto rounded bg-[#0a0c0f] p-2 text-[#949da9]">
                {JSON.stringify(p.result, null, 2)}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export const ActionFeed: React.FC<ActionFeedProps> = ({
  events,
  pendingApprovals,
  onResolveApproval,
  onQuickPrompt,
}) => {
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const [resolvingId, setResolvingId] = useState<string | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [events.length, pendingApprovals.length]);

  const handleDecision = async (approvalId: string, approved: boolean) => {
    setResolvingId(approvalId);
    try {
      await onResolveApproval(approvalId, approved);
    } finally {
      setResolvingId(null);
    }
  };

  return (
    <div className="flex flex-1 flex-col min-h-0">
      {/* Pinned Tier 3 Confirmation Gate Cards */}
      {pendingApprovals.length > 0 && (
        <div
          id="tier3-approval-dock"
          className="mb-3 space-y-2.5 border-b border-white/[0.08] pb-3"
        >
          {pendingApprovals.map((item) => (
            <div
              key={item.approval_id}
              data-approval-id={item.approval_id}
              className="animate-entry rounded-lg bg-[#191414] border border-[#d96b52]/35 p-3.5"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-start gap-2.5">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-[#d96b52]" />
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono-tech text-[11px] font-semibold uppercase tracking-wider text-[#d96b52]">
                        Tier 3 Authorization Required
                      </span>
                      <span className="font-mono-tech text-xs text-[#eceff3]">
                        {item.tool_name}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-[#cfd5de]">
                      {item.risk_summary}
                    </p>
                  </div>
                </div>
              </div>

              <pre className="mt-2.5 overflow-x-auto rounded bg-[#0c0d10] border border-white/[0.06] px-2.5 py-2 font-mono-tech text-[11px] text-[#a7b0be]">
                {JSON.stringify(item.arguments, null, 2)}
              </pre>

              <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono-tech text-[10px] text-[#8d95a3]">
                  Voice shortcut: say &ldquo;confirm&rdquo; or &ldquo;abort&rdquo;
                </span>
                <div className="flex items-center gap-2">
                  <button
                    id={`deny-approval-${item.approval_id}`}
                    type="button"
                    disabled={resolvingId === item.approval_id}
                    onClick={() => handleDecision(item.approval_id, false)}
                    className="inline-flex items-center gap-1.5 rounded-md bg-white/[0.05] px-3 py-1.5 text-xs font-medium text-[#cfd5de] hover:bg-white/[0.1] transition-colors disabled:opacity-50"
                  >
                    <X className="h-3.5 w-3.5" />
                    Abort
                  </button>
                  <button
                    id={`approve-approval-${item.approval_id}`}
                    type="button"
                    disabled={resolvingId === item.approval_id}
                    onClick={() => handleDecision(item.approval_id, true)}
                    className="inline-flex items-center gap-1.5 rounded-md bg-[#d8a657] px-3.5 py-1.5 text-xs font-semibold text-[#0b0d10] hover:bg-[#e5b86c] transition-colors disabled:opacity-50"
                  >
                    <Check className="h-3.5 w-3.5" />
                    Authorize &amp; Execute
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Scrollable Unified Telemetry & Dialogue Feed */}
      <div id="zephaniah-action-feed" className="flex-1 overflow-y-auto space-y-2.5 pr-1">
        {events.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center px-6 py-10 text-center">
            <p className="font-mono-tech text-[11px] uppercase tracking-[0.18em] text-[#8e96a4]">
              Blank Slate Initialized
            </p>
            <h2 className="mt-2 text-lg font-semibold tracking-tight text-[#eceff3]">
              Good day. Ready to map your operating environment.
            </h2>
            <p className="mt-2 max-w-md text-xs leading-relaxed text-[#949da9]">
              Zephaniah begins with zero assumptions. Introduce your active projects, workspaces,
              and routines via conversation, or test the autonomous briefing and Tier 3 security
              gates below.
            </p>
            <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
              {[
                { label: 'Begin Discovery Onboarding', cmd: 'Start onboarding' },
                { label: 'Morning Briefing', cmd: 'Generate my morning briefing' },
                { label: 'Register Project', cmd: 'Register project Zephaniah Core in /home/antigravity/zephaniah' },
                { label: 'Test Tier 3 Gate', cmd: 'Send email to ops@example.com with Q4 readiness summary' },
              ].map((item) => (
                <button
                  key={item.label}
                  type="button"
                  onClick={() => onQuickPrompt(item.cmd)}
                  className="rounded-md bg-[#161a21] border border-white/[0.08] px-3 py-1.5 text-xs text-[#d6dce5] hover:border-[#d8a657]/45 hover:text-[#f2d49b] transition-colors"
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>
        ) : (
          events.map((ev) => {
            if (ev.type === 'transcript') {
              const isAssistant = ev.payload.role === 'assistant';
              return (
                <div
                  key={ev.id}
                  className={`animate-entry rounded-lg px-3.5 py-2.5 ${
                    isAssistant
                      ? 'bg-[#151920] border border-white/[0.08]'
                      : 'bg-[#0e1116] border border-white/[0.05] ml-8'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={`font-mono-tech text-[10px] font-medium uppercase tracking-[0.14em] ${
                        isAssistant ? 'text-[#d8a657]' : 'text-[#8e96a4]'
                      }`}
                    >
                      {isAssistant ? 'Zephaniah' : 'Operator'}
                      {ev.payload.source ? ` · ${String(ev.payload.source)}` : ''}
                    </span>
                    <span className="font-mono-tech text-[10px] text-[#616977]">
                      {formatTime(ev.timestamp)}
                    </span>
                  </div>
                  <p className="mt-1.5 text-[13px] leading-relaxed text-[#eceff3] whitespace-pre-wrap">
                    {String(ev.payload.content || '')}
                  </p>
                </div>
              );
            }

            if (ev.type === 'tool_completed' || ev.type === 'tool_blocked') {
              return <ToolLogEntry key={ev.id} ev={ev} />;
            }

            if (ev.type === 'daemon_alert') {
              const isWarn = ev.payload.severity === 'warning';
              return (
                <div
                  key={ev.id}
                  className="animate-entry rounded-lg bg-[#14171d] border border-white/[0.08] px-3.5 py-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {isWarn ? (
                        <AlertTriangle className="h-3.5 w-3.5 text-[#d8a657]" />
                      ) : (
                        <Bell className="h-3.5 w-3.5 text-[#5fa6a2]" />
                      )}
                      <span className="font-mono-tech text-[10px] font-medium uppercase tracking-wider text-[#cfd5de]">
                        Daemon · {String(ev.payload.daemon || 'proactive')}
                      </span>
                    </div>
                    <span className="font-mono-tech text-[10px] text-[#616977]">
                      {formatTime(ev.timestamp)}
                    </span>
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-[#b2bac6]">
                    {String(ev.payload.summary || '')}
                  </p>
                </div>
              );
            }

            if (ev.type === 'wake_word_detected' || ev.type === 'barge_in') {
              return (
                <div
                  key={ev.id}
                  className="animate-entry flex items-center justify-between rounded-md bg-[#12151a] border border-white/[0.05] px-3 py-1.5 text-[11px] font-mono-tech text-[#949da9]"
                >
                  <span className="flex items-center gap-2">
                    <Radio className="h-3 w-3 text-[#d8a657]" />
                    {ev.type === 'wake_word_detected'
                      ? `Wake word "${String(ev.payload.wakeword || 'zephaniah')}" triggered (${String(ev.payload.source || 'audio')})`
                      : `VAD barge-in interrupt (${String(ev.payload.source || 'vad')})`}
                  </span>
                  <span className="text-[10px] text-[#616977]">{formatTime(ev.timestamp)}</span>
                </div>
              );
            }

            if (ev.type === 'approval_resolved') {
              const approved = ev.payload.status === 'approved';
              return (
                <div
                  key={ev.id}
                  className="animate-entry flex items-center justify-between rounded-md bg-[#12151a] border border-white/[0.06] px-3 py-1.5 text-[11px] font-mono-tech"
                >
                  <span className={approved ? 'text-[#5fa6a2]' : 'text-[#d96b52]'}>
                    Tier 3 {String(ev.payload.tool_name || '')} ·{' '}
                    {String(ev.payload.status || '').toUpperCase()} ({String(ev.payload.resolved_by || 'hud')})
                  </span>
                  <span className="text-[10px] text-[#616977]">{formatTime(ev.timestamp)}</span>
                </div>
              );
            }

            if (ev.type === 'workspace_file_event') {
              return (
                <div
                  key={ev.id}
                  className="animate-entry flex items-center justify-between rounded-md bg-[#111419] border border-white/[0.05] px-3 py-1.5 text-[11px] font-mono-tech text-[#8e96a4]"
                >
                  <span className="flex items-center gap-2 truncate">
                    <FolderSync className="h-3 w-3 shrink-0 text-[#5fa6a2]" />
                    Watchdog ({String(ev.payload.event_type || 'modified')}):{' '}
                    {String(ev.payload.path || '')}
                  </span>
                  <span className="text-[10px] text-[#616977]">{formatTime(ev.timestamp)}</span>
                </div>
              );
            }

            return null;
          })
        )}
        <div ref={bottomRef} />
      </div>
    </div>
  );
};
