"""FFmpeg-based assembly and verification of the final 50-second video."""

from pathlib import Path
import json
import shutil
import subprocess
import textwrap

from script_generator import EVENT_DATE, periods_for_event

SCENE_SECONDS = 8
TRANSITION_SECONDS = 1
SCENE_COUNT = 7
OUTPUT_SECONDS = 50
WIDTH = 1080
HEIGHT = 1920
FPS = 30


class VideoAssemblyError(RuntimeError):
    """Raised when FFmpeg cannot create a compliant final video."""


def build_official_graphic_cards(weather_data, location_names, event_name):
    """Build seven text-only cards from fetched official NWS records."""
    locations = weather_data.get("locations", {})
    if not location_names:
        raise VideoAssemblyError("Select an NWS forecast point before exporting.")
    if any(name not in locations for name in location_names):
        raise VideoAssemblyError(
            "The selected points do not match the fetched official NWS data."
        )
    if any(locations[name].get("alerts_error") for name in location_names):
        raise VideoAssemblyError(
            "An active-alert lookup failed for a selected point. Refresh official "
            "NWS data before producing the bulletin."
        )

    retrieved = weather_data.get("retrieved_at")
    if not retrieved:
        raise VideoAssemblyError("The NWS retrieval timestamp is missing.")
    cards = [
        {
            "title": "STORMX | OFFICIAL NWS BULLETIN",
            "body": (
                f"{EVENT_DATE.strftime('%B %d, %Y')} | {event_name}\n"
                f"Forecast points: {', '.join(location_names)}\n"
                "OFFICIAL DATA GRAPHICS | NO AI FOOTAGE | NO LIVE RADAR"
            ),
        }
    ]

    for name in location_names[:2]:
        location = locations[name]
        if location.get("forecast_error"):
            forecast_text = f"NWS forecast unavailable: {location['forecast_error']}"
        else:
            target_periods = periods_for_event(location.get("forecast", []))
            if target_periods:
                details = []
                for period in target_periods[:2]:
                    details.append(
                        f"{period.get('name', 'NWS forecast period')}: "
                        f"{period.get('shortForecast', 'Forecast text unavailable')}"
                    )
                forecast_text = "\n".join(details)
            else:
                forecast_text = (
                    "NWS has not published a forecast period for "
                    f"{EVENT_DATE.strftime('%B %d, %Y')} at this point."
                )
        cards.append({"title": name.upper(), "body": forecast_text})

    active = []
    unverified = []
    for name in location_names:
        for alert in locations[name].get("alerts", []):
            details = (
                f"{alert.get('event', 'Weather alert')} | "
                f"{alert.get('severity', 'Unknown severity')} | "
                f"official area: {alert.get('area', 'Area unavailable')} | "
                f"selected point: {name} | status: {alert.get('status', 'Unknown')} | "
                f"issued: {alert.get('issued') or 'not provided'} | "
                f"expires: {alert.get('expires') or 'not provided'}"
            )
            if alert.get("verified_active"):
                active.append(details)
            else:
                notes = ", ".join(alert.get("verification_notes", []))
                unverified.append(f"{details} | not verified active: {notes}")
    if active:
        alert_body = "\n".join(active[:3])
        if len(active) > 3:
            alert_body += f"\n{len(active) - 3} additional verified alert(s) in NWS records."
    elif unverified:
        alert_body = "\n".join(unverified[:3])
        if len(unverified) > 3:
            alert_body += f"\n{len(unverified) - 3} additional unverified alert(s)."
    else:
        alert_body = (
            "NWS returned no active alert records for the selected points "
            f"at this check ({retrieved}). This is not a forecast of future conditions."
        )
    cards.append({"title": "NWS ACTIVE ALERT CHECK", "body": alert_body})

    cards.extend(
        [
            {
                "title": "PUBLIC SAFETY",
                "body": (
                    "Never drive through water covering a roadway.\n"
                    "Check official road conditions before travel.\n"
                    "Follow local emergency officials."
                ),
            },
            {
                "title": "OFFICIAL SOURCES",
                "body": (
                    f"NWS data retrieval (UTC): {retrieved}\n"
                    "National Weather Service: api.weather.gov\n"
                    "Graphics show the fetched NWS text only.\n"
                    "No AI-generated scenes or radar imagery are used."
                ),
            },
            {
                "title": "STORMX | STAY WEATHER AWARE",
                "body": (
                    f"Official NWS information checked for {', '.join(location_names)}.\n"
                    "Check the latest NWS forecast before you travel.\n"
                    "Tell us how conditions are changing where you are."
                ),
            },
        ]
    )
    while len(cards) < SCENE_COUNT:
        cards.insert(
            -1,
            {
                "title": "FORECAST POINT COVERAGE",
                "body": (
                    "This bulletin shows only the selected official NWS points.\n"
                    "Forecasts for other locations are not represented."
                ),
            },
        )
    if len(cards) != SCENE_COUNT:
        raise VideoAssemblyError(
            f"Expected {SCENE_COUNT} official-data cards; got {len(cards)}."
        )
    return cards


