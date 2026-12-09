import React, { useState } from 'react';
import {
  Activity,
  Brain,
  Play,
  Search,
  Shield,
} from 'lucide-react';
import type {
  DaemonJob,
  EpisodicRecord,
  MemoryOverview,
  ToolSpecManifest,
} from '../types';

interface KnowledgePanelProps {
  memory: MemoryOverview | null;
  daemons: DaemonJob[];
  tools: ToolSpecManifest[];
  onRunDaemon: (jobId: string) => Promise<void>;
  onSearchMemory: (query: string) => Promise<{ episodes?: EpisodicRecord[] } | null>;
}

type TabKey = 'memory' | 'daemons' | 'guardrails';

export const KnowledgePanel: React.FC<KnowledgePanelProps> = ({
  memory,
  daemons,
  tools,
  onRunDaemon,
  onSearchMemory,
}) => {
  const [tab, setTab] = useState<TabKey>('memory');
  const [searchQuery, setSearchQuery] = useState('');
  const [searchHits, setSearchHits] = useState<EpisodicRecord[] | null>(null);
  const [runningDaemon, setRunningDaemon] = useState<string | null>(null);

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) {
      setSearchHits(null);
      return;
    }
    const res = await onSearchMemory(searchQuery);
    setSearchHits(res?.episodes ?? []);
  };

  const handleTriggerDaemon = async (jobId: string) => {
    setRunningDaemon(jobId);
    try {
      await onRunDaemon(jobId);
    } finally {
      setRunningDaemon(null);
    }
  };

  const entities = memory?.knowledge_graph.entities ?? [];
  const projects = entities.filter((e) => e.entity_type === 'project');
  const otherEntities = entities.filter((e) => e.entity_type !== 'project');
  const episodes = searchHits !== null ? searchHits : memory?.recent_episodes ?? [];

  return (
    <aside
      id="zephaniah-inspector-panel"
      className="flex h-full w-full flex-col border-l border-white/[0.08] bg-[#0e1116]/95"
    >
      {/* Tab switcher */}
      <div className="flex items-center border-b border-white/[0.08] px-3 pt-2.5">
        {(
          [
            { key: 'memory', label: 'Memory', icon: Brain },
            { key: 'daemons', label: 'Daemons', icon: Activity },
            { key: 'guardrails', label: 'Guardrails', icon: Shield },
          ] as const
        ).map(({ key, label, icon: Icon }) => {
          const active = tab === key;
          return (
            <button
              key={key}
              id={`inspector-tab-${key}`}
              type="button"
              onClick={() => setTab(key)}
              className={`flex items-center gap-1.5 border-b-2 px-3 pb-2.5 text-xs font-medium transition-colors ${
                active
                  ? 'border-[#d8a657] text-[#eceff3]'
                  : 'border-transparent text-[#8e96a4] hover:text-[#cfd5de]'
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </button>
          );
        })}
      </div>

      {/* Tab Content */}
      <div className="flex-1 overflow-y-auto p-3.5 space-y-4">
        {tab === 'memory' && (
          <>
            {/* Semantic Recall Search */}
            <form onSubmit={handleSearch} className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-[#616977]" />
              <input
                id="memory-search-input"
                type="text"
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  if (!e.target.value.trim()) setSearchHits(null);
                }}
                placeholder="Search episodic vector memory…"
                className="w-full rounded-md bg-[#141820] border border-white/[0.08] py-1.5 pl-8 pr-3 text-xs text-[#eceff3] placeholder-[#616977] focus:border-[#d8a657]/45 focus:outline-none"
              />
            </form>

            {/* Tier 3: Semantic Knowledge Graph — Projects */}
            <section>
              <div className="flex items-center justify-between">
                <h3 className="font-mono-tech text-[10px] uppercase tracking-[0.16em] text-[#8e96a4]">
                  Semantic Graph · Projects ({projects.length})
                </h3>
              </div>
              {projects.length === 0 ? (
                <p className="mt-2 rounded-md bg-[#12161d] border border-white/[0.05] p-2.5 text-xs text-[#616977]">
                  Blank slate — no projects mapped yet. Say &ldquo;Start onboarding&rdquo; or
                  &ldquo;Register project &lt;name&gt;&rdquo;.
                </p>
              ) : (
                <div className="mt-2 space-y-1.5">
                  {projects.map((p) => (
                    <div
                      key={p.id}
                      className="rounded-md bg-[#141820] border border-white/[0.07] px-3 py-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-[#eceff3]">{p.name}</span>
                        <span className="font-mono-tech text-[10px] text-[#5fa6a2]">ACTIVE</span>
                      </div>
                      {p.description && (
                        <p className="mt-0.5 text-[11px] text-[#949da9] line-clamp-2">
                          {p.description}
                        </p>
                      )}
                      {Boolean(p.attributes?.local_path) && (
                        <p className="mt-1 font-mono-tech text-[10px] text-[#616977] truncate">
                          {String(p.attributes.local_path)}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Other Knowledge Graph Entities */}
            {otherEntities.length > 0 && (
              <section>
                <h3 className="font-mono-tech text-[10px] uppercase tracking-[0.16em] text-[#8e96a4]">
                  Tools, Goals &amp; Routines ({otherEntities.length})
                </h3>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {otherEntities.slice(0, 18).map((ent) => (
                    <span
                      key={ent.id}
                      className="inline-flex items-center gap-1 rounded bg-[#141820] border border-white/[0.07] px-2 py-0.5 text-[11px] text-[#cfd5de]"
                    >
                      <span className="font-mono-tech text-[9px] uppercase text-[#d8a657]">
                        {ent.entity_type}
                      </span>
                      {ent.name}
                    </span>
                  ))}
                </div>
              </section>
            )}

            {/* Tasks Queue */}
            {(memory?.tasks?.length ?? 0) > 0 && (
              <section>
                <h3 className="font-mono-tech text-[10px] uppercase tracking-[0.16em] text-[#8e96a4]">
                  Active Tasks &amp; Milestones ({memory?.tasks.length})
                </h3>
                <div className="mt-2 space-y-1.5">
                  {memory?.tasks.slice(0, 6).map((t) => (
                    <div
                      key={t.id}
                      className="flex items-center justify-between gap-2 rounded bg-[#12161d] border border-white/[0.06] px-2.5 py-1.5 text-xs"
                    >
                      <span
                        className={
                          t.status === 'completed'
                            ? 'line-through text-[#616977]'
                            : 'text-[#cfd5de]'
                        }
                      >
                        {t.title}
                      </span>
                      <span className="font-mono-tech text-[10px] uppercase text-[#8e96a4]">
                        {t.priority}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* Tier 2: Episodic Memory */}
            <section>
              <h3 className="font-mono-tech text-[10px] uppercase tracking-[0.16em] text-[#8e96a4]">
                {searchHits !== null
                  ? `Vector Search Matches (${episodes.length})`
                  : `Episodic Memory (${episodes.length})`}
              </h3>
              {episodes.length === 0 ? (
                <p className="mt-2 text-xs text-[#616977]">No episodic summaries indexed yet.</p>
              ) : (
                <div className="mt-2 space-y-1.5">
                  {episodes.slice(0, 8).map((ep) => (
                    <div
                      key={ep.id}
                      className="rounded-md bg-[#12161d] border border-white/[0.06] px-2.5 py-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono-tech text-[10px] uppercase text-[#5fa6a2]">
                          {ep.category}
                        </span>
                        {ep.score !== undefined && (
                          <span className="font-mono-tech text-[10px] text-[#d8a657]">
                            sim {ep.score.toFixed(2)}
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-[11px] leading-relaxed text-[#b2bac6]">{ep.summary}</p>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </>
        )}

        {tab === 'daemons' && (
          <div className="space-y-2.5">
            <p className="text-xs leading-relaxed text-[#949da9]">
              Proactive background daemons evaluate configured rules silently and surface alerts only
              when high-value events occur.
            </p>
            {daemons.map((job) => (
              <div
                key={job.id}
                className="rounded-lg bg-[#141820] border border-white/[0.07] p-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h4 className="text-xs font-semibold text-[#eceff3]">{job.name}</h4>
                    <p className="mt-0.5 font-mono-tech text-[10px] text-[#616977]">
                      {job.id === 'workspace_watcher'
                        ? 'Interval: every 5 min'
                        : job.id === 'schedule_transit_guard'
                          ? 'Interval: every 15 min'
                          : 'Cron: daily 20:00'}
                    </p>
                  </div>
                  <button
                    id={`run-daemon-${job.id}`}
                    type="button"
                    disabled={runningDaemon === job.id}
                    onClick={() => handleTriggerDaemon(job.id)}
                    className="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded bg-white/[0.06] px-2.5 py-1 font-mono-tech text-[10px] text-[#eceff3] hover:bg-[#d8a657] hover:text-[#0b0d10] transition-colors disabled:opacity-50"
                  >
                    <Play className="h-2.5 w-2.5 shrink-0" />
                    Run Now
                  </button>
                </div>
                {job.last_run && (
                  <p className="mt-2 border-t border-white/[0.06] pt-2 text-[11px] leading-relaxed text-[#949da9]">
                    {job.last_run.summary}
                  </p>
                )}
              </div>
            ))}
          </div>
        )}

        {tab === 'guardrails' && (
          <div className="space-y-3">
            {[
              {
                tier: 3,
                title: 'Tier 3 · External / Destructive (Requires Confirmation)',
                color: '#d96b52',
              },
              {
                tier: 2,
                title: 'Tier 2 · Local Mutation (Executes + HUD Log)',
                color: '#d8a657',
              },
              {
                tier: 1,
                title: 'Tier 1 · Autonomous Read / Compute',
                color: '#5fa6a2',
              },
            ].map((group) => {
              const items = tools.filter((t) => t.tier === group.tier);
              return (
                <section key={group.tier}>
                  <h3
                    className="font-mono-tech text-[10px] uppercase tracking-wider"
                    style={{ color: group.color }}
                  >
                    {group.title} ({items.length})
                  </h3>
                  <div className="mt-1.5 space-y-1">
                    {items.map((tool) => (
                      <div
                        key={tool.name}
                        className="rounded bg-[#12161d] border border-white/[0.05] px-2.5 py-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono-tech text-[11px] text-[#eceff3]">
                            {tool.name}
                          </span>
                          <span className="font-mono-tech text-[9px] text-[#616977]">
                            {tool.module}
                          </span>
                        </div>
                        <p className="mt-0.5 text-[10px] text-[#8e96a4]">{tool.description}</p>
                      </div>
                    ))}
                  </div>
                </section>
              );
            })}
          </div>
        )}
      </div>
    </aside>
  );
};
