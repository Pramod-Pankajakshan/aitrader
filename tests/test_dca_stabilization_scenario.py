"""
test_dca_stabilization_scenario.py — Concrete timeline scenario tests (v4.9.1)

This file walks through a realistic minute-by-minute RENDER DCA scenario
to verify the stabilization logic behaves correctly at each point in time.

The scenario:
  09:00  RENDER bought @ $1.500
  10:30  Price at $1.455 — 3% drop threshold hit, DCA gate opens
         → Bot checks stabilization: price STILL FALLING → DEFERRED
  11:30  Price flattens around $1.448–$1.451
         → Bot checks stabilization: STABILIZED → DCA allowed

The two-window check:
  Window A = candles from 3h ago to 1.5h ago  (older 90 min)
  Window B = candles from 1.5h ago to now     (recent 90 min)
  If avg_B dropped > 0.5% from avg_A → still falling → defer
  If avg_B within 0.5% of avg_A    → stabilized     → allow

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_dca_stabilization_scenario.py -v
"""

import sys, os, types, unittest.mock as mock, math
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

for mod in ["ccxt", "requests", "pandas", "numpy", "sklearn",
            "xgboost", "ta", "dotenv"]:
    sys.modules.setdefault(mod, types.ModuleType(mod))
sys.modules["dotenv"].load_dotenv = lambda *a, **kw: None  # type: ignore

import pytest

with mock.patch("getpass.getpass", return_value="test"), \
     mock.patch("builtins.input", return_value=""):
    import simplebot  # noqa: E402


# ── Reference implementation (mirrors simplebot._is_price_stabilizing) ────────

DCA_STABILIZE_WINDOW = 90    # candles per half (~90 minutes of 1-min candles)
DCA_STABILIZE_PCT    = 0.005 # 0.5%

def _check_stable(prices):
    """Call stabilization check. Returns (is_stable, reason)."""
    needed = DCA_STABILIZE_WINDOW * 2
    if len(prices) < needed:
        return True, f"insufficient history ({len(prices)}<{needed})"
    window_a = prices[-(needed):-(DCA_STABILIZE_WINDOW)]
    window_b = prices[-(DCA_STABILIZE_WINDOW):]
    avg_a = sum(window_a) / len(window_a)
    avg_b = sum(window_b) / len(window_b)
    if avg_a <= 0:
        return True, "avg_a=0"
    drop = (avg_a - avg_b) / avg_a
    if drop > DCA_STABILIZE_PCT + 1e-9:  # epsilon avoids float representation false positive
        return False, f"still falling: avg_A=${avg_a:.4f} avg_B=${avg_b:.4f} drop={drop*100:.2f}%"
    return True, f"stabilized: avg_A=${avg_a:.4f} avg_B=${avg_b:.4f} drop={drop*100:.2f}%"


# ── Price builder helpers ──────────────────────────────────────────────────────

def linear(start, end, n):
    """n prices linearly spaced from start to end."""
    if n <= 1:
        return [start]
    step = (end - start) / (n - 1)
    return [round(start + step * i, 6) for i in range(n)]

def flat(price, n):
    return [price] * n

def with_noise(prices, amplitude=0.001):
    """Add tiny random-ish noise using sin so tests are deterministic."""
    return [p + amplitude * math.sin(i * 1.3) for i, p in enumerate(prices)]


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 1: The core RENDER scenario — step by step
# ─────────────────────────────────────────────────────────────────────────────