def _run(command, operation):
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=1800,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VideoAssemblyError(f"{operation} could not run: {error}") from error
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        excerpt = detail[-1][:500] if detail else "No FFmpeg details were returned."
        raise VideoAssemblyError(f"{operation} failed: {excerpt}")
    return result.stdout.strip()


def _probe(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise VideoAssemblyError(
            "FFprobe is required to verify clip duration and final MP4 properties."
        )
    output = _run(
        [
            ffprobe, "-v", "error", "-select_streams", "v:0",
            "-show_entries",
            "stream=codec_name,width,height,avg_frame_rate:format=duration",
            "-of", "json", str(path),
        ],
        "Video verification",
    )
    try:
        report = json.loads(output)
        stream = report["streams"][0]
        values = {
            "duration": float(report["format"]["duration"]),
            "width": int(stream["width"]),
            "height": int(stream["height"]),
            "codec_name": stream["codec_name"],
            "avg_frame_rate": stream["avg_frame_rate"],
        }
    except (IndexError, KeyError, TypeError, ValueError) as error:
        raise VideoAssemblyError("FFprobe returned incomplete video metadata.") from error
    return values


def _font_path():
    candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    )
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    raise VideoAssemblyError(
        "A system sans-serif font is required for accurate on-screen labels."
    )


def check_video_toolchain():
    """Report export prerequisites without creating or encoding any media."""
    checks = {}
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    checks["FFmpeg"] = (
        (True, ffmpeg) if ffmpeg else (False, "Not installed; Cloud uses packages.txt.")
    )
    checks["FFprobe"] = (
        (True, ffprobe) if ffprobe else (False, "Not installed; Cloud uses packages.txt.")
    )

    if ffmpeg:
        try:
            version = _run(
                [ffmpeg, "-version"],
                "FFmpeg version check",
            ).splitlines()[0]
            checks["FFmpeg version"] = (True, version)
        except VideoAssemblyError as error:
            checks["FFmpeg version"] = (False, str(error))
        try:
            encoders = _run(
                [ffmpeg, "-hide_banner", "-encoders"],
                "FFmpeg encoder check",
            )
            has_h264 = "libx264" in encoders
            checks["H.264 encoder"] = (
                has_h264,
                "libx264 available" if has_h264 else "FFmpeg was built without libx264.",
            )
        except VideoAssemblyError as error:
            checks["H.264 encoder"] = (False, str(error))
        try:
            filters = _run(
                [ffmpeg, "-hide_banner", "-filters"],
                "FFmpeg filter check",
            )
            missing = [
                name for name in ("drawtext", "xfade")
                if name not in filters
            ]
            checks["Graphics and transitions"] = (
                not missing,
                (
                    "drawtext and xfade available"
                    if not missing
                    else f"Missing FFmpeg filter(s): {', '.join(missing)}."
                ),
            )
        except VideoAssemblyError as error:
            checks["Graphics and transitions"] = (False, str(error))
    else:
        checks["H.264 encoder"] = (False, "Requires FFmpeg with libx264.")
        checks["Graphics and transitions"] = (
            False,
            "Requires FFmpeg with drawtext and xfade filters.",
        )

    try:
        checks["Broadcast font"] = (True, _font_path())
    except VideoAssemblyError as error:
        checks["Broadcast font"] = (False, str(error))

    scene_total = (
        SCENE_COUNT * SCENE_SECONDS
        - (SCENE_COUNT - 1) * TRANSITION_SECONDS
    )
    checks["50-second timing plan"] = (
        scene_total == OUTPUT_SECONDS,
        (
            f"{SCENE_COUNT} × {SCENE_SECONDS}s clips with "
            f"{SCENE_COUNT - 1} × {TRANSITION_SECONDS}s crossfades = "
            f"{scene_total}s"
        ),
    )
    return checks


def _filter_text_file(directory, index, text):
    path = Path(directory) / f"caption-{index}.txt"
    path.write_text(
        textwrap.fill(text.replace("\n", " ").strip(), width=30),
        encoding="utf-8",
    )
    return str(path)


