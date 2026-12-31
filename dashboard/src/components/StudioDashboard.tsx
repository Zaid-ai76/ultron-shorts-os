"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clapperboard,
  Copy,
  ExternalLink,
  Flame,
  Gauge,
  History,
  Layers,
  Lock,
  LogOut,
  MessageSquare,
  Play,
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
import { DEFAULT_CHANNEL_CONFIG } from "@/lib/channel";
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
  supabaseError?: string;
}

const TAKE_SLOTS = [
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

const PILLAR_STYLES: Record<string, { label: string; className: string }> = {
  everyday_twist_fable: {
    label: "Everyday Fable",
    className: "border-[#10B981]/40 bg-[#10B981]/10 text-[#34D399]",
  },
  what_if_scenario: {
    label: "What If",
    className: "border-[#6366F1]/40 bg-[#6366F1]/10 text-[#A5B4FC]",
  },
  micro_documentary: {
    label: "Micro Doc",
    className: "border-[#F59E0B]/40 bg-[#F59E0B]/10 text-[#FCD34D]",
  },
  clue_mystery_riddle: {
    label: "Mystery Riddle",
    className: "border-[#A855F7]/40 bg-[#A855F7]/10 text-[#D8B4FE]",
  },
  heartwarming_moment: {
    label: "Heartwarming",
    className: "border-[#F43F5E]/40 bg-[#F43F5E]/10 text-[#FDA4AF]",
  },
  raju_chai_corner: {
    label: "Raju Chai",
    className: "border-[#F59E0B]/40 bg-[#F59E0B]/15 text-[#FBBF24]",
  },
};

function getPillarBadge(pillar?: string) {
  if (!pillar) return null;
  return (
    PILLAR_STYLES[pillar] ?? {
      label: pillar.replace(/_/g, " "),
      className: "border-[#3F3F46] bg-[#18181B] text-[#A1A1AA]",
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
  { key: "safety", label: "Originality & Safety" },
  { key: "visual", label: "Visual Story Clarity" },
  { key: "caption", label: "Caption Readability" },
  { key: "standalone", label: "Standalone Clarity" },
  { key: "arc", label: "Arc Progression" },
];

function statusBadgeClasses(status: string): string {
  if (status === "published_public")
    return "border-[#10B981]/40 bg-[#10B981]/10 text-[#34D399]";
  if (status === "published_private")
    return "border-[#6366F1]/40 bg-[#6366F1]/10 text-[#A5B4FC]";
  if (status === "judged")
    return "border-[#F59E0B]/40 bg-[#F59E0B]/10 text-[#FCD34D]";
  return "border-[#3F3F46] bg-[#18181B] text-[#A1A1AA]";
}

function agentDotColor(status?: string): string {
  if (status === "completed") return "bg-[#10B981]";
  if (status === "started") return "bg-[#22D3EE]";
  if (status === "error") return "bg-[#EF4444]";
  if (status === "warning") return "bg-[#F59E0B]";
  return "bg-[#52525B]";
}

export default function StudioDashboard() {
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [liveLogs, setLiveLogs] = useState<AgentLogEntry[]>([]);
  const [realtimeConnected, setRealtimeConnected] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [selectedTakeFile, setSelectedTakeFile] = useState<string>("best_take.mp4");
  const [activeLibraryTab, setActiveLibraryTab] = useState<"runs" | "trends">("runs");
  const [topicInput, setTopicInput] = useState("");
  const [authLocked, setAuthLocked] = useState(false);
  const [loginInput, setLoginInput] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [loginBusy, setLoginBusy] = useState(false);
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
      const res = await fetch("/api/overview", {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (res.status === 401) {
        setAuthLocked(true);
        setLoginError(null);
        return;
      }
      if (!res.ok) {
        let msg = `HTTP ${res.status}`;
        try {
          const errJson = (await res.json()) as { error?: string };
          if (errJson.error) msg = errJson.error;
        } catch {
          // keep HTTP status text
        }
        throw new Error(msg);
      }
      const json = (await res.json()) as OverviewResponse;
      setAuthLocked(false);
      setData(json);
      setLiveLogs(json.agentLogs ?? []);
      setSelectedRunId((prev) =>
        prev && json.runs.some((r) => r.run_id === prev)
          ? prev
          : json.runs[0]?.run_id ?? null
      );
      if (json.supabaseError) {
        setBanner({
          kind: "err",
          text: `Supabase query warning: ${json.supabaseError}`,
        });
      }
    } catch (err) {
      setBanner({
        kind: "err",
        text: `Failed to load dashboard overview: ${err instanceof Error ? err.message : String(err)}`,
      });
    }
  }, []);

  async function handleLoginSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoginBusy(true);
    setLoginError(null);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ token: loginInput.trim() }),
      });
      const json = (await res.json()) as { ok?: boolean; error?: string };
      if (!res.ok || !json.ok) {
        throw new Error(json.error || `HTTP ${res.status}`);
      }
      setLoginInput("");
      setAuthLocked(false);
      setBanner(null);
      await loadOverview();
    } catch (err) {
      setLoginError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoginBusy(false);
    }
  }

  async function handleLogout() {
    try {
      await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "same-origin",
      });
    } finally {
      setData(null);
      setLiveLogs([]);
      setAuthLocked(true);
      setLoginError(null);
    }
  }

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    const sb = getSupabaseBrowserClient();
    if (!sb) return;

    const channel = sb
      .channel("ultron-agent-logs-v4")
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

  const activeRun =
    data?.runs.find((r) => r.run_id === selectedRunId) ?? data?.runs[0] ?? null;

  // Reset Hero preview to best_take.mp4 (or first available take) whenever active run changes
  useEffect(() => {
    if (!activeRun) return;
    if (activeRun.available_videos.includes("best_take.mp4")) {
      setSelectedTakeFile("best_take.mp4");
    } else if (activeRun.available_videos.length > 0) {
      setSelectedTakeFile(activeRun.available_videos[0]);
    } else {
      setSelectedTakeFile("best_take.mp4");
    }
  }, [activeRun]);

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
  const activeTakeMeta =
    selectedTakeFile === "best_take.mp4"
      ? winnerTake
      : activeRun?.meta?.takes?.find((t) => t.file === selectedTakeFile);

  const seoTitle =
    activeRun?.decision?.seo_title ??
    activeRun?.publish_result?.title ??
    winnerTake?.title ??
    activeRun?.topic ??
    "";
  const activeChannel = data?.channel ?? DEFAULT_CHANNEL_CONFIG;
  const seoDescription =
    winnerTake?.description ??
    `${activeRun?.topic ?? ""}\n\nSubscribe to ${activeChannel.channel_name} (${activeChannel.channel_handle})!\n#Shorts #HindiStories #StoryTime #ClipsOfStory`;
  const seoTags = (
    activeRun?.decision?.seo_tags ??
    activeRun?.publish_result?.tags ??
    winnerTake?.tags ??
    []
  ).join(", ");
  const pinnedComment =
    activeRun?.decision?.pinned_comment ??
    activeRun?.publish_result?.pinned_comment ??
    `Aapko kaunsa twist sabse best laga? Next part comment karo! — ${activeChannel.channel_handle}`;

  async function handleCopy(key: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((prev) => (prev === key ? null : prev)), 1800);
    } catch {
      setBanner({ kind: "err", text: "Clipboard copy failed — please copy manually." });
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
      const res = await fetch("/api/runs/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ topic: chosenTopic }),
      });
      if (res.status === 401) {
        setAuthLocked(true);
        setLoginError("Your session expired. Please sign in again.");
        setBanner(null);
        return;
      }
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
      const res = await fetch(`/api/runs/${activeRun.run_id}/approve`, {
        method: "POST",
        credentials: "same-origin",
      });
      if (res.status === 401) {
        setAuthLocked(true);
        setLoginError("Your session expired. Please sign in again.");
        setBanner(null);
        return;
      }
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
    <div className="mx-auto max-w-[1440px] px-6 py-6 space-y-6">
      {/* 1. CLEAN 1-ROW TOP HEADER BAR */}
      <header className="flex flex-col gap-4 border-b border-[#27272A] pb-5 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap items-center gap-3.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-[#27272A] bg-[#18181B] text-[#FAFAFA]">
            <Clapperboard className="h-5 w-5 text-[#6366F1]" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-lg font-semibold tracking-tight text-[#FAFAFA]">
                {activeChannel.channel_name}
              </h1>
              <span className="rounded-md border border-[#27272A] bg-[#18181B] px-2.5 py-0.5 text-[13px] font-medium text-[#A1A1AA]">
                {activeChannel.channel_handle}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-md border border-[#27272A] bg-[#111114] px-2.5 py-0.5 text-[13px] font-medium text-[#FAFAFA]">
                <span
                  className={`h-2 w-2 rounded-full ${
                    realtimeConnected || data?.source === "supabase"
                      ? "bg-[#22D3EE]"
                      : "bg-[#10B981]"
                  }`}
                />
                {realtimeConnected
                  ? "Cloud Realtime"
                  : data?.source === "supabase"
                    ? "Supabase Cloud"
                    : "Local"}
              </span>
            </div>
            <p className="mt-0.5 font-mono text-[13px] text-[#A1A1AA]">
              {activeChannel.channel_id} ·{" "}
              {data?.dispatchMode === "github_actions" ? "GitHub Actions Dispatch" : "Local Python Runner"}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {data?.authRequired && !authLocked && (
            <button
              type="button"
              onClick={handleLogout}
              disabled={busyAction !== null}
              className="studio-interactive inline-flex h-10 items-center gap-2 rounded-lg border border-[#27272A] bg-[#111114] px-3 text-sm font-medium text-[#A1A1AA] hover:bg-[#18181B] hover:text-[#FAFAFA] active:scale-[0.98] disabled:opacity-50"
            >
              <LogOut className="h-4 w-4" />
              Sign Out
            </button>
          )}
          <button
            type="button"
            onClick={loadOverview}
            disabled={busyAction !== null}
            className="studio-interactive inline-flex h-10 items-center gap-2 rounded-lg border border-[#27272A] bg-[#111114] px-3.5 text-sm font-medium text-[#FAFAFA] hover:bg-[#18181B] active:scale-[0.98] disabled:opacity-50"
          >
            <RefreshCw className="h-4 w-4 text-[#A1A1AA]" />
            Refresh
          </button>
          <button
            type="button"
            onClick={() => handleGenerate()}
            disabled={busyAction !== null}
            className="studio-interactive inline-flex h-10 items-center gap-2 rounded-lg bg-[#6366F1] px-4 text-sm font-medium text-[#FAFAFA] hover:bg-[#5558E6] active:scale-[0.98] disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" />
            {busyAction === "generate" ? "Running Pipeline..." : "Run Pipeline"}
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
            className="studio-interactive inline-flex h-10 items-center gap-2 rounded-lg border border-[#F59E0B]/50 bg-[#F59E0B]/15 px-4 text-sm font-medium text-[#FCD34D] hover:bg-[#F59E0B]/25 active:scale-[0.98] disabled:opacity-40"
          >
            <Upload className="h-4 w-4" />
            {busyAction === "approve"
              ? "Publishing..."
              : activeRun?.status === "published_public"
                ? "Published"
                : "Publish Live"}
          </button>
        </div>
      </header>

      {banner && (
        <div
          className={`animate-studio-enter rounded-xl border px-4 py-3 text-sm font-medium ${
            banner.kind === "ok"
              ? "border-[#10B981]/40 bg-[#10B981]/10 text-[#6EE7B7]"
              : banner.kind === "err"
                ? "border-[#EF4444]/40 bg-[#EF4444]/10 text-[#FCA5A5]"
                : "border-[#6366F1]/40 bg-[#6366F1]/10 text-[#C7D2FE]"
          }`}
        >
          {banner.text}
        </div>
      )}

      {/* 2. 4 CRISP EQUAL-WIDTH KPI CARDS */}
      <section className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-4">
        {/* KPI 1: YouTube Quota */}
        <div className="studio-card studio-interactive rounded-xl p-5 space-y-3">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-2 text-sm font-medium text-[#A1A1AA]">
              <Gauge className="h-4 w-4 text-[#6366F1]" />
              YouTube Quota
            </span>
            <span className="font-mono text-[13px] font-medium tabular-nums text-[#A1A1AA]">
              {quotaPct}%
            </span>
          </div>
          <p className="font-mono text-2xl font-semibold tabular-nums text-[#FAFAFA]">
            {(data?.quota.today_units_used ?? 0).toLocaleString()}
            <span className="text-sm font-normal text-[#A1A1AA]"> / 10,000</span>
          </p>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#27272A]">
            <div
              className="h-full rounded-full bg-[#6366F1] transition-all duration-300"
              style={{ width: `${quotaPct}%` }}
            />
          </div>
        </div>

        {/* KPI 2: Active Saga */}
        <div className="studio-card studio-interactive rounded-xl p-5 space-y-3">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-2 text-sm font-medium text-[#A1A1AA]">
              <Layers className="h-4 w-4 text-[#F59E0B]" />
              Active Saga
            </span>
            <span className="rounded-md border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2 py-0.5 font-mono text-[13px] font-semibold tabular-nums text-[#FCD34D]">
              {activeArc ? `Part ${activeArc.episode_number}/${activeArc.total_episodes}` : "Ep 1/10"}
            </span>
          </div>
          <p className="truncate text-[16px] font-semibold text-[#FAFAFA]">
            {activeArc ? activeArc.title : "Ready for Ep 1/10"}
          </p>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#27272A]">
            <div
              className="h-full rounded-full bg-[#F59E0B] transition-all duration-300"
              style={{ width: `${sagaPct}%` }}
            />
          </div>
        </div>

        {/* KPI 3: Latest Judge Score */}
        <div className="studio-card studio-interactive rounded-xl p-5 space-y-3">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-2 text-sm font-medium text-[#A1A1AA]">
              <Trophy className="h-4 w-4 text-[#F59E0B]" />
              Latest Judge Score
            </span>
          </div>
          <p className="font-mono text-2xl font-semibold tabular-nums text-[#FAFAFA]">
            {latestScoredRun?.decision?.winner_score ?? "—"}
            <span className="text-sm font-normal text-[#A1A1AA]"> / 100</span>
          </p>
          <p className="truncate text-[13px] text-[#A1A1AA]">
            {latestScoredRun?.decision
              ? `${latestScoredRun.decision.winner}${
                  latestScoredRun.decision.winner_duration_sec
                    ? ` · ${latestScoredRun.decision.winner_duration_sec}s`
                    : ""
                }`
              : "No judged run yet"}
          </p>
        </div>

        {/* KPI 4: Monetization Gate */}
        <div className="studio-card studio-interactive rounded-xl p-5 space-y-3">
          <span className="text-sm font-medium text-[#A1A1AA]">Monetization Gate</span>
          <div>
            <span
              className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-sm font-semibold ${
                copyrightSafe
                  ? "border-[#10B981]/40 bg-[#10B981]/10 text-[#34D399]"
                  : "border-[#EF4444]/40 bg-[#EF4444]/10 text-[#FCA5A5]"
              }`}
            >
              {copyrightSafe ? (
                <>
                  <ShieldCheck className="h-4 w-4" />
                  Copyright Safe
                </>
              ) : (
                <>
                  <ShieldAlert className="h-4 w-4" />
                  Review Blocked
                </>
              )}
            </span>
          </div>
          <p className="truncate text-[13px] text-[#A1A1AA]">
            {activeRun?.decision?.safety_notes ?? "Original script & safe voiceover"}
          </p>
        </div>
      </section>

      {/* 5-AGENT PIPELINE RAIL + TALL COMMAND BAR */}
      <section className="studio-card rounded-xl p-5 space-y-5">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {PIPELINE_AGENTS.map(({ id, label, icon: Icon }, idx) => {
            const latest = agentLatestStatus[id];
            const isRunning = latest?.status === "started";
            return (
              <div
                key={id}
                className={`rounded-lg border px-4 py-3 ${
                  isRunning
                    ? "border-[#22D3EE]/50 bg-[#18181B]"
                    : "border-[#27272A] bg-[#18181B]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-2 text-sm font-semibold text-[#FAFAFA]">
                    <Icon className="h-4 w-4 text-[#6366F1]" />
                    {label}
                  </span>
                  <div className="flex items-center gap-2">
                    <span className={`h-2 w-2 rounded-full ${agentDotColor(latest?.status)}`} />
                    {idx < PIPELINE_AGENTS.length - 1 && (
                      <ArrowRight className="hidden h-3.5 w-3.5 text-[#52525B] lg:block" />
                    )}
                  </div>
                </div>
                <p className="mt-1.5 truncate text-[13px] text-[#A1A1AA]">
                  {latest ? latest.message : "Ready"}
                </p>
              </div>
            );
          })}
        </div>

        {/* Tall Crisp Command Bar */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            handleGenerate();
          }}
          className="flex flex-col gap-3 md:flex-row md:items-center"
        >
          <input
            type="text"
            value={topicInput}
            onChange={(e) => setTopicInput(e.target.value)}
            placeholder="What if internet disappeared for 7 days? (Leave blank for Scout + Brain auto-pick)"
            className="h-12 flex-1 rounded-lg border border-[#27272A] bg-[#09090B] px-4 text-sm text-[#FAFAFA] placeholder:text-[#71717A] focus:border-[#6366F1] focus:outline-none"
          />
          <button
            type="submit"
            disabled={busyAction !== null}
            className="studio-interactive inline-flex h-12 shrink-0 items-center justify-center gap-2 rounded-lg bg-[#6366F1] px-6 text-sm font-semibold text-[#FAFAFA] hover:bg-[#5558E6] active:scale-[0.98] disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" />
            {busyAction === "generate" ? "Generating..." : "Make Short"}
          </button>
        </form>
      </section>

      {/* 3. SCREENING ROOM — 2-PART CINEMA LAYOUT */}
      <section className="studio-card rounded-xl p-6 space-y-6">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-[#27272A] pb-4">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-xl font-semibold tracking-tight text-[#FAFAFA]">
                Screening Room
              </h2>
              {activeRun && (
                <span className="font-mono text-[13px] text-[#A1A1AA]">
                  {activeRun.run_id}
                </span>
              )}
              {activeRun?.episode_number && (
                <span className="rounded-md border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2.5 py-0.5 font-mono text-[13px] font-semibold text-[#FCD34D]">
                  PART {activeRun.episode_number}/{activeRun.total_episodes ?? 10}
                </span>
              )}
              {activeRun?.pillar && getPillarBadge(activeRun.pillar) && (
                <span
                  className={`rounded-md border px-2.5 py-0.5 text-[13px] font-medium ${
                    getPillarBadge(activeRun.pillar)!.className
                  }`}
                >
                  {getPillarBadge(activeRun.pillar)!.label}
                </span>
              )}
              {activeRun && (
                <span
                  className={`rounded-md border px-2.5 py-0.5 text-[13px] font-semibold ${statusBadgeClasses(
                    activeRun.status
                  )}`}
                >
                  {activeRun.status.replace(/_/g, " ").toUpperCase()}
                </span>
              )}
            </div>
            <p className="text-base font-medium text-[#FAFAFA]">
              {activeRun ? activeRun.topic : "No run selected yet"}
            </p>
            {activeRun?.angle && (
              <p className="text-sm text-[#A1A1AA]">{activeRun.angle}</p>
            )}
          </div>

          {activeRun?.publish_result?.shorts_url && (
            <a
              href={activeRun.publish_result.shorts_url}
              target="_blank"
              rel="noreferrer"
              className="studio-interactive inline-flex h-10 items-center gap-2 rounded-lg border border-[#10B981]/40 bg-[#10B981]/10 px-4 text-sm font-medium text-[#34D399] hover:bg-[#10B981]/20"
            >
              <CheckCircle2 className="h-4 w-4" />
              View on YouTube
              <ExternalLink className="h-4 w-4" />
            </a>
          )}
        </div>

        {!activeRun ? (
          <div className="rounded-xl border border-dashed border-[#27272A] bg-[#09090B] p-12 text-center">
            <Clapperboard className="mx-auto h-10 w-10 text-[#52525B]" />
            <p className="mt-3 text-base font-medium text-[#FAFAFA]">
              Ready to screen your next Short
            </p>
            <p className="mt-1 text-sm text-[#A1A1AA]">
              Enter a topic in the command bar above and click Make Short.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            {/* LEFT: Hero 9:16 Preview Stage */}
            <div className="lg:col-span-5 flex flex-col items-center">
              <div className="w-full max-w-[360px] rounded-xl border border-[#27272A] bg-[#09090B] p-3">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-[#FAFAFA]">
                    {(selectedTakeFile === "best_take.mp4" ||
                      activeRun.decision?.winner === selectedTakeFile) && (
                      <Trophy className="h-4 w-4 text-[#F59E0B]" />
                    )}
                    {TAKE_SLOTS.find((s) => s.key === selectedTakeFile)?.label ?? selectedTakeFile}
                  </span>
                  {activeRun.episode_number && (
                    <span className="rounded border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2 py-0.5 font-mono text-[13px] font-semibold text-[#FCD34D]">
                      PART {activeRun.episode_number}/{activeRun.total_episodes ?? 10}
                    </span>
                  )}
                </div>

                <div className="aspect-[9/16] w-full overflow-hidden rounded-lg border border-[#27272A] bg-black">
                  {activeRun.available_videos.includes(selectedTakeFile) ? (
                    <video
                      key={`${activeRun.run_id}-${selectedTakeFile}`}
                      controls
                      preload="metadata"
                      playsInline
                      className="animate-studio-enter h-full w-full object-cover"
                      src={resolveVideoSrc(activeRun, selectedTakeFile)}
                    />
                  ) : (
                    <div className="flex h-full items-center justify-center p-6 text-center text-sm text-[#A1A1AA]">
                      {selectedTakeFile} is not available for this run.
                    </div>
                  )}
                </div>

                <div className="mt-3 space-y-1">
                  <p className="text-[16px] font-semibold text-[#FAFAFA]">
                    {activeTakeMeta?.title ?? activeRun.topic}
                  </p>
                  <p className="text-[13px] text-[#A1A1AA]">
                    {activeTakeMeta ? `${activeTakeMeta.duration_sec}s · ` : ""}
                    {activeTakeMeta?.style?.replace(/_/g, " ") ?? "2D Animated Short"}
                  </p>
                </div>
              </div>
            </div>

            {/* RIGHT: Take Selector + Auto-SEO Publishing Kit */}
            <div className="lg:col-span-7 space-y-6">
              {/* Stacked Clickable Take Cards */}
              <div className="space-y-3">
                <h3 className="text-[15px] font-semibold text-[#FAFAFA]">
                  Take Selector
                </h3>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  {TAKE_SLOTS.map((slot) => {
                    const exists = activeRun.available_videos.includes(slot.key);
                    const isSelected = selectedTakeFile === slot.key;
                    const isWinner =
                      slot.key === "best_take.mp4" ||
                      activeRun.decision?.winner === slot.key;
                    const scoreObj =
                      slot.key === "best_take.mp4"
                        ? activeRun.decision?.scores.find(
                            (s) => s.take_file === activeRun.decision?.winner
                          )
                        : activeRun.decision?.scores.find(
                            (s) => s.take_file === slot.key
                          );
                    const metaObj =
                      slot.key === "best_take.mp4"
                        ? winnerTake
                        : activeRun.meta?.takes?.find((t) => t.file === slot.key);

                    return (
                      <button
                        key={slot.key}
                        type="button"
                        disabled={!exists}
                        onClick={() => setSelectedTakeFile(slot.key)}
                        className={`studio-interactive flex flex-col justify-between rounded-xl border p-4 text-left active:scale-[0.98] disabled:opacity-40 ${
                          isSelected
                            ? "border-[#6366F1] bg-[#18181B]"
                            : "border-[#27272A] bg-[#111114] hover:bg-[#18181B]"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="inline-flex items-center gap-2 text-[15px] font-semibold text-[#FAFAFA]">
                            <Play className="h-3.5 w-3.5 text-[#6366F1]" />
                            {slot.label}
                          </span>
                          {scoreObj && (
                            <span className="font-mono text-sm font-semibold tabular-nums text-[#F59E0B]">
                              {scoreObj.total_score}
                            </span>
                          )}
                        </div>
                        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[13px] text-[#A1A1AA]">
                          <span>
                            {metaObj ? `${metaObj.duration_sec}s` : exists ? "Ready" : "Missing"}
                            {metaObj?.style ? ` · ${metaObj.style.replace(/_/g, " ")}` : ""}
                          </span>
                          {isWinner && (
                            <span className="inline-flex items-center gap-1 rounded border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2 py-0.5 text-[13px] font-medium text-[#FCD34D]">
                              <Trophy className="h-3.5 w-3.5" /> Winner
                            </span>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Auto-SEO Publishing Kit */}
              <div className="space-y-3">
                <h3 className="text-[15px] font-semibold text-[#FAFAFA]">
                  Auto-SEO Publishing Kit
                </h3>
                <div className="space-y-3">
                  {[
                    { key: "title", label: "Title", value: seoTitle },
                    { key: "desc", label: "Description & Hashtags", value: seoDescription },
                    { key: "tags", label: "Tags", value: seoTags },
                    { key: "comment", label: "Pinned Comment", value: pinnedComment },
                  ].map((item) => (
                    <div
                      key={item.key}
                      className="flex items-start justify-between gap-3 rounded-xl border border-[#27272A] bg-[#18181B] p-4"
                    >
                      <div className="min-w-0 space-y-1">
                        <p className="text-[13px] font-semibold text-[#A5B4FC]">
                          {item.label}
                        </p>
                        <p className="whitespace-pre-line text-sm text-[#FAFAFA]">
                          {item.value || "—"}
                        </p>
                      </div>
                      <button
                        type="button"
                        disabled={!item.value}
                        onClick={() => handleCopy(item.key, item.value)}
                        className="studio-interactive inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg border border-[#27272A] bg-[#111114] px-3 text-[13px] font-medium text-[#FAFAFA] hover:border-[#3F3F46] active:scale-[0.98] disabled:opacity-40"
                      >
                        {copiedKey === item.key ? (
                          <>
                            <Check className="h-3.5 w-3.5 text-[#10B981]" />
                            <span className="text-[#34D399]">Copied!</span>
                          </>
                        ) : (
                          <>
                            <Copy className="h-3.5 w-3.5 text-[#A1A1AA]" />
                            <span>Copy</span>
                          </>
                        )}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* 4. JUDGE BREAKDOWN — 3 SPACIOUS CARDS */}
      {activeRun?.decision && (
        <section className="studio-card rounded-xl p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="inline-flex items-center gap-2 text-xl font-semibold text-[#FAFAFA]">
              <Scale className="h-5 w-5 text-[#6366F1]" />
              Judge Breakdown
            </h2>
            <span className="rounded-md border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-3 py-1 font-mono text-[13px] font-semibold tabular-nums text-[#FCD34D]">
              Winner: {activeRun.decision.winner} ({activeRun.decision.winner_score} / 100)
            </span>
          </div>

          <p className="rounded-xl border border-[#27272A] bg-[#18181B] p-4 text-sm text-[#FAFAFA]">
            {activeRun.decision.reason}
          </p>

          <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
            {activeRun.decision.scores.map((s) => {
              const isWinner = s.take_file === activeRun.decision?.winner;
              return (
                <div
                  key={s.take_file}
                  className={`rounded-xl border p-5 space-y-4 ${
                    isWinner
                      ? "border-[#6366F1] bg-[#18181B]"
                      : "border-[#27272A] bg-[#111114]"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="text-[16px] font-semibold text-[#FAFAFA]">
                      {s.take_file}
                    </span>
                    <span className="font-mono text-lg font-bold tabular-nums text-[#F59E0B]">
                      {s.total_score}
                    </span>
                  </div>

                  <div className="space-y-3">
                    {CRITERIA.map(({ key, label }) => {
                      const val = getScoreValue(s, key);
                      if (val === null) return null;
                      return (
                        <div key={key} className="space-y-1">
                          <div className="flex justify-between text-sm">
                            <span className="text-[#A1A1AA]">{label}</span>
                            <span className="font-mono font-semibold tabular-nums text-[#FAFAFA]">
                              {val}
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-[#27272A]">
                            <div
                              className={`h-full rounded-full transition-all duration-300 ${
                                isWinner ? "bg-[#6366F1]" : "bg-[#52525B]"
                              }`}
                              style={{ width: `${Math.min(100, Math.max(0, val))}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  <p className="border-t border-[#27272A] pt-3 text-[13px] leading-relaxed text-[#A1A1AA]">
                    {s.critique}
                  </p>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* 5. TREND RADAR & RUN HISTORY (SPACIOUS TABBED SECTION) + CHANNEL STATS */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="studio-card rounded-xl p-6 lg:col-span-9 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#27272A] pb-4">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setActiveLibraryTab("runs")}
                className={`studio-interactive inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-semibold ${
                  activeLibraryTab === "runs"
                    ? "bg-[#6366F1] text-[#FAFAFA]"
                    : "border border-[#27272A] bg-[#18181B] text-[#A1A1AA] hover:text-[#FAFAFA]"
                }`}
              >
                <History className="h-4 w-4" />
                Run History ({data?.runs.length ?? 0})
              </button>
              <button
                type="button"
                onClick={() => setActiveLibraryTab("trends")}
                className={`studio-interactive inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-semibold ${
                  activeLibraryTab === "trends"
                    ? "bg-[#6366F1] text-[#FAFAFA]"
                    : "border border-[#27272A] bg-[#18181B] text-[#A1A1AA] hover:text-[#FAFAFA]"
                }`}
              >
                <Flame className="h-4 w-4" />
                Trend Radar ({data?.trends.length ?? 0})
              </button>
            </div>
          </div>

          {activeLibraryTab === "runs" ? (
            !data || data.runs.length === 0 ? (
              <p className="text-sm text-[#A1A1AA]">
                No runs yet. Generate your first Short above.
              </p>
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                {data.runs.map((run) => {
                  const selected = activeRun?.run_id === run.run_id;
                  const pb = getPillarBadge(run.pillar);
                  return (
                    <button
                      key={run.run_id}
                      type="button"
                      onClick={() => setSelectedRunId(run.run_id)}
                      className={`studio-interactive flex flex-col justify-between rounded-xl border p-4 text-left active:scale-[0.98] ${
                        selected
                          ? "border-[#6366F1] bg-[#18181B]"
                          : "border-[#27272A] bg-[#111114] hover:bg-[#18181B]"
                      }`}
                    >
                      <div className="space-y-2">
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono text-[13px] text-[#A1A1AA]">
                            {run.run_id}
                          </span>
                          <span
                            className={`shrink-0 rounded-md border px-2 py-0.5 text-[13px] font-medium ${statusBadgeClasses(
                              run.status
                            )}`}
                          >
                            {run.status.replace(/_/g, " ").toUpperCase()}
                          </span>
                        </div>
                        <p className="line-clamp-2 text-sm font-semibold text-[#FAFAFA]">
                          {run.topic}
                        </p>
                      </div>

                      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {run.episode_number && (
                            <span className="rounded border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2 py-0.5 font-mono text-[13px] font-semibold text-[#FCD34D]">
                              PART {run.episode_number}/{run.total_episodes ?? 10}
                            </span>
                          )}
                          {pb && (
                            <span
                              className={`rounded border px-2 py-0.5 text-[13px] font-medium ${pb.className}`}
                            >
                              {pb.label}
                            </span>
                          )}
                        </div>
                        {run.decision && (
                          <span className="font-mono text-[13px] font-semibold tabular-nums text-[#F59E0B]">
                            {run.decision.winner_score}/100
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            )
          ) : !data || data.trends.length === 0 ? (
            <p className="text-sm text-[#A1A1AA]">
              Run <code className="rounded bg-[#18181B] px-2 py-0.5">python -m agents.scout</code> to load trends.
            </p>
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {data.trends.slice(0, 12).map((trend, idx) => (
                <div
                  key={trend.trend_key ?? `${trend.title}-${idx}`}
                  className="studio-interactive flex flex-col justify-between rounded-xl border border-[#27272A] bg-[#18181B] p-4"
                >
                  <div className="flex items-start justify-between gap-3">
                    <p className="text-sm font-semibold text-[#FAFAFA]">{trend.title}</p>
                    <span className="shrink-0 rounded border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2 py-0.5 font-mono text-[13px] font-semibold tabular-nums text-[#FCD34D]">
                      {trend.score}
                    </span>
                  </div>
                  <div className="mt-4 flex items-center justify-between gap-2">
                    <span className="truncate text-[13px] text-[#A1A1AA]">
                      {trend.source}
                    </span>
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => handleGenerate(trend.title)}
                      className="studio-interactive shrink-0 rounded-lg bg-[#6366F1] px-3 py-1.5 text-[13px] font-semibold text-[#FAFAFA] hover:bg-[#5558E6] active:scale-[0.98] disabled:opacity-40"
                    >
                      Make Short
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Channel Snapshot Card */}
        <aside className="studio-card rounded-xl p-6 lg:col-span-3 space-y-4">
          <h2 className="inline-flex items-center gap-2 text-[16px] font-semibold text-[#FAFAFA]">
            <MessageSquare className="h-4 w-4 text-[#6366F1]" />
            Channel Analytics
          </h2>
          {data?.analytics ? (
            <div className="space-y-3">
              <div className="rounded-xl border border-[#27272A] bg-[#18181B] p-4">
                <p className="text-[13px] text-[#A1A1AA]">Subscribers</p>
                <p className="mt-1 font-mono text-2xl font-bold tabular-nums text-[#FAFAFA]">
                  {data.analytics.channel_stats.subscribers.toLocaleString()}
                </p>
              </div>
              <div className="rounded-xl border border-[#27272A] bg-[#18181B] p-4">
                <p className="text-[13px] text-[#A1A1AA]">Total Views</p>
                <p className="mt-1 font-mono text-2xl font-bold tabular-nums text-[#FAFAFA]">
                  {data.analytics.channel_stats.total_views.toLocaleString()}
                </p>
              </div>
              <div className="rounded-xl border border-[#27272A] bg-[#18181B] p-4">
                <p className="text-[13px] text-[#A1A1AA]">Published Videos</p>
                <p className="mt-1 font-mono text-2xl font-bold tabular-nums text-[#FAFAFA]">
                  {data.analytics.channel_stats.video_count.toLocaleString()}
                </p>
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-[#27272A] bg-[#18181B] p-4 space-y-2">
              <p className="text-sm font-medium text-[#FAFAFA]">No analytics snapshot yet</p>
              <p className="text-[13px] text-[#A1A1AA]">
                Run <code className="rounded bg-[#09090B] px-1.5 py-0.5">python main.py --analyze</code> to sync live YouTube metrics.
              </p>
            </div>
          )}
        </aside>
      </section>

      {/* 6. REALTIME TELEMETRY FEED */}
      <section className="studio-card rounded-xl p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            onClick={() => setLogsExpanded((v) => !v)}
            className="inline-flex items-center gap-2.5 text-[16px] font-semibold text-[#FAFAFA]"
          >
            <Activity className="h-4 w-4 text-[#22D3EE]" />
            Realtime Telemetry Feed
            <span className="rounded-md border border-[#27272A] bg-[#18181B] px-2.5 py-0.5 font-mono text-[13px] text-[#A1A1AA]">
              {realtimeConnected ? "LIVE" : `${filteredLogs.length} events`}
            </span>
            {logsExpanded ? (
              <ChevronUp className="h-4 w-4 text-[#A1A1AA]" />
            ) : (
              <ChevronDown className="h-4 w-4 text-[#A1A1AA]" />
            )}
          </button>

          {logsExpanded && (
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#71717A]" />
                <input
                  type="text"
                  value={logSearch}
                  onChange={(e) => setLogSearch(e.target.value)}
                  placeholder="Search logs..."
                  className="h-9 w-48 rounded-lg border border-[#27272A] bg-[#09090B] pl-9 pr-3 text-[13px] text-[#FAFAFA] placeholder:text-[#71717A] focus:border-[#6366F1] focus:outline-none"
                />
              </div>
              <select
                value={logAgentFilter}
                onChange={(e) => setLogAgentFilter(e.target.value)}
                className="h-9 rounded-lg border border-[#27272A] bg-[#09090B] px-3 text-[13px] text-[#FAFAFA] focus:border-[#6366F1] focus:outline-none"
              >
                <option value="all">All agents</option>
                {["scout", "brain", "creator", "judge", "publisher", "analyst", "supabase", "cli"].map(
                  (a) => (
                    <option key={a} value={a}>
                      {a}
                    </option>
                  )
                )}
              </select>
              <select
                value={logStatusFilter}
                onChange={(e) => setLogStatusFilter(e.target.value)}
                className="h-9 rounded-lg border border-[#27272A] bg-[#09090B] px-3 text-[13px] text-[#FAFAFA] focus:border-[#6366F1] focus:outline-none"
              >
                <option value="all">All statuses</option>
                {["started", "completed", "warning", "error"].map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        {logsExpanded && (
          <div className="mt-4 max-h-64 divide-y divide-[#27272A] overflow-y-auto rounded-lg border border-[#27272A] bg-[#09090B] font-mono text-[13px]">
            {filteredLogs.length === 0 ? (
              <p className="px-4 py-3 text-[#A1A1AA]">No matching telemetry events.</p>
            ) : (
              filteredLogs.slice(0, 30).map((log, i) => (
                <div
                  key={log.id ?? `${log.timestamp}-${i}`}
                  className="flex items-start gap-3 px-4 py-2.5"
                >
                  <span
                    className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${agentDotColor(
                      log.status
                    )}`}
                  />
                  <span className="w-24 shrink-0 font-semibold text-[#A5B4FC]">
                    {log.agent}
                  </span>
                  <span className="w-24 shrink-0 text-[#A1A1AA]">{log.status}</span>
                  <span className="text-[#FAFAFA]">{log.message}</span>
                </div>
              ))
            )}
          </div>
        )}
      </section>

      {/* STUDIO SIGN-IN MODAL (HttpOnly cookie session, zero manual header pasting) */}
      {authLocked && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="studio-signin-title"
        >
          <form
            onSubmit={handleLoginSubmit}
            className="studio-card animate-studio-enter w-full max-w-sm rounded-xl p-6 space-y-5"
          >
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-[#6366F1]/40 bg-[#6366F1]/10 text-[#A5B4FC]">
                <Lock className="h-5 w-5" />
              </div>
              <div>
                <h2 id="studio-signin-title" className="text-base font-semibold text-[#FAFAFA]">
                  Sign in to Studio
                </h2>
                <p className="text-[13px] text-[#A1A1AA]">
                  Enter your dashboard passcode once for a 30-day session.
                </p>
              </div>
            </div>

            <div className="space-y-2">
              <label
                htmlFor="studio-passcode"
                className="block text-[13px] font-medium text-[#A1A1AA]"
              >
                Dashboard Passcode
              </label>
              <input
                id="studio-passcode"
                type="password"
                autoFocus
                required
                value={loginInput}
                onChange={(e) => setLoginInput(e.target.value)}
                placeholder="Enter passcode"
                className="h-11 w-full rounded-lg border border-[#27272A] bg-[#09090B] px-3.5 text-sm text-[#FAFAFA] placeholder:text-[#71717A] focus:border-[#6366F1] focus:outline-none"
              />
              {loginError && (
                <p className="text-[13px] font-medium text-[#FCA5A5]">{loginError}</p>
              )}
            </div>

            <button
              type="submit"
              disabled={loginBusy || !loginInput.trim()}
              className="studio-interactive inline-flex h-11 w-full items-center justify-center gap-2 rounded-lg bg-[#6366F1] px-4 text-sm font-semibold text-[#FAFAFA] hover:bg-[#5558E6] active:scale-[0.98] disabled:opacity-50"
            >
              <Lock className="h-4 w-4" />
              {loginBusy ? "Signing in..." : "Unlock Mission Control"}
            </button>
          </form>
        </div>
      )}

      {/* PUBLISH LIVE CONFIRMATION MODAL (SOLID CRISP SURFACE, ZERO BLUR) */}
      {confirmOpen && activeRun && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="publish-confirm-title"
        >
          <div className="studio-card animate-studio-enter w-full max-w-md rounded-xl p-6 space-y-5">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-[#F59E0B]/40 bg-[#F59E0B]/10 text-[#FCD34D]">
                  <AlertTriangle className="h-5 w-5" />
                </div>
                <div>
                  <h2 id="publish-confirm-title" className="text-base font-semibold text-[#FAFAFA]">
                    Publish Live to YouTube?
                  </h2>
                  <p className="font-mono text-[13px] text-[#A1A1AA]">
                    {activeRun.run_id}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-[#18181B] hover:text-[#FAFAFA]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="rounded-lg border border-[#27272A] bg-[#18181B] p-4 space-y-2.5">
              <p className="text-sm font-semibold text-[#FAFAFA]">{seoTitle}</p>
              <div className="flex flex-wrap items-center gap-2">
                {activeRun.episode_number && (
                  <span className="rounded border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2 py-0.5 font-mono text-[13px] text-[#FCD34D]">
                    PART {activeRun.episode_number}/{activeRun.total_episodes ?? 10}
                  </span>
                )}
                <span className="rounded border border-[#10B981]/40 bg-[#10B981]/10 px-2 py-0.5 text-[13px] text-[#34D399]">
                  Copyright Safe
                </span>
              </div>
              <p className="text-[13px] text-[#A1A1AA]">
                This promotes <strong className="text-[#FAFAFA]">best_take.mp4</strong> to{" "}
                <strong className="text-[#FCD34D]">PUBLIC</strong> on{" "}
                <span className="font-mono text-[#FAFAFA]">{data?.channel.channel_id}</span>.
              </p>
            </div>

            <div className="flex items-center justify-end gap-3">
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="studio-interactive h-10 rounded-lg border border-[#27272A] bg-[#18181B] px-4 text-sm font-medium text-[#FAFAFA] hover:border-[#3F3F46]"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmPublish}
                className="studio-interactive inline-flex h-10 items-center gap-2 rounded-lg bg-[#F59E0B] px-4 text-sm font-semibold text-[#09090B] hover:bg-[#FBBF24] active:scale-[0.98]"
              >
                <Upload className="h-4 w-4" />
                Confirm Publish Live
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
