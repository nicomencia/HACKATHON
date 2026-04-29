# Use Case: Visual Audit of Product Placement and Sponsorships

## Sector and Audience

- **Sector:** Marketing agencies, media, and **brands** that invest in YouTube creators (illustrative examples: energy drinks, gaming peripherals, sports lifestyle).
- **Who uses it:** Account teams, planning, legal/compliance for sponsorships, or media intelligence needing **timestamped evidence** without manually watching long videos.

## The Problem We Solve

Brands pay creators for a product to **appear on screen**—sometimes just in the background, without verbal mention. Auditing **how much time** or **at what moments** the object or brand is actually visible in a live stream or a **long-duration** video (e.g., hours) is:

- **Time-consuming** if done by a person frame by frame.
- **Subjective and not scalable** when there are many pieces, many creators, or campaign renewals.
- **Difficult to document** for ROI reports or client meetings without captures and consistent timecodes.

In other words: measuring **real visual exposure** should not depend on a human analyst rewinding for hours.

## The Product (B2B Vision)

A **Visual ROI Audit SaaS** (or module within a campaign measurement suite):

1. The agency enters a **prompt** that usually combines a **content category** (e.g., "Football World Cup videos", "NBA final") and a **visual brand or object** (e.g., "Coca-Cola logo", "can on the bench").
2. The system **searches YouTube**, **ranks** the results, and keeps the **3 most important videos** to audit in parallel (current pipeline configuration).
3. Three **multimodal** passes (one per video) estimate brand presence, **timecodes**, and **approximate frames/on-screen time** (model estimation, not a forensic frame-by-frame count).
4. A **synthesizer** agent summarizes: in **how many** of those videos the brand appears clearly and an **approximate aggregate** of frame exposure, with caveats for the client.

> **Important:** This agent is a **first-step assistant**: it accelerates localization and qualitative/quasi-quantitative evidence. For **exact duration in aggregate seconds** in very long videos, a commercial product usually combines this with systematic sampling, business rules, and human review at critical milestones.

## What This Agent Does (Pipeline)

| Stage | Role |
|--------|-----|
| Search | From the user's message, formulates a query to the YouTube Data API (up to 15 results) mixing **category + brand**. |
| Ranking | Chooses the **3 most relevant videos** (or fewer if there aren't many) to measure brand visibility in that context. |
| Parallel Audit | Three multimodal agents analyze each video separately: brand presence, segments, time estimation, and **approximate frames**. |
| Synthesis | **Cross-Video Brand Visibility Summary**: how many videos with clear presence, approximate aggregate totals, and caveats. |

The behavior is defined in `prompt.py` and the sub-agent descriptions in `agent.py`, aligned with this use case.

## Example Prompts for Demo or Evaluation

- *"Of the Football World Cup videos on YouTube, in how many does the Coca-Cola logo appear and how long does it last on screen?"* (example of **category + brand**.)
- *"Audit the latest stream from [channel]; look for [brand] cans visible on the desk."*
- *"Recent NBA highlights: visual presence of the [brand] logo in sideline advertising."*

## Technical Setup (Summary)

Same base as agent 05 from the hackathon: Vertex (`GOOGLE_GENAI_USE_VERTEXAI`), GCP project and region, and `YOUTUBE_API_KEY` for the YouTube API. See the main starter `README.md` and `.env.example` in the bundle root.

---

*Use case document associated with the code in `agent05_youtube_highlights_agent/`.*
