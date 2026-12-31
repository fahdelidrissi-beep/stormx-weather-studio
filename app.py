
import streamlit as st
import requests
from pathlib import Path
from tempfile import mkdtemp
from uuid import uuid4

from alerts import (
    CITIES as STUDIO_CITIES,
    NWSDataError,
    WPC_URLS,
    fetch_official_weather,
)
from script_generator import (
    EVENT_DATE,
    generate_script,
    periods_for_event,
    script_word_count,
)
from video_editor import (
    VideoAssemblyError,
    assemble_official_graphics_video,
    assemble_video,
    check_video_toolchain,
)
from video_generator import (
    DEFAULT_MODEL,
    SCENE_COUNT,
    VideoGenerationError,
    build_scene_prompts,
    generate_scene,
)
from media_studio import render_media_studio

st.set_page_config(
    page_title="StormX Weather Studio",
    page_icon="🌩️",
    layout="wide"
)

st.markdown("""
<style>
.stApp {
    background: #071321;
    color: white;
}
h1, h2, h3, p {
    color: white;
}
</style>
""", unsafe_allow_html=True)

st.session_state.setdefault("stormx_section", "weather")
weather_nav, video_nav = st.columns(2)
with weather_nav:
    if st.button(
        "🌦️ STORMX WEATHER DASHBOARD",
        type="primary" if st.session_state["stormx_section"] == "weather" else "secondary",
        use_container_width=True,
        key="nav-weather",
    ):
        st.session_state["stormx_section"] = "weather"
        st.rerun()
with video_nav:
    if st.button(
        "🎬 STORMX VIDEO PRODUCTION STUDIO",
        type="primary" if st.session_state["stormx_section"] == "video" else "secondary",
        use_container_width=True,
        key="nav-video",
    ):
        st.session_state["stormx_section"] = "video"
        st.rerun()

if st.session_state["stormx_section"] == "video":
    st.title("🎬 STORMX VIDEO PRODUCTION STUDIO")
    st.caption(
        "Upload Google Flow scenes, ElevenLabs narration, and an episode cover "
        "to build, review, and export a synchronized production."
    )
    render_media_studio()
    st.stop()

st.title("🌩️ STORMX WEATHER STUDIO")
st.caption("UNITED STATES | OFFICIAL WEATHER INTELLIGENCE")

CITIES = {
    "Los Angeles, California": (34.05, -118.24),
    "San Francisco, California": (37.77, -122.42),
    "San Diego, California": (32.72, -117.16),
    "Seattle, Washington": (47.61, -122.33),
    "Portland, Oregon": (45.52, -122.68),
    "Denver, Colorado": (39.74, -104.99),
    "Houston, Texas": (29.76, -95.37),
    "Dallas, Texas": (32.78, -96.80),
    "Miami, Florida": (25.76, -80.19),
    "Orlando, Florida": (28.54, -81.38),
    "New York, New York": (40.71, -74.01),
    "Chicago, Illinois": (41.88, -87.63),
    "Boston, Massachusetts": (42.36, -71.06),
    "Atlanta, Georgia": (33.75, -84.39)
}

HEADERS = {
    "User-Agent": "StormXWeatherStudio (weather dashboard)",
    "Accept": "application/geo+json"
}

@st.cache_data(ttl=600)
def get_weather(lat, lon):
    base = f"https://api.weather.gov/points/{lat},{lon}"

    response = requests.get(
        base, headers=HEADERS, timeout=20
    )
    response.raise_for_status()
    point = response.json()["properties"]

    forecast_url = point["forecast"]
    forecast_response = requests.get(
        forecast_url, headers=HEADERS, timeout=20
    )
    forecast_response.raise_for_status()

    alert_response = requests.get(
        "https://api.weather.gov/alerts/active",
        params={"point": f"{lat},{lon}"},
        headers=HEADERS,
        timeout=20
    )
    alert_response.raise_for_status()

    return (
        forecast_response.json()["properties"]["periods"],
        alert_response.json()["features"]
    )

city = st.selectbox(
    "SELECT US LOCATION",
    list(CITIES.keys())
)

lat, lon = CITIES[city]

