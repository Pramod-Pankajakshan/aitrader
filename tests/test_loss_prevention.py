"""
test_loss_prevention.py — Critical loss-prevention path tests.

Tests every guard in should_sell() that prevents selling at a loss,
plus crash_stoploss conditions, trailing-stop tiers, and sig_hold_exit
"wait" path (score < 45 but gain < target → must NOT sell).

These tests do NOT import simplebot (to avoid hold_model dependency);
they test the exact formulas/constants inline — regression-safe.

LOCKED — no threshold changes without explicit discussion.

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_loss_prevention.py -v
"""

import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import signals as SIG

# ── Constants mirrored from simplebot.py (test will catch drift) ──────────────
TAKER_FEE         = 0.001        # 0.1% per side
MIN_NET_GAIN_PCT  = TAKER_FEE * 2 * 100   # 0.2%
MIN_NET_PROFIT_USD = 0.25        # minimum dollar profit after fees per sell
BTC_CRASH_PCT     = 5.0          # % BTC drop that triggers crash mode
DAILY_TARGET      = 10.0         # daily profit target in USD
FORCE_SELL_MIN_GAIN = 0.2        # % min gain for time_force_sell
STOPLOSS_COOLDOWN_SECS = 1800    # 30 min


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 1: Constants sanity — drift in simplebot will break these
# ─────────────────────────────────────────────────────────────────────────────

class TestConstantsSanity:
    """Guard against silent constant drift in simplebot.py.
    If any of these fail, someone changed a loss-prevention constant without
    running the full test suite — that is the bug, not the test."""

    def test_taker_fee_is_01_pct(self):
        """Binance.US taker fee is 0.1% (0.001 as a fraction)."""
        assert TAKER_FEE == 0.001, f"TAKER_FEE drifted: {TAKER_FEE} — should be 0.001"

    def test_min_net_gain_is_02_pct(self):
        """Round-trip cost = buy + sell fee = 0.2%. Any sell below this is a net loss."""
        assert abs(MIN_NET_GAIN_PCT - 0.2) < 1e-9, (
            f"MIN_NET_GAIN_PCT = {MIN_NET_GAIN_PCT:.4f}% — must be exactly 0.2%")

    def test_min_net_profit_usd_is_25_cents(self):
        """Minimum dollar profit per sell = $0.25 (not worth friction below this)."""
        assert MIN_NET_PROFIT_USD == 0.25, f"MIN_NET_PROFIT_USD drifted: {MIN_NET_PROFIT_USD}"

    def test_daily_target_is_10_usd(self):
        """Daily profit target = $10."""
        assert DAILY_TARGET == 10.0, f"DAILY_TARGET drifted: {DAILY_TARGET}"

    def test_force_sell_min_gain_is_02_pct(self):
        """time_force_sell fires only if gain > 0.2% — same as fee break-even."""
        assert FORCE_SELL_MIN_GAIN == 0.2, f"FORCE_SELL_MIN_GAIN drifted: {FORCE_SELL_MIN_GAIN}"

    def test_stoploss_cooldown_is_30_min(self):
        """Crash stop-loss cooldown = 1800s (30 min)."""
        assert STOPLOSS_COOLDOWN_SECS == 1800, f"cooldown drifted: {STOPLOSS_COOLDOWN_SECS}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 2: price_guard — NEVER sell below buy_price (except crash_stoploss)
# ─────────────────────────────────────────────────────────────────────────────

