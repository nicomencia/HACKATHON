# Auto-deploy to Vertex AI Agent Engine via GitHub Actions

This repo deploys the **YouTube Highlights Agent** (display name
`product_placement_analyzer`) to the pinned reasoning engine

```
projects/513374161450/locations/us-central1/reasoningEngines/4171521277258891264
```

on every push to `main` that touches:

- `resources_hackathon/agent05_youtube_highlights_agent/**`
- `resources_hackathon/pyproject.toml`
- `resources_hackathon/uv.lock`
- `resources_hackathon/Makefile`
- `.github/workflows/deploy-agent-engine.yml`

…or when you manually run *Actions → Deploy Agent Engine → Run workflow*.

Authentication uses **Workload Identity Federation** — no long-lived service
account keys are stored in GitHub. The workflow lives in
[`.github/workflows/deploy-agent-engine.yml`](../.github/workflows/deploy-agent-engine.yml).

---

## Current GCP / GitHub binding

| Item                      | Value                                                                                                            |
| ------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| GCP project               | `sandbox-data-461011`                                                                                            |
| GCP project number        | `513374161450`                                                                                                   |
| Region                    | `us-central1`                                                                                                    |
| GitHub repo               | `nicomencia/gemini_enterprise_hackathon`                                                                         |
| WIF pool                  | `github-actions-pool`                                                                                            |
| WIF provider              | `github-provider`                                                                                                |
| Deployer service account  | `gh-actions-deployer@sandbox-data-461011.iam.gserviceaccount.com`                                                |
| Pinned reasoning engine   | `projects/513374161450/locations/us-central1/reasoningEngines/4171521277258891264`                               |
| Agent display name        | `product_placement_analyzer`                                                                                     |
| Logs bucket (stdout/genai)| `gs://sandbox-data-461011-agent-engine-logs`                                                                     |

---

## One-time GCP setup (run locally as a project owner)

```bash
# ---- 0. Variables -----------------------------------------------------------
export PROJECT_ID="sandbox-data-461011"
export PROJECT_NUMBER="513374161450"
export REGION="us-central1"
export GH_REPO="nicomencia/gemini_enterprise_hackathon"

export POOL_ID="github-actions-pool"
export PROVIDER_ID="github-provider"
export SA_NAME="gh-actions-deployer"
export SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "${PROJECT_ID}"

# ---- 1. Enable required services -------------------------------------------
gcloud services enable \
  iam.googleapis.com \
  iamcredentials.googleapis.com \
  sts.googleapis.com \
  aiplatform.googleapis.com \
  storage.googleapis.com \
  cloudresourcemanager.googleapis.com \
  serviceusage.googleapis.com

# ---- 2. Create the deployer service account --------------------------------
gcloud iam service-accounts create "${SA_NAME}" \
  --display-name="GitHub Actions - Agent Engine deployer"

# Roles needed to deploy / update an Agent Engine and use its staging bucket
for ROLE in \
  roles/aiplatform.user \
  roles/aiplatform.admin \
  roles/storage.admin \
  roles/serviceusage.serviceUsageConsumer \
  roles/iam.serviceAccountUser ; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="${ROLE}" --condition=None
done

# ---- 3. Create the Workload Identity pool & provider -----------------------
gcloud iam workload-identity-pools create "${POOL_ID}" \
  --location="global" \
  --display-name="GitHub Actions pool"

gcloud iam workload-identity-pools providers create-oidc "${PROVIDER_ID}" \
  --location="global" \
  --workload-identity-pool="${POOL_ID}" \
  --display-name="GitHub provider" \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.actor=assertion.actor,attribute.repository=assertion.repository,attribute.repository_owner=assertion.repository_owner,attribute.ref=assertion.ref" \
  --attribute-condition="assertion.repository=='${GH_REPO}'"

# ---- 4. Allow GitHub identities from this repo to impersonate the SA -------
gcloud iam service-accounts add-iam-policy-binding "${SA_EMAIL}" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/attribute.repository/${GH_REPO}"

# ---- 5. (Optional) GCS bucket for prompt/response logs ---------------------
gcloud storage buckets create gs://${PROJECT_ID}-agent-engine-logs \
  --location="${REGION}" --uniform-bucket-level-access

# Grant the Agent Engine runtime SA write access on the logs bucket
gcloud storage buckets add-iam-policy-binding gs://${PROJECT_ID}-agent-engine-logs \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/storage.objectAdmin"

# ---- 6. Print the values to paste into GitHub ------------------------------
echo "GCP_WIF_PROVIDER = projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/providers/${PROVIDER_ID}"
echo "GCP_DEPLOY_SA    = ${SA_EMAIL}"
```