st.divider()
st.subheader(f"📍 {city}")

if st.button("GET OFFICIAL WEATHER UPDATE"):
    st.cache_data.clear()

try:
    with st.spinner("Connecting to National Weather Service..."):
        periods, alerts = get_weather(lat, lon)

    st.success("Official NWS data retrieved")

    st.subheader("🚨 ACTIVE WEATHER ALERTS")

    if alerts:
        for alert in alerts:
            properties = alert["properties"]

            st.error(
                f"⚠️ {properties.get('event', 'Weather Alert')}"
            )
            st.write(
                properties.get(
                    "headline",
                    "See official alert details."
                )
            )
            st.caption(
                f"Severity: {properties.get('severity', 'Unknown')}"
            )
            st.write(
                properties.get(
                    "description",
                    "No additional description."
                )
            )
    else:
        st.info("No active NWS alerts returned for this location.")

    st.divider()
    st.subheader("🌦️ OFFICIAL FORECAST")

    for period in periods[:8]:
        with st.container(border=True):
            st.markdown(f"### {period['name']}")
            st.metric(
                "Temperature",
                f"{period['temperature']}°{period['temperatureUnit']}"
            )
            st.write(period["shortForecast"])
            st.write(f"Wind: {period['windSpeed']} {period['windDirection']}")

            st.caption(period.get("detailedForecast", ""))

except requests.RequestException as error:
    st.error("Unable to retrieve NWS weather data.")
    st.write(str(error))

st.divider()
st.caption("STORMX | Official weather information | NOAA / NWS")

st.divider()
st.header("🎥 NWS WEATHER VIDEO WORKFLOW")
st.caption(
    "Official NWS information drives the copy. Generated imagery is illustrative "
    "and is never presented as live radar or an observation."
)

studio_event = st.selectbox(
    "SELECT WEATHER EVENT",
    (
        "California winter storm outlook",
        "Custom U.S. weather bulletin",
    ),
    key="studio_event",
)
states = sorted({details[2] for details in STUDIO_CITIES.values()})
state_labels = {
    "CA": "California",
    "CO": "Colorado",
    "FL": "Florida",
    "IL": "Illinois",
    "MA": "Massachusetts",
    "NV": "Nevada",
    "NY": "New York",
    "OR": "Oregon",
    "TX": "Texas",
    "WA": "Washington",
}
selected_states = st.multiselect(
    "SELECT STATES TO CHECK",
    states,
    default=["CA"],
    format_func=lambda code: state_labels.get(code, code),
    key="studio_states",
)
available_cities = [
    city_name for city_name, details in STUDIO_CITIES.items()
    if details[2] in selected_states
]
if "studio_cities" in st.session_state:
    st.session_state["studio_cities"] = [
        city for city in st.session_state["studio_cities"]
        if city in available_cities
    ][:2]
default_cities = [
    city for city in (
        "San Francisco, California",
        "South Lake Tahoe, California",
        "Truckee, California",
    )
    if city in available_cities
]
selected_cities = st.multiselect(
    "SELECT FORECAST POINTS",
    available_cities,
    default=default_cities[:2],
    key="studio_cities",
    help="Select up to two forecast points. A selection does not imply an alert.",
)
too_many_cities = len(selected_cities) > 2
if too_many_cities:
    st.warning("Choose no more than two points for each production data check.")

production_mode = st.radio(
    "PRODUCTION MODE",
    (
        "Test mode — free preflight, no video",
        "Free official-NWS graphics video — no Veo",
        "Real video generation — Veo API",
    ),
    horizontal=True,
    key="studio_production_mode",
)
test_mode = production_mode.startswith("Test mode")
free_graphics_mode = production_mode.startswith("Free official-NWS")
if test_mode:
    st.info(
        "Free preflight: checks official NWS data, the dated script, and the "
        "FFmpeg export toolchain. It makes no Veo requests, creates no clips, "
        "and does not create or claim a final video."
    )

