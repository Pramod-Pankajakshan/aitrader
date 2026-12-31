"""
tests/test_v483.py — SimpleBot v4.8.3 tests

Change: Data-driven danger hours hot-reload from dip_windows.json
  - _load_danger_hours() recomputes danger hours from dip_windows.json
  - 1-hour TTL cache — no restart needed, picks up within 1 hour
  - Threshold: hour where >50% of candles across tokens are negative
  - Minimum 5 tokens must have data for a given hour to count
  - Falls back to {22, 5, 18} on missing/corrupt file
  - weekly_train.py refreshes dip_windows.json, bot picks up within 1h
  - time_risk_floor_penalty() uses _load_danger_hours() not hardcoded set
"""

import unittest
import json
import os
import time
import tempfile
import datetime


# ---------------------------------------------------------------------------
# Stub implementation mirroring v4.8.3 _load_danger_hours() logic
# (production code lives in simplebot.py — these stubs are tested in isolation)
# ---------------------------------------------------------------------------

FALLBACK_HOURS = {22, 5, 18}
MIN_TOKENS_FOR_HOUR = 5          # at least 5 tokens must have data at an hour
NEG_THRESHOLD = 0.50             # >50% negative candles → danger hour


def compute_danger_hours(dip_data: dict) -> set:
    """
    Given dip_windows dict {sym: {date: [{hour, open, close, ...}]}},
    return set of UTC hours where >50% of candles across >=5 tokens are negative.
    """
    from collections import defaultdict
    neg_count   = defaultdict(int)
    total_count = defaultdict(int)
    token_count = defaultdict(set)   # hour → set of syms that contributed

    for sym, dates in dip_data.items():
        for date_str, candles in dates.items():
            for c in candles:
                h = c["hour"]
                o, cl = c["open"], c["close"]
                if o == 0:
                    continue
                total_count[h] += 1
                token_count[h].add(sym)
                if cl < o:
                    neg_count[h] += 1

    danger = set()
    for h in range(24):
        if len(token_count[h]) < MIN_TOKENS_FOR_HOUR:
            continue
        if total_count[h] > 0 and neg_count[h] / total_count[h] > NEG_THRESHOLD:
            danger.add(h)
    return danger


_cache = {"hours": FALLBACK_HOURS, "loaded_at": 0.0, "file": None}


def _load_danger_hours(dip_file: str, now: float = None, ttl: int = 3600) -> set:
    """
    Return cached danger hours, refreshing from dip_file if TTL expired.
    Falls back to FALLBACK_HOURS on any error.
    """
    if now is None:
        now = time.time()

    # Cache hit
    if (now - _cache["loaded_at"] < ttl) and _cache["file"] == dip_file:
        return _cache["hours"]

    try:
        with open(dip_file) as f:
            data = json.load(f)
        hours = compute_danger_hours(data)
        _cache["hours"]     = hours if hours else FALLBACK_HOURS
        _cache["loaded_at"] = now
        _cache["file"]      = dip_file
    except Exception:
        _cache["hours"]     = FALLBACK_HOURS
        _cache["loaded_at"] = now
        _cache["file"]      = dip_file

    return _cache["hours"]


def _reset_cache():
    """Test helper — reset the module-level cache between tests."""
    _cache["hours"]     = FALLBACK_HOURS
    _cache["loaded_at"] = 0.0
    _cache["file"]      = None


def _make_dip_file(data: dict, dir_: str) -> str:
    path = os.path.join(dir_, "dip_windows.json")
    with open(path, "w") as f:
        json.dump(data, f)
    return path


def _make_candles(hour: int, neg_pct: float, n: int = 20) -> list:
    """Generate n synthetic candles at a given hour with neg_pct fraction negative."""
    candles = []
    for i in range(n):
        negative = i < int(n * neg_pct)
        o  = 1.0
        cl = 0.99 if negative else 1.01
        candles.append({"hour": hour, "open": o, "close": cl})
    return candles


def _make_multi_token_data(hour: int, neg_pct: float, n_tokens: int) -> dict:
    """Build dip_data with n_tokens all having neg_pct negative candles at hour."""
    data = {}
    for i in range(n_tokens):
        sym = f"TOK{i}"
        data[sym] = {"2026-08-01": _make_candles(hour, neg_pct)}
    return data


# ---------------------------------------------------------------------------
# Test suite
# ---------------------------------------------------------------------------

