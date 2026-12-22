import type { SmartLightsStatus } from './lib/smartLightsClient';

export type AssistantState =
  | 'idle'
  | 'standby'
  | 'listening'
  | 'reasoning'
  | 'speaking'
  | 'awaiting_approval';

export interface PendingApproval {
  approval_id: string;
  tool_name: string;
  module: string;
  tier: number;
  arguments: Record<string, unknown>;
  risk_summary: string;
  created_at: string;
  expires_at: string;
  status: 'pending' | 'approved' | 'denied' | 'expired';
  resolved_by?: string | null;
}

export interface HudEvent {
  id: string;
  type:
    | 'transcript'
    | 'tool_started'
    | 'tool_completed'
    | 'tool_blocked'
    | 'approval_required'
    | 'approval_resolved'
    | 'daemon_alert'
    | 'wake_word_detected'
    | 'barge_in'
    | 'state_change'
    | 'deep_work_changed'
    | 'memory_updated'
    | 'workspace_file_event'
    | 'smart_lights_updated'
    | 'audio_level'
    | 'history_sync'
    | 'state_snapshot';
  timestamp: string;
  payload: Record<string, unknown>;
}

export interface DaemonJob {
  id: string;
  name: string;
  next_run_time: string | null;
  last_run?: {
    ok: boolean;
    daemon: string;
    timestamp: string;
    severity: string;
    summary: string;
    findings?: string[];
    warnings?: string[];
    plan?: string[];
  } | null;
}

export interface HealthResponse {
  status: string;
  assistant: string;
  live_session: {
    mode: string;
    live_model: string;
    reasoning_model: string;
    voice_name: string;
    live_stream_active: boolean;
    assistant_state: AssistantState;
  };
  wake_word: {
    wakeword_name: string;
    mode: string;
    hardware_active: boolean;
    threshold: number;
    last_detection_at: string | null;
  };
  daemons: {
    enabled: boolean;
    running: boolean;
    jobs: DaemonJob[];
  };
  memory: {
    active_backend: string;
    sqlite_path: string;
    redis_connected: boolean;
    supabase_configured: boolean;
    mongodb_configured: boolean;
    entity_counts: Record<string, number>;
    episodic_count: number;
    working_context: {
      active_window: string;
      active_project: string | null;
      deep_work_mode: boolean;
      deep_work_label: string;
      assistant_state: AssistantState;
      recent_turn_count: number;
    };
  };
  onboarding: {
    active: boolean;
    completed: boolean;
    step_index?: number;
  };
  smart_lights?: SmartLightsStatus;
  tools_registered: number;
  pending_approvals: PendingApproval[];
  hud_clients: number;
}

export interface KnowledgeEntity {
  id: string;
  entity_type: string;
  name: string;
  description: string;
  attributes: Record<string, unknown>;
  updated_at: string;
}

export interface EpisodicRecord {
  id: string;
  summary: string;
  category: string;
  project_name: string | null;
  tags: string[];
  created_at: string;
  score?: number;
}

export interface TaskItem {
  id: string;
  title: string;
  description: string;
  project_name: string | null;
  status: string;
  priority: string;
  due_at: string | null;
  is_milestone: boolean;
}

export interface RoutineItem {
  id: string;
  name: string;
  cadence: string;
  scheduled_time: string;
  category: string;
  streak: number;
  last_completed_at: string | null;
}

export interface MemoryOverview {
  working: HealthResponse['memory']['working_context'];
  knowledge_graph: {
    entities: KnowledgeEntity[];
    edges: Array<{ id: string; source_id: string; target_id: string; relation: string }>;
    counts: Record<string, number>;
  };
  recent_episodes: EpisodicRecord[];
  tasks: TaskItem[];
  routines: RoutineItem[];
  calendar: Array<{
    id: string;
    title: string;
    start_time: string;
    end_time: string;
    location: string;
    event_type: string;
  }>;
  drafts: Array<{
    id: string;
    channel: string;
    recipient: string;
    subject: string;
    status: string;
  }>;
  integrations: Array<{
    id: string;
    name: string;
    adapter_type: string;
    endpoint_url: string;
    last_status: string;
  }>;
  onboarding: {
    active: boolean;
    completed: boolean;
    step_index?: number;
  };
}

export interface ToolSpecManifest {
  name: string;
  module: string;
  tier: number;
  description: string;
}
