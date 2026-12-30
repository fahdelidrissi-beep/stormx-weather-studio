"""Google Veo REST integration for clearly labelled illustrative video scenes."""

from pathlib import Path
import re
import time
from urllib.parse import urlparse

import requests

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "veo-3.1-generate-preview"
SCENE_COUNT = 7


class VideoGenerationError(RuntimeError):
    """Raised when Veo is unavailable or cannot return a usable video clip."""


def build_scene_prompts(event_name, location_names):
    locations = ", ".join(location_names) or "California and the Sierra Nevada"
    scenes = [
        (
            "A polished, professional 3D United States weather broadcast map, "
            f"focused on {locations}. Event: {event_name}. Slow cinematic "
            "camera move, clean dark-blue broadcast palette, no readable text."
        ),
        (
            "Geographically grounded California map and Sierra Nevada terrain "
            f"visualization, highlighting {locations}. Professional television "
            "weather studio look, no invented data or readable text."
        ),
        (
            "Illustrative atmospheric-river cloud bands approaching California "
            "from the Pacific, combined with a cinematic radar-style broadcast "
            "graphic made only from fictional abstract storm colors over "
            "recognizable coastline and mountain terrain; not live radar or "
            "satellite data, no numbers or text."
        ),
        (
            "Illustrative heavy rainfall moving across a California city street "
            "and drainage channel, realistic but non-graphic, no identifiable "
            "real property, no measured totals, no radar data, no text."
        ),
        (
            "Illustrative deep snow falling over the Sierra Nevada, recognizable "
            "mountain ridgelines and pine forest, cinematic winter conditions, "
            "no snowfall measurements and no text."
        ),
        (
            "Illustrative winter driving conditions on a Sierra Nevada mountain "
            "road, snow-covered pavement, cautious distant traffic, no crashes, "
            "no road closure claim and no text."
        ),
        (
            f"Closing wide view of {locations} on a refined United States "
            "weather map, calm professional broadcast finish, no warning "
            "symbols, no invented observations, no readable text."
        ),
    ]
    if len(scenes) != SCENE_COUNT:
        raise VideoGenerationError("The scene plan is incomplete.")
    return scenes


def _request_error(response, operation):
    message = "Google Veo request failed."
    try:
        details = response.json().get("error", {}).get("message")
        if details:
            message = str(details)[:500]
    except (ValueError, AttributeError):
        pass
    raise VideoGenerationError(
        f"{operation} failed (HTTP {response.status_code}): {message}"
    )


def _video_uri(operation):
    response = operation.get("response", {})
    candidates = (
        response.get("generateVideoResponse", {}).get("generatedSamples", []),
        response.get("generatedSamples", []),
    )
    for samples in candidates:
        for sample in samples:
            video = sample.get("video", {})
            if video.get("uri"):
                return video["uri"]
    raise VideoGenerationError("Veo completed without returning a video URI.")


def _download_video(uri, api_key, output_path, timeout):
    parsed = urlparse(uri)
    hostname = parsed.hostname or ""
    if parsed.scheme != "https" or not (
        hostname == "googleapis.com"
        or hostname.endswith(".googleapis.com")
        or hostname == "googleusercontent.com"
        or hostname.endswith(".googleusercontent.com")
    ):
        raise VideoGenerationError("Veo returned an untrusted video download URL.")
    target = Path(output_path)
    if target.exists():
        raise VideoGenerationError(
            "The scene output already exists; choose a fresh output path."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    try:
        try:
            with requests.get(
                uri,
                headers={"x-goog-api-key": api_key},
                timeout=timeout,
                stream=True,
            ) as response:
                if not response.ok:
                    _request_error(response, "Video download")
                with temporary.open("wb") as file:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            file.write(chunk)
        except requests.RequestException as error:
            raise VideoGenerationError(
                f"Veo video download failed: {error}"
            ) from error
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise VideoGenerationError("Veo returned an empty video file.")
        with temporary.open("rb") as file:
            if b"ftyp" not in file.read(16):
                raise VideoGenerationError("Veo did not return an MP4 video clip.")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def generate_scene(
    prompt,
    api_key,
    output_path,
    model=DEFAULT_MODEL,
    duration_seconds=8,
    timeout_seconds=900,
):
    """Generate and download one silent, vertical, 1080p Veo clip."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise VideoGenerationError(
            "Add GOOGLE_API_KEY to Streamlit secrets to enable Veo."
        )
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", model):
        raise VideoGenerationError("The configured Veo model name is invalid.")
    if duration_seconds not in (4, 6, 8):
        raise ValueError("Veo scene duration must be 4, 6, or 8 seconds.")

    url = f"{API_ROOT}/models/{model}:predictLongRunning"
    try:
        response = requests.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={
                "instances": [{"prompt": prompt}],
                "parameters": {
                    "aspectRatio": "9:16",
                    "resolution": "1080p",
                    "durationSeconds": duration_seconds,
                    "sampleCount": 1,
                },
            },
            timeout=60,
        )
    except requests.RequestException as error:
        raise VideoGenerationError(f"Veo generation request failed: {error}") from error
    if not response.ok:
        _request_error(response, "Veo generation")
    try:
        operation = response.json()
    except ValueError as error:
        raise VideoGenerationError("Veo returned an invalid operation response.") from error
    if not isinstance(operation, dict):
        raise VideoGenerationError("Veo returned an invalid operation response.")
    operation_name = operation.get("name")
    if not operation_name:
        raise VideoGenerationError("Veo did not return an operation identifier.")
    if not operation_name.startswith("models/"):
        raise VideoGenerationError("Veo returned an invalid operation identifier.")

    deadline = time.monotonic() + timeout_seconds
    operation_url = f"{API_ROOT}/{operation_name}"
    while not operation.get("done"):
        if time.monotonic() >= deadline:
            raise VideoGenerationError("Veo generation timed out before completion.")
        time.sleep(5)
        try:
            poll = requests.get(
                operation_url,
                headers={"x-goog-api-key": api_key},
                timeout=60,
            )
        except requests.RequestException as error:
            raise VideoGenerationError(
                f"Veo status check failed: {error}"
            ) from error
        if not poll.ok:
            _request_error(poll, "Veo status check")
        try:
            operation = poll.json()
        except ValueError as error:
            raise VideoGenerationError("Veo returned an invalid status response.") from error
        if not isinstance(operation, dict):
            raise VideoGenerationError("Veo returned an invalid status response.")
    if operation.get("error"):
        error = operation["error"]
        message = (
            error.get("message", "Generation failed.")
            if isinstance(error, dict)
            else "Generation failed."
        )
        raise VideoGenerationError(f"Veo generation failed: {str(message)[:500]}")
    return _download_video(
        _video_uri(operation),
        api_key,
        output_path,
        timeout=60,
    )
