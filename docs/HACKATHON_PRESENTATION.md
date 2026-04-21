# YouTube Highlights Agent — Hackathon Documentation

> Multi-agent system that audits **visual product placement** across YouTube videos at scale.
> Built on **Google ADK + Vertex AI Agent Engine**, deployed automatically via **GitHub Actions + Workload Identity Federation**, and registered on **Gemini Enterprise**.

---

## 1. Executive Summary

Brands pay creators and broadcasters to make their products **appear on screen** — sometimes only in the background, often without a verbal mention. Auditing **how often** and **for how long** a logo, can or jersey is actually visible across long videos (matches, livestreams, reviews) is slow, subjective and hard to document.

**The YouTube Highlights Agent** automates that audit:

1. The user describes an **event** *and* a **brand/product** in a single sentence (e.g. *"How often does the Coca-Cola logo appear in 2022 World Cup videos?"*).
2. The agent searches YouTube, ranks the most relevant videos, watches the **top 3 in parallel** with a multimodal model, and produces a **cross-video brand visibility report** with timecodes and approximate on-screen exposure.

The result: a **first-pass ROI evidence pack** for media-intelligence and sponsorship teams, generated in minutes instead of hours.

| Item | Value |
|---|---|
| Project ID | `qwiklabs-gcp-01-10185911da63` |
| Project number | `40727297000` |
| Region | `us-central1` |
| Agent Engine ID | `1879364988787752960` |
| Engine resource | `projects/40727297000/locations/us-central1/reasoningEngines/1879364988787752960` |
| Display name | `resources-hackathon` |
| Models | `gemini-2.5-flash` (text agents) · `gemini-2.5-pro` (multimodal) |
| Repo | `nicomencia/HACKATHON` |

---

## 2. Problem Statement

- **Sector:** marketing agencies, media intelligence, sponsorship compliance, brands investing in YouTube creators.
- **Pain points:**
  - Manual frame-by-frame review of long videos is **expensive in time**.
  - Brand visibility audits are **subjective and hard to scale** across many creators or campaign renewals.
  - Reporting ROI to clients is **difficult without consistent timecodes and evidence**.
- **Why now:** multimodal LLMs (Gemini 2.5 Pro) can ingest a video URL directly and reason about visual content, making a *first-pass automated audit* viable.

---

## 3. Solution Overview

A **B2B SaaS-style** assistant that combines:

- **YouTube Data API v3** → discovery of candidate videos.
- A **multi-agent pipeline** orchestrated by **Google ADK** → split, search, rank, parallel multimodal audit, synthesis.
- **Vertex AI Agent Engine** → managed serverless runtime for the agent.
- **Gemini Enterprise / Agentspace** → end-user surface for business teams.

The agent is **not** a forensic frame counter; it is an **assistant for the first 80%** of an audit (locate evidence, estimate exposure, document timecodes), leaving the final precision pass to humans where it matters.

---

## 4. System Architecture

### 4.1 Pipeline (5 stages)

```
            ┌──────────────────────────────┐
User brief ─►│ 1. brief_splitter (LlmAgent)│  → event_context
            │   gemini-2.5-flash           │  → product_visual_target
            └──────────────┬───────────────┘
                           │
            ┌──────────────▼───────────────┐
            │ 2. youtube_search_agent      │  tool: youtube_search
            │   gemini-2.5-flash           │  → youtube_search_results_json
            └──────────────┬───────────────┘
                           │
            ┌──────────────▼───────────────┐
            │ 3. rank_agent                │  structured output (Pydantic)
            │   gemini-2.5-flash           │  → selected_videos (top 3)
            └──────────────┬───────────────┘
                           │
        ┌──────────────────┼──────────────────┐
        │                  │                  │
┌───────▼────────┐ ┌───────▼────────┐ ┌───────▼────────┐
│ 4a. audit_0    │ │ 4b. audit_1    │ │ 4c. audit_2    │   ParallelAgent
│ gemini-2.5-pro │ │ gemini-2.5-pro │ │ gemini-2.5-pro │   (multimodal,
│ video #1       │ │ video #2       │ │ video #3       │    one URL each)
└───────┬────────┘ └───────┬────────┘ └───────┬────────┘
        └──────────────────┼──────────────────┘
                           │
            ┌──────────────▼───────────────┐
            │ 5. cross_video_synthesizer   │  → Brand Visibility Summary
            │   gemini-2.5-flash           │
            └──────────────────────────────┘
```

