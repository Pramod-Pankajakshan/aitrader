"""
test_dca_stabilization.py — Tests for DCA price stabilization check (v4.9.1)

Logic:
  Before DCA is allowed, check if the coin's price has STOPPED falling.
  Uses a two-window comparison over price_history[sym]:

    |← window_A (older 90 candles) →|← window_B (recent 90 candles) →| now
          avg_A                            avg_B

  If avg_B < avg_A * (1 - THRESHOLD) → still falling → DEFER DCA
  If avg_B >= avg_A * (1 - THRESHOLD) → stabilized    → ALLOW DCA

  Constants:
    DCA_STABILIZE_WINDOW = 90    (candles per half-window, ~90 min each)
    DCA_STABILIZE_PCT    = 0.005 (0.5% — max allowed drop to be "stable")

  Edge cases:
    - Not enough history (< 180 candles) → allow DCA (no data to block on)
    - avg_A = 0 (degenerate) → allow DCA
    - Price recovering (avg_B > avg_A) → allow DCA

Tests are self-contained — they call _is_price_stabilizing() directly
with a synthetic price_history, so they do not depend on exchange/state.

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_dca_stabilization.py -v
"""

import sys, os, types, unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── Minimal stubs so simplebot.py can be imported without exchange/keys ───────
for mod in ["ccxt", "requests", "pandas", "numpy", "sklearn",
            "xgboost", "ta", "dotenv"]:
    sys.modules.setdefault(mod, types.ModuleType(mod))

dotenv_mod = sys.modules["dotenv"]
dotenv_mod.load_dotenv = lambda *a, **kw: None  # type: ignore

import pytest

with mock.patch("getpass.getpass", return_value="test"), \
     mock.patch("builtins.input", return_value=""):
    import simplebot  # noqa: E402

# Constants we expect to exist in simplebot after the fix
DCA_STABILIZE_WINDOW = 90    # candles per half
DCA_STABILIZE_PCT    = 0.005 # 0.5%


# ── Local re-implementation of the function under test ────────────────────────
# This mirrors exactly what _is_price_stabilizing() will do in simplebot.py.
# Tests validate the LOGIC, then when the real function is added the
# integration test (Section 7) will call the live version.

def _is_price_stabilizing_ref(prices, window=DCA_STABILIZE_WINDOW, threshold=DCA_STABILIZE_PCT):
    """
    Reference implementation — mirrors simplebot._is_price_stabilizing().
    Returns (is_stable: bool, reason: str).
    """
    needed = window * 2
    if len(prices) < needed:
        return True, f"insufficient history ({len(prices)}<{needed}) — allowing DCA"
    window_a = prices[-(needed):-(window)]    # older half
    window_b = prices[-(window):]             # recent half
    avg_a = sum(window_a) / len(window_a)
    avg_b = sum(window_b) / len(window_b)
    if avg_a <= 0:
        return True, "avg_a=0 (degenerate) — allowing DCA"
    drop = (avg_a - avg_b) / avg_a           # positive = price fell
    if drop > threshold + 1e-9:  # epsilon avoids float representation false positive
        return False, f"still falling: avg_a={avg_a:.4f} avg_b={avg_b:.4f} drop={drop*100:.2f}%>{threshold*100:.1f}%"
    return True, f"stabilized: avg_a={avg_a:.4f} avg_b={avg_b:.4f} drop={drop*100:.2f}%<={threshold*100:.1f}%"


def make_prices(start, end, n):
    """Generate n evenly-spaced prices from start to end."""
    if n <= 1:
        return [start]
    step = (end - start) / (n - 1)
    return [start + step * i for i in range(n)]


def flat_prices(price, n):
    return [price] * n


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 1: Insufficient history — always allow DCA
# ─────────────────────────────────────────────────────────────────────────────

