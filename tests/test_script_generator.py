import unittest

from script_generator import generate_script, script_word_count


class ScriptGeneratorTests(unittest.TestCase):
    def test_script_is_exact_length_and_labels_forecast_not_warning(self):
        data = {
            "locations": {
                "San Francisco, California": {
                    "state": "CA",
                    "forecast": [
                        {
                            "startTime": "2026-12-30T06:00:00-08:00",
                            "endTime": "2026-12-30T18:00:00-08:00",
                            "shortForecast": "Clear",
                        },
                        {
                            "startTime": "2026-12-31T06:00:00-08:00",
                            "endTime": "2026-12-31T18:00:00-08:00",
                            "shortForecast": "Heavy rain likely, with gusty winds",
                        }
                    ],
                    "alerts_error": None,
                }
            },
            "alerts": [],
        }
        script = generate_script(
            data,
            ["San Francisco, California"],
            "California winter storm outlook",
        )
        self.assertEqual(script_word_count(script), 110)
        self.assertIn("Thursday, December 31, 2026", script)
        self.assertIn("Heavy rain likely.", script)
        self.assertIn("forecast guidance, not an active warning", script)
        self.assertTrue(
            script.endswith("Tell us how conditions are changing in your city.")
        )
        self.assertNotIn("Conditions can change quickly. Conditions can change quickly.", script)

    def test_unverified_alert_is_not_described_as_absent_or_active(self):
        data = {
            "locations": {
                "Denver, Colorado": {
                    "state": "CO",
                    "forecast": [
                        {
                            "startTime": "2026-12-31T06:00:00-07:00",
                            "endTime": "2026-12-31T18:00:00-07:00",
                            "shortForecast": "Snow likely",
                        }
                    ],
                    "alerts_error": None,
                }
            },
            "alerts": [
                {
                    "verified_active": False,
                    "event": "Winter Storm Warning",
                    "severity": "Severe",
                    "area": "Denver County",
                }
            ],
        }
        script = generate_script(
            data, ["Denver, Colorado"], "Custom U.S. weather bulletin"
        )
        self.assertEqual(script_word_count(script), 110)
        self.assertIn("could not be fully verified", script)
        self.assertNotIn("Sierra Nevada", script)
        self.assertNotIn("not an active warning", script)

    def test_partial_alert_lookup_is_not_reported_as_clear(self):
        data = {
            "locations": {
                "San Francisco, California": {
                    "state": "CA",
                    "forecast": [
                        {
                            "startTime": "2026-12-31T06:00:00-08:00",
                            "endTime": "2026-12-31T18:00:00-08:00",
                            "shortForecast": "Rain likely",
                        }
                    ],
                    "alerts_error": None,
                },
                "South Lake Tahoe, California": {
                    "state": "CA",
                    "forecast": [],
                    "alerts_error": "NWS unavailable",
                },
            },
            "alerts": [],
        }
        script = generate_script(
            data,
            ["San Francisco, California", "South Lake Tahoe, California"],
            "California winter storm outlook",
        )
        self.assertEqual(script_word_count(script), 110)
        self.assertIn("warning status is unconfirmed for all locations", script)
        self.assertNotIn("no alert records were returned", script)

    def test_verified_alert_includes_severity_issue_and_expiration(self):
        data = {
            "locations": {
                "San Francisco, California": {
                    "state": "CA",
                    "forecast": [
                        {
                            "startTime": "2026-12-31T06:00:00-08:00",
                            "endTime": "2026-12-31T18:00:00-08:00",
                            "shortForecast": "Rain likely",
                        }
                    ],
                    "alerts_error": None,
                }
            },
            "alerts": [
                {
                    "verified_active": True,
                    "event": "Flood Warning",
                    "severity": "Severe",
                    "area": "San Francisco Bay Area",
                    "issued": "2026-12-30T12:00:00Z",
                    "expires": "2026-12-31T12:00:00Z",
                }
            ],
        }
        script = generate_script(
            data,
            ["San Francisco, California"],
            "California winter storm outlook",
        )
        self.assertEqual(script_word_count(script), 110)
        self.assertIn("verified active Severe Flood Warning", script)
        self.assertIn("Issued 2026-12-30T12:00:00Z", script)
        self.assertIn("expires 2026-12-31T12:00:00Z", script)


if __name__ == "__main__":
    unittest.main()