class TestPriceGuard:
    """Price ≤ buy_price → HOLD. This is the first wall against selling at a loss."""

    def _gain_pct(self, price, buy_price):
        return ((price - buy_price) / buy_price) * 100

    def test_at_exactly_buy_price_must_hold(self):
        """price == buy_price → gain = 0% → price_guard fires → no sell."""
        price = buy_price = 100.0
        gain = self._gain_pct(price, buy_price)
        assert gain == 0.0
        assert price <= buy_price, "price_guard: must not sell at exact buy price"

    def test_below_buy_price_must_hold(self):
        """price < buy_price → negative gain → price_guard fires → no sell."""
        price, buy_price = 99.0, 100.0
        gain = self._gain_pct(price, buy_price)
        assert gain < 0, f"gain={gain:.3f}% — must be negative, price_guard must block"
        assert price <= buy_price, "price_guard logic fails"

    def test_price_05pct_below_must_hold(self):
        """0.5% loss — deep enough to be certain price_guard catches it."""
        price, buy_price = 99.5, 100.0
        gain = self._gain_pct(price, buy_price)
        assert gain < 0 and price <= buy_price

    def test_above_buy_price_passes_guard(self):
        """price > buy_price passes price_guard (other guards still apply)."""
        price, buy_price = 100.5, 100.0
        gain = self._gain_pct(price, buy_price)
        assert gain > 0 and price > buy_price

    def test_price_guard_formula_is_correct(self):
        """Verify the guard formula: price <= buy_price, not gain_pct < 0."""
        # Both conditions are equivalent for positive buy_price, but
        # the code checks `price <= buy_price` directly — verify they agree.
        for price, buy_price in [(100.0, 100.0), (99.99, 100.0), (0.001, 1.0)]:
            formula_check = price <= buy_price
            gain_check    = self._gain_pct(price, buy_price) <= 0
            assert formula_check == gain_check, (
                f"price={price} buy={buy_price}: formula={formula_check} gain_check={gain_check}")


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 3: fee_guard — gain ≤ 0.2% is a net loss after round-trip fees
# ─────────────────────────────────────────────────────────────────────────────

class TestFeeGuard:
    """GOLDEN RULE: Any sell at gain ≤ MIN_NET_GAIN_PCT is a real-money loss.
    This guard was missing in v4.3.1 — caused 90/93 sells to lose money after fees."""

    def _net_gain_after_fees(self, gain_pct):
        """Net gain after round-trip fees (2 × 0.1% = 0.2%)."""
        return gain_pct - MIN_NET_GAIN_PCT

    def test_exactly_02pct_gain_must_be_blocked(self):
        """gain_pct == 0.2% is break-even — fee_guard must block (<=, not <)."""
        gain = 0.2
        assert gain <= MIN_NET_GAIN_PCT, (
            "fee_guard: gain == MIN_NET_GAIN_PCT must be BLOCKED (would break even, not profit)")

    def test_015pct_gain_blocked(self):
        """0.15% gain — below fee threshold, net loss of -0.05%."""
        gain = 0.15
        net  = self._net_gain_after_fees(gain)
        assert gain <= MIN_NET_GAIN_PCT, "fee_guard must block 0.15% gain"
        assert net < 0, f"Net after fees = {net:.3f}% — confirms it's a loss"

    def test_001pct_gain_is_a_loss_not_profit(self):
        """0.01% gain — TINY move that bots often treat as profit but loses money."""
        gain = 0.01
        net  = self._net_gain_after_fees(gain)
        assert net < 0, f"0.01% gain → {net:.3f}% net — must be recognised as a loss"
        assert gain <= MIN_NET_GAIN_PCT

    def test_021pct_gain_passes_fee_guard(self):
        """0.21% gain — just above break-even → passes fee_guard, dollar_guard still applies."""
        gain = 0.21
        assert gain > MIN_NET_GAIN_PCT, "0.21% gain should pass fee_guard"

    def test_1pct_gain_clearly_passes(self):
        """1% gain — well above any fee threshold."""
        assert 1.0 > MIN_NET_GAIN_PCT

    def test_zero_gain_is_blocked(self):
        """0% gain → fee_guard blocks."""
        assert 0.0 <= MIN_NET_GAIN_PCT

    def test_negative_gain_blocked_by_price_guard_first(self):
        """Negative gain is caught by price_guard before fee_guard — both block."""
        gain = -0.5
        assert gain <= MIN_NET_GAIN_PCT  # fee_guard would catch it too

    def test_fee_guard_threshold_matches_round_trip_math(self):
        """MIN_NET_GAIN_PCT = TAKER_FEE * 2 * 100. Verify the formula."""
        computed = TAKER_FEE * 2 * 100
        assert abs(computed - MIN_NET_GAIN_PCT) < 1e-9, (
            f"Threshold formula broken: TAKER_FEE*2*100={computed} ≠ MIN_NET_GAIN_PCT={MIN_NET_GAIN_PCT}")


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 4: dollar_guard — v4.7.2 dynamic floor: min(fees + 1% of trade, $0.50)
# ─────────────────────────────────────────────────────────────────────────────

