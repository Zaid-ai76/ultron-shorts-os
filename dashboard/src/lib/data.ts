import fs from "fs";
import path from "path";
import { isAuthEnforced } from "@/lib/auth";
import { DEFAULT_CHANNEL_CONFIG, type ChannelConfig } from "@/lib/channel";
import { getSupabaseServerClient } from "@/lib/supabase";

export type { ChannelConfig };

export const REPO_ROOT = process.env.ULTRON_REPO_ROOT?.trim()
  ? path.resolve(process.env.ULTRON_REPO_ROOT.trim())
  : path.resolve(process.cwd(), "..");
export const OUTPUT_DIR = path.join(REPO_ROOT, "output");
export const CONFIG_PATH = path.join(REPO_ROOT, "channel_config.json");
export const QUOTA_LOG_PATH = path.join(OUTPUT_DIR, "quota_log.json");
export const ANALYTICS_PATH = path.join(OUTPUT_DIR, "analytics_snapshot.json");
export const TRENDS_PATH = path.join(OUTPUT_DIR, "trends.json");
export const AGENT_LOGS_PATH = path.join(OUTPUT_DIR, "agent_logs.json");
export const STORY_ARCS_PATH = path.join(OUTPUT_DIR, "story_arcs.json");

export interface ActiveArc {
  arc_id: string;
  title: string;
  premise?: string;
  pillar?: string;
  episode_number: number;
  total_episodes: number;
  open_loops?: string[];
  recap_summary?: string;
  status?: string;
}

export interface TakeMeta {
  take_number: number;
  file: string;
  style: string;
  title: string;
  description: string;
  tags: string[];
  hook: string;
  narration: string;
  pacing_note: string;
  duration_sec: number;
  word_count: number;
  caption_cues: number;
  tts_source: string;
  media_source: string;
  file_size_bytes: number;
}

export interface TakeScore {
  take_file: string;
  hook: number;
  retention_pacing?: number;
  twist_payoff?: number;
  caption_readability: number;
  visual_match?: number;
  visual_story_clarity?: number;
  originality_safety: number;
  standalone_clarity?: number;
  arc_progression?: number;
  all_ages_appeal?: number;
  novelty_check?: number;
  duration_sec?: number;
  duration_ok?: boolean;
  copyright_safe?: boolean;
  safety_notes?: string;
  total_score: number;
  critique: string;
}

export interface JudgeDecision {
  run_id: string;
  topic: string;
  pillar?: string;
  arc_id?: string;
  arc_title?: string;
  episode_number?: number;
  total_episodes?: number;
  winner: string;
  winner_file: string;
  winner_score: number;
  winner_duration_sec?: number;
  duration_ok?: boolean;
  copyright_safe?: boolean;
  originality_safety_score?: number;
  safety_notes?: string;
  seo_title?: string;
  seo_tags?: string[];
  pinned_comment?: string;
  reason: string;
  scores: TakeScore[];
  judged_at: string;
  model: string;
}

export interface PublishResult {
  run_id: string;
  channel_id: string;
  video_id: string;
  shorts_url: string;
  studio_url: string;
  title: string;
  tags?: string[];
  pinned_comment?: string;
  privacy_status: string;
  uploaded_at: string;
  published_live_at?: string | null;
}

export interface RunSummary {
  run_id: string;
  topic: string;
  angle?: string;
  status: string;
  created_at?: string;
  winner?: string;
  pillar?: string;
  arc_id?: string;
  episode_number?: number;
  total_episodes?: number;
  available_videos: string[];
  video_urls?: Record<string, string>;
  meta: {
    takes?: TakeMeta[];
    youtube_video_id?: string;
    privacy_status?: string;
    visual_mode?: string;
    content_pillar?: string;
    format_mode?: string;
    arc_id?: string;
    arc_title?: string;
    episode_number?: number;
    total_episodes?: number;
  } | null;
  decision: JudgeDecision | null;
  publish_result: PublishResult | null;
}

export interface QuotaLog {
  daily_limit: number;
  today_key: string;
  today_units_used: number;
  today_uploads: number;
  recent_events: Array<{
    timestamp: string;
    action: string;
    units: number;
    uploads: number;
    run_id?: string | null;
  }>;
}

export interface TrendItem {
  trend_key?: string;
  title: string;
  source: string;
  url?: string;
  score: number;
  captured_at?: string;
}

export interface AgentLogEntry {
  id?: number;
  timestamp: string;
  agent: string;
  status: string;
  message: string;
  run_id?: string | null;
}

