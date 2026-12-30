"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  Brain,
  CheckCircle2,
  Clapperboard,
  Cloud,
  ExternalLink,
  Flame,
  Gauge,
  HardDrive,
  History,
  MessageSquare,
  Radar,
  RefreshCw,
  Scale,
  ShieldCheck,
  Sparkles,
  Trophy,
  Upload,
} from "lucide-react";
import type {
  AgentLogEntry,
  AnalyticsSnapshot,
  ChannelConfig,
  QuotaLog,
  RunSummary,
  TakeScore,
  TrendItem,
} from "@/lib/data";
import { getSupabaseBrowserClient } from "@/lib/supabase";

interface OverviewResponse {
  source: "supabase" | "local";
  dispatchMode: "github_actions" | "local_python";
  channel: ChannelConfig;
  quota: QuotaLog;
  runs: RunSummary[];
  trends: TrendItem[];
  agentLogs: AgentLogEntry[];
  analytics: AnalyticsSnapshot | null;
  authRequired: boolean;
}

const VIDEO_SLOTS = [
  { key: "best_take.mp4", label: "Best Take (Promoted)" },
  { key: "take_1.mp4", label: "Take 1" },
  { key: "take_2.mp4", label: "Take 2" },
  { key: "take_3.mp4", label: "Take 3" },
];

const PIPELINE_AGENTS = [
  { id: "scout", label: "Scout", icon: Radar },
  { id: "brain", label: "Brain", icon: Brain },
  { id: "creator", label: "Creator", icon: Clapperboard },
  { id: "judge", label: "Judge", icon: Scale },
  { id: "publisher", label: "Publisher", icon: Upload },
];

function getScoreValue(s: TakeScore, key: "hook" | "twist" | "visual" | "caption" | "safety"): number {
  if (key === "hook") return Number(s.hook ?? 0);
  if (key === "twist") return Number(s.twist_payoff ?? s.retention_pacing ?? 0);
  if (key === "visual") return Number(s.visual_story_clarity ?? s.visual_match ?? 0);
  if (key === "caption") return Number(s.caption_readability ?? 0);
  return Number(s.originality_safety ?? 0);
}

const CRITERIA: Array<{
  key: "hook" | "twist" | "visual" | "caption" | "safety";
  label: string;
}> = [
  { key: "hook", label: "Hook (30%)" },
  { key: "twist", label: "Twist / Payoff (25%)" },
  { key: "visual", label: "Visual Story Clarity (15%)" },
  { key: "caption", label: "Caption Readability (15%)" },
  { key: "safety", label: "Originality / Safety (15%)" },
];

function statusBadgeClasses(status: string): string {
  if (status === "published_public")
    return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
  if (status === "published_private")
    return "bg-sky-500/15 text-sky-300 border-sky-500/30";
  if (status === "judged")
    return "bg-amber-500/15 text-amber-300 border-amber-500/30";
  return "bg-zinc-500/15 text-zinc-300 border-zinc-500/30";
}

function formatStatusLabel(status: string): string {
  return status.replace(/_/g, " ").toUpperCase();
}

function agentDotClass(status?: string): string {
  if (status === "completed") return "bg-emerald-400";
  if (status === "started") return "bg-amber-400 animate-pulse";
  if (status === "error") return "bg-rose-500";
  if (status === "warning") return "bg-orange-400";
  return "bg-zinc-600";
}

