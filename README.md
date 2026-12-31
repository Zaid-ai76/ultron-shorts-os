# Ultron Shorts OS

Python generates and judges animated Shorts. The Next.js dashboard displays runs and can request generation through GitHub Actions. Supabase stores shared state and media.

## Local checks

```powershell
python -m pip install -r requirements.txt
python check_project.py
python -m unittest discover -s tests -v
cd dashboard
npm ci
npm run build
npm run dev
```

## Configuration

See [Deployment setup](docs/deployment.md) for the exact GitHub and dashboard settings and where to enter them.

Copy `.env.example` to `.env` for the Python pipeline. Next.js reads its own environment from `dashboard/.env.local` or the deployment environment. Configure the dashboard's Supabase variables and GitHub dispatch variables there if using cloud generation. Configure the Python integration variables as GitHub Actions secrets for workflow runs. Set `ULTRON_REPO_ROOT` if the dashboard runs outside the repository directory.

`channel_config.json` controls the duration window and the number of takes. Set `takes_per_short` to 1 or 2 to reduce rendering work, or 3 for the full comparison. Narration exceeding the configured maximum is rejected before video rendering to avoid cutting speech.

The local checks do not generate videos or upload anything. Use `python main.py --dry-run` for a full generation run. It uses external services and may incur costs. Publishing remains a separate operation.

## Shared state

The CLI holds an operating-system lock for the entire run. GitHub Actions also queues studio workflows without canceling the active job. GitHub may replace an older pending job with a newer one.

Cloud writes compare the previously read `updated_at` value before updating each state file. Local hashes in `output/studio_sync_versions.json` distinguish local edits from cloud changes. If both changed, or a write fails, the run stops and preserves local files. Existing installations with differing local and cloud state and no recorded baseline also stop for review.

To resolve a conflict, save a copy of the local state and the corresponding Supabase `studio_state` rows, compare them, and reconcile the values. After confirming both copies match, remove `output/studio_sync_conflict.json` and retry. For a failed GitHub run, download its output artifact first. State files are updated individually, so check all three keys after a partial failure. Use the coordinated CLI and workflow for all writers.
