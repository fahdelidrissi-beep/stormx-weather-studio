import unittest
from unittest.mock import patch

from video_editor import (
    HEIGHT,
    OUTPUT_SECONDS,
    SCENE_COUNT,
    SCENE_SECONDS,
    TRANSITION_SECONDS,
    WIDTH,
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


if __name__ == "__main__":
    unittest.main()