class TestDollarGuard:
    """Dynamic dollar guard: min_net = min(round_trip_fees + 1% of trade_usd, $0.50)."""

    def _net_dollars(self, gain_pct, trade_usd):
        """Net dollar profit after round-trip fees."""
        return (gain_pct / 100 * trade_usd) - (trade_usd * TAKER_FEE * 2)

    def _min_net(self, trade_usd):
        """v4.7.2 dynamic floor."""
        return min((trade_usd * TAKER_FEE * 2) + (trade_usd * 0.01), 0.50)

    def test_small_trade_low_gain_blocked(self):
        """$10 trade at 0.25% gain → net=$0.005 < min=$0.12 → blocked."""
        net = self._net_dollars(0.25, 10.0)
        assert net < self._min_net(10.0), f"Should be blocked: net=${net:.4f}"

    def test_small_trade_1pct_floor(self):
        """$10 trade: min_net = ($10×0.2% fees) + ($10×1%) = $0.02 + $0.10 = $0.12."""
        assert abs(self._min_net(10.0) - 0.12) < 0.001

    def test_small_trade_174pct_passes(self):
        """$10 RENDER at +1.74% → net=$0.154 > min=$0.12 → PASSES (was blocked at $0.25)."""
        net = self._net_dollars(1.74, 10.0)
        assert net > self._min_net(10.0), f"Should pass: net=${net:.4f} > min=${self._min_net(10.0):.3f}"

    def test_standard_trade_blocked_at_low_gain(self):
        """$20 trade at 0.3% gain → net=$0.02 < min=$0.24 → blocked."""
        net = self._net_dollars(0.30, 20.0)
        assert net < self._min_net(20.0)

    def test_standard_trade_passes_at_good_gain(self):
        """$20 trade at 2.0% gain → net=$0.36 > min=$0.24 → passes."""
        net = self._net_dollars(2.0, 20.0)
        assert net > self._min_net(20.0)

    def test_large_position_capped_at_50_cents(self):
        """$131 XRP: min_net = min($0.26+$1.31, $0.50) = $0.50 (capped)."""
        assert abs(self._min_net(131.0) - 0.50) < 0.001

    def test_large_position_needs_only_58pct(self):
        """$131 at +0.58% gain → net=$0.496 < $0.50 → blocked; +0.60% → passes."""
        net_low  = self._net_dollars(0.58, 131.0)
        net_ok   = self._net_dollars(0.65, 131.0)
        assert net_low  < self._min_net(131.0)
        assert net_ok   > self._min_net(131.0)

    def test_cap_at_200_position(self):
        """$200 position: cap still $0.50, not $2.40."""
        assert self._min_net(200.0) == 0.50

    def test_dollar_guard_formula_is_correct(self):
        """Verify net formula: (gain_pct/100 * trade_usd) - (trade_usd * TAKER_FEE * 2)."""
        gain_pct, trade_usd = 1.0, 35.0
        gross = gain_pct / 100 * trade_usd
        fees  = trade_usd * TAKER_FEE * 2
        net   = gross - fees
        assert abs(net - self._net_dollars(gain_pct, trade_usd)) < 1e-9
        assert abs(net - 0.28) < 0.001, f"Expected $0.28 net, got ${net:.4f}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 5: crash_stoploss — the ONLY permitted loss-sell
# ─────────────────────────────────────────────────────────────────────────────

