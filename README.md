# StormX Weather Studio

The existing Streamlit weather dashboard remains available alongside the
**STORMX VIDEO PRODUCTION STUDIO** workflow.

## Streamlit Cloud setup

1. Push the repository changes to the GitHub branch you deploy (usually `main`).
2. In Streamlit Community Cloud, open the app's **Settings → General** and
   confirm the repository, branch, and app entry point `app.py`. The committed
   `packages.txt` installs FFmpeg and DejaVu Sans during the Cloud build.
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

## Run locally

Install `requirements.txt`, install FFmpeg/FFprobe with `libx264`, `drawtext`,
and `xfade` support, then run:

```bash
streamlit run app.py
```

To enable Veo locally, add a Google AI API key to
`.streamlit/secrets.toml` (keep this file untracked and uncommitted):

```toml
GOOGLE_API_KEY = "your-key"
VEO_MODEL = "veo-3.1-generate-preview"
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
