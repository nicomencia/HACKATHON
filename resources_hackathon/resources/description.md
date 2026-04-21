## ## Functional Description: Brand Placement Analyst
This agent is a multi-step AI system that automates the identification and analysis of visual brand occurrences within YouTube content based on a user's query.

### ### Core Workflow
1.  Search (Discovery):** The agent takes a natural language query (e.g., "Analyze the appearence of the Pixel 10 Pro in the MWC 2026") and uses the **YouTube Data API v3** to retrieve a list of relevant videos.
2.  Rank (Filtering):** A specialized **LlmAgent** (sub-agent) reviews the metadata of the search results to select the most promising video where a product placement is likely to occur, preventing wasted analysis on irrelevant content.
3.  Analyze & Pinpoint (Visual Verification):** The selected video is passed to a **multimodal agent** (powered by Gemini 2.5 Pro or Flash). This sub-agent performs a deep visual analysis to find the exact seconds the "Pixel phone" is visible on screen.
4.  **Reporting:** The agent generates a structured report including:
    * Timestamped Link:** A direct URL to the moment the product appears 
    * Visual Context:** An explanation of how the product was shown (e.g., "The phone is held by the presenter while discussing the camera") 
    * Confidence Score:** A rating (e.g., 9/10) of how certain the agent is that the brand was correctly identified.

---

## ## Concrete Use Cases
* Competitor Benchmarking:** Analyze how often a competitor's product appears in popular tech reviews compared to your own brand.
* Sponsorship Verification:** Automatically verify if an influencer fulfilled a contract by showing a product for the agreed-upon duration and in the correct context.
* Marketing Intelligence:** Identify "organic" (unpaid) product placements in viral videos to discover natural brand advocates.
* Safety & Compliance:** Ensure that brand products are not appearing in videos with controversial or "adverse" visual contexts.

---

## ## Possible Improvements & Extensions
* Multi-Video Batching:** Upgrade the `SequentialAgent` to a loop-based architecture that can analyze all top 7 search results instead of just the single "best" match.
* Duration Tracking:** Implement a feature to calculate the total "screen time" of the brand across the entire video, rather than just finding a single highlight 
* Sentiment Analysis Overlay:** Use the multimodal model to determine not just *if* the product is shown, but the *sentiment* of the scene (e.g., is the presenter smiling or looking frustrated while holding the phone?) 
* Logo Detection Integration:** Force the multimodal sub-agent to look for specific brand assets (logos, specific colors) to increase the **Confidence Score** in crowded scenes.