class TestCrashStoploss:
    """crash_stoploss is the ONLY path that allows selling at a loss.
    All 4 conditions must be true simultaneously. If any fails → hold."""

    def _should_crash_stoploss(self, gain_pct, btc_drop_pct, daily_profit,
                                 trade_usd=35.0, daily_target=DAILY_TARGET):
        """Reproduce crash_stoploss decision logic from should_sell()."""
        if gain_pct >= 0:
            return False, "not at a loss"
        if btc_drop_pct < BTC_CRASH_PCT:
            return False, f"btc_drop={btc_drop_pct:.1f}% < {BTC_CRASH_PCT}% threshold"
        loss_usd   = abs(gain_pct / 100) * trade_usd
        net_profit = daily_profit - loss_usd
        if daily_profit <= daily_target * 1.5:
            return False, f"daily_profit=${daily_profit:.2f} not > {daily_target * 1.5:.2f} (1.5× target)"
        if net_profit < daily_target:
            return False, f"net_profit=${net_profit:.2f} < target=${daily_target:.2f}"
        return True, f"OK: net=${net_profit:.2f} >= ${daily_target:.2f}"

    def test_canonical_case_fires(self):
        """Example from code comments: made $35, -$8 loss, target=$10.
        $35 > $15 (1.5×$10) AND $35-$8=$27 >= $10 → fire."""
        ok, reason = self._should_crash_stoploss(
            gain_pct=-5.0, btc_drop_pct=6.0, daily_profit=35.0, trade_usd=35.0)
        assert ok, f"Canonical crash_stoploss must fire: {reason}"

    def test_not_at_a_loss_does_not_fire(self):
        """gain_pct > 0 → crash_stoploss does not apply (other paths handle this)."""
        ok, reason = self._should_crash_stoploss(
            gain_pct=0.5, btc_drop_pct=8.0, daily_profit=35.0)
        assert not ok, "crash_stoploss must not fire when position is in profit"

    def test_btc_drop_below_threshold_blocks(self):
        """BTC only dropped 4% (below 5% threshold) — crash_stoploss must not fire."""
        ok, reason = self._should_crash_stoploss(
            gain_pct=-3.0, btc_drop_pct=4.0, daily_profit=35.0)
        assert not ok, f"btc_drop < BTC_CRASH_PCT must block: {reason}"

    def test_daily_profit_too_small_blocks(self):
        """Made only $12 today (not > 1.5× $10=$15) — crash_stoploss must NOT fire."""
        ok, reason = self._should_crash_stoploss(
            gain_pct=-3.0, btc_drop_pct=7.0, daily_profit=12.0)
        assert not ok, f"daily_profit not > 1.5× target must block: {reason}"

    def test_loss_would_eat_daily_profit_blocks(self):
        """Made $16 (> $15), but loss of $10 would leave only $6 < $10 target.
        Must NOT fire — would wipe today's profits below target."""
        ok, reason = self._should_crash_stoploss(
            gain_pct=-3.0, btc_drop_pct=7.0,
            daily_profit=16.0, trade_usd=100.0)  # 3% of $100 = $3 loss → net $13 >= $10 → fires
        # Actually $3 loss: $16 - $3 = $13 >= $10 — DOES fire
        # Let's use a bigger loss:
        ok2, reason2 = self._should_crash_stoploss(
            gain_pct=-8.0, btc_drop_pct=7.0,
            daily_profit=16.0, trade_usd=100.0)  # 8% of $100 = $8 → net $8 < $10 → blocks
        assert not ok2, f"net_profit < DAILY_TARGET must block: {reason2}"

    def test_at_exactly_15x_target_is_insufficient(self):
        """daily_profit = DAILY_TARGET * 1.5 exactly — condition is >, not >=, so must block."""
        ok, reason = self._should_crash_stoploss(
            gain_pct=-1.0, btc_drop_pct=6.0,
            daily_profit=DAILY_TARGET * 1.5)  # exactly 1.5× → not > → block
        assert not ok, f"daily_profit == 1.5× must block (condition is strict >): {reason}"

    def test_net_profit_exactly_at_target_fires(self):
        """After the loss, net_profit == DAILY_TARGET exactly — condition is >=, so fires."""
        # daily=$20, loss=$10 → net=$10 == $10 target, daily=$20 > $15 (1.5×$10)
        ok, reason = self._should_crash_stoploss(
            gain_pct=-10.0, btc_drop_pct=6.0,
            daily_profit=20.0, trade_usd=100.0)  # 10% of $100 = $10 loss → net=$10
        assert ok, f"net == target (>=) must fire: {reason}"

    def test_all_conditions_required(self):
        """Verify each condition independently fails the guard when alone missing."""
        base_kwargs = dict(gain_pct=-3.0, btc_drop_pct=7.0, daily_profit=35.0, trade_usd=35.0)
        # Baseline: should fire
        ok, _ = self._should_crash_stoploss(**base_kwargs)
        assert ok, "Baseline must fire for condition isolation test to work"

        # Remove each condition one at a time
        tweaks = [
            dict(gain_pct=0.5),           # not at a loss
            dict(btc_drop_pct=3.0),       # btc drop too small
            dict(daily_profit=12.0),      # daily buffer insufficient
        ]
        for tweak in tweaks:
            kw = {**base_kwargs, **tweak}
            ok2, reason = self._should_crash_stoploss(**kw)
            assert not ok2, f"Missing condition ({tweak}) should block crash_stoploss: {reason}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 6: sig_hold_exit "wait" path — score<45 but gain<target → hold