class TestRenderScenarioStepByStep:
    """
    Walk through the timeline minute by minute.
    Each test builds a 180-candle price_history snapshot at a specific moment.

    Timeline:
      T=0    09:00  Bought @ $1.500
      T=90   10:30  Price $1.455 — 3% drop, DCA gate opens
                    Window A (T=0→90):   avg ~ $1.490  (falling phase 1)
                    Window B (T=90→180): avg ~ $1.458  (still falling)
                    Drop = 2.1% > 0.5% → DEFER
      T=180  12:00  Price $1.449 — flat for 90 min
                    Window A (T=90→180): avg ~ $1.458
                    Window B (T=180→270): avg ~ $1.449
                    Drop = 0.62% > 0.5% → STILL DEFER (close but not yet)
      T=270  13:30  Price $1.449 — fully flat for 3h
                    Window A (T=180→270): avg ~ $1.449
                    Window B (T=270→360): avg ~ $1.449
                    Drop = 0.0% → STABILIZED → DCA fires
    """

    def test_t90_price_still_falling_defers_dca(self):
        """
        At T=90 (10:30): 3% drop threshold passed, but price still declining.
        Window A = $1.500→$1.470 (first 90 min, falling)
        Window B = $1.470→$1.455 (next 90 min, still falling)
        Expected: DEFERRED
        """
        window_a = linear(start=1.500, end=1.470, n=90)   # avg ~ 1.485
        window_b = linear(start=1.470, end=1.455, n=90)   # avg ~ 1.462
        prices = window_a + window_b

        stable, reason = _check_stable(prices)

        avg_a = sum(window_a) / len(window_a)
        avg_b = sum(window_b) / len(window_b)
        drop_pct = (avg_a - avg_b) / avg_a * 100

        assert not stable, (
            f"T=90 price still falling ({drop_pct:.2f}% drop) must be DEFERRED.\n"
            f"  avg_A=${avg_a:.4f}  avg_B=${avg_b:.4f}\n"
            f"  Reason: {reason}"
        )
        assert "still falling" in reason
        print(f"\n[T=90] ❌ DEFERRED — {reason}")

    def test_t90_drop_is_above_threshold(self):
        """Verify the drop percentage is meaningfully above 0.5% at T=90."""
        window_a = linear(start=1.500, end=1.470, n=90)
        window_b = linear(start=1.470, end=1.455, n=90)
        avg_a = sum(window_a) / len(window_a)
        avg_b = sum(window_b) / len(window_b)
        drop_pct = (avg_a - avg_b) / avg_a * 100
        assert drop_pct > 0.5, f"Expected drop > 0.5% at T=90, got {drop_pct:.3f}%"
        assert drop_pct < 5.0, f"Drop unexpectedly large: {drop_pct:.2f}% — check test data"

    def test_t180_price_flattening_still_defers(self):
        """
        At T=180 (12:00): price has stopped falling but window B still
        slightly below window A. Very close to threshold but not yet stable.
        Window A = $1.470→$1.455 (falling phase ends)
        Window B = $1.455→$1.450 (starting to flatten, -0.34%)
        Expected: check result depends on exact drop — show boundary behavior
        """
        window_a = flat(1.460, 90)   # avg = 1.460 (was falling, now flat in A)
        window_b = flat(1.452, 90)   # avg = 1.452 — still 0.55% below A
        prices = window_a + window_b

        stable, reason = _check_stable(prices)
        avg_a = sum(window_a) / len(window_a)
        avg_b = sum(window_b) / len(window_b)
        drop_pct = (avg_a - avg_b) / avg_a * 100

        # 0.55% > 0.5% threshold → still deferred
        assert not stable, (
            f"T=180 with 0.55% drop must still be DEFERRED.\n"
            f"  avg_A=${avg_a:.4f}  avg_B=${avg_b:.4f}  drop={drop_pct:.3f}%\n"
            f"  Reason: {reason}"
        )
        print(f"\n[T=180] ❌ STILL DEFERRED — {reason}")

    def test_t270_price_fully_stabilized_allows_dca(self):
        """
        At T=270 (13:30): price has been flat at $1.449 for 3 hours.
        Window A = flat $1.449
        Window B = flat $1.449
        Drop = 0% → STABILIZED → DCA allowed
        Expected: ALLOWED
        """
        window_a = flat(1.449, 90)
        window_b = flat(1.449, 90)
        prices = window_a + window_b

        stable, reason = _check_stable(prices)

        assert stable, (
            f"T=270 fully flat price must be STABILIZED.\n"
            f"  Reason: {reason}"
        )
        print(f"\n[T=270] ✅ STABILIZED — {reason}")

    def test_t270_with_noise_still_stable(self):
        """
        Real prices are never perfectly flat — they oscillate slightly.
        Verify that small noise around $1.449 does not falsely trigger deferral.
        """
        window_a = with_noise(flat(1.449, 90), amplitude=0.002)
        window_b = with_noise(flat(1.449, 90), amplitude=0.002)
        prices = window_a + window_b

        stable, reason = _check_stable(prices)

        assert stable, (
            f"Noisy flat price must still be STABILIZED (noise ±$0.002 on $1.449).\n"
            f"  Reason: {reason}"
        )

    def test_dca_fires_at_floor_not_midfall(self):
        """
        End-to-end: DCA must fire at the floor price ($1.449),
        NOT during the fall ($1.460).
        This is the core value of the stabilization check.
        """
        # Mid-fall state (when price was $1.460 and still dropping)
        midfall_a = linear(1.500, 1.475, 90)
        midfall_b = linear(1.475, 1.460, 90)
        stable_midfall, _ = _check_stable(midfall_a + midfall_b)
        assert not stable_midfall, "DCA must NOT fire at $1.460 while still falling"

        # Floor state (price settled at $1.449)
        floor_a = flat(1.449, 90)
        floor_b = flat(1.449, 90)
        stable_floor, reason = _check_stable(floor_a + floor_b)
        assert stable_floor, f"DCA MUST fire at $1.449 floor: {reason}"

        print(f"\n✅ DCA fires at floor ($1.449) not mid-fall ($1.460) — correct behavior")


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 2: The boundary — exactly at 0.5% threshold
# ─────────────────────────────────────────────────────────────────────────────