def _render_cards(cards, output_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise VideoAssemblyError("FFmpeg is required to render the official graphics.")
    output = Path(output_path)
    if output.suffix.lower() != ".mp4":
        raise VideoAssemblyError("The final output path must use the .mp4 extension.")
    if output.exists():
        raise VideoAssemblyError(
            "The output path already exists; choose a new path to avoid overwriting."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    font = _escape_filter_path(_font_path())
    inputs = []
    filters = []
    backgrounds = ("0x071321", "0x0B2033", "0x10263A", "0x132A3D")
    for index, card in enumerate(cards):
        inputs.extend(
            [
                "-f", "lavfi", "-i",
                f"color=c={backgrounds[index % len(backgrounds)]}:"
                f"s={WIDTH}x{HEIGHT}:r={FPS}:d={SCENE_SECONDS}",
            ]
        )
        title_file = _escape_filter_path(
            _filter_text_file(output.parent, f"free-title-{index}", card["title"])
        )
        body_file = _escape_filter_path(
            _filter_text_file(output.parent, f"free-body-{index}", card["body"])
        )
        disclosure_file = _escape_filter_path(
            _filter_text_file(
                output.parent,
                f"free-disclosure-{index}",
                "OFFICIAL NWS TEXT GRAPHICS | NO AI FOOTAGE",
            )
        )
        filters.append(
            f"[{index}:v]"
            f"trim=duration={SCENE_SECONDS},setpts=PTS-STARTPTS,"
            f"fps={FPS},format=yuv420p,settb=AVTB,"
            f"drawtext=fontfile='{font}':textfile='{title_file}':"
            "expansion=none:fontcolor=white:fontsize=48:"
            "box=1:boxcolor=0x071321@0.95:boxborderw=22:"
            "x=58:y=150,"
            f"drawtext=fontfile='{font}':textfile='{body_file}':"
            "expansion=none:fontcolor=white:fontsize=36:line_spacing=18:"
            "box=1:boxcolor=0x071321@0.55:boxborderw=24:"
            "x=58:y=430,"
            f"drawtext=fontfile='{font}':textfile='{disclosure_file}':"
            "expansion=none:fontcolor=white:fontsize=24:"
            "box=1:boxcolor=0x071321@0.95:boxborderw=14:"
            "x=58:y=h-th-100"
            f"[card{index}]"
        )
    current = "[card0]"
    for index in range(1, SCENE_COUNT):
        next_label = f"[xfade{index}]"
        offset = index * (SCENE_SECONDS - TRANSITION_SECONDS)
        filters.append(
            f"{current}[card{index}]"
            f"xfade=transition=fade:duration={TRANSITION_SECONDS}:offset={offset}"
            f"{next_label}"
        )
        current = next_label

    try:
        _run(
            [
                ffmpeg, "-n", "-hide_banner", "-loglevel", "error",
                *inputs, "-filter_complex", ";".join(filters),
                "-map", current, "-an", "-t", str(OUTPUT_SECONDS),
                "-frames:v", str(OUTPUT_SECONDS * FPS), "-r", str(FPS),
                "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output),
            ],
            "Official-data graphics export",
        )
    except VideoAssemblyError:
        output.unlink(missing_ok=True)
        raise
    return output


def assemble_official_graphics_video(
    weather_data,
    location_names,
    output_path,
    event_name,
):
    """Render a no-AI, text-only official NWS video and verify the MP4."""
    cards = build_official_graphic_cards(weather_data, location_names, event_name)
    toolchain = check_video_toolchain()
    failed = [label for label, (ok, _) in toolchain.items() if not ok]
    if failed:
        raise VideoAssemblyError(
            "Video export prerequisites missing: " + ", ".join(failed)
        )
    output = _render_cards(cards, output_path)
    if not output.is_file() or output.stat().st_size == 0:
        raise VideoAssemblyError("Official graphics export did not create an MP4.")
    return _verify_final_video(output)


def _verify_final_video(output):
    metadata = _probe(output)
    if (
        metadata["codec_name"] != "h264"
        or metadata["width"] != WIDTH
        or metadata["height"] != HEIGHT
        or metadata["avg_frame_rate"] != f"{FPS}/1"
        or abs(metadata["duration"] - OUTPUT_SECONDS) > 0.05
    ):
        output.unlink(missing_ok=True)
        raise VideoAssemblyError(
            "Export verification failed: expected a 50-second, 1080x1920, "
            "30 fps H.264 MP4."
        )
    audio_streams = _run(
        [
            shutil.which("ffprobe"), "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(output),
        ],
        "Audio verification",
    )
    if audio_streams:
        output.unlink(missing_ok=True)
        raise VideoAssemblyError("The final MP4 unexpectedly contains an audio stream.")
    format_name = _run(
        [
            shutil.which("ffprobe"), "-v", "error", "-show_entries",
            "format=format_name", "-of", "default=noprint_wrappers=1:nokey=1",
            str(output),
        ],
        "Container verification",
    )
    if "mp4" not in format_name.split(","):
        output.unlink(missing_ok=True)
        raise VideoAssemblyError("The final video container is not MP4.")
    return output


def _escape_filter_path(path):
    return str(path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def assemble_video(clip_paths, output_path, event_name, location_labels):
    """Create exactly 50 seconds of 1080x1920 silent H.264 with crossfades."""
    if len(clip_paths) != SCENE_COUNT:
        raise VideoAssemblyError(
            f"Exactly {SCENE_COUNT} generated scenes are required for export."
        )
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise VideoAssemblyError(
            "FFmpeg is not installed. Install FFmpeg to assemble the final MP4."
        )

    normalized = [Path(path) for path in clip_paths]
    for path in normalized:
        if not path.is_file() or path.stat().st_size == 0:
            raise VideoAssemblyError(f"Generated scene is missing or empty: {path.name}")
        metadata = _probe(path)
        if metadata["duration"] < SCENE_SECONDS:
            raise VideoAssemblyError(
                f"{path.name} is {metadata['duration']:.2f}s; each scene must be "
                f"at least {SCENE_SECONDS}s to make a true 50-second cut."
            )
    output = Path(output_path)
    if output.suffix.lower() != ".mp4":
        raise VideoAssemblyError("The final output path must use the .mp4 extension.")
    if output.exists():
        raise VideoAssemblyError(
            "The output path already exists; choose a new path to avoid overwriting."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    font = _escape_filter_path(_font_path())
    locations = ", ".join(location_labels) or "United States"
    event_caption = _filter_text_file(
        output.parent, "event", f"STORMX | {event_name}"
    )
    location_caption = _filter_text_file(
        output.parent, "locations", locations
    )
    disclosure_caption = _filter_text_file(
        output.parent, "disclosure", "AI ILLUSTRATION - NOT LIVE RADAR"
    )
    inputs = []
    filters = []
    for index, path in enumerate(normalized):
        inputs.extend(["-i", str(path)])
        event_label = _escape_filter_path(event_caption)
        location_label = _escape_filter_path(location_caption)
        disclosure_label = _escape_filter_path(disclosure_caption)
        filters.append(
            f"[{index}:v]"
            f"trim=duration={SCENE_SECONDS},setpts=PTS-STARTPTS,"
            f"fps={FPS},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},setsar=1,format=yuv420p,settb=AVTB,"
            f"drawtext=fontfile='{font}':textfile='{event_label}':"
            "fontcolor=white:fontsize=44:box=1:boxcolor=0x071321@0.82:"
            "boxborderw=18:x=48:y=90,"
            f"drawtext=fontfile='{font}':textfile='{location_label}':"
            "fontcolor=white:fontsize=38:box=1:boxcolor=0x071321@0.82:"
            "boxborderw=16:x=48:y=h-th-155,"
            f"drawtext=fontfile='{font}':textfile='{disclosure_label}':"
            "fontcolor=white:fontsize=28:box=1:boxcolor=0x071321@0.82:"
            "boxborderw=12:x=48:y=h-th-80"
            f"[scene{index}]"
        )

    current = "[scene0]"
    for index in range(1, SCENE_COUNT):
        next_label = f"[xfade{index}]"
        offset = index * (SCENE_SECONDS - TRANSITION_SECONDS)
        filters.append(
            f"{current}[scene{index}]"
            f"xfade=transition=fade:duration={TRANSITION_SECONDS}:offset={offset}"
            f"{next_label}"
        )
        current = next_label

    command = [
        ffmpeg, "-n", "-hide_banner", "-loglevel", "error",
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", current, "-an", "-t", str(OUTPUT_SECONDS),
        "-frames:v", str(OUTPUT_SECONDS * FPS), "-r", str(FPS),
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(output),
    ]
    _run(command, "Final video export")
    if not output.is_file() or output.stat().st_size == 0:
        raise VideoAssemblyError("FFmpeg finished without creating an MP4 file.")

    metadata = _probe(output)
    if (
        metadata["codec_name"] != "h264"
        or metadata["width"] != WIDTH
        or metadata["height"] != HEIGHT
        or metadata["avg_frame_rate"] != f"{FPS}/1"
        or abs(metadata["duration"] - OUTPUT_SECONDS) > 0.05
    ):
        output.unlink(missing_ok=True)
        raise VideoAssemblyError(
            "Export verification failed: expected a 50-second, 1080x1920, "
            "30 fps H.264 MP4."
        )
    audio_streams = _run(
        [
            shutil.which("ffprobe"), "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(output),
        ],
        "Audio verification",
    )
    if audio_streams:
        output.unlink(missing_ok=True)
        raise VideoAssemblyError("The final MP4 unexpectedly contains an audio stream.")
    format_name = _run(
        [
            shutil.which("ffprobe"), "-v", "error", "-show_entries",
            "format=format_name", "-of", "default=noprint_wrappers=1:nokey=1",
            str(output),
        ],
        "Container verification",
    )
    if "mp4" not in format_name.split(","):
        output.unlink(missing_ok=True)
        raise VideoAssemblyError("The final video container is not MP4.")
    return output
