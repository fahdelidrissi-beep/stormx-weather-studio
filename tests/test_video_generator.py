import unittest
from unittest.mock import patch

from video_generator import (
    DEFAULT_MODEL,
    SCENE_COUNT,
    VideoGenerationError,
    build_scene_prompts,
    generate_scene,
)


class VideoGeneratorSetupTests(unittest.TestCase):
    def test_default_model_and_scene_plan_are_configured(self):
        self.assertEqual(DEFAULT_MODEL, "veo-3.1-generate-preview")
        prompts = build_scene_prompts(
            "California winter storm outlook",
            ["San Francisco, California", "Truckee, California"],
        )
        self.assertEqual(len(prompts), SCENE_COUNT)

    @patch("video_generator.requests.post", create=True)
    def test_missing_key_fails_before_any_veo_request(self, post):
        with self.assertRaises(VideoGenerationError):
            generate_scene("A weather scene", "", "/tmp/unused-stormx-scene.mp4")
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
