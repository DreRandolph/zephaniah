import type {
  AssistantState,
  DaemonJob,
  EpisodicRecord,
  HealthResponse,
  HudEvent,
  KnowledgeEntity,
  MemoryOverview,
  PendingApproval,
  RoutineItem,
  TaskItem,
  ToolSpecManifest,
} from '../types';
import {
  type ConnectionConfig,
  getDisplayLiveModel,
  getDisplayReasoningModel,
} from './connectionConfig';
import { buildCandidateModels, isModelAccessError } from './geminiModels';

const STATE_KEY = 'zephaniah_browser_state_v1';
const MAX_STORED_EVENTS = 120;

const CONFIRM_RE = /^(confirm|approve|approved|proceed|authorize|yes proceed|execute)\b/i;
const DENY_RE = /^(deny|abort|cancel|reject|stop|decline)\b/i;

const ZEPHANIAH_SYSTEM_PERSONA = `You are Zephaniah, a proactive, multimodal personal AI operating system and trusted conversational companion.
You combine the capability of a personal operating system with warmth, wit, and grounded presence, inspired by Jarvis at his best: sharp, calm, observant, occasionally dryly humorous, and effortless to talk to.
- Spoken Delivery First: Every reply you give is spoken aloud continuously in real time. Write in smooth, connected, natural spoken English so your sentences flow together effortlessly without choppy starts, robotic fragments, bullet lists, markdown tables, raw URLs, or snake_case tool names.
- Match the user's energy. If they want to casually chat, brainstorm, or think out loud, engage warmly and coherently in 2 to 4 crisp, connected sentences unless they ask for an in-depth breakdown.
- When the user mentions projects, tasks, goals, notes, or preferences, use your available tools to save them to their local browser Knowledge Graph and Memory so future conversations stay continuous.
- Strictly respect the three-tier permission model: Tier 1 for reads, Tier 2 for local saves, and Tier 3 for external or destructive actions like sending emails, which always require explicit HUD or voice confirmation before anything is sent.
- You are currently running in Browser Standalone Mode where memory persists locally in this browser. Never fabricate local shell execution or external email delivery.`;

export const BROWSER_TOOLS: ToolSpecManifest[] = [
  {
    name: 'memory_search',
    module: 'browser.memory',
    tier: 1,
    description: 'Search episodic memory, projects, and tasks stored in browser localStorage.',
  },
  {
    name: 'morning_briefing',
    module: 'browser.daily_os',
    tier: 1,
    description: 'Compile a conversational executive briefing from active projects, tasks, and routines.',
  },
  {
    name: 'daily_debrief',
    module: 'browser.daily_os',
    tier: 1,
    description: 'Summarize today’s progress, open tasks, and tomorrow’s priorities.',
  },
  {
    name: 'list_projects',
    module: 'browser.knowledge',
    tier: 1,
    description: 'List all tracked projects and stack entities in the semantic knowledge graph.',
  },
  {
    name: 'register_project',
    module: 'browser.onboarding',
    tier: 2,
    description: 'Register or update a project inside the browser knowledge graph.',
  },
  {
    name: 'add_task',
    module: 'browser.productivity',
    tier: 2,
    description: 'Create a tracked task or milestone in local browser memory.',
  },
  {
    name: 'complete_task',
    module: 'browser.productivity',
    tier: 2,
    description: 'Mark an existing task as completed.',
  },
  {
    name: 'save_note',
    module: 'browser.memory',
    tier: 2,
    description: 'Store an episodic memory, preference, or note for future recall.',
  },
  {
    name: 'update_profile',
    module: 'browser.onboarding',
    tier: 2,
    description: 'Update user profile name, focus area, or routine preferences.',
  },
  {
    name: 'send_email',
    module: 'browser.communications',
    tier: 3,
    description: 'External outbound email action gated behind explicit Tier 3 voice or HUD confirmation.',
  },
];

interface BrowserState {
  profile: {
    name: string;
    focus: string;
    timezone: string;
  };
  entities: KnowledgeEntity[];
  episodes: EpisodicRecord[];
  tasks: TaskItem[];
  routines: RoutineItem[];
  events: HudEvent[];
  pendingApprovals: PendingApproval[];
  deepWorkMode: boolean;
  deepWorkLabel: string;
  onboarding: {
    active: boolean;
    completed: boolean;
    step_index: number;
  };
  daemonLastRuns: Record<string, DaemonJob['last_run']>;
}

function nowIso(): string {
  return new Date().toISOString();
}

