import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ai_assist import recommend_scenes
from media_studio import (
    MediaStudioError,
    analyze_audio,
    assemble_production,
    make_timeline_sections,
    probe_media,
    validate_timeline,
)


class MediaStudioTimelineTests(unittest.TestCase):
    def test_sections_cover_narration_duration_and_weight_by_words(self):
        rows = make_timeline_sections("One short line. This second sentence is longer.", 12)
        self.assertEqual(rows[0]["Start (s)"], 0)
        self.assertEqual(rows[-1]["End (s)"], 12)
        self.assertEqual(rows[0]["End (s)"], 4.5)
        self.assertEqual(rows[1]["Start (s)"], rows[0]["End (s)"])

    def test_export_timeline_requires_explicit_scene_mapping(self):
        scenes = [{"id": "scene-a", "path": "/tmp/a.mp4", "name": "A"}]
        rows = make_timeline_sections("A forecast sentence.", 4)
        with self.assertRaisesRegex(MediaStudioError, "does not guess"):
            validate_timeline(rows, 4, scenes)

    def test_export_timeline_rejects_gaps_and_duration_mismatch(self):
        scenes = [{"id": "scene-a", "path": "/tmp/a.mp4", "name": "A"}]
        rows = [
            {"Start (s)": 0, "End (s)": 2, "Scene": "scene-a", "Narration": "A"},
            {"Start (s)": 2.2, "End (s)": 4, "Scene": "scene-a", "Narration": "B"},
        ]
        with self.assertRaisesRegex(MediaStudioError, "contiguous"):
            validate_timeline(rows, 4, scenes)
        rows[1]["Start (s)"] = 2
        rows[1]["End (s)"] = 3.5
        with self.assertRaisesRegex(MediaStudioError, "must end with narration"):
            validate_timeline(rows, 4, scenes)

    def test_valid_mapping_keeps_scene_assignment_and_times(self):
        scene = {"id": "scene-a", "path": "/tmp/a.mp4", "name": "A"}
        rows = [
            {"Start (s)": 0, "End (s)": 2, "Scene": "scene-a", "Narration": "First"},
            {"Start (s)": 2, "End (s)": 4, "Scene": "scene-a", "Narration": "Second"},
        ]
        schedule = validate_timeline(rows, 4, [scene])
        self.assertEqual([item["scene"] for item in schedule], [scene, scene])
        self.assertEqual([item["duration"] for item in schedule], [2, 2])

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "FFmpeg/FFprobe are required for the media integration test.",
    )
    def test_audio_analysis_and_full_mp4_export(self):
        with tempfile.TemporaryDirectory(prefix="stormx-media-test-") as directory:
            root = Path(directory)

            def generate(name, inputs, options):
                subprocess.run(
                    ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs, *options, str(root / name)],
                    check=True,
                )
                return root / name

            first = generate(
                "first.mp4",
                ["-f", "lavfi", "-i", "color=c=navy:s=360x640:r=30:d=2"],
                ["-c:v", "libx264", "-pix_fmt", "yuv420p"],
            )
            second = generate(
                "second.mp4",
                ["-f", "lavfi", "-i", "color=c=darkred:s=360x640:r=30:d=2"],
                ["-c:v", "libx264", "-pix_fmt", "yuv420p"],
            )
            voice = generate(
                "voice.wav",
                ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3"],
                ["-c:a", "pcm_s16le"],
            )
            music = generate(
                "music.wav",
                ["-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=1"],
                ["-c:a", "pcm_s16le"],
            )
            effects = generate(
                "effects.wav",
                ["-f", "lavfi", "-i", "sine=frequency=900:sample_rate=48000:duration=1"],
                ["-c:a", "pcm_s16le"],
            )
            cover = generate(
                "cover.png",
                ["-f", "lavfi", "-i", "color=c=gold:s=360x640"],
                ["-frames:v", "1"],
            )
            frame_scenes = [
                {
                    "id": "first",
                    "name": "First",
                    "path": str(first),
                    "metadata": probe_media(first, "video"),
                },
                {
                    "id": "second",
                    "name": "Second",
                    "path": str(second),
                    "metadata": probe_media(second, "video"),
                },
            ]
            ai_response = json.dumps(
                {
                    "scene_descriptions": [
                        {"scene_id": "first", "description": "A dark blue frame."},
                        {"scene_id": "second", "description": "A dark red frame."},
                    ],
                    "recommendations": [
                        {
                            "section_id": 1,
                            "scene_id": "first",
                            "confidence": 0.8,
                            "rationale": "The sampled frames show blue imagery.",
                        }
                    ],
                }
            )
            with patch("ai_assist._request_gemini", return_value=ai_response):
                matches = recommend_scenes(
                    [{"Section": 1, "Narration": "Show the blue map."}],
                    frame_scenes,
                    "test-key",
                )
            self.assertEqual(matches["recommendations"][1]["scene_id"], "first")

            analysis = analyze_audio(voice)
            self.assertGreater(len(analysis["waveform"]), 0)
            schedule = [
                {
                    "scene": {"id": "first", "path": str(first), "name": "First"},
                    "start": 0,
                    "duration": 1.5,
                    "graphic": "WEATHER UPDATE",
                    "trim_start": 0.1,
                },
                {
                    "scene": {"id": "second", "path": str(second), "name": "Second"},
                    "start": 1.5,
                    "duration": 1.5,
                    "graphic": "",
                },
            ]
            progress_updates = []
            output = assemble_production(
                schedule,
                voice,
                root / "final.mp4",
                cover_path=cover,
                cover_start_seconds=0.5,
                cover_end_seconds=0.5,
                music_path=music,
                effects_path=effects,
                progress=lambda value, message: progress_updates.append((value, message)),
                subtitle_cues=[
                    {"start": 0.2, "end": 1.1, "text": "WEATHER UPDATE"},
                ],
                transition_name="smoothleft",
            )
            metadata = probe_media(output, "video")
            self.assertEqual(
                (metadata["codec"], metadata["width"], metadata["height"]),
                ("h264", 1080, 1920),
            )
            self.assertAlmostEqual(metadata["duration"], 3.0, delta=0.12)
            self.assertTrue(progress_updates)
            self.assertEqual(progress_updates[-1][0], 1.0)
            preview = assemble_production(
                schedule,
                voice,
                root / "preview.mp4",
                cover_path=cover,
                cover_start_seconds=0.5,
                cover_end_seconds=0.5,
                preview=True,
            )
            preview_metadata = probe_media(preview, "video")
            self.assertEqual(
                (preview_metadata["width"], preview_metadata["height"]),
                (540, 960),
            )


if __name__ == "__main__":
    unittest.main()