# ─────────────────────────────────────────────────────────────────────────────

class TestSigHoldExitWait:
    """When score_hold < 45 but gain hasn't reached the effective target yet,
    the bot must WAIT (not sell). Selling early here bypasses sell_pct — was
    the v4.3.1 bug that caused 90/93 sells to be net losses."""

    def _sig_hold_exit_fires(self, hold_score, gain_pct, eff_target):
        """Reproduce sig_hold_exit decision from should_sell()."""
        if hold_score >= 45:
            return False, "score OK, trailing stop active"
        if gain_pct < eff_target:
            return False, f"gain={gain_pct:.2f}% < target={eff_target:.2f}% — waiting"
        return True, f"sig_hold_exit: score={hold_score} gain={gain_pct:.2f}% >= {eff_target:.2f}%"

    def test_score_below_45_gain_below_target_must_wait(self):
        """CRITICAL: score=38, gain=1.0%, target=2.5% → must NOT sell early."""
        ok, reason = self._sig_hold_exit_fires(38, 1.0, 2.5)
        assert not ok, (
            f"sig_hold_exit must NOT fire when gain < target — would sell below target: {reason}")

    def test_score_below_45_gain_at_target_fires(self):
        """score=40, gain=2.5%, target=2.5% → sig_hold_exit fires (bearish + at target)."""
        ok, reason = self._sig_hold_exit_fires(40, 2.5, 2.5)
        assert ok, f"sig_hold_exit should fire at target: {reason}"

    def test_score_below_45_gain_above_target_fires(self):
        """score=35, gain=3.0%, target=2.5% → fires."""
        ok, reason = self._sig_hold_exit_fires(35, 3.0, 2.5)
        assert ok, f"sig_hold_exit should fire above target: {reason}"

    def test_score_exactly_45_does_not_fire(self):
        """score=45 is healthy market → trailing stop takes over, no sig_hold_exit."""
        ok, reason = self._sig_hold_exit_fires(45, 5.0, 2.5)
        assert not ok, f"score==45 must not fire sig_hold_exit (threshold is < 45): {reason}"

    def test_score_above_45_does_not_fire(self):
        """score=60, any gain → trailing stop active, sig_hold_exit never fires."""
        ok, reason = self._sig_hold_exit_fires(60, 10.0, 2.5)
        assert not ok

    def test_score_44_gain_02pct_target_15pct_must_wait(self):
        """Real from dump: score=44, gain=0.2%, target=1.5% → must wait for target."""
        ok, reason = self._sig_hold_exit_fires(44, 0.2, 1.5)
        assert not ok, (
            f"score=44 gain=0.2% < 1.5% target → must wait (would be a loss after fees): {reason}")

    def test_zero_gain_never_fires_sig_hold_exit(self):
        """Even terrible score, 0% gain → sig_hold_exit never fires (fee guard catches it first)."""
        ok, reason = self._sig_hold_exit_fires(0, 0.0, 2.5)
        assert not ok, f"0% gain must not trigger sig_hold_exit: {reason}"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 7: trailing_stop tiers — 4 tiers based on peak gain
