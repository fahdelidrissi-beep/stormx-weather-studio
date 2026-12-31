# StormX Weather Studio

Use the prominent navigation buttons at the top of the same Streamlit app to
switch between the **STORMX WEATHER DASHBOARD** (including its NWS/Veo
workflow) and the separate **STORMX VIDEO PRODUCTION STUDIO**. The production
studio is rendered directly from `app.py` through `media_studio.py`; it is not
a separate demo or deployment.

## Streamlit Cloud setup

1. Push `app.py`, `media_studio.py`, `ai_assist.py`, and the remaining project
   files to the GitHub branch you deploy (usually `main`).
2. In Streamlit Community Cloud, open the app's **Settings → General** and
   confirm this repository, the deployed branch, and the app entry point
   `app.py`. The committed `packages.txt` installs FFmpeg and DejaVu Sans
   during the Cloud build.
3. In **Settings → Secrets**, add the following TOML (replace the model only
   if your Google project has access to a different documented Veo model):

   ```toml
   GOOGLE_API_KEY = "YOUR_API_KEY_HERE"
   VEO_MODEL = "veo-3.1-generate-preview"
   ```

4. Create/copy the key in Google AI Studio for a Google project with Gemini API
   access. Confirm the project has Veo model access and the billing/quota needed
   for generation. Save the secrets and reboot the app. Do not put the key in
   GitHub source, commit it to `.streamlit/secrets.toml`, or paste it into a
   public issue.
5. In the studio, fetch current official NWS data. For a free actual video,
   select **Free official-NWS graphics video — no Veo** and click
   **CREATE FREE OFFICIAL-DATA VIDEO**. It renders text/graphics from fetched
   NWS records only; it creates no AI scenes, fake radar, or invented weather.
   The export is still subject to the Cloud runtime's FFmpeg availability.
6. **Test mode — free preflight, no video** checks NWS access, the date-specific
   script, and FFmpeg prerequisites without making Veo calls or creating media.
7. To produce cinematic AI scenes, select **Real video generation — Veo API** and click
   **GENERATE REAL AI SCENES**. Veo needs an enabled Google project, a valid API
   key, model access, and any required billing/quota. This runs seven real
   scene-generation requests and may incur charges.
8. Preview the generated clips, then click **ASSEMBLE FINAL 50-SECOND VIDEO**.
   The download control appears only after FFprobe confirms an MP4 container,
   H.264, 1080×1920, 50-second duration, and no audio stream.

The exact secret names expected by the app are `GOOGLE_API_KEY` and
`VEO_MODEL`. The default model is `veo-3.1-generate-preview`; the integration
uses Google's Gemini API `predictLongRunning` endpoint. A valid key alone does
not guarantee Veo model access.

## Upload-based production editor

The **UPLOAD-BASED PRODUCTION EDITOR** accepts MP4/MOV/WebM scenes, MP3/WAV
narration, and PNG/JPEG/WebP episode covers. It probes media with FFprobe,
shows clip metadata and previews, analyzes a compact narration waveform and
silence intervals, and offers an editable narration-section timeline. Add
`GOOGLE_API_KEY` to Streamlit secrets to enable paid Gemini audio transcription
and visual recommendations. `GEMINI_MODEL` optionally selects the model and
defaults to `gemini-2.5-flash`. Transcript words have editable text, timestamps,
and sentence IDs; sentence timings seed the timeline and reviewed words can
produce downloadable SRT subtitles or burned-in captions.

The scene assistant samples three frames per clip, sends those frames and the
script sections to Gemini, and returns visible-content descriptions and
suggestions with confidence/rationale. Inspect the sample evidence and check
**Approve suggestion** for each match before applying it. Descriptions only
represent sampled frames, not a full-video verification or geographic/weather
fact check. Without the API key these paid AI features are disabled, while
manual script mapping and FFmpeg editing remain available. Optional music is
ducked under normalized narration, optional effects are mixed quietly, and
section graphics and restrained transitions are editable.

The configured per-file upload limit is 1 GiB; deployment runtime limits may
be lower. Gemini inline audio requests are capped at 15 MiB after optional
FFmpeg downsampling; the uploaded master is never modified.

The synchronized review render and final export use FFmpeg to make an H.264
1080×1920, 30 fps MP4 with 48 kHz AAC audio, then FFprobe verifies its streams
and duration. A separate high-quality JPEG cover export is available.
Upscaling 720p source footage changes output dimensions, not source detail.
The existing NWS and Veo workflows remain available separately. AI transcripts,
timestamps, scene descriptions, and matches are suggestions that require
editorial verification; no match is applied automatically.

## Run locally

Install `requirements.txt`, install FFmpeg/FFprobe with `libx264`, `drawtext`,
and `xfade` support (plus the DejaVu Sans font for timeline graphics), then run
in a virtual environment (system Python may block pip via PEP 668):

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/streamlit run app.py
```

To enable Veo locally, add a Google AI API key to
`.streamlit/secrets.toml` (keep this file untracked and uncommitted):

```toml
GOOGLE_API_KEY = "your-key"
VEO_MODEL = "veo-3.1-generate-preview"
GEMINI_MODEL = "gemini-2.5-flash"
```

The studio fetches point forecasts and active alerts from the National Weather
Service API when requested. It labels an alert active only when its official
status, severity, affected area, issue time, and future expiration can be
verified. WPC links are provided for official excessive-rainfall and winter
weather outlooks. If a data source is unavailable, the studio reports that
failure instead of treating it as clear weather.

Veo clips are illustrative, not live radar or observed conditions. The final
export is silent, 1080x1920, H.264 MP4, and is verified for a 50-second runtime
before the download control is shown.
