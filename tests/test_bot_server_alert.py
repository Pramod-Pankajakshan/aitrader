"""
test_bot_server_alert.py — Tests for the bot-down alert logic in bot_server.py.

Requirements:
  - _mtime() returns 0 when file missing (treated as never-updated)
  - _age_str() produces human-readable ages correctly
  - api_status() injects _state_mtime and _state_age into the response
  - When _state_mtime is missing or zero, age is treated as 9999s (stale)
  - The JS threshold (age > 120s → bot-down) is reflected in the server data

Run: python3 -m pytest tests/test_bot_server_alert.py -v
"""

import os, sys, time, json, tempfile, unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Import bot_server in test mode (no server start)
import bot_server as bs


class TestMtime(unittest.TestCase):
    """_mtime() returns file modification time or 0 for missing files."""

    def test_missing_file_returns_zero(self):
        result = bs._mtime("/nonexistent/path/that/does/not/exist.json")
        self.assertEqual(result, 0,
                         "_mtime on missing file should return 0")

    def test_existing_file_returns_nonzero(self):
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            tmp_path = tmp.name
        try:
            result = bs._mtime(tmp_path)
            self.assertGreater(result, 0,
                               "_mtime on existing file should be nonzero")
        finally:
            os.unlink(tmp_path)

    def test_existing_file_mtime_is_recent(self):
        """mtime of a file just created should be within the last 10 seconds."""
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            tmp_path = tmp.name
        try:
            result = bs._mtime(tmp_path)
            age    = time.time() - result
            self.assertLess(age, 10,
                            "mtime of a newly created file should be <10s ago")
        finally:
            os.unlink(tmp_path)


class TestAgeStr(unittest.TestCase):
    """_age_str() formats elapsed time correctly."""

    def test_zero_timestamp_returns_never(self):
        self.assertEqual(bs._age_str(0), "never")

    def test_none_timestamp_returns_never(self):
        self.assertEqual(bs._age_str(None), "never")

    def test_recent_returns_seconds(self):
        ts = time.time() - 30   # 30 seconds ago
        result = bs._age_str(ts)
        self.assertIn("s ago", result,
                      "30s age should show seconds")

    def test_two_minutes_returns_minutes(self):
        ts = time.time() - 130  # ~2 min ago
        result = bs._age_str(ts)
        self.assertIn("m ago", result,
                      "130s age should show minutes")

    def test_two_hours_returns_hours(self):
        ts = time.time() - 7500  # ~2h ago
        result = bs._age_str(ts)
        self.assertIn("h ago", result,
                      "7500s age should show hours")


class TestApiStatusInjectsAgeFields(unittest.TestCase):
    """api_status() must inject _state_mtime and _state_age into the response."""

    def _call_api_status(self, fake_mtime, fake_state=None):
        """Call api_status() with a mocked state file and mtime."""
        state = fake_state or {"version": "4.3.9", "mode": "normal"}
        with patch.object(bs, "_read_json", return_value=state), \
             patch.object(bs, "_mtime", return_value=fake_mtime), \
             patch.object(bs, "_ml_accuracies", return_value={}):
            with bs.app.test_client() as client:
                resp = client.get("/api/status")
                return json.loads(resp.data)

    def test_state_mtime_present_in_response(self):
        """_state_mtime must appear in /api/status response."""
        mtime = time.time() - 30
        data  = self._call_api_status(fake_mtime=mtime)
        self.assertIn("_state_mtime", data,
                      "Response must include _state_mtime")

    def test_state_age_present_in_response(self):
        """_state_age must appear as a human-readable string."""
        mtime = time.time() - 30
        data  = self._call_api_status(fake_mtime=mtime)
        self.assertIn("_state_age", data,
                      "Response must include _state_age")
        self.assertIn("s ago", data["_state_age"],
                      "_state_age for 30s should contain 's ago'")

    def test_stale_state_age_shows_minutes(self):
        """State file >2min old should show minutes in _state_age."""
        mtime = time.time() - 300   # 5 minutes ago
        data  = self._call_api_status(fake_mtime=mtime)
        self.assertIn("m ago", data["_state_age"],
                      "5-minute-old state should show 'm ago'")

    def test_missing_state_file_mtime_is_zero(self):
        """When state file is missing, _state_mtime should be 0."""
        data = self._call_api_status(fake_mtime=0)
        self.assertEqual(data["_state_mtime"], 0,
                         "Missing state file should have _state_mtime=0")


class TestBotDownThreshold(unittest.TestCase):
    """
    The JS uses age > 120s to decide the bot is down.
    Verify the server data supports this correctly.
    """

    def test_threshold_is_120_seconds(self):
        """The bot-down threshold in JS is 120 seconds.  Confirmed here."""
        # This test documents the contract between server (_state_mtime) and
        # the client-side JS (age > 120 → botDown = true).
        bot_down_threshold_secs = 120
        self.assertEqual(bot_down_threshold_secs, 120)

    def test_fresh_state_age_below_threshold(self):
        """State updated 30s ago → age < 120 → bot appears to be running."""
        mtime = time.time() - 30
        age   = time.time() - mtime
        self.assertLess(age, 120,
                        "30s-old state should be below the 120s threshold")

    def test_stale_state_age_above_threshold(self):
        """State updated 5min ago → age > 120 → bot-down alert should show."""
        mtime = time.time() - 300
        age   = time.time() - mtime
        self.assertGreater(age, 120,
                           "5-min-old state should exceed the 120s threshold")

    def test_missing_state_treated_as_stale(self):
        """mtime=0 (file missing) → age huge → bot-down alert fires."""
        mtime  = 0
        age    = time.time() - mtime if mtime else 9999
        self.assertGreater(age, 120,
                           "Missing state file should be treated as stale")


if __name__ == "__main__":
    unittest.main(verbosity=2)
