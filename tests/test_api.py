import importlib.util
import os
import unittest
from unittest.mock import patch

@unittest.skipUnless(importlib.util.find_spec("fastapi") and importlib.util.find_spec("httpx"), "web test dependencies missing")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from cloudguardian.api import app
        cls.client = TestClient(app)

    def test_demo_report(self):
        response=self.client.get("/api/scan?source=demo")
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()["summary"]["deployments"],7)

    def test_live_is_opt_in(self):
        with patch.dict(os.environ, {"CG_ENABLE_LIVE":"0"}):
            self.assertEqual(self.client.get("/api/scan?source=live").status_code,403)

    def test_llm_is_opt_in(self):
        with patch.dict(os.environ, {"CG_ENABLE_OLLAMA":"0"}):
            self.assertEqual(self.client.post("/api/ask", json={"question":"test"}).status_code,403)

    def test_dashboard(self):
        self.assertIn("CloudGuardian", self.client.get("/").text)
        self.assertEqual(self.client.get("/app.js").status_code,200)

    def test_scripted_stream(self):
        if not importlib.util.find_spec("langgraph") or not importlib.util.find_spec("mcp"):
            self.skipTest("agent dependencies missing")
        import json
        response=self.client.post("/api/investigate/stream", json={
            "goal":"Investigate checkout/payment-api","source":"demo","planner":"scripted"})
        self.assertEqual(response.status_code,200)
        events=[json.loads(line) for line in response.text.splitlines()]
        self.assertTrue(any(e["type"]=="plan" for e in events))
        self.assertEqual(events[-1]["type"],"final",events[-1])
        self.assertEqual(events[-1]["result"]["coverage"]["validated"],1)
        self.assertEqual(events[-1]["result"]["metrics"]["tool_calls"],8)
