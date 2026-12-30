from datetime import datetime, timezone
import sys
import types
import unittest

if "requests" not in sys.modules:
    try:
        import requests  # noqa: F401
    except ModuleNotFoundError:
        requests_stub = types.ModuleType("requests")

        class RequestException(Exception):
            pass

        requests_stub.RequestException = RequestException
        sys.modules["requests"] = requests_stub

from alerts import verify_alert


class AlertVerificationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
        self.properties = {
            "event": "Flood Warning",
            "areaDesc": "San Francisco Bay Area",
            "severity": "Severe",
            "status": "Actual",
            "messageType": "Alert",
            "sent": "2026-12-30T10:00:00Z",
            "expires": "2026-12-31T12:00:00Z",
        }

    def test_active_alert_requires_complete_current_official_metadata(self):
        result = verify_alert(self.properties, now=self.now)
        self.assertTrue(result["verified_active"])
        self.assertEqual(result["area"], "San Francisco Bay Area")
        self.assertEqual(result["severity"], "Severe")
        self.assertEqual(result["issued"], "2026-12-30T10:00:00Z")
        self.assertEqual(result["expires"], "2026-12-31T12:00:00Z")
        self.assertEqual(result["status"], "Actual")

    def test_expired_cancelled_or_incomplete_alert_is_not_verified_active(self):
        expired = dict(self.properties, expires="2026-12-30T11:00:00Z")
        cancelled = dict(self.properties, messageType="Cancel")
        incomplete = dict(self.properties, areaDesc=None)
        future_issue = dict(self.properties, sent="2026-12-30T13:00:00Z")
        for properties in (expired, cancelled, incomplete, future_issue):
            with self.subTest(properties=properties):
                result = verify_alert(properties, now=self.now)
                self.assertFalse(result["verified_active"])
                self.assertTrue(result["verification_notes"])


if __name__ == "__main__":
    unittest.main()