export default function StudioDashboard() {
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [liveLogs, setLiveLogs] = useState<AgentLogEntry[]>([]);
  const [realtimeConnected, setRealtimeConnected] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [topicInput, setTopicInput] = useState("");
  const [apiToken, setApiToken] = useState("");
  const [busyAction, setBusyAction] = useState<null | "generate" | "approve">(null);
  const [banner, setBanner] = useState<{ kind: "ok" | "err" | "info"; text: string } | null>(
    null
  );

  const loadOverview = useCallback(async () => {
    try {
      const res = await fetch("/api/overview", { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = (await res.json()) as OverviewResponse;
      setData(json);
      setLiveLogs(json.agentLogs ?? []);
      setSelectedRunId((prev) =>
        prev && json.runs.some((r) => r.run_id === prev)
          ? prev
          : json.runs[0]?.run_id ?? null
      );
    } catch (err) {
      setBanner({
        kind: "err",
        text: `Failed to load dashboard overview: ${err instanceof Error ? err.message : String(err)}`,
      });
    }
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  // Subscribe to Supabase Realtime updates on agent_logs when configured
  useEffect(() => {
    const sb = getSupabaseBrowserClient();
    if (!sb) return;

    const channel = sb
      .channel("ultron-agent-logs")
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "agent_logs" },
        (payload) => {
          const row = payload.new as {
            id?: number;
            agent: string;
            status: string;
            message: string;
            run_id?: string | null;
            created_at: string;
          };
          setLiveLogs((prev) => [
            {
              id: row.id,
              agent: row.agent,
              status: row.status,
              message: row.message,
              run_id: row.run_id,
              timestamp: row.created_at,
            },
            ...prev,
          ].slice(0, 40));
          if (row.status === "completed" && (row.agent === "judge" || row.agent === "publisher" || row.agent === "supabase")) {
            loadOverview();
          }
        }
      )
      .subscribe((status) => {
        setRealtimeConnected(status === "SUBSCRIBED");
      });

    return () => {
      sb.removeChannel(channel);
    };
  }, [loadOverview]);

  const agentLatestStatus = useMemo(() => {
    const map: Record<string, AgentLogEntry | undefined> = {};
    for (const log of liveLogs) {
      const key = log.agent.toLowerCase();
      if (!map[key]) {
        map[key] = log;
      }
    }
    return map;
  }, [liveLogs]);

  const activeRun =
    data?.runs.find((r) => r.run_id === selectedRunId) ?? data?.runs[0] ?? null;

  const quotaPct = data
    ? Math.min(100, Math.round((data.quota.today_units_used / data.quota.daily_limit) * 100))
    : 0;

  async function handleGenerate(overrideTopic?: string) {
    const chosenTopic = (overrideTopic ?? topicInput).trim();
    if (overrideTopic) setTopicInput(overrideTopic);
    setBusyAction("generate");
    setBanner({
      kind: "info",
      text:
        data?.dispatchMode === "github_actions"
          ? `Dispatching GitHub Actions run${chosenTopic ? ` for "${chosenTopic}"` : ""}...`
          : `Generating 3 new takes${chosenTopic ? ` for "${chosenTopic}"` : ""} and running Judge...`,
    });
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (apiToken.trim()) headers["x-dashboard-token"] = apiToken.trim();
      const res = await fetch("/api/runs/generate", {
        method: "POST",
        headers,
        body: JSON.stringify({ topic: chosenTopic }),
      });
      const json = (await res.json()) as {
        ok?: boolean;
        error?: string;
        message?: string;
        mode?: string;
      };
      if (!res.ok || !json.ok) throw new Error(json.error || `HTTP ${res.status}`);
      if (!overrideTopic) setTopicInput("");
      setBanner({
        kind: "ok",
        text:
          json.mode === "github_actions"
            ? json.message || "GitHub Actions workflow dispatched! Watch live logs below."
            : "New run generated and judged successfully.",
      });
      await loadOverview();
    } catch (err) {
      setBanner({
        kind: "err",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusyAction(null);
    }
  }

  async function handleApprovePublish() {
    if (!activeRun) return;
    setBusyAction("approve");
    setBanner({
      kind: "info",
      text:
        data?.dispatchMode === "github_actions"
          ? `Dispatching live publish workflow for ${activeRun.run_id}...`
          : `Publishing ${activeRun.run_id} (best_take.mp4) live to YouTube...`,
    });
    try {
      const headers: Record<string, string> = {};
      if (apiToken.trim()) headers["x-dashboard-token"] = apiToken.trim();
      const res = await fetch(`/api/runs/${activeRun.run_id}/approve`, {
        method: "POST",
        headers,
      });
      const json = (await res.json()) as {
        ok?: boolean;
        error?: string;
        message?: string;
        mode?: string;
      };
      if (!res.ok || !json.ok) throw new Error(json.error || `HTTP ${res.status}`);
      setBanner({
        kind: "ok",
        text:
          json.mode === "github_actions"
            ? json.message || `Publish workflow dispatched for ${activeRun.run_id}.`
            : `Published ${activeRun.run_id} live!`,
      });
      await loadOverview();
    } catch (err) {
      setBanner({
        kind: "err",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusyAction(null);
    }
  }

  function resolveVideoSrc(run: RunSummary, filename: string): string {
    return run.video_urls?.[filename] || `/api/runs/${run.run_id}/video/${filename}`;
  }

  return (
    <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8 space-y-5">
      {/* Channel Header */}
      <header className="rounded-2xl border border-zinc-800/80 bg-zinc-950/90 p-5 shadow-xl">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-start gap-4">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-amber-500/15 text-amber-400 border border-amber-500/30">
              <Clapperboard className="h-6 w-6" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-xl font-bold tracking-tight text-white">
                  {data?.channel.channel_name ?? "CLIPS OF STORY"}
                </h1>
                <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 text-xs font-medium text-amber-300">
                  {data?.channel.channel_handle ?? "@STORYMASTERZAID"}
                </span>
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-300">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Shorts Only
                </span>
                <span className="inline-flex items-center gap-1 rounded-full border border-zinc-700 bg-zinc-900 px-2.5 py-0.5 text-[11px] font-medium text-zinc-300">
                  {data?.source === "supabase" ? (
                    <>
                      <Cloud className="h-3 w-3 text-sky-400" />
                      Supabase Cloud
                    </>
                  ) : (
                    <>
                      <HardDrive className="h-3 w-3 text-amber-400" />
                      Local Fallback
                    </>
                  )}
                </span>
              </div>
              <p className="mt-1 text-xs text-zinc-400 font-mono">
                Channel ID: {data?.channel.channel_id ?? "UCn2_fCacaM4v8gK5wHChBQQ"} · Privacy:{" "}
                <span className="text-zinc-200">{data?.channel.default_privacy ?? "private"}</span> · Dispatch:{" "}
                <span className="text-zinc-200">
                  {data?.dispatchMode === "github_actions" ? "GitHub Actions" : "Local Python"}
                </span>
              </p>
            </div>
          </div>

          {/* Quota Counter */}
          <div className="w-full lg:w-80 rounded-xl border border-zinc-800 bg-zinc-900/70 p-3.5">
            <div className="flex items-center justify-between text-xs">
              <span className="inline-flex items-center gap-1.5 text-zinc-300 font-medium">
                <Gauge className="h-3.5 w-3.5 text-amber-400" />
                Daily YouTube Quota
              </span>
              <span className="font-mono text-zinc-200">
                {data?.quota.today_units_used ?? 0} / {data?.quota.daily_limit ?? 10000}
              </span>
            </div>
            <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-zinc-800">
              <div
                className="h-full rounded-full bg-gradient-to-r from-amber-500 to-orange-500 transition-all"
                style={{ width: `${quotaPct}%` }}
              />
            </div>
            <div className="mt-1.5 flex items-center justify-between text-[11px] text-zinc-400">
              <span>Uploads today: {data?.quota.today_uploads ?? 0}</span>
              <span>{quotaPct}% used</span>
            </div>
          </div>
        </div>

        {/* 5-Agent Live Status Bar */}
        <div className="mt-5 grid grid-cols-2 gap-2.5 sm:grid-cols-5">
          {PIPELINE_AGENTS.map(({ id, label, icon: Icon }) => {
            const latest = agentLatestStatus[id];
            return (
              <div
                key={id}
                className="rounded-xl border border-zinc-800/80 bg-zinc-900/60 px-3 py-2.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-zinc-200">
                    <Icon className="h-3.5 w-3.5 text-amber-400" />
                    {label}
                  </span>
                  <span
                    className={`h-2 w-2 rounded-full ${agentDotClass(latest?.status)}`}
                    title={latest?.status ?? "idle"}
                  />
                </div>
                <p className="mt-1 truncate text-[10px] text-zinc-400">
                  {latest ? latest.message : "Idle"}
                </p>
              </div>
            );
          })}
        </div>

        {/* Live Action Controls */}
        <div className="mt-4 flex flex-col gap-3 border-t border-zinc-800/80 pt-4 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-1 flex-wrap items-center gap-2">
            <input
              type="text"
              value={topicInput}
              onChange={(e) => setTopicInput(e.target.value)}
              placeholder="Optional topic (blank = Scout + Brain auto-pick story angle)..."
              className="min-w-[240px] flex-1 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-sm text-white placeholder:text-zinc-500 focus:border-amber-500 focus:outline-none"
            />
            {data?.authRequired && (
              <input
                type="password"
                value={apiToken}
                onChange={(e) => setApiToken(e.target.value)}
                placeholder="DASHBOARD_API_TOKEN"
                className="w-48 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-sm text-white placeholder:text-zinc-500 focus:border-amber-500 focus:outline-none"
              />
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={loadOverview}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-sm font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
            >
              <RefreshCw className="h-4 w-4" />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => handleGenerate()}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3.5 py-2 text-sm font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-50"
            >
              <Sparkles className="h-4 w-4" />
              {busyAction === "generate" ? "Running..." : "Regenerate 3 Takes"}
            </button>
            <button
              type="button"
              onClick={handleApprovePublish}
              disabled={
                busyAction !== null ||
                !activeRun ||
                !activeRun.available_videos.includes("best_take.mp4") ||
                activeRun.status === "published_public"
              }
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
            >
              <Upload className="h-4 w-4" />
              {busyAction === "approve"
                ? "Publishing..."
                : activeRun?.status === "published_public"
                  ? "Already Live"
                  : "Approve & Publish"}
            </button>
          </div>
        </div>

        {/* Live Telemetry Ticker */}
        <div className="mt-3 flex items-center gap-2.5 overflow-hidden rounded-lg border border-zinc-800/90 bg-zinc-900/50 px-3 py-1.5 text-[11px]">
          <span className="inline-flex shrink-0 items-center gap-1 font-semibold text-amber-300">
            <Activity className="h-3.5 w-3.5" />
            {realtimeConnected ? "LIVE" : "LOGS"}
          </span>
          <span className="truncate font-mono text-zinc-300">
            {liveLogs[0]
              ? `[${liveLogs[0].agent}:${liveLogs[0].status}] ${liveLogs[0].message}`
              : "No agent telemetry events yet."}
          </span>
        </div>

        {banner && (
          <div
            className={`mt-3 rounded-lg border px-3 py-2 text-sm ${
              banner.kind === "ok"
                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                : banner.kind === "err"
                  ? "border-rose-500/30 bg-rose-500/10 text-rose-200"
                  : "border-amber-500/30 bg-amber-500/10 text-amber-200"
            }`}
          >
            {banner.text}
          </div>
        )}
      </header>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Sidebar: Run History + Trend Radar + Channel Snapshot */}
        <aside className="lg:col-span-3 space-y-4">
          {/* Trend Radar */}
          <div className="rounded-2xl border border-zinc-800/80 bg-zinc-950/90 p-4">
            <div className="flex items-center justify-between mb-3">
              <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-zinc-200">
                <Flame className="h-4 w-4 text-orange-400" />
                Trend Radar ({data?.trends.length ?? 0})
              </h2>
            </div>

            {!data || data.trends.length === 0 ? (
              <p className="text-xs text-zinc-400">
                Run <code className="rounded bg-zinc-900 px-1 py-0.5">python -m agents.scout</code> to load fresh trend signals.
              </p>
            ) : (
              <div className="space-y-2 max-h-[280px] overflow-y-auto pr-1">
                {data.trends.slice(0, 8).map((trend, idx) => (
                  <div
                    key={trend.trend_key ?? `${trend.title}-${idx}`}
                    className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-2.5 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <p className="text-xs font-medium text-zinc-100 line-clamp-2">
                        {trend.title}
                      </p>
                      <span className="shrink-0 rounded bg-orange-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-orange-300">
                        {trend.score}
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[10px] text-zinc-400">
                        {trend.source}
                      </span>
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => handleGenerate(trend.title)}
                        className="shrink-0 rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-300 hover:bg-amber-500/20 disabled:opacity-40"
                      >
                        Make This Short
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Run History */}
          <div className="rounded-2xl border border-zinc-800/80 bg-zinc-950/90 p-4">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-zinc-200">
              <History className="h-4 w-4 text-amber-400" />
              Run History ({data?.runs.length ?? 0})
            </h2>

            {!data || data.runs.length === 0 ? (
              <p className="text-xs text-zinc-400 leading-relaxed">
                No runs yet. Click <span className="text-amber-300">Regenerate 3 Takes</span> to start.
              </p>
            ) : (
              <div className="space-y-2 max-h-[360px] overflow-y-auto pr-1">
                {data.runs.map((run) => {
                  const selected = activeRun?.run_id === run.run_id;
                  return (
                    <button
                      key={run.run_id}
                      type="button"
                      onClick={() => setSelectedRunId(run.run_id)}
                      className={`w-full rounded-xl border p-3 text-left transition ${
                        selected
                          ? "border-amber-500/60 bg-amber-500/10"
                          : "border-zinc-800 bg-zinc-900/50 hover:border-zinc-700"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-[11px] text-zinc-400 truncate">
                          {run.run_id}
                        </span>
                        <span
                          className={`rounded-full border px-1.5 py-0.5 text-[10px] font-medium ${statusBadgeClasses(
                            run.status
                          )}`}
                        >
                          {formatStatusLabel(run.status)}
                        </span>
                      </div>
                      <p className="mt-1 text-xs font-medium text-zinc-100 line-clamp-2">
                        {run.topic}
                      </p>
                      {(run.pillar || run.episode_number) && (
                        <div className="mt-1 flex flex-wrap items-center gap-1">
                          {run.episode_number && (
                            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[9px] font-semibold text-amber-300">
                              PART {run.episode_number}/{run.total_episodes ?? 10}
                            </span>
                          )}
                          {run.pillar && (
                            <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[9px] text-zinc-300">
                              {run.pillar.replace(/_/g, " ")}
                            </span>
                          )}
                        </div>
                      )}
                      {run.decision && (
                        <p className="mt-1 text-[11px] text-amber-300">
                          Winner: {run.decision.winner} ({run.decision.winner_score}/100)
                        </p>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {data?.analytics && (
            <div className="rounded-2xl border border-zinc-800/80 bg-zinc-950/90 p-4 space-y-3">
              <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-zinc-200">
                <MessageSquare className="h-4 w-4 text-sky-400" />
                Channel Snapshot
              </h2>
              <div className="grid grid-cols-3 gap-2 text-center">
                <div className="rounded-lg bg-zinc-900 p-2">
                  <p className="text-sm font-bold text-white">
                    {data.analytics.channel_stats.subscribers.toLocaleString()}
                  </p>
                  <p className="text-[10px] text-zinc-400">Subs</p>
                </div>
                <div className="rounded-lg bg-zinc-900 p-2">
                  <p className="text-sm font-bold text-white">
                    {data.analytics.channel_stats.total_views.toLocaleString()}
                  </p>
                  <p className="text-[10px] text-zinc-400">Views</p>
                </div>
                <div className="rounded-lg bg-zinc-900 p-2">
                  <p className="text-sm font-bold text-white">
                    {data.analytics.channel_stats.video_count}
                  </p>
                  <p className="text-[10px] text-zinc-400">Videos</p>
                </div>
              </div>
            </div>
          )}
        </aside>

        {/* Main Workspace: Screening Room + Judge Breakdown + Recent Logs */}
        <main className="lg:col-span-9 space-y-6">
          {!activeRun ? (
            <div className="rounded-2xl border border-dashed border-zinc-800 bg-zinc-950/60 p-12 text-center">
              <Clapperboard className="mx-auto h-10 w-10 text-zinc-600" />
              <h3 className="mt-3 text-base font-semibold text-zinc-200">
                Ready to produce your first Short
              </h3>
              <p className="mt-1 text-sm text-zinc-400 max-w-md mx-auto">
                Click <strong>Make This Short</strong> on any Trend Radar card or{" "}
                <strong>Regenerate 3 Takes</strong> above.
              </p>
            </div>
          ) : (
            <>
              {/* Screening Room */}
              <div className="rounded-2xl border border-zinc-800/80 bg-zinc-950/90 p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold uppercase tracking-wider text-amber-400">
                        Screening Room
                      </span>
                      <span className="font-mono text-xs text-zinc-400">{activeRun.run_id}</span>
                      {activeRun.episode_number && (
                        <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-amber-300">
                          PART {activeRun.episode_number}/{activeRun.total_episodes ?? 10}
                        </span>
                      )}
                      {activeRun.pillar && (
                        <span className="rounded-full border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[11px] text-zinc-300">
                          {activeRun.pillar.replace(/_/g, " ")}
                        </span>
                      )}
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${statusBadgeClasses(
                          activeRun.status
                        )}`}
                      >
                        {formatStatusLabel(activeRun.status)}
                      </span>
                    </div>
                    <h2 className="mt-1 text-lg font-semibold text-white">{activeRun.topic}</h2>
                    {activeRun.angle && (
                      <p className="mt-1 text-sm text-zinc-400">{activeRun.angle}</p>
                    )}
                  </div>

                  {activeRun.publish_result?.shorts_url && (
                    <a
                      href={activeRun.publish_result.shorts_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      View on YouTube
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>

                {/* 4 Video Players */}
                <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                  {VIDEO_SLOTS.map((slot) => {
                    const exists = activeRun.available_videos.includes(slot.key);
                    const isBest = slot.key === "best_take.mp4";
                    const isWinnerSource = activeRun.decision?.winner === slot.key;
                    const score = activeRun.decision?.scores.find(
                      (s) => s.take_file === slot.key
                    );
                    const takeMeta = activeRun.meta?.takes?.find((t) => t.file === slot.key);

                    return (
                      <div
                        key={slot.key}
                        className={`flex flex-col rounded-xl border p-2.5 ${
                          isBest
                            ? "border-amber-500/50 bg-amber-500/5"
                            : isWinnerSource
                              ? "border-emerald-500/40 bg-emerald-500/5"
                              : "border-zinc-800 bg-zinc-900/50"
                        }`}
                      >
                        <div className="mb-2 flex items-center justify-between gap-1">
                          <span className="inline-flex items-center gap-1 text-xs font-semibold text-zinc-100">
                            {(isBest || isWinnerSource) && (
                              <Trophy className="h-3.5 w-3.5 text-amber-400" />
                            )}
                            {slot.label}
                          </span>
                          {score && (
                            <span className="font-mono text-[11px] font-semibold text-amber-300">
                              {score.total_score}
                            </span>
                          )}
                        </div>

                        <div className="relative aspect-[9/16] w-full overflow-hidden rounded-lg bg-black">
                          {exists ? (
                            <video
                              controls
                              preload="metadata"
                              playsInline
                              className="h-full w-full object-cover"
                              src={resolveVideoSrc(activeRun, slot.key)}
                            />
                          ) : (
                            <div className="flex h-full items-center justify-center p-4 text-center text-xs text-zinc-500">
                              {slot.key} not generated
                            </div>
                          )}
                        </div>

                        {takeMeta && (
                          <div className="mt-2 space-y-0.5 text-[11px] text-zinc-400">
                            <p className="font-medium text-zinc-200 line-clamp-1">
                              {takeMeta.title}
                            </p>
                            <p>
                              {takeMeta.duration_sec}s · {takeMeta.style}
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Judge Breakdown */}
              {activeRun.decision && (
                <div className="rounded-2xl border border-zinc-800/80 bg-zinc-950/90 p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="inline-flex items-center gap-2 text-base font-semibold text-white">
                      <Trophy className="h-4 w-4 text-amber-400" />
                      Judge Breakdown
                    </h3>
                    <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-3 py-0.5 text-xs font-semibold text-amber-300">
                      Winner: {activeRun.decision.winner} ({activeRun.decision.winner_score}/100)
                    </span>
                  </div>

                  <p className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-3 text-sm text-zinc-300">
                    {activeRun.decision.reason}
                  </p>

                  <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                    {activeRun.decision.scores.map((s) => {
                      const isWinner = s.take_file === activeRun.decision?.winner;
                      return (
                        <div
                          key={s.take_file}
                          className={`rounded-xl border p-4 space-y-3 ${
                            isWinner
                              ? "border-amber-500/40 bg-amber-500/5"
                              : "border-zinc-800 bg-zinc-900/40"
                          }`}
                        >
                          <div className="flex items-center justify-between">
                            <span className="text-sm font-semibold text-white">
                              {s.take_file}
                            </span>
                            <span className="font-mono text-sm font-bold text-amber-300">
                              {s.total_score}
                            </span>
                          </div>

                          <div className="space-y-2">
                            {CRITERIA.map(({ key, label }) => {
                              const value = getScoreValue(s, key);
                              return (
                                <div key={key}>
                                  <div className="flex justify-between text-[11px] text-zinc-400">
                                    <span>{label}</span>
                                    <span className="font-mono text-zinc-200">{value}</span>
                                  </div>
                                  <div className="mt-0.5 h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
                                    <div
                                      className={`h-full rounded-full ${
                                        isWinner ? "bg-amber-400" : "bg-zinc-500"
                                      }`}
                                      style={{ width: `${Math.min(100, Math.max(0, value))}%` }}
                                    />
                                  </div>
                                </div>
                              );
                            })}
                          </div>

                          <p className="text-[11px] leading-relaxed text-zinc-400">
                            {s.critique}
                          </p>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </>
          )}

          {/* Recent Agent Logs */}
          <div className="rounded-2xl border border-zinc-800/80 bg-zinc-950/90 p-4">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="inline-flex items-center gap-1.5 text-sm font-semibold text-zinc-200">
                <Activity className="h-4 w-4 text-amber-400" />
                Agent Telemetry Feed
              </h3>
              <span className="text-[11px] text-zinc-400">
                {realtimeConnected ? "Realtime connected" : `${liveLogs.length} events`}
              </span>
            </div>
            <div className="max-h-44 space-y-1 overflow-y-auto font-mono text-[11px]">
              {liveLogs.length === 0 ? (
                <p className="text-zinc-500">No telemetry events yet.</p>
              ) : (
                liveLogs.slice(0, 15).map((log, i) => (
                  <div
                    key={log.id ?? `${log.timestamp}-${i}`}
                    className="flex items-start gap-2 rounded bg-zinc-900/50 px-2.5 py-1"
                  >
                    <span className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${agentDotClass(log.status)}`} />
                    <span className="shrink-0 text-amber-300">{log.agent}</span>
                    <span className="text-zinc-400 truncate">{log.message}</span>
                  </div>
                ))
              )}
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}