class TestBoundaryBehavior:
    """Verify the 0.5% threshold boundary is handled correctly."""

    def test_exactly_05pct_drop_is_stable(self):
        """Drop of exactly 0.5% = stable (threshold is strictly greater than)."""
        avg_a_val = 1.500
        avg_b_val = avg_a_val * (1 - 0.005)   # exactly 0.5% below
        window_a  = flat(avg_a_val, 90)
        window_b  = flat(avg_b_val, 90)
        prices    = window_a + window_b

        stable, reason = _check_stable(prices)
        assert stable, f"Exactly 0.5% drop must be STABLE (boundary inclusive): {reason}"

    def test_051pct_drop_defers(self):
        """Drop of 0.51% = defer."""
        avg_a_val = 1.000
        avg_b_val = avg_a_val * (1 - 0.0051)
        prices    = flat(avg_a_val, 90) + flat(avg_b_val, 90)

        stable, reason = _check_stable(prices)
        assert not stable, f"0.51% drop must DEFER: {reason}"

    def test_049pct_drop_is_stable(self):
        """Drop of 0.49% = stable."""
        avg_a_val = 1.000
        avg_b_val = avg_a_val * (1 - 0.0049)
        prices    = flat(avg_a_val, 90) + flat(avg_b_val, 90)

        stable, reason = _check_stable(prices)
        assert stable, f"0.49% drop must be STABLE: {reason}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 3: ADA scenario — slow grind down
# ─────────────────────────────────────────────────────────────────────────────

class TestAdaSlowGrind:
    """
    ADA bought at $0.197. Slowly grinds down over days.
    Stabilization check should defer DCA during continuous decline.
    """

    def test_ada_continuous_grind_defers_dca(self):
        """
        ADA falling slowly: $0.197 → $0.181 over 3 hours.
        Window A avg ~ $0.193, Window B avg ~ $0.184 → 4.7% drop → DEFER
        """
        window_a = linear(start=0.197, end=0.190, n=90)
        window_b = linear(start=0.190, end=0.181, n=90)
        prices = window_a + window_b

        stable, reason = _check_stable(prices)
        assert not stable, f"ADA slow grind must DEFER: {reason}"

    def test_ada_stabilized_at_0181_allows_dca(self):
        """
        ADA flatlines at $0.181 for 3 hours.
        Both windows flat → 0% drop → STABILIZED → DCA allowed
        """
        prices = flat(0.181, 180)
        stable, reason = _check_stable(prices)
        assert stable, f"ADA flat at $0.181 must allow DCA: {reason}"

    def test_ada_slight_recovery_allows_dca(self):
        """
        ADA recovers slightly from $0.181 to $0.183.
        avg_B > avg_A → negative drop → STABILIZED
        """
        window_a = flat(0.181, 90)
        window_b = flat(0.183, 90)
        prices = window_a + window_b
        stable, reason = _check_stable(prices)
        assert stable, f"ADA recovery must allow DCA: {reason}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 4: Other coins fully isolated
# ─────────────────────────────────────────────────────────────────────────────