class TestComputeDangerHours(unittest.TestCase):
    """Tests for compute_danger_hours() — the pure analysis function."""

    def setUp(self):
        _reset_cache()

    # TC-1: Hour with >50% negative candles across >=5 tokens → flagged as danger
    def test_tc1_clear_danger_hour_flagged(self):
        data = _make_multi_token_data(hour=22, neg_pct=0.70, n_tokens=10)
        hours = compute_danger_hours(data)
        self.assertIn(22, hours, "22:00 with 70% negative candles across 10 tokens must be flagged")

    # TC-2: Hour with exactly 50% negative → NOT flagged (threshold is strictly >50%)
    def test_tc2_exactly_50pct_not_flagged(self):
        data = _make_multi_token_data(hour=5, neg_pct=0.50, n_tokens=10)
        hours = compute_danger_hours(data)
        self.assertNotIn(5, hours, "Exactly 50% negative must NOT be flagged — threshold is >50%")

    # TC-3: Hour with >50% negative but fewer than 5 tokens → excluded (insufficient data)
    def test_tc3_too_few_tokens_excluded(self):
        data = _make_multi_token_data(hour=18, neg_pct=0.80, n_tokens=4)
        hours = compute_danger_hours(data)
        self.assertNotIn(18, hours, "Hour with only 4 tokens should be excluded (min=5)")

    # TC-4: Hour with <50% negative candles → safe, not flagged
    def test_tc4_safe_hour_not_flagged(self):
        data = _make_multi_token_data(hour=10, neg_pct=0.30, n_tokens=10)
        hours = compute_danger_hours(data)
        self.assertNotIn(10, hours, "10:00 with 30% negative should be safe")

    # TC-5: New hour (23) appears in data → auto-included without code change
    def test_tc5_new_hour_23_detected(self):
        data = _make_multi_token_data(hour=23, neg_pct=0.65, n_tokens=8)
        hours = compute_danger_hours(data)
        self.assertIn(23, hours, "23:00 must be auto-detected when data supports it")

    # TC-6: Previously dangerous hour (22) no longer meets threshold → dropped
    def test_tc6_stale_danger_hour_dropped(self):
        # Only 3 tokens, neg_pct below threshold — 22 should NOT appear
        data = _make_multi_token_data(hour=22, neg_pct=0.40, n_tokens=10)
        hours = compute_danger_hours(data)
        self.assertNotIn(22, hours, "22:00 must be dropped when data no longer supports it")

    # TC-7: Multiple danger hours detected in single pass
    def test_tc7_multiple_hours_detected(self):
        # Each hour uses its own date to avoid dict-key collision when merging
        data = {}
        date_for_hour = {5: "2026-08-01", 18: "2026-08-02", 22: "2026-08-03"}
        for h in [5, 18, 22]:
            chunk = _make_multi_token_data(hour=h, neg_pct=0.70, n_tokens=8)
            for sym, _ in chunk.items():
                data.setdefault(sym, {})[date_for_hour[h]] = _make_candles(h, 0.70)
        hours = compute_danger_hours(data)
        for h in [5, 18, 22]:
            self.assertIn(h, hours, f"{h}:00 must be flagged when all three danger hours are present")


class TestLoadDangerHoursCache(unittest.TestCase):
    """Tests for _load_danger_hours() — the cache + file loader."""

    def setUp(self):
        _reset_cache()
        self.tmpdir = tempfile.mkdtemp()

    # TC-8: Missing file → returns fallback {22, 5, 18}
    def test_tc8_missing_file_returns_fallback(self):
        hours = _load_danger_hours("/nonexistent/dip_windows.json", now=time.time())
        self.assertEqual(hours, FALLBACK_HOURS, "Missing file must return fallback hours")

    # TC-9: Corrupt JSON → returns fallback
    def test_tc9_corrupt_json_returns_fallback(self):
        path = os.path.join(self.tmpdir, "dip_windows.json")
        with open(path, "w") as f:
            f.write("{ this is not valid json }")
        hours = _load_danger_hours(path, now=time.time())
        self.assertEqual(hours, FALLBACK_HOURS, "Corrupt JSON must return fallback hours")

    # TC-10: Cache hit within TTL — file not re-read (stale data preserved)
    def test_tc10_cache_hit_within_ttl(self):
        data = _make_multi_token_data(hour=22, neg_pct=0.70, n_tokens=8)
        path = _make_dip_file(data, self.tmpdir)
        now  = time.time()

        first  = _load_danger_hours(path, now=now)
        # Overwrite file with different data
        data2 = _make_multi_token_data(hour=10, neg_pct=0.70, n_tokens=8)
        with open(path, "w") as f:
            json.dump(data2, f)
        # Within TTL — should still see original result
        second = _load_danger_hours(path, now=now + 100)
        self.assertEqual(first, second, "Within TTL, cache must return stale data without re-reading file")

    # TC-11: Cache expires after TTL → re-reads updated file
    def test_tc11_cache_expires_and_reloads(self):
        data = _make_multi_token_data(hour=22, neg_pct=0.70, n_tokens=8)
        path = _make_dip_file(data, self.tmpdir)
        now  = time.time()

        _load_danger_hours(path, now=now)   # prime cache with 22

        # Overwrite with data that only supports 5
        data2 = _make_multi_token_data(hour=5, neg_pct=0.70, n_tokens=8)
        with open(path, "w") as f:
            json.dump(data2, f)

        # After TTL (3601s later) — must reload and see new hours
        fresh = _load_danger_hours(path, now=now + 3601)
        self.assertIn(5, fresh,  "After TTL, reloaded file must include new hour 5")
        self.assertNotIn(22, fresh, "After TTL, old hour 22 must be gone if data no longer supports it")

    # TC-12: Empty danger set from data → falls back to {22, 5, 18} (safety net)
    def test_tc12_empty_computed_set_falls_back(self):
        # All candles positive — compute_danger_hours returns empty set
        data = _make_multi_token_data(hour=10, neg_pct=0.10, n_tokens=8)
        path = _make_dip_file(data, self.tmpdir)
        hours = _load_danger_hours(path, now=time.time())
        self.assertEqual(hours, FALLBACK_HOURS,
                         "Empty computed set must fall back to {22,5,18} so bot never runs unguarded")


if __name__ == "__main__":
    unittest.main(verbosity=2)
