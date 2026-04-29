# Product-Placement Audit Agent (YouTube)

Multi-step AI agent that **audits how visible a brand or product actually is on YouTube**:
given a programme or event (e.g. *MWC 2026*) and a visual target (e.g. *Google Pixel logo*),
it searches YouTube, ranks the most relevant horizontal videos, runs a multimodal visual
audit on each in parallel, and returns a single Markdown report with timecoded evidence,
on-screen-time estimates, and direct links to the moments found.

Built with [Google ADK](https://google.github.io/adk-docs/) and deployed to
[Vertex AI Agent Engine](https://cloud.google.com/vertex-ai/generative-ai/docs/agent-engine/overview)
in `us-central1`.

![agent arch](docs/youtube_highlight_agent_diagram.png)

- 📄 Use case & B2B framing → [`docs/USE_CASE_PRODUCT_PLACEMENT.md`](docs/USE_CASE_PRODUCT_PLACEMENT.md)
- 🚀 Auto-deploy via GitHub Actions + WIF → [`docs/WIF_SETUP.md`](docs/WIF_SETUP.md)
- 🎤 Hackathon presentation & demo video → [`docs/presentation/`](docs/presentation/)

---

## What it does

| Stage | Agent | What it sees | What it produces |
|---|---|---|---|
| 1 | `brief_splitter` | Raw user prompt | Two clean strings: `event_context` (no brands) + `product_visual_target` (no event wording) |
| 2 | `youtube_search_agent` | only `event_context` | One YouTube query → top-25 raw results |
| 3 | `youtube_search` (tool) | YouTube Data API v3 | Filters Shorts (≤60s) + clips >10min, requires `videoEmbeddable` and `videoSyndicated`, sorts by views, returns 15 |
| 4 | `rank_agent` | only `event_context` + 15 candidates | Top **2** picks ranked by **topic-fit → view_count → horizontal format** |
| 5 | `parallel_placement_audits` (×2) | only `product_visual_target` + one video file each | Per-video audit: brand visible Yes/No, primary timecode, segments, on-screen seconds, % of duration, confidence 1–10 |
| 6 | `cross_video_synthesizer` | only `product_visual_target` + 2 audit reports | Cross-video draft summary |
| 7 | `output_refiner` | draft + ranked-videos JSON | Final user-facing Markdown with title, picks table, timecoded links |

Strict context isolation between stages keeps the visual auditor unbiased: it never sees
the brand wording when picking videos, and never sees the event wording when scanning frames.

## Models & quotas

- Default + first pass: `gemini-2.5-flash`
- Fallback (when Flash returns *Unclear* or Confidence < 5/10): `gemini-2.5-pro`
- 2 multimodal auditors run in parallel; videos capped at 10 minutes to stay within the
  Vertex multimodal RPM quota in `us-central1`.

## Deployment

Production runs on Vertex AI Agent Engine, pinned to a single reasoning engine
(`projects/513374161450/locations/us-central1/reasoningEngines/4171521277258891264`,
display name `product_placement_analyzer`).

Every push to `main` that touches `resources_hackathon/agent05_youtube_highlights_agent/**`
triggers [`.github/workflows/deploy-agent-engine.yml`](.github/workflows/deploy-agent-engine.yml),
which authenticates via Workload Identity Federation, exports locked deps with `uv`, and
**updates the pinned engine in place** (no new resource is created — the Gemini Enterprise
registration keeps working). The next workflow step asserts the pinned engine ID was hit and
fails the build otherwise.

Full one-time setup (WIF pool, deployer SA, GitHub vars/secrets, repo-rename runbook,
log-inspection commands) is in [`docs/WIF_SETUP.md`](docs/WIF_SETUP.md).

## Local run

```bash
cd resources_hackathon
uv sync --locked

gcloud auth application-default login
gcloud config set project YOUR_PROJECT_ID
gcloud auth application-default set-quota-project YOUR_PROJECT_ID
```

`.env` (in `resources_hackathon/`):

```bash
GOOGLE_CLOUD_PROJECT="YOUR_PROJECT_ID"
GOOGLE_CLOUD_LOCATION="us-central1"
GOOGLE_GENAI_USE_VERTEXAI="TRUE"
YOUTUBE_API_KEY="your_youtube_data_api_v3_key"
```

Then:

```bash
uv run adk web                                        # local browser UI
# or
uv run adk run agent05_youtube_highlights_agent       # CLI
```

The `YOUTUBE_API_KEY` requires **YouTube Data API v3** enabled in your GCP project
(APIs & Services → Credentials → Create credentials → API key, restricted to *YouTube
Data API v3*).

## Example prompt

> *Find Google branding in MWC 2026 Barcelona coverage.*

After splitting:
- **event_context:** `MWC 2026 Barcelona mobile world congress broadcast event footage`
- **product_visual_target:** `Google logo or Google branded signage visible on screen`

## Example output (abridged)

```
Product-Placement Audit — Google logo at MWC 2026

| # | Video                              |   Views | Duration | Brand visible | First sighting | On-screen est. | Confidence |
|---|------------------------------------|--------:|---------:|---------------|----------------|---------------:|-----------:|
| 1 | HONOR MWC 2026 Global Launch Event |  97,209 |     4:15 | Yes           | 01:23          | ~6s (2.4%)     |       8/10 |
| 2 | The Best Devices at MWC 2026       |  41,343 |     5:41 | No            | —              | 0s             |       9/10 |
```

Each row links to `https://www.youtube.com/watch?v=…&t=NNNs` so reviewers can jump
straight to the on-screen evidence.

## Repo layout

```
.github/workflows/deploy-agent-engine.yml   GitHub Actions auto-deploy (WIF)
docs/                                       Use case, WIF setup, diagrams, presentation
resources_hackathon/
  agent05_youtube_highlights_agent/         The agent (agent.py, prompt.py, tools.py, …)
  Makefile, pyproject.toml, uv.lock         Project + locked deps
  deployment_metadata.json                  Last deploy artefact
```