class TestCoinIsolation:
    """
    Core requirement: RENDER falling must NEVER affect SOL, ADA, ICP decisions.
    Each coin's stabilization is checked independently using only its own prices.
    """

    def test_render_falling_does_not_block_sol(self):
        """SOL is flat while RENDER is falling. SOL DCA must be allowed."""
        render_prices = linear(1.500, 1.430, 180)   # RENDER: -4.7% → would defer
        sol_prices    = flat(85.00, 180)             # SOL: flat

        render_stable, _ = _check_stable(render_prices)
        sol_stable, reason = _check_stable(sol_prices)

        assert not render_stable,  "RENDER should be deferred"
        assert sol_stable, f"SOL must be unaffected by RENDER: {reason}"

    def test_three_coins_falling_does_not_block_xrp(self):
        """
        ADA, ICP, RENDER all falling.
        XRP is flat. XRP DCA must still be allowed.
        This replaces the old portfolio-wide underwater gate behavior.
        """
        falling = linear(1.0, 0.85, 180)   # generic 15% decline

        for sym in ["ADA", "ICP", "RENDER"]:
            stable, _ = _check_stable(falling)
            assert not stable, f"{sym} should be deferred"

        xrp_prices = flat(1.08, 180)
        xrp_stable, reason = _check_stable(xrp_prices)
        assert xrp_stable, (
            f"XRP must NOT be blocked by ADA/ICP/RENDER falling.\n"
            f"  This is the core fix — per-symbol check, not portfolio-wide.\n"
            f"  Reason: {reason}"
        )

    def test_all_coins_evaluated_independently(self):
        """
        5 coins: 3 falling, 1 flat, 1 recovering.
        Each must return its own independent result.
        """
        scenarios = {
            "ADA":    (linear(0.19, 0.17, 180),  False),  # falling → defer
            "ICP":    (linear(2.50, 2.20, 180),  False),  # falling → defer
            "RENDER": (linear(1.50, 1.35, 180),  False),  # falling → defer
            "SOL":    (flat(85.00, 180),          True),   # flat    → allow
            "UNI":    (flat(3.40, 90) + flat(3.45, 90), True),  # recovering → allow
        }

        for sym, (prices, expected_stable) in scenarios.items():
            stable, reason = _check_stable(prices)
            assert stable == expected_stable, (
                f"{sym}: expected stable={expected_stable} but got stable={stable}\n"
                f"  Reason: {reason}"
            )


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 5: Integration guard (fails until fix is applied)
# ─────────────────────────────────────────────────────────────────────────────

class TestIntegrationGuard:
    """
    These tests verify the fix is correctly wired into simplebot.py.
    They FAIL before the fix and PASS after.
    """

    def test_stabilization_function_exists(self):
        assert hasattr(simplebot, "_is_price_stabilizing"), (
            "_is_price_stabilizing() missing from simplebot.py — fix not applied"
        )

    def test_stabilization_constants_exist(self):
        assert hasattr(simplebot, "DCA_STABILIZE_WINDOW"), \
            "DCA_STABILIZE_WINDOW constant missing from simplebot.py"
        assert hasattr(simplebot, "DCA_STABILIZE_PCT"), \
            "DCA_STABILIZE_PCT constant missing from simplebot.py"

    def test_constants_have_correct_values(self):
        if not hasattr(simplebot, "DCA_STABILIZE_WINDOW"):
            pytest.skip("Fix not yet applied")
        assert simplebot.DCA_STABILIZE_WINDOW == 90, \
            f"Expected DCA_STABILIZE_WINDOW=90, got {simplebot.DCA_STABILIZE_WINDOW}"
        assert simplebot.DCA_STABILIZE_PCT == 0.005, \
            f"Expected DCA_STABILIZE_PCT=0.005, got {simplebot.DCA_STABILIZE_PCT}"

    def test_portfolio_gate_removed_from_should_buy(self):
        """
        Regression guard: the portfolio-wide underwater gate must be gone.
        _uw_block is the gate variable; pct_uw/_pct_uw may still exist for ML logging.
        """
        import inspect
        src = inspect.getsource(simplebot.should_buy)
        assert "_uw_block" not in src, (
            "_uw_block still in should_buy() — portfolio-wide gate not removed"
        )
        assert "portfolio too stressed" not in src, (
            "'portfolio too stressed' log still in should_buy() — gate not fully removed"
        )

    def test_live_render_scenario_falling_defers(self):
        """Live call with RENDER falling — must defer."""
        if not hasattr(simplebot, "_is_price_stabilizing"):
            pytest.skip("Fix not applied yet")
        sym = "RENDER"
        simplebot.price_history[sym] = (
            linear(1.500, 1.470, 90) + linear(1.470, 1.455, 90)
        )
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state == "STILL_FALLING", f"Live RENDER falling must defer: {reason}"

    def test_live_render_scenario_stabilized_allows(self):
        """Live call with RENDER flat — must allow."""
        if not hasattr(simplebot, "_is_price_stabilizing"):
            pytest.skip("Fix not applied yet")
        sym = "RENDER"
        simplebot.price_history[sym] = flat(1.449, 200)
        state, reason = simplebot._is_price_stabilizing(sym)
        assert state in ("AT_BOTTOM", "STABILIZED"), f"Live RENDER flat must allow DCA: {reason}"