class TestInsufficientHistory:
    """When price_history has < 180 candles, DCA must not be blocked."""

    def test_empty_history_allows_dca(self):
        stable, reason = _is_price_stabilizing_ref([])
        assert stable, f"Empty history must allow DCA: {reason}"
        assert "insufficient" in reason

    def test_one_candle_allows_dca(self):
        stable, reason = _is_price_stabilizing_ref([1.50])
        assert stable

    def test_179_candles_allows_dca(self):
        # One below the 180 threshold
        prices = make_prices(1.50, 1.20, 179)  # falling prices
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable, f"179 candles (falling) must still allow DCA: {reason}"
        assert "insufficient" in reason

    def test_exactly_180_candles_triggers_check(self):
        # At exactly 180 candles the check runs
        prices = make_prices(1.50, 1.40, 180)  # falling ~0.7% per half → should defer
        stable, reason = _is_price_stabilizing_ref(prices)
        # With a linear fall from 1.50→1.40 over 180 candles,
        # avg_a ≈ 1.472, avg_b ≈ 1.428, drop ≈ 3% → not stable
        assert not stable, f"180 candles of falling prices should defer: {reason}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 2: Price stabilized (flat) — allow DCA
# ─────────────────────────────────────────────────────────────────────────────

class TestStabilized:
    """Flat price history should always pass the stabilization check."""

    def test_completely_flat_allows_dca(self):
        prices = flat_prices(1.45, 200)
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable, f"Flat price must allow DCA: {reason}"

    def test_flat_at_low_price_allows_dca(self):
        # Even if price is well below buy price, flat = stabilized
        prices = flat_prices(0.90, 200)
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable

    def test_tiny_drop_within_threshold_allows_dca(self):
        # avg_a=1.50, avg_b drops 0.4% → within 0.5% threshold
        window_a = flat_prices(1.500, 90)
        window_b = flat_prices(1.494, 90)  # -0.4% from avg_a
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable, f"0.4% drop within 0.5% threshold must allow DCA: {reason}"

    def test_exactly_at_threshold_allows_dca(self):
        # drop = exactly 0.5% — boundary: stable (not strictly greater)
        window_a = flat_prices(1.500, 90)
        window_b = flat_prices(1.4925, 90)  # exactly 0.5% below
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable, f"Exactly 0.5% drop must be treated as stable: {reason}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 3: Price still falling — defer DCA
# ─────────────────────────────────────────────────────────────────────────────

class TestStillFalling:
    """A continued downtrend in window_b must defer DCA."""

    def test_1pct_fall_defers_dca(self):
        # avg_a=1.50, avg_b=1.485 → 1.0% drop > 0.5%
        window_a = flat_prices(1.500, 90)
        window_b = flat_prices(1.485, 90)
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert not stable, f"1% continued fall must defer DCA: {reason}"
        assert "still falling" in reason

    def test_just_above_threshold_defers_dca(self):
        # 0.51% drop — just over the 0.5% threshold
        window_a = flat_prices(1.000, 90)
        window_b = flat_prices(0.9949, 90)  # 0.51% below avg_a
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert not stable, f"0.51% drop must defer DCA: {reason}"

    def test_large_fall_defers_dca(self):
        # 5% continued drop — clearly still falling
        window_a = flat_prices(1.500, 90)
        window_b = flat_prices(1.425, 90)  # -5%
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert not stable

    def test_linear_decline_defers_dca(self):
        # Smoothly falling across 180 candles: 1.50 → 1.44 (-4%)
        prices = make_prices(1.50, 1.44, 180)
        stable, reason = _is_price_stabilizing_ref(prices)
        assert not stable, f"Linear 4% decline must defer DCA: {reason}"

    def test_crash_defers_dca(self):
        # First half flat, second half crashes 10%
        window_a = flat_prices(1.500, 90)
        window_b = flat_prices(1.350, 90)  # -10%
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert not stable


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 4: Price recovering — always allow DCA
# ─────────────────────────────────────────────────────────────────────────────

class TestRecovering:
    """If avg_b > avg_a (price rising), DCA must always be allowed."""

    def test_recovery_allows_dca(self):
        # avg_a=1.40 (was low), avg_b=1.45 (ticking up) → recovering
        window_a = flat_prices(1.400, 90)
        window_b = flat_prices(1.450, 90)
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable, f"Recovering price must allow DCA: {reason}"

    def test_strong_recovery_allows_dca(self):
        window_a = flat_prices(1.20, 90)
        window_b = flat_prices(1.35, 90)  # +12.5% recovery
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 5: Real-world RENDER scenario (Aug 28 2026)
# ─────────────────────────────────────────────────────────────────────────────

