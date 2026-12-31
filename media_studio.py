"""Upload-based narration-led editing and verified MP4 export."""

import hashlib
import json
import math
import re
import shutil
import subprocess
import textwrap
import time
from pathlib import Path
from uuid import uuid4

from ai_assist import AIAssistError, DEFAULT_GEMINI_MODEL, normalize_transcript
from ai_assist import recommend_scenes, render_srt, subtitles_from_transcript
from ai_assist import timeline_sections_from_transcript, transcribe_narration

WIDTH = 1080
HEIGHT = 1920
FPS = 30
ALLOWED_EXTENSIONS = {
    "video": {".mp4", ".mov", ".webm"},
    "audio": {".mp3", ".wav"},
    "image": {".png", ".jpg", ".jpeg", ".webp"},
}
TRANSITION_SECONDS = 0.35


class MediaStudioError(RuntimeError):
    """Raised when media cannot be inspected, edited, or exported."""


def _tool(name):
    path = shutil.which(name)
    if not path:
        raise MediaStudioError(f"{name} is required for media processing.")
    return path


def _run(command, operation, timeout=1800):
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MediaStudioError(f"{operation} could not run: {error}") from error
    if result.returncode:
        details = (result.stderr or result.stdout or "").strip().splitlines()
        excerpt = (
            " | ".join(line.strip() for line in details[-5:])[-1200:]
            if details
            else "No media-tool details were returned."
        )
        raise MediaStudioError(f"{operation} failed: {excerpt}")
    return result.stdout


def _run_with_progress(command, operation, duration, callback, timeout=3600):
    output_lines = []
    started = time.monotonic()
    process = None
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        with process.stdout:
            for line in process.stdout:
                output_lines.append(line.rstrip())
                if len(output_lines) > 30:
                    output_lines.pop(0)
                if line.startswith("out_time_ms="):
                    try:
                        elapsed = int(line.partition("=")[2]) / 1_000_000
                        callback(
                            0.08 + 0.82 * min(1.0, elapsed / max(duration, 0.1)),
                            f"Encoding video and audio · {min(elapsed, duration):.1f}/{duration:.1f}s",
                        )
                    except ValueError:
                        continue
                if time.monotonic() - started > timeout:
                    process.kill()
                    process.wait()
                    raise MediaStudioError(
                        f"{operation} exceeded the {timeout}-second limit."
                    )
        return_code = process.wait()
    except (OSError, subprocess.SubprocessError) as error:
        raise MediaStudioError(f"{operation} could not run: {error}") from error
    finally:
        if process and process.poll() is None:
            process.kill()
            process.wait()
    if return_code:
        excerpt = " | ".join(output_lines[-5:])[-1200:]
        raise MediaStudioError(
            f"{operation} failed: {excerpt or 'No media-tool details were returned.'}"
        )


def probe_media(path, kind):
    """Read trusted stream metadata from a media file using FFprobe."""
    target = Path(path)
    if target.suffix.lower() not in ALLOWED_EXTENSIONS[kind]:
        raise MediaStudioError(
            f"Unsupported {kind} format. Accepted: "
            + ", ".join(sorted(ALLOWED_EXTENSIONS[kind]))
        )
    if not target.is_file() or target.stat().st_size == 0:
        raise MediaStudioError("The uploaded media file is empty or missing.")
    if kind == "image":
        from PIL import Image

        try:
            with Image.open(target) as image:
                width, height = image.size
                image.verify()
        except (OSError, ValueError) as error:
            raise MediaStudioError("The uploaded cover is not a readable image.") from error
        return {
            "duration": 0.0,
            "size": target.stat().st_size,
            "codec": target.suffix.lstrip("."),
            "width": width,
            "height": height,
        }
    report = _run(
        [
            _tool("ffprobe"), "-v", "error", "-show_streams", "-show_format",
            "-of", "json", str(target),
        ],
        "Media inspection",
    )
    try:
        metadata = json.loads(report)
        streams = metadata["streams"]
        stream_type = "video" if kind == "video" else "audio" if kind == "audio" else None
        stream = next(
            (item for item in streams if stream_type is None or item.get("codec_type") == stream_type),
            None,
        )
        duration = float(metadata["format"]["duration"])
        if not stream or not math.isfinite(duration) or duration <= 0:
            raise ValueError("required stream or duration missing")
        result = {
            "duration": duration,
            "size": target.stat().st_size,
            "codec": stream.get("codec_name", "unknown"),
        }
        if kind == "video":
            result.update(
                width=int(stream["width"]),
                height=int(stream["height"]),
                frame_rate=stream.get("avg_frame_rate", "unknown"),
            )
        return result
    except (KeyError, StopIteration, TypeError, ValueError) as error:
        raise MediaStudioError(
            f"FFprobe could not verify this {kind} file or its metadata."
        ) from error


def store_upload(upload, kind, directory):
    """Persist one Streamlit upload without trusting its submitted filename."""
    name = Path(upload.name).name
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS[kind]:
        raise MediaStudioError(
            f"Unsupported file type {suffix or '(no extension)'} for {kind}."
        )
    content = upload.getbuffer()
    if not content:
        raise MediaStudioError("The uploaded file is empty.")
    digest = hashlib.sha256(content).hexdigest()
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{digest}{suffix}"
    if not target.exists():
        temporary = target.with_suffix(target.suffix + ".part")
        try:
            with temporary.open("wb") as file:
                file.write(content)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    metadata = probe_media(target, kind)
    return {
        "id": digest[:16],
        "name": name,
        "path": str(target),
        "kind": kind,
        "metadata": metadata,
    }


