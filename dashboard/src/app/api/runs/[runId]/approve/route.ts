import { execFile } from "child_process";
import { promisify } from "util";
import { NextResponse } from "next/server";
import { isRequestAuthenticated, isVercelEnvironment } from "@/lib/auth";
import {
  dispatchGitHubWorkflow,
  getMissingGitHubDispatchVars,
  isGitHubDispatchConfigured,
  isValidRunId,
  REPO_ROOT,
} from "@/lib/data";

const execFileAsync = promisify(execFile);

export async function POST(
  req: Request,
  context: { params: Promise<{ runId: string }> }
) {
  const auth = await isRequestAuthenticated(req);
  if (!auth.ok) {
    return NextResponse.json({ error: auth.error }, { status: auth.status });
  }

  const { runId } = await context.params;
  if (!isValidRunId(runId)) {
    return NextResponse.json({ error: "Invalid run ID." }, { status: 400 });
  }

  // Cloud mode: trigger GitHub Actions workflow_dispatch
  if (isGitHubDispatchConfigured()) {
    const res = await dispatchGitHubWorkflow({ mode: "publish-live", run_id: runId });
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
  try {
    const { stdout, stderr } = await execFileAsync(
      "python",
      ["main.py", "--publish-live", "--run-id", runId],
      { cwd: REPO_ROOT, timeout: 180_000 }
    );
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
        error: e.stderr?.trim() || e.message || "Failed to publish Short.",
        stdout: e.stdout?.trim() || "",
      },
      { status: 500 }
    );
  }
}