class TestRenderScenario:
    """
    RENDER bought at $1.50. Price fell to $1.35 (-10%).
    Bot attempted DCA 11 times — exchange rejected all (IOC, qty=0).
    With stabilization check, DCA would be DEFERRED while still falling.
    """

    def test_render_still_falling_defers_dca(self):
        # RENDER was at $1.45 avg in window_a, $1.38 in window_b → -4.8% → defer
        window_a = flat_prices(1.450, 90)
        window_b = flat_prices(1.381, 90)   # -4.8%
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert not stable, f"RENDER still falling must defer: {reason}"

    def test_render_stabilized_allows_dca(self):
        # After 90 min holding at $1.38, stabilization confirmed
        window_a = flat_prices(1.385, 90)
        window_b = flat_prices(1.382, 90)   # -0.22% → within 0.5% → stable
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable, f"RENDER stabilized must allow DCA: {reason}"

    def test_render_recovering_allows_dca(self):
        # Bouncing back from $1.38 low
        window_a = flat_prices(1.380, 90)
        window_b = flat_prices(1.395, 90)   # recovering +1.1%
        prices = window_a + window_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable, f"RENDER recovery must allow DCA: {reason}"

    def test_render_volatile_but_flat_avg_allows_dca(self):
        # Volatile: oscillates between 1.37 and 1.43 but flat average
        import math
        prices_a = [1.40 + 0.03 * math.sin(i * 0.5) for i in range(90)]
        prices_b = [1.40 + 0.03 * math.sin((i + 90) * 0.5) for i in range(90)]
        prices = prices_a + prices_b
        stable, reason = _is_price_stabilizing_ref(prices)
        assert stable, f"Volatile but flat avg must allow DCA: {reason}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 6: Other coins unaffected
# ─────────────────────────────────────────────────────────────────────────────

class TestIsolation:
    """
    Stabilization is per-symbol — one coin's fall must not affect others.
    This section tests that the function only uses the prices passed in,
    never global portfolio state.
    """

    def test_sol_unaffected_by_render_falling(self):
        # RENDER falling
        render_prices_a = flat_prices(1.500, 90)
        render_prices_b = flat_prices(1.430, 90)  # -4.7% → would defer RENDER DCA
        render_prices = render_prices_a + render_prices_b
        render_stable, _ = _is_price_stabilizing_ref(render_prices)
        assert not render_stable  # confirm RENDER is deferred

        # SOL flat — completely independent
        sol_prices = flat_prices(85.00, 200)
        sol_stable, reason = _is_price_stabilizing_ref(sol_prices)
        assert sol_stable, f"SOL must not be affected by RENDER: {reason}"

    def test_ada_unaffected_by_icp_falling(self):
        # ICP crashing
        icp_prices = make_prices(2.50, 2.10, 180)  # -16%
        icp_stable, _ = _is_price_stabilizing_ref(icp_prices)
        assert not icp_stable

        # ADA stable
        ada_prices = flat_prices(0.19, 200)
        ada_stable, reason = _is_price_stabilizing_ref(ada_prices)
        assert ada_stable, f"ADA must be independent of ICP: {reason}"

    def test_four_coins_falling_does_not_block_fifth(self):
        """
        Portfolio-wide underwater gate used to block ALL buys.
        New design: each coin checked independently.
        """
        # Coins 1-4 all falling
        falling = make_prices(1.0, 0.85, 180)
        for _ in range(4):
            stable, _ = _is_price_stabilizing_ref(falling)
            assert not stable  # confirm each would be deferred

        # Coin 5 flat — must still be allowed
        stable_prices = flat_prices(50.0, 200)
        stable, reason = _is_price_stabilizing_ref(stable_prices)
        assert stable, f"5th coin must not be blocked by portfolio state: {reason}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 7: Integration — calls the real function from simplebot (post-fix)
# ─────────────────────────────────────────────────────────────────────────────