### If you ever rename the GitHub repo

The provider's attribute condition and the SA principalSet binding both
encode the old `owner/repo` and must be updated:

```bash
# Update the attribute condition on the provider
gcloud iam workload-identity-pools providers update-oidc "${PROVIDER_ID}" \
  --location="global" --workload-identity-pool="${POOL_ID}" \
  --attribute-condition="assertion.repository=='${GH_REPO}'"

# Remove the old principalSet, add the new one
gcloud iam service-accounts remove-iam-policy-binding "${SA_EMAIL}" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/attribute.repository/<OLD_OWNER>/<OLD_REPO>"

gcloud iam service-accounts add-iam-policy-binding "${SA_EMAIL}" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/attribute.repository/${GH_REPO}"

# Locally:
git remote set-url origin https://github.com/${GH_REPO}.git
```

---

## One-time GitHub setup

In the repo **Settings**:

### `Settings → Environments → New environment → prod`

The workflow targets `environment: prod`. Optionally add required reviewers
so a deploy needs a manual approval click before it runs.

### `Settings → Secrets and variables → Actions`

| Type     | Name                | Value                                                                                                              |
| -------- | ------------------- | ------------------------------------------------------------------------------------------------------------------ |
| Variable | `GCP_WIF_PROVIDER`  | `projects/513374161450/locations/global/workloadIdentityPools/github-actions-pool/providers/github-provider`       |
| Variable | `GCP_DEPLOY_SA`     | `gh-actions-deployer@sandbox-data-461011.iam.gserviceaccount.com`                                                  |
| Secret   | `YOUTUBE_API_KEY`   | YouTube Data API v3 key                                                                                            |

> Variables and secrets can also be scoped per environment under
> `Environments → prod`. Either scope works — the workflow reads variables
> with `${{ vars.* }}` and secrets with `${{ secrets.* }}`.

---

## How it works

1. Push to `main` (or run the workflow manually).
2. GitHub mints an OIDC token for the job; `google-github-actions/auth@v2`
   exchanges it through WIF for short-lived GCP credentials of
   `gh-actions-deployer`.
3. The workflow runs `uv sync --locked`, exports the locked deps to
   `.requirements.txt`, then runs:

   ```
   python -m agent05_youtube_highlights_agent.app_utils.deploy …
   ```

   The deploy script lists existing engines, finds the one whose
   `display_name` matches `product_placement_analyzer` in
   `us-central1`, and **updates it in place** — so the Gemini Enterprise
   registration and the Agent Engine console URL keep working.

4. The next workflow step (`Assert deploy targeted the pinned engine`) fails
   the build if a *new* engine got created instead of updating
   `4171521277258891264`. This guards against accidental display-name
   collisions or a deleted pinned engine.

5. The runtime is launched with these env vars (all set in the workflow):

   | Var                                                  | Purpose                                                  |
   | ---------------------------------------------------- | -------------------------------------------------------- |
   | `COMMIT_SHA`                                         | Stamps the deployed code commit                          |
   | `YOUTUBE_API_KEY`                                    | Authenticates `youtube_search` tool                      |
   | `LOGS_BUCKET_NAME`                                   | GCS bucket for genai prompt/response logs                |
   | `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` | `SPAN_AND_EVENT` — capture full LLM I/O when OTel active |

   `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, and
   `GOOGLE_GENAI_USE_VERTEXAI` are **reserved** by Vertex AI Agent Engine
   and injected automatically — do not set them via `--set-env-vars`.

6. `deployment_metadata.json` is uploaded as a build artifact.

---

## Triggering manually

```
Actions → Deploy Agent Engine → Run workflow → main → Run workflow
```

Or with the gh CLI:

```bash
gh workflow run "Deploy Agent Engine" \
  --repo nicomencia/gemini_enterprise_hackathon --ref main
```

## Verifying the deploy

Open the engine playground:

<https://console.cloud.google.com/vertex-ai/agents/agent-engines/locations/us-central1/agent-engines/4171521277258891264/playground?project=sandbox-data-461011>

Inspect runtime stdout (debug funnel + ranker picks):

```bash
gcloud logging read \
  'resource.type="aiplatform.googleapis.com/ReasoningEngine"
   AND resource.labels.reasoning_engine_id="4171521277258891264"
   AND (textPayload:"[youtube_search]" OR textPayload:"[rank_output_callback]")' \
  --project=sandbox-data-461011 --limit=20 --freshness=30m \
  --format="value(timestamp,textPayload)"
```