def create_thumbnail(video_path, output_path):
    """Create a small preview image from a verified video."""
    _run(
        [
            _tool("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
            "-ss", "0", "-i", str(video_path), "-frames:v", "1",
            "-vf", "scale=360:-2", str(output_path),
        ],
        "Thumbnail generation",
        timeout=120,
    )
    return Path(output_path)


def analyze_audio(audio_path):
    """Return duration, silence intervals, and a compact waveform for display."""
    metadata = probe_media(audio_path, "audio")
    ffmpeg = _tool("ffmpeg")
    command = [
        ffmpeg, "-hide_banner", "-i", str(audio_path), "-vn", "-ac", "1",
        "-ar", "200", "-f", "f32le", "pipe:1",
    ]
    try:
        result = subprocess.run(
            command, check=False, capture_output=True, timeout=600,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MediaStudioError(f"Audio waveform analysis could not run: {error}") from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise MediaStudioError(
            "Audio waveform analysis failed: "
            + (detail[-1][:500] if detail else "FFmpeg returned no details.")
        )
    import struct

    sample_count = len(result.stdout) // 4
    if not sample_count:
        raise MediaStudioError("The audio file produced no waveform samples.")
    samples = struct.unpack(f"<{sample_count}f", result.stdout[:sample_count * 4])
    bucket_count = min(600, sample_count)
    waveform = []
    for bucket in range(bucket_count):
        start = bucket * sample_count // bucket_count
        end = max(start + 1, (bucket + 1) * sample_count // bucket_count)
        waveform.append(max(abs(value) for value in samples[start:end]))

    silence_result = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-i", str(audio_path), "-af",
            "silencedetect=noise=-42dB:d=0.35", "-f", "null", "-",
        ],
        check=False,
        capture_output=True,
        timeout=600,
    )
    if silence_result.returncode:
        detail = silence_result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise MediaStudioError(
            "Silence detection failed: "
            + (detail[-1][:500] if detail else "FFmpeg returned no details.")
        )
    log = silence_result.stderr.decode("utf-8", errors="replace")
    starts = re.findall(r"silence_start:\s*([0-9.]+)", log)
    ends = re.findall(r"silence_end:\s*([0-9.]+)", log)
    silences = []
    for index, start in enumerate(starts):
        end = float(ends[index]) if index < len(ends) else metadata["duration"]
        silences.append({"start": float(start), "end": min(end, metadata["duration"])})
    return {**metadata, "waveform": waveform, "silences": silences}


def make_timeline_sections(script, audio_duration):
    """Split editor-provided copy into editable, word-weighted audio sections."""
    if not math.isfinite(float(audio_duration)) or audio_duration <= 0:
        raise MediaStudioError("A valid narration duration is required.")
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", str(script or "").strip())
        if sentence.strip()
    ]
    if not sentences:
        sentences = ["Narration"]
    weights = [max(1, len(sentence.split())) for sentence in sentences]
    total_words = sum(weights)
    rows = []
    elapsed = 0.0
    for index, (sentence, weight) in enumerate(zip(sentences, weights)):
        end = (
            float(audio_duration)
            if index == len(sentences) - 1
            else float(audio_duration) * sum(weights[: index + 1]) / total_words
        )
        rows.append(
            {
                "Section": index + 1,
                "Narration": sentence,
                "Start (s)": round(elapsed, 2),
                "End (s)": round(end, 2),
                "Trim in (s)": 0.0,
                "Scene": "",
                "Graphic": "",
            }
        )
        elapsed = end
    return rows


def validate_timeline(rows, audio_duration, scenes):
    """Validate explicit scene assignments and contiguous narration coverage."""
    if not rows:
        raise MediaStudioError("Add at least one narration section to the timeline.")
    scene_by_id = {scene["id"]: scene for scene in scenes}
    schedule = []
    prior_end = 0.0
    for index, row in enumerate(rows):
        try:
            start = float(row["Start (s)"])
            end = float(row["End (s)"])
        except (KeyError, TypeError, ValueError) as error:
            raise MediaStudioError("Timeline start/end values must be numeric.") from error
        if not math.isfinite(start) or not math.isfinite(end) or end - start < 0.25:
            raise MediaStudioError(f"Timeline section {index + 1} has an invalid duration.")
        if abs(start - prior_end) > 0.06:
            raise MediaStudioError(
                "Timeline sections must be contiguous, starting at 0 seconds, "
                "with no gaps or overlaps."
            )
        if not scene_by_id.get(row.get("Scene")):
            raise MediaStudioError(
                f"Choose a video scene for narration section {index + 1}; "
                "the editor does not guess scene-to-script matches."
            )
        scene = scene_by_id[row["Scene"]]
        try:
            trim_start = float(row.get("Trim in (s)", 0) or 0)
        except (TypeError, ValueError) as error:
            raise MediaStudioError(
                f"Timeline section {index + 1} has an invalid source trim."
            ) from error
        if not math.isfinite(trim_start) or trim_start < 0:
            raise MediaStudioError(
                f"Timeline section {index + 1} has an invalid source trim."
            )
        source_duration = scene.get("metadata", {}).get("duration")
        if source_duration is not None and trim_start >= float(source_duration):
            raise MediaStudioError(
                f"Timeline section {index + 1} trims beyond the selected scene."
            )
        schedule.append(
            {
                "scene": scene,
                "start": start,
                "duration": end - start,
                "trim_start": trim_start,
                "text": str(row.get("Narration", "")),
                "graphic": str(row.get("Graphic", "") or "").strip(),
            }
        )
        prior_end = end
    if abs(prior_end - float(audio_duration)) > 0.08:
        raise MediaStudioError(
            f"The timeline must end with narration at {audio_duration:.2f} seconds "
            f"(currently {prior_end:.2f})."
        )
    return schedule


