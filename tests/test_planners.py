import asyncio
import json
import unittest
from unittest.mock import patch, MagicMock
from cloudguardian.planners import OllamaPlanner, TransientModelError
from cloudguardian.investigation import tool_schemas

class PlannerTests(unittest.TestCase):
    def test_http_tool_call_payload(self):
        planner=OllamaPlanner(model="test-model")
        response=MagicMock()
        response.__enter__.return_value.read.return_value=json.dumps({"message":{"role":"assistant","tool_calls":[
            {"function":{"name":"list_deployments","arguments":{}}}]}}).encode()
        with patch("cloudguardian.planners.urllib.request.urlopen",return_value=response) as urlopen:
            result=asyncio.run(planner.respond([{"role":"user","content":"Investigate"}],tool_schemas()))
            request=urlopen.call_args.args[0]
            body=json.loads(request.data)
        self.assertEqual(result["tool_calls"][0]["function"]["name"],"list_deployments")
        self.assertEqual(body["model"],"test-model")
        self.assertEqual(len(body["tools"]),8)

    def test_transient_retry(self):
        planner=OllamaPlanner(model="test")
        with patch.object(planner,"_chat",side_effect=[TransientModelError("temporary"),{"content":"ok"}]) as chat:
            result=asyncio.run(planner.respond([],[]))
        self.assertEqual(chat.call_count,2)
        self.assertEqual(planner.retries,1)
        self.assertEqual(result["content"],"ok")
