import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ai_assist import (
    AIAssistError,
    normalize_transcript,
    recommend_scenes,
    render_srt,
    subtitles_from_transcript,
    timeline_sections_from_transcript,
    transcribe_narration,
    _request_gemini,
)


class AIAssistDataTests(unittest.TestCase):
    def test_gemini_request_uses_configured_model_and_api_key_header(self):
        class Response:
            ok = True
            status_code = 200

            @staticmethod
            def json():
                return {
                    "candidates": [
                        {"content": {"parts": [{"text": '{"ok": true}'}]}}
                    ]
                }

        with patch("requests.post", return_value=Response()) as post:
            result = _request_gemini("secret-value", "gemini-test", [{"text": "test"}])
        self.assertEqual(result, '{"ok": true}')
        self.assertEqual(
            post.call_args.args[0],
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-test:generateContent",
        )
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "secret-value")

    def test_transcript_validation_groups_words_and_measures_sentence_pauses(self):
        transcript = normalize_transcript(
            {
                "words": [
                    {"text": "Rain", "start": 0.1, "end": 0.5, "sentence_id": 1},
                    {"text": "is", "start": 0.52, "end": 0.7, "sentence_id": 1},
                    {"text": "moving.", "start": 0.72, "end": 1.1, "sentence_id": 1},
                    {"text": "Stay", "start": 1.5, "end": 1.8, "sentence_id": 2},
                    {"text": "safe.", "start": 1.82, "end": 2.2, "sentence_id": 2},
                ]
            },
            3,
        )
        self.assertEqual(len(transcript["sentences"]), 2)
        self.assertEqual(transcript["sentences"][0]["text"], "Rain is moving.")
        self.assertEqual(transcript["sentences"][0]["pause_after"], 0.4)
        rows = timeline_sections_from_transcript(transcript, 3)
        self.assertEqual(rows[0]["Start (s)"], 0)
        self.assertEqual(rows[-1]["End (s)"], 3)
        self.assertEqual(rows[0]["End (s)"], 1.3)

    def test_transcript_rejects_bad_timing_or_nonsequential_sentence_ids(self):
        with self.assertRaisesRegex(AIAssistError, "timestamps"):
            normalize_transcript(
                {"words": [{"text": "bad", "start": 1, "end": 0.5, "sentence_id": 1}]},
                2,
            )
        with self.assertRaisesRegex(AIAssistError, "not sequential"):
            normalize_transcript(
                {"words": [{"text": "word", "start": 0, "end": 0.5, "sentence_id": 3}]},
                2,
            )

    def test_reviewed_word_timings_create_srt_cues(self):
        cues = subtitles_from_transcript(
            [
                {"text": "Storm", "start": 1.25, "end": 1.6, "sentence_id": 1},
                {"text": "warning.", "start": 1.61, "end": 2.0, "sentence_id": 1},
                {"text": "Stay", "start": 2.5, "end": 2.8, "sentence_id": 2},
                {"text": "inside.", "start": 2.81, "end": 3.2, "sentence_id": 2},
            ]
        )
        srt = render_srt(cues)
        self.assertIn("00:00:01,250 --> 00:00:02,000", srt)
        self.assertIn("Storm warning.", srt)
        self.assertIn("Stay inside.", srt)

    def test_visual_recommendations_accept_only_known_scene_and_section_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            frame = Path(directory) / "sample.jpg"
            frame.write_bytes(b"jpeg")
            scenes = [
                {
                    "id": "scene-a",
                    "name": "City rain",
                    "path": "/tmp/city.mp4",
                    "metadata": {"duration": 5},
                }
            ]
            sections = [{"Section": 1, "Narration": "Heavy rain in the city."}]
            response = {
                "scene_descriptions": [
                    {"scene_id": "scene-a", "description": "A wet city street"}
                ],
                "recommendations": [
                    {
                        "section_id": 1,
                        "scene_id": "scene-a",
                        "confidence": 0.85,
                        "rationale": "The sampled frames show a wet street.",
                    }
                ],
            }
            with (
                patch("ai_assist._extract_scene_frames", return_value=[frame] * 3),
                patch("ai_assist._request_gemini", return_value=json.dumps(response)) as request,
            ):
                result = recommend_scenes(sections, scenes, "test-key")
            self.assertEqual(result["recommendations"][1]["scene_id"], "scene-a")
            sent_parts = request.call_args.args[2]
            self.assertEqual(sum("inlineData" in item for item in sent_parts), 3)

            response["recommendations"][0]["scene_id"] = "unknown"
            with (
                patch("ai_assist._extract_scene_frames", return_value=[frame] * 3),
                patch("ai_assist._request_gemini", return_value=json.dumps(response)),
            ):
                with self.assertRaisesRegex(AIAssistError, "invalid IDs"):
                    recommend_scenes(sections, scenes, "test-key")

    def test_transcription_sends_audio_and_returns_checked_word_timings(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg is required for the audio input test.")
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "voice.wav"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=1",
                    "-c:a", "pcm_s16le", str(audio),
                ],
                check=True,
            )
            response = json.dumps(
                {
                    "words": [
                        {"text": "Test.", "start": 0.1, "end": 0.5, "sentence_id": 1}
                    ]
                }
            )
            with patch("ai_assist._request_gemini", return_value=response) as request:
                result = transcribe_narration(audio, 1, "test-key")
            self.assertEqual(result["words"][0]["text"], "Test.")
            request_parts = request.call_args.args[2]
            audio_part = next(item["inlineData"] for item in request_parts if "inlineData" in item)
            self.assertEqual(audio_part["mimeType"], "audio/wav")
            self.assertTrue(audio_part["data"])


if __name__ == "__main__":
    unittest.main()
