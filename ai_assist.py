"""Grounded Gemini transcription and frame-based scene assistance."""

import base64
import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
MAX_INLINE_BYTES = 15 * 1024 * 1024
MAX_SCENES_PER_ANALYSIS = 12


class AIAssistError(RuntimeError):
    """Raised when a configured AI assistance request cannot be completed."""


def _validate_model(model):
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", model):
        raise AIAssistError("The configured Gemini model name is invalid.")
    return model


def _response_text(response):
    try:
        body = response.json()
    except (ValueError, AttributeError) as error:
        raise AIAssistError("Gemini returned an invalid response.") from error
    if not isinstance(body, dict):
        raise AIAssistError("Gemini returned an invalid response.")
    if not response.ok:
        message = body.get("error", {}).get("message", "Gemini request failed.")
        raise AIAssistError(
            f"Gemini request failed (HTTP {response.status_code}): {str(message)[:400]}"
        )
    try:
        return "".join(
            part["text"]
            for candidate in body["candidates"]
            for part in candidate["content"]["parts"]
            if isinstance(part.get("text"), str)
        )
    except (KeyError, TypeError) as error:
        raise AIAssistError("Gemini returned no generated text.") from error


def _request_gemini(api_key, model, parts, *, timeout=300):
    if not isinstance(api_key, str) or not api_key.strip():
        raise AIAssistError(
            "Add GOOGLE_API_KEY to Streamlit secrets to enable Gemini assistance."
        )
    model = _validate_model(model)
    import requests

    try:
        response = requests.post(
            f"{API_ROOT}/models/{model}:generateContent",
            headers={
                "x-goog-api-key": api_key.strip(),
                "Content-Type": "application/json",
            },
            json={
                "contents": [{"parts": parts}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "temperature": 0.1,
                    "maxOutputTokens": 8192,
                },
            },
            timeout=timeout,
        )
    except requests.RequestException as error:
        raise AIAssistError(f"Gemini request could not be completed: {error}") from error
    return _response_text(response)


def _parse_json_response(text, operation):
    candidate = str(text or "").strip()
    candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE)
    try:
        value = json.loads(candidate)
    except (json.JSONDecodeError, TypeError) as error:
        raise AIAssistError(f"Gemini returned malformed {operation} JSON.") from error
    if not isinstance(value, dict):
        raise AIAssistError(f"Gemini returned malformed {operation} data.")
    return value


def normalize_transcript(payload, duration):
    """Validate word timing and derive sentence records from model output."""
    try:
        duration = float(duration)
    except (TypeError, ValueError) as error:
        raise AIAssistError("A valid narration duration is required.") from error
    if not math.isfinite(duration) or duration <= 0:
        raise AIAssistError("A valid narration duration is required.")
    raw_words = payload.get("words")
    if not isinstance(raw_words, list) or not raw_words:
        raise AIAssistError("Gemini did not return any timestamped transcript words.")

    words = []
    previous_start = -1.0
    sentence_map = {}
    for index, item in enumerate(raw_words):
        if not isinstance(item, dict):
            raise AIAssistError(f"Transcript word {index + 1} is malformed.")
        text = str(item.get("text", "")).strip()
        try:
            start = float(item["start"])
            end = float(item["end"])
            sentence_id = int(item.get("sentence_id", 1))
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise AIAssistError(
                f"Transcript word {index + 1} has invalid timing data."
            ) from error
        if (
            not text
            or not math.isfinite(start)
            or not math.isfinite(end)
            or start < 0
            or end <= start
            or start + 0.5 < previous_start
            or end > duration + 0.5
            or sentence_id < 1
        ):
            raise AIAssistError(
                f"Transcript word {index + 1} has invalid or out-of-range timestamps."
            )
        start = min(start, duration)
        end = min(end, duration)
        if end <= start:
            raise AIAssistError(f"Transcript word {index + 1} has zero duration.")
        word = {
            "text": text,
            "start": round(start, 3),
            "end": round(end, 3),
            "sentence_id": sentence_id,
        }
        words.append(word)
        sentence_map.setdefault(sentence_id, []).append(word)
        previous_start = start

    sentence_ids = sorted(sentence_map)
    if sentence_ids != list(range(1, len(sentence_ids) + 1)):
        raise AIAssistError("Transcript sentence identifiers are not sequential.")
    sentences = []
    for sentence_id in sentence_ids:
        sentence_words = sentence_map[sentence_id]
        text = " ".join(word["text"] for word in sentence_words)
        if text and text[-1] not in ".!?":
            text += "."
        sentences.append(
            {
                "sentence_id": sentence_id,
                "text": text,
                "start": sentence_words[0]["start"],
                "end": sentence_words[-1]["end"],
                "pause_after": 0.0,
            }
        )
    for index in range(len(sentences) - 1):
        sentences[index]["pause_after"] = round(
            max(0.0, sentences[index + 1]["start"] - sentences[index]["end"]),
            3,
        )
    return {"words": words, "sentences": sentences, "duration": duration}