export interface AnalyticsSnapshot {
  captured_at: string;
  channel_stats: {
    subscribers: number;
    total_views: number;
    video_count: number;
  };
  recent_shorts: Array<{
    video_id: string;
    title: string;
    published_at: string;
    privacy_status: string;
    views: number;
    likes: number;
    comments: number;
    shorts_url: string;
  }>;
  comments_for_review: Array<{
    comment_id: string;
    video_title: string;
    author: string;
    text: string;
    like_count: number;
    draft_reply: string;
    approval_status: string;
  }>;
}

const ALLOWED_VIDEOS = new Set([
  "take_1.mp4",
  "take_2.mp4",
  "take_3.mp4",
  "best_take.mp4",
]);

function readJson<T>(filePath: string): T | null {
  try {
    if (!fs.existsSync(filePath)) return null;
    return JSON.parse(fs.readFileSync(filePath, "utf-8")) as T;
  } catch {
    return null;
  }
}

export function isValidRunId(runId: string): boolean {
  return /^run_[a-zA-Z0-9_-]+$/.test(runId);
}

export function isValidVideoName(filename: string): boolean {
  return ALLOWED_VIDEOS.has(filename);
}

export function getMissingGitHubDispatchVars(): string[] {
  const missing: string[] = [];
  if (!process.env.GITHUB_TOKEN?.trim()) missing.push("GITHUB_TOKEN");
  if (!process.env.GITHUB_OWNER?.trim()) missing.push("GITHUB_OWNER");
  if (!process.env.GITHUB_REPO?.trim()) missing.push("GITHUB_REPO");
  return missing;
}

export function isGitHubDispatchConfigured(): boolean {
  return getMissingGitHubDispatchVars().length === 0;
}

export async function dispatchGitHubWorkflow(inputs: {
  mode: "dry-run" | "run-once" | "publish-live" | "analyze";
  topic?: string;
  run_id?: string;
}): Promise<{ ok: boolean; status: number; message: string }> {
  const token = process.env.GITHUB_TOKEN?.trim();
  const owner = process.env.GITHUB_OWNER?.trim();
  const repo = process.env.GITHUB_REPO?.trim();
  const workflowFile =
    process.env.GITHUB_WORKFLOW_FILE?.trim() || "ultron-shorts.yml";
  const ref = process.env.GITHUB_REF?.trim() || "main";

  if (!token || !owner || !repo) {
    return {
      ok: false,
      status: 500,
      message: "GitHub dispatch env vars missing (GITHUB_TOKEN, GITHUB_OWNER, GITHUB_REPO).",
    };
  }

  const endpoint = `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${workflowFile}/dispatches`;
  const resp = await fetch(endpoint, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      ref,
      inputs: {
        mode: inputs.mode,
        topic: inputs.topic ?? "",
        run_id: inputs.run_id ?? "",
      },
    }),
  });

  if (resp.status === 204 || resp.ok) {
    return {
      ok: true,
      status: resp.status,
      message: `Dispatched GitHub Actions workflow (${workflowFile}) with mode=${inputs.mode}.`,
    };
  }
  const text = await resp.text();
  return {
    ok: false,
    status: resp.status,
    message: `GitHub Actions dispatch failed (${resp.status}): ${text.slice(0, 300)}`,
  };
}

export function getChannelConfig(): ChannelConfig {
  return readJson<ChannelConfig>(CONFIG_PATH) ?? { ...DEFAULT_CHANNEL_CONFIG };
}

export function getQuotaSummaryLocal(): QuotaLog {
  const todayKey = new Date().toISOString().slice(0, 10);
  const raw = readJson<{
    daily_limit?: number;
    days?: Record<
      string,
      {
        units_used?: number;
        uploads?: number;
        events?: QuotaLog["recent_events"];
      }
    >;
  }>(QUOTA_LOG_PATH);

  const day = raw?.days?.[todayKey];
  return {
    daily_limit: raw?.daily_limit ?? 10000,
    today_key: todayKey,
    today_units_used: day?.units_used ?? 0,
    today_uploads: day?.uploads ?? 0,
    recent_events: (day?.events ?? []).slice(-10).reverse(),
  };
}