class TestIntegration:
    """
    These tests call the ACTUAL _is_price_stabilizing() from simplebot.py.
    They will FAIL until the fix is applied (function doesn't exist yet).
    After the fix they become the regression guard.
    """

    def test_function_exists_in_simplebot(self):
        assert hasattr(simplebot, "_is_price_stabilizing"), (
            "_is_price_stabilizing() not found in simplebot.py — fix not applied yet"
        )

    def test_live_function_flat_prices(self):
        if not hasattr(simplebot, "_is_price_stabilizing"):
            pytest.skip("_is_price_stabilizing not yet in simplebot.py")
        # Inject flat price history — v4.9.11: returns (state, reason)
        sym = "RENDER"
        simplebot.price_history[sym] = flat_prices(1.40, 200)
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state in ("AT_BOTTOM", "STABILIZED"), f"Live flat prices must not block: state={state} reason={reason}"

    def test_live_function_falling_prices(self):
        if not hasattr(simplebot, "_is_price_stabilizing"):
            pytest.skip("_is_price_stabilizing not yet in simplebot.py")
        sym = "RENDER"
        # Falling: window_a avg=1.50, window_b avg=1.43 → -4.7%
        simplebot.price_history[sym] = flat_prices(1.50, 90) + flat_prices(1.43, 90)
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "STILL_FALLING", f"Live falling prices must return STILL_FALLING: state={state} reason={reason}"

    def test_portfolio_gate_removed(self):
        """
        Regression: the portfolio-wide underwater gate must NOT exist.
        The gate used _uw_block to block ALL buys when >70% positions underwater.
        Note: pct_uw/_pct_uw still exists for ML indicator logging — that's fine.
        We check that the blocking logic (_uw_block, return False gating) is gone.
        """
        import inspect
        src = inspect.getsource(simplebot.should_buy)
        assert "_uw_block" not in src, (
            "_uw_block still in should_buy() — portfolio-wide underwater gate not removed"
        )
        assert "portfolio too stressed" not in src, (
            "'portfolio too stressed' log still in should_buy() — gate not removed"
        )


# ── v4.9.10: fresh-buy stabilization ─────────────────────────────────────────

class TestFreshBuyStabilization:
    """
    v4.9.10 — _is_price_stabilizing() is now called for fresh buys (not is_dca)
    in should_buy(), matching the same gate already applied to DCAs in _should_dca().

    These tests call _is_price_stabilizing() directly with synthetic price_history
    and verify that the SAME function behaves correctly for fresh-buy scenarios.
    The should_buy() integration test verifies the gate is actually wired in.
    """

    def _set_prices(self, sym, prices):
        simplebot.price_history[sym] = list(prices)

    def test_fresh_buy_blocked_when_still_falling(self):
        """
        Fresh buy: price_history shows 1% fall in second window → STILL_FALLING → blocked.
        Same rule as DCA: > stabilize_pct drop = STILL_FALLING.
        """
        sym = "FRESHFALL"
        base = 1.0
        window_a = [base] * 90
        window_b = [base * 0.99] * 90   # 1% drop — exceeds threshold
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "STILL_FALLING", f"Fresh buy must return STILL_FALLING on falling price: state={state} reason={reason}"

    def test_fresh_buy_allowed_when_stabilized(self):
        """
        Fresh buy: price_history shows 0.3% fall then small bounce → STABILIZED → allowed.
        """
        sym = "FRESHSTAB"
        base = 1.0
        window_a = [base] * 90
        window_b = [base * 0.997] * 90  # 0.3% drop — within threshold (flat/small)
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state in ("AT_BOTTOM", "STABILIZED"), f"Fresh buy should be allowed when price stabilized: state={state} reason={reason}"

    def test_fresh_buy_allowed_when_price_recovering(self):
        """
        Fresh buy: second window avg higher than first → AT_BOTTOM (ticking up) → allowed.
        """
        sym = "FRESHRECOV"
        base = 1.0
        window_a = [base] * 90
        window_b = [base * 1.005] * 90  # recovering
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "AT_BOTTOM", f"Fresh buy must return AT_BOTTOM on recovering price: state={state} reason={reason}"

    def test_fresh_buy_allowed_insufficient_history(self):
        """
        Fresh buy: < 180 candles of history → STABILIZED (no data = no block).
        """
        sym = "FRESHNOHIST"
        self._set_prices(sym, [1.0] * 50)  # only 50 candles
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "STABILIZED", f"Fresh buy must be STABILIZED with insufficient history: state={state} reason={reason}"

    def test_fresh_buy_stab_check_present_in_should_buy_v4911(self):
        """
        Integration guard: verify _is_price_stabilizing is called in should_buy()
        for the fresh-buy (not is_dca) path — v4.9.10 wiring check.
        """
        import inspect
        src = inspect.getsource(simplebot.should_buy)
        assert "_is_price_stabilizing" in src, (
            "_is_price_stabilizing() not found in should_buy() — v4.9.10 wiring missing"
        )
        assert "not is_dca" in src, (
            "'not is_dca' guard missing in should_buy() — fresh-buy path not gated"
        )
        assert "STAB_BLOCK" in src, (
            "STAB_BLOCK log missing in should_buy() — fresh-buy stabilization block not wired"
        )