if st.button(
    "FETCH OFFICIAL NWS ALERTS AND FORECAST",
    type="primary",
    disabled=not selected_cities or too_many_cities,
):
    try:
        with st.spinner("Fetching point forecasts and active NWS alerts..."):
            st.session_state["studio_weather"] = fetch_official_weather(
                selected_cities
            )
        st.session_state.pop("studio_script", None)
        st.session_state.pop("studio_script_event", None)
        st.session_state.pop("studio_script_locations", None)
        st.session_state.pop("studio_scenes", None)
        st.session_state.pop("studio_video", None)
        st.session_state.pop("studio_free_video", None)
    except (NWSDataError, requests.RequestException, ValueError) as error:
        st.error(f"Official NWS data could not be fetched: {error}")

weather_data = st.session_state.get("studio_weather")
weather_matches_selection = (
    weather_data is not None
    and set(weather_data.get("locations", {})) == set(selected_cities)
)
if weather_data and weather_matches_selection:
    st.caption(f"Official data checked: {weather_data['retrieved_at']} (UTC)")
    for city_name in selected_cities:
        location = weather_data["locations"].get(city_name, {})
        with st.expander(f"Official records — {city_name}", expanded=True):
            if location.get("forecast_error"):
                st.warning(f"Forecast unavailable: {location['forecast_error']}")
            else:
                st.markdown(f"**Forecast:** {location.get('forecast_url')}")
                event_periods = periods_for_event(location.get("forecast", []))
                if not event_periods:
                    st.info(
                        f"NWS has not published a forecast period for "
                        f"{EVENT_DATE.strftime('%B %d, %Y')} at this point."
                    )
                for period in event_periods:
                    st.write(
                        f"**{period.get('name', 'Period')}:** "
                        f"{period.get('shortForecast', 'Forecast text unavailable')}"
                    )
                    details = period.get("detailedForecast")
                    if details:
                        st.caption(details)
            if location.get("alerts_error"):
                st.warning(f"Active-alert lookup unavailable: {location['alerts_error']}")
            elif not location.get("alerts"):
                st.info("No active alerts returned for this forecast point.")
            for alert in location.get("alerts", []):
                status = (
                    "VERIFIED ACTIVE"
                    if alert.get("verified_active")
                    else "NOT VERIFIED ACTIVE"
                )
                st.markdown(
                    f"**{alert['event']} — {alert['severity']} — {status}**  \n"
                    f"Affected area: {alert['area']}  \n"
                    f"Official status: {alert['status']}  \n"
                    f"Issued: {alert['issued'] or 'Not provided'}  \n"
                    f"Expires: {alert['expires'] or 'Not provided'}"
                )
                if alert.get("verification_notes"):
                    st.caption(
                        "Verification: " + ", ".join(alert["verification_notes"])
                    )
                if alert.get("headline"):
                    st.write(alert["headline"])
    st.markdown("**NOAA Weather Prediction Center references**")
    st.markdown(
        " | ".join(
            f"[{label}]({url})" for label, url in WPC_URLS.items()
        )
    )

if st.button(
    "GENERATE 50-SECOND ENGLISH SCRIPT",
    disabled=not weather_matches_selection or not selected_cities or too_many_cities,
):
    try:
        st.session_state["studio_script"] = generate_script(
            weather_data,
            selected_cities,
            studio_event,
        )
        st.session_state["studio_script_event"] = studio_event
        st.session_state["studio_script_locations"] = tuple(selected_cities)
        st.session_state.pop("studio_scenes", None)
        st.session_state.pop("studio_video", None)
    except (TypeError, ValueError, KeyError) as error:
        st.error(f"Script could not be generated: {error}")

script = st.session_state.get("studio_script")
script_matches_selection = (
    bool(script)
    and st.session_state.get("studio_script_event") == studio_event
    and st.session_state.get("studio_script_locations") == tuple(selected_cities)
    and weather_matches_selection
)
if script and not script_matches_selection:
    st.info(
        "Fetch current data and regenerate the script for the selected event "
        "and locations."
    )
    script = None
if script:
    st.subheader("ENGLISH BROADCAST SCRIPT")
    st.text_area("50-second read", script, height=230, key="studio_script_preview")
    st.caption(
        f"{script_word_count(script)} words | 50 seconds at approximately "
        "132 words per minute. Verified NWS alert data is identified separately "
        "from forecast guidance."
    )

