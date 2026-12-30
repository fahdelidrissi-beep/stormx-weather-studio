import unittest
from unittest.mock import patch

from video_editor import (
    HEIGHT,
    OUTPUT_SECONDS,
    SCENE_COUNT,
    SCENE_SECONDS,
    TRANSITION_SECONDS,
    WIDTH,
    VideoAssemblyError,
    build_official_graphic_cards,
    check_video_toolchain,
)


class VideoEditorSetupTests(unittest.TestCase):
    def test_timing_contract_is_exactly_50_seconds(self):
        total = (
            SCENE_COUNT * SCENE_SECONDS
            - (SCENE_COUNT - 1) * TRANSITION_SECONDS
        )
        self.assertEqual(total, OUTPUT_SECONDS)
        self.assertEqual((WIDTH, HEIGHT), (1080, 1920))

    @patch("video_editor.shutil.which", return_value=None)
    def test_preflight_reports_missing_video_tools_without_creating_media(self, _which):
        checks = check_video_toolchain()
        self.assertFalse(checks["FFmpeg"][0])
        self.assertFalse(checks["FFprobe"][0])
        self.assertTrue(checks["50-second timing plan"][0])
        self.assertIn("Not installed", checks["FFmpeg"][1])

    def test_free_cards_use_official_records_and_disclose_graphics_only(self):
        data = {
            "retrieved_at": "2026-12-30T06:00:00+00:00",
            "locations": {
                "San Francisco, California": {
                    "alerts_error": None,
                    "alerts": [],
                    "forecast_error": None,
                    "forecast": [
                        {
                            "startTime": "2026-12-31T06:00:00-08:00",
                            "endTime": "2026-12-31T18:00:00-08:00",
                            "shortForecast": "Heavy rain likely",
                        }
                    ],
                }
            },
        }
        cards = build_official_graphic_cards(
            data,
            ["San Francisco, California"],
            "California winter storm outlook",
        )
        self.assertEqual(len(cards), SCENE_COUNT)
        self.assertIn("Heavy rain likely", " ".join(card["body"] for card in cards))
        combined = " ".join(
            f"{card['title']} {card['body']}" for card in cards
        )
        self.assertIn("NO AI FOOTAGE", combined)
        self.assertIn("NWS returned no active alert records", combined)
        self.assertNotIn("live radar imagery", combined.lower())

    def test_free_export_refuses_unavailable_official_alert_data(self):
        data = {
            "retrieved_at": "2026-12-30T06:00:00+00:00",
            "locations": {
                "San Francisco, California": {
                    "alerts_error": "NWS unavailable",
                    "alerts": [],
                }
            },
        }
        with self.assertRaisesRegex(VideoAssemblyError, "active-alert lookup failed"):
            build_official_graphic_cards(
                data,
                ["San Francisco, California"],
                "California winter storm outlook",
            )


if __name__ == "__main__":
    unittest.main()
