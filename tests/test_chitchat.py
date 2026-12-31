"""
tests/test_chitchat.py — v5.6.0
=================================
Regression tests for:
1. intent_parser correctly classifies chitchat/greetings (never routes to buy_decision)
2. _chitchat() node extracts plain string from Gemini SDK list response
3. graph routing sends chitchat intent to chitchat node, not coin_evaluator

These tests run WITHOUT requiring MCP/Docker or a live Gemini key.
"""

import sys
import os
import unittest

# Add bot root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


# ══════════════════════════════════════════════════════════════════════════════
#  1. intent_parser — chitchat classification
# ══════════════════════════════════════════════════════════════════════════════

class TestIntentParserChitchat(unittest.TestCase):

    def _parse(self, question):
        """Call intent_parser with a mocked Gemini that returns chitchat."""
        from unittest.mock import patch, MagicMock
        import json

        mock_response = MagicMock()
        mock_response.text = json.dumps({"intent": "chitchat", "tokens": [], "date_range": None, "action_filter": None})

        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = mock_response

        with patch("llm.llm_analyst._get_genai", return_value=mock_client), \
             patch("llm.llm_analyst._load_cfg", return_value={"gemini_api_key": "test"}):
            from llm.orchestrator.intent_parser import parse_intent
            return parse_intent({"question": question})

    def test_hi_routes_to_chitchat(self):
        result = self._parse("hi")
        self.assertEqual(result["intent"], "chitchat")

    def test_hello_routes_to_chitchat(self):
        result = self._parse("hello")
        self.assertEqual(result["intent"], "chitchat")

    def test_what_can_you_do_routes_to_chitchat(self):
        result = self._parse("what can you do?")
        self.assertEqual(result["intent"], "chitchat")

    def test_valid_intents_include_chitchat(self):
        """chitchat must be in valid_intents set — otherwise fallback overwrites it."""
        import inspect
        from llm.orchestrator import intent_parser
        source = inspect.getsource(intent_parser)
        self.assertIn('"chitchat"', source, "chitchat missing from valid_intents")

    def test_fallback_is_chitchat_not_history(self):
        """When LLM returns unknown intent, fallback must be chitchat not history."""
        import inspect
        from llm.orchestrator import intent_parser
        source = inspect.getsource(intent_parser)
        # The fallback default in parsed.get("intent", ...) must be "chitchat"
        self.assertIn('parsed.get("intent", "chitchat")', source)


# ══════════════════════════════════════════════════════════════════════════════
#  2. _chitchat node — Gemini SDK list response extraction
# ══════════════════════════════════════════════════════════════════════════════

class TestChitchatAnswerExtraction(unittest.TestCase):

    def _run_chitchat_node(self, gemini_response_content):
        """Run _chitchat() with a mocked LLM response."""
        from unittest.mock import patch, MagicMock

        mock_response = MagicMock()
        mock_response.content = gemini_response_content

        mock_llm = MagicMock()
        mock_llm.invoke.return_value = mock_response

        with patch("langchain_google_genai.ChatGoogleGenerativeAI", return_value=mock_llm), \
             patch("llm.llm_analyst._load_cfg", return_value={"gemini_api_key": "test"}):
            from llm.orchestrator.graph import _chitchat
            return _chitchat({"question": "hi"})

    def test_plain_string_response(self):
        """Plain string response passes through unchanged."""
        result = self._run_chitchat_node("Hi! I'm SimpleBot.")
        self.assertEqual(result["answer"], "Hi! I'm SimpleBot.")

    def test_list_of_dicts_response(self):
        """New Gemini SDK returns list of dicts — text must be extracted."""
        content = [{"type": "text", "text": "Hi there! I'm SimpleBot.", "extras": {"signature": "abc"}}]
        result = self._run_chitchat_node(content)
        self.assertEqual(result["answer"], "Hi there! I'm SimpleBot.")

    def test_list_of_objects_response(self):
        """List of objects with .text attribute — text must be extracted."""
        from unittest.mock import MagicMock
        part = MagicMock()
        part.text = "Hello from SimpleBot!"
        result = self._run_chitchat_node([part])
        self.assertEqual(result["answer"], "Hello from SimpleBot!")

    def test_multiple_parts_joined(self):
        """Multiple text parts are joined with space."""
        content = [
            {"type": "text", "text": "Hello!"},
            {"type": "text", "text": "How can I help?"},
        ]
        result = self._run_chitchat_node(content)
        self.assertEqual(result["answer"], "Hello! How can I help?")

    def test_intent_always_chitchat(self):
        result = self._run_chitchat_node("Hi!")
        self.assertEqual(result["intent"], "chitchat")

    def test_sources_always_empty(self):
        result = self._run_chitchat_node("Hi!")
        self.assertEqual(result["sources"], [])


# ══════════════════════════════════════════════════════════════════════════════
#  3. graph routing — chitchat intent goes to chitchat node not coin_evaluator
# ══════════════════════════════════════════════════════════════════════════════

class TestChitchatRouting(unittest.TestCase):

    def test_chitchat_intent_routes_to_chitchat_node(self):
        """_route_after_intent must return 'chitchat' for chitchat intent."""
        from llm.orchestrator.graph import _route_after_intent
        state = {"intent": "chitchat", "tokens": [], "question": "hi"}
        result = _route_after_intent(state)
        self.assertEqual(result, "chitchat")

    def test_unknown_intent_routes_to_chitchat(self):
        """Unknown intents fall through to chitchat, not RAG/MCP."""
        from llm.orchestrator.graph import _route_after_intent
        state = {"intent": "unknown_xyz", "tokens": [], "question": "???"}
        result = _route_after_intent(state)
        self.assertEqual(result, "chitchat")

    def test_buy_decision_does_not_route_to_chitchat(self):
        """buy_decision still routes to init_coin_loop."""
        from llm.orchestrator.graph import _route_after_intent
        state = {"intent": "buy_decision", "tokens": ["ADA"], "question": "buy ADA or HBAR?"}
        result = _route_after_intent(state)
        self.assertEqual(result, "init_coin_loop")

    def test_portfolio_does_not_route_to_chitchat(self):
        from llm.orchestrator.graph import _route_after_intent
        state = {"intent": "portfolio", "tokens": [], "question": "show my balance"}
        result = _route_after_intent(state)
        self.assertEqual(result, "run_portfolio")


if __name__ == "__main__":
    unittest.main()