if test_mode:
    if st.button(
        "RUN FREE STUDIO PREFLIGHT",
        disabled=not selected_cities or too_many_cities,
    ):
        checks = {
            "toolchain": check_video_toolchain(),
            "scene_plan": build_scene_prompts(studio_event, selected_cities),
        }
        try:
            with st.spinner("Fetching current official NWS data..."):
                checks["official_weather"] = fetch_official_weather(selected_cities)
        except (NWSDataError, requests.RequestException, ValueError) as error:
            checks["official_weather_error"] = str(error)
        if "official_weather" in checks:
            try:
                checks["script"] = generate_script(
                    checks["official_weather"], selected_cities, studio_event
                )
            except (TypeError, ValueError, KeyError) as error:
                checks["script_error"] = str(error)
        st.session_state["studio_preflight"] = checks
        st.session_state["studio_preflight_event"] = studio_event

    preflight = st.session_state.get("studio_preflight")
    if preflight:
        if (
            (
                "official_weather" in preflight
                and set(preflight["official_weather"]["locations"])
                != set(selected_cities)
            )
            or st.session_state.get("studio_preflight_event") != studio_event
        ):
            st.session_state.pop("studio_preflight", None)
            st.session_state.pop("studio_preflight_event", None)
            st.info("Run preflight again after changing the event or locations.")
        else:
            st.session_state["studio_preflight_event"] = studio_event
            toolchain_ready = all(
                result[0] for result in preflight["toolchain"].values()
            )
            official_data_ready = "official_weather" in preflight
            script_ready = "script" in preflight
            if toolchain_ready and official_data_ready and script_ready:
                st.success(
                    "Free preflight passed: official weather data was fetched, "
                    f"the script contains {script_word_count(preflight['script'])} "
                    "words, and export prerequisites are present."
                )
            else:
                st.warning(
                    "Free preflight ran without Veo calls. Review any missing "
                    "official-data, script, or export prerequisites below."
                )
            st.caption(
                "No video was generated. The script and setup checks are real; "
                "test mode creates no sample clips and does not prove that Veo "
                "account access is enabled."
            )
            if not official_data_ready:
                st.error(
                    "Official NWS fetch failed: "
                    + preflight.get(
                        "official_weather_error",
                        "No official weather response was returned.",
                    )
                )
            if not script_ready and "script_error" in preflight:
                st.error(f"Script check failed: {preflight['script_error']}")
            for label, (ok, detail) in preflight["toolchain"].items():
                if ok:
                    st.write(f"✅ **{label}:** {detail}")
                else:
                    st.error(f"❌ **{label}:** {detail}")
            st.caption(
                "Scene plan: "
                f"{len(preflight['scene_plan'])} Veo clips; "
                f"{SCENE_COUNT} × 8 seconds minus six 1-second transitions "
                "= 50 seconds. Real scene availability is not tested here."
            )
            if script_ready:
                with st.expander("Preflight broadcast script"):
                    st.text(preflight["script"])
elif free_graphics_mode:
    st.subheader("FREE OFFICIAL NWS GRAPHICS VIDEO")
    st.info(
        "Renders animated text/graphics from fetched official NWS records only. "
        "It does not call Veo and contains no generated weather scenes, fake "
        "radar, or fabricated observations."
    )
    if st.button(
        "CREATE FREE OFFICIAL-DATA VIDEO",
        disabled=not weather_matches_selection or not selected_cities or too_many_cities,
    ):
        output_dir = Path(mkdtemp(prefix="stormx-official-"))
        output_path = output_dir / "stormx-official-nws-bulletin.mp4"
        try:
            with st.spinner("Rendering official NWS text graphics and verifying MP4..."):
                video_path = assemble_official_graphics_video(
                    weather_data,
                    selected_cities,
                    output_path,
                    studio_event,
                )
            st.session_state["studio_free_video"] = {
                "path": str(video_path),
                "locations": tuple(selected_cities),
                "event": studio_event,
                "retrieved_at": weather_data["retrieved_at"],
            }
        except (VideoAssemblyError, OSError, TypeError, ValueError) as error:
            st.error(f"Official-data video export failed: {error}")

    free_video = st.session_state.get("studio_free_video")
    if free_video:
        if (
            free_video["locations"] != tuple(selected_cities)
            or free_video["event"] != studio_event
            or not weather_matches_selection
            or free_video["retrieved_at"] != weather_data.get("retrieved_at")
        ):
            st.info("Fetch current official data and render again for this selection.")
        elif Path(free_video["path"]).is_file():
            st.video(free_video["path"])
            st.download_button(
                "DOWNLOAD FREE OFFICIAL NWS MP4",
                data=Path(free_video["path"]).read_bytes(),
                file_name="stormx-official-nws-bulletin-2026-12-31.mp4",
                mime="video/mp4",
            )