Diagram source: `resources_hackathon/img/youtube_highlight_agent_diagram.png`.

### 4.2 ADK building blocks

- **`SequentialAgent`** (`youtube_highlights_root`) — orders the five stages.
- **`ParallelAgent`** (`parallel_placement_audits`) — runs 3 multimodal slots concurrently.
- **`LlmAgent`** — each stage; uses `output_schema` (Pydantic) for the splitter and the ranker, and `output_key` to publish results into session state.
- **Callbacks** — `before_model_callback`, `after_model_callback`, `after_tool_callback` are used to:
  - inject the YouTube video URL into the multimodal request as `FileData(file_uri=…, mime_type="video/*")`,
  - flatten structured outputs into clean state keys,
  - short-circuit empty parallel slots so we don't pay for unused multimodal calls,
  - guarantee prompt placeholders always exist (defensive `setdefault`).

### 4.3 Prompt isolation (key design choice)

The user's free-form brief mixes two unrelated concepts:

- **Event context** ("FIFA World Cup 2022 final") → drives **search & ranking**.
- **Product visual target** ("Coca-Cola logo on perimeter boards") → drives **multimodal vision**.

The **`brief_splitter`** uses Pydantic structured output (`AuditBriefSplit`) to deterministically separate them. Downstream agents only receive the slice they need — the search/rank chain never sees the brand (so titles aren't biased), and the vision chain never sees the event text (so the model focuses on pixels, not narrative).

---

## 5. Code Walkthrough

```
resources_hackathon/agent05_youtube_highlights_agent/
├── __init__.py
├── agent.py                 # Sub-agent graph, callbacks, Pydantic schemas, root_agent
├── prompt.py                # All 5 prompts (split / search / rank / multimodal / synthesizer)
├── tools.py                 # youtube_search → YouTube Data API v3
├── agent_engine_app.py      # AdkApp wrapper with telemetry + GCS artifacts
├── app_utils/
│   ├── deploy.py            # Click CLI: matches by (region, display_name) → updates in place
│   └── telemetry.py         # OpenTelemetry → Cloud Trace
├── README.md
└── README_CASO_USO_PRODUCT_PLACEMENT.md
```

### 5.1 `tools.py` — the only external tool

```python
def youtube_search(query: str, tool_context: ToolContext) -> list:
    youtube = build("youtube", "v3", developerKey=YOUTUBE_API_KEY)
    response = youtube.search().list(
        q=query, part="snippet", type="video",
        maxResults=15, videoEmbeddable="true",
    ).execute()
    return [
        {"video_id": item["id"]["videoId"],
         "title":    item["snippet"]["title"],
         "url":      f'https://www.youtube.com/watch?v={item["id"]["videoId"]}'}
        for item in response.get("items", [])
    ]
```

### 5.2 `agent.py` — orchestration highlights

- **Structured outputs** → `AuditBriefSplit` and `RankedVideos` Pydantic models guarantee parseable downstream state.
- **Multimodal injection** → `_make_vision_before_model(slot_index)` builds a closure that appends `Content(role="user", parts=[…, FileData(file_uri=url, mime_type="video/*")])` to the request, so Gemini 2.5 Pro watches the actual video.
- **Cost guardrail** → if the ranker returned fewer than 3 videos, the empty slot returns a synthetic `LlmResponse` instead of calling the model.
- **Models** are read from env (`GEMINI_MODEL`, `GEMINI_MULTIMODAL_MODEL`) with sensible defaults.

### 5.3 Output template

The synthesizer always produces a fixed-shape Markdown report so it can be consumed by downstream UIs:

```
Cross-Video Brand Visibility Summary:
Brand / visual target: <…>
Videos audited: <≤3>
Videos with clear brand presence (Yes): <int>
Videos with no clear presence: <int>
Videos unclear / partial: <int>
Aggregate estimated frames with visible brand (approximate): <int>
Caveats: <bullets>
Per-video one-liners: <title — Yes/No/Unclear + key timecode>
```

---

## 6. Local Development

```powershell
cd resources_hackathon

# 1. Install (Python 3.13 + uv)
uv sync --locked

# 2. Configure environment
copy .env.example .env
# Set: YOUTUBE_API_KEY, GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION, GOOGLE_GENAI_USE_VERTEXAI=True

# 3. Run the ADK playground locally
make playground          # or: uv run adk web
```

Sample brief to try:

> *"De los vídeos del Mundial de fútbol en YouTube, ¿en cuántos aparece el logo de Coca-Cola y cuánto dura en pantalla?"*

---

## 7. Deployment to Vertex AI Agent Engine

### 7.1 Why Agent Engine

- Fully managed serverless runtime for ADK apps.
- Built-in session/artifact services, autoscaling, IAM, Cloud Logging & Cloud Trace.
- One resource ID can be plugged into **Gemini Enterprise / Agentspace** as an action.

### 7.2 Deploy script (`app_utils/deploy.py`)

A small Click CLI that:

1. Exports a frozen `requirements.txt` from the `uv.lock`.
2. Matches existing reasoning engines by **(region, display_name)**.
3. **Updates in place** if found (preserves the engine ID), otherwise creates a new engine.
4. Writes `deployment_metadata.json` with the resulting resource name.

This is what allows the **same engine ID to live forever** across deploys — critical for downstream integrations.

### 7.3 Pinned production engine

```
projects/40727297000/locations/us-central1/reasoningEngines/1879364988787752960
display_name: resources-hackathon
region:       us-central1
```

The engine is also recorded in `resources_hackathon/deployment_metadata.json`.

### 7.4 Playground URL

After deploy, the engine is available in the Vertex AI console under
**Agent Engine → resources-hackathon** and can be tested in the integrated chat UI.

---

## 8. CI/CD — Auto-deploy on push to `main`

### 8.1 Workflow

`.github/workflows/deploy-agent-engine.yml` triggers on every push to `main` that touches:

- `resources_hackathon/agent05_youtube_highlights_agent/**`
- `resources_hackathon/pyproject.toml`, `uv.lock`, `Makefile`
- the workflow file itself

It also supports `workflow_dispatch` for manual runs.

### 8.2 Workload Identity Federation (no JSON keys)

Authentication uses **WIF** so we never store a service-account key:

| Item | Value |
|---|---|
| WIF pool | `projects/40727297000/locations/global/workloadIdentityPools/github-actions-pool` |
| WIF provider | `…/providers/github-provider` |
| Deploy SA | `gh-actions-deployer@qwiklabs-gcp-01-10185911da63.iam.gserviceaccount.com` |
| Repo binding | `principalSet://…/attribute.repository/nicomencia/HACKATHON` |
| Roles on SA | `roles/aiplatform.user`, `roles/aiplatform.admin`, `roles/storage.admin`, `roles/serviceusage.serviceUsageConsumer`, `roles/iam.serviceAccountUser` |

Full one-time setup is documented in `.github/WIF_SETUP.md`.

### 8.3 GitHub repo configuration

- **Environment:** `prod`
- **Variables:** `GCP_WIF_PROVIDER`, `GCP_DEPLOY_SA`
- **Secrets:** `YOUTUBE_API_KEY`

### 8.4 Engine drift protection

The workflow asserts the deployed engine ID matches `EXPECTED_AGENT_ENGINE_ID=1879364988787752960`. If anything ever creates a *new* engine (e.g. someone changes region or display name), the CI run **fails loudly** so we don't silently fork the deployment.

### 8.5 Reserved env vars (lessons learned)

`GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` and `GOOGLE_GENAI_USE_VERTEXAI` are **reserved** by Agent Engine and injected automatically. Passing them via `--set-env-vars` causes the deploy to fail. The workflow only forwards:

```
COMMIT_SHA=<sha>
YOUTUBE_API_KEY=<from-secret>
```

---

## 9. Gemini Enterprise Registration

The agent is exposed to business users via **Gemini Enterprise / Agentspace**.

```bash
# Pre-requisite (one time per project):
gcloud services enable discoveryengine.googleapis.com

# Register the deployed engine
uvx agent-starter-pack@0.41.1 register-gemini-enterprise \
  --agent-engine-id projects/40727297000/locations/us-central1/reasoningEngines/1879364988787752960 \
  --display-name "YouTube Highlights Agent" \
  --description "Cross-video visual product-placement auditor" \
  --registration-type adk \
  -y
```

The CLI reads sensible defaults from `deployment_metadata.json`. Once registered, end users can invoke the agent from the Gemini Enterprise web app like any other action.

---

## 10. Example End-to-End Run

**Input:**
> "Busca el logo de Coca-Cola en vídeos del Mundial de fútbol Qatar 2022."

**Splitter output (state):**
```json
{
  "event_context": "FIFA World Cup Qatar 2022 football match broadcast stadium",
  "product_visual_target": "Coca-Cola logo, cans, and branding visible on screen"
}
```

**Search:** 15 candidate videos retrieved via YouTube Data API.

**Ranker:** picks the 3 most representative event videos (ignoring sponsor mentions in titles).

**Parallel audits:** each multimodal agent returns:

```
Per-Video Visual Placement Audit:
Video slot: 1 of 3
Video Title: Argentina vs France | Final | FIFA World Cup Qatar 2022
Video URL: https://www.youtube.com/watch?v=…?t=187s
Timecode (primary): 03:07
Confidence: 8/10
Brand visible in this video: Yes
Estimated distinct on-screen segments: 6
Estimated total on-screen time: ~22 seconds
Estimated contributing frames (approximate): ~600
Explanation: Coca-Cola perimeter board visible behind the corner flag…
```

**Synthesizer:** aggregates into a `Cross-Video Brand Visibility Summary` with totals, caveats and per-video one-liners.

---

## 11. Lessons Learned

1. **Reserved env vars on Agent Engine** — `GOOGLE_CLOUD_*` and `GOOGLE_GENAI_USE_VERTEXAI` must not be passed via `--set-env-vars`. Discovered the hard way after the first deploy 400'd.
2. **Region matters** — moving an engine across regions creates a new engine. We pinned `us-central1` and added a CI assertion to prevent silent forks.
3. **Match-by-(region, display_name)** is the simplest stable strategy to keep updating the same engine ID across deploys.
4. **Prompt isolation via structured splitter** drastically improved both ranking quality (no sponsor bias in titles) and visual audit focus (model isn't distracted by event narrative).
5. **WIF > JSON keys** — zero secrets to rotate, scoped per-repo via `attribute.repository`.
6. **ParallelAgent with cost guardrails** — short-circuiting empty slots in `before_model_callback` saved unnecessary `gemini-2.5-pro` calls when the ranker returned <3 videos.

------

## 12. Strategic Roadmap: Optimization & Scalability

As the system transitions from a hackathon prototype to a production-grade tool, the following technical optimizations are planned to increase throughput and reduce operational costs:

* **Dynamic Frame Sampling & Keyframe Extraction**: Currently, the system passes full video data to Gemini 2.5 Pro. Future iterations will implement a pre-processing layer to extract keyframes or sample intervals (e.g., one frame every 2 seconds) to reduce token ingress and improve inference speed.
* **Expanded Video Corpus Auditing**: The current `ParallelAgent` architecture is capped at 3 concurrent audits to manage latency. This will be scaled to a distributed "Batch Audit" mode capable of processing 10+ videos per request by utilizing asynchronous worker pools.
* **Multi-Model Verification (Ensembling)**: Implementing a "Verification Agent" that uses a lighter model (Gemini 2.5 Flash) to cross-reference the findings of the Pro model, filtering out potential hallucinations in timecode reporting.
* **Automated Video Ingestion via Pub/Sub**: Moving beyond manual briefs to an automated monitoring system that triggers audits whenever a specific creator uploads a new video.

---

## 13. Advanced Functional Horizons: Market Intelligence

To provide deeper value for sponsorship and marketing teams, the agent will evolve from a visibility auditor into a comprehensive ROI engine:

* **Campaign Impact & Sentiment Synthesis**: Integrating social signals (comments, likes, and sentiment analysis) alongside visual placement to determine if the product appearance correlates with positive brand perception.
* **Automated Media Value (AMV) Reporting**: Generating complex reports that assign a monetary value to the visual exposure based on on-screen duration, logo size (prominence), and the video's total reach.
* **Competitor Benchmarking**: Introducing a "Share of Voice" functionality that audits a single video for multiple competing brands simultaneously to report which sponsor dominated the viewer's attention.
* **Direct Export Integrations**: Automating the delivery of "Evidence Packs" directly into CRM or Project Management tools (e.g., Salesforce, Monday.com) via dedicated ADK tool connectors.
* **Visual Contextualization**: Enhancing the `brief_splitter` to detect not just the logo, but the *context* of the placement—distinguishing between a background billboard, an organic product mention, or a dedicated paid integration.

---

## 14. Tech Stack

| Layer | Technology |
|---|---|
| Language / runtime | Python 3.13 |
| Package manager | `uv` (lockfile committed) |
| Agent framework | Google ADK 1.22.1 (`google-adk[a2a]`) |
| LLMs | Gemini 2.5 Flash (text), Gemini 2.5 Pro (multimodal) |
| External API | YouTube Data API v3 |
| Runtime | Vertex AI Agent Engine (`vertexai.agent_engines.AdkApp`) |
| Observability | Cloud Logging + Cloud Trace via OpenTelemetry |
| Artifacts | GCS via `GcsArtifactService` (in-memory fallback locally) |
| CI/CD | GitHub Actions + Workload Identity Federation |
| End-user surface | Gemini Enterprise / Agentspace |
| Scaffolding | `agent-starter-pack` 0.41.1 |

---

## 15. Repository Map

```
HACKATHON/
├── .github/
│   ├── workflows/deploy-agent-engine.yml   ← auto-deploy on push to main
│   └── WIF_SETUP.md                        ← one-time GCP setup
├── docs/
│   └── HACKATHON_PRESENTATION.md           ← this file
└── resources_hackathon/
    ├── Makefile                            ← install/lint/deploy/playground/register-…
    ├── pyproject.toml · uv.lock
    ├── deployment_metadata.json            ← pinned engine resource name
    └── agent05_youtube_highlights_agent/
        ├── agent.py · prompt.py · tools.py
        ├── agent_engine_app.py
        ├── app_utils/{deploy.py, telemetry.py, …}
        ├── README.md
        └── README_CASO_USO_PRODUCT_PLACEMENT.md
```

---

## 16. Key Links for the Demo

- **Live engine:** Vertex AI Console → Agent Engine → `resources-hackathon` (us-central1)
- **Engine ID:** `1879364988787752960`
- **GitHub repo:** `nicomencia/HACKATHON`
- **CI runs:** GitHub → Actions → *Deploy Agent Engine*

---

*End of document — ready to upload to NotebookLM as a single source for slide generation.*