export function listRunsLocal(): RunSummary[] {
  if (!fs.existsSync(OUTPUT_DIR)) return [];
  const entries = fs
    .readdirSync(OUTPUT_DIR, { withFileTypes: true })
    .filter((d) => d.isDirectory() && isValidRunId(d.name))
    .map((d) => d.name)
    .sort((a, b) => b.localeCompare(a));

  return entries.map((runId) => {
    const dir = path.join(OUTPUT_DIR, runId);
    const meta = readJson<
      RunSummary["meta"] & {
        topic?: string;
        angle?: string;
        status?: string;
        created_at?: string;
        winner?: string;
      }
    >(path.join(dir, "run_meta.json"));
    const decision = readJson<JudgeDecision>(path.join(dir, "decision.json"));
    const publishResult = readJson<PublishResult>(
      path.join(dir, "publish_result.json")
    );
    const availableVideos = Array.from(ALLOWED_VIDEOS).filter((name) =>
      fs.existsSync(path.join(dir, name))
    );

    return {
      run_id: runId,
      topic: meta?.topic ?? decision?.topic ?? runId,
      angle: meta?.angle,
      status: publishResult
        ? `published_${publishResult.privacy_status}`
        : decision
          ? "judged"
          : meta?.status ?? "unknown",
      created_at: meta?.created_at ?? decision?.judged_at,
      winner: decision?.winner ?? meta?.winner,
      pillar: meta?.content_pillar ?? meta?.format_mode,
      arc_id: meta?.arc_id,
      episode_number: meta?.episode_number,
      total_episodes: meta?.total_episodes,
      available_videos: availableVideos,
      meta: meta ?? null,
      decision,
      publish_result: publishResult,
    };
  });
}

export function getTrendsLocal(): TrendItem[] {
  const raw = readJson<{ candidates?: TrendItem[] }>(TRENDS_PATH);
  return (raw?.candidates ?? []).slice(0, 15);
}

export function getAgentLogsLocal(): AgentLogEntry[] {
  const raw = readJson<{ events?: AgentLogEntry[] } | AgentLogEntry[]>(AGENT_LOGS_PATH);
  const events = Array.isArray(raw) ? raw : raw?.events ?? [];
  return events.slice(-40).reverse();
}

export function getAnalyticsSnapshotLocal(): AnalyticsSnapshot | null {
  return readJson<AnalyticsSnapshot>(ANALYTICS_PATH);
}

export function getActiveArcLocal(): ActiveArc | null {
  const raw = readJson<{ active_arc?: ActiveArc | null }>(STORY_ARCS_PATH);
  return raw?.active_arc ?? null;
}

function deriveArcFromRuns(runs: RunSummary[]): ActiveArc | null {
  const match = runs.find((r) => r.arc_id && r.episode_number);
  if (!match || !match.arc_id || !match.episode_number) return null;
  return {
    arc_id: match.arc_id,
    title: match.meta?.arc_title ?? match.decision?.arc_title ?? match.topic,
    pillar: match.pillar,
    episode_number: match.episode_number,
    total_episodes: match.total_episodes ?? 10,
    status: "active",
  };
}

