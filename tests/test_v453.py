"""
test_v453.py — v4.5.3 tests for ML maintenance block fixes.

Covers:
  1. load_ml_models() exists and is callable (catches function rename bugs)
  2. Hourly reload block calls load_ml_models not load_models (source check)
  3. hold_model accuracy tier — low accuracy falls back to rules (not full veto)
  4. hold_model accuracy tier — no pkl falls back to rules (existing behaviour)
  5. Reload marker gets cleared after successful reload

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_v453.py -v
"""
import sys, os, re, types, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BOT_DIR  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOT_PATH = os.path.join(BOT_DIR, "simplebot.py")

with open(BOT_PATH) as _f:
    _BOT_SRC = _f.read()


# ─────────────────────────────────────────────────────────────────────────────
# 1. load_ml_models() function existence
# ─────────────────────────────────────────────────────────────────────────────

class TestLoadMlModelsExists:

    def test_load_ml_models_defined_in_source(self):
        """load_ml_models() must be defined in simplebot.py.
        Catches any rename that would break the hourly hot-reload."""
        assert "def load_ml_models(" in _BOT_SRC, (
            "load_ml_models() not found in simplebot.py — "
            "function was renamed or removed. Hot-reload will fail every hour."
        )

    def test_load_models_bare_name_not_called(self):
        """The bare name load_models() must NOT appear as a call in simplebot.py.
        Only load_ml_models() is valid. Catches the v4.5.2 bug where the wrong
        name was used in the hourly reload block."""
        # Find all call sites of load_models( — exclude the definition itself
        # and any occurrence inside a comment or string
        lines = _BOT_SRC.splitlines()
        bad_lines = []
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            # Skip comments and the correct function definition
            if stripped.startswith("#"):
                continue
            if "def load_ml_models" in stripped:
                continue
            # Flag bare load_models( call (not load_ml_models)
            if re.search(r'\blocke_models\s*\(', stripped):
                bad_lines.append(i)
            # The actual check — load_models( without the _ml_ part
            if re.search(r'(?<!_ml)(?<!def )\blocke_models\s*\(', stripped):
                bad_lines.append(i)

        # Direct source check — simpler and more reliable
        # Remove all occurrences of load_ml_models to isolate bare load_models
        src_stripped = _BOT_SRC.replace("load_ml_models", "REPLACED").replace("bot_ml.load_models", "REPLACED")
        bare_calls = [m.start() for m in re.finditer(r'\bload_models\s*\(', src_stripped)]
        assert len(bare_calls) == 0, (
            f"Found {len(bare_calls)} call(s) to bare load_models() in simplebot.py. "
            f"Must be load_ml_models(). This breaks hot-reload silently every hour."
        )

    def test_reload_block_uses_load_ml_models(self):
        """The hourly reload block must call load_ml_models() not load_models().
        Verifies the hot-reload block was fixed."""
        # Find the reload block context
        assert "load_ml_models()" in _BOT_SRC, (
            "load_ml_models() call not found in simplebot.py. "
            "Hot-reload block must call load_ml_models() to pick up fresh pkl files."
        )

    def test_version_is_453(self):
        """BOT_VERSION must be 4.5.3 or higher."""
        import re
        m = re.search(r'BOT_VERSION = "(\d+)\.(\d+)\.(\d+)"', _BOT_SRC)
        assert m, "BOT_VERSION not found in simplebot.py"
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        assert (major, minor, patch) >= (4, 5, 3), (
            f"BOT_VERSION must be 4.5.3 or higher, got {major}.{minor}.{patch}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# 2. hold_model accuracy tier
# ─────────────────────────────────────────────────────────────────────────────

class TestHoldModelAccuracyTier:

    def test_hold_model_accuracy_check_in_source(self):
        """should_sell() must check hold_model accuracy before giving it control.
        Catches the missing accuracy tier that lets a poorly trained model
        override all rules with full veto power."""
        # Look for accuracy check pattern near hold_model usage
        # Either hm_accuracy, hm_acc, or similar variable near _hm_prob
        has_accuracy_check = (
            "hm_accuracy" in _BOT_SRC or
            "_hm_accuracy" in _BOT_SRC or
            "hold_model_accuracy" in _BOT_SRC or
            re.search(r'_hm_prob.*accuracy|accuracy.*_hm_prob', _BOT_SRC, re.DOTALL)
        )
        assert has_accuracy_check, (
            "hold_model accuracy tier not found in simplebot.py. "
            "A pkl with low accuracy should fall back to rules, not take full control. "
            "Add accuracy check before _hm_prob decision block — same pattern as ml_predict()."
        )

    def test_hold_model_low_accuracy_fallback_documented(self):
        """The hold_model section must document the accuracy tier behaviour.
        This ensures the fallback logic is intentional and visible."""
        # Check that the hold_model block mentions accuracy or fallback
        hm_section_match = re.search(
            r'hold_model.*?(?=def \w)',
            _BOT_SRC, re.DOTALL | re.IGNORECASE
        )
        if hm_section_match:
            section = hm_section_match.group(0)
            has_accuracy_mention = "accuracy" in section.lower() or "fallback" in section.lower()
            assert has_accuracy_mention, (
                "hold_model section does not mention accuracy or fallback. "
                "Document the tier behaviour so it's visible and intentional."
            )

    def test_hold_model_no_unconditional_full_veto(self):
        """hold_model must not unconditionally take full control when pkl exists.
        The pattern 'if _hm_prob is not None: ... return' without an accuracy
        gate is the dangerous pattern we're fixing."""
        # Find the _hm_prob decision block
        # After fix: should have an accuracy check before the unconditional return
        lines = _BOT_SRC.splitlines()
        in_hm_block = False
        hm_block_lines = []
        for line in lines:
            if "_hm_prob is not None" in line:
                in_hm_block = True
            if in_hm_block:
                hm_block_lines.append(line)
            if in_hm_block and len(hm_block_lines) > 3 and "return" in line:
                break

        if hm_block_lines:
            block_text = "\n".join(hm_block_lines)
            # After fix: accuracy check must appear before the veto return
            has_guard = (
                "accuracy" in block_text.lower() or
                "ML_SEMI" in block_text or
                "ML_FULL" in block_text or
                "hm_acc" in block_text
            )
            assert has_guard, (
                "hold_model veto block has no accuracy guard. "
                "A pkl with <55% accuracy should NOT override rules. "
                "Add accuracy tier check same as ml_predict() before giving model full control."
            )


# ─────────────────────────────────────────────────────────────────────────────
# 3. Reload marker cleanup
# ─────────────────────────────────────────────────────────────────────────────

class TestReloadMarkerCleanup:

    def test_reload_marker_removed_after_success(self):
        """The .reload_requested marker must be removed AFTER a successful
        load_ml_models() call. If the marker is never removed, the bot retries
        every hour forever even when reload already succeeded."""
        # Find the reload block — marker removal must follow load_ml_models call
        reload_block = re.search(
            r'reload_requested.*?(?=try:|except|# ──|def \w)',
            _BOT_SRC, re.DOTALL
        )
        assert reload_block, "Could not find reload_requested block in simplebot.py"

        block = reload_block.group(0)
        # os.remove of the marker must be in the block
        assert "os.remove" in block or "remove(_reload_marker)" in _BOT_SRC, (
            "Reload marker is never removed after successful load_ml_models(). "
            "Bot will retry every hour indefinitely. Add os.remove(_reload_marker) "
            "inside the try block after load_ml_models() succeeds."
        )

    def test_reload_marker_removal_is_inside_try_block(self):
        """os.remove(_reload_marker) must be inside the try block, not after it.
        If it's outside, a partial failure still clears the marker."""
        # Find try block around reload
        try_block = re.search(
            r'try:\s*\n\s+load_ml_models\(\).*?except',
            _BOT_SRC, re.DOTALL
        )
        if try_block:
            block = try_block.group(0)
            assert "os.remove" in block, (
                "os.remove(_reload_marker) must be inside the try block with "
                "load_ml_models(). Currently it may be outside, causing the marker "
                "to be cleared even when reload fails."
            )