def _prepare_audio(audio_path):
    """Downsample large source audio for inline API transfer without altering it."""
    source = Path(audio_path)
    if not source.is_file():
        raise AIAssistError("The narration file is missing.")
    if source.stat().st_size <= MAX_INLINE_BYTES:
        mime_type = "audio/mpeg" if source.suffix.lower() == ".mp3" else "audio/wav"
        return source, mime_type, None

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AIAssistError(
            "This narration exceeds Gemini's inline upload size and FFmpeg is "
            "required to prepare a smaller analysis copy."
        )
    temporary = tempfile.TemporaryDirectory(prefix="stormx-transcription-")
    target = Path(temporary.name) / "analysis.mp3"
    try:
        result = subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i",
                str(source), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k",
                str(target),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=600,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        temporary.cleanup()
        raise AIAssistError(f"Could not prepare the narration for transcription: {error}") from error
    if result.returncode or not target.is_file():
        temporary.cleanup()
        details = (result.stderr or "").strip().splitlines()
        raise AIAssistError(
            "Could not prepare the narration for transcription: "
            + (details[-1][:400] if details else "FFmpeg returned no details.")
        )
    if target.stat().st_size > MAX_INLINE_BYTES:
        temporary.cleanup()
        raise AIAssistError(
            "The prepared narration still exceeds Gemini's inline request size. "
            "Use a shorter narration file."
        )
    return target, "audio/mpeg", temporary


def transcribe_narration(audio_path, duration, api_key, model=DEFAULT_GEMINI_MODEL):
    """Transcribe narration into editable word-level timestamps using Gemini audio."""
    audio_file, mime_type, temporary = _prepare_audio(audio_path)
    try:
        audio_data = base64.b64encode(audio_file.read_bytes()).decode("ascii")
        prompt = (
            "Transcribe only the audible speech in this recording. Return JSON with "
            'a "words" array, one object per spoken word in the exact audible order. '
            'Each object has "text", "start", "end" in seconds measured from the '
            'beginning of this audio, and integer "sentence_id" starting at 1 and '
            "increasing only at natural sentence boundaries. Use speech timing from "
            "the audio, not an even spacing estimate. Never invent inaudible words; "
            "skip non-speech sounds. Include punctuation attached to appropriate "
            "words. If a word is uncertain, use the best audible transcription; the "
            "editor will review and correct the result."
        )
        output = _request_gemini(
            api_key,
            model,
            [
                {"text": prompt},
                {"inlineData": {"mimeType": mime_type, "data": audio_data}},
            ],
        )
        return normalize_transcript(_parse_json_response(output, "transcription"), duration)
    finally:
        if temporary is not None:
            temporary.cleanup()


def timeline_sections_from_transcript(transcript, audio_duration):
    """Create narration-aligned section boundaries from sentence word times."""
    sentences = transcript.get("sentences") if isinstance(transcript, dict) else None
    if not isinstance(sentences, list) or not sentences:
        raise AIAssistError("Transcribe the narration before creating timed sections.")
    duration = float(audio_duration)
    boundaries = [0.0]
    for index in range(len(sentences) - 1):
        end = float(sentences[index]["end"])
        next_start = float(sentences[index + 1]["start"])
        boundaries.append((end + next_start) / 2)
    boundaries.append(duration)
    rows = []
    for index, sentence in enumerate(sentences):
        start = boundaries[index]
        end = boundaries[index + 1]
        if end - start < 0.25:
            raise AIAssistError(
                f"Transcript sentence {index + 1} is too short to create an edit section."
            )
        rows.append(
            {
                "Section": index + 1,
                "Narration": str(sentence.get("text", "")),
                "Start (s)": round(start, 2),
                "End (s)": round(end, 2),
                "Trim in (s)": 0.0,
                "AI recommended scene": "",
                "Suggestion confidence": "",
                "Suggestion rationale": "",
                "Approve suggestion": False,
                "Scene": "",
                "Graphic": "",
            }
        )
    rows[0]["Start (s)"] = 0.0
    rows[-1]["End (s)"] = round(duration, 2)
    return rows


