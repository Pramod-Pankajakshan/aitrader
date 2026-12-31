"""
capital_manager.py — Capital Allocation Manager
=================================================
Manages per-token trade sizes using:
  - Performance ranking (profit/min over cascading 30/60/90min/6h/24h windows)
  - Streak-based compounding (rank 1/2/3 step up on each win)
  - Hard caps (40% per-token, 60% global streak budget)
  - Reset triggers (daily target, crash signal, market pulse, 3h streak timeout)

API (called by simplebot.py):
    CM = CapitalManager(journal_file, state_file, trade_usd_config, daily_target)
    CM.record_buy(sym)
    CM.record_win(sym, profit_usd, held_secs)
    size = CM.get_trade_size(sym, available_cash, daily_profit, btc_signal, market_pulse)
    CM.check_and_reset(daily_profit, btc_signal, market_pulse)
    CM.reset_all(reason="crash")

Internal helpers (also used by tests):
    CM.get_ranks()            → {sym: rank_int} for ranked tokens only
    CM.get_streak_start(sym)  → float timestamp or None
    CM._state                 → raw state dict
    CM._save_state()          → flush state to disk

Version: 1.0.0
Date: 2026-09-06
"""

import os
import json
import time
import logging

log = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

RANK_MULTIPLIERS = {1: 1.25, 2: 1.15, 3: 1.10}   # step per win by rank
PER_TOKEN_CAP    = 0.40    # 40% of deployable per token
GLOBAL_BUDGET    = 0.60    # 60% of deployable across all streaks
DEPLOYABLE_PCT   = 0.90    # 90% of available cash is deployable
STREAK_TIMEOUT   = 3 * 3600  # 3 hours in seconds
MIN_TRADES       = 2         # minimum trades in window to qualify for ranking

WINDOWS = [
    30   * 60,    # 30 min
    60   * 60,    # 60 min
    90   * 60,    # 90 min
    6    * 3600,  # 6 hours
    24   * 3600,  # 24 hours
]


# ── CapitalManager ────────────────────────────────────────────────────────────

