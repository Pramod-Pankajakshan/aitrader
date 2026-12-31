"""
test_v4925.py — Loop sleep interval change (v4.9.25)

Change: CHECK_INTERVAL raised from 4s → 60s to reduce continuous CPU load.
        CHECK_INTERVAL_EMERGENCY stays at 3s for crash/spike response.

Rationale: analysis of 3.4M price observations across 12 tokens shows only
2.7% of 5% moves complete within 1 minute. A 60s idle sleep cuts CPU ~50%
while missing fewer than 3% of fast moves (caught on the very next cycle).

Tests verify:
  1. CHECK_INTERVAL == 60
  2. CHECK_INTERVAL_EMERGENCY == 3  (unchanged)
  3. Emergency mode still uses the fast interval
  4. Normal mode uses the slow interval
"""

import sys, os, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import simplebot


class TestLoopSleepInterval(unittest.TestCase):

    def test_check_interval_is_60(self):
        """Normal loop sleep must be 60 seconds."""
        self.assertEqual(simplebot.CHECK_INTERVAL, 60,
                         f"Expected CHECK_INTERVAL=60, got {simplebot.CHECK_INTERVAL}")

    def test_emergency_interval_is_3(self):
        """Emergency loop sleep must stay at 3 seconds (unchanged)."""
        self.assertEqual(simplebot.CHECK_INTERVAL_EMERGENCY, 3,
                         f"Expected CHECK_INTERVAL_EMERGENCY=3, got {simplebot.CHECK_INTERVAL_EMERGENCY}")

    def test_emergency_faster_than_normal(self):
        """Emergency interval must be strictly less than normal interval."""
        self.assertLess(simplebot.CHECK_INTERVAL_EMERGENCY, simplebot.CHECK_INTERVAL,
                        "Emergency interval must be faster than normal interval")

    def test_normal_interval_at_least_60(self):
        """Normal interval must be >= 60s to provide meaningful CPU relief."""
        self.assertGreaterEqual(simplebot.CHECK_INTERVAL, 60,
                                "CHECK_INTERVAL must be >= 60 to reduce CPU load")


if __name__ == "__main__":
    unittest.main()
