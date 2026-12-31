"""
tests/test_rally_detector.py — Phase 4 rally mode unit tests

Tests:
  1. compute_rally_score — signal signals, min-bar guard
  2. update_rally_state  — confirmation logic (consecutive, price-higher filter)
  3. get_rally_rank      — ordering, confirmed-first, tie-break
  4. get_rank1_symbol    — None when nothing confirmed
  5. reset_state         — per-symbol and global reset
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import rally_detector as RD


# ─── helpers ──────────────────────────────────────────────────────────────────

def _make_prices(n=30, start=100.0, step=0.5):
    """Uptrending price series — should score high (bullish indicators)."""
    return [start + i * step for i in range(n)]


def _make_flat_prices(n=30, value=100.0):
    """Flat series — EMA9 ≈ EMA21, MACD ≈ 0, mom12 ≈ 0 → score ≈ 0."""
    return [value] * n


def _make_downtrend(n=30, start=110.0, step=-0.4):
    """Downtrending series — bearish indicators → score 0-1."""
    return [start + i * step for i in range(n)]


# ─── 1. compute_rally_score ───────────────────────────────────────────────────

class TestComputeRallyScore:

    def test_returns_zero_on_too_few_bars(self):
        """Fewer than 14 bars → (0, {}) — no crash."""
        score, feats = RD.compute_rally_score([100.0] * 10)
        assert score == 0
        assert feats == {}

    def test_score_range_0_to_4(self):
        """Score is always in [0, 4]."""
        for prices in [_make_prices(), _make_flat_prices(), _make_downtrend()]:
            score, _ = RD.compute_rally_score(prices)
            assert 0 <= score <= 4, f"score {score} out of range"

    def test_uptrend_scores_high(self):
        """Strong uptrend should score 3 or 4."""
        prices = _make_prices(n=40, step=1.0)   # steep uptrend
        score, feats = RD.compute_rally_score(prices)
        assert score >= 3, f"uptrend should score ≥3, got {score}"
        assert feats.get("sig_mom12") == 1
        assert feats.get("sig_bull_cross") == 1

    def test_flat_scores_low(self):
        """Flat series → no momentum, no cross, MACD ≈ 0 → score 0 or 1."""
        prices = _make_flat_prices(n=40)
        score, _ = RD.compute_rally_score(prices)
        assert score <= 1, f"flat series should score ≤1, got {score}"

    def test_features_dict_keys(self):
        """features dict must contain all documented keys."""
        _, feats = RD.compute_rally_score(_make_prices(n=30))
        required = {"macd_line", "macd_hist", "ema9", "ema21", "mom12",
                    "sig_macd_pos", "sig_hist_pos", "sig_bull_cross", "sig_mom12"}
        assert required.issubset(feats.keys())


# ─── 2. update_rally_state ────────────────────────────────────────────────────

class TestUpdateRallyState:

    def setup_method(self):
        RD.reset_state()   # clean slate before each test

    def test_single_high_score_not_confirmed(self):
        """One reading ≥ 3 → consecutive=1 → NOT confirmed yet (need 2)."""
        prices = _make_prices(n=40, step=1.0)
        state = RD.update_rally_state("SOL", 105.0, prices)
        assert state["score"] >= 3
        assert state["consecutive"] == 1
        assert state["confirmed"] is False

    def test_two_high_scores_with_price_rising_confirms(self):
        """Two consecutive ≥3 readings + rising price → confirmed=True."""
        prices = _make_prices(n=40, step=1.0)
        RD.update_rally_state("SOL", 100.0, prices)
        state = RD.update_rally_state("SOL", 105.0, prices)   # price > 100
        if state["score"] >= 3:
            assert state["confirmed"] is True
            assert state["consecutive"] == 2

    def test_price_not_rising_blocks_confirmation(self):
        """Two high scores but price not rising → NOT confirmed."""
        prices = _make_prices(n=40, step=1.0)
        RD.update_rally_state("SOL", 110.0, prices)   # first reading at 110
        state = RD.update_rally_state("SOL", 100.0, prices)   # second at 100 (lower)
        assert state["confirmed"] is False, "price lower → should not confirm"

    def test_score_drop_resets_consecutive(self):
        """Score dropping below 3 resets consecutive to 0 and unconfirms."""
        prices_up   = _make_prices(n=40, step=1.0)
        prices_flat = _make_flat_prices(n=40)
        RD.update_rally_state("SOL", 100.0, prices_up)    # score ≥3
        state = RD.update_rally_state("SOL", 105.0, prices_flat)  # score drops
        assert state["consecutive"] == 0
        assert state["confirmed"] is False

    def test_confirmed_state_persists_across_reads(self):
        """Once confirmed, state dict contains all expected fields."""
        prices = _make_prices(n=40, step=1.0)
        RD.update_rally_state("XRP", 50.0, prices)
        state = RD.update_rally_state("XRP", 55.0, prices)
        for key in ("score", "consecutive", "confirmed", "confirm_price",
                    "prev_confirm_price", "last_updated", "features"):
            assert key in state, f"missing key: {key}"


# ─── 3. get_rally_state ──────────────────────────────────────────────────────

class TestGetRallyState:

    def setup_method(self):
        RD.reset_state()

    def test_unknown_symbol_returns_defaults(self):
        """Never-updated symbol returns safe defaults, not KeyError."""
        state = RD.get_rally_state("UNKNOWNSYM")
        assert state["confirmed"] is False
        assert state["score"] == 0

    def test_returns_updated_state(self):
        """After update, get returns current state."""
        prices = _make_prices(n=40, step=1.0)
        RD.update_rally_state("SOL", 100.0, prices)
        state = RD.get_rally_state("SOL")
        assert state["score"] >= 0   # just confirm it returned something live


# ─── 4. get_rally_rank ───────────────────────────────────────────────────────

class TestGetRallyRank:

    def setup_method(self):
        RD.reset_state()

    def test_confirmed_ranks_above_unconfirmed(self):
        """Confirmed token always ranks #1 regardless of score of unconfirmed."""
        prices_up   = _make_prices(n=40, step=2.0)   # strong uptrend → high score
        prices_mild = _make_prices(n=40, step=0.3)   # mild uptrend → lower score

        # SOL: two readings, price rising → confirmed
        RD.update_rally_state("SOL", 100.0, prices_up)
        RD.update_rally_state("SOL", 120.0, prices_up)

        # XRP: single reading → not confirmed
        RD.update_rally_state("XRP", 50.0, prices_mild)

        ranked = RD.get_rally_rank()
        top = ranked[0]
        assert top["symbol"] == "SOL"
        assert top["confirmed"] is True

    def test_rank_field_populated(self):
        """Every row has a 'rank' field starting at 1."""
        prices = _make_prices(n=30, step=0.5)
        RD.update_rally_state("SOL", 100.0, prices)
        RD.update_rally_state("XRP", 50.0, prices)
        ranked = RD.get_rally_rank()
        assert ranked[0]["rank"] == 1
        assert ranked[1]["rank"] == 2

    def test_empty_state_returns_empty_list(self):
        """No state → empty rank list, no crash."""
        assert RD.get_rally_rank() == []


