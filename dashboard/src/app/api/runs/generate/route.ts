import { execFile } from "child_process";
import { promisify } from "util";
import { NextResponse } from "next/server";
import { isRequestAuthenticated, isVercelEnvironment } from "@/lib/auth";
import {
  dispatchGitHubWorkflow,
  getMissingGitHubDispatchVars,
  isGitHubDispatchConfigured,
  REPO_ROOT,
} from "@/lib/data";

const execFileAsync = promisify(execFile);

export async function POST(req: Request) {
  const auth = await isRequestAuthenticated(req);
  if (!auth.ok) {
    return NextResponse.json({ error: auth.error }, { status: auth.status });
  }

  let topic = "";
  try {
    const body = (await req.json()) as { topic?: string };
    topic = typeof body.topic === "string" ? body.topic.trim() : "";
  } catch {
    topic = "";
  }

  // Cloud mode: trigger GitHub Actions workflow_dispatch
  if (isGitHubDispatchConfigured()) {
    const res = await dispatchGitHubWorkflow({ mode: "dry-run", topic });
    return NextResponse.json(
      {
        ok: res.ok,
        mode: "github_actions",
        message: res.message,
        error: res.ok ? undefined : res.message,
      },
      { status: res.ok ? 202 : 500 }
    );
  }

  if (isVercelEnvironment()) {
    const missing = getMissingGitHubDispatchVars();
    return NextResponse.json(
      {
        ok: false,
        error: `GitHub Actions dispatch is not configured on Vercel. Missing env var(s): ${missing.join(", ")}.`,
      },
      { status: 503 }
    );
  }

  // Local fallback (non-Vercel only): run Python CLI directly
  const args = ["main.py", "--dry-run"];
  if (topic) {
    args.push("--topic", topic);
  }

  try {
    const { stdout, stderr } = await execFileAsync("python", args, {
      cwd: REPO_ROOT,
      timeout: 300_000,
    });
    return NextResponse.json({
      ok: true,
      mode: "local_python",
      stdout: stdout.trim(),
      stderr: stderr.trim(),
    });
  } catch (err) {
    const e = err as { stdout?: string; stderr?: string; message?: string };
    return NextResponse.json(
      {
        ok: false,
        error: e.stderr?.trim() || e.message || "Failed to generate new run.",
        stdout: e.stdout?.trim() || "",
      },
      { status: 500 }
    );
  }
}