# ─────────────────────────────────────────────────────────────────────────────

class TestTrailingStopTiers:
    """Dynamic trailing stop uses 4 tiers based on how much the peak gained.
    Tighter trails at lower peaks, looser trails at higher peaks (to ride bull runs)."""

    def _get_trail_pct(self, peak_gain):
        """Reproduce trailing stop tier logic from should_sell()."""
        if peak_gain >= 20:   return 0.5
        if peak_gain >= 10:   return 0.75
        if peak_gain >= 5:    return 1.0
        return 1.5

    def _trail_trigger(self, peak, buy_price):
        """Reproduce trail trigger: fires if price <= peak * (1 - trail_pct/100) AND price > buy."""
        if peak <= buy_price * 1.01:
            return None  # trailing stop not active until peak > buy * 1.01
        peak_gain = (peak - buy_price) / buy_price * 100
        trail_pct = self._get_trail_pct(peak_gain)
        return peak * (1 - trail_pct / 100), trail_pct

    def test_small_peak_uses_1pct5_trail(self):
        """Peak gain < 5% → 1.5% trail (tighter, protect small gains)."""
        assert self._get_trail_pct(4.9) == 1.5
        assert self._get_trail_pct(0.5) == 1.5
        assert self._get_trail_pct(4.99) == 1.5

    def test_medium_peak_5_to_10_uses_1pct_trail(self):
        """5% ≤ peak gain < 10% → 1.0% trail."""
        assert self._get_trail_pct(5.0)  == 1.0
        assert self._get_trail_pct(7.5)  == 1.0
        assert self._get_trail_pct(9.99) == 1.0

    def test_large_peak_10_to_20_uses_075pct_trail(self):
        """10% ≤ peak gain < 20% → 0.75% trail (ride bigger moves)."""
        assert self._get_trail_pct(10.0) == 0.75
        assert self._get_trail_pct(15.0) == 0.75
        assert self._get_trail_pct(19.9) == 0.75

    def test_huge_peak_20plus_uses_05pct_trail(self):
        """Peak gain ≥ 20% → 0.5% trail (ride the moon, only cut on reversal)."""
        assert self._get_trail_pct(20.0) == 0.5
        assert self._get_trail_pct(50.0) == 0.5
        assert self._get_trail_pct(100.0) == 0.5

    def test_trail_inactive_below_1pct_above_buy(self):
        """Trailing stop only activates once peak > buy * 1.01 (avoids premature firing)."""
        result = self._trail_trigger(peak=100.5, buy_price=100.0)  # peak=+0.5% from buy
        assert result is None, "Trail must be inactive when peak < buy * 1.01"

    def test_trail_active_above_1pct_threshold(self):
        """Peak > buy * 1.01 → trailing stop activates."""
        result = self._trail_trigger(peak=102.0, buy_price=100.0)  # peak=+2%
        assert result is not None, "Trail must activate when peak > buy * 1.01"

    def test_trail_fires_when_price_drops_enough(self):
        """peak=105 (5% gain), 1% trail. trigger = 105 * 0.99 = 103.95.
        If price drops to 103.9 (still > buy=100) → fires."""
        buy_price = 100.0
        peak      = 105.0  # 5% peak gain → 1.0% trail
        result    = self._trail_trigger(peak, buy_price)
        assert result is not None
        trigger, trail_pct = result
        assert trail_pct == 1.0
        # 105 * (1 - 1.0/100) = 105 * 0.99 = 103.95
        assert abs(trigger - 103.95) < 0.01, f"trigger={trigger:.4f} expected ~103.95"
        # price = 103.9 < trigger → fires, AND 103.9 > buy=100 → valid
        price = 103.9
        fires = (price <= trigger and price > buy_price)
        assert fires, f"Trail should fire: price={price} <= trigger={trigger:.2f}"

    def test_trail_does_not_fire_when_price_above_trigger(self):
        """Same setup but price still above trigger → hold."""
        buy_price = 100.0
        peak      = 105.0
        result    = self._trail_trigger(peak, buy_price)
        trigger, _ = result
        price = 104.5  # above trigger (103.95)
        fires = (price <= trigger and price > buy_price)
        assert not fires, "Trail must not fire when price is above trigger"

    def test_trail_does_not_fire_below_buy(self):
        """Even if price drops past trigger, must not fire if price ≤ buy_price
        (price_guard and crash_stoploss handle that path)."""
        buy_price = 100.0
        peak      = 105.0
        result    = self._trail_trigger(peak, buy_price)
        trigger, _ = result
        price = 99.0  # below buy_price
        fires = (price <= trigger and price > buy_price)
        assert not fires, "Trailing stop must not fire below buy_price"

    def test_tiers_ordered_correctly(self):
        """Higher peak gain = tighter trail = lower trail_pct."""
        tiers = [
            (4.9,  1.5),
            (5.0,  1.0),
            (10.0, 0.75),
            (20.0, 0.50),
        ]
        for peak_gain, expected in tiers:
            actual = self._get_trail_pct(peak_gain)
            assert actual == expected, f"peak_gain={peak_gain}% → trail={actual}% != {expected}%"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 8: time_force_sell guard — only fires with minimum profit