def _extract_scene_frames(scene, directory):
    """Extract representative frames for an editorially reviewable description."""
    import json

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AIAssistError("FFmpeg is required to analyze video scene frames.")
    try:
        duration = float(scene["metadata"]["duration"])
        scene_id = str(scene["id"])
        scene_path = str(scene["path"])
    except (KeyError, TypeError, ValueError) as error:
        raise AIAssistError("A scene is missing verified media metadata.") from error
    if not math.isfinite(duration) or duration <= 0:
        raise AIAssistError("A scene has an invalid video duration.")

    safe_scene_id = re.sub(r"[^A-Za-z0-9_-]", "_", scene_id)[:48] or "scene"
    frames = []
    for index, fraction in enumerate((0.2, 0.5, 0.8), start=1):
        timestamp = min(max(0.0, duration * fraction), max(0.0, duration - 0.05))
        path = Path(directory) / f"{safe_scene_id}-{index}.jpg"
        try:
            result = subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{timestamp:.3f}", "-i", scene_path, "-frames:v", "1",
                    "-vf", "scale=448:-2", "-q:v", "7", str(path),
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise AIAssistError(
                f"Could not sample scene {scene.get('name', scene_id)}: {error}"
            ) from error
        if result.returncode or not path.is_file() or path.stat().st_size == 0:
            detail = (result.stderr or "").strip().splitlines()
            raise AIAssistError(
                f"Could not sample scene {scene.get('name', scene_id)}: "
                + (detail[-1][:300] if detail else "FFmpeg returned no frame.")
            )
        frames.append(path)
    return frames


