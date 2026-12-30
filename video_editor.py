"""FFmpeg-based assembly and verification of the final 50-second video."""

from pathlib import Path
import json
import shutil
import subprocess
import textwrap

SCENE_SECONDS = 8
TRANSITION_SECONDS = 1
SCENE_COUNT = 7
OUTPUT_SECONDS = 50
WIDTH = 1080
HEIGHT = 1920
FPS = 30


class VideoAssemblyError(RuntimeError):
    """Raised when FFmpeg cannot create a compliant final video."""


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