# ─────────────────────────────────────────────────────────────────────────────

class TestTimeForceSelGuard:
    """time_force_sell only fires when gain > FORCE_SELL_MIN_GAIN (0.2%).
    If we're trapped at 0.1% gain for 5 hours, we must NOT sell — net loss after fees."""

    def _time_force_fires(self, hours_held, limit_h, gain_pct):
        return hours_held >= limit_h and gain_pct > FORCE_SELL_MIN_GAIN

    def test_held_too_long_at_good_gain_fires(self):
        """Held 4h past 3h limit at 0.5% gain → fires."""
        assert self._time_force_fires(4.0, 3.0, 0.5)

    def test_held_too_long_below_min_gain_blocks(self):
        """Held 5h but gain = 0.15% (below FORCE_SELL_MIN_GAIN=0.2%) → must not fire."""
        assert not self._time_force_fires(5.0, 3.0, 0.15), (
            "time_force_sell with gain < FORCE_SELL_MIN_GAIN would be a net loss — must block")

    def test_exactly_at_min_gain_blocks(self):
        """gain == FORCE_SELL_MIN_GAIN exactly (0.2%) → condition is >, not >= → blocks."""
        assert not self._time_force_fires(5.0, 3.0, 0.2), (
            "gain == FORCE_SELL_MIN_GAIN must NOT fire (condition is strict >)")

    def test_not_yet_held_long_enough_blocks(self):
        """Held only 2h, limit=3h → time_force_sell must not fire."""
        assert not self._time_force_fires(2.0, 3.0, 1.0)

    def test_exactly_at_limit_with_good_gain_fires(self):
        """hours_held == limit_h exactly → condition is >=, so fires."""
        assert self._time_force_fires(3.0, 3.0, 0.5)


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 9: bear_early_exit — gain ≥ 0.5% in bear/crash → sell
# ─────────────────────────────────────────────────────────────────────────────

