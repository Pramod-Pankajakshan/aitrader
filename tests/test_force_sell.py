"""
test_force_sell.py — Tests for Force Sell feature (v4.9.22)

Tests the /api/override endpoint in bot_server.py and the manual_override.txt
file mechanism used to queue forced sells for the bot.

Security constraints verified:
  - Only SELL/BUY actions accepted (no arbitrary commands)
  - Symbol validation: alpha-only, non-empty
  - Idempotent: re-queuing same symbol replaces old entry (no duplicates)
  - File created if missing; directory created if missing
"""

import sys, os, json, tempfile, unittest
from unittest.mock import patch, MagicMock

BOT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BOT_ROOT)


def _import_bot_server():
    """Import bot_server with Flask test client, mocking heavy dependencies."""
    import importlib
    # Patch out any side-effectful imports bot_server may do at module level
    with patch.dict("sys.modules", {
        "flask": __import__("flask"),
    }):
        import bot_server as bs
        importlib.reload(bs)
    return bs


class TestApiOverrideEndpoint(unittest.TestCase):
    """Tests for POST /api/override endpoint in bot_server.py."""

    def setUp(self):
        import bot_server as bs
        self.app = bs.app
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        # Temp file for override file
        self._tmp_dir = tempfile.mkdtemp()
        self._override_file = os.path.join(self._tmp_dir, "manual_override.txt")
        # Patch OVERRIDE_FILE to use temp location
        self._orig_override = bs.OVERRIDE_FILE
        bs.OVERRIDE_FILE = self._override_file
        self._bs = bs

    def tearDown(self):
        self._bs.OVERRIDE_FILE = self._orig_override
        import shutil
        shutil.rmtree(self._tmp_dir, ignore_errors=True)

    def _post(self, payload):
        return self.client.post(
            "/api/override",
            data=json.dumps(payload),
            content_type="application/json"
        )

    # ── Happy path ────────────────────────────────────────────────────────────

    def test_sell_queued_successfully(self):
        """Valid SELL request writes SYMBOL=SELL;OK to override file."""
        r = self._post({"symbol": "SOL", "action": "SELL"})
        self.assertEqual(r.status_code, 200)
        data = json.loads(r.data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["queued"], "SOL=SELL;OK")
        with open(self._override_file) as f:
            content = f.read()
        self.assertIn("SOL=SELL;OK", content)

    def test_file_created_if_missing(self):
        """Endpoint creates the override file (and parent dir) if they don't exist."""
        # Remove the tmp dir entirely to simulate missing directory
        import shutil
        nested = os.path.join(self._tmp_dir, "sub", "overrides", "manual_override.txt")
        self._bs.OVERRIDE_FILE = nested
        r = self._post({"symbol": "LTC", "action": "SELL"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(os.path.exists(nested))

    def test_symbol_lowercased_input_normalized(self):
        """Symbol submitted lowercase is uppercased in the file entry."""
        r = self._post({"symbol": "sol", "action": "SELL"})
        data = json.loads(r.data)
        self.assertTrue(data["ok"])
        self.assertIn("SOL=SELL;OK", data["queued"])

    def test_idempotent_replaces_existing_entry(self):
        """Re-queuing same symbol replaces old entry — no duplicate lines."""
        self._post({"symbol": "SOL", "action": "SELL"})
        self._post({"symbol": "SOL", "action": "SELL"})
        with open(self._override_file) as f:
            lines = [l.strip() for l in f.readlines() if l.strip()]
        sol_lines = [l for l in lines if l.upper().startswith("SOL=")]
        self.assertEqual(len(sol_lines), 1, f"Expected 1 SOL line, got: {sol_lines}")

    def test_multiple_symbols_coexist(self):
        """Queuing different symbols writes separate lines."""
        self._post({"symbol": "SOL", "action": "SELL"})
        self._post({"symbol": "LTC", "action": "SELL"})
        with open(self._override_file) as f:
            lines = [l.strip() for l in f.readlines() if l.strip()]
        self.assertTrue(any(l.upper().startswith("SOL=") for l in lines))
        self.assertTrue(any(l.upper().startswith("LTC=") for l in lines))
        self.assertEqual(len(lines), 2)

    def test_existing_done_entry_replaced(self):
        """A previously executed ;DONE entry for same symbol is replaced with ;OK."""
        with open(self._override_file, "w") as f:
            f.write("SOL=SELL;DONE\n")
        self._post({"symbol": "SOL", "action": "SELL"})
        with open(self._override_file) as f:
            content = f.read()
        self.assertNotIn(";DONE", content)
        self.assertIn("SOL=SELL;OK", content)

    # ── Validation errors ─────────────────────────────────────────────────────

    def test_invalid_symbol_rejected(self):
        """Symbol with non-alpha characters is rejected with 400."""
        r = self._post({"symbol": "SOL123", "action": "SELL"})
        self.assertEqual(r.status_code, 400)
        data = json.loads(r.data)
        self.assertFalse(data["ok"])
        self.assertIn("Invalid symbol", data["error"])

    def test_empty_symbol_rejected(self):
        """Empty symbol is rejected with 400."""
        r = self._post({"symbol": "", "action": "SELL"})
        self.assertEqual(r.status_code, 400)

    def test_invalid_action_rejected(self):
        """Action other than SELL or BUY is rejected with 400."""
        r = self._post({"symbol": "SOL", "action": "DELETE"})
        self.assertEqual(r.status_code, 400)
        data = json.loads(r.data)
        self.assertFalse(data["ok"])
        self.assertIn("SELL or BUY", data["error"])

    def test_missing_body_rejected(self):
        """Request with no body returns 400 for missing symbol."""
        r = self._post({})
        self.assertEqual(r.status_code, 400)

    def test_symbol_injection_rejected(self):
        """Symbols with shell metacharacters are rejected."""
        for bad in ("SOL;rm -rf /", "SOL\nBTC", "SOL=SELL"):
            r = self._post({"symbol": bad, "action": "SELL"})
            self.assertNotEqual(r.status_code, 200,
                f"Expected rejection for symbol={bad!r}")


# ── Manual override file format ───────────────────────────────────────────────

class TestManualOverrideFileFormat(unittest.TestCase):
    """
    Verify the override file format matches what simplebot.py expects.
    simplebot reads lines like: SYMBOL=ACTION;OK
    and rewrites them to: SYMBOL=ACTION;DONE
    """

    def test_format_matches_simplebot_expectation(self):
        """The written format SYMBOL=SELL;OK matches what simplebot polls for."""
        import bot_server as bs
        app = bs.app
        app.config["TESTING"] = True
        client = app.test_client()

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False, mode="w") as f:
            tmp = f.name
        orig = bs.OVERRIDE_FILE
        bs.OVERRIDE_FILE = tmp
        try:
            r = client.post("/api/override",
                            data=json.dumps({"symbol": "SOL", "action": "SELL"}),
                            content_type="application/json")
            self.assertEqual(r.status_code, 200)
            with open(tmp) as f:
                line = f.readline().strip()
            # simplebot checks: line.upper().startswith("SOL=") and ";OK" in line
            self.assertTrue(line.upper().startswith("SOL="),
                            f"Line must start with 'SOL=', got: {line!r}")
            self.assertIn(";OK", line.upper(),
                          f"Line must contain ';OK', got: {line!r}")
        finally:
            bs.OVERRIDE_FILE = orig
            os.unlink(tmp)


if __name__ == "__main__":
    unittest.main(verbosity=2)
