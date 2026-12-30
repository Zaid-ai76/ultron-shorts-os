"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clapperboard,
  Cloud,
  Copy,
  ExternalLink,
  Flame,
  Gauge,
  HardDrive,
  History,
  Layers,
  MessageSquare,
  Radar,
  RefreshCw,
  Scale,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trophy,
  Upload,
  X,
} from "lucide-react";
import type {
  ActiveArc,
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
  activeArc: ActiveArc | null;
  trends: TrendItem[];
  agentLogs: AgentLogEntry[];
  analytics: AnalyticsSnapshot | null;
  authRequired: boolean;
}

const VIDEO_SLOTS = [
  { key: "best_take.mp4", label: "Best Take" },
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

const PILLAR_STYLES: Record<string, { label: string; className: string }> = {
  everyday_twist_fable: {
    label: "Everyday Fable",
    className: "border-emerald-500/35 bg-emerald-500/12 text-emerald-300",
  },
  what_if_scenario: {
    label: "What If",
    className: "border-cyan-500/35 bg-cyan-500/12 text-cyan-300",
  },
  micro_documentary: {
    label: "Micro Doc",
    className: "border-orange-500/35 bg-orange-500/12 text-orange-300",
  },
  clue_mystery_riddle: {
    label: "Mystery Riddle",
    className: "border-violet-500/35 bg-violet-500/12 text-violet-300",
  },
  heartwarming_moment: {
    label: "Heartwarming",
    className: "border-rose-500/35 bg-rose-500/12 text-rose-300",
  },
  raju_chai_corner: {
    label: "Raju Chai",
    className: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
};

function getPillarBadge(pillar?: string) {
  if (!pillar) return null;
  return (
    PILLAR_STYLES[pillar] ?? {
      label: pillar.replace(/_/g, " "),
      className: "border-slate-600/40 bg-slate-700/20 text-slate-300",
    }
  );
}

function getScoreValue(
  s: TakeScore,
  key: "hook" | "twist" | "visual" | "caption" | "safety" | "standalone" | "arc"
): number | null {
  if (key === "hook") return Number(s.hook ?? 0);
  if (key === "twist") return Number(s.twist_payoff ?? s.retention_pacing ?? 0);
  if (key === "visual") return Number(s.visual_story_clarity ?? s.visual_match ?? 0);
  if (key === "caption") return Number(s.caption_readability ?? 0);
  if (key === "safety") return Number(s.originality_safety ?? 0);
  if (key === "standalone")
    return s.standalone_clarity !== undefined ? Number(s.standalone_clarity) : null;
  return s.arc_progression !== undefined ? Number(s.arc_progression) : null;
}

const CRITERIA: Array<{
  key: "hook" | "twist" | "visual" | "caption" | "safety" | "standalone" | "arc";
  label: string;
}> = [
  { key: "hook", label: "Hook" },
  { key: "twist", label: "Twist / Payoff" },
  { key: "safety", label: "Originality / Safety" },
  { key: "visual", label: "Visual Clarity" },
  { key: "caption", label: "Captions" },
  { key: "standalone", label: "Standalone Clarity" },
  { key: "arc", label: "Arc Progression" },
];

function statusBadgeClasses(status: string): string {
  if (status === "published_public")
    return "border-emerald-500/35 bg-emerald-500/12 text-emerald-300";
  if (status === "published_private")
    return "border-cyan-500/35 bg-cyan-500/12 text-cyan-300";
  if (status === "judged")
    return "border-amber-500/35 bg-amber-500/12 text-amber-300";
  return "border-slate-600/40 bg-slate-700/20 text-slate-300";
}

function agentDotClass(status?: string): string {
  if (status === "completed") return "bg-emerald-400";
  if (status === "started") return "bg-cyan-400";
  if (status === "error") return "bg-rose-500";
  if (status === "warning") return "bg-amber-400";
  return "bg-slate-600";
}

export default function StudioDashboard() {
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [liveLogs, setLiveLogs] = useState<AgentLogEntry[]>([]);
  const [realtimeConnected, setRealtimeConnected] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [topicInput, setTopicInput] = useState("");
  const [apiToken, setApiToken] = useState("");
  const [busyAction, setBusyAction] = useState<null | "generate" | "approve">(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [logsExpanded, setLogsExpanded] = useState(true);
  const [logSearch, setLogSearch] = useState("");
  const [logAgentFilter, setLogAgentFilter] = useState("all");
  const [logStatusFilter, setLogStatusFilter] = useState("all");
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

  // Supabase Realtime subscription for live telemetry ticker & feed
  useEffect(() => {
    const sb = getSupabaseBrowserClient();
    if (!sb) return;

    const channel = sb
      .channel("ultron-agent-logs-v3")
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
          setLiveLogs((prev) =>
            [
              {
                id: row.id,
                agent: row.agent,
                status: row.status,
                message: row.message,
                run_id: row.run_id,
                timestamp: row.created_at,
              },
              ...prev,
            ].slice(0, 80)
          );
          if (
            row.status === "completed" &&
            ["judge", "publisher", "supabase"].includes(row.agent)
          ) {
            loadOverview();
          }
        }
      )
      .subscribe((status) => setRealtimeConnected(status === "SUBSCRIBED"));

    return () => {
      sb.removeChannel(channel);
    };
  }, [loadOverview]);

  const agentLatestStatus = useMemo(() => {
    const map: Record<string, AgentLogEntry | undefined> = {};
    for (const log of liveLogs) {
      const key = log.agent.toLowerCase();
      if (!map[key]) map[key] = log;
    }
    return map;
  }, [liveLogs]);

  const filteredLogs = useMemo(() => {
    const q = logSearch.trim().toLowerCase();
    return liveLogs.filter((l) => {
      if (logAgentFilter !== "all" && l.agent.toLowerCase() !== logAgentFilter)
        return false;
      if (logStatusFilter !== "all" && l.status.toLowerCase() !== logStatusFilter)
        return false;
      if (
        q &&
        !`${l.agent} ${l.status} ${l.message} ${l.run_id ?? ""}`
          .toLowerCase()
          .includes(q)
      )
        return false;
      return true;
    });
  }, [liveLogs, logSearch, logAgentFilter, logStatusFilter]);

  const activeRun =
    data?.runs.find((r) => r.run_id === selectedRunId) ?? data?.runs[0] ?? null;

  const latestScoredRun = data?.runs.find((r) => r.decision?.winner_score !== undefined);
  const copyrightSafe =
    activeRun?.decision?.copyright_safe !== false &&
    (activeRun?.decision?.originality_safety_score ?? 100) >= 60;

  const quotaPct = data
    ? Math.min(100, Math.round((data.quota.today_units_used / data.quota.daily_limit) * 100))
    : 0;

  const activeArc = data?.activeArc ?? null;
  const sagaPct = activeArc
    ? Math.min(100, Math.round((activeArc.episode_number / Math.max(1, activeArc.total_episodes)) * 100))
    : 0;

  const winnerTake = activeRun?.meta?.takes?.find(
    (t) => t.file === activeRun.decision?.winner
  );
  const seoTitle =
    activeRun?.decision?.seo_title ??
    activeRun?.publish_result?.title ??
    winnerTake?.title ??
    activeRun?.topic ??
    "";
  const seoDescription =
    winnerTake?.description ??
    `${activeRun?.topic ?? ""}\n\nSubscribe to CLIPS OF STORY (@STORYMASTERZAID)!\n#Shorts #HindiStories #StoryTime #ClipsOfStory`;
  const seoTags = (
    activeRun?.decision?.seo_tags ??
    activeRun?.publish_result?.tags ??
    winnerTake?.tags ??
    []
  ).join(", ");
  const pinnedComment =
    activeRun?.decision?.pinned_comment ??
    activeRun?.publish_result?.pinned_comment ??
    "Aapko kaunsa twist sabse best laga? Next part comment karo! — @STORYMASTERZAID";

  async function handleCopy(key: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((prev) => (prev === key ? null : prev)), 1800);
    } catch {
      setBanner({ kind: "err", text: "Clipboard copy failed — copy manually." });
    }
  }

  async function handleGenerate(overrideTopic?: string) {
    const chosenTopic = (overrideTopic ?? topicInput).trim();
    if (overrideTopic) setTopicInput(overrideTopic);
    setBusyAction("generate");
    setBanner({
      kind: "info",
      text:
        data?.dispatchMode === "github_actions"
          ? `Dispatching GitHub Actions run${chosenTopic ? ` for "${chosenTopic}"` : ""}...`
          : `Running Scout → Brain → Creator → Judge${chosenTopic ? ` for "${chosenTopic}"` : ""}...`,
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
            ? json.message || "GitHub Actions workflow dispatched! Watch live telemetry."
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

  async function handleConfirmPublish() {
    if (!activeRun) return;
    setConfirmOpen(false);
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
    <div className="mx-auto max-w-[1440px] px-4 py-5 sm:px-6 lg:px-8 space-y-5">
      {/* BENTO KPI HEADER */}
      <header className="animate-studio-in space-y-4">
        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-12">
          {/* Identity Card */}
          <div className="studio-card studio-card-hover rounded-2xl p-4 xl:col-span-4 flex flex-col justify-between">
            <div className="flex items-start gap-3.5">
              <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-indigo-500/40 bg-indigo-500/15 text-indigo-300">
                <Clapperboard className="h-5 w-5" />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h1 className="text-lg font-bold tracking-tight text-white">
                    {data?.channel.channel_name ?? "CLIPS OF STORY"}
                  </h1>
                  <span className="rounded-full border border-amber-500/35 bg-amber-500/12 px-2 py-0.5 text-[10px] font-semibold text-amber-300">
                    {data?.channel.channel_handle ?? "@STORYMASTERZAID"}
                  </span>
                </div>
                <p className="mt-0.5 truncate font-mono text-[11px] text-slate-400">
                  {data?.channel.channel_id ?? "UCn2_fCacaM4v8gK5wHChBQQ"} · v3.0 Control
                </p>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[10px] font-medium">
              <span className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-900/80 px-2 py-0.5 text-slate-300">
                {data?.source === "supabase" ? (
                  <>
                    <Cloud className="h-3 w-3 text-cyan-400" /> Supabase Cloud
                  </>
                ) : (
                  <>
                    <HardDrive className="h-3 w-3 text-amber-400" /> Local Fallback
                  </>
                )}
              </span>
              <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-indigo-300">
                {data?.dispatchMode === "github_actions" ? "GitHub Actions" : "Local Python"}
              </span>
              <span className="rounded-full border border-slate-700 bg-slate-900/80 px-2 py-0.5 text-slate-300">
                All-Ages Safe
              </span>
            </div>
          </div>

          {/* Quota KPI */}
          <div className="studio-card studio-card-hover rounded-2xl p-4 xl:col-span-2 flex flex-col justify-between">
            <div className="flex items-center justify-between text-xs text-slate-400">
              <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
                <Gauge className="h-3.5 w-3.5 text-indigo-400" /> YouTube Quota
              </span>
              <span className="font-mono text-[11px] text-indigo-300">{quotaPct}%</span>
            </div>
            <p className="mt-2 font-mono text-lg font-bold text-white">
              {(data?.quota.today_units_used ?? 0).toLocaleString()}
              <span className="text-xs font-normal text-slate-400"> / 10k</span>
            </p>
            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800/90">
              <div
                className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-cyan-400 transition-all duration-500"
                style={{ width: `${quotaPct}%` }}
              />
            </div>
            <p className="mt-1.5 text-[10px] text-slate-400">
              Uploads today: <span className="text-slate-200">{data?.quota.today_uploads ?? 0}</span>
            </p>
          </div>

          {/* Active Saga KPI */}
          <div className="studio-card studio-card-hover rounded-2xl p-4 xl:col-span-2 flex flex-col justify-between">
            <div className="flex items-center justify-between text-xs">
              <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
                <Layers className="h-3.5 w-3.5 text-amber-400" /> Active Saga
              </span>
              <span className="font-mono text-[11px] font-semibold text-amber-300">
                {activeArc ? `PART ${activeArc.episode_number}/${activeArc.total_episodes}` : "READY"}
              </span>
            </div>
            <p className="mt-1.5 line-clamp-1 text-sm font-semibold text-white">
              {activeArc ? activeArc.title : "Next run starts Ep 1/10"}
            </p>
            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800/90">
              <div
                className="h-full rounded-full bg-gradient-to-r from-amber-500 to-orange-400 transition-all duration-500"
                style={{ width: `${sagaPct}%` }}
              />
            </div>
            {activeArc?.pillar && getPillarBadge(activeArc.pillar) && (
              <span
                className={`mt-1.5 w-fit rounded-full border px-1.5 py-0.5 text-[9px] font-medium ${
                  getPillarBadge(activeArc.pillar)!.className
                }`}
              >
                {getPillarBadge(activeArc.pillar)!.label}
              </span>
            )}
          </div>

          {/* Latest Judge Score KPI */}
          <div className="studio-card studio-card-hover rounded-2xl p-4 xl:col-span-2 flex flex-col justify-between">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-200">
              <Trophy className="h-3.5 w-3.5 text-amber-400" /> Latest Judge Score
            </span>
            <p className="mt-1.5 font-mono text-2xl font-bold text-white">
              {latestScoredRun?.decision?.winner_score ?? "—"}
              <span className="text-xs font-normal text-slate-400"> / 100</span>
            </p>
            <p className="truncate text-[10px] text-slate-400">
              {latestScoredRun?.decision
                ? `${latestScoredRun.decision.winner}${
                    latestScoredRun.decision.winner_duration_sec
                      ? ` · ${latestScoredRun.decision.winner_duration_sec}s`
                      : ""
                  }`
                : "No judged run yet"}
            </p>
          </div>

          {/* Copyright & Monetization Safety Pill */}
          <div className="studio-card studio-card-hover rounded-2xl p-4 xl:col-span-2 flex flex-col justify-between">
            <span className="text-xs font-medium text-slate-200">Monetization Gate</span>
            <div
              className={`mt-2 inline-flex w-fit items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold ${
                copyrightSafe
                  ? "border-emerald-500/40 bg-emerald-500/12 text-emerald-300"
                  : "border-rose-500/40 bg-rose-500/12 text-rose-300"
              }`}
            >
              {copyrightSafe ? (
                <>
                  <ShieldCheck className="h-3.5 w-3.5" /> Copyright Safe
                </>
              ) : (
                <>
                  <ShieldAlert className="h-3.5 w-3.5" /> Review Blocked
                </>
              )}
            </div>
            <p className="mt-1.5 truncate text-[10px] text-slate-400">
              {activeRun?.decision?.safety_notes ?? "Original script & TTS audio"}
            </p>
          </div>
        </div>

        {/* 5-Agent Live Status Rail */}
        <div className="studio-card rounded-2xl p-3.5">
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
            {PIPELINE_AGENTS.map(({ id, label, icon: Icon }) => {
              const latest = agentLatestStatus[id];
              const isRunning = latest?.status === "started";
              return (
                <div
                  key={id}
                  className={`rounded-xl border px-3 py-2 transition ${
                    isRunning
                      ? "border-cyan-500/45 bg-cyan-500/10"
                      : "border-slate-800/90 bg-[#0B0D12]/70"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-100">
                      <Icon className="h-3.5 w-3.5 text-indigo-400" />
                      {label}
                    </span>
                    <span className="relative flex h-2.5 w-2.5">
                      {isRunning && (
                        <span className="animate-live-ping absolute inline-flex h-full w-full rounded-full bg-cyan-400" />
                      )}
                      <span
                        className={`relative inline-flex h-2.5 w-2.5 rounded-full ${agentDotClass(
                          latest?.status
                        )}`}
                      />
                    </span>
                  </div>
                  <p className="mt-1 truncate text-[10px] text-slate-400">
                    {latest ? latest.message : "Idle · ready"}
                  </p>
                </div>
              );
            })}
          </div>

          {/* Primary Action Bar */}
          <div className="mt-3.5 flex flex-col gap-2.5 border-t border-slate-800/80 pt-3.5 md:flex-row md:items-center md:justify-between">
            <div className="flex flex-1 flex-wrap items-center gap-2">
              <input
                type="text"
                value={topicInput}
                onChange={(e) => setTopicInput(e.target.value)}
                placeholder="Optional topic (blank = Scout + Two-Stage Brain auto-pick)..."
                className="min-w-[240px] flex-1 rounded-xl border border-slate-700/80 bg-[#0B0D12] px-3.5 py-2 text-sm text-white placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
              />
              {data?.authRequired && (
                <input
                  type="password"
                  value={apiToken}
                  onChange={(e) => setApiToken(e.target.value)}
                  placeholder="DASHBOARD_API_TOKEN"
                  className="w-48 rounded-xl border border-slate-700/80 bg-[#0B0D12] px-3 py-2 text-sm text-white placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
                />
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={loadOverview}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-sm font-medium text-slate-200 transition hover:bg-slate-800 disabled:opacity-50"
              >
                <RefreshCw className="h-4 w-4" /> Refresh
              </button>
              <button
                type="button"
                onClick={() => handleGenerate()}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
              >
                <Sparkles className="h-4 w-4" />
                {busyAction === "generate" ? "Running..." : "Generate 3 Takes"}
              </button>
              <button
                type="button"
                onClick={() => setConfirmOpen(true)}
                disabled={
                  busyAction !== null ||
                  !activeRun ||
                  !activeRun.available_videos.includes("best_take.mp4") ||
                  activeRun.status === "published_public" ||
                  !copyrightSafe
                }
                className="inline-flex items-center gap-1.5 rounded-xl border border-amber-500/40 bg-amber-500/15 px-4 py-2 text-sm font-semibold text-amber-200 transition hover:bg-amber-500/25 disabled:opacity-40"
              >
                <Upload className="h-4 w-4" />
                {busyAction === "approve"
                  ? "Publishing..."
                  : activeRun?.status === "published_public"
                    ? "Live on YouTube"
                    : "Publish Live"}
              </button>
            </div>
          </div>

          {banner && (
            <div
              className={`mt-3 rounded-xl border px-3.5 py-2 text-sm ${
                banner.kind === "ok"
                  ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
                  : banner.kind === "err"
                    ? "border-rose-500/35 bg-rose-500/10 text-rose-200"
                    : "border-cyan-500/35 bg-cyan-500/10 text-cyan-200"
              }`}
            >
              {banner.text}
            </div>
          )}
        </div>
      </header>

      {/* MAIN GRID */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* LEFT SIDEBAR: Trend Radar + Run History + Channel Snapshot */}
        <aside className="space-y-4 lg:col-span-3">
          {/* Trend Radar */}
          <section className="studio-card animate-studio-in rounded-2xl p-4">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-100">
              <Flame className="h-4 w-4 text-amber-400" />
              Trend Radar ({data?.trends.length ?? 0})
            </h2>
            {!data || data.trends.length === 0 ? (
              <p className="text-xs text-slate-400">
                Run <code className="rounded bg-slate-900 px-1.5 py-0.5">python -m agents.scout</code> to populate trends.
              </p>
            ) : (
              <div className="max-h-[260px] space-y-2 overflow-y-auto pr-1">
                {data.trends.slice(0, 8).map((trend, idx) => (
                  <div
                    key={trend.trend_key ?? `${trend.title}-${idx}`}
                    className="studio-card-hover rounded-xl border border-slate-800/90 bg-[#0B0D12]/80 p-2.5 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <p className="line-clamp-2 text-xs font-medium text-slate-100">
                        {trend.title}
                      </p>
                      <span className="shrink-0 rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-amber-300">
                        {trend.score}
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[10px] text-slate-400">
                        {trend.source}
                      </span>
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => handleGenerate(trend.title)}
                        className="shrink-0 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-2 py-0.5 text-[10px] font-semibold text-indigo-300 transition hover:bg-indigo-500/25 disabled:opacity-40"
                      >
                        Make Short
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Run History */}
          <section className="studio-card animate-studio-in rounded-2xl p-4">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-100">
              <History className="h-4 w-4 text-indigo-400" />
              Run History ({data?.runs.length ?? 0})
            </h2>
            {!data || data.runs.length === 0 ? (
              <p className="text-xs text-slate-400">No runs yet. Generate your first Short above.</p>
            ) : (
              <div className="max-h-[380px] space-y-2 overflow-y-auto pr-1">
                {data.runs.map((run) => {
                  const selected = activeRun?.run_id === run.run_id;
                  const pb = getPillarBadge(run.pillar);
                  return (
                    <button
                      key={run.run_id}
                      type="button"
                      onClick={() => setSelectedRunId(run.run_id)}
                      className={`studio-card-hover w-full rounded-xl border p-3 text-left ${
                        selected
                          ? "border-indigo-500/65 bg-indigo-500/12"
                          : "border-slate-800/90 bg-[#0B0D12]/70"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-mono text-[10px] text-slate-400">
                          {run.run_id}
                        </span>
                        <span
                          className={`rounded-full border px-1.5 py-0.5 text-[9px] font-semibold ${statusBadgeClasses(
                            run.status
                          )}`}
                        >
                          {run.status.replace(/_/g, " ").toUpperCase()}
                        </span>
                      </div>
                      <p className="mt-1 line-clamp-2 text-xs font-medium text-slate-100">
                        {run.topic}
                      </p>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1">
                        {run.episode_number && (
                          <span className="rounded border border-amber-500/35 bg-amber-500/12 px-1.5 py-0.5 font-mono text-[9px] font-semibold text-amber-300">
                            PART {run.episode_number}/{run.total_episodes ?? 10}
                          </span>
                        )}
                        {pb && (
                          <span className={`rounded border px-1.5 py-0.5 text-[9px] font-medium ${pb.className}`}>
                            {pb.label}
                          </span>
                        )}
                      </div>
                      {run.decision && (
                        <p className="mt-1 font-mono text-[10px] text-cyan-300">
                          {run.decision.winner} · {run.decision.winner_score}/100
                        </p>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          {data?.analytics && (
            <section className="studio-card animate-studio-in rounded-2xl p-4 space-y-3">
              <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-100">
                <MessageSquare className="h-4 w-4 text-cyan-400" />
                Channel Stats
              </h2>
              <div className="grid grid-cols-3 gap-2 text-center">
                <div className="rounded-xl bg-[#0B0D12] p-2">
                  <p className="text-sm font-bold text-white">
                    {data.analytics.channel_stats.subscribers.toLocaleString()}
                  </p>
                  <p className="text-[10px] text-slate-400">Subs</p>
                </div>
                <div className="rounded-xl bg-[#0B0D12] p-2">
                  <p className="text-sm font-bold text-white">
                    {data.analytics.channel_stats.total_views.toLocaleString()}
                  </p>
                  <p className="text-[10px] text-slate-400">Views</p>
                </div>
                <div className="rounded-xl bg-[#0B0D12] p-2">
                  <p className="text-sm font-bold text-white">
                    {data.analytics.channel_stats.video_count}
                  </p>
                  <p className="text-[10px] text-slate-400">Videos</p>
                </div>
              </div>
            </section>
          )}
        </aside>

        {/* RIGHT WORKSPACE: Screening Room + SEO Copy + Judge + Filterable Telemetry */}
        <main className="space-y-5 lg:col-span-9">
          {!activeRun ? (
            <div className="studio-card rounded-2xl border-dashed p-12 text-center">
              <Clapperboard className="mx-auto h-10 w-10 text-slate-600" />
              <h3 className="mt-3 text-base font-semibold text-slate-200">
                Studio Screening Room is ready
              </h3>
              <p className="mx-auto mt-1 max-w-md text-sm text-slate-400">
                Click <strong>Generate 3 Takes</strong> or pick a trend from Trend Radar to start a new 10-part saga.
              </p>
            </div>
          ) : (
            <>
              {/* SCREENING ROOM */}
              <section className="studio-card animate-studio-in rounded-2xl p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[11px] font-bold uppercase tracking-wider text-indigo-400">
                        Screening Room
                      </span>
                      <span className="font-mono text-xs text-slate-400">
                        {activeRun.run_id}
                      </span>
                      {activeRun.episode_number && (
                        <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-amber-300">
                          PART {activeRun.episode_number}/{activeRun.total_episodes ?? 10}
                        </span>
                      )}
                      {getPillarBadge(activeRun.pillar) && (
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                            getPillarBadge(activeRun.pillar)!.className
                          }`}
                        >
                          {getPillarBadge(activeRun.pillar)!.label}
                        </span>
                      )}
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${statusBadgeClasses(
                          activeRun.status
                        )}`}
                      >
                        {activeRun.status.replace(/_/g, " ").toUpperCase()}
                      </span>
                    </div>
                    <h2 className="mt-1.5 text-xl font-semibold text-white">
                      {activeRun.topic}
                    </h2>
                    {activeRun.angle && (
                      <p className="mt-1 text-sm text-slate-400">{activeRun.angle}</p>
                    )}
                  </div>

                  {activeRun.publish_result?.shorts_url && (
                    <a
                      href={activeRun.publish_result.shorts_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/35 bg-emerald-500/12 px-3 py-1.5 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/20"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" /> View on YouTube
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>

                {/* 9:16 Video Preview Stage */}
                <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                  {VIDEO_SLOTS.map((slot) => {
                    const exists = activeRun.available_videos.includes(slot.key);
                    const isBest = slot.key === "best_take.mp4";
                    const isWinnerSource = activeRun.decision?.winner === slot.key;
                    const score = activeRun.decision?.scores.find(
                      (s) => s.take_file === slot.key
                    );
                    const takeMeta = activeRun.meta?.takes?.find(
                      (t) => t.file === slot.key
                    );

                    return (
                      <div
                        key={slot.key}
                        className={`studio-card-hover flex flex-col rounded-2xl border p-2.5 ${
                          isBest
                            ? "border-amber-500/50 bg-amber-500/[0.06]"
                            : isWinnerSource
                              ? "border-emerald-500/40 bg-emerald-500/[0.05]"
                              : "border-slate-800/90 bg-[#0B0D12]/80"
                        }`}
                      >
                        <div className="mb-2 flex items-center justify-between gap-1">
                          <span className="inline-flex items-center gap-1 text-xs font-semibold text-slate-100">
                            {(isBest || isWinnerSource) && (
                              <Trophy className="h-3.5 w-3.5 text-amber-400" />
                            )}
                            {slot.label}
                          </span>
                          {score && (
                            <span className="font-mono text-[11px] font-bold text-amber-300">
                              {score.total_score}
                            </span>
                          )}
                        </div>
                        <div className="relative aspect-[9/16] w-full overflow-hidden rounded-xl bg-black">
                          {exists ? (
                            <video
                              controls
                              preload="metadata"
                              playsInline
                              className="h-full w-full object-cover"
                              src={resolveVideoSrc(activeRun, slot.key)}
                            />
                          ) : (
                            <div className="flex h-full items-center justify-center p-4 text-center text-xs text-slate-500">
                              {slot.key} not generated
                            </div>
                          )}
                        </div>
                        {takeMeta && (
                          <div className="mt-2 space-y-0.5 text-[11px] text-slate-400">
                            <p className="line-clamp-1 font-medium text-slate-200">
                              {takeMeta.title}
                            </p>
                            <p>
                              {takeMeta.duration_sec}s · {takeMeta.style.replace(/_/g, " ")}
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>

                {/* One-Click Auto-SEO Copy Kit */}
                <div className="mt-5 rounded-xl border border-slate-800/90 bg-[#0B0D12]/75 p-4">
                  <div className="mb-3 flex items-center justify-between">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                      Auto-SEO Publishing Kit (One-Click Copy)
                    </h3>
                  </div>
                  <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                    {[
                      { key: "title", label: "SEO Title", value: seoTitle },
                      { key: "tags", label: "Tags", value: seoTags },
                      { key: "desc", label: "Description & Hashtags", value: seoDescription },
                      { key: "comment", label: "Pinned Comment", value: pinnedComment },
                    ].map((item) => (
                      <div
                        key={item.key}
                        className="flex items-start justify-between gap-2 rounded-lg border border-slate-800 bg-[#121622] px-3 py-2"
                      >
                        <div className="min-w-0">
                          <p className="text-[10px] font-semibold uppercase text-indigo-300">
                            {item.label}
                          </p>
                          <p className="mt-0.5 line-clamp-2 text-xs text-slate-300">
                            {item.value || "—"}
                          </p>
                        </div>
                        <button
                          type="button"
                          disabled={!item.value}
                          onClick={() => handleCopy(item.key, item.value)}
                          className="shrink-0 rounded-lg border border-slate-700 bg-slate-900 p-1.5 text-slate-300 transition hover:border-indigo-500/50 hover:text-white disabled:opacity-40"
                          title={`Copy ${item.label}`}
                        >
                          {copiedKey === item.key ? (
                            <Check className="h-3.5 w-3.5 text-emerald-400" />
                          ) : (
                            <Copy className="h-3.5 w-3.5" />
                          )}
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              </section>

              {/* JUDGE BREAKDOWN */}
              {activeRun.decision && (
                <section className="studio-card animate-studio-in rounded-2xl p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="inline-flex items-center gap-2 text-base font-semibold text-white">
                      <Scale className="h-4 w-4 text-indigo-400" /> Judge Breakdown
                    </h3>
                    <span className="rounded-full border border-amber-500/35 bg-amber-500/12 px-3 py-0.5 text-xs font-semibold text-amber-300">
                      Winner: {activeRun.decision.winner} ({activeRun.decision.winner_score}/100)
                    </span>
                  </div>
                  <p className="rounded-xl border border-slate-800/90 bg-[#0B0D12]/80 p-3 text-sm text-slate-300">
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
                              ? "border-indigo-500/50 bg-indigo-500/[0.07]"
                              : "border-slate-800/90 bg-[#0B0D12]/70"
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
                              const val = getScoreValue(s, key);
                              if (val === null) return null;
                              return (
                                <div key={key}>
                                  <div className="flex justify-between text-[11px] text-slate-400">
                                    <span>{label}</span>
                                    <span className="font-mono text-slate-200">{val}</span>
                                  </div>
                                  <div className="mt-0.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                                    <div
                                      className={`h-full rounded-full transition-all duration-500 ${
                                        isWinner
                                          ? "bg-gradient-to-r from-indigo-500 to-cyan-400"
                                          : "bg-slate-500"
                                      }`}
                                      style={{ width: `${Math.min(100, Math.max(0, val))}%` }}
                                    />
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                          <p className="text-[11px] leading-relaxed text-slate-400">
                            {s.critique}
                          </p>
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}
            </>
          )}

          {/* COLLAPSIBLE & FILTERABLE REALTIME TELEMETRY FEED */}
          <section className="studio-card animate-studio-in rounded-2xl p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => setLogsExpanded((v) => !v)}
                className="inline-flex items-center gap-2 text-sm font-semibold text-slate-100"
              >
                <Activity className="h-4 w-4 text-cyan-400" />
                Realtime Telemetry Feed
                <span className="rounded-full border border-cyan-500/35 bg-cyan-500/12 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
                  {realtimeConnected ? "LIVE" : `${filteredLogs.length} events`}
                </span>
                {logsExpanded ? (
                  <ChevronUp className="h-4 w-4 text-slate-400" />
                ) : (
                  <ChevronDown className="h-4 w-4 text-slate-400" />
                )}
              </button>

              {logsExpanded && (
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                    <input
                      type="text"
                      value={logSearch}
                      onChange={(e) => setLogSearch(e.target.value)}
                      placeholder="Search logs..."
                      className="w-40 rounded-lg border border-slate-700/80 bg-[#0B0D12] py-1 pl-8 pr-2.5 text-xs text-white placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                    />
                  </div>
                  <select
                    value={logAgentFilter}
                    onChange={(e) => setLogAgentFilter(e.target.value)}
                    className="rounded-lg border border-slate-700/80 bg-[#0B0D12] px-2 py-1 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
                  >
                    <option value="all">All agents</option>
                    {["scout", "brain", "creator", "judge", "publisher", "analyst", "supabase", "cli"].map((a) => (
                      <option key={a} value={a}>{a}</option>
                    ))}
                  </select>
                  <select
                    value={logStatusFilter}
                    onChange={(e) => setLogStatusFilter(e.target.value)}
                    className="rounded-lg border border-slate-700/80 bg-[#0B0D12] px-2 py-1 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
                  >
                    <option value="all">All statuses</option>
                    {["started", "completed", "warning", "error"].map((st) => (
                      <option key={st} value={st}>{st}</option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            {logsExpanded && (
              <div className="mt-3 max-h-52 space-y-1 overflow-y-auto font-mono text-[11px]">
                {filteredLogs.length === 0 ? (
                  <p className="py-2 text-slate-500">No matching telemetry events.</p>
                ) : (
                  filteredLogs.slice(0, 30).map((log, i) => (
                    <div
                      key={log.id ?? `${log.timestamp}-${i}`}
                      className="flex items-start gap-2 rounded-lg bg-[#0B0D12]/80 px-2.5 py-1.5"
                    >
                      <span
                        className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${agentDotClass(
                          log.status
                        )}`}
                      />
                      <span className="w-20 shrink-0 text-indigo-300">{log.agent}</span>
                      <span className="w-16 shrink-0 text-slate-500">{log.status}</span>
                      <span className="truncate text-slate-300">{log.message}</span>
                    </div>
                  ))
                )}
              </div>
            )}
          </section>
        </main>
      </div>

      {/* PUBLISH LIVE CONFIRMATION MODAL */}
      {confirmOpen && activeRun && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="publish-confirm-title"
        >
          <div className="studio-card animate-studio-in w-full max-w-md rounded-2xl p-5 shadow-2xl space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-amber-500/40 bg-amber-500/15 text-amber-300">
                  <AlertTriangle className="h-5 w-5" />
                </div>
                <div>
                  <h2 id="publish-confirm-title" className="text-base font-bold text-white">
                    Publish Live to YouTube?
                  </h2>
                  <p className="font-mono text-[11px] text-slate-400">
                    {activeRun.run_id}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="rounded-xl border border-slate-800 bg-[#0B0D12] p-3 text-xs space-y-1.5">
              <p className="font-semibold text-white">{seoTitle}</p>
              <div className="flex flex-wrap items-center gap-1.5">
                {activeRun.episode_number && (
                  <span className="rounded border border-amber-500/35 bg-amber-500/12 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                    PART {activeRun.episode_number}/{activeRun.total_episodes ?? 10}
                  </span>
                )}
                <span className="rounded border border-emerald-500/35 bg-emerald-500/12 px-1.5 py-0.5 text-[10px] text-emerald-300">
                  Copyright Safe
                </span>
              </div>
              <p className="text-slate-400">
                This sets <strong className="text-slate-200">best_take.mp4</strong> to{" "}
                <strong className="text-amber-300">PUBLIC</strong> on{" "}
                <span className="font-mono">{data?.channel.channel_id}</span>.
              </p>
            </div>

            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="rounded-xl border border-slate-700 bg-slate-900 px-3.5 py-2 text-sm font-medium text-slate-200 hover:bg-slate-800"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmPublish}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-500 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-amber-400"
              >
                <Upload className="h-4 w-4" /> Confirm Publish Live
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