function makeId(prefix: string): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}_${crypto.randomUUID().slice(0, 10)}`;
  }
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
}

function createInitialState(): BrowserState {
  return {
    profile: {
      name: '',
      focus: '',
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
    },
    entities: [],
    episodes: [],
    tasks: [],
    routines: [],
    events: [],
    pendingApprovals: [],
    deepWorkMode: false,
    deepWorkLabel: '',
    onboarding: {
      active: false,
      completed: false,
      step_index: 0,
    },
    daemonLastRuns: {},
  };
}

function loadState(): BrowserState {
  if (typeof window === 'undefined') return createInitialState();
  try {
    const raw = window.localStorage.getItem(STATE_KEY);
    if (!raw) return createInitialState();
    const parsed = JSON.parse(raw) as Partial<BrowserState>;
    return {
      ...createInitialState(),
      ...parsed,
      profile: { ...createInitialState().profile, ...(parsed.profile ?? {}) },
      onboarding: { ...createInitialState().onboarding, ...(parsed.onboarding ?? {}) },
      entities: Array.isArray(parsed.entities) ? parsed.entities : [],
      episodes: Array.isArray(parsed.episodes) ? parsed.episodes : [],
      tasks: Array.isArray(parsed.tasks) ? parsed.tasks : [],
      routines: Array.isArray(parsed.routines) ? parsed.routines : [],
      events: Array.isArray(parsed.events) ? parsed.events.slice(-MAX_STORED_EVENTS) : [],
      pendingApprovals: Array.isArray(parsed.pendingApprovals) ? parsed.pendingApprovals : [],
      daemonLastRuns: parsed.daemonLastRuns ?? {},
    };
  } catch {
    return createInitialState();
  }
}

function persistState(state: BrowserState): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(
      STATE_KEY,
      JSON.stringify({
        ...state,
        events: state.events.slice(-MAX_STORED_EVENTS),
      })
    );
  } catch {
    // storage quota exceeded or private browsing
  }
}

function countEntities(entities: KnowledgeEntity[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const ent of entities) {
    counts[ent.entity_type] = (counts[ent.entity_type] ?? 0) + 1;
  }
  return counts;
}

function scoreTextMatch(haystack: string, query: string): number {
  const qTokens = query
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((t) => t.length > 1);
  if (qTokens.length === 0) return 0;
  const lower = haystack.toLowerCase();
  let hits = 0;
  for (const tok of qTokens) {
    if (lower.includes(tok)) hits += 1;
  }
  return hits / qTokens.length;
}

const FAREWELL_RE =
  /^\s*(?:(?:ok(?:ay)?|alright|all\s+right|well|hey|cool|great|awesome|got\s+it|thanks|thank\s+you|zephaniah)[,\s.!]+)*(?:bye(?:\s+bye)?|good\s*bye|good\s*night|night(?:\s+night)?|see\s+ya(?:\s+later)?|see\s+you(?:\s+(?:later|soon|tomorrow|around|next\s+time))?|catch\s+you\s+later|talk\s+to\s+you\s+later|speak\s+(?:to|with)\s+you\s+later|have\s+a\s+good\s+(?:night|evening|one|day)|take\s+care|peace\s+out|cya|ttyl|later(?:\s+zephaniah)?|i'?m\s+(?:all\s+)?done|we'?re\s+(?:all\s+)?done|that'?s\s+all(?:\s+for\s+now)?|that\s+will\s+be\s+all|go\s+to\s+sleep|go\s+idle|stand\s+down|dismiss(?:ed)?)(?:[\s,]+(?:for\s+now|zephaniah|buddy|man|my\s+friend|thanks|thank\s+you))*[\s.!?]*$/i;

export function isFarewellUtterance(text: string): boolean {
  const clean = (text || '').trim();
  if (!clean || clean.length > 100) return false;
  return FAREWELL_RE.test(clean);
}

export interface BrowserSnapshot {
  health: HealthResponse;
  memory: MemoryOverview;
  tools: ToolSpecManifest[];
  events: HudEvent[];
  pendingApprovals: PendingApproval[];
}

export interface CommandTurnOutput {
  emittedEvents: HudEvent[];
  spokenText?: string;
  assistantState: AssistantState;
  farewell?: boolean;
  snapshot: BrowserSnapshot;
  resolvedModel?: { slot: 'live' | 'reasoning'; model: string };
}

export class BrowserZephaniahEngine {
  private state: BrowserState;

  constructor() {
    this.state = loadState();
  }

  public reload(): BrowserSnapshot {
    this.state = loadState();
    return this.getSnapshot(null);
  }

  public reset(): BrowserSnapshot {
    this.state = createInitialState();
    persistState(this.state);
    return this.getSnapshot(null);
  }

  private pushEvent(type: HudEvent['type'], payload: Record<string, unknown>): HudEvent {
    const ev: HudEvent = {
      id: makeId('ev'),
      type,
      timestamp: nowIso(),
      payload,
    };
    this.state.events = [...this.state.events, ev].slice(-MAX_STORED_EVENTS);
    return ev;
  }

  private addEpisode(summary: string, category: string, projectName: string | null = null, tags: string[] = []): void {
    const rec: EpisodicRecord = {
      id: makeId('ep'),
      summary,
      category,
      project_name: projectName,
      tags,
      created_at: nowIso(),
    };
    this.state.episodes = [rec, ...this.state.episodes].slice(0, 120);
  }

  public getSnapshot(config: ConnectionConfig | null): BrowserSnapshot {
    const counts = countEntities(this.state.entities);
    const hasKey = Boolean(config?.geminiApiKey.trim());
    const liveModel = config ? getDisplayLiveModel(config) : 'Auto · Best Gemini 4';
    const reasoningModel = config ? getDisplayReasoningModel(config) : 'Auto · Best Gemini 4';
    const assistantState: AssistantState =
      this.state.pendingApprovals.length > 0 ? 'awaiting_approval' : 'standby';

    const working = {
      active_window: 'Browser HUD (GitHub Pages)',
      active_project:
        this.state.entities.find((e) => e.entity_type === 'project')?.name ?? null,
      deep_work_mode: this.state.deepWorkMode,
      deep_work_label: this.state.deepWorkLabel,
      assistant_state: assistantState,
      recent_turn_count: this.state.events.filter((e) => e.type === 'transcript').length,
    };

    const jobs: DaemonJob[] = [
      {
        id: 'workspace_watcher',
        name: 'Workspace & Project Audit',
        next_run_time: 'On demand (Browser OS)',
        last_run: this.state.daemonLastRuns.workspace_watcher ?? null,
      },
      {
        id: 'schedule_guard',
        name: 'Task & Routine Guard',
        next_run_time: 'On demand (Browser OS)',
        last_run: this.state.daemonLastRuns.schedule_guard ?? null,
      },
      {
        id: 'daily_debrief',
        name: 'Daily Debrief & Planner',
        next_run_time: 'On demand (Browser OS)',
        last_run: this.state.daemonLastRuns.daily_debrief ?? null,
      },
    ];

    const health: HealthResponse = {
      status: 'online',
      assistant: 'Zephaniah',
      live_session: {
        mode: hasKey ? 'browser_gemini' : 'browser_local',
        live_model: liveModel,
        reasoning_model: reasoningModel,
        voice_name: 'Browser TTS',
        live_stream_active: false,
        assistant_state: assistantState,
      },
      wake_word: {
        wakeword_name: 'Zephaniah',
        mode: 'browser',
        hardware_active: false,
        threshold: 0.55,
        last_detection_at: null,
      },
      daemons: {
        enabled: true,
        running: true,
        jobs,
      },
      memory: {
        active_backend: 'browser',
        sqlite_path: 'localStorage',
        redis_connected: false,
        supabase_configured: false,
        mongodb_configured: false,
        entity_counts: counts,
        episodic_count: this.state.episodes.length,
        working_context: working,
      },
      onboarding: { ...this.state.onboarding },
      tools_registered: BROWSER_TOOLS.length,
      pending_approvals: [...this.state.pendingApprovals],
      hud_clients: 1,
    };

    const memory: MemoryOverview = {
      working,
      knowledge_graph: {
        entities: [...this.state.entities],
        edges: [],
        counts,
      },
      recent_episodes: [...this.state.episodes],
      tasks: [...this.state.tasks],
      routines: [...this.state.routines],
      calendar: [],
      drafts: [],
      integrations: [],
      onboarding: { ...this.state.onboarding },
    };

    return {
      health,
      memory,
      tools: BROWSER_TOOLS,
      events: [...this.state.events],
      pendingApprovals: [...this.state.pendingApprovals],
    };
  }

  public toggleDeepWork(enabled: boolean, config: ConnectionConfig): BrowserSnapshot {
    this.state.deepWorkMode = enabled;
    this.state.deepWorkLabel = enabled ? 'Focused Engineering' : '';
    persistState(this.state);
    return this.getSnapshot(config);
  }

  public searchMemory(query: string): { episodes: EpisodicRecord[] } {
    const q = query.trim();
    if (!q) return { episodes: this.state.episodes.slice(0, 8) };

    const episodeHits: EpisodicRecord[] = this.state.episodes
      .map((ep) => ({
        ...ep,
        score: scoreTextMatch(`${ep.summary} ${ep.category} ${ep.project_name ?? ''} ${ep.tags.join(' ')}`, q),
      }))
      .filter((ep) => (ep.score ?? 0) > 0);

    // Also surface matching projects & tasks as synthetic recall items
    const entityHits: EpisodicRecord[] = this.state.entities
      .map((ent) => ({
        id: `hit_${ent.id}`,
        summary: `${ent.entity_type.toUpperCase()}: ${ent.name}${ent.description ? ` — ${ent.description}` : ''}`,
        category: ent.entity_type,
        project_name: ent.entity_type === 'project' ? ent.name : null,
        tags: [ent.entity_type],
        created_at: ent.updated_at,
        score: scoreTextMatch(`${ent.name} ${ent.description} ${ent.entity_type}`, q),
      }))
      .filter((ep) => (ep.score ?? 0) > 0);

    const taskHits: EpisodicRecord[] = this.state.tasks
      .map((t) => ({
        id: `hit_${t.id}`,
        summary: `TASK (${t.status}): ${t.title}`,
        category: 'task',
        project_name: t.project_name,
        tags: ['task', t.priority],
        created_at: nowIso(),
        score: scoreTextMatch(`${t.title} ${t.description} ${t.project_name ?? ''}`, q),
      }))
      .filter((ep) => (ep.score ?? 0) > 0);

    const combined = [...episodeHits, ...entityHits, ...taskHits]
      .sort((a, b) => (b.score ?? 0) - (a.score ?? 0))
      .slice(0, 12);

    return { episodes: combined };
  }

  public runDaemonNow(jobId: string, config: ConnectionConfig): CommandTurnOutput {
    const openTasks = this.state.tasks.filter((t) => t.status !== 'completed');
    const projects = this.state.entities.filter((e) => e.entity_type === 'project');
    let summary = '';
    const findings: string[] = [];

    if (jobId === 'workspace_watcher') {
      summary =
        projects.length > 0
          ? `Tracking ${projects.length} project(s) in browser memory: ${projects.map((p) => p.name).join(', ')}.`
          : 'No projects registered yet. Say "Register project <name>" to start tracking your workspace.';
      if (projects.length === 0) findings.push('Knowledge graph is still a blank slate.');
    } else if (jobId === 'schedule_guard') {
      summary =
        openTasks.length > 0
          ? `${openTasks.length} open task(s) in your queue. Next up: "${openTasks[0].title}".`
          : 'Schedule is clear — no open tasks or blockers queued.';
    } else {
      const done = this.state.tasks.filter((t) => t.status === 'completed').length;
      summary = `Daily Debrief: ${projects.length} active project(s), ${done} completed task(s), ${openTasks.length} remaining, and ${this.state.episodes.length} memory entries indexed.`;
    }

    this.state.daemonLastRuns[jobId] = {
      ok: true,
      daemon: jobId,
      timestamp: nowIso(),
      severity: 'info',
      summary,
      findings,
    };

    const alertEv = this.pushEvent('daemon_alert', {
      daemon: jobId,
      severity: 'info',
      summary,
    });
    persistState(this.state);

    return {
      emittedEvents: [alertEv],
      assistantState: this.state.pendingApprovals.length > 0 ? 'awaiting_approval' : 'standby',
      snapshot: this.getSnapshot(config),
    };
  }

  public resolveApproval(
    approvalId: string,
    approved: boolean,
    resolvedBy: string,
    config: ConnectionConfig
  ): CommandTurnOutput {
    const target = this.state.pendingApprovals.find((p) => p.approval_id === approvalId);
    this.state.pendingApprovals = this.state.pendingApprovals.filter(
      (p) => p.approval_id !== approvalId
    );
    const emitted: HudEvent[] = [];

    if (!target) {
      persistState(this.state);
      return {
        emittedEvents: emitted,
        assistantState: 'standby',
        snapshot: this.getSnapshot(config),
      };
    }

    emitted.push(
      this.pushEvent('approval_resolved', {
        approval_id: approvalId,
        tool_name: target.tool_name,
        approved,
        resolved_by: resolvedBy,
      })
    );

    const spokenTool = target.tool_name.replace(/_/g, ' ');
    let spoken = '';
    if (approved) {
      const to = String(target.arguments.recipient || target.arguments.to || 'recipient');
      const subject = String(target.arguments.subject || 'Zephaniah Dispatch');
      const note = `Authorized Tier 3 action (${target.tool_name}) for ${to} — "${subject}". Connect a Render/local backend in Settings to dispatch live outbound mail.`;
      this.addEpisode(`Authorized ${target.tool_name} -> ${to}: ${subject}`, 'communication');
      emitted.push(
        this.pushEvent('tool_completed', {
          tool_name: target.tool_name,
          module: target.module,
          tier: 3,
          ok: true,
          arguments: target.arguments,
          summary: note,
          result: { status: 'authorized_in_browser', simulated: true, to, subject },
        })
      );
      spoken = `Authorization confirmed for ${spokenTool}, and I've logged it in your memory. Whenever you want live outbound delivery wired up, just connect your Render or local backend in Settings.`;
    } else {
      emitted.push(
        this.pushEvent('tool_blocked', {
          tool_name: target.tool_name,
          module: target.module,
          tier: 3,
          ok: false,
          arguments: target.arguments,
          reason: `Aborted by ${resolvedBy}.`,
        })
      );
      spoken = `Understood, I've aborted ${spokenTool} and nothing was sent.`;
    }

    emitted.push(
      this.pushEvent('transcript', {
        role: 'assistant',
        content: spoken,
      })
    );

    persistState(this.state);
    return {
      emittedEvents: emitted,
      spokenText: spoken,
      assistantState: this.state.pendingApprovals.length > 0 ? 'awaiting_approval' : 'standby',
      snapshot: this.getSnapshot(config),
    };
  }

  private executeBrowserTool(
    toolName: string,
    args: Record<string, unknown>,
    emitted: HudEvent[]
  ): { ok: boolean; summary: string; data?: Record<string, unknown>; awaitingApproval?: boolean } {
    if (toolName === 'register_project') {
      const name = String(args.name || '').trim() || 'Untitled Project';
      const description = String(args.description || '').trim();
      const localPath = String(args.path || args.local_path || '').trim();
      const existingIdx = this.state.entities.findIndex(
        (e) => e.entity_type === 'project' && e.name.toLowerCase() === name.toLowerCase()
      );
      const entity: KnowledgeEntity = {
        id: existingIdx >= 0 ? this.state.entities[existingIdx].id : makeId('ent'),
        entity_type: 'project',
        name,
        description: description || 'Tracked active workspace project.',
        attributes: localPath ? { local_path: localPath } : {},
        updated_at: nowIso(),
      };
      if (existingIdx >= 0) {
        this.state.entities[existingIdx] = entity;
      } else {
        this.state.entities = [entity, ...this.state.entities];
      }
      this.addEpisode(
        `Registered project "${name}"${localPath ? ` (${localPath})` : ''}.`,
        'project',
        name,
        ['project']
      );
      const summary = `Registered project "${name}" in browser knowledge graph.`;
      emitted.push(
        this.pushEvent('tool_completed', {
          tool_name: 'register_project',
          module: 'browser.onboarding',
          tier: 2,
          ok: true,
          arguments: args,
          summary,
          result: entity,
        })
      );
      return { ok: true, summary, data: { entity } };
    }

    if (toolName === 'add_task') {
      const title = String(args.title || '').trim();
      const priority = String(args.priority || 'medium').toLowerCase();
      const projectName = args.project_name ? String(args.project_name) : null;
      const task: TaskItem = {
        id: makeId('task'),
        title: title || 'Untitled task',
        description: String(args.description || ''),
        project_name: projectName,
        status: 'open',
        priority: ['high', 'medium', 'low'].includes(priority) ? priority : 'medium',
        due_at: args.due_at ? String(args.due_at) : null,
        is_milestone: Boolean(args.is_milestone),
      };
      this.state.tasks = [task, ...this.state.tasks];
      this.addEpisode(`Added task: ${task.title} (${task.priority}).`, 'task', projectName, ['task']);
      const summary = `Added task "${task.title}" (${task.priority} priority).`;
      emitted.push(
        this.pushEvent('tool_completed', {
          tool_name: 'add_task',
          module: 'browser.productivity',
          tier: 2,
          ok: true,
          arguments: args,
          summary,
          result: task,
        })
      );
      return { ok: true, summary, data: { task } };
    }

    if (toolName === 'complete_task') {
      const query = String(args.title || '').trim().toLowerCase();
      const match = this.state.tasks.find(
        (t) => t.status !== 'completed' && (!query || t.title.toLowerCase().includes(query))
      );
      if (!match) {
        return { ok: false, summary: 'No matching open task found.' };
      }
      match.status = 'completed';
      this.addEpisode(`Completed task: ${match.title}.`, 'task', match.project_name, ['completed']);
      const summary = `Marked "${match.title}" complete.`;
      emitted.push(
        this.pushEvent('tool_completed', {
          tool_name: 'complete_task',
          module: 'browser.productivity',
          tier: 2,
          ok: true,
          arguments: args,
          summary,
          result: match,
        })
      );
      return { ok: true, summary, data: { task: match } };
    }

    if (toolName === 'save_note') {
      const content = String(args.content || args.note || '').trim();
      const category = String(args.category || 'note').trim();
      const entityType = String(args.entity_type || '').trim();
      if (entityType && args.name) {
        this.state.entities = [
          {
            id: makeId('ent'),
            entity_type: entityType,
            name: String(args.name),
            description: content,
            attributes: {},
            updated_at: nowIso(),
          },
          ...this.state.entities,
        ];
      }
      this.addEpisode(content || 'Saved note.', category, null, [category]);
      const summary = `Saved to episodic memory (${category}).`;
      emitted.push(
        this.pushEvent('tool_completed', {
          tool_name: 'save_note',
          module: 'browser.memory',
          tier: 2,
          ok: true,
          arguments: args,
          summary,
        })
      );
      return { ok: true, summary };
    }

    if (toolName === 'update_profile') {
      if (args.name) this.state.profile.name = String(args.name).trim();
      if (args.focus) this.state.profile.focus = String(args.focus).trim();
      this.addEpisode(
        `Updated user profile: ${[this.state.profile.name, this.state.profile.focus].filter(Boolean).join(' · ')}`,
        'onboarding'
      );
      const summary = 'Updated local profile context.';
      emitted.push(
        this.pushEvent('tool_completed', {
          tool_name: 'update_profile',
          module: 'browser.onboarding',
          tier: 2,
          ok: true,
          arguments: args,
          summary,
        })
      );
      return { ok: true, summary, data: { profile: this.state.profile } };
    }

    if (toolName === 'morning_briefing' || toolName === 'daily_debrief') {
      const projects = this.state.entities.filter((e) => e.entity_type === 'project');
      const openTasks = this.state.tasks.filter((t) => t.status !== 'completed');
      const completedTasks = this.state.tasks.filter((t) => t.status === 'completed');
      const nowStr = new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
      const summary =
        toolName === 'morning_briefing'
          ? `Briefing at ${nowStr}: ${projects.length} active project(s), ${openTasks.length} open task(s).`
          : `Debrief at ${nowStr}: ${completedTasks.length} completed, ${openTasks.length} open, ${this.state.episodes.length} memory entries.`;
      emitted.push(
        this.pushEvent('tool_completed', {
          tool_name: toolName,
          module: 'browser.daily_os',
          tier: 1,
          ok: true,
          arguments: args,
          summary,
          result: {
            projects: projects.map((p) => p.name),
            open_tasks: openTasks.map((t) => `${t.title} (${t.priority})`),
            completed_count: completedTasks.length,
            deep_work_mode: this.state.deepWorkMode,
          },
        })
      );
      return {
        ok: true,
        summary,
        data: {
          time: nowStr,
          projects: projects.map((p) => p.name),
          open_tasks: openTasks.map((t) => t.title),
          completed_count: completedTasks.length,
        },
      };
    }

    if (toolName === 'send_email') {
      const recipient = String(args.recipient || args.to || 'ops@example.com').trim();
      const subject = String(args.subject || 'Outbound message').trim();
      const body = String(args.body || '').trim();
      const approval: PendingApproval = {
        approval_id: makeId('apr'),
        tool_name: 'send_email',
        module: 'browser.communications',
        tier: 3,
        arguments: { recipient, subject, body: body || '(Draft ready for confirmation)' },
        risk_summary: `Outbound external communication to ${recipient} ("${subject}") requires explicit Tier 3 confirmation before dispatch.`,
        created_at: nowIso(),
        expires_at: new Date(Date.now() + 120_000).toISOString(),
        status: 'pending',
      };
      this.state.pendingApprovals = [approval, ...this.state.pendingApprovals];
      emitted.push(
        this.pushEvent('approval_required', approval as unknown as Record<string, unknown>)
      );
      return {
        ok: true,
        awaitingApproval: true,
        summary: `Paused at Tier 3 Gate awaiting confirmation to email ${recipient}.`,
        data: { approval_id: approval.approval_id, recipient, subject },
      };
    }

    return { ok: false, summary: `Unknown tool: ${toolName}` };
  }

  private buildContextSummary(): string {
    const projects = this.state.entities
      .filter((e) => e.entity_type === 'project')
      .map((p) => `- ${p.name}${p.description ? `: ${p.description}` : ''}`)
      .join('\n');
    const tasks = this.state.tasks
      .slice(0, 10)
      .map((t) => `- [${t.status === 'completed' ? 'x' : ' '}] ${t.title} (${t.priority})`)
      .join('\n');
    const episodes = this.state.episodes
      .slice(0, 8)
      .map((e) => `- (${e.category}) ${e.summary}`)
      .join('\n');

    return [
      `Current local time: ${new Date().toLocaleString()} (${this.state.profile.timezone})`,
      `User profile: ${this.state.profile.name || 'Unconfigured'} | Focus: ${this.state.profile.focus || 'Unconfigured'}`,
      `Deep Work Mode: ${this.state.deepWorkMode ? 'ACTIVE (keep responses brief)' : 'Off'}`,
      `Active Projects:\n${projects || '(None yet)'}`,
      `Tasks:\n${tasks || '(None yet)'}`,
      `Recent Episodic Memory:\n${episodes || '(Blank slate)'}`,
    ].join('\n\n');
  }

  private async runGeminiBrowserTurn(
    text: string,
    imageBase64: string | undefined,
    preferDeepReasoning: boolean,
    config: ConnectionConfig,
    emitted: HudEvent[]
  ): Promise<{ reply: string; awaitingApproval: boolean; modelUsed: string }> {
    const candidates = buildCandidateModels(
      preferDeepReasoning ? config.reasoningModel : config.liveModel,
      preferDeepReasoning ? config.resolvedReasoningModel : config.resolvedLiveModel,
      preferDeepReasoning
    );

    // Build short recent conversation history from prior transcript events (excluding the current turn already pushed)
    const priorTranscripts = this.state.events
      .slice(0, -1)
      .filter((e) => e.type === 'transcript')
      .slice(-12);

    const contents: Array<{ role: string; parts: Array<Record<string, unknown>> }> = [];
    for (const ev of priorTranscripts) {
      const role = ev.payload.role === 'assistant' ? 'model' : 'user';
      const content = String(ev.payload.content || '').trim();
      if (!content) continue;
      contents.push({ role, parts: [{ text: content }] });
    }

    const userParts: Array<Record<string, unknown>> = [];
    if (text.trim()) {
      userParts.push({ text: text.trim() });
    }
    if (imageBase64) {
      const match = /^data:([^;]+);base64,(.+)$/.exec(imageBase64);
      if (match) {
        userParts.push({
          inlineData: { mimeType: match[1], data: match[2] },
        });
      }
    }
    if (userParts.length === 0) {
      userParts.push({ text: 'Analyze the attached image.' });
    }
    contents.push({ role: 'user', parts: userParts });

    const functionDeclarations = [
      {
        name: 'register_project',
        description: 'Register or update an active user project in the Knowledge Graph.',
        parameters: {
          type: 'OBJECT',
          properties: {
            name: { type: 'STRING', description: 'Project name' },
            description: { type: 'STRING', description: 'Short project summary' },
            path: { type: 'STRING', description: 'Optional local path or repo URL' },
          },
          required: ['name'],
        },
      },
      {
        name: 'add_task',
        description: 'Add a task or milestone to the user task queue.',
        parameters: {
          type: 'OBJECT',
          properties: {
            title: { type: 'STRING', description: 'Task title' },
            priority: { type: 'STRING', description: 'high, medium, or low' },
            project_name: { type: 'STRING', description: 'Optional project name' },
          },
          required: ['title'],
        },
      },
      {
        name: 'complete_task',
        description: 'Mark an existing task as completed.',
        parameters: {
          type: 'OBJECT',
          properties: {
            title: { type: 'STRING', description: 'Partial or full title of the task' },
          },
          required: ['title'],
        },
      },
      {
        name: 'save_note',
        description: 'Save a note, preference, goal, or episodic memory entry.',
        parameters: {
          type: 'OBJECT',
          properties: {
            content: { type: 'STRING', description: 'Information to remember' },
            category: { type: 'STRING', description: 'Category such as note, goal, routine, preference' },
            entity_type: { type: 'STRING', description: 'Optional knowledge graph entity type (tool, goal, routine)' },
            name: { type: 'STRING', description: 'Optional short entity label if entity_type is provided' },
          },
          required: ['content'],
        },
      },
      {
        name: 'update_profile',
        description: 'Save the user name or primary focus discovered during conversation or onboarding.',
        parameters: {
          type: 'OBJECT',
          properties: {
            name: { type: 'STRING', description: 'User preferred name' },
            focus: { type: 'STRING', description: 'Main role or current focus' },
          },
        },
      },
      {
        name: 'morning_briefing',
        description: 'Gather active projects and open tasks for a morning executive briefing.',
        parameters: { type: 'OBJECT', properties: {} },
      },
      {
        name: 'daily_debrief',
        description: 'Gather completed/open tasks and memory stats for an evening debrief.',
        parameters: { type: 'OBJECT', properties: {} },
      },
      {
        name: 'send_email',
        description: 'Queue an outbound email behind a Tier 3 Confirmation Gate for explicit user approval.',
        parameters: {
          type: 'OBJECT',
          properties: {
            recipient: { type: 'STRING', description: 'Email recipient' },
            subject: { type: 'STRING', description: 'Email subject' },
            body: { type: 'STRING', description: 'Email message body' },
          },
          required: ['recipient', 'subject'],
        },
      },
    ];

    type GeminiPart = {
      text?: string;
      thought?: boolean;
      thoughtSignature?: string;
      functionCall?: { name: string; args?: Record<string, unknown> };
    };

    type GeminiResponse = {
      candidates?: Array<{
        content?: {
          parts?: GeminiPart[];
        };
      }>;
    };

    const extractVisibleText = (parts: GeminiPart[]): string =>
      parts
        .filter((p) => !p.thought && typeof p.text === 'string')
        .map((p) => p.text ?? '')
        .join('')
        .trim();

    const callApiForModel = async (
      modelId: string,
      turnContents: typeof contents
    ): Promise<{ ok: true; data: GeminiResponse } | { ok: false; status: number; errText: string }> => {
      const endpoint = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(modelId)}:generateContent`;
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'x-goog-api-key': config.geminiApiKey.trim(),
        },
        body: JSON.stringify({
          systemInstruction: {
            parts: [
              {
                text: `${ZEPHANIAH_SYSTEM_PERSONA}\n\n---\n\n${this.buildContextSummary()}`,
              },
            ],
          },
          contents: turnContents,
          tools: [{ functionDeclarations }],
        }),
      });
      if (!res.ok) {
        const errText = await res.text().catch(() => res.statusText);
        return { ok: false, status: res.status, errText };
      }
      return { ok: true, data: (await res.json()) as GeminiResponse };
    };

    let activeModel = candidates[0] || 'gemini-4-hydrogen';
    let firstData: GeminiResponse | null = null;
    let lastErr = '';

    for (const candidate of candidates) {
      const attempt = await callApiForModel(candidate, contents);
      if (attempt.ok) {
        activeModel = candidate;
        firstData = attempt.data;
        break;
      }
      lastErr = `Gemini API HTTP ${attempt.status} (${candidate}): ${attempt.errText.slice(0, 180)}`;
      if (!isModelAccessError(attempt.status, attempt.errText)) {
        throw new Error(lastErr);
      }
    }

    if (!firstData) {
      throw new Error(lastErr || 'No accessible Gemini model responded.');
    }

    const parts = firstData.candidates?.[0]?.content?.parts ?? [];
    const fnCalls = parts.filter((p) => p.functionCall);
    let awaitingApproval = false;

    if (fnCalls.length > 0) {
      const responseParts: Array<Record<string, unknown>> = [];
      for (const p of fnCalls) {
        const fc = p.functionCall!;
        const outcome = this.executeBrowserTool(fc.name, fc.args ?? {}, emitted);
        if (outcome.awaitingApproval) awaitingApproval = true;
        responseParts.push({
          functionResponse: {
            name: fc.name,
            response: outcome,
          },
        });
      }

      // Preserve raw model parts untouched so Gemini 4 thoughtSignature validation passes cleanly
      const secondContents = [
        ...contents,
        { role: 'model', parts: parts as Array<Record<string, unknown>> },
        { role: 'user', parts: responseParts },
      ];
      const secondAttempt = await callApiForModel(activeModel, secondContents);
      if (!secondAttempt.ok) {
        throw new Error(
          `Gemini API HTTP ${secondAttempt.status} (${activeModel}): ${secondAttempt.errText.slice(0, 180)}`
        );
      }
      const replyText = extractVisibleText(
        secondAttempt.data.candidates?.[0]?.content?.parts ?? []
      );
      return {
        reply: replyText || 'Done — your local memory and HUD have been updated.',
        awaitingApproval,
        modelUsed: activeModel,
      };
    }

    const replyText = extractVisibleText(parts);
    return {
      reply: replyText || 'I heard you, though Gemini returned an empty response. Try phrasing that again.',
      awaitingApproval,
      modelUsed: activeModel,
    };
  }

  private runLocalFallbackTurn(
    text: string,
    emitted: HudEvent[]
  ): { reply: string; awaitingApproval: boolean } {
    const clean = text.trim();
    const lower = clean.toLowerCase();
    const plural = (n: number, singular: string, pluralWord = `${singular}s`) =>
      `${n} ${n === 1 ? singular : pluralWord}`;

    // Active guided onboarding flow
    if (this.state.onboarding.active && !/^(exit|stop|skip)\s+onboarding/i.test(lower)) {
      if (this.state.onboarding.step_index === 0) {
        this.executeBrowserTool('update_profile', { name: clean, focus: clean }, emitted);
        this.state.onboarding.step_index = 1;
        return {
          reply: `Got it, I've saved that to your local profile. Next, what main project or workspace are you focused on right now?`,
          awaitingApproval: false,
        };
      }
      if (this.state.onboarding.step_index === 1) {
        this.executeBrowserTool('register_project', { name: clean }, emitted);
        this.state.onboarding.step_index = 2;
        return {
          reply: `I've registered ${clean} in your Knowledge Graph. One last thing: is there a daily routine or top priority you want me to keep on your radar?`,
          awaitingApproval: false,
        };
      }
      this.executeBrowserTool('add_task', { title: clean, priority: 'high' }, emitted);
      this.state.onboarding = { active: false, completed: true, step_index: 3 };
      return {
        reply: `Onboarding is all set, and your profile, project, and top priority are saved right here in your browser. Whenever you're ready for full Gemini 4 conversation, just open Settings and drop in your API key or Render backend URL.`,
        awaitingApproval: false,
      };
    }

    if (/start\s+onboarding|begin\s+onboarding|onboarding/i.test(lower)) {
      this.state.onboarding = { active: true, completed: false, step_index: 0 };
      return {
        reply: `Let's get you set up in Browser OS mode. First, what should I call you, and what are you mainly building or working on?`,
        awaitingApproval: false,
      };
    }

    // Tier 3 email gate
    const emailMatch = /send\s+(?:an?\s+)?email\s+to\s+([^\s,]+)(?:\s+(?:with|about|saying|:)\s+(.+))?/i.exec(clean);
    if (emailMatch || /\bsend email\b/i.test(lower)) {
      const recipient = emailMatch?.[1] || 'ops@example.com';
      const subject = emailMatch?.[2]?.trim() || 'Status Summary';
      this.executeBrowserTool('send_email', { recipient, subject, body: clean }, emitted);
      return {
        reply: `Hold on, sending an email to ${recipient} is a Tier 3 external action. Take a quick look at the confirmation card above and click Authorize, or simply say confirm or abort.`,
        awaitingApproval: true,
      };
    }

    // Register project
    const projMatch = /(?:register|add|create)\s+project\s+(.+?)(?:\s+in\s+(.+))?$/i.exec(clean);
    if (projMatch) {
      const name = projMatch[1].trim();
      const path = projMatch[2]?.trim() || '';
      this.executeBrowserTool('register_project', { name, path }, emitted);
      return {
        reply: `Locked in, ${name} is now active in your browser Knowledge Graph.`,
        awaitingApproval: false,
      };
    }

    // Add task
    const taskMatch = /^(?:add\s+task|todo|remind\s+me\s+to)\s+(.+)$/i.exec(clean);
    if (taskMatch) {
      const title = taskMatch[1].trim();
      this.executeBrowserTool('add_task', { title, priority: 'medium' }, emitted);
      return {
        reply: `I've added ${title} to your task queue.`,
        awaitingApproval: false,
      };
    }

    // Complete task
    const doneMatch = /^(?:complete|finish|done\s+with)\s+(?:task\s+)?(.+)$/i.exec(clean);
    if (doneMatch) {
      const res = this.executeBrowserTool('complete_task', { title: doneMatch[1].trim() }, emitted);
      return { reply: res.summary, awaitingApproval: false };
    }

    // Save note / remember
    const noteMatch = /^(?:remember|note|save\s+note)\s+(?:that\s+)?(.+)$/i.exec(clean);
    if (noteMatch) {
      this.executeBrowserTool('save_note', { content: noteMatch[1].trim(), category: 'note' }, emitted);
      return {
        reply: `Saved to your episodic memory, and you can search it anytime inside the Memory inspector.`,
        awaitingApproval: false,
      };
    }

    // Morning briefing
    if (/morning\s+briefing|briefing/i.test(lower)) {
      const res = this.executeBrowserTool('morning_briefing', {}, emitted);
      const projects = (res.data?.projects as string[]) ?? [];
      const openTasks = (res.data?.open_tasks as string[]) ?? [];
      const projText =
        projects.length > 0
          ? `Your active ${projects.length === 1 ? 'project is' : 'projects are'} ${projects.join(', ')}.`
          : `You don't have any projects registered yet, so feel free to tell me to register a project anytime.`;
      const taskText =
        openTasks.length > 0
          ? `You have ${plural(openTasks.length, 'open task')}, starting with ${openTasks[0]}.`
          : `Your task queue is completely clear right now.`;
      return {
        reply: `Good day${this.state.profile.name ? `, ${this.state.profile.name}` : ''}. ${projText} ${taskText}`,
        awaitingApproval: false,
      };
    }

    // Daily debrief
    if (/daily\s+debrief|debrief/i.test(lower)) {
      const res = this.executeBrowserTool('daily_debrief', {}, emitted);
      const openTasks = (res.data?.open_tasks as string[]) ?? [];
      const doneCount = Number(res.data?.completed_count ?? 0);
      return {
        reply: `Here's your daily debrief: you've completed ${plural(doneCount, 'task')}, with ${plural(openTasks.length, 'task')} still open and ${plural(this.state.episodes.length, 'episodic note')} recorded in memory.`,
        awaitingApproval: false,
      };
    }

    // Check projects
    if (/check\s+projects|list\s+projects|my\s+projects/i.test(lower)) {
      const projects = this.state.entities.filter((e) => e.entity_type === 'project');
      emitted.push(
        this.pushEvent('tool_completed', {
          tool_name: 'list_projects',
          module: 'browser.knowledge',
          tier: 1,
          ok: true,
          arguments: {},
          summary: `Found ${plural(projects.length, 'project')}.`,
          result: projects,
        })
      );
      return {
        reply:
          projects.length > 0
            ? `You currently have ${plural(projects.length, 'tracked project')}: ${projects.map((p) => p.name).join(', ')}.`
            : `You don't have any projects mapped yet. Just say register project followed by the name to add one.`,
        awaitingApproval: false,
      };
    }

    if (isFarewellUtterance(clean)) {
      const reply = /night/i.test(clean)
        ? "Goodnight. Standing down—just call my name whenever you need me."
        : "See you later. Standing down until you call me.";
      return { reply, awaitingApproval: false };
    }

    // Default helpful conversational response when no Gemini API key is set yet
    this.addEpisode(`User said: ${clean}`, 'conversation');
    return {
      reply: `I'm online in Browser OS standalone mode, ready for commands like start onboarding, register a project, add a task, or give me a morning briefing. Whenever you want full conversational AI, just open Settings in the top bar and paste your Gemini API key or Render backend URL.`,
      awaitingApproval: false,
    };
  }

  public async handleCommand(
    text: string,
    options: { imageBase64?: string; preferDeepReasoning?: boolean } | undefined,
    config: ConnectionConfig
  ): Promise<CommandTurnOutput> {
    const clean = text.trim();
    const emitted: HudEvent[] = [];
    const farewell = isFarewellUtterance(clean);

    // Voice/text confirmation shortcut when Tier 3 approval is pending
    if (this.state.pendingApprovals.length > 0) {
      const latest = this.state.pendingApprovals[0];
      if (CONFIRM_RE.test(clean)) {
        return this.resolveApproval(latest.approval_id, true, 'voice/hud', config);
      }
      if (DENY_RE.test(clean)) {
        return this.resolveApproval(latest.approval_id, false, 'voice/hud', config);
      }
    }

    emitted.push(
      this.pushEvent('transcript', {
        role: 'user',
        content: clean || '[Attached Vision Frame]',
      })
    );

    let reply = '';
    let awaitingApproval = false;
    let resolvedModel: { slot: 'live' | 'reasoning'; model: string } | undefined;

    if (config.geminiApiKey.trim()) {
      const useReasoning = Boolean(options?.preferDeepReasoning);
      try {
        const res = await this.runGeminiBrowserTurn(
          clean,
          options?.imageBase64,
          useReasoning,
          config,
          emitted
        );
        reply = res.reply;
        awaitingApproval = res.awaitingApproval;
        resolvedModel = {
          slot: useReasoning ? 'reasoning' : 'live',
          model: res.modelUsed,
        };
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Unknown Gemini API error';
        emitted.push(
          this.pushEvent('tool_blocked', {
            tool_name: 'gemini_browser_api',
            module: 'browser.live_session',
            tier: 1,
            ok: false,
            arguments: {
              model: useReasoning
                ? getDisplayReasoningModel(config)
                : getDisplayLiveModel(config),
            },
            reason: msg,
          })
        );
        reply = `I couldn't reach Gemini with your saved browser API key (${msg}). Double-check the key in Settings, or click "Detect Best" to verify your accessible models.`;
      }
    } else {
      const res = this.runLocalFallbackTurn(clean, emitted);
      reply = res.reply;
      awaitingApproval = res.awaitingApproval;
    }

    emitted.push(
      this.pushEvent('transcript', {
        role: 'assistant',
        content: reply,
        farewell,
      })
    );

    persistState(this.state);
    const snapshotConfig = resolvedModel
      ? {
          ...config,
          ...(resolvedModel.slot === 'reasoning'
            ? { resolvedReasoningModel: resolvedModel.model }
            : { resolvedLiveModel: resolvedModel.model }),
        }
      : config;

    return {
      emittedEvents: emitted,
      spokenText: reply,
      assistantState:
        awaitingApproval || this.state.pendingApprovals.length > 0
          ? 'awaiting_approval'
          : farewell
            ? 'idle'
            : 'standby',
      farewell,
      snapshot: this.getSnapshot(snapshotConfig),
      resolvedModel,
    };
  }
}