else:
    st.subheader("REAL AI SCENE GENERATION")
    st.warning(
        "Veo generation can incur charges and requires API access. Generated "
        "scenes are illustrative, not live radar or weather observations."
    )
    api_key = st.secrets.get("GOOGLE_API_KEY", "")
    configured_model = st.secrets.get("VEO_MODEL", DEFAULT_MODEL)
    if not api_key:
        st.warning(
            "Veo is unavailable until GOOGLE_API_KEY is added to Streamlit "
            "Cloud → App settings → Secrets."
        )
    st.caption(f"Configured model: `{configured_model}`")
    if st.button(
        "GENERATE REAL AI SCENES",
        disabled=not api_key or not script_matches_selection,
        help="Makes seven paid Veo generation requests when credentials and access are valid.",
    ):
        session_dir = Path(mkdtemp(prefix="stormx-studio-"))
        scene_paths = []
        progress = st.progress(0, text="Preparing real Veo scene generation...")
        try:
            prompts = build_scene_prompts(studio_event, selected_cities)
            for index, prompt in enumerate(prompts):
                progress.progress(
                    index / SCENE_COUNT,
                    text=f"Generating real scene {index + 1} of {SCENE_COUNT}...",
                )
                clip_path = session_dir / f"scene-{index + 1}.mp4"
                generated = generate_scene(
                    prompt,
                    api_key,
                    clip_path,
                    model=configured_model,
                )
                if not generated.is_file() or generated.stat().st_size == 0:
                    raise VideoGenerationError(
                        f"Scene {index + 1} did not produce a video file."
                    )
                scene_paths.append(str(generated))
                st.session_state["studio_scenes"] = scene_paths
            progress.progress(1.0, text="All seven real Veo clip files are ready.")
            st.session_state["studio_video"] = None
        except (VideoGenerationError, OSError, ValueError) as error:
            progress.empty()
            st.error(
                f"Real AI generation stopped: {error} "
                f"({len(scene_paths)} of {SCENE_COUNT} scenes completed.)"
            )

    scenes = st.session_state.get("studio_scenes", [])
    if scenes:
        st.subheader("GENERATED CLIP PREVIEW")
        for index, clip_path in enumerate(scenes, start=1):
            with st.expander(f"Real scene {index} of {SCENE_COUNT}"):
                st.video(clip_path)

    if script_matches_selection and len(scenes) == SCENE_COUNT:
        if st.button("ASSEMBLE FINAL 50-SECOND VIDEO"):
            try:
                with st.spinner("Assembling and verifying the final MP4..."):
                    output_path = (
                        Path(scenes[0]).parent
                        / f"stormx-weather-bulletin-{uuid4().hex[:8]}.mp4"
                    )
                    video_path = assemble_video(
                        scenes,
                        output_path,
                        studio_event,
                        selected_cities,
                    )
                if not video_path.is_file():
                    raise VideoAssemblyError(
                        "The export did not create a downloadable MP4."
                    )
                st.session_state["studio_video"] = str(video_path)
            except (VideoAssemblyError, OSError, ValueError) as error:
                st.error(f"Final video export failed: {error}")

    final_video = st.session_state.get("studio_video")
    if final_video and Path(final_video).is_file():
        st.subheader("FINAL VIDEO")
        st.video(final_video)
        st.download_button(
            "DOWNLOAD FINAL MP4",
            data=Path(final_video).read_bytes(),
            file_name="stormx-weather-bulletin-2026-12-31.mp4",
            mime="video/mp4",
        )
