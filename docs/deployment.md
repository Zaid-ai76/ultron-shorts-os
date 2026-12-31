# Connect the dashboard and workflow

The repository's local Git remote identifies `Zaid-ai76/ultron-shorts-os`. The local branch is `main`. Confirm the branch exists on GitHub before using it below.

## 1. Set up the GitHub workflow

1. Open `https://github.com/Zaid-ai76/ultron-shorts-os` in your browser.
2. Open **Settings**, then **Secrets and variables**, then **Actions**.
3. Under **Repository secrets**, choose **New repository secret** for each name below. Enter the name in **Name** and its existing value in **Secret**, then save.

| Name | Value to paste |
| --- | --- |
| `GEMINI_API_KEY` | Your existing Gemini API key |
| `YOUTUBE_CLIENT_ID` | Your existing YouTube OAuth client ID |
| `YOUTUBE_CLIENT_SECRET` | Your existing YouTube OAuth client secret |
| `YOUTUBE_REFRESH_TOKEN` | Your existing YouTube refresh token |
| `SUPABASE_URL` | Your Supabase project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | Your existing Supabase server key |
| `SUPABASE_MEDIA_BUCKET` | Your existing media bucket name, usually `ultron-media` |
| `GEMINI_MODEL` | Optional model name, for example `gemini-3.5-flash-lite` |

These names match the current workflow. The model and bucket have code defaults when omitted. Keep the values in the settings page or your existing local configuration.

## 2. Set up the hosted dashboard

If you use Vercel, open your project, then **Settings → Environment Variables**. Add each name and value separately, select the environment you deploy to, and save. For another host, use its project environment settings.

| Name | Value to paste |
| --- | --- |
| `NEXT_PUBLIC_SUPABASE_URL` | The same project URL as `SUPABASE_URL` |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Your Supabase project's public anon key |
| `GITHUB_TOKEN` | Your existing GitHub token used for workflow dispatch |
| `GITHUB_OWNER` | `Zaid-ai76` |
| `GITHUB_REPO` | `ultron-shorts-os` |
| `GITHUB_WORKFLOW_FILE` | `ultron-shorts.yml` |
| `GITHUB_REF` | `main` |

Save and redeploy the dashboard so the new values are loaded. GitHub Actions repository secrets do not automatically become dashboard environment variables.

For local use, copy `dashboard/.env.example` to `dashboard/.env.local`, fill in the blank values, and run `npm run dev` from the `dashboard` folder. The root `.env` is for Python.

## 3. Verify

1. Open GitHub's **Actions** tab and select **Ultron Shorts OS**.
2. If you choose **Run workflow**, select `dry-run`. This generates videos and can use paid API quota.
3. Open the dashboard after redeployment and check that runs appear. A generation request should show up under GitHub Actions.

The workflow and dashboard must be deployed from a revision containing the existing workflow file. These steps do not publish a Short publicly.