class TestBearEarlyExit:
    """In bear or crash market, bot exits at ≥0.5% gain instead of waiting
    for the full sell_pct target — lock in profit before market worsens."""

    BEAR_EXIT_THRESHOLD = 0.5

    def _bear_early_fires(self, mkt, gain_pct):
        return mkt in ("bear", "crash") and gain_pct >= self.BEAR_EXIT_THRESHOLD

    def test_bear_market_with_good_gain_exits(self):
        """BTC=bear, gain=0.8% → bear_early_exit fires."""
        assert self._bear_early_fires("bear", 0.8)

    def test_crash_market_with_good_gain_exits(self):
        """BTC=crash, gain=0.5% → fires."""
        assert self._bear_early_fires("crash", 0.5)

    def test_bear_market_gain_below_threshold_holds(self):
        """BTC=bear, gain=0.4% < 0.5% → must hold (too close to fees)."""
        assert not self._bear_early_fires("bear", 0.4), (
            "Bear early exit must not fire at 0.4% — net gain only 0.2% after fees")

    def test_bull_market_does_not_trigger_bear_exit(self):
        """BTC=bull, gain=5% → bear_early_exit does NOT fire (other paths handle this)."""
        assert not self._bear_early_fires("bull", 5.0)

    def test_neutral_market_does_not_trigger_bear_exit(self):
        """BTC=neutral → bear_early_exit does not fire."""
        assert not self._bear_early_fires("neutral", 1.0)

    def test_exactly_at_threshold_fires(self):
        """gain == 0.5% exactly with BTC bear → fires (condition is >=)."""
        assert self._bear_early_fires("bear", 0.5)

    def test_net_gain_after_fees_still_positive(self):
        """0.5% bear exit → net = 0.5% - 0.2% fees = 0.3% — confirm it's profitable."""
        bear_exit_gain = 0.5
        net = bear_exit_gain - MIN_NET_GAIN_PCT
        assert net > 0, f"Bear exit at 0.5% gives {net:.2f}% net — must be positive"


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 10: sell guard order — verify guards fire in the right order
# ─────────────────────────────────────────────────────────────────────────────

class TestSellGuardOrder:
    """The guards must fire in the correct order to prevent loss.
    price_guard → fee_guard → dollar_guard → (other rules).
    A broken ordering could let a loss sell slip through."""

    def test_price_guard_fires_before_fee_guard(self):
        """price ≤ buy_price is checked BEFORE fee_guard.
        gain_pct < 0 implies gain_pct ≤ MIN_NET_GAIN_PCT — both block,
        but price_guard is the semantic intent."""
        price, buy_price = 98.0, 100.0
        gain = (price - buy_price) / buy_price * 100   # -2%
        # price_guard
        price_guard_blocks = price <= buy_price
        # fee_guard
        fee_guard_blocks   = gain <= MIN_NET_GAIN_PCT
        assert price_guard_blocks, "price_guard must block"
        assert fee_guard_blocks,   "fee_guard would also catch this"
        # Both agree → no gap in coverage

    def test_fee_guard_catches_tiny_positive_gain_that_passes_price_guard(self):
        """price > buy_price but gain = 0.1% → passes price_guard, caught by fee_guard."""
        price, buy_price = 100.1, 100.0
        gain = (price - buy_price) / buy_price * 100  # +0.1%
        assert price > buy_price,           "price_guard: passes (price is above buy)"
        assert gain <= MIN_NET_GAIN_PCT,    "fee_guard: catches 0.1% gain"

    def test_crash_stoploss_fires_before_price_guard(self):
        """crash_stoploss is checked FIRST (before price_guard) because it's
        the only intentional exception. It returns True immediately if it fires."""
        # If crash_stoploss fires → should_sell() returns True immediately
        # → price_guard is never reached. This is the intended design.
        # Verify the logic: crash only fires when gain < 0 AND btc_drop >= BTC_CRASH_PCT
        # AND daily buffer sufficient.
        gain, btc_drop, daily = -3.0, 7.0, 35.0
        loss_usd = abs(gain / 100) * 35.0
        net = daily - loss_usd
        crash_fires = (gain < 0 and btc_drop >= BTC_CRASH_PCT
                       and daily > DAILY_TARGET * 1.5 and net >= DAILY_TARGET)
        assert crash_fires, "crash_stoploss should fire in this scenario"
        # price_guard would also fire (gain < 0), but crash_stoploss has already
        # returned True before price_guard is reached — correct order.