export async function getOverviewData() {
  const channel = getChannelConfig();
  const sb = getSupabaseServerClient();
  const todayKey = new Date().toISOString().slice(0, 10);

  if (!sb) {
    const runs = listRunsLocal();
    return {
      source: "local" as const,
      channel,
      quota: getQuotaSummaryLocal(),
      runs,
      activeArc: getActiveArcLocal() ?? deriveArcFromRuns(runs),
      trends: getTrendsLocal(),
      agentLogs: getAgentLogsLocal(),
      analytics: getAnalyticsSnapshotLocal(),
      dispatchMode: isGitHubDispatchConfigured() ? "github_actions" : "local_python",
      authRequired: isAuthEnforced(),
    };
  }

  try {
    const [runsRes, trendsRes, logsRes, quotaRes, arcStateRes] = await Promise.all([
      sb.from("runs").select("*").order("created_at", { ascending: false }).limit(25),
      sb.from("trends").select("*").order("score", { ascending: false }).limit(15),
      sb.from("agent_logs").select("*").order("created_at", { ascending: false }).limit(40),
      sb.from("quota_snapshots").select("*").eq("day_key", todayKey).maybeSingle(),
      sb.from("studio_state").select("value").eq("key", "story_arcs").maybeSingle(),
    ]);

    const queryErrors: string[] = [];
    if (runsRes.error) queryErrors.push(`runs: ${runsRes.error.message}`);
    if (trendsRes.error) queryErrors.push(`trends: ${trendsRes.error.message}`);
    if (logsRes.error) queryErrors.push(`agent_logs: ${logsRes.error.message}`);
    if (quotaRes.error) queryErrors.push(`quota_snapshots: ${quotaRes.error.message}`);
    if (arcStateRes.error && !arcStateRes.error.message.toLowerCase().includes("studio_state")) {
      queryErrors.push(`studio_state: ${arcStateRes.error.message}`);
    }
    if (queryErrors.length > 0) {
      console.error("[supabase] Overview query error(s):", queryErrors.join(" | "));
    }

    const runs: RunSummary[] = (runsRes.error ? [] : runsRes.data ?? []).map((row) => {
      const videoUrls = (row.video_urls as Record<string, string>) ?? {};
      return {
        run_id: row.run_id,
        topic: row.topic,
        angle: row.angle ?? undefined,
        status: row.status,
        created_at: row.created_at ?? undefined,
        winner: row.winner ?? undefined,
        pillar:
          (row.pillar as string | undefined) ??
          (row.format_mode as string | undefined) ??
          (row.meta as RunSummary["meta"])?.content_pillar,
        arc_id:
          (row.arc_id as string | undefined) ??
          (row.meta as RunSummary["meta"])?.arc_id,
        episode_number:
          (row.episode_number as number | undefined) ??
          (row.meta as RunSummary["meta"])?.episode_number,
        total_episodes: (row.meta as RunSummary["meta"])?.total_episodes,
        available_videos: Object.keys(videoUrls).filter((k) => ALLOWED_VIDEOS.has(k)),
        video_urls: videoUrls,
        meta: (row.meta as RunSummary["meta"]) ?? null,
        decision: (row.decision as JudgeDecision) ?? null,
        publish_result: (row.publish_result as PublishResult) ?? null,
      };
    });

    const trends: TrendItem[] = (trendsRes.error ? [] : trendsRes.data ?? []).map((t) => ({
      trend_key: t.trend_key,
      title: t.title,
      source: t.source,
      url: t.url ?? "",
      score: Number(t.score ?? 0),
      captured_at: t.captured_at,
    }));

    const agentLogs: AgentLogEntry[] = (logsRes.error ? [] : logsRes.data ?? []).map((l) => ({
      id: l.id,
      timestamp: l.created_at,
      agent: l.agent,
      status: l.status,
      message: l.message,
      run_id: l.run_id,
    }));

    const qRow = quotaRes.error ? null : quotaRes.data;
    const quota: QuotaLog = qRow
      ? {
          daily_limit: Number(qRow.daily_limit ?? 10000),
          today_key: qRow.day_key,
          today_units_used: Number(qRow.units_used ?? 0),
          today_uploads: Number(qRow.uploads ?? 0),
          recent_events: Array.isArray(qRow.events) ? qRow.events.slice(-10).reverse() : [],
        }
      : getQuotaSummaryLocal();

    const cloudArc =
      !arcStateRes.error &&
      arcStateRes.data?.value &&
      typeof arcStateRes.data.value === "object"
        ? ((arcStateRes.data.value as { active_arc?: ActiveArc | null }).active_arc ?? null)
        : null;

    const allCoreFailed = Boolean(runsRes.error && trendsRes.error && logsRes.error && quotaRes.error);
    const resolvedRuns = runs.length > 0 ? runs : listRunsLocal();
    return {
      source: allCoreFailed ? ("local" as const) : ("supabase" as const),
      channel,
      quota,
      runs: resolvedRuns,
      activeArc: cloudArc ?? getActiveArcLocal() ?? deriveArcFromRuns(resolvedRuns),
      trends: trends.length > 0 ? trends : getTrendsLocal(),
      agentLogs: agentLogs.length > 0 ? agentLogs : getAgentLogsLocal(),
      analytics: (qRow?.analytics as AnalyticsSnapshot | null) ?? getAnalyticsSnapshotLocal(),
      dispatchMode: isGitHubDispatchConfigured() ? "github_actions" : "local_python",
      authRequired: isAuthEnforced(),
      supabaseError: queryErrors.length > 0 ? queryErrors.join(" | ") : undefined,
    };
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    console.error("[supabase] Unexpected overview error:", message);
    const fallbackRuns = listRunsLocal();
    return {
      source: "local" as const,
      channel,
      quota: getQuotaSummaryLocal(),
      runs: fallbackRuns,
      activeArc: getActiveArcLocal() ?? deriveArcFromRuns(fallbackRuns),
      trends: getTrendsLocal(),
      agentLogs: getAgentLogsLocal(),
      analytics: getAnalyticsSnapshotLocal(),
      dispatchMode: isGitHubDispatchConfigured() ? "github_actions" : "local_python",
      authRequired: isAuthEnforced(),
      supabaseError: message,
    };
  }
}
