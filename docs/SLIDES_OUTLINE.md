# YouTube Highlights Agent — Slides Outline

> Companion to `HACKATHON_PRESENTATION.md`. One H2 = one slide. Bullets are slide content.
> Upload both files to NotebookLM and ask it to generate the deck from this outline.

---

## Slide 1 — Title

- **YouTube Highlights Agent**
- Cross-video visual product-placement audit, powered by Gemini
- Built on Google ADK · Deployed on Vertex AI Agent Engine · Surfaced in Gemini Enterprise
- Hackathon demo · `nicomencia/HACKATHON`

---

## Slide 2 — The Problem

- Brands pay creators so their product appears **on screen**, often without verbal mentions
- Auditing **how often / how long** a logo is visible across long videos is:
  - Slow (manual frame-by-frame review)
  - Subjective (no shared evidence format)
  - Hard to scale (many creators, many campaigns)
- Sponsorship & media-intelligence teams need **timecoded evidence in minutes, not hours**

---

## Slide 3 — The Solution in One Sentence

- Type a sentence that mixes an **event** and a **brand** — get a cross-video brand-visibility report with timecodes, exposure estimates and per-video evidence.

> *"How often does the Coca-Cola logo appear in 2022 World Cup videos?"* → automated audit in minutes.

---

## Slide 4 — Architecture (5-stage ADK pipeline)

```
brief_splitter → youtube_search → rank → ‖ audit×3 ‖ → cross_video_synthesizer
   flash            flash         flash      pro (parallel)        flash
```

- `SequentialAgent` orchestrates the chain
- `ParallelAgent` runs 3 multimodal slots concurrently
- All sub-agents are `LlmAgent`s with structured outputs and callbacks

---

## Slide 5 — Key Design Choice: Prompt Isolation

- User brief mixes **event** ("World Cup final") and **product** ("Coca-Cola logo")
- The **`brief_splitter`** uses Pydantic structured output to split deterministically
- Search & rank only see `event_context` → no sponsor bias from titles
- Multimodal & synthesizer only see `product_visual_target` → focus on pixels, not narrative

---

## Slide 6 — Multimodal Magic

- Each parallel slot injects a YouTube URL as `FileData(file_uri=url, mime_type="video/*")`
- Gemini 2.5 Pro **watches the actual video** and reports:
  - Brand visible (Yes / No / Unclear)
  - Primary timecode + additional sightings
  - Estimated on-screen segments, time, and approximate frames
  - Confidence + caveats
- Empty slots short-circuit to **save cost**

---

## Slide 7 — Tooling & Frameworks

- **Python 3.13** + `uv` (locked dependencies)
- **Google ADK 1.22.1** — `SequentialAgent`, `ParallelAgent`, `LlmAgent`, callbacks
- **Gemini 2.5 Flash** (text) + **2.5 Pro** (multimodal video)
- **YouTube Data API v3** — single tool, 15 candidates per query
- **Pydantic** — structured outputs (`AuditBriefSplit`, `RankedVideos`)

---

## Slide 8 — Deployment: Vertex AI Agent Engine

- Managed serverless runtime for ADK apps (`AdkApp`)
- Built-in: autoscaling, IAM, sessions, GCS artifacts, Cloud Trace, Cloud Logging
- **Pinned engine:**
  - Region: `us-central1`
  - ID: `1879364988787752960`
  - Resource: `projects/40727297000/locations/us-central1/reasoningEngines/1879364988787752960`
- The deploy script matches by **(region, display_name)** and **updates in place** → stable engine ID forever

---

## Slide 9 — CI/CD: Push to Main = Production Deploy

- `.github/workflows/deploy-agent-engine.yml` triggers on every relevant push
- Steps: WIF auth → install uv → `uv sync` → export pinned `requirements.txt` → deploy
- **Drift protection:** workflow asserts the engine ID stays `1879364988787752960` — fails CI if a new engine is created
- Path filters keep CI cheap (only runs when the agent or build changes)

---

## Slide 10 — Workload Identity Federation (no JSON keys)

- GitHub Actions exchanges its OIDC token for a short-lived GCP token
- **Pool:** `github-actions-pool` · **Provider:** `github-provider`
- **SA:** `gh-actions-deployer@qwiklabs-gcp-01-10185911da63.iam.gserviceaccount.com`
- Bound to repo via `principalSet://…/attribute.repository/nicomencia/HACKATHON`
- Roles: `aiplatform.user/admin`, `storage.admin`, `serviceusage.serviceUsageConsumer`, `iam.serviceAccountUser`
- Zero secrets to rotate

---

## Slide 11 — Lessons Learned

1. **Reserved env vars** on Agent Engine (`GOOGLE_CLOUD_*`, `GOOGLE_GENAI_USE_VERTEXAI`) cannot be passed via `--set-env-vars`
2. **Region pinning + display_name match** keeps the engine ID stable across deploys
3. **Drift assertion in CI** prevents silent forks of the deployment
4. **Prompt isolation** improves both ranking quality and visual-audit focus
5. **Cost guardrails in callbacks** — don't pay for empty parallel slots
6. **WIF beats JSON keys** — scoped per-repo, no rotation

---

## Slide 12 — Gemini Enterprise Integration

- One-time API enable: `gcloud services enable discoveryengine.googleapis.com`
- Register the deployed engine:

```bash
uvx agent-starter-pack@0.41.1 register-gemini-enterprise \
  --agent-engine-id projects/40727297000/locations/us-central1/reasoningEngines/1879364988787752960 \
  --display-name "YouTube Highlights Agent" \
  --registration-type adk -y
```

- End users invoke it from the **Gemini Enterprise** UI like any other action

---

## Slide 13 — Live Demo Script

1. Open Vertex AI Console → Agent Engine → `resources-hackathon`
2. Send brief: *"Busca el logo de Coca-Cola en vídeos del Mundial Qatar 2022"*
3. Show **state evolution**: split → search results → ranked top 3
4. Show **3 parallel multimodal reports** with real timecodes
5. Show **Cross-Video Brand Visibility Summary**
6. Push a tiny change to `main` → show GitHub Actions deploying live

---

## Slide 14 — Roadmap / Next Steps

- Add a **forensic mode** combining model output with sampled OpenCV frame matching
- Persist audits as Looker Studio datasets for ROI dashboards
- A2A integration: this agent as a sub-agent of a broader media-intelligence orchestrator
- Multi-platform: Twitch, TikTok, livestream archives
- Human-in-the-loop verification UI for high-stakes campaigns

---

## Slide 15 — Thank You

- **Repo:** `nicomencia/HACKATHON`
- **Engine:** `projects/40727297000/locations/us-central1/reasoningEngines/1879364988787752960`
- Questions?