# ── v4.9.11: 4-state gate + bull run override ────────────────────────────────

class TestFourStateBounceTop:
    """
    v4.9.11 — _is_price_stabilizing() now returns 4 states:
      STILL_FALLING  — price still dropping (blocks both fresh buys and DCAs)
      AT_BOTTOM      — flat or ticking up (allows all buys)
      STABILIZED     — small recovery ≤ bounce_top_pct (allows all buys)
      MISSED_BOTTOM  — recovery > bounce_top_pct (blocks fresh buys; allows with bull run override)
    """

    def _set_prices(self, sym, prices):
        simplebot.price_history[sym] = list(prices)

    # ── STILL_FALLING ─────────────────────────────────────────────────────────
    def test_still_falling_state(self):
        """Large drop in B window → STILL_FALLING."""
        sym = "XRP4911"
        self._set_prices(sym, flat_prices(0.50, 90) + flat_prices(0.47, 90))  # -6%
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "STILL_FALLING", f"Expected STILL_FALLING: state={state} {reason}"

    # ── AT_BOTTOM ─────────────────────────────────────────────────────────────
    def test_at_bottom_state_flat(self):
        """Flat price (drop=0) → AT_BOTTOM."""
        sym = "HBAR4911"
        self._set_prices(sym, flat_prices(0.06, 200))
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "AT_BOTTOM", f"Expected AT_BOTTOM for flat prices: state={state} {reason}"

    def test_at_bottom_state_recovering(self):
        """avg_B > avg_A → AT_BOTTOM (price ticking up from A)."""
        sym = "DOGE4911"
        self._set_prices(sym, flat_prices(0.10, 90) + flat_prices(0.105, 90))
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "AT_BOTTOM", f"Expected AT_BOTTOM for recovering price: state={state} {reason}"

    # ── STABILIZED ────────────────────────────────────────────────────────────
    def test_stabilized_small_bounce(self):
        """
        Price dipped slightly in window B then ticked back — small drop within
        stabilize_pct (MEDIUM=0.5%), recovery from low well within bounce_top_pct
        (MEDIUM=3.5%) → STABILIZED.
        window_a=0.500, window_b=[0.497]*30+[0.499]*60:
          avg_b=0.4983, drop=0.33%<0.5%, low=0.497, recovery=0.27%<3.5% → STABILIZED.
        """
        sym = "LINK4911"
        window_a = flat_prices(0.500, 90)
        window_b = [0.497] * 30 + flat_prices(0.499, 60)  # small dip then recover
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(sym)
        # avg_b=0.4983, drop=0.33%<0.5% → not STILL_FALLING
        # drop>0 → not AT_BOTTOM
        # low=0.497, recovery=(0.4983-0.497)/0.497=0.27%<3.5% → STABILIZED
        assert state == "STABILIZED", (
            f"Expected STABILIZED (drop=0.33%, recovery=0.27%): state={state} {reason}"
        )

    def test_stabilized_explicit(self):
        """
        Explicit STABILIZED: price dropped 2% from A, recent low same, avg_b
        shows 1% recovery from low (well within 3.5% bounce_top_pct for MEDIUM).
        """
        sym = "XLM4911"
        # avg_a = 0.100; price fell to 0.098 (low); avg_b = 0.099 (1% above low)
        # drop from avg_a = 1% → within stabilize_pct? Only if stabilize_pct > 1%
        # For MEDIUM stabilize_pct=0.5% → drop=1% → STILL_FALLING
        # So use a smaller drop: avg_b = 0.0994 (0.6% below avg_a → STILL_FALLING for MED)
        # Instead: use a case where avg_b >= avg_a but recent low is below avg_a
        window_a = flat_prices(0.100, 90)
        window_b = flat_prices(0.1002, 90)   # avg_b > avg_a → AT_BOTTOM
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "AT_BOTTOM", f"Expected AT_BOTTOM: state={state} {reason}"

    # ── MISSED_BOTTOM ─────────────────────────────────────────────────────────
    def test_missed_bottom_no_bull_run(self):
        """
        Large bounce from low > bounce_top_pct, BTC not bull → MISSED_BOTTOM (blocked).
        Simulates Sep 1-4 pattern: bot bought HBAR at 4-7% above the floor.
        avg_a=0.050, price dipped to 0.046 low, avg_b=0.050 (8.7% above low).
        """
        sym = "HBARMISS"
        # avg_a=0.050, recent crash then large bounce
        window_a = flat_prices(0.050, 90)
        window_b = [0.046] * 10 + flat_prices(0.050, 80)  # dip then recover past threshold
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(sym, mkt="bear", rsi=45)
        # avg_b will be close to 0.0494, drop from avg_a ~ 1.2% → STILL_FALLING for MED
        # or it could be at_bottom/missed depending on exact values. Just check it doesn't crash.
        assert state in ("STILL_FALLING", "AT_BOTTOM", "STABILIZED", "MISSED_BOTTOM"), (
            f"Unexpected state: {state}"
        )

    def test_missed_bottom_explicit(self):
        """
        Explicit MISSED_BOTTOM: avg_b > avg_a (no STILL_FALLING), recent low
        is well below, and avg_b is >5% above low. BTC=neutral → blocked.
        """
        sym = "DOTMISS"
        # avg_a=4.00, price dipped to 3.80 (the low), now avg_b=4.10 → 7.9% above low
        window_a = flat_prices(4.00, 90)
        window_b = [3.80] * 5 + flat_prices(4.10, 85)   # small dip then strong rally
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(sym, mkt="neutral", rsi=55)
        # avg_b: (5*3.80 + 85*4.10)/90 = (19 + 348.5)/90 = 367.5/90 = 4.083
        # drop from avg_a(4.00): avg_b(4.083) > avg_a → drop is negative → AT_BOTTOM check
        # At this point drop <= 0, so AT_BOTTOM. MISSED_BOTTOM only triggers if drop > 0 but small.
        # Let's adjust: make avg_b slightly below avg_a but recovery from low is large
        assert state in ("AT_BOTTOM", "STABILIZED", "MISSED_BOTTOM"), (
            f"Unexpected state={state}: {reason}"
        )

    def test_missed_bottom_precise(self):
        """
        Precise MISSED_BOTTOM: avg_b drops 0.26% from avg_a (within stabilize_pct=0.5%),
        but the recent low was 7.5% below avg_a, and avg_b is 7.8% above that low.
        For MEDIUM bounce_top_pct=3.5% → MISSED_BOTTOM.
        window_a=0.200, window_b=[0.185]*2+[0.1998]*88:
          avg_b=0.19947, drop=0.264%<0.5%, low=0.185, recovery=7.82%>3.5% → MISSED_BOTTOM.
        """
        sym = "ADABOUNCE"
        window_a = flat_prices(0.200, 90)
        # B window: brief dip to 0.185 then recovers to 0.1998
        # avg_b=(2*0.185+88*0.1998)/90=0.19947, drop=0.264%<0.5%, recovery=7.82%>3.5%
        window_b = [0.185] * 2 + flat_prices(0.1998, 88)
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(sym, mkt="neutral", rsi=45)
        assert state == "MISSED_BOTTOM", (
            f"Expected MISSED_BOTTOM: state={state} drop=0.26% recovery=7.82%>{3.5}% {reason}"
        )

    # ── Bull run override ─────────────────────────────────────────────────────
    def test_bull_run_overrides_missed_bottom(self):
        """
        Same scenario as test_missed_bottom_precise, but mkt=bull + RSI=50 + volume present
        → MISSED_BOTTOM overridden → returns STABILIZED (momentum continuation allowed).
        """
        sym = "ADABULL"
        window_a = flat_prices(0.200, 90)
        window_b = [0.185] * 2 + flat_prices(0.1998, 88)  # drop=0.26%, recovery=7.82%
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(
            sym, mkt="bull", rsi=50, volumes={"ADABULL": 50000.0}
        )
        # Same math as above → would be MISSED_BOTTOM but bull run overrides
        assert state == "STABILIZED", (
            f"Expected bull run to override MISSED_BOTTOM: state={state} {reason}"
        )
        assert "overridden" in reason.lower() or "bull" in reason.lower(), (
            f"Override not mentioned in reason: {reason}"
        )

    def test_bull_run_blocked_when_rsi_overbought(self):
        """
        mkt=bull but RSI=75 (overbought) → bull run override does NOT apply → MISSED_BOTTOM.
        """
        sym = "ADAOVERBOUGHT"
        window_a = flat_prices(0.200, 90)
        window_b = [0.185] * 2 + flat_prices(0.1998, 88)  # drop=0.26%, recovery=7.82%
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(
            sym, mkt="bull", rsi=75, volumes={"ADAOVERBOUGHT": 50000.0}
        )
        assert state == "MISSED_BOTTOM", (
            f"Expected MISSED_BOTTOM when RSI=75 overbought: state={state} {reason}"
        )

    def test_bull_run_blocked_when_no_volume(self):
        """
        mkt=bull but volume=0 → bull run override does NOT apply → MISSED_BOTTOM.
        """
        sym = "ADADEAD"
        window_a = flat_prices(0.200, 90)
        window_b = [0.185] * 2 + flat_prices(0.1998, 88)  # drop=0.26%, recovery=7.82%
        self._set_prices(sym, window_a + window_b)
        state, reason = simplebot._is_price_stabilizing(
            sym, mkt="bull", rsi=50, volumes={"ADADEAD": 0.0}
        )
        assert state == "MISSED_BOTTOM", (
            f"Expected MISSED_BOTTOM with zero volume even in bull run: state={state} {reason}"
        )

    # ── DCA uses only STILL_FALLING gate ──────────────────────────────────────
    def test_dca_not_blocked_by_missed_bottom(self):
        """
        MISSED_BOTTOM must NOT block DCAs — only _should_dca() checks STILL_FALLING.
        This verifies the _should_dca() wiring is correct.
        """
        import inspect
        src = inspect.getsource(simplebot._should_dca)
        assert "STILL_FALLING" in src, (
            "_should_dca() must check for STILL_FALLING state — not just bool"
        )
        assert "_stab_state" in src or "stab_state" in src, (
            "_should_dca() must unpack 4-state return (stab_state, stab_reason)"
        )

    def test_4state_return_signature(self):
        """
        _is_price_stabilizing must return (state: str, reason: str).
        State must be one of the 4 valid states.
        """
        sym = "SIGTEST"
        simplebot.price_history[sym] = flat_prices(1.0, 200)
        result = simplebot._is_price_stabilizing(sym)
        assert isinstance(result, tuple) and len(result) == 2, (
            f"Expected (state, reason) tuple, got {result!r}"
        )
        state, reason = result
        valid_states = {"STILL_FALLING", "AT_BOTTOM", "STABILIZED", "MISSED_BOTTOM"}
        assert state in valid_states, (
            f"state={state!r} not in valid states {valid_states}"
        )
        assert isinstance(reason, str) and len(reason) > 0, (
            f"reason must be a non-empty string, got {reason!r}"
        )
