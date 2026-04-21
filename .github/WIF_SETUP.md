# Auto-deploy to Vertex AI Agent Engine via GitHub Actions

This repo deploys the **YouTube Highlights Agent** to the existing reasoning
engine **`projects/40727297000/locations/us-east1/reasoningEngines/6624865420606177280`**
on every push to `main` that touches `resources_hackathon/agent05_youtube_highlights_agent/**`.

Authentication uses **Workload Identity Federation** — no long-lived service
account keys are stored in GitHub.

The workflow lives in [`.github/workflows/deploy-agent-engine.yml`](./workflows/deploy-agent-engine.yml).

---

## One-time GCP setup (run locally as a project owner)

Replace nothing — these values match this repo (`nicomencia/HACKATHON`,
project `qwiklabs-gcp-01-10185911da63`, project number `40727297000`).

```bash
# ---- 0. Variables -----------------------------------------------------------
export PROJECT_ID="qwiklabs-gcp-01-10185911da63"
export PROJECT_NUMBER="40727297000"
export REGION="us-east1"
export GH_REPO="nicomencia/HACKATHON"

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
# Restrict to the main branch only (recommended).
gcloud iam service-accounts add-iam-policy-binding "${SA_EMAIL}" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/attribute.repository/${GH_REPO}"

# ---- 5. Print the values to paste into GitHub ------------------------------
echo "GCP_WIF_PROVIDER = projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/providers/${PROVIDER_ID}"
echo "GCP_DEPLOY_SA    = ${SA_EMAIL}"
```

---

## One-time GitHub setup

In the repo **Settings**:

### `Settings → Environments → New environment → prod`
(The workflow targets `environment: prod`. Optionally add required reviewers
so a deploy needs a manual approval click before it runs.)

### `Settings → Secrets and variables → Actions`

| Type     | Name                | Value                                                                                                    |
| -------- | ------------------- | -------------------------------------------------------------------------------------------------------- |
| Variable | `GCP_WIF_PROVIDER`  | `projects/40727297000/locations/global/workloadIdentityPools/github-actions-pool/providers/github-provider` |
| Variable | `GCP_DEPLOY_SA`     | `gh-actions-deployer@qwiklabs-gcp-01-10185911da63.iam.gserviceaccount.com`                               |
| Secret   | `YOUTUBE_API_KEY`   | your YouTube Data API v3 key                                                                             |

> Variables (not secrets) can also be created **per environment** under
> `Environments → prod → Add variable`. That keeps prod-only credentials
> isolated. Either scope works — the workflow reads them with `${{ vars.* }}`.

---

## How it works

1. Push to `main` (or run the workflow manually via *Actions → Deploy Agent
   Engine → Run workflow*).
2. GitHub mints an OIDC token for the job; `google-github-actions/auth@v2`
   exchanges it through WIF for short-lived GCP credentials of the
   `gh-actions-deployer` service account.
3. The workflow runs `uv sync --locked`, exports the locked deps to the
   `.requirements.txt` file the deploy script expects, then runs:

   ```
   python -m agent05_youtube_highlights_agent.app_utils.deploy …
   ```

   That script lists existing engines, sees one whose `display_name` matches
   `resources-hackathon`, and **updates it in place** — so the Gemini
   Enterprise registration and the Agent Engine console URL keep working
   without any manual step.
4. The fresh `deployment_metadata.json` is uploaded as a build artifact for
   audit.

---

## Triggering manually

`Actions → Deploy Agent Engine → Run workflow → main → Run workflow`.

## Verifying the deploy

Open the engine playground:

<https://console.cloud.google.com/vertex-ai/agents/agent-engines/locations/us-east1/agent-engines/6624865420606177280/playground?project=qwiklabs-gcp-01-10185911da63>