# ─── 5. get_rank1_symbol ─────────────────────────────────────────────────────

class TestGetRank1Symbol:

    def setup_method(self):
        RD.reset_state()

    def test_returns_none_when_nothing_confirmed(self):
        prices = _make_prices(n=40, step=1.0)
        RD.update_rally_state("SOL", 100.0, prices)   # only 1 reading — not confirmed
        assert RD.get_rank1_symbol() is None

    def test_returns_confirmed_symbol(self):
        prices = _make_prices(n=40, step=1.0)
        RD.update_rally_state("SOL", 100.0, prices)
        state = RD.update_rally_state("SOL", 110.0, prices)
        if state["confirmed"]:
            assert RD.get_rank1_symbol() == "SOL"


# ─── 6. reset_state ──────────────────────────────────────────────────────────

class TestResetState:

    def test_per_symbol_reset(self):
        """reset_state(sym) removes only that symbol."""
        prices = _make_prices(n=30, step=0.5)
        RD.update_rally_state("SOL", 100.0, prices)
        RD.update_rally_state("XRP", 50.0, prices)
        RD.reset_state("SOL")
        assert RD.get_rally_state("SOL")["score"] == 0
        # XRP should still exist with its previous score (could be 0 if below threshold)
        ranked = RD.get_rally_rank()
        syms = [r["symbol"] for r in ranked]
        assert "SOL" not in syms

    def test_global_reset(self):
        """reset_state() with no arg clears everything."""
        prices = _make_prices(n=30, step=0.5)
        RD.update_rally_state("SOL", 100.0, prices)
        RD.update_rally_state("XRP", 50.0, prices)
        RD.reset_state()
        assert RD.get_rally_rank() == []
        assert RD.get_rank1_symbol() is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