def recommend_scenes(sections, scenes, api_key, model=DEFAULT_GEMINI_MODEL):
    """Describe sampled visual evidence and recommend scenes for narration lines."""
    if not sections:
        raise AIAssistError("Add narration sections before requesting scene suggestions.")
    if not scenes:
        raise AIAssistError("Upload scenes before requesting scene suggestions.")
    if len(scenes) > MAX_SCENES_PER_ANALYSIS:
        raise AIAssistError(
            f"Analyze at most {MAX_SCENES_PER_ANALYSIS} scenes per request."
        )
    scene_ids = [str(scene.get("id", "")) for scene in scenes]
    if any(not item for item in scene_ids) or len(set(scene_ids)) != len(scene_ids):
        raise AIAssistError("Scene IDs must be present and unique for recommendations.")
    section_ids = [int(section.get("Section", index + 1)) for index, section in enumerate(sections)]
    if len(set(section_ids)) != len(section_ids):
        raise AIAssistError("Narration section IDs must be unique.")

    prompt = (
        "You are a conservative video-editing assistant. For each scene, describe "
        "only what is directly visible in its three sampled frames, and call out "
        "uncertainty. Do not infer geographic location, real weather, radar "
        "measurements, hazards, identities, or facts not visibly established. "
        "Compare those descriptions with the narration section text and recommend "
        "one scene per section only when the visual evidence is relevant. Return "
        "JSON with scene_descriptions [{scene_id, description}] and "
        "recommendations [{section_id, scene_id, confidence, rationale}]. "
        "Use only the supplied IDs. Confidence is a 0 to 1 relevance estimate, "
        "not factual certainty. If nothing fits, use an empty scene_id and low "
        "confidence. Rationale must refer to the supplied visible-frame evidence."
        "\n\nScenes:\n"
        + json.dumps(
            [
                {"scene_id": scene["id"], "name": scene.get("name", "")}
                for scene in scenes
            ],
            ensure_ascii=False,
        )
        + "\nNarration sections:\n"
        + json.dumps(
            [
                {
                    "section_id": int(section.get("Section", index + 1)),
                    "text": str(section.get("Narration", "")),
                }
                for index, section in enumerate(sections)
            ],
            ensure_ascii=False,
        )
        + "\nFrame order for each scene is 20%, 50%, 80% of that clip."
    )
    parts = [{"text": prompt}]
    with tempfile.TemporaryDirectory(prefix="stormx-scene-analysis-") as directory:
        for scene in scenes:
            parts.append(
                {
                    "text": f"Frames for scene_id={scene['id']} ({scene.get('name', '')}):"
                }
            )
            for frame in _extract_scene_frames(scene, directory):
                data = frame.read_bytes()
                if len(data) > 1024 * 1024:
                    raise AIAssistError("A sampled scene frame exceeded the safe request size.")
                parts.append(
                    {
                        "inlineData": {
                            "mimeType": "image/jpeg",
                            "data": base64.b64encode(data).decode("ascii"),
                        }
                    }
                )
        response = _request_gemini(api_key, model, parts, timeout=300)

    payload = _parse_json_response(response, "scene analysis")
    descriptions = payload.get("scene_descriptions")
    recommendations = payload.get("recommendations")
    if not isinstance(descriptions, list) or not isinstance(recommendations, list):
        raise AIAssistError("Gemini returned incomplete scene recommendation data.")
    scene_id_set = set(scene_ids)
    section_id_set = set(section_ids)
    normalized_descriptions = {}
    for item in descriptions:
        if not isinstance(item, dict) or str(item.get("scene_id", "")) not in scene_id_set:
            raise AIAssistError("Gemini returned a description for an unknown scene.")
        description = str(item.get("description", "")).strip()
        if not description:
            raise AIAssistError("Gemini returned an empty scene description.")
        normalized_descriptions[str(item["scene_id"])] = description[:1000]
    if set(normalized_descriptions) != scene_id_set:
        raise AIAssistError("Gemini did not describe every uploaded scene.")

    normalized_recommendations = {}
    for item in recommendations:
        if not isinstance(item, dict):
            raise AIAssistError("Gemini returned a malformed scene recommendation.")
        try:
            section_id = int(item["section_id"])
            confidence = float(item.get("confidence", 0))
        except (KeyError, TypeError, ValueError) as error:
            raise AIAssistError("Gemini returned invalid recommendation metadata.") from error
        scene_id = str(item.get("scene_id", "") or "")
        if (
            section_id not in section_id_set
            or (scene_id and scene_id not in scene_id_set)
            or not math.isfinite(confidence)
            or not 0 <= confidence <= 1
        ):
            raise AIAssistError("Gemini returned a recommendation with invalid IDs or confidence.")
        normalized_recommendations[section_id] = {
            "scene_id": scene_id,
            "confidence": round(confidence, 2),
            "rationale": str(item.get("rationale", "")).strip()[:500],
        }
    if set(normalized_recommendations) != section_id_set:
        raise AIAssistError("Gemini did not return a recommendation for every section.")
    return {
        "scene_descriptions": normalized_descriptions,
        "recommendations": normalized_recommendations,
    }


def subtitles_from_transcript(words):
    """Group reviewed timestamped words into concise sentence subtitle cues."""
    if not isinstance(words, list):
        raise AIAssistError("Reviewed transcript words are required for subtitles.")
    grouped = {}
    for index, word in enumerate(words):
        try:
            sentence_id = int(word["sentence_id"])
            start = float(word["start"])
            end = float(word["end"])
            text = str(word["text"]).strip()
        except (KeyError, TypeError, ValueError) as error:
            raise AIAssistError(f"Reviewed transcript word {index + 1} is invalid.") from error
        if (
            sentence_id < 1
            or not text
            or not math.isfinite(start)
            or not math.isfinite(end)
            or start < 0
            or end <= start
        ):
            raise AIAssistError(f"Reviewed transcript word {index + 1} has invalid timing.")
        grouped.setdefault(sentence_id, []).append((text, start, end))
    cues = []
    for sentence_id in sorted(grouped):
        items = grouped[sentence_id]
        text = " ".join(item[0] for item in items)
        start, end = items[0][1], items[-1][2]
        cues.append({"start": start, "end": end, "text": text})
    return cues


def srt_timestamp(seconds):
    """Format non-negative seconds as an SRT timestamp."""
    milliseconds = max(0, round(float(seconds) * 1000))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"


def render_srt(cues):
    """Serialize subtitle cues without trusting markup from transcript text."""
    blocks = []
    for index, cue in enumerate(cues, start=1):
        text = str(cue["text"]).replace("-->", "—>").strip()
        if not text:
            continue
        blocks.append(
            f"{index}\n{srt_timestamp(cue['start'])} --> "
            f"{srt_timestamp(cue['end'])}\n{text}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")