class CapitalManager:

    def __init__(self, journal_file: str, state_file: str,
                 trade_usd_config: float, daily_target: float):
        self.journal_file     = journal_file
        self.state_file       = state_file
        self.trade_usd_config = trade_usd_config
        self.daily_target     = daily_target
        self._state           = self._load_state()

    # ── State I/O ─────────────────────────────────────────────────────────────

    def _load_state(self) -> dict:
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file) as f:
                    return json.load(f)
            except Exception as e:
                log.warning(f"capital_manager: state load error — {e}, starting fresh")
        return {}

    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
            with open(self.state_file, "w") as f:
                json.dump(self._state, f, indent=2)
        except Exception as e:
            log.warning(f"capital_manager: state save error — {e}")

    def _get(self, sym: str) -> dict:
        """Return state entry for sym, creating if absent."""
        if sym not in self._state:
            self._state[sym] = {
                "current_trade_usd": self.trade_usd_config,
                "consecutive_wins":  0,
                "streak_start_ts":   None,
            }
        return self._state[sym]

    # ── Journal Reading ───────────────────────────────────────────────────────

    def _read_sells(self, window_secs: float) -> list[dict]:
        """Return SELL entries from journal within the last window_secs."""
        if not os.path.exists(self.journal_file):
            return []
        cutoff = time.time() - window_secs
        entries = []
        try:
            with open(self.journal_file) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if entry.get("type") != "SELL":
                        continue
                    ts = entry.get("ts", 0)
                    if ts >= cutoff:
                        entries.append(entry)
        except Exception as e:
            log.warning(f"capital_manager: journal read error — {e}")
        return entries

    # ── Ranking ───────────────────────────────────────────────────────────────

    def get_ranks(self) -> dict:
        """
        Compute live rankings using cascading windows.
        Returns {sym: rank} for Rank 1, 2, 3 only.
        Rank is NOT stored — recomputed fresh every call.
        """
        scores = {}  # sym → profit_per_minute

        for window in WINDOWS:
            sells = self._read_sells(window)

            # Group by sym
            by_sym: dict[str, list] = {}
            for s in sells:
                sym = s.get("sym")
                if not sym:
                    continue
                by_sym.setdefault(sym, []).append(s)

            # Score each sym that has enough trades in this window
            # Only score syms not yet scored (tightest window wins)
            for sym, trades in by_sym.items():
                if sym in scores:
                    continue  # already scored by a tighter window
                if len(trades) < MIN_TRADES:
                    continue  # insufficient — try wider window later

                total_profit  = sum(t.get("profit", 0) for t in trades)
                avg_held_min  = (
                    sum(t.get("held_secs", 1) for t in trades)
                    / len(trades) / 60.0
                )
                if avg_held_min <= 0:
                    avg_held_min = 1.0

                scores[sym] = total_profit / avg_held_min

        if not scores:
            return {}

        # Sort descending, assign Rank 1/2/3
        ranked_syms = sorted(scores, key=lambda s: -scores[s])
        ranks = {}
        for i, sym in enumerate(ranked_syms[:3], start=1):
            ranks[sym] = i
        return ranks

    # ── Public API ────────────────────────────────────────────────────────────

    def record_buy(self, sym: str):
        """
        Call when a BUY executes for sym.
        Starts streak clock if not already running.
        """
        entry = self._get(sym)
        if entry["streak_start_ts"] is None:
            entry["streak_start_ts"] = time.time()
        self._save_state()

    def record_win(self, sym: str, profit_usd: float, held_secs: int):
        """
        Call after a profitable SELL for sym.
        Increments consecutive_wins and computes next trade size.
        Note: journal entry is written by simplebot.py — this only updates state.
        """
        ranks = self.get_ranks()
        rank  = ranks.get(sym)  # None if unranked

        entry = self._get(sym)
        entry["consecutive_wins"] += 1

        if rank in RANK_MULTIPLIERS:
            multiplier = RANK_MULTIPLIERS[rank]
            next_size  = entry["current_trade_usd"] * multiplier
        else:
            # Unranked — no compounding
            next_size = self.trade_usd_config

        entry["current_trade_usd"] = round(next_size, 2)
        self._save_state()

    def get_trade_size(self, sym: str, available_cash: float,
                       daily_profit: float, btc_signal: str,
                       market_pulse: str) -> float:
        """
        Return the trade size to use for the next buy of sym.
        Applies: streak timeout, caps, global budget, floor.
        Does NOT trigger resets — call check_and_reset() separately each cycle.
        """
        entry = self._get(sym)

        # ── Streak timeout check ──────────────────────────────────────────────
        streak_start = entry.get("streak_start_ts")
        if streak_start and (time.time() - streak_start) >= STREAK_TIMEOUT:
            self._reset_token(sym)
            entry = self._get(sym)

        deployable      = available_cash * DEPLOYABLE_PCT
        per_token_cap   = deployable * PER_TOKEN_CAP

        # ── Global streak budget ──────────────────────────────────────────────
        # Sum all other tokens' current sizes that are in an active streak
        other_streak_total = 0.0
        for s, data in self._state.items():
            if s == sym:
                continue
            if data.get("streak_start_ts") is not None:
                other_streak_total += data.get("current_trade_usd",
                                               self.trade_usd_config)
        budget_remaining = (deployable * GLOBAL_BUDGET) - other_streak_total
        budget_remaining = max(budget_remaining, self.trade_usd_config)

        # ── Compute size ──────────────────────────────────────────────────────
        size = entry["current_trade_usd"]
        size = min(size, per_token_cap)          # 40% per-token cap
        size = min(size, budget_remaining)        # 60% global budget
        size = min(size, available_cash * 0.95)  # never > 95% of cash

        # Floor: only apply if cash allows
        if available_cash >= self.trade_usd_config:
            size = max(size, self.trade_usd_config)

        return round(size, 2)

    def check_and_reset(self, daily_profit: float, btc_signal: str,
                        market_pulse: str):
        """
        Call every bot cycle. Triggers full reset if any condition fires:
          - daily_profit >= daily_target
          - btc_signal == "crash"
          - market_pulse == "CRASH"
        Negative daily_profit does NOT trigger reset (bot never sells at a loss).
        """
        reason = None
        if daily_profit >= self.daily_target:
            reason = f"daily_target reached (${daily_profit:.2f} >= ${self.daily_target:.2f})"
        elif btc_signal == "crash":
            reason = "btc_signal=crash"
        elif market_pulse == "CRASH":
            reason = "market_pulse=CRASH"

        if reason:
            self.reset_all(reason=reason)

    def reset_all(self, reason: str = ""):
        """Reset ALL tokens to baseline trade size and clear streak clocks."""
        log.info(f"capital_manager: reset_all — {reason}")
        for sym in list(self._state.keys()):
            self._reset_token(sym)
        self._save_state()

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _reset_token(self, sym: str):
        """Reset a single token to baseline. Does NOT save — caller must save."""
        self._state[sym] = {
            "current_trade_usd": self.trade_usd_config,
            "consecutive_wins":  0,
            "streak_start_ts":   None,
        }

    def get_streak_start(self, sym: str):
        """Return streak_start_ts for sym, or None if no active streak."""
        if sym not in self._state:
            return None
        return self._state[sym].get("streak_start_ts")