def _verified_output(path, expected_duration, width=WIDTH, height=HEIGHT):
    metadata = probe_media(path, "video")
    if (
        metadata["codec"] != "h264"
        or metadata["width"] != width
        or metadata["height"] != height
        or metadata["frame_rate"] != f"{FPS}/1"
        or abs(metadata["duration"] - expected_duration) > 0.12
    ):
        Path(path).unlink(missing_ok=True)
        raise MediaStudioError(
            f"Export verification failed: expected an H.264 {width}x{height}, "
            f"{FPS} fps MP4 matching the narration duration."
        )
    report = _run(
        [
            _tool("ffprobe"), "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=codec_name,sample_rate", "-of", "json",
            str(path),
        ],
        "Audio verification",
    )
    try:
        audio_stream = json.loads(report)["streams"][0]
        if audio_stream["codec_name"] != "aac" or int(audio_stream["sample_rate"]) != 48000:
            raise ValueError("audio format mismatch")
    except (IndexError, KeyError, TypeError, ValueError) as error:
        Path(path).unlink(missing_ok=True)
        raise MediaStudioError(
            "Export verification failed: expected 48 kHz AAC narration audio."
        ) from error
    format_report = _run(
        [
            _tool("ffprobe"), "-v", "error", "-show_entries",
            "format=format_name", "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        "Container verification",
    )
    if "mp4" not in format_report.strip().split(","):
        Path(path).unlink(missing_ok=True)
        raise MediaStudioError("Export verification failed: output is not an MP4 container.")
    return Path(path)


def assemble_production(
    schedule,
    narration_path,
    output_path,
    *,
    cover_path=None,
    cover_start_seconds=0,
    cover_end_seconds=0,
    music_path=None,
    effects_path=None,
    subtitle_cues=None,
    transition_name="fade",
    progress=None,
    preview=False,
):
    """Render a mapped timeline with narration-led audio and verified MP4 output."""
    narration = probe_media(narration_path, "audio")
    duration = narration["duration"]
    if not schedule:
        raise MediaStudioError("Map at least one scene before exporting.")
    target = Path(output_path)
    if target.suffix.lower() != ".mp4":
        raise MediaStudioError("The final export path must use the .mp4 extension.")
    if target.exists():
        raise MediaStudioError("Choose a new output path; existing files are not overwritten.")
    start_cover = float(cover_start_seconds or 0)
    end_cover = float(cover_end_seconds or 0)
    if min(start_cover, end_cover) < 0 or start_cover + end_cover >= duration:
        raise MediaStudioError("Cover duration must be non-negative and shorter than narration.")
    if (start_cover or end_cover) and not cover_path:
        raise MediaStudioError("Upload an episode cover before adding it to the timeline.")
    if cover_path:
        probe_media(cover_path, "image")
    if transition_name not in {"fade", "smoothleft", "smoothup", "wipeleft"}:
        raise MediaStudioError("Choose a supported broadcast transition.")

    visuals = []
    if start_cover:
        visuals.append({"path": str(cover_path), "duration": start_cover, "image": True})
    for item in schedule:
        scene = item["scene"]
        probe_media(scene["path"], "video")
        visuals.append(
            {
                "path": scene["path"],
                "duration": float(item["duration"]),
                "trim_start": float(item.get("trim_start", 0)),
                "graphic": str(item.get("graphic", "") or "").strip(),
                "image": False,
            }
        )
    scheduled_total = sum(
        item["duration"] for item in visuals if not item["image"]
    )
    if start_cover or end_cover:
        available_scene_duration = duration - start_cover - end_cover
        if abs(scheduled_total - duration) <= 0.08:
            scale = available_scene_duration / scheduled_total
            for item in visuals:
                if not item["image"]:
                    item["duration"] *= scale
        elif abs(scheduled_total - available_scene_duration) > 0.08:
            raise MediaStudioError(
                "The mapped scene duration must cover either the full narration "
                "or the narration minus the selected cover durations."
            )
    elif abs(scheduled_total - duration) > 0.08:
        raise MediaStudioError("Visual timeline duration does not match the narration.")
    if end_cover:
        visuals.append({"path": str(cover_path), "duration": end_cover, "image": True})

    if abs(sum(item["duration"] for item in visuals) - duration) > 0.08:
        raise MediaStudioError("Visual timeline duration does not match the narration.")
    transition = min(TRANSITION_SECONDS, min(item["duration"] for item in visuals) / 3)
    ffmpeg = _tool("ffmpeg")
    width, height = (540, 960) if preview else (WIDTH, HEIGHT)
    inputs = []
    for index, item in enumerate(visuals):
        if item["image"]:
            render_duration = item["duration"] + (
                transition if index < len(visuals) - 1 else 0
            )
            inputs.extend(
                [
                    "-loop", "1", "-framerate", str(FPS), "-t",
                    f"{render_duration:.6f}", "-i", item["path"],
                ]
            )
        else:
            inputs.extend(["-i", item["path"]])

    narration_index = len(visuals)
    inputs.extend(["-i", str(narration_path)])
    music_index = None
    effects_index = None
    if music_path:
        probe_media(music_path, "audio")
        music_index = narration_index + 1
        inputs.extend(["-stream_loop", "-1", "-i", str(music_path)])
    if effects_path:
        probe_media(effects_path, "audio")
        effects_index = narration_index + 1 + bool(music_path)
        inputs.extend(["-i", str(effects_path)])

    filters = []
    visual_labels = []
    for index, item in enumerate(visuals):
        base_duration = item["duration"]
        render_duration = base_duration + (transition if index < len(visuals) - 1 else 0)
        if item["image"]:
            filters.append(
                f"[{index}:v]scale={width}:{height}:"
                "force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                f"fps={FPS},format=yuv420p,settb=AVTB,trim=duration={render_duration:.6f},"
                f"setpts=PTS-STARTPTS[v{index}]"
            )
        else:
            filters.append(
                f"[{index}:v]trim=start={item.get('trim_start', 0):.6f}:"
                f"duration={render_duration:.6f},setpts=PTS-STARTPTS,fps={FPS},"
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                "eq=contrast=1.02:saturation=1.02:brightness=0.005,"
                f"tpad=stop_mode=clone:stop_duration={render_duration:.6f},"
                f"trim=duration={render_duration:.6f},format=yuv420p,settb=AVTB[v{index}]"
            )
        graphic = str(item.get("graphic", "")).strip()
        if graphic:
            graphics_dir = target.parent / ".graphics"
            graphics_dir.mkdir(parents=True, exist_ok=True)
            graphic_file = graphics_dir / f"{uuid4().hex}.txt"
            graphic_file.write_text(textwrap.fill(graphic, width=34), encoding="utf-8")
            font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
            if not font_path.is_file():
                raise MediaStudioError("The DejaVu Sans broadcast font is not installed.")
            escaped_graphic = str(graphic_file).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            escaped_font = str(font_path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            label = f"[graphic{index}]"
            filters.append(
                f"[v{index}]drawtext=fontfile='{escaped_font}':"
                f"textfile='{escaped_graphic}':expansion=none:fontcolor=white:"
                f"fontsize={max(22, round(height * 0.026))}:"
                "box=1:boxcolor=0x071321@0.78:boxborderw=18:"
                f"x=48:y=h-th-180:enable='between(t,0,{item['duration']:.6f})'"
                f"{label}"
            )
            visual_labels.append(label)
        else:
            visual_labels.append(f"[v{index}]")

    current = visual_labels[0]
    elapsed = visuals[0]["duration"]
    for index in range(1, len(visuals)):
        next_label = f"[xfade{index}]"
        filters.append(
            f"{current}{visual_labels[index]}xfade=transition={transition_name}:duration={transition:.6f}:"
            f"offset={elapsed:.6f}{next_label}"
        )
        current = next_label
        elapsed += visuals[index]["duration"]
    filters.append(f"{current}trim=duration={duration:.6f},setpts=PTS-STARTPTS[vbase]")
    current_video = "[vbase]"
    if subtitle_cues:
        font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        if not font_path.is_file():
            raise MediaStudioError("The DejaVu Sans broadcast font is required for subtitles.")
        escaped_font = str(font_path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        for index, cue in enumerate(subtitle_cues):
            try:
                cue_start = float(cue["start"])
                cue_end = float(cue["end"])
                cue_text = str(cue["text"]).strip()
            except (KeyError, TypeError, ValueError) as error:
                raise MediaStudioError(f"Subtitle cue {index + 1} is invalid.") from error
            if (
                not cue_text
                or not math.isfinite(cue_start)
                or not math.isfinite(cue_end)
                or cue_start < 0
                or cue_end <= cue_start
                or cue_end > duration + 0.05
            ):
                raise MediaStudioError(f"Subtitle cue {index + 1} has invalid timing.")
            subtitle_dir = target.parent / ".subtitles"
            subtitle_dir.mkdir(parents=True, exist_ok=True)
            subtitle_file = subtitle_dir / f"{uuid4().hex}.txt"
            subtitle_file.write_text(textwrap.fill(cue_text, width=32), encoding="utf-8")
            escaped_subtitle = str(subtitle_file).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            label = f"[subtitle{index}]"
            filters.append(
                f"{current_video}drawtext=fontfile='{escaped_font}':"
                f"textfile='{escaped_subtitle}':expansion=none:fontcolor=white:"
                f"fontsize={max(22, round(height * 0.027))}:"
                "box=1:boxcolor=0x071321@0.82:boxborderw=18:"
                "x=(w-text_w)/2:y=h-th-290:"
                f"enable='between(t,{cue_start:.3f},{cue_end:.3f})'{label}"
            )
            current_video = label
    filters.append(f"{current_video}null[vout]")

    voice_fade = min(0.35, duration / 4)
    filters.append(
        f"[{narration_index}:a]aresample=48000,"
        f"loudnorm=I=-16:LRA=11:TP=-1.5,afade=t=in:st=0:d={voice_fade:.3f},"
        f"afade=t=out:st={max(0, duration - voice_fade):.6f}:d={voice_fade:.3f}[voice]"
    )
    if music_index is not None:
        filters.append(f"[{music_index}:a]aresample=48000,volume=0.18[music]")
        filters.append("[voice]asplit=2[voice_mix][voice_sidechain]")
        filters.append(
            "[music][voice_sidechain]sidechaincompress=threshold=0.025:ratio=8:"
            "attack=20:release=450[ducked]"
        )
        mix_inputs = "[voice_mix][ducked]"
    else:
        mix_inputs = "[voice]"
    if effects_index is not None:
        filters.append(
            f"[{effects_index}:a]aresample=48000,volume=0.22,atrim=duration={duration:.6f}[effects]"
        )
        mix_inputs += "[effects]"
    mix_count = 2 + bool(effects_index is not None) if music_index is not None else (
        1 + bool(effects_index is not None)
    )
    weights = "1 1 0.25" if music_index is not None and effects_index is not None else (
        "1 1" if music_index is not None else "1 0.25" if effects_index is not None else "1"
    )
    filters.append(
        f"{mix_inputs}amix=inputs={mix_count}:duration=first:weights='{weights}':"
        "normalize=0,alimiter=limit=0.95[aout]"
    )

    target.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *inputs,
        "-filter_complex", ";".join(filters), "-map", "[vout]", "-map", "[aout]",
        "-t", f"{duration:.6f}", "-r", str(FPS), "-c:v", "libx264",
        "-preset", "ultrafast" if preview else "medium",
        "-crf", "24" if preview else "18",
        "-maxrate", "4M" if preview else "12M",
        "-bufsize", "8M" if preview else "24M",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart", str(target),
    ]
    if progress:
        progress(0.05, "Preparing video and audio tracks...")
    try:
        if progress:
            command[-1:-1] = [
                "-progress", "pipe:1", "-stats_period", "0.5", "-nostats",
            ]
            _run_with_progress(command, "Final video export", duration, progress)
        else:
            _run(command, "Final video export", timeout=3600)
        if progress:
            progress(0.92, "Verifying MP4 codec, dimensions, duration, and audio...")
        if not target.is_file() or target.stat().st_size == 0:
            raise MediaStudioError("FFmpeg finished without creating an MP4 file.")
        verified = _verified_output(target, duration, width, height)
        if progress:
            progress(1.0, "Export verified.")
        return verified
    except MediaStudioError:
        target.unlink(missing_ok=True)
        raise


def export_cover_image(source_path, output_path):
    """Create a high-quality standalone JPEG cover, preserving its aspect ratio."""
    from PIL import Image, ImageOps

    target = Path(output_path)
    if target.exists():
        raise MediaStudioError("Choose a new cover export path.")
    try:
        with Image.open(source_path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((2160, 3840), Image.Resampling.LANCZOS)
            image.save(target, format="JPEG", quality=95, optimize=True)
    except (OSError, ValueError) as error:
        raise MediaStudioError(f"Episode cover export failed: {error}") from error
    return target


def render_media_studio(default_script=""):
    """Render the upload, mapping, preview, and export workflow in Streamlit."""
    import pandas as pd
    import streamlit as st

    st.header("🎬 UPLOAD-BASED PRODUCTION EDITOR")
    st.caption(
        "Build a narration-led edit. Gemini can inspect sampled scene frames and "
        "recommend script matches, but every recommendation remains unapproved "
        "until you verify it; no scene is silently assigned or invented."
    )
    if "media_workspace" not in st.session_state:
        from tempfile import mkdtemp

        st.session_state["media_workspace"] = mkdtemp(prefix="stormx-media-")
    if "media_scenes" not in st.session_state:
        st.session_state["media_scenes"] = []

    workspace = Path(st.session_state["media_workspace"])
    scenes = st.session_state["media_scenes"]
    upload_column, audio_column, cover_column = st.columns(3)
    with upload_column:
        scene_uploads = st.file_uploader(
            "1 · Upload video scenes", type=["mp4", "mov", "webm"],
            accept_multiple_files=True, key="media_scene_uploads",
            help="MP4, MOV, or WebM. Multiple clips are supported.",
        )
    if scene_uploads:
        known = {scene["id"] for scene in scenes}
        for uploaded in scene_uploads:
            try:
                record = store_upload(uploaded, "video", workspace / "scenes")
                if record["id"] not in known:
                    thumb = workspace / "thumbnails" / f"{record['id']}.jpg"
                    thumb.parent.mkdir(parents=True, exist_ok=True)
                    create_thumbnail(record["path"], thumb)
                    record["thumbnail"] = str(thumb)
                    scenes.append(record)
                    known.add(record["id"])
            except (MediaStudioError, OSError) as error:
                st.error(f"{uploaded.name}: {error}")
        st.session_state["media_scenes"] = scenes

    with audio_column:
        voice_upload = st.file_uploader(
            "2 · ElevenLabs narration", type=["mp3", "wav"],
            key="media_voice_upload",
        )
    if voice_upload:
        try:
            record = store_upload(voice_upload, "audio", workspace / "audio")
            if st.session_state.get("media_voice", {}).get("id") != record["id"]:
                st.session_state["media_voice"] = record
                st.session_state.pop("media_audio_analysis", None)
                st.session_state.pop("media_schedule", None)
                st.session_state.pop("media_timeline_rows", None)
                st.session_state.pop("media_preview_enabled", None)
                st.session_state["media_timeline_version"] = (
                    st.session_state.get("media_timeline_version", 0) + 1
                )
        except (MediaStudioError, OSError) as error:
            st.error(f"Narration upload failed: {error}")

    with cover_column:
        cover_upload = st.file_uploader(
            "3 · Episode cover", type=["png", "jpg", "jpeg", "webp"],
            key="media_cover_upload",
        )
    if cover_upload:
        try:
            st.session_state["media_cover"] = store_upload(
                cover_upload, "image", workspace / "covers"
            )
        except (MediaStudioError, OSError) as error:
            st.error(f"Cover upload failed: {error}")

    st.subheader("Media library")
    if not scenes:
        st.info("Upload one or more Google Flow scenes to begin.")
    for index, scene in enumerate(list(scenes)):
        with st.container(border=True):
            preview_col, info_col, control_col = st.columns([1, 3, 2])
            with preview_col:
                if Path(scene.get("thumbnail", "")).is_file():
                    st.image(scene["thumbnail"], use_container_width=True)
            with info_col:
                metadata = scene["metadata"]
                st.markdown(f"**{scene['name']}**")
                st.caption(
                    f"{metadata['duration']:.2f}s · {metadata['width']}×"
                    f"{metadata['height']} · {metadata['frame_rate']} fps · "
                    f"{metadata['codec']}"
                )
            with control_col:
                move_col, delete_col = st.columns(2)
                if move_col.button("↑", key=f"scene-up-{scene['id']}", disabled=index == 0):
                    scenes[index - 1], scenes[index] = scenes[index], scenes[index - 1]
                    st.rerun()
                if move_col.button("↓", key=f"scene-down-{scene['id']}", disabled=index == len(scenes) - 1):
                    scenes[index + 1], scenes[index] = scenes[index], scenes[index + 1]
                    st.rerun()
                if delete_col.button("Delete", key=f"scene-delete-{scene['id']}"):
                    scenes.pop(index)
                    st.session_state["media_scenes"] = scenes
                    st.rerun()
                replacement = st.file_uploader(
                    "Replace scene", type=["mp4", "mov", "webm"],
                    key=f"replace-scene-{scene['id']}",
                )
                if replacement:
                    try:
                        updated = store_upload(
                            replacement, "video", workspace / "scenes"
                        )
                        thumb = workspace / "thumbnails" / f"{updated['id']}.jpg"
                        thumb.parent.mkdir(parents=True, exist_ok=True)
                        create_thumbnail(updated["path"], thumb)
                        updated["thumbnail"] = str(thumb)
                        scenes[index] = updated
                        st.session_state["media_scenes"] = scenes
                        st.rerun()
                    except (MediaStudioError, OSError) as error:
                        st.error(f"Scene replacement failed: {error}")

    voice = st.session_state.get("media_voice")
    cover = st.session_state.get("media_cover")
    try:
        google_api_key = st.secrets.get("GOOGLE_API_KEY", "")
        gemini_model = st.secrets.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    except (FileNotFoundError, KeyError):
        google_api_key = ""
        gemini_model = DEFAULT_GEMINI_MODEL

    music_upload = st.file_uploader(
        "Optional · Background music", type=["mp3", "wav"],
        key="media_music_upload",
    )
    if music_upload:
        try:
            st.session_state["media_music"] = store_upload(
                music_upload, "audio", workspace / "audio"
            )
        except (MediaStudioError, OSError) as error:
            st.error(f"Music upload failed: {error}")
    effects_upload = st.file_uploader(
        "Optional · Sound effects", type=["mp3", "wav"],
        key="media_effects_upload",
    )
    if effects_upload:
        try:
            st.session_state["media_effects"] = store_upload(
                effects_upload, "audio", workspace / "audio"
            )
        except (MediaStudioError, OSError) as error:
            st.error(f"Sound-effects upload failed: {error}")

    if cover:
        st.image(cover["path"], caption=cover["name"], width=280)
        cover_choice = st.radio(
            "Cover placement",
            ("No cover in final timeline", "Beginning", "End", "Beginning and end"),
            horizontal=True,
            key="media_cover_placement",
        )
        cover_seconds = st.slider(
            "Cover duration at each selected position (seconds)",
            min_value=1.0,
            max_value=8.0,
            value=2.0,
            step=0.5,
            key="media_cover_duration",
        )
        cover_start = cover_seconds if cover_choice in ("Beginning", "Beginning and end") else 0
        cover_end = cover_seconds if cover_choice in ("End", "Beginning and end") else 0
        if st.button("EXPORT EPISODE COVER"):
            try:
                cover_output = workspace / f"episode-cover-{uuid4().hex[:8]}.jpg"
                export_cover_image(cover["path"], cover_output)
                st.session_state["media_cover_export"] = str(cover_output)
            except (MediaStudioError, OSError) as error:
                st.error(str(error))
        cover_export = st.session_state.get("media_cover_export")
        if cover_export and Path(cover_export).is_file():
            st.download_button(
                "DOWNLOAD HIGH-QUALITY COVER",
                data=Path(cover_export).read_bytes(),
                file_name="stormx-episode-cover.jpg",
                mime="image/jpeg",
            )
    else:
        cover_start = cover_end = 0

    if voice:
        st.subheader("Narration analysis")
        st.audio(voice["path"])
        analysis = None
        try:
            analysis = st.session_state.get("media_audio_analysis")
            if not analysis or analysis.get("id") != voice["id"]:
                analysis = analyze_audio(voice["path"])
                analysis["id"] = voice["id"]
                st.session_state["media_audio_analysis"] = analysis
            st.caption(
                f"{analysis['duration']:.2f}s · {analysis['codec']} · "
                f"{len(analysis['silences'])} silence interval(s) detected "
                f"(threshold −42 dB for at least 0.35s)"
            )
            st.area_chart(pd.DataFrame({"Amplitude": analysis["waveform"]}))
            if analysis["silences"]:
                st.caption(
                    "Silence: " + ", ".join(
                        f"{gap['start']:.1f}–{gap['end']:.1f}s"
                        for gap in analysis["silences"][:12]
                    )
                )
        except MediaStudioError as error:
            st.error(f"Narration analysis failed: {error}")
            analysis = {
                "id": voice["id"],
                "duration": voice["metadata"]["duration"],
                "waveform": [],
                "silences": [],
            }

        transcript_record = st.session_state.get("media_transcript")
        if transcript_record and transcript_record.get("id") != voice["id"]:
            transcript_record = None
        st.subheader("AI speech-to-text")
        st.caption(
            "Gemini transcribes the uploaded audio into editable word timings and "
            "sentence boundaries. Review the transcript: model timestamps and "
            "recognition are suggestions, not a substitute for listening."
        )
        if not google_api_key:
            st.info(
                "Add GOOGLE_API_KEY to Streamlit secrets to enable paid Gemini "
                "transcription and visual scene recommendations."
            )
        if st.button(
            "TRANSCRIBE NARRATION WITH GEMINI",
            disabled=not bool(google_api_key),
            help="Sends the narration audio to the configured Google Gemini API.",
        ):
            try:
                transcription_progress = st.progress(
                    0.1, text="Preparing narration for transcription..."
                )
                with st.spinner(f"Transcribing with Gemini model {gemini_model}..."):
                    transcript_result = transcribe_narration(
                        voice["path"],
                        analysis["duration"],
                        google_api_key,
                        model=gemini_model,
                    )
                transcript_result["id"] = voice["id"]
                st.session_state["media_transcript"] = transcript_result
                st.session_state.pop("media_timeline_rows", None)
                st.session_state.pop("media_schedule", None)
                st.session_state["media_timeline_version"] = (
                    st.session_state.get("media_timeline_version", 0) + 1
                )
                transcription_progress.progress(
                    1.0, text="Transcript received; review and correct word timings."
                )
                transcript_record = transcript_result
            except (AIAssistError, MediaStudioError, OSError, ValueError) as error:
                st.error(f"Transcription failed: {error}")

        if transcript_record and transcript_record.get("words"):
            st.markdown(
                f"**{len(transcript_record['words'])} words · "
                f"{len(transcript_record['sentences'])} sentences · "
                "word timings in seconds**"
            )
            st.caption(
                "Correct spelling/timing directly. Change Sentence ID to regroup "
                "words into sentence subtitle cues; IDs must remain sequential."
            )
            transcript_frame = pd.DataFrame(transcript_record["words"])
            edited_transcript = st.data_editor(
                transcript_frame,
                key=(
                    f"media_transcript_words-{voice['id']}-"
                    f"{st.session_state.get('media_transcript_version', 0)}"
                ),
                hide_index=True,
                use_container_width=True,
                column_config={
                    "text": st.column_config.TextColumn("Word"),
                    "start": st.column_config.NumberColumn(
                        "Start (s)", min_value=0.0, step=0.01, format="%.3f"
                    ),
                    "end": st.column_config.NumberColumn(
                        "End (s)", min_value=0.0, step=0.01, format="%.3f"
                    ),
                    "sentence_id": st.column_config.NumberColumn(
                        "Sentence ID", min_value=1, step=1
                    ),
                },
            )
            try:
                corrected = normalize_transcript(
                    {"words": edited_transcript.to_dict("records")},
                    analysis["duration"],
                )
                corrected["id"] = voice["id"]
                st.session_state["media_transcript"] = corrected
                if st.button("SYNC REVIEWED TRANSCRIPT TO VIDEO TIMELINE"):
                    st.session_state["media_timeline_rows"] = (
                        timeline_sections_from_transcript(
                            corrected, analysis["duration"]
                        )
                    )
                    st.session_state["media_timeline_voice_id"] = voice["id"]
                    st.session_state["media_timeline_version"] = (
                        st.session_state.get("media_timeline_version", 0) + 1
                    )
                    st.session_state.pop("media_schedule", None)
                    st.session_state.pop("media_scene_suggestions", None)
                    st.rerun()
                reviewed_cues = subtitles_from_transcript(corrected["words"])
                st.download_button(
                    "DOWNLOAD REVIEWED SUBTITLES (.SRT)",
                    data=render_srt(reviewed_cues),
                    file_name="stormx-subtitles.srt",
                    mime="application/x-subrip",
                )
            except AIAssistError as error:
                st.error(f"Transcript timing needs correction: {error}")
                reviewed_cues = []
        else:
            reviewed_cues = []

        st.subheader("4 · Map narration to scenes")
        transcript_script = (
            " ".join(sentence["text"] for sentence in transcript_record["sentences"])
            if transcript_record
            else ""
        )
        script_upload = st.file_uploader(
            "Optional · Upload complete narration script (.txt)",
            type=["txt"],
            key="media_script_upload",
        )
        if script_upload:
            try:
                uploaded_script = script_upload.getvalue().decode("utf-8").strip()
            except UnicodeDecodeError:
                st.error("The uploaded script must be UTF-8 encoded text.")
                uploaded_script = ""
            if uploaded_script and st.session_state.get("media_script_upload_hash") != hashlib.sha256(
                uploaded_script.encode("utf-8")
            ).hexdigest():
                st.session_state["media_script"] = uploaded_script
                st.session_state["media_script_upload_hash"] = hashlib.sha256(
                    uploaded_script.encode("utf-8")
                ).hexdigest()
        initial_script = st.session_state.get(
            "media_script", default_script or transcript_script
        )
        script = st.text_area(
            "Complete narration script (editable)",
            value=initial_script,
            height=130,
            key="media_script",
            help="Use the uploaded script or reviewed transcript. Editing text alone does not change model transcript timings.",
        )
        if st.button("REBUILD SECTIONS FROM SCRIPT"):
            st.session_state["media_timeline_rows"] = make_timeline_sections(
                script, analysis["duration"]
            )
            st.session_state.pop("media_schedule", None)
            st.session_state.pop("media_preview_enabled", None)
            st.session_state["media_timeline_version"] = (
                st.session_state.get("media_timeline_version", 0) + 1
            )
            st.session_state.pop("media_scene_suggestions", None)
            st.rerun()
        try:
            initial_rows = (
                timeline_sections_from_transcript(
                    transcript_record, analysis["duration"]
                )
                if transcript_record
                else make_timeline_sections(script, analysis["duration"])
            )
            if (
                st.session_state.get("media_timeline_voice_id") != voice["id"]
                or "media_timeline_rows" not in st.session_state
            ):
                st.session_state["media_timeline_rows"] = initial_rows
                st.session_state["media_timeline_voice_id"] = voice["id"]
            current_rows = st.session_state["media_timeline_rows"]
            current_match_signature = (
                tuple(scene["id"] for scene in scenes),
                tuple(
                    (
                        int(row.get("Section", index + 1)),
                        str(row.get("Narration", "")),
                    )
                    for index, row in enumerate(current_rows)
                ),
            )
            st.subheader("Visual scene assistant")
            st.caption(
                "Gemini inspects three sampled frames per clip and recommends "
                "sentence-to-scene matches. Descriptions and matches are "
                "model suggestions: inspect the frames and approve each row."
            )
            if st.button(
                "ANALYZE SCENES & SUGGEST MATCHES",
                disabled=not scenes or not google_api_key,
            ):
                try:
                    with st.spinner(
                        f"Sampling frames and analyzing with {gemini_model}..."
                    ):
                        analysis_result = recommend_scenes(
                            current_rows,
                            scenes,
                            google_api_key,
                            model=gemini_model,
                        )
                    st.session_state["media_scene_suggestions"] = {
                        **analysis_result,
                        "signature": current_match_signature,
                    }
                    for scene in scenes:
                        scene["description"] = analysis_result[
                            "scene_descriptions"
                        ][scene["id"]]
                    st.session_state["media_scenes"] = scenes
                    st.session_state["media_timeline_version"] = (
                        st.session_state.get("media_timeline_version", 0) + 1
                    )
                except (AIAssistError, MediaStudioError, OSError, ValueError) as error:
                    st.error(f"Scene analysis failed: {error}")
            scene_suggestions = st.session_state.get("media_scene_suggestions")
            if scene_suggestions and scene_suggestions.get("signature") == current_match_signature:
                with st.expander("AI visual descriptions · verify sampled-frame evidence"):
                    for scene in scenes:
                        scene["description"] = st.text_area(
                            f"{scene['name']} · AI description (editable)",
                            value=scene.get("description", ""),
                            key=f"scene-description-{scene['id']}",
                            help="Only three sampled frames were analyzed; correct any unsupported description.",
                        )
                    st.session_state["media_scenes"] = scenes
            scene_labels = {
                scene["id"]: f"{scene['name']} · {scene['id'][:6]}"
                for scene in scenes
            }
            labels_to_ids = {label: scene_id for scene_id, label in scene_labels.items()}
            editor_rows = [
                {
                    **row,
                    "Scene": scene_labels.get(row.get("Scene", ""), row.get("Scene", "")),
                    "Graphic": row.get("Graphic", ""),
                    "AI recommended scene": scene_labels.get(
                        scene_suggestions["recommendations"].get(
                            int(row.get("Section", 1)), {}
                        ).get("scene_id", ""),
                        "",
                    )
                    if scene_suggestions
                    and scene_suggestions.get("signature") == current_match_signature
                    else "",
                    "Suggestion confidence": (
                        scene_suggestions["recommendations"].get(
                            int(row.get("Section", 1)), {}
                        ).get("confidence", "")
                        if scene_suggestions
                        and scene_suggestions.get("signature") == current_match_signature
                        else ""
                    ),
                    "Suggestion rationale": (
                        scene_suggestions["recommendations"].get(
                            int(row.get("Section", 1)), {}
                        ).get("rationale", "")
                        if scene_suggestions
                        and scene_suggestions.get("signature") == current_match_signature
                        else ""
                    ),
                    "Approve suggestion": row.get("Approve suggestion", False),
                }
                for row in st.session_state["media_timeline_rows"]
            ]
            rows = st.data_editor(
                pd.DataFrame(editor_rows),
                key=(
                    f"media_timeline_editor-{voice['id']}-"
                    f"{st.session_state.get('media_timeline_version', 0)}"
                ),
                hide_index=True,
                use_container_width=True,
                column_config={
                    "Section": st.column_config.NumberColumn(disabled=True),
                    "Narration": st.column_config.TextColumn(),
                    "Start (s)": st.column_config.NumberColumn(min_value=0.0, step=0.1, format="%.2f"),
                    "End (s)": st.column_config.NumberColumn(min_value=0.0, step=0.1, format="%.2f"),
                    "Trim in (s)": st.column_config.NumberColumn(min_value=0.0, step=0.1, format="%.2f"),
                    "AI recommended scene": st.column_config.TextColumn(
                        disabled=True,
                        help="Model recommendation from sampled visual frames; review before use.",
                    ),
                    "Suggestion confidence": st.column_config.NumberColumn(
                        disabled=True, min_value=0.0, max_value=1.0, format="%.2f"
                    ),
                    "Suggestion rationale": st.column_config.TextColumn(disabled=True),
                    "Approve suggestion": st.column_config.CheckboxColumn(
                        help="Check only after verifying the scene's sampled frames."
                    ),
                    "Scene": st.column_config.SelectboxColumn(
                        options=list(labels_to_ids),
                        required=bool(labels_to_ids),
                    ),
                    "Graphic": st.column_config.TextColumn(
                        help="Optional lower-third or subtitle text for this section."
                    ),
                },
            )
            timeline_rows = []
            for row in rows.to_dict("records"):
                timeline_rows.append(
                    {
                        **row,
                        "Scene": labels_to_ids.get(row.get("Scene", ""), ""),
                        "AI recommended scene": labels_to_ids.get(
                            row.get("AI recommended scene", ""), ""
                        ),
                    }
                )
            st.session_state["media_timeline_rows"] = timeline_rows
            mapped_ids = [row.get("Scene") for row in timeline_rows if row.get("Scene")]
            if len(mapped_ids) != len(set(mapped_ids)):
                st.warning(
                    "A scene is assigned to multiple narration sections. Reuse is allowed, "
                    "but review the cut to avoid repetitive visuals."
                )
            signature = tuple(
                (
                    row.get("Scene"), row.get("Narration"),
                    row.get("Start (s)"), row.get("End (s)"), row.get("Graphic"),
                    row.get("Trim in (s)"),
                    row.get("Approve suggestion"),
                )
                for row in timeline_rows
            )
            if st.button(
                "APPLY APPROVED SCENE SUGGESTIONS",
                disabled=not bool(scene_suggestions)
                or scene_suggestions.get("signature") != current_match_signature
                or not any(
                    row.get("Approve suggestion") and row.get("AI recommended scene")
                    for row in timeline_rows
                ),
            ):
                for row in timeline_rows:
                    if row.get("Approve suggestion") and row.get("AI recommended scene"):
                        row["Scene"] = row["AI recommended scene"]
                        row["Approve suggestion"] = False
                st.session_state["media_timeline_rows"] = timeline_rows
                st.session_state["media_assisted_signature"] = None
                st.session_state.pop("media_schedule", None)
                st.session_state["media_timeline_version"] = (
                    st.session_state.get("media_timeline_version", 0) + 1
                )
                st.rerun()
            current_scene_ids = {scene["id"] for scene in scenes}
            current_schedule = st.session_state.get("media_schedule")
            schedule_scene_ids = {
                item["scene"]["id"] for item in current_schedule or []
            }
            if (
                st.session_state.get("media_assisted_signature") != signature
                or not schedule_scene_ids.issubset(current_scene_ids)
            ):
                st.session_state.pop("media_schedule", None)
                st.session_state.pop("media_preview_enabled", None)
            if scenes:
                scene_option_labels = list(scene_labels.values())
                label_to_scene = {
                    label: scene_id for scene_id, label in scene_labels.items()
                }
                preview_scene_id = st.selectbox(
                    "Preview a scene",
                    scene_option_labels,
                    format_func=lambda value: value,
                    key="media_scene_preview",
                )
                preview_scene_id = label_to_scene[preview_scene_id]
                selected_scene = next(item for item in scenes if item["id"] == preview_scene_id)
                st.video(selected_scene["path"])
            if st.button(
                "AI-ASSISTED EDITING · FIT MAPPED CUT TO NARRATION",
                disabled=not scenes,
                type="primary",
            ):
                try:
                    st.session_state["media_schedule"] = validate_timeline(
                        timeline_rows, analysis["duration"], scenes
                    )
                    st.session_state["media_assisted_signature"] = signature
                    st.success(
                        "Mapped edit ready: section timing follows the voiceover, "
                        "and every visual is editor-assigned."
                    )
                except MediaStudioError as error:
                    st.error(str(error))
        except MediaStudioError as error:
            st.error(f"Timeline setup failed: {error}")

        schedule = st.session_state.get("media_schedule")
        if schedule and st.button("RENDER SYNCHRONIZED REVIEW PREVIEW"):
            try:
                preview_path = workspace / "exports" / f"review-{voice['id']}.mp4"
                if preview_path.exists():
                    preview_path.unlink()
                preview_progress = st.progress(0, text="Rendering low-resolution review...")
                preview_path = assemble_production(
                    schedule,
                    voice["path"],
                    preview_path,
                    cover_path=cover["path"] if cover else None,
                    cover_start_seconds=cover_start,
                    cover_end_seconds=cover_end,
                    music_path=st.session_state.get("media_music", {}).get("path"),
                    effects_path=st.session_state.get("media_effects", {}).get("path"),
                    subtitle_cues=subtitle_cues,
                    transition_name=transition_name,
                    progress=lambda value, message: preview_progress.progress(value, text=message),
                    preview=True,
                )
                st.session_state["media_preview_video"] = str(preview_path)
            except (MediaStudioError, OSError) as error:
                st.error(f"Review preview failed: {error}")
        preview_video = st.session_state.get("media_preview_video")
        if preview_video and Path(preview_video).is_file():
            st.video(preview_video)

        use_subtitles = st.checkbox(
            "Burn reviewed transcript subtitles into the export",
            value=False,
            disabled=not bool(reviewed_cues),
        )
        subtitle_cues = reviewed_cues if use_subtitles else None
        transition_name = st.selectbox(
            "Broadcast transition",
            options=("fade", "smoothleft", "smoothup", "wipeleft"),
            format_func={
                "fade": "Cross dissolve",
                "smoothleft": "Smooth left",
                "smoothup": "Smooth up",
                "wipeleft": "Wipe left",
            }.get,
            key="media_transition",
        )
        if st.button(
            "EXPORT FINAL VIDEO",
            disabled=not schedule or not voice,
            type="primary",
        ):
            try:
                output = workspace / "exports" / f"stormx-final-{uuid4().hex[:8]}.mp4"
                output.parent.mkdir(parents=True, exist_ok=True)
                progress = st.progress(0, text="Preparing final production...")
                final_path = assemble_production(
                    schedule,
                    voice["path"],
                    output,
                    cover_path=cover["path"] if cover else None,
                    cover_start_seconds=cover_start,
                    cover_end_seconds=cover_end,
                    music_path=st.session_state.get("media_music", {}).get("path"),
                    effects_path=st.session_state.get("media_effects", {}).get("path"),
                    subtitle_cues=subtitle_cues,
                    transition_name=transition_name,
                    progress=lambda value, message: progress.progress(value, text=message),
                )
                st.session_state["media_final_video"] = str(final_path)
            except (MediaStudioError, OSError) as error:
                st.error(f"Final video export failed: {error}")

    final_video = st.session_state.get("media_final_video")
    if final_video and Path(final_video).is_file():
        st.subheader("Verified final production")
        st.video(final_video)
        st.download_button(
            "DOWNLOAD FINAL MP4",
            data=Path(final_video).read_bytes(),
            file_name="stormx-final-broadcast.mp4",
            mime="video/mp4",
        )
